#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Check the MCH2022 front end inside a real MicroPython interpreter on fake hardware.

tools/mch2022_board.py stands in for display, buttons, mch22, and
ESP-IDF FATFS's non-overwriting os.rename(). This script checks that:

- Every dungeon frame and splash screen pushed to display.drawRaw() matches
  the desktop reference pixel-for-pixel in RGB888.
- Scenarios (first start, resume over corrupt .tmp files, tap vs hold repeat
  and cancellation, stairs immediate save, idle backlight sleep/wake, death,
  recovery from valid .tmp files, and corrupt .tmp without save) behave
  correctly.
- Booting via mch2022/__init__.py from a working directory of / with the
  app placed in <tempdir>/apps/python/badgeon locates the app files and
  starts cleanly inside a constrained MicroPython heap.

    uv run tools/check_mch2022_micropython.py [path to the unix micropython]
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import framebuf
import game
import render
import render_frames

CHECK_HEAP_SIZE = "768k"
BOOT_HEAP_SIZE = "512k"
LEAST_FREE_HEAP = 65536

SCENARIOS = (
    "title",
    "resume",
    "hold",
    "stairs",
    "idle",
    "death",
    "recover",
    "corrupt_tmp",
)

PIXEL_ROWS = tuple(
    b"".join(
        b"\xff\xff\xff" if (byte & (1 << bit)) == 0 else b"\x00\x00\x00"
        for bit in range(7, -1, -1)
    )
    for byte in range(256)
)
GREY_RGB = tuple(bytes((value, value, value)) for value in range(256))


def checksum(data: bytes) -> int:
    total = 5381
    for byte in data:
        total = (total * 33 + byte) & 0xFFFFFFFF
    return total


def expected_splash_rgb(screen: str, depth: int, best: int) -> bytes:
    pixels = bytearray((ROOT / "src" / f"{screen}.gs8").read_bytes()[4:])
    landscape = framebuf.FrameBuffer(pixels, render.WIDTH, render.HEIGHT, framebuf.GS8)
    render.splash(landscape, screen, depth, best)
    return b"".join(GREY_RGB[value] for value in pixels)


