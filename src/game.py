"""The rules of the roguelike: everything except drawing and input.

The Game class holds the state of one run, changes it one action at a time
with step, and can be written to a JSON string and loaded back from it.
Front ends read its attributes to draw the view and the sidebar.
"""

import binascii
import json

import level
from level import STAIRS, LAST_DEPTH, NO_ROOM, generate_level

# Actions. UP, DOWN, LEFT and RIGHT move or attack, ACTION depends on the
# situation, see Game.step. The order matches DIRECTIONS below.
UP = 0
DOWN = 1
LEFT = 2
RIGHT = 3
ACTION = 4
DIRECTIONS = ((0, -1), (0, 1), (-1, 0), (1, 0))

# How a run has ended. PLAYING means it has not ended.
PLAYING = 0
WON = 1
LOST = 2

# Monster kinds. Each entry is (tile name, display name, hit points, least
# damage, greatest damage, first depth, last depth). The tile name is the
# name of the monster's picture, see Game.tile_name. The display name is
# the monster's name in messages, six letters at most since the sidebar
# on the badge shows seven per line.
RAT = 0
GOBLIN = 1
SKELETON = 2
ORC = 3
DRAGON = 4
LICH = 5
MONSTERS = (
    ("rat", "Nibs", 4, 1, 3, 1, 3),
    ("goblin", "Snot", 7, 1, 3, 2, 5),
    ("skeleton", "Skin", 9, 2, 3, 3, 7),
    ("orc", "Gronk", 11, 2, 5, 5, 8),
    ("dragon", "Spicy", 18, 3, 5, LAST_DEPTH, LAST_DEPTH),
    ("lich", "Deado", 16, 3, 5, LAST_DEPTH, LAST_DEPTH),
)
BOSSES = (DRAGON, LICH)
WANDERING_KINDS = (RAT, GOBLIN, SKELETON, ORC)

# Powerups, which the name of their tile gives. Each adds to the player
# for the rest of the run: the sword raises the attack by SWORD_ATTACK,
# the shield the defence by SHIELD_DEFENCE, and the heart raises the
# greatest hit points and heals by HEART_HIT_POINTS.
SWORD = 0
SHIELD = 1
HEART = 2
POWERUPS = ("sword", "shield", "heart")
SWORD_ATTACK = 1
SHIELD_DEFENCE = 1
HEART_HIT_POINTS = 3

START_HIT_POINTS = 12
START_ATTACK = 1
START_DEFENCE = 0
# Damage is the attack plus the roll of a die with this many faces, for
# the player as well as for a monster, whose attack is its least damage.
DIE_FACES = 6
POTION_HEALING = 6

# Potions lying on each level: at least MIN_POTIONS, and at most one
# fewer than MIN_POTIONS + POTION_VARIETY.
MIN_POTIONS = 2
POTION_VARIETY = 2

# Monsters on a level: BASE_MONSTERS plus one for every DEPTHS_PER_MONSTER
# depths. Fewer than Rogue has, on a level much smaller than Rogue's.
DEPTHS_PER_MONSTER = 2
BASE_MONSTERS = 2
# A monster that cannot see the player wanders on this share of its turns.
WANDER_PERCENTAGE = 50

# The sidebar on the badge shows this many lines of this many characters.
# Its first STATISTICS_LINES lines are the player's state and the rest the
# message of the last turn.
SIDEBAR_LINES = 6
SIDEBAR_WIDTH = 7
STATISTICS_LINES = 4


class Random:
    """A random number generator whose whole state is one integer.

    The game cannot use the random module's global state, because that
    state cannot be read back, so a loaded game would go on with random
    numbers unrelated to the ones before the save. This generator is a
    xorshift: the state is shifted and exclusive-ored with itself, which
    is little code for a sequence long enough for any run.
    """

    MASK = 0x7FFFFFFF

    def __init__(self, state):
        # A state of zero is shifted and xored into zero forever.
        if state < 1 or state > self.MASK:
            raise ValueError("random state must be from 1 to %d" % self.MASK)
        self.state = state

    def below(self, count):
        """Return a random number from zero to count - 1."""
        state = self.state
        state ^= (state << 13) & self.MASK
        state ^= state >> 17
        state ^= (state << 5) & self.MASK
        self.state = state
        return state % count


