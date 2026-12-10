"""Lore books and pages (the Lore achievements, most of the Master Quest Cape's): where each flag of an achievement
comes from, so its cost is the activity's and not the category's typical guess (which priced every open lore flag
at ~3.6h: Grave Records, 11 pages picked up in one Sanctum of Rebirth run, cost 33h).

data/lore_sources.json (hand-written from the wiki's achievement and book pages), per achievement:
- "flags" by the flag's description (lower case), or "all" for an achievement whose one flag has none:
  - {"item": ...}: a drop the drop tables know under another name ("The Magister's Journal #1" is the item "The
    Magister's Journal 1"), costed like any drop (plans.item_plan); with "source" and "kills", that many kills of the
    source at its kill rate (a page's own mechanics: the KBD's Last Riders).
  - {"floor", "per_floor"}: a Daemonheim find at the end of a floor (a chronicle, a boss's notes): 1 / per_floor
    floors expected, each a solo large floor at the Dungeoneering model's minutes (`dungeoneering.floor_minutes`, the
    player's own where set), its floor xp (at `floor`, or the highest the level opens) earned on the way.
  - {"floor", "per_kill"}: a Daemonheim drop a monster rolls (the M. and Thok letters, 1/1000): kills at
    DG_KILLS_PER_HOUR, no floor xp counted (low floors, small: little of it).
  - {"units": n} with the achievement's "unit_hours": a shop's currency (Aris' silver pennies).
- "once": hours for one visit that finds every open flag (the cost split among them), "levels" it needs.
Names not in the table are still tried as items: "#n" read as "n", a plural flag as the singular item.

The lorehound's lore-drop bonus (the 2 December 2026 patch: "The increased lore drop chance will now be permanently
active for everyone") has no stated size: the listed drop rates are used, and lore drops say their time is likely on
the high side.
"""

from __future__ import annotations

import re
from functools import cache

from . import datapkg

DATA = "lore_sources.json"
# ASSUMED: monsters an hour on small floors cleared room by room for a per-kill drop, a high-level player one-hitting
# a low floor's monsters (the M. and Thok letters).
DG_KILLS_PER_HOUR = 250
LOREHOUND_NOTE = ("lore drops have been boosted for everyone since 2 December 2026 (the lorehound's bonus, size "
                  "not stated): the listed rate is used, so the time is likely on the high side")


@cache
def data() -> dict:
    return datapkg.load_json(DATA)


def spec(achievement: str, flag: str) -> tuple[dict, dict] | None:
    """(the achievement's entry, the flag's spec) from the table, None when it isn't there."""
    entry = data()["achievements"].get(achievement)
    if entry is None:
        return None
    if "once" in entry:
        return entry, {"once": entry["once"]}
    got = (entry.get("flags") or {}).get(flag.lower()) if flag else entry.get("all")
    return (entry, got) if got is not None else None


def item_names(flag: str) -> list[str]:
    """Item names a flag may be: as written, "#n" as "n", a plural as the singular."""
    out = [flag]
    if (n := re.sub(r" #(\d+)$", r" \1", flag)) != flag:
        out.append(n)
    if flag.endswith("s") and not flag.endswith("ss"):
        out.append(flag[:-1])
    return out


def is_lore(category: str | None) -> bool:
    return bool(category) and category.startswith("Lore")


def floors_expected(s: dict) -> float:
    return 1 / s["per_floor"]


def kill_hours(s: dict) -> float:
    return 1 / (s["per_kill"] * DG_KILLS_PER_HOUR)
