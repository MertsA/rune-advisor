"""Elite Dungeons (Temple of Aminishi, Dragonkin Laboratory, The Shadow Reef): anything inside one is a share of a
run from the door, never a monster to walk up to.

Before 2026-12-04 a dungeon's boss was rated as its own fight: Masuta the Ascended's 550,000 life points at the
player's damage plus ten seconds, ~21 kills an hour, so his 1 in 20 warspear read as an hour's work. Getting to him
means the dungeon's first section, the Sanctum Guardian and the second section, solo, on every attempt (the user,
who has only cleared it in story mode: enemies there have half the life points, deal a tenth of the damage and drop
nothing but lore books).

What is known (data/elite_dungeons.json, scripts/build_elite_dungeons.py, from the wiki): each dungeon's three
bosses in order, the pool four mini-bosses a run are drawn from, its ordinary monsters, and the solo money making
guide's full runs an hour with the levels, weapon tier and supplies it assumes. What is ASSUMED, and said wherever
a rate is shown: the three bosses split a run into equal thirds; a kind of ordinary monster is met MOBS_PER_RUN
times a run; a player with no normal-mode kill of the boss on record runs at UNPROVEN_PACE of the guide's pace;
the guide's recommended levels are needed. Nothing here says whether the player survives a pack or a boss's
mechanics: the sustain model has only listed max hits, by which a pack is harmless, and that is not the game.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache

from . import datapkg
from .models import PlayerState
from .xp import SKILL_ALIASES

DATA = "elite_dungeons.json"
MOBS_PER_RUN = 20.0  # ASSUMED: kills of one kind of ordinary monster in a full run
UNPROVEN_PACE = 1 / 3  # ASSUMED: of the guide's pace, with no normal-mode kill of the boss on record
MIN_GEAR_FACTOR = 0.3  # as drops.MIN_BOSS_GEAR_FACTOR
COMBAT_SKILLS = ("Attack", "Ranged", "Magic", "Necromancy")  # the guide wants one of them, whichever is used


@cache
def data() -> dict:
    path = datapkg.path(DATA)
    return json.loads(path.read_text()) if path.is_file() else {"dungeons": {}, "minibosses_per_run": 4}


@dataclass(frozen=True)
class Place:
    dungeon: str
    role: str  # boss | miniboss | mob
    index: int  # a boss's place in the run, from 0


@cache
def _places() -> dict[str, Place]:
    out: dict[str, Place] = {}
    for name, d in data()["dungeons"].items():
        for role, key in (("mob", "mobs"), ("miniboss", "minibosses"), ("boss", "bosses")):
            for i, source in enumerate(d.get(key) or []):
                out.setdefault(source, Place(name, role, i if role == "boss" else 0))
        for i, source in enumerate(d.get("bosses") or []):  # a boss is a boss wherever else it is listed
            out[source] = Place(name, "boss", i)
    return out


def place(source: str) -> Place | None:
    """Where in an Elite Dungeon a drop source is, or None for anything outside the three."""
    return _places().get(source)


def bosses_of(source: str) -> list[str]:
    """The three bosses, in order, of the dungeon a source is in ([] outside one): a full run kills each once."""
    p = place(source)
    return list(data()["dungeons"][p.dungeon].get("bosses") or []) if p else []


def quests(source: str) -> list[str]:
    """Quests the dungeon's door wants."""
    p = place(source)
    return list(data()["dungeons"][p.dungeon].get("quests") or []) if p else []


def needs(player: PlayerState, source: str) -> dict[str, int]:
    """Levels the solo guide recommends that the player lacks (one combat skill, the player's best, and every
    other skill it lists): ASSUMED needed, since its pace is all there is to go by."""
    p = place(source)
    if p is None:
        return {}
    out: dict[str, int] = {}
    best = max(COMBAT_SKILLS, key=player.level)
    for skill, level in (data()["dungeons"][p.dungeon].get("recommended") or {}).items():
        skill = SKILL_ALIASES.get(skill, skill)
        if skill in COMBAT_SKILLS and skill != best:
            continue
        if player.level(skill) < level:
            out[skill] = int(level)
    return out