def sign(number):
    if number > 0:
        return 1
    if number < 0:
        return -1
    return 0


def wrap(text, width, line_count):
    """Split text into lines of at most width characters, at its spaces.

    Lines beyond line_count are left out: the sidebar on the badge has a
    fixed number of lines, and a message that does not fit is cut short
    rather than made to scroll.
    """
    lines = []
    current = ""
    for word in text.split(" "):
        if current and len(current) + 1 + len(word) > width:
            lines.append(current)
            current = word
        elif current:
            current += " " + word
        else:
            current = word
    if current:
        lines.append(current)
    return lines[:line_count]


class Game:
    """The state of one run.

    Attributes for front ends:
        status: PLAYING, WON or LOST.
        message: a short sentence about the last turn, made of words of
            at most seven letters, and never longer than the two message
            lines of the sidebar. Empty until the first turn.
        depth: the level the player is on. deepest is the deepest level
            reached in the run, which is the score.
        hp, max_hit_points: the player's hit points.
        attack, defence: what the player adds to its damage roll and
            what it takes off a monster's damage.
        potions: healing potions the player holds.
        turns: number of turns played. Walking into a wall takes none.
        player: [x, y] of the player.
        level: the level.Level of the current level. Its cells and
            room_index say what is where, and exit_position is the stairs
            or, on the last level, the Amulet.
        revealed: bytearray saying for each cell, indexed like the level's
            cells, whether the player has seen it. A front end draws
            nothing for a cell that is not revealed.
        monsters: one [kind, hit points, x, y] per monster. A kind such
            as RAT indexes MONSTERS.
        potions_on_floor: one [x, y] per potion lying on the floor.
        powerup: [x, y, kind] of the level's powerup, or [] once it has
            been picked up. The kind indexes POWERUPS.

    tile_name, is_visible and sidebar give a front end all it needs to
    draw, without it having to know the rules.
    """

    def __init__(self, seed):
        # Adding one keeps a seed of zero, which a caller may well pass,
        # from being the one state the generator cannot start from.
        self.random = Random(seed % Random.MASK + 1)
        self.boss = BOSSES[self.random.below(len(BOSSES))]
        self.depth = 1
        self.deepest = 1
        self.max_hit_points = START_HIT_POINTS
        self.hp = START_HIT_POINTS
        self.attack = START_ATTACK
        self.defence = START_DEFENCE
        self.potions = 0
        self.turns = 0
        self.status = PLAYING
        self.message = ""
        # What the player did this turn and how many monsters attacked,
        # see _combine_message. They are reset on every turn that passes.
        self._turn_note = None
        self._hit_total = 0
        self._hit_count = 0
        self.level_seed = self.random.below(0x3FFFFFFF) + 1
        self._enter_level()

    # Placing a level.

    def _enter_level(self):
        # The level generator seeds the random module's global state from
        # a seed instead of taking numbers from the game's generator,
        # which is why it is given a seed here. Saving that seed is what
        # lets a loaded game rebuild the same level without the map
        # filling most of the save file.
        self.level = generate_level(self.depth, self.level_seed)
        self.player = list(self.level.player_start)
        self.revealed = bytearray(self.level.width * self.level.height)
        self.monsters = []
        self.potions_on_floor = []
        self.powerup = []

        for x, y in self.level.free_cells(MIN_POTIONS + self.random.below(POTION_VARIETY)):
            self.potions_on_floor.append([x, y])
        if self.depth < LAST_DEPTH:
            # The powerup must not lie under a potion: each call of
            # free_cells picks from all the free cells, so without the
            # reservation the two could land on the same cell, where
            # the potion would never be picked up.
            x, y = self.level.free_cells(1, self.potions_on_floor)[0]
            self.powerup = [x, y, self.random.below(len(POWERUPS))]
        if self.depth == LAST_DEPTH:
            # The boss gets its cell first, as it must stand next to the
            # Amulet: with the other monsters placed before it, they could
            # fill every cell around the Amulet and leave none for it.
            self._place_boss()
        self._place_monsters(BASE_MONSTERS + self.depth // DEPTHS_PER_MONSTER)
        self._reveal()

    def _place_monsters(self, wanted):
        # Monsters are kept out of the room the player starts in, so the
        # player always gets to look around before the first fight. A
        # small level may have fewer other cells than monsters, and the
        # ones left over then go anywhere, the start room included.
        start_room = self._room_of(self.player[0], self.player[1])
        spare = []
        taken = [monster[2:4] for monster in self.monsters]
        for x, y in self.level.free_cells(wanted, taken):
            if self._room_of(x, y) == start_room:
                spare.append((x, y))
            else:
                self.monsters.append(self._new_monster(x, y))
        for x, y in spare:
            self.monsters.append(self._new_monster(x, y))

    def _place_boss(self):
        # The boss guards the Amulet: it starts on a free cell next to it.
        # Some of the cells next to the Amulet are always floor, as the
        # Amulet lies in a room at least three cells wide and two high.
        amulet_x, amulet_y = self.level.exit_position
        for x, y in self.level.free_cells(self.level.width * self.level.height):
            if max(abs(x - amulet_x), abs(y - amulet_y)) == 1:
                self.monsters.append(self._new_monster(x, y, self.boss))
                return

    def boss_alive(self):
        """Tell whether the boss is still on the level."""
        for monster in self.monsters:
            if monster[0] == self.boss:
                return True
        return False

    def _room_of(self, x, y):
        return self.level.room_index[y * self.level.width + x]

    def _new_monster(self, x, y, kind=None):
        if kind is None:
            kinds = []
            for number in WANDERING_KINDS:
                if MONSTERS[number][5] <= self.depth <= MONSTERS[number][6]:
                    kinds.append(number)
            kind = kinds[self.random.below(len(kinds))]
        return [kind, MONSTERS[kind][2], x, y]

    def _descend(self):
        self.depth += 1
        self.deepest = max(self.deepest, self.depth)
        self.level_seed = self.random.below(0x3FFFFFFF) + 1
        self._enter_level()

    # One turn.

    def step(self, action):
        """Apply one action of the player, then let the monsters act.

        ACTION goes down the stairs when the player stands on them, else
        drinks a potion when the player is hurt and holds one, else waits.
        Walking into a wall takes no time, so the monsters do not act
        after it. An action after the run has ended changes nothing.
        """
        if self.status != PLAYING:
            return
        # The note belongs to this action alone. Left standing, it would
        # be joined to the attacks of a later turn, and a loaded game,
        # whose note is always fresh, would show another message there.
        self._turn_note = None
        if action == ACTION:
            self._act()
        elif 0 <= action < len(DIRECTIONS):
            self._move(action)
        else:
            raise ValueError("unknown action %d" % action)

    def _move(self, action):
        direction_x, direction_y = DIRECTIONS[action]
        x = self.player[0] + direction_x
        y = self.player[1] + direction_y
        monster = self.monster_at(x, y)
        if monster is not None:
            self._attack(monster)
            self._end_turn()
            return
        if self.level.cells[y * self.level.width + x] == level.WALL:
            return
        self.player[0] = x
        self.player[1] = y
        if self.level.has_amulet and self.level.exit_position == (x, y):
            if self.boss_alive():
                # The player may stand on the Amulet but not take it
                # while the boss lives. The turn passes all the same:
                # the boss can stand in a dead end off the Amulet's
                # cell, which is then the only cell to fight it from.
                self.message = MONSTERS[self.boss][1] + " guards"
                self._reveal()
                self._end_turn()
                return
            self.status = WON
            self.message = "you win"
            return
        self._pick_up(x, y)
        self._reveal()
        self._end_turn()

    def _pick_up(self, x, y):
        if self.powerup and self.powerup[0] == x and self.powerup[1] == y:
            kind = self.powerup[2]
            self.powerup = []
            self._note("found " + POWERUPS[kind], POWERUPS[kind])
            if kind == SWORD:
                self.attack += SWORD_ATTACK
            elif kind == SHIELD:
                self.defence += SHIELD_DEFENCE
            else:
                self.max_hit_points += HEART_HIT_POINTS
                self.hp = min(self.max_hit_points, self.hp + HEART_HIT_POINTS)
        elif [x, y] in self.potions_on_floor:
            self.potions_on_floor.remove([x, y])
            self.potions += 1
            self._note("found potion", "potion")

    def _act(self):
        x, y = self.player
        if self.level.cells[y * self.level.width + x] == STAIRS:
            self._descend()
            self.message = "stairs down"
            # The monsters of a new level do not get a turn before the
            # player has seen any of them.
            return
        if self.hp < self.max_hit_points and self.potions > 0:
            self.potions -= 1
            self.hp = min(self.max_hit_points, self.hp + POTION_HEALING)
            self.message = "heal " + str(self.hp)
            self._end_turn()
            return
        self.message = "wait"
        self._end_turn()

    def _attack(self, monster):
        damage = self.attack + self.random.below(DIE_FACES)
        monster[1] -= damage
        name = MONSTERS[monster[0]][1]
        dealt = str(damage)
        if monster[1] <= 0:
            self.monsters.remove(monster)
            # The player may be standing on the Amulet, held off it by
            # the boss until this blow: with the boss dead the Amulet is
            # taken at once, rather than after stepping off and on again.
            if self.level.has_amulet and tuple(self.player) == self.level.exit_position:
                if not self.boss_alive():
                    self.status = WON
                    self.message = "you win"
                    return
            self._note(name + " dies")
        else:
            self._note("hit " + name + " " + dealt, name + " " + dealt)

    def _note(self, full, compact=None):
        """Remember what the player did this turn, in a full and a short form.

        A monster attacking in the same turn must not erase it, so the
        message of the turn is put together from the note and the attacks
        once the monsters have acted, see _combine_message.
        """
        self._turn_note = (full, compact if compact is not None else full)
        self.message = full

    def _end_turn(self):
        # A run that has just been won is over: the monsters do not get
        # a last blow that could turn the win into a death.
        if self.status != PLAYING:
            return
        self.turns += 1
        self._hit_total = 0
        self._hit_count = 0
        player_x, player_y = self.player
        for monster in self.monsters:
            x, y = monster[2], monster[3]
            # A monster sees the player when the player could see it,
            # which is when they share a room or stand next to each other.
            if self.is_visible(x, y):
                if abs(player_x - x) + abs(player_y - y) == 1:
                    self._monster_attacks(monster)
                    if self.status == LOST:
                        return
                else:
                    self._chase(monster)
            elif self.random.below(100) < WANDER_PERCENTAGE:
                direction_x, direction_y = DIRECTIONS[self.random.below(4)]
                self._move_monster(monster, x + direction_x, y + direction_y)
        self._combine_message()

    def _combine_message(self):
        """Put the message of the turn together when the player and monsters both acted.

        The note of the player's own action and the attacks on it are
        joined when both fit on the two message lines of the sidebar. When
        they do not, the attacks are shortened to the damage alone, written
        "-3", and the note to its short form. The damage the player takes
        is always written that way here and never as the monster's name
        next to a number, which reads the same as the note "hit Nibs 3"
        shortened to "Nibs 3" and left it open who was hurt.
        """
        if self._turn_note is None or self._hit_count == 0:
            return
        lines = SIDEBAR_LINES - STATISTICS_LINES
        damage = "-%d" % self._hit_total
        for note in self._turn_note:
            message = note + " " + damage
            if len(wrap(message, SIDEBAR_WIDTH, lines + 1)) <= lines:
                self.message = message
                return
        # Even the shortest pair did not fit; it is shown cut short all
        # the same, as it still beats showing half of what happened.
        self.message = message

    def _monster_attacks(self, monster):
        least, greatest = MONSTERS[monster[0]][3:5]
        # A shield never makes a monster harmless: an attack always costs
        # at least one hit point, or a player with a shield would be safe
        # from the weakest monsters for the rest of the run.
        damage = max(1, least + self.random.below(greatest - least + 1) - self.defence)
        self.hp -= damage
        self._hit_total += damage
        self._hit_count += 1
        if self.hp <= 0:
            self.status = LOST
            self.message = "you die"
        elif self._turn_note is None:
            self.message = MONSTERS[monster[0]][1] + " hits " + str(damage)

    def _chase(self, monster):
        """Move a monster one cell towards the player.

        The wider gap is closed first, so a monster in a corridor walks
        straight. When that cell is taken the other gap is tried, and a
        monster with both blocked stays where it is.
        """
        distance_x = self.player[0] - monster[2]
        distance_y = self.player[1] - monster[3]
        if abs(distance_x) >= abs(distance_y):
            steps = ((sign(distance_x), 0), (0, sign(distance_y)))
        else:
            steps = ((0, sign(distance_y)), (sign(distance_x), 0))
        for direction_x, direction_y in steps:
            if (direction_x, direction_y) != (0, 0) and self._move_monster(
                monster, monster[2] + direction_x, monster[3] + direction_y
            ):
                return

    def _move_monster(self, monster, x, y):
        """Move a monster to a cell nothing else stands on, if it can.

        Returns False when the cell is rock, holds a monster or is the
        player's: a monster never moves onto the player, it attacks
        instead.
        """
        if self.level.cells[y * self.level.width + x] == level.WALL:
            return False
        if self.monster_at(x, y) is not None or (x == self.player[0] and y == self.player[1]):
            return False
        monster[2] = x
        monster[3] = y
        return True

    def monster_at(self, x, y):
        """Return the monster standing on a cell, or None."""
        for monster in self.monsters:
            if monster[2] == x and monster[3] == y:
                return monster
        return None

    # What the player sees.

    def is_visible(self, x, y):
        """Tell whether the player sees a cell right now.

        The cells next to the player are visible, and so is the room the
        player stands in, with the ring of cells around its floor: its
        walls, their corners and the doorways. Without the ring the walls
        would only ever be drawn as remembered, in the lighter shade, and
        the corners never visible at all, as the rule for closed corners
        below hides them. A cell diagonally next to the player is visible
        only when one of the two cells between is open, as the player
        could not walk the other way around a closed corner. As in Rogue,
        a monster is only ever drawn on a visible cell, since a corridor's
        walls hide the rooms beyond them.
        """
        player_x, player_y = self.player
        if max(abs(x - player_x), abs(y - player_y)) <= 1:
            # A cell next to the player's corner is only seen through an
            # open side: with rock on both sides between them, the corner
            # is a closed corner and hides the cell behind it, as it does
            # not let the player walk that way. The rule hides what could
            # stand behind the corner, not the rock of the corner itself:
            # a wall there is seen, or a corridor's bend would show grey
            # walls right next to the player. A hidden cell can still be
            # visible as part of the player's room, below.
            if (x - player_x) * (y - player_y) == 0:
                return True
            if not self._walkable(x, y):
                return True
            if self._walkable(x, player_y) or self._walkable(player_x, y):
                return True
        bounds = self._room_with_walls()
        if bounds is None:
            return False
        first_x, first_y, last_x, last_y = bounds
        return first_x <= x <= last_x and first_y <= y <= last_y

    def _walkable(self, x, y):
        return self.level.cells[y * self.level.width + x] != level.WALL

    def _room_with_walls(self):
        """Return the cells of the room the player stands in with the ring of cells around it, or None in a corridor.

        The cells are given as the least and the greatest x and y of the
        rectangle. The ring is part of the room for seeing and for
        revealing, so that the room is drawn with its outline. Rooms are
        placed with a cell of rock to spare on every side, so the larger
        rectangle always lies within the level.
        """
        room_number = self._room_of(self.player[0], self.player[1])
        if room_number == NO_ROOM:
            return None
        room_x, room_y, room_width, room_height = self.level.rooms[room_number]
        return room_x - 1, room_y - 1, room_x + room_width, room_y + room_height

    def tile_name(self, x, y):
        """Return the name of the tile to draw on a cell, or None.

        None means the player has not seen the cell, and a front end
        leaves it blank. A monster is only named on a cell the player
        sees right now; the rest of what the player has seen is drawn
        as it was last seen.
        """
        index = y * self.level.width + x
        if not self.revealed[index]:
            return None
        if self.is_visible(x, y):
            monster = self.monster_at(x, y)
            if monster is not None:
                return MONSTERS[monster[0]][0]
        if x == self.player[0] and y == self.player[1]:
            return "player"
        if self.powerup and self.powerup[0] == x and self.powerup[1] == y:
            return POWERUPS[self.powerup[2]]
        if [x, y] in self.potions_on_floor:
            return "potion"
        if self.level.has_amulet and self.level.exit_position == (x, y):
            return "amulet"
        cell = self.level.cells[index]
        if cell == STAIRS:
            return "stairs"
        if cell == level.WALL:
            return "wall"
        return "floor"

    def _reveal(self):
        """Reveal the cells next to the player, and the room they stand in with its walls."""
        player_x, player_y = self.player
        width = self.level.width
        for y in range(max(0, player_y - 1), player_y + 2):
            for x in range(max(0, player_x - 1), player_x + 2):
                # In a corridor, cells behind a closed corner stay
                # unseen, as in is_visible.
                if (x - player_x) * (y - player_y) == 0 or self.is_visible(x, y):
                    self.revealed[y * width + x] = 1
        bounds = self._room_with_walls()
        if bounds is None:
            return
        first_x, first_y, last_x, last_y = bounds
        for y in range(first_y, last_y + 1):
            row = y * width
            for x in range(first_x, last_x + 1):
                self.revealed[row + x] = 1

    def sidebar(self):
        """Return the sidebar as SIDEBAR_LINES lines of SIDEBAR_WIDTH characters.

        The first four lines are the player's state and the rest carry
        the message of the last turn, so every front end shows the same
        text without any of them knowing the rules. The potions are
        shortened to "pots", as "potion" leaves no room for a count of
        two digits within the line.
        """
        lines = [
            "hp%d/%d" % (self.hp, self.max_hit_points),
            "depth %d" % self.depth,
            "pots %d" % self.potions,
            "a%d d%d" % (self.attack, self.defence),
        ]
        lines += wrap(self.message, SIDEBAR_WIDTH, SIDEBAR_LINES - STATISTICS_LINES)
        while len(lines) < SIDEBAR_LINES:
            lines.append("")
        return lines

    # Saving and loading.

    def save(self):
        """Return the whole run as a JSON string."""
        return json.dumps(self.state())

    def state(self):
        """Return the run as a dictionary of lists, numbers and strings.

        The level is not in it, its seed is: loading rebuilds the level
        from the seed, where saving the map and the cells the player has
        seen would fill most of the file.
        """
        revealed = bytearray((len(self.revealed) + 7) // 8)
        for index, seen in enumerate(self.revealed):
            if seen:
                revealed[index >> 3] |= 1 << (index & 7)
        return {
            "random": self.random.state,
            "boss": self.boss,
            "depth": self.depth,
            "deepest": self.deepest,
            "hit points": self.hp,
            "max hit points": self.max_hit_points,
            "attack": self.attack,
            "defence": self.defence,
            "potions": self.potions,
            "turns": self.turns,
            "status": self.status,
            "message": self.message,
            "level seed": self.level_seed,
            "player": list(self.player),
            "revealed": binascii.hexlify(revealed).decode(),
            "monsters": [list(monster) for monster in self.monsters],
            "floor potions": [list(potion) for potion in self.potions_on_floor],
            "powerup": list(self.powerup),
        }

    @classmethod
    def load(cls, text):
        """Build the run back from a string that save returned.

        The game that comes back is identical to the one that was saved,
        random numbers included, since their state is in the save.
        """
        saved = json.loads(text)
        # Starting a new game and overwriting every attribute of it is
        # the way to get an empty one: MicroPython classes have no
        # __new__ to build an object without running __init__. The level
        # the constructor makes is thrown away.
        game = cls(saved["random"])
        game.random.state = saved["random"]
        game.boss = saved["boss"]
        game.depth = saved["depth"]
        game.deepest = saved["deepest"]
        game.max_hit_points = saved["max hit points"]
        game.hp = saved["hit points"]
        game.attack = saved["attack"]
        game.defence = saved["defence"]
        game.potions = saved["potions"]
        game.turns = saved["turns"]
        game.status = saved["status"]
        game.message = saved["message"]
        game.level_seed = saved["level seed"]
        game.player = saved["player"]
        game.level = generate_level(game.depth, game.level_seed)

        game.revealed = bytearray(game.level.width * game.level.height)
        packed = binascii.unhexlify(saved["revealed"])
        for index in range(len(game.revealed)):
            game.revealed[index] = (packed[index >> 3] >> (index & 7)) & 1
        game.monsters = [list(monster) for monster in saved["monsters"]]
        game.potions_on_floor = [list(potion) for potion in saved["floor potions"]]
        game.powerup = list(saved["powerup"])
        return game
