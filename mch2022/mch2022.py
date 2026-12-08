"""The front end of the MCH2022 badge: LCD display, buttons, saves and the flow of screens.

__init__.py calls main() when the MCH2022 launcher starts the app. Nothing
here knows the rules of the game: it turns button presses into actions for
game, draws a run with render into the LCD framebuffer, and keeps the run
and the best depth reached in files in the app directory so a run resumes
after exiting to the launcher or idling.

Both save files are written to a temporary file first and renamed into
place. BadgePython's FATFS VFS refuses os.rename() when the destination
already exists (OSError EEXIST), so write() falls back to removing the
destination and retrying the rename, and load() recovers from a .tmp file
if a power cut happened between remove and rename.
"""

import os
import random
import time

import buttons
import display
import framebuf
import mch22

import game
import render

# Action returned when the player presses Home or Menu to return to the
# MCH2022 launcher.
QUIT = -1

# Button mappings in priority order: Home and Menu exit first so an
# accidental move never blocks leaving the app; the D-pad moves; A, B,
# joystick press and Start act.
BUTTONS = (
    (buttons.BTN_HOME, QUIT),
    (buttons.BTN_MENU, QUIT),
    (buttons.BTN_UP, game.UP),
    (buttons.BTN_DOWN, game.DOWN),
    (buttons.BTN_LEFT, game.LEFT),
    (buttons.BTN_RIGHT, game.RIGHT),
    (buttons.BTN_A, game.ACTION),
    (buttons.BTN_B, game.ACTION),
    (buttons.BTN_PRESS, game.ACTION),
    (buttons.BTN_START, game.ACTION),
)

REPEATABLE_ACTIONS = (game.UP, game.DOWN, game.LEFT, game.RIGHT)
ACTION_MASKS = {}
for _index, (_, _action) in enumerate(BUTTONS):
    if _action in REPEATABLE_ACTIONS:
        ACTION_MASKS[_action] = ACTION_MASKS.get(_action, 0) | (1 << _index)

# Buttons are read every POLL_MS milliseconds and count once a reading
# stays steady for DEBOUNCE_POLLS polls.
POLL_MS = 10
DEBOUNCE_POLLS = 2

# Because the LCD updates quickly, holding a direction waits
# INITIAL_REPEAT_MS before its first repeated step and REPEAT_MS between
# further steps.
INITIAL_REPEAT_MS = 250
REPEAT_MS = 140

# After this long without input the run is saved and the backlight turns
# off until a button wakes it.
IDLE_MS = 2 * 60 * 1000

SAVE_NAME = "save.json"
BEST_NAME = "best.txt"
TEMPORARY_ENDING = ".tmp"

# Expand one MONO_HLSB byte (eight horizontal pixels, MSB leftmost, set
# bit black) into 24 RGB888 bytes matching tools/play.py.
MONO_RGB_ROWS = tuple(
    b"".join(
        b"\xff\xff\xff" if (byte & (1 << bit)) == 0 else b"\x00\x00\x00"
        for bit in range(7, -1, -1)
    )
    for byte in range(256)
)
GREY_RGB = tuple(bytes((value, value, value)) for value in range(256))

# Number of pixel rows blitted per display.drawRaw() call so conversion keeps
# temporary buffers small and fast in BadgePython.
STRIP_ROWS = 16


