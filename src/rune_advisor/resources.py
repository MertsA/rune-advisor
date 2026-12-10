"""Bonus-XP resources the planner can spend instead of grinding: lamps, stars, penguin points,
weekly/daily D&Ds, etc.

A resource has a small acquisition cost (hours to go claim it) and gives xp, either a fixed
amount or scaled by the target skill's level. The planner spends resources first when they
beat grinding xp/hr, so a goal like "level 90 Woodcutting for achievement X" can be mostly
paid for by lamps sitting in the bank.

Definitions come from src/rune_advisor/data/xp_resources.toml plus [[resources]] in rune_advisor.toml.
Stock (how many units you have) comes from the definition, or from the exported inventories
(bank + backpack + worn...) via `item`. Two kinds need no definition: task-set antique lamps held as items
("Antique lamp (Elite Ardougne Tasks)", the wiki's name, which data/item_names.json uses) take their xp and
level floor from data/achievement_xp.json; and penguin points (PlayerState.penguin_points, from
overrides.toml: no exported var holds them, TOKEN_DD_PENGUIN_HIDE_SEEK reads 0) buy Spy Club lamps at
Larry/Chuck, 1/2/4/8 points for a small/medium/large/huge prismatic lamp's xp, so a point is a small lamp
(or 10,000 coins, not modelled).

Bonus xp (https://runescape.wiki/w/Bonus_experience) works differently from lamps: it isn't xp
itself but a per-skill pool paid out 1:1 on top of trained xp until it runs out, so it can at
most halve a grind. Sources are the player's banked pool (PlayerState.bonus_xp), fallen stars in
the bank, and Fort Forinthry rested xp (PlayerState.rested_xp: 100 points = one small prismatic
star in the chosen skill, all cashed in at once with Aster). Free-to-play players can't use it.
"""

from __future__ import annotations

import json
import math
import re
import tomllib
from functools import cache
from dataclasses import dataclass, field
from . import datapkg
from typing import Any, Callable

from .models import PlayerState
from .xp import SKILL_ALIASES, lamp_xp, level_at_xp, star_xp, xp_at


@dataclass
class Resource:
    name: str
    source: str = ""
    # xp per unit = xp_fixed + xp_per_level * current level of the skill it is used on.
    xp_fixed: float = 0.0
    xp_per_level: float = 0.0
    # Standard lamp size (small/medium/large/huge/giant): xp comes from the wiki lamp table.
    lamp: str | None = None
    # Fallen star size: gives *bonus* xp (star_xp(level, size) * scale per unit), see module doc.
    star: str | None = None
    scale: float = 1.0
    # Every unit is used in one go (rested xp is cashed in all at once).
    all_at_once: bool = False
    units: int = 0
    hours_per_unit: float = 0.0
    skills: set[str] | None = None  # None = any skill
    cadence: str = "stock"  # stock | daily | weekly | once
    item: str | None = None  # item name to count across the player's exported inventories
    # Only count the item when the export's item id matches (variants sharing a name: the two Effigy lamps).
    item_id: int | None = None
    # The skill must be at least this level to take the xp (task-set antique lamps: 85 for an elite set).
    min_level: int = 1
    verified: bool = False  # False until the xp formula has been checked against the wiki
    # Bonus xp that should be placed now, not kept for a later grind: the free_xp track picks its skill and level
    # plans leave it alone. Black pearls cannot be banked (a backpack slot until cracked); rested xp stops
    # accruing at the Town Hall's cap.
    spend_first: bool = False
    # xp per unit at a level, for rewards with a curve of their own (reward books); beats xp_fixed/xp_per_level.
    xp_fn: Callable[[int], float] | None = None
    # The xp is trained xp (a Dream of Iaia station's actions): banked bonus xp pays out on top of it, 1:1 while it
    # lasts, as it does on a grind. Lamps and the like are not trained xp and get no bonus.
    trained: bool = False
    # Hours of the skill's own training inside hours_per_unit (an engram's memory strands come with any Divination
    # training): paid at the plan's rate where the unit is spent, so only the rest of the price competes with training.
    train_hours: float = 0.0
    # Recurring resources come in by the real day (a weekly D&D, herb patches): `per_day` units a day on top of
    # `units`, and `day_cap` = (group, units a day the group shares: herb patches a day, whatever the seed). A level
    # plan sizes them to the days it lasts (for_window); without a window only `units` counts.
    per_day: float = 0.0
    day_cap: tuple[str, float] | None = None
    # Spent even where it pays less than training: part of a bigger buy that does (herb patches planted for the
    # favour that buys Plant Power's next tier; the level planner tries with and without, herb_runs).
    forced: bool = False

    def xp_per_unit(self, level: int, skill: str | None = None) -> float:
        if self.xp_fn:
            return self.xp_fn(level)
        if self.star:
            return star_xp(level, self.star) * self.scale
        if self.lamp:
            return lamp_xp(level, self.lamp)
        # No elite-skill discount: the wiki's Invention page says fixed rewards are halved there, but an Antique lamp
        # (Elite Ardougne Tasks) rubbed on Invention 85 paid the full 50,000 (tested on the beta, 2026-11-11). `skill`
        # is kept for resources that may yet pay by skill.
        return self.xp_fixed + self.xp_per_level * level

    @property
    def bonus(self) -> bool:
        return self.star is not None

    def applies_to(self, skill: str) -> bool:
        return self.skills is None or skill in self.skills


