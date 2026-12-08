"""Run the MCH2022 front end inside a MicroPython interpreter on fake hardware.

tools/check_mch2022_micropython.py runs this script once per scenario.
mch2022/mch2022.py expects BadgePython's display, buttons, and mch22
modules and an ESP-IDF FATFS filesystem whose os.rename() refuses to
overwrite an existing file. This script provides stand-ins for those
and logs every display update, backlight change, save check, and exit.
"""

import gc
import os
import sys

sys.path.insert(0, "src")
sys.path.insert(0, "mch2022")
sys.path.insert(0, "tools")

WIDTH = 320
HEIGHT = 240
GAME_WIDTH = 296
GAME_HEIGHT = 128
GAME_X = (WIDTH - GAME_WIDTH) // 2
GAME_Y = (HEIGHT - GAME_HEIGHT) // 2
SEED = 20241208
FLUSH_MS = 20
DEFAULT_BRIGHTNESS = 200


class LauncherExit(Exception):
    """Raised when mch22.exit_python() returns to the MCH2022 launcher."""


class Clock:
    """Simulated millisecond clock that advances on sleeps and display flushes."""

    def __init__(self):
        self.now = 0
        self.presses = []
        self.look_at_save = None
        self.depth_saved = None

    def press(self, at, name, duration=40):
        self.presses.append((at, at + duration, name))

    def mask(self):
        active = 0
        for start, end, name in self.presses:
            if start <= self.now < end:
                active |= 1 << BUTTON_IDS[name]
        return active

    def ticks_ms(self):
        return self.now

    def ticks_diff(self, later, earlier):
        return later - earlier

    def sleep_ms(self, milliseconds):
        self.pass_time(milliseconds)

    def pass_time(self, milliseconds):
        self.now += milliseconds
        if self.look_at_save is not None and self.now >= self.look_at_save:
            self.look_at_save = None
            with open("save.json") as file:
                text = file.read()
            self.depth_saved = int(text.split('"depth": ')[1].split(",")[0])


clock = Clock()

BUTTON_IDS = {
    "HOME": 0,
    "MENU": 1,
    "START": 2,
    "BACK": 4,
    "B": 4,
    "ACCEPT": 3,
    "A": 3,
    "SELECT": 7,
    "LEFT": 8,
    "PRESS": 9,
    "DOWN": 10,
    "UP": 11,
    "RIGHT": 12,
}


class ButtonsModule:
    BTN_HOME = BUTTON_IDS["HOME"]
    BTN_MENU = BUTTON_IDS["MENU"]
    BTN_START = BUTTON_IDS["START"]
    BTN_SELECT = BUTTON_IDS["SELECT"]
    BTN_ACCEPT = BUTTON_IDS["ACCEPT"]
    BTN_A = BUTTON_IDS["A"]
    BTN_BACK = BUTTON_IDS["BACK"]
    BTN_B = BUTTON_IDS["B"]
    BTN_LEFT = BUTTON_IDS["LEFT"]
    BTN_PRESS = BUTTON_IDS["PRESS"]
    BTN_DOWN = BUTTON_IDS["DOWN"]
    BTN_UP = BUTTON_IDS["UP"]
    BTN_RIGHT = BUTTON_IDS["RIGHT"]


log = []
brightness = DEFAULT_BRIGHTNESS
capture_raw = False
last_raw = None
least_free = 2**30


def free_heap():
    global least_free
    gc.collect()
    least_free = min(least_free, gc.mem_free())


def checksum(data):
    total = 5381
    for byte in data:
        total = (total * 33 + byte) & 0xFFFFFFFF
    return total


class DisplayModule:
    def __init__(self):
        self.angle = 0
        self.fb = bytearray(GAME_WIDTH * GAME_HEIGHT * 3)
        self.dirty = False

    def width(self):
        return WIDTH

    def height(self):
        return HEIGHT

    def orientation(self, angle=None):
        if angle is not None:
            if angle != 0:
                raise SystemExit("unexpected orientation: %r" % (angle,))
            self.angle = angle
            log.append("orientation %d" % angle)
        return self.angle

    def drawFill(self, color):
        log.append("fill 0x%06x" % color)

    def drawRaw(self, data, x, y, width, height):
        if type(data) not in (bytes, bytearray):
            raise SystemExit("drawRaw requires bytes or bytearray, got %s" % type(data))
        if (
            x != GAME_X
            or width != GAME_WIDTH
            or y < GAME_Y
            or height <= 0
            or y + height > GAME_Y + GAME_HEIGHT
        ):
            raise SystemExit("unexpected drawRaw geometry: %r" % ((x, y, width, height),))
        if len(data) != width * height * 3:
            raise SystemExit("unexpected drawRaw length: %d" % len(data))
        offset = (y - GAME_Y) * GAME_WIDTH * 3
        self.fb[offset : offset + len(data)] = data
        self.dirty = True

    def flush(self):
        global last_raw
        free_heap()
        clock.pass_time(FLUSH_MS)
        if self.dirty:
            if capture_raw:
                last_raw = self.fb
            log.append("frame %d %d" % (clock.now - FLUSH_MS, checksum(self.fb)))
            self.dirty = False
        else:
            log.append("flush %d" % (clock.now - FLUSH_MS))


