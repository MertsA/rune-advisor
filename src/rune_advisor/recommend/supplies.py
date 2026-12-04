"""What a stretch of fighting costs in food and prayer potions (mechanics/sustain.py), in hours of getting them.

For each way the player can stand in the fight (`sustain.setups`: overhead prayer x aspect), the life points and
prayer points left to cover over the fight are met from the bank first (any food in sustain.FOOD, any dose of the
prayer potions), then from the cheapest source per life point / prayer point the gatherer has a complete chain for.
The cheapest setup is the answer. So a better food the player can catch, a Vampyrism aspect, Soul Split or a bone
necklace lower a boss's supply hours by themselves.

None when the monster's record has no attack to work from: callers fall back on their flat assumption.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..mechanics import combat, sustain
from . import gathering
from .base import Context

_DOSE = re.compile(r"^(?P<name>.+?) \((?P<doses>[1-6])\)$")
MADE_DOSES = (3, 4)  # potion sizes a source is looked up for


@dataclass
class Supplies:
    hours: float  # getting the food and potions the bank doesn't cover
    using: list[str]
    lines: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    food_per_hour: float = 0.0  # life points an hour of fighting
    prayer_per_hour: float = 0.0  # prayer points an hour of fighting


def _unit_hours(ctx: Context, item: str) -> tuple[float, str] | None:
    src = ctx.gatherer.complete_source(item)
    if src is None:
        return None
    return src.hours_per_unit + src.coins_per_unit / gathering.COINS_PER_HOUR, src.how


def _cover(need: float, held: list[tuple[str, float, int]], made: list[tuple[str, float, float, str]], what: str,
           lines: list[str], unknowns: list[str]) -> float:
    """Hours to cover `need` points: held (name, points each, count) first, then the cheapest made
    (name, points each, hours each, how)."""
    if need <= 0:
        return 0.0
    used = []
    for name, each, count in sorted(held, key=lambda h: -h[1]):
        take = min(count, -(-need // each))
        if take > 0:
            used.append(f"{int(take):,} {name}")
            need -= take * each
        if need <= 0:
            break
    if used:
        lines.append(f"{what} from the bank: {', '.join(used)}")
    if need <= 0:
        return 0.0
    if not made:
        unknowns.append(f"no costed source for {what} ({need:,.0f} points more): not counted")
        return 0.0
    name, each, hours, how = min(made, key=lambda m: m[2] / m[1])
    n = -(-need // each)
    lines.append(f"{what}: {int(n):,} {name} (~{n * hours:.1f}h: {how})")
    return n * hours


def bones_dropped(monster_name: str) -> list[str]:
    from ..drops import tables

    return [item for item, chance, _qty, *_ in tables()["sources"].get(monster_name, [])
            if item in sustain.BONE_CLASS and isinstance(chance, (int, float)) and chance >= 0.99]


def supplies(ctx: Context, monster_name: str, fight_hours: float, kills_per_hour: float) -> Supplies | None:
    p = ctx.player
    m = combat.monster(monster_name)
    if not m or fight_hours <= 0:
        return None
    from ..drops import bosses

    # A boss is fought with the damage prayer and potions on (as its kill rate assumes): their prayer points count.
    style, dps, buff = combat.best_fight(p, m) if monster_name in bosses() else (*combat.best_style(p, m), combat.NO_BUFF)
    loadout = combat.fitted_loadout(p, style, m)
    options = sustain.setups(p, m, dps, kills_per_hour, loadout.armour, bones_dropped(monster_name), style,
                             combat.loadout_stats(p, loadout, buff)[0], extra_drain=buff.drain,
                             extra_using=buff.using, worn=loadout)
    if not options:
        return None
    # Damage is taken while the monster is up: the kill time's share of each kill (the rest is respawns, banking).
    fighting = min(1.0, m["life_points"] / dps * kills_per_hour / 3600) if dps > 0 and kills_per_hour else 1.0
    seconds = fight_hours * 3600 * fighting
    level = p.level("Prayer")
    held_food = [(f, lp, p.holdings[f]) for f, lp in sustain.FOOD.items() if p.holdings.get(f)]
    made_food = [(f, lp, *c) for f, lp in sustain.FOOD.items() if (c := _unit_hours(ctx, f))]
    held_doses, made_doses = [], []
    for name, n in p.holdings.items():
        if (d := _DOSE.match(name)) and d["name"] in sustain.PRAYER_DOSES and n:
            per, flat = sustain.PRAYER_DOSES[d["name"]]
            held_doses.append((name, (per * level + flat) * int(d["doses"]), n))
    for family, (per, flat) in sustain.PRAYER_DOSES.items():
        for doses in MADE_DOSES:
            if c := _unit_hours(ctx, f"{family} ({doses})"):
                made_doses.append((f"{family} ({doses})", (per * level + flat) * doses, *c))
    best = None
    for s in options:
        lines, unknowns = [], []
        hours = _cover(s.food * seconds, held_food, made_food, "food", lines, unknowns) \
            + _cover(s.potions * seconds, held_doses, made_doses, "prayer", lines, unknowns)
        # The setup's own potions (an antisanguine, an antipoison): doses in the bank first, the rest made.
        for item, rate in ([(s.dose_item, s.doses)] if s.doses else []) + [(i, d) for i, d, _ in s.carried]:
            held = [(n, int(d["doses"]), k) for n, k in p.holdings.items()
                    if (d := _DOSE.match(n)) and d["name"] == item and k]
            made = [(f"{item} ({doses})", doses, *c) for doses in MADE_DOSES
                    if (c := _unit_hours(ctx, f"{item} ({doses})"))]
            hours += _cover(rate * seconds, held, made, item, lines, unknowns)
        # A setup with something left uncosted is not cheaper for it: rank those after the fully costed ones.
        key = (bool(unknowns), hours, s.food + s.potions)
        if best is None or key < best[0]:
            best = (key, Supplies(hours, s.using or ["no prayer"], lines, unknowns, s.food * 3600 * fighting,
                                  s.potions * 3600 * fighting))
    return best[1]


def supply_hours(ctx: Context, monster_name: str, kill_hours: float, kills_per_hour: float, flat_share: float
                 ) -> tuple[float, str]:
    """(hours of getting supplies for `kill_hours` at a monster, a note saying how that was worked out): simulated
    where the monster's record allows, else `flat_share` of the kill time."""
    from .. import elite_dungeons

    if (run := elite_dungeons.supply_hours(ctx, monster_name, kill_hours)) is not None:
        return run  # inside an Elite Dungeon: what a run uses up, not this monster's listed attack
    est = supplies(ctx, monster_name, kill_hours, kills_per_hour) if kill_hours > 0 else None
    if est is None:
        return flat_share * kill_hours, f"supplies: {flat_share:.0%} of kill time assumed"
    note = (f"supplies simulated from {monster_name}'s listed attack ({' + '.join(est.using)}; ~{est.food_per_hour:,.0f} "
            f"life points of food and ~{est.prayer_per_hour:,.0f} prayer points of potions an hour; its mechanics and "
            "damage-boosting potions aren't counted)")
    if est.lines:
        note += ": " + "; ".join(est.lines)
    if est.unknowns:
        note += " [" + "; ".join(est.unknowns) + "]"
    return est.hours, note
