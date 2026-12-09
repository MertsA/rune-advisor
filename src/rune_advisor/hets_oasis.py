"""Het's Oasis: rebuilding the Statue of Het and Dundee's Crocodile Upgrades, costed from the oasis activities.

The statue. Repaired in four steps of 50 pieces of Het, 200 in all; the last step completes "God of the Grind" and
gives the Blessing of Het (+10% base xp skilling at the oasis: the Agility course's rate reads it,
mechanics/agility.py). Pieces come 1-2 at a time (1.5 on average) while skilling at the oasis, and stop once the
statue is whole. The repair step is the VarBit DUEL_ARENA_REMOVAL_STATUE_HET_PROGRESS (0-4, exported from wire
manifest f9a83206 on; an older export doesn't carry it and the plan says so); pieces held are the item.

Dundee's Crocodile Upgrades. Seven upgrades unlocked by whirligigs caught in all (stacked catches count), bought by
hand in the shop: increased catch rate 250, double loot 500, flower saving 1,000, +5% xp 1,500, automatic looting
2,500, five stacks 3,000, the golden cosmetic 5,000. "The Crocodile Hunter" tests the six that aren't cosmetic
(3,000 catches), "The Golden Crocodile Hunter" all seven (5,000). The count is DUEL_ARENA_REMOVAL_SCARABS_CAUGHT
(exported from manifest f9a83206 on); an older export is taken as the dearest upgrade bought, and said so.

The activities, as loops of our own (an hour of each):
  - The Agility course: laps from mechanics/agility.py.
  - Whirligigs: a crocodile trip every TRIP_SECONDS (ASSUMED: the Hunter training guide's figure, between the
    5-8 s it reports), with STACKS more caught while it is out (5 with the upgrade). The trip's catch gives a shell
    and its full xp; a stacked one 25% of it and no shell. A shell from a flower-lured whirligig uses one flower
    (25% saved with the upgrade); plain whirligigs need none. Catch failures are not modelled (the first catch of a
    stack always succeeds; the base failure chance isn't published).
  - Flower bushes, grown for those flowers: one cultivation progress step of 0.3% a tick (0.6 s) to 100%, then a
    harvest of the bush's flower range (its midpoint ASSUMED) and the bush's xp (BUSHES, the wiki's table, no
    compost). Compost and the gas / scarab events are not modelled (they'd shorten a bush). One bush at a time.
  A whirligig tier with flowers is the trips and the bush time its flowers take, together.

Piece rates: the wiki lists every source as "Uncommon" and gives no chance anywhere (checked 2026-12-08: the
statue, piece, oasis, course, whirligig, bush and Hunter training pages). ASSUMED: a roll per Agility obstacle
crossed (the user, 2026-12-08: Jagex would balance the activities against each other, and per obstacle puts the
course level with the whirligigs), per crocodile trip and per bush harvested, each at the drop code's worded chance
for "Uncommon" (drops.WORDED_CHANCE, 1/64). Luck of tier 2 or more raises the chance by an amount nobody has
published: not modelled. Replace with measured figures when there are some.

Source: RuneScape Wiki, Statue of Het, Piece of Het, Het's Oasis, Scarab catching, Flower basket, Dundee's
Crocodile Upgrades, the bush pages (CC BY-NC-SA 3.0).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import PlayerState

ACHIEVEMENT = "God of the Grind"
ITEM = "Piece of Het"
STEPS = 4
PER_STEP = 50
TOTAL = STEPS * PER_STEP
STEP_VAR = "DUEL_ARENA_REMOVAL_STATUE_HET_PROGRESS"   # repair steps done, 0-4
DONE_VAR = "DUEL_ARENA_REMOVAL_CHEEVO_HET_STATUE"     # the achievement's own test: the statue is whole
PER_DROP = 1.5                                         # 1-2 pieces a drop
STEP_NAMES = ["the head", "the arm", "the necklace", "the necklace's detail"]

# The course's obstacles that give xp (the second fallen palm tree gives none and isn't counted); ASSUMED the same
# on laps that take a crocodile shortcut (it skips obstacles for 7-8 jumps of its own).
OBSTACLES = 15

CAUGHT_VAR = "DUEL_ARENA_REMOVAL_SCARABS_CAUGHT"
UPGRADES = {  # upgrade: (whirligigs caught that unlock it, its bit)
    "Increased catch rate": (250, "DUEL_ARENA_REMOVAL_REWARD_SHOP_SUCCESS_CHANCE_UNLOCKED"),
    "Double loot chance": (500, "DUEL_ARENA_REMOVAL_REWARD_SHOP_DOUBLE_LOOT_UNLOCKED"),
    "Flower saving chance": (1000, "DUEL_ARENA_REMOVAL_REWARD_SHOP_FLOWER_SAVING_UNLOCKED"),
    "Increased XP rate": (1500, "DUEL_ARENA_REMOVAL_REWARD_SHOP_XP_INCREASE_UNLOCKED"),
    "Automatic looting": (2500, "DUEL_ARENA_REMOVAL_REWARD_SHOP_LOOT_PICKUP_UNLOCKED"),
    "Increased scarab stacks": (3000, "DUEL_ARENA_REMOVAL_REWARD_SHOP_STACK_INCREASE_UNLOCKED"),
    "Golden crocodile cosmetic upgrade": (5000, "DUEL_ARENA_REMOVAL_REWARD_SHOP_COSMETIC_UNLOCKED"),
}
DUNDEE = {"The Crocodile Hunter": 3000, "The Golden Crocodile Hunter": 5000}

TRIP_SECONDS = 7.0
STACKS, STACKS_UPGRADED = 3, 5
STACK_XP = 0.25
FLOWER_SAVING = 0.25
XP_UPGRADE = 0.05
TICK = 0.6
BUSH_STEP = 0.003
# flower: (Farming level, flowers a harvest low, high, xp a bush with no compost)
BUSHES = {"roses": (30, 6, 30, 850), "irises": (50, 6, 22, 1266), "hydrangeas": (70, 6, 21, 1883),
          "hollyhocks": (90, 7, 17, 2883)}


def roll_chance() -> float:
    """ASSUMED chance of a drop per roll (module docstring)."""
    from .drops import WORDED_CHANCE

    return WORDED_CHANCE["uncommon"]


def _vars(player) -> dict:
    return getattr(player, "vars", None) or {}


@dataclass
class Progress:
    steps: int | None          # repair steps done; None when the export doesn't carry the stage
    held: int                  # pieces in the bank or backpack
    whole: bool

    @property
    def left(self) -> int:
        """Pieces still to earn (an unknown stage counts as none done)."""
        if self.whole:
            return 0
        return max(0, TOTAL - PER_STEP * (self.steps or 0) - self.held)


def progress(player: PlayerState) -> Progress:
    v = _vars(player)
    a = player.achievements.get(ACHIEVEMENT)
    whole = bool(v.get(DONE_VAR)) or bool(a and a.completed)
    steps = v.get(STEP_VAR)
    return Progress(steps=None if steps is None else int(steps), held=int(player.holdings.get(ITEM, 0)), whole=whole)


def owned(player, upgrade: str) -> bool:
    return bool(_vars(player).get(UPGRADES[upgrade][1]))


def caught(player) -> tuple[int, bool]:
    """(whirligigs caught, exported): the export's count, else the threshold of the dearest upgrade bought."""
    v = _vars(player)
    if CAUGHT_VAR in v:
        return int(v[CAUGHT_VAR]), True
    return max((at for name, (at, _) in UPGRADES.items() if owned(player, name)), default=0), False