def _boss_for(p: Place) -> str:
    """The boss a place's record is read from: itself, else the dungeon's first."""
    d = data()["dungeons"][p.dungeon]
    return d["bosses"][p.index if p.role == "boss" else 0]


def proven(player: PlayerState, boss: str) -> bool | None:
    """Has the player killed this boss outside story mode? The game's achievement named for the boss tests its
    group and solo kill counters (story kills aren't counted). None when the export has no such achievement."""
    want = boss.lower().removeprefix("the ")
    for a in player.achievements.values():
        if a.name.lower().removeprefix("the ") == want and a.requirements:
            return bool(a.completed or a.requirements[0].get("complete"))
    return None


@dataclass(frozen=True)
class Rate:
    per_hour: float  # kills of the source an hour
    runs_per_hour: float  # full runs an hour at the player's pace
    style: str
    how: str
    proven: bool | None
    dungeon: str


def rate(player: PlayerState, source: str) -> Rate | None:
    """Kills an hour of something inside an Elite Dungeon, as a share of solo runs at the guide's pace scaled for
    the player; None outside the three dungeons, for a free player, or with no guide. Levels and quests are the
    caller's to cost (`needs`, `quests`)."""
    from .gear import STYLES
    from .mechanics import combat

    p = place(source)
    if p is None or not player.members:
        return None
    d = data()["dungeons"][p.dungeon]
    if not d.get("runs_per_hour"):
        return None
    boss = _boss_for(p)
    target = combat.monster(boss)
    tier = d.get("weapon_tier") or 90
    if target and target.get("life_points"):
        style, factor = max(((s, combat.fitted_dps(player, s, target) / max(1e-9, combat.reference_dps(99, tier, target, s)))
                             for s in STYLES), key=lambda t: t[1])
    else:
        from .gear import best_loadout, typical_damage
        style, factor = max(((s, best_loadout(player, s).ability_damage / typical_damage(s, tier)) for s in STYLES),
                            key=lambda t: t[1])
    factor = max(MIN_GEAR_FACTOR, min(1.0, factor))
    known = proven(player, boss)
    pace = 1.0 if known else UNPROVEN_PACE
    runs = d["runs_per_hour"] * factor * pace
    how = f"{p.dungeon} solo runs: the guide's {d['runs_per_hour']:g} an hour"
    if factor < 1:
        how += f" x{factor:.2f} for your {style} weapon against its tier {tier}"
    if not known:
        how += (f", x{pace:.2f} ASSUMED with no kill of {boss} outside story mode on record" if known is False
                else f", x{pace:.2f} ASSUMED (the export doesn't say whether you have killed {boss})")
    if p.role == "boss":
        thirds = p.index + 1
        per_hour = runs * 3 / thirds
        how += ("; the first boss, a third of a run ASSUMED" if thirds == 1
                else "; behind the first boss, two thirds of a run ASSUMED" if thirds == 2
                else "; the last boss, a full run")
    elif p.role == "miniboss":
        share = data().get("minibosses_per_run", 4) / max(1, len(d.get("minibosses") or []))
        per_hour = runs * share
        how += f"; one of {len(d['minibosses'])} mini-bosses, {data().get('minibosses_per_run', 4)} drawn a run"
    else:
        per_hour = runs * MOBS_PER_RUN
        how += f"; {MOBS_PER_RUN:g} of them a run ASSUMED"
    how += "; whether you survive the run is not modelled"
    return Rate(per_hour, runs, style, how, known, p.dungeon)


