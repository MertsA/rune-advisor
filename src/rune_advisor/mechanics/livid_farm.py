"""Livid Farm (Lunar Isle): produce points, and the xp earned on the way, from the farm's round of tasks.

The facts are the wiki's (Livid Farm, Produce points, Rewards (Livid Farm); CC BY-NC-SA 3.0): each task's Magic
level, points, xp and runes; the round and cycle; the spells' thresholds and casting levels. The model is ours:

* A round lasts 60 seconds and five rounds make a cycle. Each round has 3 diseased livids to cure, 3 empty patches to
  fertilise and 2 fences to fix (each fix is one lunar lumber made into a fencepost: one cast). Pauline is encouraged
  in rounds 1, 2 and 4; in rounds 3 and 5 the produce pile's 10 livid plants are taken and strung into 2 bunches
  (one cast each) for the trade wagon. So a cycle holds 15 cures, 15 fertilised patches, 10 fences, 4 bunches and
  3 encouragements.
* ASSUMED: every task in every round (the wiki: possible with practice; its own points-an-hour figure assumes it).
* Below a task's Magic level the task pays half its points and no Magic xp; its other xp is paid in full and its
  runes are still used (the wiki). The level is boostable; boosts aren't modelled.
* Earth and water runes come from a mud staff (ASSUMED, as the Magic sim assumes a staff for elemental runes);
  astral and nature runes are used up.
* Not modelled: the optional random events (a little more points and Magic xp), the livid farm point enhancer
  (x1.5 points), skilling outfits' xp boosts.

Checked against the wiki's own totals: 1,580 points a cycle at 91+ Magic (its 18,960 an hour), and 88 astral, 40
nature, 535 earth and 20 water runes a cycle (its 83-cycle totals for every spell).

Entry (unboostable): Lunar Diplomacy, the Lunar spellbook, Magic 70, Agility 60, Crafting 60, Farming 60,
Construction 50. Spells are bought in a fixed order at thresholds of the running total: points are only taken when
the last spell, Borrowed Power, is bought (130,000 then); wishes open after that. The export has the number of spells
bought (LUNARFM_SPELLS_UNLOCKED, the variable the Lunar Master achievement tests) but not the balance.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..models import PlayerState
from . import row

ROUND_MINUTES = 1.0
ROUNDS_PER_CYCLE = 5
CYCLES_PER_HOUR = 60 / (ROUND_MINUTES * ROUNDS_PER_CYCLE)
STAFF_RUNES = frozenset({"Earth rune", "Water rune"})  # from a mud staff (ASSUMED)

QUEST = "Lunar Diplomacy"
ENTRY_LEVELS = {"Magic": 70, "Agility": 60, "Crafting": 60, "Farming": 60, "Construction": 50}
SPELLS_VAR = "LUNARFM_SPELLS_UNLOCKED"
BORROWED_POWER_COST = 130_000  # taken from the balance when the last spell is bought


@dataclass(frozen=True)
class Task:
    name: str
    magic_level: int  # for full points and any Magic xp
    points: float
    magic_xp: float
    other_xp: dict[str, float]
    runes: dict[str, int]  # per task (one cast)
    per_cycle: int


TASKS = (
    Task("cure a diseased livid (Cure Plant)", 66, 20, 90, {"Farming": 137.7}, {"Astral rune": 1, "Earth rune": 8}, 15),
    Task("fertilise an empty patch (Fertile Soil)", 83, 20, 130.5, {"Farming": 137.7},
         {"Astral rune": 3, "Nature rune": 2, "Earth rune": 15}, 15),
    Task("fix a fence (Plank Make on a lunar lumber)", 86, 20, 135, {"Construction": 81.9},
         {"Astral rune": 2, "Nature rune": 1, "Earth rune": 15}, 10),
    Task("string and deposit a livid bunch (String Jewellery)", 80, 120, 124.5, {"Crafting": 405},
         {"Astral rune": 2, "Earth rune": 10, "Water rune": 5}, 4),
    Task("encourage Pauline", 91, 100, 0, {"Agility": 254.5}, {}, 3),
)


@dataclass(frozen=True)
class Spell:
    name: str
    threshold: int  # produce points held to buy it (not spent, except Borrowed Power's)
    cast_level: int  # Magic level to cast it
    effect: str


# In the order they must be bought; thresholds since the 16 March 2026 price cut (Rewards (Livid Farm) page).
SPELLS = (
    Spell("South Falador Teleport", 10_000, 72, "teleport to the farming patches south of Falador"),
    Spell("Repair Rune Pouch", 20_000, 75, "repair a degraded rune pouch"),
    Spell("North Ardougne Teleport", 35_000, 76, "teleport to the farming patches at Manor Farm, North Ardougne"),
    Spell("Remote Farm", 45_000, 78, "check, cure and fertilise any farming patch from anywhere"),
    Spell("Spiritual Healing", 60_000, 80, "heal and boost a summoned familiar and lengthen its time by 20%, once per "
                                           "familiar"),
    Spell("Make Leather", 75_000, 83, "tan every hide of one kind in the backpack"),
    Spell("Disruption Shield", 90_000, 90, "the next hit taken from a player or NPC is negated"),
    Spell("Vengeance Group", 100_000, 95, "Vengeance on every nearby player: 75% of the next hit each takes is "
                                          "dealt back"),
    Spell("Trollheim Farm Teleport", 110_000, 92, "teleport to the Trollheim herb patch"),
    Spell("Tele-group Trollheim Farm", 120_000, 92, "teleport nearby players to the Trollheim herb patch"),
    Spell("Borrowed Power", 130_000, 99, "store and cast some standard-spellbook spells from the Lunar spellbook; "
                                         "130,000 points are taken when it is bought, and wishes open"),
)


@dataclass
class Cycle:
    """One 5-minute cycle at a Magic level: points, xp by skill and runes used (staff runes left out)."""
    points: float = 0.0
    xp: dict[str, float] = field(default_factory=dict)
    runes: dict[str, float] = field(default_factory=dict)
    half_point_tasks: list[str] = field(default_factory=list)  # done below their Magic level


def cycle(magic_level: int) -> Cycle:
    c = Cycle()
    for t in TASKS:
        full = magic_level >= t.magic_level
        c.points += t.per_cycle * t.points * (1.0 if full else 0.5)
        if not full:
            c.half_point_tasks.append(f"{t.name} (Magic {t.magic_level})")
        if full and t.magic_xp:
            c.xp["Magic"] = c.xp.get("Magic", 0.0) + t.per_cycle * t.magic_xp
        for skill, xp in t.other_xp.items():
            c.xp[skill] = c.xp.get(skill, 0.0) + t.per_cycle * xp
        for rune, n in t.runes.items():
            if rune not in STAFF_RUNES:
                c.runes[rune] = c.runes.get(rune, 0.0) + t.per_cycle * n
    return c


def per_hour(magic_level: int) -> Cycle:
    c = cycle(magic_level)
    return Cycle(points=c.points * CYCLES_PER_HOUR, xp={s: v * CYCLES_PER_HOUR for s, v in c.xp.items()},
                 runes={r: n * CYCLES_PER_HOUR for r, n in c.runes.items()}, half_point_tasks=c.half_point_tasks)


def can_enter(player: PlayerState) -> bool:
    q = player.quests.get(QUEST)
    return bool(q and q.done) and all(player.level(s) >= lvl for s, lvl in ENTRY_LEVELS.items())


def spells_bought(player: PlayerState) -> int | None:
    """Spells bought so far (0-11), or None when the export doesn't carry the variable."""
    v = player.vars.get(SPELLS_VAR)
    return int(v) if isinstance(v, (int, float)) else None


