"""Temporary level boosts as a way past a level gate (data/boosts.json, scripts/build_boosts.py).

For an ironman the point of a boost is reaching a recipe or resource a few levels early (smithing armour now
instead of after 30 hours of training), not training faster. So a boostable gate gets two prices and the
cheaper wins (recommend/gathering.py): train to the level, or boost for as long as the gated work takes.

Rules (Temporary skill boost page; the user, 2026-10-30):
  * boosts don't stack: the boosted level is the highest of base + each boost (god banner included);
  * a boost is flat levels plus a percentage of the base level, rounded down;
  * normal boosts decay 1 level a minute, so a +B boost over a gap of g levels lasts B - g + 1 minutes per dose;
    static boosts (overloads, wilder pies) hold for STATIC_MINUTES, or the row's `minutes` (Extreme invention: 6,
    then it resets to the base level); the god banner holds 30 minutes, once a day.
Spicy stews (the user, 2026-12-03: valuable but niche) are their own case, `stew_plan`: three doses of one colour
of spice in a stew roll a random boost, up to +5, or +6 after Evil Dave's Big Day Out (odds from the Spicy stew page),
which then decays like any other. So a stew is costed in attempts: stews eaten until one rolls the gap or more, for
each stretch of minutes that roll lasts, each stew a cooked stew and three doses of spice the player's cat has to win
from hell-rats. A minute's work (one item crafted, one potion mixed a few levels early) comes out cheap; anything
longer costs more than training, which is the point. The lobby trick that holds a boost isn't assumed.
Two things make it worse than a potion (the user, 2026-12-03, from using it): a stew adds its roll to the lower of
the current and the real level, so after a negative roll the skill has to come back first (a dose of a restore
potion, else a minute a level); and these boosts fall on the server's minute, not a minute after eating, so the
time spent eating stews until one rolls well comes out of the first minute of the boost.
Potions are costed per dose: banked doses first, else the gatherer's cost of making them. The banner needs
`banner = "<god>"` under [players.<name>.boosts] in overrides.toml. Invisible boosts (familiars, crystal saws)
aren't modelled yet.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from functools import cache
from . import datapkg
from typing import TYPE_CHECKING

from .models import PlayerState

if TYPE_CHECKING:
    from .recommend.gathering import Gatherer

STATIC_MINUTES = 5  # an overload's boost is reapplied for five minutes (Temporary skill boost page)
DRINK_SECONDS = 1.8  # a dose: one action plus taking it out of the bank (rough)
_DOSE = re.compile(r"^(.*) \((\d)\)$")


@cache
def boosts() -> list[dict]:
    path = datapkg.path("boosts.json")
    return json.loads(path.read_text())["boosts"] if path.is_file() else []


def boosted(base: int, boost: dict, xp: int | None = None) -> int:
    """The level `boost` takes `base` to. A row with `xp_per_level` (Extreme invention) grows a level per that much
    skill xp up to `flat`; without the xp it is taken at its cap."""
    flat = boost["flat"]
    if xp is not None and boost.get("xp_per_level"):
        flat = min(flat, xp // boost["xp_per_level"])
    return base + flat + math.floor(base * boost["percent"] / 100)


def has_banner(player: PlayerState) -> bool:
    return bool((player.boosts or {}).get("banner"))


def reach(player: PlayerState, skill: str) -> int:
    """The highest level any single boost the player could use takes `skill` to (base if none)."""
    base = player.level(skill)
    return max([base] + [boosted(base, b) for b in boosts() if skill in b["skills"]
                         and (not b.get("daily_minutes") or has_banner(player))])


# Spicy stew: the skills each colour of spice moves (Prayer's is prayer points, not the level), and the chance of each
# boost from three doses, before and after Evil Dave's Big Day Out (the page's tables).
SPICE_SKILLS = {
    "Red": ("Attack", "Strength", "Defence", "Ranged", "Magic", "Necromancy"),
    "Orange": ("Smithing", "Crafting", "Fletching", "Runecrafting", "Cooking", "Construction", "Firemaking"),
    "Yellow": ("Agility", "Hunter", "Slayer", "Thieving"),
    "Brown": ("Woodcutting", "Farming", "Fishing", "Mining", "Divination", "Herblore"),
}
STEW_ODDS = {False: {1: 1 / 12, 2: 1 / 12, 3: 1 / 12, 4: 1 / 12, 5: 1 / 12},
             True: {2: 0.125, 3: 0.125, 4: 0.125, 5: 0.125, 6: 0.25}}
# A negative roll (-1 to -5, equally likely): its chance, and the levels to win back on average.
STEW_NEGATIVE = {False: 5 / 12, True: 5 / 24}
STEW_NEGATIVE_LEVELS = 3.0
RESTORES = ("Super restore", "Restore potion")  # a dose brings a lowered skill back at once
RESTORE_SECONDS = 3.0
STEW_MAKING_QUEST = "Recipe for Disaster: Freeing Evil Dave"
STEW_ODDS_QUEST = "Evil Dave's Big Day Out"
STEW_SPICE_DOSES = 3
# Spice comes from hell-rats, which only the player's cat can kill (Evil Dave's basement): each kill has a 1 in 4
# chance of a shaker of a given colour holding 1-4 doses (the drop table), so 0.625 doses of it a kill. The kills an
# hour are an assumption.
HELL_RAT_KILLS_PER_HOUR = 40
SPICE_DOSES_PER_KILL = 0.25 * 2.5
STEW_SECONDS = 6  # season a stew three times and eat it (assumed)


def stew_odds(player: PlayerState, gap: int) -> tuple[float, float]:
    """(chance one three-dose stew boosts by `gap` or more, minutes such a roll then stays at or above the gap on
    average). The boost drops a level at each turn of the server's minute: eaten from the start of one, the stews
    it takes to roll well (STEW_SECONDS each) come out of the first."""
    q = player.quests.get(STEW_ODDS_QUEST)
    odds = STEW_ODDS[bool(q and q.done)]
    chance = sum(p for b, p in odds.items() if b >= gap)
    if chance <= 0:
        return 0.0, 0.0
    first = max(0.1, 1 - STEW_SECONDS / chance / 60)  # what is left of the minute the good roll lands in
    return chance, sum(p * (b - gap + first) for b, p in odds.items() if b >= gap) / chance


@dataclass
class BoostPlan:
    boost: str
    level: int  # the boosted level
    doses: int  # 0 for the banner
    item: str | None  # the dose item ("Super woodcutting potion (4)"), None for the banner
    held_doses: int
    hours: float  # play-time equivalent: doses still to make (gatherer cost) and drinking them, or banner days
    calendar_hours: float  # banner sessions spread over days
    steps: list[str]
    to_make: dict[str, int] = field(default_factory=dict)  # dose items still to get, for the plan to gather
    make_hours: float = 0.0  # the gatherer's per-unit estimate for them (part of `hours`)


def _dose_item(name: str, holdings: dict[str, int], made: set[str]) -> tuple[str, int, int] | None:
    """(item to get, doses per item, doses already held) for a boost named `name`: the dose a recipe actually
    makes ("Super woodcutting potion (3)": Herblore; decanting doesn't make doses), or the item itself (a stout)."""
    held = 0
    family = []
    for item, n in holdings.items():
        if (m := _DOSE.match(item)) and m[1] == name:
            held += n * int(m[2])
    for item in made:
        if (m := _DOSE.match(item)) and m[1] == name:
            family.append((int(m[2]), item))
    if family:
        doses, item = max(family)
        return item, doses, held
    if name in made or name in holdings:
        return name, 1, holdings.get(name, 0)
    return None


def stew_plan(gatherer: Gatherer, skill: str, level: int, work_hours: float) -> BoostPlan | None:
    """Holding `skill` at `level` for `work_hours` with spicy stews, or None when the player can't make them, no
    spice moves the skill or the gap is beyond a stew. See the module notes: attempts, not doses."""
    p = gatherer.ctx.player
    colour = next((c for c, skills in SPICE_SKILLS.items() if skill in skills), None)
    made = p.quests.get(STEW_MAKING_QUEST)
    if colour is None or not (made and made.done):
        return None
    gap = level - p.level(skill)
    chance, minutes = stew_odds(p, gap)
    if gap <= 0 or chance <= 0:
        return None
    rolls = math.ceil(work_hours * 60 / minutes) if work_hours > 0 else 1  # good rolls needed, one per stretch
    stews = math.ceil(rolls / chance)
    held_doses = sum(n * int(m[2]) for item, n in p.holdings.items()
                     if (m := _DOSE.match(item)) and m[1] == f"{colour} spice")
    spice_short = max(0, stews * STEW_SPICE_DOSES - held_doses)
    spice_hours = spice_short / (SPICE_DOSES_PER_KILL * HELL_RAT_KILLS_PER_HOUR)
    to_make = max(0, stews - p.holdings.get("Stew", 0))
    make_hours = 0.0
    if to_make:
        src = gatherer.source("Stew")
        if src is None or src.unlock:
            return None
        make_hours = to_make * src.cost_per_unit
    # Bad rolls: the skill comes back with a restore dose where the bank has them, else by waiting.
    q = p.quests.get(STEW_ODDS_QUEST)
    bad = stews * STEW_NEGATIVE[bool(q and q.done)]
    restores = sum(n * int(m[2]) for item, n in p.holdings.items() if (m := _DOSE.match(item)) and m[1] in RESTORES)
    waited = max(0.0, bad - restores)
    recover_hours = (min(bad, restores) * RESTORE_SECONDS + waited * STEW_NEGATIVE_LEVELS * 60) / 3600
    recover = (f"; ~{bad:.0f} bad roll{'s' if round(bad) != 1 else ''} lower the skill: "
               + ("a restore dose each" if not waited else f"~{waited * STEW_NEGATIVE_LEVELS:.0f} min waiting it back, "
                  "or restore potions")) if bad >= 0.5 else ""
    hours = stews * STEW_SECONDS / 3600 + spice_hours + make_hours + recover_hours
    spice = (f"{spice_short:,} doses of {colour.lower()} spice from hell-rats, ~{spice_hours:.1f}h with your cat "
             f"(ASSUMED rate: {HELL_RAT_KILLS_PER_HOUR} kills/h)") if spice_short else f"{colour.lower()} spice held"
    return BoostPlan("Spicy stew", level, stews, "Stew", 0, hours, 0.0,
                     [f"boost {skill} by {gap} or more with spicy stews: a {chance:.0%} roll a stew, ~{minutes:.1f} min "
                      f"a good roll, so ~{stews:,} stew{'s' if stews != 1 else ''} ({spice}{recover})"],
                     {"Stew": to_make} if to_make else {}, make_hours)


def plan_boost(gatherer: Gatherer, skill: str, level: int, work_hours: float) -> BoostPlan | None:
    """The cheapest way to hold `skill` at `level` or more for `work_hours` of gated work, or None when no boost
    the player can use reaches it."""
    from .recommend.catalogue import by_output
    from .recommend.gathering import CALENDAR_HOUR_COST

    p = gatherer.ctx.player
    base = p.level(skill)
    if level <= base:
        return None
    holdings, best = p.holdings, None
    made = {o for o, rs in by_output().items() if any(not r.get("conversion") for r in rs)}
    for b in boosts():
        if skill not in b["skills"] or (top := boosted(base, b)) < level:
            continue
        if b.get("daily_minutes"):
            if not has_banner(p):
                continue
            days = math.ceil(work_hours * 60 / b["daily_minutes"])
            plan = BoostPlan(b["label"], top, 0, None, 0, days * 24 * CALENDAR_HOUR_COST, days * 24,
                             [f"boost {skill} to {top} with the {p.boosts['banner']} banner "
                              f"({days:,} day{'s' if days != 1 else ''} of 30-minute sessions)"])
        else:
            found = _dose_item(b["name"], holdings, made)
            if found is None:
                continue
            item, per_item, held = found
            minutes = b.get("minutes", STATIC_MINUTES) if b["static"] else top - level + 1
            doses = math.ceil(work_hours * 60 / minutes)
            to_make = math.ceil(max(0, doses - held) / per_item)
            make_hours = 0.0
            if to_make:
                # A chain with unsourced inputs still counts: the plan gathers it and lists what's missing.
                src = gatherer.source(item)
                if src is None or src.unlock:
                    continue
                make_hours = to_make * src.cost_per_unit
            how = ", ".join(x for x in (f"{min(held, doses):,} banked" if held else "",
                                        f"{to_make:,} {item} to make" if to_make else "") if x)
            plan = BoostPlan(b["label"], top, doses, item, held, doses * DRINK_SECONDS / 3600 + make_hours, 0.0,
                             [f"boost {skill} to {top} with {b['label']} ({doses:,} dose{'s' if doses != 1 else ''}"
                              f", ~{minutes} min each; {how})"], {item: to_make} if to_make else {}, make_hours)
        if best is None or plan.hours < best.hours:
            best = plan
    stew = stew_plan(gatherer, skill, level, work_hours)
    if stew is not None and (best is None or stew.hours < best.hours):
        best = stew
    return best
