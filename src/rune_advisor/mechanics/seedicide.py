"""Seedicide: Farming xp from the seeds monsters drop, destroyed as they drop for twice their planting xp.

The Seedicide page: a dropped seed it is set to destroy pays twice the xp of planting it, and nothing for a seed above
the player's Farming level. So a spot's Farming xp a kill is the drop tables' seeds (chance x quantity x planting xp
x 2, for each seed the player can plant), and its xp an hour that times the kills an hour.

The kills come from the combat sim, like combat.method_rows: the guide's Seedicide figure only sets the spot, read as
a kill rate (its xp an hour over the xp a kill at the guide's Farming level) that anchor_from_guide turns into
overhead or targets per kill time (AoE) for a guide setup at GUIDE_COMBAT_LEVEL (the guides name no combat level,
ASSUMED); the player's own DPS does the rest. Every seed is destroyed here, herb seeds included
(none go to herb runs), ASSUMED; the row also lists the combat xp of the kills as side xp.

A row is rated at each Farming level where a seed starts to count (the method's next row ends the one before:
cost.open_ended), from the guide's level up.
"""

from __future__ import annotations

import re

from ..models import PlayerState
from . import row

PREFIX = "Seedicide: "
# The guides give a Farming level for a Seedicide spot, not a combat one: its kill rate is read as a guide setup's
# (combat.guide_setup) at this level, ASSUMED.
GUIDE_COMBAT_LEVEL = 99


def monster_of(method: str) -> str | None:
    """The drop source a guide's Seedicide row is about ("Seedicide: killing tortoises (Tree Gnome Stronghold)")."""
    from ..drops import tables

    if not method.startswith(PREFIX):
        return None
    name = re.sub(r"\s*\(.*\)", "", method[len(PREFIX):]).strip()
    name = re.sub(r"^killing\s+", "", name, flags=re.I)
    known = {k.lower(): k for k in tables()["monsters"]}
    for cand in (name, name[:-1] if name.endswith("s") else name, name[:-2] if name.endswith("es") else name):
        if cand.lower() in known:
            return known[cand.lower()]
    return None


def _seed_drops(source: str) -> list[tuple[str, float, int, float]]:
    """(seed, seeds a kill, Farming level to plant it, planting xp) of every seed `source` drops."""
    from ..recommend.base import drop_tables
    from ..recommend.gathering import seeds

    recs = {r["seed"]: r for r in seeds()}
    out = []
    for item, chance, qty, _ in drop_tables()["sources"].get(source, []):
        r = recs.get(item)
        if r and isinstance(chance, (int, float)) and r.get("plant_xp"):
            out.append((item, chance * (qty or 1), r["level"], r["plant_xp"]))
    return out


def xp_per_kill(source: str, farming_level: int) -> float:
    """Farming xp Seedicide pays a kill of `source` on average at `farming_level`."""
    return sum(2 * n * xp for _, n, lvl, xp in _seed_drops(source) if lvl <= farming_level)


def breakpoints(source: str, start: int) -> list[int]:
    """`start` and every higher Farming level where one of the source's seeds starts to pay."""
    return sorted({start} | {lvl for _, _, lvl, _ in _seed_drops(source) if lvl > start})


def method_rows(player: PlayerState) -> list[dict]:
    from ..cost import _load_wiki_rates, typical_rate, usable_wiki_rows
    from ..drops import tables
    from ..gear import STYLES
    from .combat import (anchor_from_guide, best_buffed, best_style, harming_weapon, monster, over_guide,
                         over_guide_note)

    rows = []
    for g in usable_wiki_rows(_load_wiki_rates(player.members)):
        if g["skill"] != "Farming" or (src := monster_of(g["method"])) is None:
            continue
        m = monster(src)
        guide_per_kill = xp_per_kill(src, g["level_min"])
        try:
            rate = typical_rate(g)
        except (TypeError, ValueError):
            continue
        if not m or not m.get("life_points") or not guide_per_kill or not rate:
            continue
        guide_kph = rate / guide_per_kill
        style = best_style(player, m)[0]
        gear = harming_weapon(m, style)  # turoths: a leaf-bladed weapon, not a typical tier-99 one
        overhead, aoe = anchor_from_guide(src, guide_kph, GUIDE_COMBAT_LEVEL, style, gear)
        fought = best_buffed(player, src, m, style, overhead, aoe)
        if fought is None:
            continue
        kph, _d, keep, _buff = fought
        if keep is not None:
            kph *= keep.uptime
        over = over_guide(kph, guide_kph)
        how = f"~{aoe:.1f} targets per kill time (AoE, from the guide's rate)" if aoe > 1 else \
            f"{overhead:.0f}s overhead per kill (from the guide's rate)"
        combat_xp = kph * (tables()["monsters"][src].get("xp") or 0)
        for level in breakpoints(src, g["level_min"]):
            per_kill = xp_per_kill(src, level)
            rows.append(row(
                "Farming", g["method"], level, None, kph * per_kill,
                side_xp={STYLES[style]: combat_xp} if combat_xp else None,
                requirements=g.get("requirements", ""), drop_sources=[src],
                assumptions=[f"{per_kill:.1f} Farming xp a kill (the drop tables' seeds you can plant, twice their "
                             f"planting xp); every seed destroyed, herb seeds included, ASSUMED",
                             f"~{kph:,.0f} kills an hour: {how}; your {style} DPS",
                             f"the guide's {rate:,.0f} xp an hour read as ~{guide_kph:,.0f} kills an hour at "
                             f"Farming {g['level_min']}, by a level {GUIDE_COMBAT_LEVEL} {style} setup"
                             + (f" with a {gear}" if gear else ""),
                             *(["the guide's figure is its best case"] if g.get("figure") == "max" else []),
                             *([keep.describe()] if keep is not None else []),
                             *([over_guide_note(over, kph)] if over else [])],
                activity=g["method"], kills_per_hour=kph,
                **({"over_guide": round(over, 2)} if over else {})))
    return rows