@dataclass
class ResourcePool:
    resources: list[Resource] = field(default_factory=list)

    def for_skill(self, skill: str) -> list[Resource]:
        return [r for r in self.resources if r.units > 0 and r.applies_to(skill)]


def recurring(pool: ResourcePool | None) -> bool:
    return bool(pool) and any(r.per_day or r.day_cap for r in pool.resources)


def for_window(pool: ResourcePool, days: float) -> ResourcePool:
    """The pool over a plan lasting `days` real days: each recurring resource's `per_day` units added, then each
    `day_cap` group held to its units a day, given to its members by xp a unit (best first, as plan_level spends)."""
    from dataclasses import replace

    out: list[Resource] = []
    groups: dict[str, tuple[float, list[int]]] = {}
    for r in pool.resources:
        if not (r.per_day or r.day_cap):
            out.append(r)
            continue
        out.append(replace(r, units=r.units + int(r.per_day * days + 0.5)))
        if r.day_cap:
            group, a_day = r.day_cap
            groups.setdefault(group, (a_day, []))[1].append(len(out) - 1)
    for a_day, members in groups.values():
        left = int(a_day * days + 0.5)
        for i in sorted(members, key=lambda i: -out[i].xp_per_unit(max(out[i].min_level, 1))):
            take = min(out[i].units, left)
            out[i] = replace(out[i], units=take)
            left -= take
    return ResourcePool(out)


def _parse(entry: dict[str, Any]) -> Resource:
    skills = entry.get("skills")
    return Resource(
        name=entry["name"], source=entry.get("source", ""),
        xp_fixed=float(entry.get("xp_fixed", 0)), xp_per_level=float(entry.get("xp_per_level", 0)),
        units=int(entry.get("units", 0)), hours_per_unit=float(entry.get("hours_per_unit", 0)),
        skills={SKILL_ALIASES.get(s, s) for s in skills} if skills else None, cadence=entry.get("cadence", "stock"),
        item=entry.get("item"), item_id=entry.get("item_id"), lamp=entry.get("lamp"), star=entry.get("star"),
        min_level=int(entry.get("min_level", 1)),
        # Lamp and star xp come from the wiki table, so those are verified by construction.
        verified=bool(entry.get("verified", entry.get("lamp") is not None or entry.get("star") is not None)),
    )


