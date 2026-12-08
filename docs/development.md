# Development

Details for working on Badgeon: the desktop tools, the MicroPython checks, and how to flash and deploy the badge.

## Desktop tooling

The desktop tools and tests are managed by uv:

    uv sync
    uv run pytest

`tools/convert_assets.py` converts the PNGs under `assets/` into the
formats the board reads: `assets/tiles/*.png` into `src/tiles.py` and
`assets/splash/*.png` into `src/<name>.gs8`. Those generated files are
committed, so the board can be deployed without running the converter;
run it after changing anything under `assets/`:

    uv run tools/convert_assets.py

The code that runs on the board has to stay compatible with MicroPython,
which CPython tests alone cannot promise. `tools/check_level_micropython.py`
runs the level generator inside a real MicroPython interpreter and checks
every level it makes. It needs an interpreter that runs programs: mpy-cross
only compiles and never runs, so build the unix port instead. Its build
needs the git submodules, which a plain clone leaves empty:

    git clone https://github.com/micropython/micropython.git
    make -C micropython/ports/unix submodules
    make -C micropython/ports/unix
    micropython/ports/unix/build-standard/micropython -X heapsize=180k tools/check_level_micropython.py

The `heapsize` option shrinks the heap to roughly the size of the board's.

The game rules get the same treatment from `tools/check_game_micropython.py`,
which plays a few hundred turns, saving and loading the game as it goes:

    micropython/ports/unix/build-standard/micropython -X heapsize=180k tools/check_game_micropython.py

The drawing code gets it from `tools/check_render_micropython.py`, which
draws the same frames on CPython with the stand-in for `framebuf` and in
the unix build with the real one, and fails if any byte differs. The
window of `tools/play.py` only shows the badge's pixels if this passes:

    uv run tools/check_render_micropython.py micropython/ports/unix/build-standard/micropython

The badge front end gets it from `tools/check_badger_micropython.py`. It
runs `src/main.py` in the unix build on a fake board: fake pins, a fake
clock and a fake display bus under the real driver. It plays scenarios
(first start, resume, USB power, taking the stairs, death) and checks the
screens shown, the power pin and the saved files:

    uv run tools/check_badger_micropython.py micropython/ports/unix/build-standard/micropython

The MCH2022 front end gets the same treatment from
`tools/check_mch2022_micropython.py`, using `tools/mch2022_board.py` to
stand in for BadgePython's `display`, `buttons`, `mch22`, and
non-overwriting FATFS `os.rename()`:

    uv run tools/check_mch2022_micropython.py micropython/ports/unix/build-standard/micropython

`tools/play.py` opens a desktop window (pygame) that shows the game
scaled up three times, drawn by the same `src/render.py` as the badge
uses. Arrow keys move, space or enter is the action, `N` starts a new
run and Escape quits. A run in progress is saved after every turn and
resumed at the next start; the save and the best depth reached are kept
under `badgeon` in the desktop's data directory. Without a window, it can
write a frame to a PNG file instead:

    uv run tools/play.py
    uv run tools/play.py --screenshot title.png --screen title --best 4
    uv run tools/play.py --screenshot dungeon.png --seed 3 --turns 120

`tools/simulate.py` plays many runs with the scripted player and prints how
they ended, which is how the balance of the game is judged:

    uv run tools/simulate.py [runs]

## Flashing MicroPython for the Pico W

The Badger 2040 W is a Raspberry Pi Pico W with an e-paper display. The
game needs the official MicroPython firmware for the Pico W, not the
Pimoroni build that Badger OS comes with.

1. Download the `RPI_PICO_W` `.uf2` file from
   <https://www.micropython.org/download/RPI_PICO_W/>.
2. Hold the BOOT button on the back of the badge and plug in the USB cable.
   The board shows up as a USB drive named `RPI-RP2`.
3. Copy the `.uf2` file onto that drive. The board reboots into MicroPython
   and the drive disappears.

To enter bootloader mode again later, plug the board in while holding BOOT,
or run `machine.bootloader()` at the MicroPython prompt.

## Copying files onto the board