def assumptions(magic_level: int) -> list[str]:
    c = cycle(magic_level)
    out = ["every task in every 60-second round (ASSUMED)", "earth and water runes from a mud staff (ASSUMED)",
           "random events and the point enhancer not counted"]
    if c.half_point_tasks:
        out.append("half points, no Magic xp below the task's Magic level: " + ", ".join(c.half_point_tasks))
    return out


# Magic levels where the farm's pay changes (each task's level), from the entry level up.
BREAKPOINTS = sorted({ENTRY_LEVELS["Magic"], *(t.magic_level for t in TASKS if t.magic_level > ENTRY_LEVELS["Magic"])})


def method_rows(player: PlayerState) -> list[dict]:
    """Livid Farm as a training method for Magic (rated at each Magic breakpoint) and Farming (rated at the
    player's Magic level), with the other skills' xp on the side and the astral and nature runes it uses up."""
    if not player.members:
        return []
    requirements = f"{QUEST}; " + "; ".join(f"{lvl} {s}" for s, lvl in ENTRY_LEVELS.items())
    rows = []
    for i, level in enumerate(BREAKPOINTS):
        h = per_hour(level)
        top = BREAKPOINTS[i + 1] - 1 if i + 1 < len(BREAKPOINTS) else None
        rows.append(row("Magic", f"Livid Farm (simulated, {h.points:,.0f} produce points an hour)", level, top,
                        h.xp.get("Magic", 0.0), side_xp={s: v for s, v in h.xp.items() if s != "Magic"},
                        assumptions=assumptions(level), activity="Livid Farm", requirements=requirements,
                        consumes=dict(h.runes)))
    magic = max(player.level("Magic"), ENTRY_LEVELS["Magic"])
    h = per_hour(magic)
    rows.append(row("Farming", f"Livid Farm (simulated at {magic} Magic, {h.points:,.0f} produce points an hour)",
                    ENTRY_LEVELS["Farming"], None, h.xp["Farming"],
                    side_xp={s: v for s, v in h.xp.items() if s != "Farming"}, assumptions=assumptions(magic),
                    activity="Livid Farm", requirements=requirements, consumes=dict(h.runes)))
    return rows
