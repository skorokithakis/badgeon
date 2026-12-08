# Badgeon

A small roguelike for the [Pimoroni Badger 2040 W](https://shop.pimoroni.com/products/badger-2040-w)
e-ink badge and the [MCH2022 badge](https://badge.team/docs/badges/mch2022/),
written in MicroPython.

> [!NOTE]
> The badge code is complete, but it has had little testing on real
> hardware yet. The refresh speed may need a change.

![Title screen](docs/title.png)

![Gameplay](docs/gameplay.png)

Go down eight levels of random rooms and corridors, pick up swords, shields
and hearts to grow stronger, and take the Amulet from the boss that guards
the bottom level. Death is permanent. The game is turn-based, so the
e-ink screen is fast enough: it uses
[antirez's UC8151 driver](https://github.com/antirez/uc8151_micropython)
for quick updates that usually do not flicker, and shows the title and ending screens in
greyscale.

On battery, the badge saves the game and turns itself off after two minutes
without input. The screen keeps the last image, and any button resumes the
game where you left it.

## Controls

### Badger 2040 W

| Button    | Action                                                                |
|-----------|-----------------------------------------------------------------------|
| Up / Down | Move up or down                                                       |
| A / B     | Move left or right                                                    |
| C         | Go down the stairs, drink a potion if you are hurt, or wait a turn    |

Walk into a monster to attack it. Hold a move button to keep walking, one
step per screen refresh.

### MCH2022 badge

| Button          | Action                                                                |
|-----------------|-----------------------------------------------------------------------|
| D-pad           | Move or attack                                                        |
| A / B / Start   | Go down the stairs, drink a potion if you are hurt, or wait a turn    |
| Home / Menu     | Save the run in progress and return to the launcher                   |

Hold a D-pad direction to keep walking. On battery or idle for two minutes,
the run is saved and the backlight dims until a button is pressed.

## Play on the desktop

The desktop version draws exactly the pixels the badge shows. You need
[uv](https://docs.astral.sh/uv/):

    uv run tools/play.py

Arrow keys move, Space or Enter is the action, `N` starts a new run and
Escape quits.

## Install on the badge

### Badger 2040 W

1. Flash the official MicroPython firmware for the Pico W: download the
   `RPI_PICO_W` `.uf2` file from <https://micropython.org/download/RPI_PICO_W/>,
   hold BOOT while you plug in the badge, and copy the file to the `RPI-RP2`
   drive. This replaces Badger OS.
2. Copy the game to the badge, replacing `/dev/ttyACM<N>` with the badge's
   serial port:

       uvx mpremote connect /dev/ttyACM<N> cp src/*.py src/*.gs8 :

3. Press RESET.

To go back to Badger OS, flash the `...-with-badger-os.uf2` file from the
[Pimoroni releases](https://github.com/pimoroni/badger2040/releases) the same
way.

### MCH2022 badge

Badgeon runs under the stock MCH2022 BadgePython runtime (no firmware swap
needed; install Python from the Hatchery if it is not already on the badge).
Using [badgeteam/mch2022-tools](https://github.com/badgeteam/mch2022-tools):

1. Create the app directory on the badge's internal filesystem:

       python3 filesystem_create_directory.py /internal/apps/python/badgeon

2. Copy the shared game modules, assets, and MCH2022 front end into it:

       for f in src/game.py src/level.py src/render.py src/tiles.py src/*.gs8 mch2022/*; do
           python3 filesystem_push.py "$f" "/internal/apps/python/badgeon/$(basename "$f")"
       done

3. Return to the launcher (`python3 exit.py`) and launch **Badgeon**.

Badges running launcher firmware older than `2.0.1` use the legacy `fsoverbus` scripts instead (`python3 fsoverbus/webusb_fat_mkdir.py /flash/apps/python/badgeon` and `python3 fsoverbus/webusb_fat_push.py "$f" "/flash/apps/python/badgeon/$(basename "$f")"`).

## Development

See [docs/development.md](docs/development.md) for the desktop tools, the
MicroPython compatibility checks and the asset pipeline.

## License

Badgeon is licensed under the [GNU AGPLv3](LICENSE). It includes MIT-licensed
code from antirez and MicroPython; see [THIRD_PARTY.md](THIRD_PARTY.md).