class Mch22Module:
    def lcd_mode(self, fpga):
        if fpga is not False:
            raise SystemExit("expected mch22.lcd_mode(False), got %r" % (fpga,))
        log.append("lcd_mode False")

    def buttons(self):
        free_heap()
        return clock.mask()

    def get_brightness(self):
        return brightness

    def set_brightness(self, value):
        global brightness
        brightness = value
        log.append("brightness %d %d" % (value, clock.now))

    def exit_python(self):
        log.append("exit %d" % clock.now)
        raise LauncherExit()


class Random:
    def getrandbits(self, bits):
        return SEED


sys.modules["buttons"] = ButtonsModule
sys.modules["display"] = DisplayModule()
sys.modules["mch22"] = Mch22Module()

import framebuf  # noqa: E402
import game  # noqa: E402
import mch2022  # noqa: E402
import render  # noqa: E402
import render_frames  # noqa: E402


class FatFsOs:
    """Wrap os so rename() raises EEXIST when destination exists, matching ESP-IDF FATFS."""

    listdir = os.listdir
    remove = os.remove
    chdir = os.chdir
    getcwd = os.getcwd
    stat = os.stat

    @staticmethod
    def rename(old, new):
        if new in os.listdir():
            raise OSError(17)
        os.rename(old, new)


mch2022.os = FatFsOs()
mch2022.time = clock
mch2022.random = Random()


def print_bytes(name, data):
    print("%s\t" % name, end="")
    for start in range(0, len(data), 4096):
        print(data[start : start + 4096].hex(), end="")
    print()


def check_frames():
    global capture_raw
    capture_raw = True
    disp = mch2022.Display()
    for screen, depth, best in (("title", 1, 0), ("death", 1, 1), ("victory", 8, 8)):
        disp.show_splash(screen, depth, best)
        print_bytes("splash %s %d %d" % (screen, depth, best), last_raw)

    state = render_frames.fixed_game()
    disp.show_frame(state)
    print_bytes("frame start", last_raw)
    for name, actions in (("walk", render_frames.WALK[:70]), ("end", render_frames.WALK[70:])):
        for action in actions:
            state.step(action)
        disp.show_frame(state)
        print_bytes("frame %s" % name, last_raw)
    del disp
    gc.collect()
    print("heap\t%d" % least_free)


def expect(condition, what):
    if not condition:
        raise SystemExit(what)


def write_files(run_text, best=0):
    with open("save.json", "w") as file:
        file.write(run_text)
    with open("best.txt", "w") as file:
        file.write("%d\n" % best)


def saved_run():
    files = os.listdir()
    best = 0
    if "best.txt" in files:
        with open("best.txt") as file:
            best = int(file.readline())
    if "save.json" not in files:
        return best, None
    with open("save.json") as file:
        text = file.read()
    return best, game.Game.load(text) if text else None


def start_badge():
    global brightness, capture_raw, last_raw, least_free
    del log[:]
    brightness = DEFAULT_BRIGHTNESS
    capture_raw = False
    sys.modules["display"].dirty = False
    last_raw = None
    least_free = 2**30
    gc.collect()
    free_before = gc.mem_free()
    try:
        mch2022.main()
    except LauncherExit:
        pass
    else:
        raise SystemExit("mch2022.main() returned without calling mch22.exit_python()")
    gc.collect()
    for entry in log:
        print(entry)
    print("heap\t%d\t%d\t%d" % (free_before, least_free, gc.mem_free()))


MCH_ACTIONS = {
    "UP": game.UP,
    "DOWN": game.DOWN,
    "LEFT": game.LEFT,
    "RIGHT": game.RIGHT,
    "A": game.ACTION,
    "B": game.ACTION,
    "PRESS": game.ACTION,
    "START": game.ACTION,
}

PRESSES = {
    "title": ((100, "A"), (400, "UP"), (700, "DOWN"), (1000, "HOME")),
    "resume": ((100, "RIGHT"), (400, "A"), (700, "MENU")),
    "hold": (
        # Short tap (< INITIAL_REPEAT_MS) moves once; long hold repeats at 250ms then 140ms.
        (100, "RIGHT", 80),
        (400, "LEFT", 550),
        # Pressing A while DOWN is held cancels directional repeat.
        (1100, "DOWN", 400),
        (1200, "A", 60),
        (1700, "HOME", 40),
    ),
    "stairs": ((100, "A", 600), (900, "HOME", 40)),
    "idle": (
        (mch2022.IDLE_MS + 5000, "B", 40),
        (mch2022.IDLE_MS + 6000, "DOWN", 40),
        (mch2022.IDLE_MS + 7000, "HOME", 40),
    ),
    "death": ((100, "A", 1100), (1500, "B", 40), (2000, "HOME", 40)),
    "recover": ((100, "LEFT"), (400, "HOME")),
    "corrupt_tmp": ((100, "HOME"),),
}