def supply_hours(ctx, source: str, hours: float) -> tuple[float, str] | None:
    """(hours of getting supplies for `hours` of runs, a note): what the guide uses up a run, from the bank first,
    the rest planned by the gatherer as one need, so a level or a recipe the supplies want (elder overloads:
    Herblore 106 and their recipe; a ripper demon's contract: Summoning and Slayer 96) is paid for once. Where the
    guide's overload is beyond the player, the best one held or makeable now stands in, and the note says so.
    Inputs the gatherer has no source for are named, not costed. None outside a dungeon."""
    r = rate(ctx.player, source)
    if r is None:
        return None
    from .recommend import gathering

    runs = hours * r.runs_per_hour
    held, swapped, need = [], [], {}
    for item, per_run in (data()["dungeons"][r.dungeon].get("inputs_per_run") or {}).items():
        want = per_run * runs
        have = min(want, ctx.player.holdings.get(item, 0))
        if have >= 0.5:
            held.append(f"{have:,.0f} {item}")
        want -= have
        if want < 0.5:
            continue
        if (other := _stand_in(ctx, item, want)) is not None and other != item:
            want *= 6 / int(other[-2])  # the guide counts six-dose flasks
            have = min(want, ctx.player.holdings.get(other, 0))
            swapped.append(f"{other} for {item}")
            if have >= 0.5:
                held.append(f"{have:,.0f} {other}")
            want -= have
            item = other
        if want >= 0.5:
            need[item] = need.get(item, 0) + max(1, round(want))
    cost, made, unknown, first = 0.0, [], [], []
    if need:
        g = ctx.gatherer.plan(need)
        cost = g.hours + g.coins / gathering.COINS_PER_HOUR
        # A level the dungeon itself wants (`needs`: the caller costs it) isn't paid again for the supplies.
        mine = needs(ctx.player, source)
        again = {s for s, u in g.unlocks.items() if mine.get(s, 0) >= u.level}
        cost = max(0.0, cost - sum(g.unlock_costs.get(s, 0.0) for s in again))
        unknown = sorted(g.short)
        made = [f"{n:,} {item}" for item, n in need.items() if item not in g.short]
        first = [st for st in g.steps if st.startswith(("first ", "boost ", "also needs "))
                 and not any(f" {s} " in st and "recipe" not in st for s in again)]
    note = f"supplies: what the guide uses in ~{runs:,.0f} runs of {r.dungeon}"
    if made:
        note += f": {', '.join(made)} (~{cost:.1f}h" + (f"; {'; '.join(first)}" if first else "") + ")"
    if swapped:
        note += "; ASSUMED as good here: " + ", ".join(swapped)
    if held:
        note += "; from the bank: " + ", ".join(held)
    if unknown:
        note += " [no source, not costed: " + ", ".join(unknown) + "]"
    return cost, note


OVERLOADS = "overload"  # the guide's combat potion: any overload does its job, a tier lower by two levels a step


def _stand_in(ctx, item: str, want: float) -> str | None:
    """For an overload the player can't make yet (a level or a recipe short), the overload cheapest to have `want`
    of now: one held, else one whose chain is complete. None when the item is no overload or is itself in reach."""
    if OVERLOADS not in item.lower():
        return None
    src = ctx.gatherer.source(item)
    if src is not None and src.complete:
        return None
    from .level_boosts import boosts

    held = ctx.player.holdings
    best = None
    for b in boosts():
        if OVERLOADS not in b["name"].lower() or not b.get("static"):
            continue
        for name in (f"{b['name']} (6)", f"{b['name']} (4)", f"{b['name']} flask (6)"):
            flasks = want * 6 / int(name[-2])  # the guide counts six-dose flasks
            other = ctx.gatherer.source(name)
            short = max(0.0, flasks - held.get(name, 0))
            if short and (other is None or not other.complete):
                continue
            hours = short * (other.cost_per_unit if other is not None else 0.0)
            rank = (hours, -(b["percent"] + b["flat"]))
            if best is None or rank < best[0]:
                best = (rank, name)
    if best is None:  # none in reach: the plain overload, whose Herblore 96 the guide asks for anyway
        return "Overload (4)" if ctx.gatherer.source("Overload (4)") is not None else None
    return best[1]