@dataclass
class Loop:
    """An hour of one oasis activity: what it takes and what it gives."""
    name: str
    levels: dict[str, int]                     # levels it needs (the player's own when higher)
    rolls: float                               # piece rolls an hour
    xp: dict[str, float]                       # xp an hour per skill
    catches: float = 0.0                       # whirligigs caught an hour (stacked ones too)
    how: list[str] = field(default_factory=list)

    @property
    def pieces_per_hour(self) -> float:
        return self.rolls * roll_chance() * PER_DROP


def agility_loop(player: PlayerState) -> Loop | None:
    from .mechanics import agility

    course = next((c for c in agility.courses() if c["name"] == "Het's Oasis Agility Course"), None)
    if course is None:
        return None
    level = max(player.level("Agility"), course["level"])
    xp_h, laps_h, how = agility.rate(course, player, level)
    return Loop("laps of the Het's Oasis Agility Course", {"Agility": course["level"]}, laps_h * OBSTACLES,
                {"Agility": xp_h}, how=how + [f"{laps_h:.1f} laps an hour, {OBSTACLES} obstacles a lap: a piece roll "
                                              "per obstacle (ASSUMED)"])


def bush(flower: str) -> tuple[int, float, float, float]:
    """(Farming level, seconds a bush, flowers a harvest, Farming xp a bush) for one of the oasis bushes."""
    import math

    level, low, high, xp = BUSHES[flower]
    return level, math.ceil(1 / BUSH_STEP) * TICK, (low + high) / 2, xp


def whirligig_loops(player: PlayerState) -> list[Loop]:
    """Catching each whirligig the player could hunt, flowers grown for it included (module docstring)."""
    from .drops import hunter_creatures

    stacks = STACKS_UPGRADED if owned(player, "Increased scarab stacks") else STACKS
    save = FLOWER_SAVING if owned(player, "Flower saving chance") else 0.0
    boost = 1 + (XP_UPGRADE if owned(player, "Increased XP rate") else 0.0)
    out = []
    for name, c in sorted(hunter_creatures().items()):
        if c.get("method") != "Het's Oasis Scarabs":
            continue
        bait = str(c.get("bait") or "").split("|")[0].split(" (")[0].lower()
        if bait and bait not in BUSHES:
            continue                                   # golden roses: a chance extra of any harvest, not grown
        levels = {"Hunter": max(16, int(c["level"]))}
        catch_xp = c["xp"] * (1 + STACK_XP * stacks) * boost
        how = [f"a crocodile trip every {TRIP_SECONDS:g} s (ASSUMED) with {stacks} stacked: {catch_xp:,.0f} Hunter xp",
               "a piece roll per trip (ASSUMED; stacked catches give no shell)"]
        seconds, rolls, xp = TRIP_SECONDS, 1.0, {"Hunter": catch_xp}
        if bait:
            f_level, bush_s, per_harvest, bush_xp = bush(bait)
            used = 1 - save
            share = used / per_harvest                     # bushes a trip
            seconds += share * bush_s
            rolls += share
            xp["Farming"] = share * bush_xp
            levels["Farming"] = f_level
            how.append(f"{used:g} {bait} a trip ({save:.0%} saved), grown at {per_harvest:g} a {bush_s:.0f} s bush "
                       f"(no compost; the harvest midpoint ASSUMED), {bush_xp:,} Farming xp and a piece roll a bush")
            how.append("the pond's two flower baskets built (5 teak planks, 10 steel nails each): not costed")
        per_h = 3600 / seconds
        out.append(Loop(f"catching {name.lower()}s" + (f" with {bait} grown for them" if bait else ""), levels,
                        rolls * per_h, {s: x * per_h for s, x in xp.items()}, (1 + stacks) * per_h, how))
    return out


def loops(player: PlayerState) -> list[Loop]:
    return [x for x in [agility_loop(player)] if x] + whirligig_loops(player)