OUTCOMES = {
    "title": (("UP", "DOWN"), 1, 3, 0, True),
    "resume": (("RIGHT", "A"), 0, 3, 0, True),
    "hold": (("RIGHT", "LEFT", "LEFT", "LEFT", "DOWN", "A"), 0, 7, 0, True),
    "stairs": (("A",), 0, 2, 0, True),
    "idle": (("DOWN",), 0, 2, 0, True),
    "death": ((), 1, 1, 1, False),
    "recover": (("LEFT",), 0, 2, 4, True),
    "corrupt_tmp": ((), 1, 0, 0, False),
}


def check_scenario(name):
    if name == "title":
        expect("save.json" not in os.listdir(), "unexpected save before title scenario")
    elif name == "resume":
        with open("save.json.tmp", "w") as file:
            file.write('{"player": [1')
        with open("best.txt.tmp", "w") as file:
            file.write("9")
    elif name == "hold":
        write_files(render_frames.fixed_game().save())
    elif name == "stairs":
        on_stairs = game.Game(SEED)
        on_stairs.player = list(on_stairs.level.exit_position)
        write_files(on_stairs.save())
        clock.look_at_save = 500
    elif name == "idle":
        write_files(game.Game(SEED).save())
    elif name == "death":
        dying = game.Game(SEED)
        dying.hp = 1
        monster = dying.monsters[0]
        monster[2] = dying.player[0] + 1
        monster[3] = dying.player[1]
        write_files(dying.save())
    elif name == "recover":
        # Simulate power loss right after removing the real files before rename.
        for filename in ("save.json", "best.txt"):
            if filename in os.listdir():
                os.remove(filename)
        with open("save.json.tmp", "w") as file:
            file.write(game.Game(SEED).save())
        with open("best.txt.tmp", "w") as file:
            file.write("4\n")
    elif name == "corrupt_tmp":
        for filename in ("save.json", "save.json.tmp", "best.txt", "best.txt.tmp"):
            if filename in os.listdir():
                os.remove(filename)
        with open("save.json.tmp", "w") as file:
            file.write('{"player": [1')

    for press in PRESSES[name]:
        clock.press(*press)

    before = saved_run()

    start_badge()

    moves, expected_splashes, expected_frames, expected_best, expect_save = OUTCOMES[name]
    frames = [entry for entry in log if entry.startswith("frame ")]
    if name == "death":
        # Death scenario renders: 1 dungeon frame + death splash + title splash = 3 drawRaw frames.
        expected_total_raw = expected_frames + expected_splashes + 1
    else:
        expected_total_raw = expected_frames + expected_splashes
    expect(
        len(frames) == expected_total_raw,
        "%s rendered %d frames, expected %d" % (name, len(frames), expected_total_raw),
    )

    if name == "stairs":
        expect(
            clock.depth_saved == 2,
            "stairs scenario saved depth %r at 500ms, expected 2" % (clock.depth_saved,),
        )
    if name == "idle":
        expect(
            "brightness 0 %d" % (mch2022.IDLE_MS + 20) in log
            or any(entry.startswith("brightness 0 ") for entry in log),
            "idle scenario did not dim backlight",
        )
        expect(
            any(entry.startswith("brightness %d " % DEFAULT_BRIGHTNESS) for entry in log),
            "idle scenario did not restore backlight brightness",
        )
        expect(brightness == DEFAULT_BRIGHTNESS, "backlight stayed dimmed after wake")

    expect(
        not [fn for fn in os.listdir() if fn.endswith(mch2022.TEMPORARY_ENDING)],
        "temporary file left behind: %r" % (os.listdir(),),
    )

    saved_best, saved_state = saved_run()
    expect(saved_best == expected_best, "best was %d, expected %d" % (saved_best, expected_best))
    if expect_save:
        if name in ("title", "recover"):
            run = game.Game(SEED)
        else:
            expect(before[1] is not None, "no run saved before %s" % name)
            run = before[1]
        for button in moves:
            run.step(MCH_ACTIONS[button])
        expect(saved_state is not None, "save missing after %s" % name)
        expect(
            saved_state.save() == run.save(),
            "saved state mismatch in %s:\n%s\n%s" % (name, saved_state.save(), run.save()),
        )
    else:
        expect(saved_state is None, "unexpected save.json after %s" % name)

    print("start %s checked" % name)


def main():
    global clock
    if len(sys.argv) < 3:
        raise SystemExit("give a scenario and a working directory")
    scenario = sys.argv[1]
    if scenario != "frames" and scenario not in PRESSES:
        raise SystemExit("unknown scenario %s" % scenario)
    os.chdir(sys.argv[2])
    clock = Clock()
    mch2022.time = clock
    if scenario == "frames":
        check_frames()
    else:
        check_scenario(scenario)


main()