def load_pool(player: PlayerState, extra: list[dict[str, Any]] | None = None) -> ResourcePool:
    raw = tomllib.loads(datapkg.path("xp_resources.toml").read_text())
    pool = [_parse(e) for e in raw.get("resources", []) + (extra or [])]
    for r in pool:
        if r.item and r.item in player.holdings:
            if r.item_id is not None and player.item_ids.get(r.item) != r.item_id:
                continue
            r.units = player.holdings[r.item]
    pool += star_resources(player.holdings)
    pool += book_resources(player)
    pool += set_lamp_resources(player.holdings)
    if player.penguin_points:
        pool.append(Resource(name="Penguin points", source="Larry/Chuck at the Ardougne Zoo (Spy Club lamps)",
                             lamp="small", units=player.penguin_points, hours_per_unit=PENGUIN_POINT_HOURS,
                             verified=True))
    pool += iaia_resources(player)
    from . import hall_of_memories, memorial_to_guthix  # engrams and memory-storage bots: Divination xp

    pool += memorial_to_guthix.resources(player)
    pool += hall_of_memories.resources(player)
    from . import dnd, herb_runs  # by the real day: sized to each level plan's days (for_window)

    pool += herb_runs.resources(player)
    pool += dnd.resources(player)
    from . import uncharted_isles  # a claimed island's nodes, so much a day

    pool += uncharted_isles.resources(player)
    if player.rested_xp:
        pool.append(Resource(name="rested xp", source="Aster (Fort Forinthry Town Hall)", star="small",
                             scale=0.01, units=player.rested_xp, all_at_once=True, cadence="regen",
                             spend_first=player.rested_xp >= rested_cap(player),
                             hours_per_unit=0.1 / player.rested_xp, verified=True))
    return ResourcePool(pool)


def iaia_resources(player: PlayerState) -> list[Resource]:
    """The Dream of Iaia's built stations (basecamp.py): the xp stored in each plus what the base camp's spare
    resources can still add, paid 175 xp an action every 1.8 seconds in the station's skill. Context.level_plan
    resizes a station for each plan (the spend-or-wait choice, the workers' intake over the plan's hours)."""
    from . import basecamp

    out = []
    per_action = basecamp.data()["dream_of_iaia"]["xp_per_action"]
    for skill in basecamp.data()["dream_of_iaia"]["stations"]:
        found = basecamp.station_xp(player, skill)
        if not found or sum(found) < per_action:
            continue
        stored, extra = found
        how = f"{stored:,} xp stored" + (f" + {extra:,} from spare base camp resources" if extra else "")
        out.append(Resource(name=f"Dream of Iaia {skill} station", source=f"Dream of Iaia ({how})",
                            xp_fixed=per_action, units=(stored + extra) // per_action, skills={skill},
                            hours_per_unit=basecamp.seconds_per_action() / 3600, verified=True, trained=True))
    return out


# A completed task set's antique lamps, named as the wiki does ("Antique lamp (Elite Ardougne Tasks)").
_SET_LAMP = re.compile(r"^Antique lamp \((?P<tier>Easy|Medium|Hard|Elite) (?P<area>.+) Tasks\)$")
LAMP_RUB_HOURS = 0.002  # a click
# One Spy Club trip spread over a full balance (250 points): 1 point = a small lamp, 8 = a huge one, bought in bulk.
PENGUIN_POINT_HOURS = 0.1 / 250


@cache
def _achievement_xp() -> dict[str, dict]:
    return json.loads(datapkg.path("achievement_xp.json").read_text())


