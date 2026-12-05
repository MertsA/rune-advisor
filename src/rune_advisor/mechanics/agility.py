"""Agility courses from their mechanics: xp a lap over the lap's time, with the obstacles a player of the level
still fails.

Data: data/agility_courses.json, hand-written from each course's wiki page: xp a lap (Hefin's by level), the lap
time the page gives "with no failures, including the time taken to run back to the first obstacle", and each
failable obstacle's success parameters. A roll succeeds with chance interp / 255, interp = low + (high - low) x
(level - 1) / 98 (the Skilling success rate page); a failed obstacle is tried again, so a roll with chance p costs
1 / p - 1 failures a lap. What a failure costs in seconds is on no page: FAIL_SECONDS is ASSUMED.

Not modelled (each row says so): the Werewolf course's zip line and Het's Oasis' failures (chances not on the
wiki), Hefin's shortcuts and the Voice of Seren, Roar of Osseous, the collector's insignia.
"""

from __future__ import annotations

import json
from functools import cache

from .. import datapkg
from ..models import PlayerState
from . import bands, row
from .profile import boosts, outfit_bonus

FAIL_SECONDS = 8.0  # ASSUMED: climbing back and trying a failed obstacle again
HET_STATUE = "DUEL_ARENA_REMOVAL_CHEEVO_HET_STATUE"  # the "repair the Statue of Het" achievement's test
HET_BOOST = 0.10  # Statue of Het page: +10% xp from skilling at Het's Oasis once repaired


@cache
def courses() -> list[dict]:
    path = datapkg.path("agility_courses.json")
    return json.loads(path.read_text())["courses"] if path.is_file() else []


def success(low: float, high: float, level: int) -> float:
    """The chance one roll succeeds at a level (not clamped at 99: past it the chance keeps rising)."""
    return max(0.0, min(1.0, (low + (high - low) * (level - 1) // 98) / 255))


def never_fails(player: PlayerState) -> bool:
    """The Agility cape's perk: no obstacle on these courses is failed."""
    return any("agility cape" in name.lower() or "agility master cape" in name.lower() for name in player.holdings)


def lap(course: dict, player: PlayerState, level: int) -> tuple[float, float, list[str]]:
    """(xp, seconds, notes) for one lap of a course by this player at an Agility level."""
    notes = []
    xp = course.get("xp") or max((x for at, x in course["xp_by_level"] if at <= level), default=course["xp_by_level"][0][1])
    seconds = course["lap_seconds"]
    if course.get("fast_seconds") and _fast(course, player):
        seconds = course["fast_seconds"]
        notes.append(f"{seconds / 60:g} min a lap with {course['fast_with'][0]} (ASSUMED kept up lap after lap)")
    lost = 0.0
    if not never_fails(player):
        for f in course.get("fails") or []:
            p = success(f["low"], f["high"], level)
            if p < 1:
                each = f["restart"] * course["lap_seconds"] if f.get("restart") else FAIL_SECONDS
                lost += f["rolls"] * (1 / max(p, 0.05) - 1) * each
        if lost:
            notes.append(f"{lost:.1f} s a lap lost to failed obstacles at {level} ({FAIL_SECONDS:g} s a failure ASSUMED)")
    seconds += lost
    if (items := course.get("bonus_item")) and any(i in player.holdings for i in items):
        xp += course["lap_bonus"] * course["bonus_share"]
        notes.append(f"lap bonus +{course['bonus_share']:.0%} ({next(i for i in items if i in player.holdings)})")
    if cuts := course.get("shortcuts"):
        # Laps on a shortcut that appears now and then: an hour is those laps and plain ones for the rest of it.
        hour_xp = sum(cuts["per_hour"] * c["share"] * c["xp"] for c in cuts["laps"])
        hour_s = sum(cuts["per_hour"] * c["share"] * c["seconds"] for c in cuts["laps"])
        plain = (3600 - hour_s) / seconds
        mixed_laps = plain + cuts["per_hour"]
        xp, seconds = (hour_xp + plain * xp) / mixed_laps, 3600 / mixed_laps
        notes.append(f"{cuts['per_hour']:g} shortcut laps an hour")
    return xp, seconds, notes


def _fast(course: dict, player: PlayerState) -> bool:
    listed = {str(x).lower() for x in boosts(player).get("relics") or []}
    if listed:
        return any(w.lower() in listed for w in course["fast_with"])
    held = getattr(player, "vars", None) or {}
    return any(held.get(f"ARCH_RELIC_{w.upper().replace(' ', '_').replace(chr(39), '')}_UNLOCKED") for w in course["fast_with"])


def area_boost(course: dict, player: PlayerState) -> tuple[float, str | None]:
    """(xp share, what) a place adds to its course: the base camp's Spa on Anachronia, the repaired Statue of Het."""
    if course.get("area") == "Anachronia":
        from ..basecamp import SPA_AGILITY, tier

        share = SPA_AGILITY.get(tier(player, "Spa"), 0.0)
        return share, f"base camp Spa +{share:.0%}" if share else None
    if course.get("area_boost") == "Statue of Het" and (getattr(player, "vars", None) or {}).get(HET_STATUE):
        return HET_BOOST, f"Statue of Het repaired +{HET_BOOST:.0%}"
    return 0.0, None


def rate(course: dict, player: PlayerState, level: int) -> tuple[float, float, list[str]]:
    """(xp an hour, laps an hour, assumptions) on a course at a level."""
    xp, seconds, notes = lap(course, player, level)
    outfit, what = outfit_bonus(player, "Agility")
    place, where = area_boost(course, player)
    mult = 1 + outfit + place
    how = [f"{xp:,.1f} xp a lap in {seconds:.1f} s (the course page's lap with no failures, run back included)"]
    how += notes + [w for w in (what, where) if w]
    if course.get("note"):
        how.append(course["note"])
    return xp * mult * 3600 / seconds, 3600 / seconds, how


def method_rows(player: PlayerState) -> list[dict]:
    rows = []
    for band in bands(player, "Agility", 99):
        for c in courses():
            level = max(band, c["level"])
            if level > band + 4:
                continue  # opens in a later band
            xp_h, laps, how = rate(c, player, level)
            side = {skill: n * laps for skill, n in (c.get("side_xp") or {}).items()}
            rows.append(row("Agility", f"{c['name']} (simulated)", level, band + 4, xp_h, side_xp=side,
                            assumptions=how, activity=c["name"].split(":")[0], requirements=c.get("requirements", ""),
                            actions_per_hour=laps))
    return rows
