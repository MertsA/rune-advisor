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
Floor finds of one theme are hunted together (`shared_share`): their floors are shared. A plan's floor xp is kept in
`Plan.xp`, so the roadmap counts it toward a Dungeoneering goal it trains (`Roadmap.xp_credit`).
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


# Daemonheim floor themes by their last floor (the Floors page), and the bosses a theme's floor ends with.
THEMES = ((11, "Frozen"), (17, "Abandoned 1"), (29, "Furnished"), (35, "Abandoned 2"), (47, "Occult"), (60, "Warped"))
BOSSES_A_THEME = 6  # Occult and Warped list six (the Floors page); ASSUMED alike elsewhere


def theme(floor: int) -> str:
    return next(name for last, name in THEMES if floor <= last)


def open_floor_finds(player) -> list[tuple[str, str, dict]]:
    """(achievement, flag, spec) of every open Daemonheim floor find the table knows (chronicles, boss notes)."""
    out = []
    for name, entry in data()["achievements"].items():
        a = player.achievements.get(name)
        if a is None or a.completed:
            continue
        for t in a.requirements:
            if t.get("complete") or t.get("kind") in ("skill", "quest", "achievement"):
                continue
            s = (entry.get("flags") or {}).get((t.get("description") or "").lower())
            if s and s.get("per_floor"):
                out.append((name, t["description"].lower(), s))
    return out


def shared_share(player, s: dict) -> float:
    """The share of a find's own floors it pays when every open find of its theme is hunted together: a floor
    rolls its chronicle and its boss at once, so a theme takes the longer of its chronicles run floor pair by floor
    pair and the floors until every wanted boss has come up (a coupon collector over the theme's six), and each find
    pays that in proportion to its own floors. A theme with one find pays it whole. A boss confined to a theme's
    last floors (Kal'Ger, 57-60; Yk'Lagor, 45-47) is taken as rolling on all of them."""
    here = theme(int(s["floor"]))
    finds = [f for _, _, f in open_floor_finds(player) if theme(int(f["floor"])) == here]
    if len(finds) <= 1:
        return 1.0
    chronicles = sum(1 / f["per_floor"] for f in finds if not f.get("boss"))
    bosses = len({f["boss"] for f in finds if f.get("boss")})
    collect = BOSSES_A_THEME * sum(1 / k for k in range(1, bosses + 1))
    alone = sum(1 / f["per_floor"] for f in finds)
    return max(chronicles, collect) / alone