def set_lamp_resources(holdings: dict[str, int]) -> list[Resource]:
    """Task-set antique lamps among the player's items: a fixed xp in any skill at or above the set's level
    floor (data/achievement_xp.json, the same rows task_sets values a set's reward by)."""
    found = []
    for name, count in holdings.items():
        if not (m := _SET_LAMP.match(name)):
            continue
        rows = (_achievement_xp().get(f"{m['area']} Set Tasks - {m['tier']}") or {}).get("choice") or []
        if not rows:
            continue
        skills = rows[0].get("skills")
        found.append(Resource(name=name, source=f"{m['area']} {m['tier'].lower()} tasks", xp_fixed=float(rows[0]["xp"]),
                              min_level=int(rows[0].get("min_level", 1)), units=count, hours_per_unit=LAMP_RUB_HOURS,
                              skills=None if skills in (None, "any") else {SKILL_ALIASES.get(x, x) for x in skills},
                              verified=True))
    return found


# "Small prismatic fallen star", "Bonus XP star (huge)", "Large fallen star (Attack)"...
_STAR_NAMES = [
    re.compile(r"^(?P<size>small|medium|large|huge|giant) prismatic fallen star$", re.I),
    re.compile(r"^bonus xp star \((?P<size>small|medium|large|huge)\)$", re.I),
    re.compile(r"^(?P<size>small|medium|large|huge) fallen star \((?P<skill>[a-z]+)\)$", re.I),
]


# Items that pay a fallen star's bonus xp under another name: the black pearls from the weekly Agoroth fight
# ("experience equal to that of a medium fallen star", the wiki's Black pearl page; any skill). The quest's
# own pearls, "Black pearl (A Shadow over Ashdale)", pay differently and are not counted.
STAR_LIKE = {"Black pearl": "medium"}
UNBANKABLE = {"Black pearl"}  # the wiki's infobox: bankable = No
# Rested xp held stops growing at the Town Hall's cap (tier 1: 500, tier 2: 1,000, tier 3: 1,500; the wiki's Town
# Hall tiers). The tier is the export's PLAYER_FORT_BUILDING_TOWNHALL (plugin 0.5.0): 3 with every fort building at
# tier 3 (beta, 2026-11-26), so the value is the tier and 0 none built. Without it, from the lowest cap up the
# balance may be full.
RESTED_CAPS = (500, 1_000, 1_500)
TOWN_HALL_VAR = "PLAYER_FORT_BUILDING_TOWNHALL"


def rested_cap(player: PlayerState) -> int:
    """The rested xp cap of the player's Town Hall tier; the lowest cap when the export doesn't say."""
    tier = getattr(player, "vars", {}).get(TOWN_HALL_VAR)
    if isinstance(tier, int) and 1 <= tier <= len(RESTED_CAPS):
        return RESTED_CAPS[tier - 1]
    cap = getattr(player, "vars", {}).get("CHAT_RESTED_XP_CAP")  # the game's rested xp message (exporter, chatAccess)
    if isinstance(cap, int) and cap > 0:
        return cap
    return RESTED_CAPS[0]


def star_resources(holdings: dict[str, int]) -> list[Resource]:
    """Bonus-xp stars among the player's items (prismatic ones work on any skill)."""
    found = []
    for name, count in holdings.items():
        if name in STAR_LIKE:
            found.append(Resource(name=name, star=STAR_LIKE[name], units=count, verified=True,
                                  spend_first=name in UNBANKABLE, hours_per_unit=LAMP_RUB_HOURS))
            continue
        for pattern in _STAR_NAMES:
            if m := pattern.match(name):
                skill = (m.groupdict().get("skill") or "").capitalize()
                skill = SKILL_ALIASES.get(skill, skill)
                found.append(Resource(name=name, star=m["size"].lower(), units=count, verified=True,
                                      skills={skill} if skill else None))
                break
    return found


def troll_book_xp(level: int) -> float:
    """Troll Invasion's reward book after a full defence: 8 x (L^2 - 2L + 100) in the chosen skill (the wiki's
    formula; a partial run pays its share of the waves)."""
    return 8 * (level * level - 2 * level + 100)


