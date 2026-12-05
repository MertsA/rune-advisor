"""The training guides as a check on the planner, not a source for it (the user, 2026-12-05: "'The guide' should
never be a source. It's to check the solver's own coverage. If the guide claims a million xp/hr for a method, and
the planner thinks it's only 50k, that's a discrepancy to chase down, but we should never just hardcode in the
guide rates").

For each method a guide rates, `check` finds the planner's own figure for the same activity and how it was got:

  "sim"       a simulation of the activity (mechanics/, sim.py) or a measured row: the planner's rate is its own
  "recipe"    the guide's method makes something the recipe catalogue has: the planner's own rate is the recipe's
              xp over its ticks and bank trips (mechanics/processing.timed_row), and that is what the cost model
              uses; the guide's figure is kept on the row for this check only.
  "anchored"  a combat spot: the sim deals the damage, but the spot's crowd and overhead are backed out of the
              guide's kill rate (combat.anchor_from_guide), so the guide is still a source. The planner's own
              figure here is the fight with no guide in it: one target at a time, a fixed gap between kills.
  "none"      nothing of the planner's own: the guide's figure is the whole basis. A gap in coverage.

`Check.source` says whether the guide's figure is what the cost model uses today. The aim is none of them.
"""

from __future__ import annotations

from dataclasses import dataclass

from .cost import _load_wiki_rates, basis, row_skills, typical_rate, usable_wiki_rows
from .mechanics import _words, covers

KINDS = ("none", "anchored", "recipe", "sim")


@dataclass
class Check:
    skill: str
    method: str
    level_min: int
    guide_rate: float
    kind: str
    own_rate: float | None = None  # the planner's own xp an hour for the activity, None with nothing of its own
    own: str = ""  # where that figure comes from
    source: bool = False  # the guide's figure is in the cost model's rows (a rate the planner can use)
    sets_rate: bool = False  # and it is behind the skill's rate at the player's level
    past_levels: bool = False  # the player is past the levels the guide's figure was for: no agreement expected

    @property
    def ratio(self) -> float | None:
        """The planner's own figure over the guide's."""
        return self.own_rate / self.guide_rate if self.own_rate and self.guide_rate else None


def _own_recipe(row: dict, skill: str, player) -> tuple[float, str] | None:
    from .mechanics.processing import timed_row

    own = timed_row(row, player)
    return (typical_rate(own), f"{own['recipe']['output']}: {own['assumptions'][0]}") if own else None


def _own_fight(row: dict, skill: str, player) -> tuple[float, str] | None:
    from .drops import tables
    from .mechanics import combat

    monsters = tables()["monsters"]
    src = next((s for s in row.get("drop_sources") or [] if s in monsters), None)
    m = combat.monster(src) if src else None
    style = combat.GUIDE_STYLE.get(skill)
    if not m or not m.get("life_points") or not style or not monsters[src].get("xp"):
        return None
    d = combat.fitted_dps(player, style, m)
    if d <= 0:
        return None
    kph = min(combat.MAX_KILLS_PER_HOUR, 3600 / (m["life_points"] / d + combat.DEFAULT_OVERHEAD_SECONDS))
    return kph * monsters[src]["xp"], (f"{src}: {kph:,.0f} kills an hour one at a time, "
                                       f"{combat.DEFAULT_OVERHEAD_SECONDS:g} s between kills (no crowd or spawn model)")


def check(ctx, all_levels: bool = False) -> list[Check]:
    """Every guide method the player could use now (`all_levels`: at any level), against the planner's own figure."""
    p, cm = ctx.player, ctx.cost
    out = []
    for row in usable_wiki_rows(_load_wiki_rates(p.members)):
        try:
            rate = typical_rate(row)
        except (TypeError, ValueError):
            continue
        if row.get("hand"):
            continue  # a row written by hand beside the guide's (plain burying): no guide figure to check against
        for skill in row_skills(row)[:1]:  # a "Melee" row once
            level = p.level(skill)
            if not rate or (row["level_min"] > level and not all_levels) or skill == "Slayer":
                continue  # Slayer is rated by assignment (mechanics/slayer.py): no row of it stands for a guide's
            mine = cm.wiki_rows.get(skill, [])
            at = max(level, row["level_min"])
            live = [r for r in mine if r["level_min"] <= at and (r.get("level_max") is None or r["level_max"] >= at)]
            sims = [r for r in live if basis(r) in ("simulated", "measured")
                    and covers(r.get("activity") or r["method"], row["method"])]
            c = Check(skill, row["method"], row["level_min"], rate, "none",
                      source=any(basis(r) == "quoted" and r["method"] == row["method"] for r in mine),
                      sets_rate=cm.method(skill, level) == row["method"],
                      past_levels=row.get("level_max") is not None and level > row["level_max"])
            if (mine_timed := next((r for r in mine if r.get("guide_rate") and r["method"] == row["method"]), None)):
                # Already rated by the planner itself (processing.timed_row): the guide's figure is only the check.
                c.kind, c.own_rate, c.own = "recipe", typical_rate(mine_timed), "; ".join(mine_timed["assumptions"])
                out.append(c)
                continue
            anchored = [r for r in sims if r["method"] == row["method"]
                        and any("guide" in a for a in r.get("assumptions") or [])]
            if anchored:
                c.kind, c.source = "anchored", True
                c.sets_rate = cm.method(skill, level) == row["method"]
                if (own := _own_fight(row, skill, p)) is not None:
                    c.own_rate, c.own = own
            elif sims:
                # Several of the planner's rows can cover one guide method (the Hall of Memories' memory types,
                # idle or re-clicked): the one whose name shares the most words with the guide's, then the fastest.
                theirs = _words(row["method"])
                best = max(sims, key=lambda r: (len(_words(r["method"]) & theirs), typical_rate(r)))
                c.kind, c.own_rate, c.own = "sim", typical_rate(best), best["method"]
            elif (own := _own_recipe(row, skill, p)) is not None:
                c.kind, (c.own_rate, c.own) = "recipe", own
            out.append(c)
    return out


def ranked(checks: list[Check]) -> list[Check]:
    """The ones to chase first: a guide figure the planner's rate rests on before one it merely could use, nothing
    of the planner's own before a disagreement, then the widest disagreement (either way)."""
    import math

    def gap(c: Check) -> float:
        return abs(math.log(c.ratio)) if c.ratio else 9.0

    return sorted(checks, key=lambda c: (not c.sets_rate, not c.source, c.past_levels, -gap(c), -c.guide_rate))