class Display:
    """The 320x240 LCD and the reusable buffers for rendering the 296x128 game view."""

    def __init__(self):
        mch22.lcd_mode(False)
        display.orientation(0)
        self.x = (display.width() - render.WIDTH) // 2
        self.y = (display.height() - render.HEIGHT) // 2
        self.frame = bytearray(render.WIDTH * render.HEIGHT // 8)
        self.landscape = framebuf.FrameBuffer(
            self.frame, render.WIDTH, render.HEIGHT, framebuf.MONO_HLSB
        )
        self.grey = bytearray(render.WIDTH * render.HEIGHT)
        self.landscape_grey = framebuf.FrameBuffer(
            self.grey, render.WIDTH, render.HEIGHT, framebuf.GS8
        )
        display.drawFill(0x000000)
        display.flush()

    def _push_strips(self, source, row_width, table):
        for row in range(0, render.HEIGHT, STRIP_ROWS):
            rows = min(STRIP_ROWS, render.HEIGHT - row)
            start = row * row_width
            end = start + rows * row_width
            strip = b"".join([table[source[index]] for index in range(start, end)])
            display.drawRaw(strip, self.x, self.y + row, render.WIDTH, rows)
        display.flush()

    def show_frame(self, state):
        """Draw the game state and push its centered RGB frame to the LCD."""
        render.draw(self.landscape, state)
        self._push_strips(self.frame, render.WIDTH // 8, MONO_RGB_ROWS)

    def show_splash(self, screen, depth, best):
        """Show a greyscale splash screen from <screen>.gs8 with its text column."""
        with open(screen + ".gs8", "rb") as file:
            # The first four bytes are the big-endian width and height.
            file.seek(4)
            file.readinto(self.grey)
        render.splash(self.landscape_grey, screen, depth, best)
        self._push_strips(self.grey, render.WIDTH, GREY_RGB)


class Buttons:
    """The MCH2022 buttons, read in one mask call and debounced by polling."""

    def __init__(self):
        self.pressed = 0
        self.reading = 0
        self.steady = 0

    def read(self):
        """Return the active buttons as one bit each, in the order of BUTTONS."""
        mask = mch22.buttons()
        reading = 0
        for index, (button, _) in enumerate(BUTTONS):
            if mask & (1 << button):
                reading |= 1 << index
        return reading

    def poll(self):
        """Read once and return the debounced mask, or None while contacts settle."""
        reading = self.read()
        if reading == self.reading:
            self.steady += 1
        else:
            self.reading = reading
            self.steady = 0
        return reading if self.steady >= DEBOUNCE_POLLS else None

    def consume(self, reading):
        """Return the action of a newly pressed button in reading, or None."""
        pressed = reading & ~self.pressed
        self.pressed = reading
        for index, (_, action) in enumerate(BUTTONS):
            if pressed & (1 << index):
                return action
        return None


def write(name, text):
    """Write text to name via a temporary file, handling non-overwriting rename."""
    temporary = name + TEMPORARY_ENDING
    with open(temporary, "w") as file:
        file.write(text)
    try:
        os.rename(temporary, name)
    except OSError:
        if name in os.listdir():
            os.remove(name)
            os.rename(temporary, name)
        else:
            raise


def save(state):
    """Write the run, when it is one in progress, to its file."""
    if state is not None and state.status == game.PLAYING:
        write(SAVE_NAME, state.save())


def forget_run():
    """Remove any saved run and temporary save file."""
    files = os.listdir()
    for name in (SAVE_NAME, SAVE_NAME + TEMPORARY_ENDING):
        if name in files:
            os.remove(name)


def save_best(best):
    write(BEST_NAME, "%d\n" % best)


def _parse_best(text, from_tmp):
    if from_tmp and not text.endswith("\n"):
        raise ValueError("incomplete best depth")
    return int(text.strip())


def _parse_save(text, from_tmp):
    return game.Game.load(text)


def _read_value(name, parser):
    """Read and parse name, recovering from a complete .tmp file only if name is missing."""
    files = os.listdir()
    temporary = name + TEMPORARY_ENDING
    if name in files:
        if temporary in files:
            os.remove(temporary)
        with open(name) as file:
            text = file.read()
        return parser(text, False) if text.strip() else None
    if temporary in files:
        with open(temporary) as file:
            text = file.read()
        try:
            value = parser(text, True) if text.strip() else None
        except ValueError:
            os.remove(temporary)
            return None
        if value is not None:
            os.rename(temporary, name)
        else:
            os.remove(temporary)
        return value
    return None


def load():
    """Return the best depth and the run to carry on, which is None without a saved run."""
    best = _read_value(BEST_NAME, _parse_best) or 0
    state = _read_value(SAVE_NAME, _parse_save)
    return best, state


class Badge:
    """The badge running the game: LCD display, buttons, saves and run loop."""

    def __init__(self):
        self.display = Display()
        self.buttons = Buttons()
        self.best, self.state = load()
        self.held_action = None
        self.held_since = 0
        self.repeat_delay = INITIAL_REPEAT_MS

    def _sleep_until_press(self):
        """Dim the backlight while idle and wait for a button press to wake."""
        brightness = mch22.get_brightness()
        if brightness > 0:
            mch22.set_brightness(0)
        try:
            while True:
                reading = self.buttons.poll()
                if reading is not None:
                    action = self.buttons.consume(reading)
                    if action is not None:
                        return action
                time.sleep_ms(POLL_MS)
        finally:
            if brightness > 0:
                mch22.set_brightness(brightness)

    def wait(self, allow_repeat=False):
        """Wait for a button press or directional hold repeat and return its action."""
        if not allow_repeat:
            self.held_action = None
        idle_since = time.ticks_ms()
        while True:
            now = time.ticks_ms()
            reading = self.buttons.poll()
            if reading is not None:
                action = self.buttons.consume(reading)
                if action is not None:
                    if action in REPEATABLE_ACTIONS and allow_repeat:
                        self.held_action = action
                        self.held_since = now
                        self.repeat_delay = INITIAL_REPEAT_MS
                    else:
                        self.held_action = None
                    return action
                if self.held_action is not None:
                    if reading != ACTION_MASKS[self.held_action]:
                        self.held_action = None
                    elif time.ticks_diff(now, self.held_since) >= self.repeat_delay:
                        self.held_since = now
                        self.repeat_delay = REPEAT_MS
                        return self.held_action
            if time.ticks_diff(now, idle_since) >= IDLE_MS:
                self.held_action = None
                save(self.state)
                if self._sleep_until_press() == QUIT:
                    return QUIT
                idle_since = time.ticks_ms()
            time.sleep_ms(POLL_MS)

    def run(self):
        """Play runs until the player returns to the launcher with Home or Menu."""
        while True:
            if self.state is None:
                self.display.show_splash("title", 1, self.best)
                if self.wait(allow_repeat=False) == QUIT:
                    mch22.exit_python()
                    return
                self.state = game.Game(random.getrandbits(30))
            while self.state.status == game.PLAYING:
                self.display.show_frame(self.state)
                depth = self.state.depth
                action = self.wait(allow_repeat=True)
                if action == QUIT:
                    save(self.state)
                    mch22.exit_python()
                    return
                self.state.step(action)
                if self.state.depth != depth:
                    save(self.state)
            if self.state.status != game.PLAYING:
                self.best = max(self.best, self.state.deepest)
                save_best(self.best)
                forget_run()
                screen = "victory" if self.state.status == game.WON else "death"
                self.display.show_splash(screen, self.state.deepest, self.best)
                action = self.wait(allow_repeat=False)
                self.state = None
                if action == QUIT:
                    mch22.exit_python()
                    return


def main():
    """Start the game on the MCH2022 badge."""
    Badge().run()