# Rush of Blood's reward book: the wiki gives three figures only, at level 99 after all 20 waves (bronze 7,500,
# silver 13,153, platinum 23,294) and says the xp depends on the challenge, the waves and the level. The item
# does not say which run it came from, so it counts as the least of them, and the level curve is assumed to be
# the Troll Invasion book's shape.
RUSH_BOOK_XP_AT_99 = 7_500


def rush_book_xp(level: int) -> float:
    return RUSH_BOOK_XP_AT_99 * troll_book_xp(level) / troll_book_xp(99)


# The two books are both "Reward book" in game; the export's item id tells them apart.
TROLL_BOOK_IDS, RUSH_BOOK_IDS = {20935, 20936}, {32193}


def book_resources(player: PlayerState) -> list[Resource]:
    """D&D reward books among the player's items: xp in any skill, read whenever the player likes."""
    found = []
    for name, count in player.holdings.items():
        item_id = player.item_ids.get(name)
        if item_id in TROLL_BOOK_IDS or (item_id is None and name == "Reward book"):
            found.append(Resource(name="Reward book (Troll Invasion; a full defence assumed)", source="Troll Invasion",
                                  xp_fn=troll_book_xp, units=count, hours_per_unit=LAMP_RUB_HOURS, verified=True))
        elif item_id in RUSH_BOOK_IDS or (item_id is None and name == "Reward book (Rush of Blood)"):
            found.append(Resource(name="Reward book (Rush of Blood; at least this: a bronze run assumed)",
                                  source="Rush of Blood", xp_fn=rush_book_xp, units=count,
                                  hours_per_unit=LAMP_RUB_HOURS))
    return found


@dataclass
class LevelPlan:
    hours: float
    steps: list[str]
    resource_xp: float = 0.0
    # Bonus xp paid out during the grind (the grind itself is that much shorter in actions).
    bonus_xp: float = 0.0
    grind_hours: float = 0.0
    # Part of the grind needs materials we have no recipe data for (so hours are a lower bound).
    materials_unmodelled: bool = False
    # Gathering the missing materials: coins spent in shops, and xp other skills get along the way.
    gather_coins: float = 0.0
    alch_gp: float = 0.0  # coins from high-alching the training's drops that this plan spent on shops
    calendar_hours: float = 0.0  # farming growth time the plan waits on (not play time)
    reputation: dict[str, float] = field(default_factory=dict)  # Menaphos reputation earned, by faction
    byproduct_xp: dict[str, float] = field(default_factory=dict)
    # What the plan uses up (for planning several goals in a row): resource units by name, and items.
    resources_used: dict[str, int] = field(default_factory=dict)
    items_used: dict[str, int] = field(default_factory=dict)
    # Materials the grind needs beyond the player's holdings (gathering isn't modelled yet).
    materials_short: dict[str, int] = field(default_factory=dict)
    # Urn payouts during the grind (boosts.best_urn): like bonus xp, the grind is that much shorter in actions.
    urn_xp: float = 0.0
    # Rates the plan leans on that are flagged for checking (a combat spot past the guide's kill rate): also in steps.
    flags: list[str] = field(default_factory=list)