def expected_frame_rgb(state: game.Game) -> bytes:
    buffer = bytearray(render.WIDTH * render.HEIGHT // 8)
    landscape = framebuf.FrameBuffer(
        buffer, render.WIDTH, render.HEIGHT, framebuf.MONO_HLSB
    )
    render.draw(landscape, state)
    return b"".join(PIXEL_ROWS[byte] for byte in buffer)


def expected_frames() -> dict[str, bytes]:
    frames = {}
    for screen, depth, best in (("title", 1, 0), ("death", 1, 1), ("victory", 8, 8)):
        frames[f"splash {screen} {depth} {best}"] = expected_splash_rgb(
            screen, depth, best
        )
    state = render_frames.fixed_game()
    frames["frame start"] = expected_frame_rgb(state)
    for name, actions in (
        ("walk", render_frames.WALK[:70]),
        ("end", render_frames.WALK[70:]),
    ):
        for action in actions:
            state.step(action)
        frames[f"frame {name}"] = expected_frame_rgb(state)
    return frames


def run_board(interpreter: str, scenario: str, directory: pathlib.Path) -> str:
    completed = subprocess.run(
        [
            interpreter,
            "-X",
            f"heapsize={CHECK_HEAP_SIZE}",
            "tools/mch2022_board.py",
            scenario,
            str(directory),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )
    if completed.returncode != 0:
        details = "\n".join(
            part for part in (completed.stderr.strip(), completed.stdout.strip()) if part
        )
        raise SystemExit(
            f"MicroPython failed in the {scenario} scenario:\n{details}"
        )
    return completed.stdout


def check_frames(output: str) -> None:
    shown = {}
    for line in output.splitlines():
        name, _, hexadecimal = line.partition("\t")
        if name != "heap":
            shown[name] = bytes.fromhex(hexadecimal)
    expected = expected_frames()
    if set(shown) != set(expected):
        raise SystemExit(
            f"MicroPython showed {len(shown)} frames and this script expects {len(expected)}"
        )
    for name, data in expected.items():
        if shown[name] == data:
            continue
        other = shown[name]
        index = next(i for i in range(len(data)) if data[i] != other[i]) // 3
        raise SystemExit(
            f"{name}: first RGB difference at x {index % render.WIDTH}, y {index // render.WIDTH}"
        )
    print(f"{len(expected)} MCH2022 RGB frames identical in MicroPython and on the desktop")


def check_scenario(scenario: str, output: str) -> None:
    lines = output.splitlines()
    if f"start {scenario} checked" not in lines:
        raise SystemExit(f"the {scenario} scenario did not finish:\n{output}")
    if scenario == "title":
        title_checksum = str(checksum(expected_splash_rgb("title", 1, 0)))
        first_frame = next(line for line in lines if line.startswith("frame "))
        if first_frame.split()[2] != title_checksum:
            raise SystemExit("first frame shown in title scenario was not the title splash")
    if scenario == "death":
        death_checksum = str(checksum(expected_splash_rgb("death", 1, 1)))
        title_checksum = str(checksum(expected_splash_rgb("title", 1, 1)))
        frame_hashes = [line.split()[2] for line in lines if line.startswith("frame ")]
        if frame_hashes[1:] != [death_checksum, title_checksum]:
            raise SystemExit(f"death scenario splashes mismatch: {frame_hashes}")
    heap = next(line for line in lines if line.startswith("heap\t")).split("\t")
    print(
        f"the {scenario} scenario checked: "
        f"{heap[1]} bytes free before, never under {heap[2]} during, {heap[3]} after"
    )


BOOT_INIT = """
import gc
import os
import sys

class LauncherExit(Exception):
    pass

class ButtonsModule:
    BTN_HOME = 0
    BTN_MENU = 1
    BTN_START = 2
    BTN_SELECT = 7
    BTN_ACCEPT = 3
    BTN_A = 3
    BTN_BACK = 4
    BTN_B = 4
    BTN_LEFT = 8
    BTN_PRESS = 9
    BTN_DOWN = 10
    BTN_UP = 11
    BTN_RIGHT = 12

class DisplayModule:
    def width(self):
        return 320
    def height(self):
        return 240
    def orientation(self, angle=0):
        return 0
    def drawFill(self, color):
        pass
    def drawRaw(self, data, x, y, width, height):
        assert type(data) in (bytes, bytearray)
        assert len(data) == width * height * 3
    def flush(self):
        pass

polls = 0
class Mch22Module:
    def lcd_mode(self, fpga):
        assert fpga is False
    def buttons(self):
        global polls
        polls += 1
        return (1 << 0) if polls >= 3 else 0
    def get_brightness(self):
        return 200
    def set_brightness(self, value):
        pass
    def exit_python(self):
        raise LauncherExit()

sys.modules["buttons"] = ButtonsModule
sys.modules["display"] = DisplayModule()
sys.modules["mch22"] = Mch22Module()
sys.path.append(%(apps_dir)s)

try:
    import badgeon
except LauncherExit:
    pass
else:
    raise SystemExit("badgeon/__init__.py returned without calling exit_python()")

assert os.getcwd() == %(app_dir)s, os.getcwd()
gc.collect()
print(gc.mem_free())
"""


def check_boot(interpreter: str) -> int:
    with tempfile.TemporaryDirectory(prefix="badgeon-mch-boot-") as root_str:
        apps_dir = pathlib.Path(root_str) / "apps" / "python"
        app_dir = apps_dir / "badgeon"
        app_dir.mkdir(parents=True)
        for name in ("game.py", "level.py", "render.py", "tiles.py"):
            shutil.copy(ROOT / "src" / name, app_dir / name)
        for screen in render.SPLASH_SCREENS:
            shutil.copy(ROOT / "src" / f"{screen}.gs8", app_dir / f"{screen}.gs8")
        for name in ("__init__.py", "mch2022.py", "metadata.json"):
            shutil.copy(ROOT / "mch2022" / name, app_dir / name)

        code = BOOT_INIT % {
            "apps_dir": repr(str(apps_dir)),
            "app_dir": repr(str(app_dir.resolve())),
        }
        completed = subprocess.run(
            [interpreter, "-X", f"heapsize={BOOT_HEAP_SIZE}", "-c", code],
            capture_output=True,
            text=True,
            check=False,
            cwd="/",
        )
        if completed.returncode != 0:
            raise SystemExit(
                "boot via mch2022/__init__.py failed:\n"
                + completed.stderr.strip()
                + completed.stdout.strip()
            )
        free = int(completed.stdout.strip().splitlines()[-1])
        if free < LEAST_FREE_HEAP:
            raise SystemExit(
                f"only {free} bytes stayed free after booting in {BOOT_HEAP_SIZE}"
            )
        return free


def main() -> None:
    interpreter = sys.argv[1] if len(sys.argv) > 1 else "micropython"
    directory = pathlib.Path(tempfile.mkdtemp(prefix="badgeon-mch-check-"))
    try:
        for screen in render.SPLASH_SCREENS:
            shutil.copy(ROOT / "src" / f"{screen}.gs8", directory / f"{screen}.gs8")

        free = check_boot(interpreter)
        print(
            f"MCH2022 package boots from / via __init__.py in a {BOOT_HEAP_SIZE} heap, "
            f"{free} bytes free"
        )
        check_frames(run_board(interpreter, "frames", directory))
        for scenario in SCENARIOS:
            check_scenario(scenario, run_board(interpreter, scenario, directory))
    finally:
        shutil.rmtree(directory)


main()