`mpremote` talks to the board over its USB serial port and is available
through uv. Every command below names the port explicitly with `connect`:
without that, `mpremote` picks the first serial device it finds, which may
not be the badge. Replace `/dev/ttyACM<N>` with the badge's port, and make
sure it is the badge before copying anything to it:

    uvx mpremote connect /dev/ttyACM<N> ls             # list files on the board
    uvx mpremote connect /dev/ttyACM<N> cp src/level.py :   # copy one file to the board's root

The game needs these files in the board's root: `badger.py`, `game.py`,
`level.py`, `render.py`, `tiles.py`, `uc8151.py`, `title.gs8`, `death.gs8`
and `victory.gs8`, and `main.py`, which the board runs at boot. Copying all
of the `.py` and `.gs8` files in `src/` puts them there (not `cp -r`, which would also copy the desktop's `__pycache__`):

    uvx mpremote connect /dev/ttyACM<N> cp src/*.py src/*.gs8 :
    uvx mpremote connect /dev/ttyACM<N> rm :save.json       # drop the run in progress; the best depth stays
    uvx mpremote connect /dev/ttyACM<N> rm :best.txt        # drop the best depth, which is a file of its own
    uvx mpremote connect /dev/ttyACM<N> run src/main.py     # run a file without copying it

Copying `main.py` does not run it. To start it, either press the badge's
RESET button or reset the board through `mpremote`, which runs `main.py`
again after it comes back:

    uvx mpremote connect /dev/ttyACM<N> reset

Do not use `soft-reset` for this. A soft reset that `mpremote` performs
skips `main.py` and only drops the board to the prompt.

## Testing on the hardware

Some things can only be checked on the badge itself:

1. On battery, the board stays on past boot.
2. The title picture and text stand upright, with the sidebar on the
   right. If they do not, change `FLIPS` in `src/badger.py`.
3. A dungeon refresh takes about a third of a second. Check that the map is
   legible, and how much ghosting there is after about 50 moves. The speed
   is set in `src/badger.py`.
4. A, B, Up and Down move the right way and C acts. A tap gives one move,
   and holding a move button walks one step per refresh. A button held
   down through the title, death or victory screen does nothing: each
   of them takes a press of its own.
5. Left alone for two minutes on battery, the board turns off and the
   picture stays on the screen.
6. At the next start, the same position comes back.
7. On USB, the badge stays on after two minutes, and a press continues the
   run.
8. Dying shows the death screen, and a press goes back to the title with
   the best depth kept.

If the board stops at boot because `save.json` or `best.txt` is damaged,
delete that file with the `rm` commands above.

## Restoring Badger OS

Flashing the Pimoroni "with Badger OS" image puts the factory software back:

1. Download `pimoroni-badger2040w-vX.Y.Z-micropython-with-badger-os.uf2`
   from the releases of <https://github.com/pimoroni/badger2040>.
2. Hold BOOT and plug in the badge, as when flashing MicroPython.
3. Copy the `.uf2` file onto the `RPI-RP2` drive.

## Deploying to the MCH2022 badge

The MCH2022 front end lives in `mch2022/` so `src/*.py` stays untouched for
the Badger 2040 W. With [badgeteam/mch2022-tools](https://github.com/badgeteam/mch2022-tools)
and a Python AppFS image installed from the Hatchery:

    python3 filesystem_create_directory.py /internal/apps/python/badgeon
    for f in src/game.py src/level.py src/render.py src/tiles.py src/*.gs8 mch2022/*; do
        python3 filesystem_push.py "$f" "/internal/apps/python/badgeon/$(basename "$f")"
    done
    python3 exit.py

The game keeps `save.json` and `best.txt` inside `/internal/apps/python/badgeon/`
(removing a damaged `save.json` or `best.txt` with `filesystem_remove.py`
clears a broken save without reinstalling the app). Badges still running
launcher firmware `< 2.0.1` use `mch2022-tools/fsoverbus/webusb_fat_mkdir.py`
and `mch2022-tools/fsoverbus/webusb_fat_push.py` targeting `/flash/apps/python/badgeon/`.