def plan_level(cost, pool: ResourcePool | None, skill: str, current_xp: int, current_level: int,
               target_xp: int, banked_bonus: float = 0.0, use_bonus: bool = True, urn=None) -> LevelPlan:
    """Cheapest mix of resources + grinding to go from current_xp to target_xp.

    Lamps (and other direct-xp resources) are spent first when they beat grinding; the rest is
    trained, with bonus xp (`banked_bonus` already in the skill, then rested xp and stars as
    needed) paid out on top. `use_bonus=False` for free-to-play, where bonus xp can't be used.
    `urn` (a boosts.Urn) pays `urn.share` of the trained xp on top; making the urns costs time.

    Each call assumes the whole pool is available (goals are ranked independently);
    a future multi-goal planner should deduct resources as it commits to goals.
    """
    need = target_xp - current_xp
    if need <= 0:
        return LevelPlan(0.0, [])
    hours, steps, used_xp = 0.0, [], 0.0
    used: dict[str, int] = {}
    bonus_left = float(banked_bonus) if use_bonus else 0.0  # banked bonus xp a trained resource can draw on
    # Resources are spent where they open: those usable now first, then training up to the next level a resource
    # needs (min_level: an elite task set's lamps at 85, an engram's energy tier), spending again there.
    pending = [r for r in (pool.for_skill(skill) if pool else []) if not r.bonus]
    segments: list[tuple[int, int]] = []  # the trained stretches (from xp, to xp) between spending points
    xp_now = spent_at = current_xp
    while True:
        level = current_level if xp_now == current_xp else level_at_xp(skill, xp_now)
        later = xp_now != current_xp
        grind_rate = cost.rate(skill, level)
        options = []
        for r in pending:
            if used.get(r.name, 0) >= r.units or level < r.min_level:
                continue
            xp = r.xp_per_unit(level, skill)
            if xp <= 0:
                continue
            xp += r.train_hours * grind_rate
            per_hour = xp / r.hours_per_unit if r.hours_per_unit > 0 else math.inf
            if per_hour > grind_rate or r.forced:
                options.append((per_hour, r))
        for _, r in sorted(options, key=lambda o: o[0], reverse=True):
            if need <= 0:
                break
            # One unit at a time: level-scaled xp grows as each unit raises the level.
            n, gained, paid = 0, 0.0, 0.0
            while used.get(r.name, 0) + n < r.units and need > 0:
                xp = r.xp_per_unit(level_at_xp(skill, xp_now), skill) + r.train_hours * grind_rate
                extra = min(xp, bonus_left) if r.trained else 0.0  # bonus xp on top of trained xp
                bonus_left -= extra
                paid += extra
                xp += extra
                n, gained, used_xp, need, xp_now = n + 1, gained + xp, used_xp + xp, need - xp, xp_now + xp
            hours += n * r.hours_per_unit
            used[r.name] = used.get(r.name, 0) + n
            flag = "" if r.verified else " (xp unverified)"
            with_bonus = f", {paid:,.0f} of it banked bonus xp" if paid else ""
            at = f"at {skill} {level}: " if later else ""
            steps.append(f"{at}use {n} x {r.name}{f' from {r.source}' if r.source else ''} on {skill} "
                         f"(~{gained:,.0f} xp{with_bonus}){flag}")
        if need <= 0:
            break
        if xp_now != spent_at:  # a lump raised the level: look again from there before training on
            spent_at = xp_now
            continue
        nxt = min((r.min_level for r in pending if used.get(r.name, 0) < r.units and r.min_level > level),
                  default=None)
        if nxt is None or xp_at(skill, nxt) >= target_xp:
            break
        reach = int(xp_at(skill, nxt))
        segments.append((int(xp_now), reach))
        need -= reach - xp_now
        xp_now = spent_at = reach
    plan = LevelPlan(hours, steps, used_xp, resources_used=used)
    if need <= 0 and not segments:
        return plan
    if need > 0:
        segments.append((int(xp_now), int(target_xp)))
    total = sum(b - a for a, b in segments)
    start = segments[0][0]
    bonus = _gather_bonus(plan, pool, skill, level_at_xp(skill, start), total, bonus_left) if use_bonus else 0.0
    if banked_bonus and not use_bonus:
        steps.append(f"{banked_bonus:,.0f} banked {skill} bonus xp can't be used on free-to-play")

    def stretch_hours(lo: float, hi: float) -> float:
        """Training hours for the trained xp between `lo` and `hi`, counted along the segments."""
        out, seen = 0.0, 0.0
        for a, b in segments:
            s, e = max(lo, seen), min(hi, seen + b - a)
            if e > s:
                out += cost.hours_for_xp(skill, int(a + s - seen), int(a + e - seen))
            seen += b - a
        return out

    # Each trained xp is worth 1 + bonus (while bonus lasts) + urn share. Bonus xp pays 1:1 on the
    # first `bonus` trained xp, so it covers (2 + u) * bonus of the climb; after that, 1 + u per xp.
    u = urn.share if urn else 0.0
    boosted = min(total, int((2 + u) * bonus))
    grind = stretch_hours(0, boosted) / (2 + u) + stretch_hours(boosted, total) / (1 + u)
    trained = boosted / (2 + u) + (total - boosted) / (1 + u)
    plan.bonus_xp, plan.grind_hours = boosted / (2 + u), grind
    plan.hours += grind
    if urn:
        plan.urn_xp = trained * u
        n = urn.count(trained)
        # Getting the urns' inputs can train this skill itself (mining clay for mining urns): that xp is
        # trained xp too (and fills urns), so the grind shrinks by it. Other skills' xp is a by-product.
        own = n * urn.material_xp.get(skill, 0.0)
        if own > 0 and trained > 0:
            keep = max(0.0, 1 - own / trained)
            plan.hours -= grind * (1 - keep)
            plan.grind_hours = grind = grind * keep
        plan.hours += n * urn.hours_each
        if urn.rune:
            plan.items_used[urn.rune] = plan.items_used.get(urn.rune, 0) + n
        how = f"make them (~{n * urn.hours_each:.1f}h incl. clay)" if urn.hours_each else "buy or make them"
        if urn.crafting_xp:
            plan.byproduct_xp["Crafting"] = plan.byproduct_xp.get("Crafting", 0) + n * urn.crafting_xp
            how += f", ~{n * urn.crafting_xp:,.0f} Crafting xp"
        for s_, v in urn.material_xp.items():
            plan.byproduct_xp[s_] = plan.byproduct_xp.get(s_, 0) + n * v
        if urn.material_xp:
            how += ", their inputs give " + ", ".join(f"~{n * v:,.0f} {s_} xp" for s_, v in sorted(urn.material_xp.items()))
            if own > 0:
                how += f" ({skill}: counted toward the goal)"
        if urn.enhanced:
            how += ", urn enhancer: +25%, 20 charges each"
        steps.append(f"carry {n:,} {urn.name}s ({how}"
                     + (f", {n:,} {urn.rune}" if urn.rune else "") + f"): +{plan.urn_xp:,.0f} xp")
    if used_xp or plan.bonus_xp or urn:
        steps.append(f"then train {skill} ~{grind:.1f}h" + (" in all, between the levels above" if len(segments) > 1 else ""))
    return plan


