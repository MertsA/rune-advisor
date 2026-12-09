"""The Statue of Het at Het's Oasis: rebuilding it, costed as pieces of Het earned while skilling there.

The statue is repaired in four steps of 50 pieces of Het each, 200 in all; the last step completes the
achievement "God of the Grind" and gives the Blessing of Het (+10% base xp for skilling at the oasis: the Agility
course's rate reads it, mechanics/agility.py). Pieces come 1-2 at a time (1.5 on average) while skilling there:
laps of the oasis Agility course, whirligigs caught (Hunter) and the flower bushes cultivated (Farming). Once the
statue is whole no more pieces drop.

What the game tells us: the repair step is the VarBit DUEL_ARENA_REMOVAL_STATUE_HET_PROGRESS (0-4, exported from
wire manifest 76adc3ef on; an older export doesn't carry it and the plan says so), the pieces held are the
item "Piece of Het" (banked or carried).

Rates: the wiki lists every source as "Uncommon" and gives no chance anywhere (checked 2026-12-08: the statue,
piece, oasis, course, whirligig, bush and Hunter training pages). ASSUMED here: one roll per lap, per catch, at
the drop code's worded chance for "Uncommon" (drops.WORDED_CHANCE, 1/64). Luck of tier 2 or more raises the
chance by an amount nobody has published: not modelled. The bushes say only "when cultivating": whether that is a
roll per cultivation tick or per harvest decides their rate by a factor of a hundred, so they are listed and not
costed. Replace ROLL_CHANCE with a measured figure when there is one (the player's own pieces over laps or
catches would give it).

Source: RuneScape Wiki, Statue of Het, Piece of Het, Het's Oasis (CC BY-NC-SA 3.0).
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
# Whirligig bait grown on the oasis bushes, and the Farming level each bush needs (the bush pages)
BAIT_FARMING = {"roses": 30, "irises": 50, "hydrangeas": 70, "hollyhocks": 90}


def roll_chance() -> float:
    """ASSUMED chance of a drop per lap or catch (module docstring)."""
    from .drops import WORDED_CHANCE

    return WORDED_CHANCE["uncommon"]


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
    vars_ = getattr(player, "vars", None) or {}
    a = player.achievements.get(ACHIEVEMENT)
    whole = bool(vars_.get(DONE_VAR)) or bool(a and a.completed)
    steps = vars_.get(STEP_VAR)
    return Progress(steps=None if steps is None else int(steps), held=int(player.holdings.get(ITEM, 0)), whole=whole)


@dataclass
class Source:
    """One way to earn pieces: an activity at the oasis at the player's level (or the level it needs)."""
    name: str
    skill: str
    level: int                 # the level the rate is for (the player's, or the activity's requirement if higher)
    actions_per_hour: float
    xp_per_hour: float
    how: list[str] = field(default_factory=list)
    needs: dict[str, int] = field(default_factory=dict)   # other levels it takes (the bait's bush)

    @property
    def pieces_per_hour(self) -> float:
        return self.actions_per_hour * roll_chance() * PER_DROP


def agility_source(player: PlayerState) -> Source | None:
    from .mechanics import agility

    course = next((c for c in agility.courses() if c["name"] == "Het's Oasis Agility Course"), None)
    if course is None:
        return None
    level = max(player.level("Agility"), course["level"])
    xp_h, laps_h, how = agility.rate(course, player, level)
    return Source("laps of the Het's Oasis Agility Course", "Agility", level, laps_h, xp_h,
                  how + ["ASSUMED one piece roll a lap"])


def hunter_sources(player: PlayerState, cost) -> list[Source]:
    """Whirligig catching, one source per tier: the guide rows' xp an hour (bait gathered at the oasis included)
    over the creature's xp a catch. Guide rates: estimates, flagged by the plan."""
    from .drops import hunter_creatures

    creatures = hunter_creatures()
    out = []
    for row in cost.wiki_rows.get("Hunter", []):
        names = [n for n in row.get("drop_sources") or [] if n.lower().endswith("whirligig")]
        if not names or names[0] not in creatures:
            continue
        from .cost import typical_rate

        creature = creatures[names[0]]
        level = max(player.level("Hunter"), row["level_min"], creature["level"])
        xp_h = typical_rate(row)
        bait = str(creature.get("bait") or "").lower()
        needs = {"Farming": lv for flower, lv in BAIT_FARMING.items() if bait.startswith(flower)}
        out.append(Source(f"catching {names[0].lower()}s", "Hunter", level, xp_h / creature["xp"], xp_h,
                          [f"{xp_h:,.0f} xp an hour (the wiki's Hunter training guide: an estimate, not our model), "
                           f"{creature['xp']:g} xp a catch", "ASSUMED one piece roll a catch",
                           f"bait: {row.get('requirements') or 'flowers from the oasis bushes'}"], needs))
    return out


def sources(player: PlayerState, cost) -> list[Source]:
    out = [s for s in [agility_source(player)] if s]
    return out + hunter_sources(player, cost)