def _gather_bonus(plan: LevelPlan, pool: ResourcePool | None, skill: str, level: int, need: float,
                  banked: float) -> float:
    """Bonus xp available for a grind of `need` xp: what's banked, topped up from rested xp and
    stars until it covers half the grind (more can't be paid out)."""
    bonus = banked
    if banked:
        plan.steps.append(f"{banked:,.0f} banked {skill} bonus xp pays out during the grind")
    # Rested xp first: it refills for free while logged out, stars don't come back.
    extras = sorted((r for r in (pool.for_skill(skill) if pool else []) if r.bonus),
                    key=lambda r: (not r.all_at_once, r.skills is None))
    for r in extras:
        if bonus >= need / 2:
            break
        n = r.units if r.all_at_once else min(r.units, math.ceil((need / 2 - bonus) / r.xp_per_unit(level)))
        gained = n * r.xp_per_unit(level)
        bonus += gained
        plan.hours += n * r.hours_per_unit
        plan.resources_used[r.name] = plan.resources_used.get(r.name, 0) + n
        if r.all_at_once:
            refill = " (refills 4/h while logged out)" if r.cadence == "regen" else ""
            plan.steps.append(f"cash in {n:,} {r.name} with {r.source} for {skill} bonus xp (~{gained:,.0f}){refill}")
        else:
            plan.steps.append(f"use {n} x {r.name} on {skill} (~{gained:,.0f} bonus xp)")
    return bonus
