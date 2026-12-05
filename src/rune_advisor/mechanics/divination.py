"""Divination from its mechanics (data/divination.json, hand-written from the wiki).

Wisps: a harvest every 3 ticks pays the wisp's xp, a memory and energy; a backpack of memories is then converted at
the rift, enhanced with the energy harvested alongside while it lasts (5 a memory, 10 for an enriched one), plain
for the rest. An enriched memory (15% of harvests at level 1 up to 25% at 99) pays double throughout. On no page:
the chance a harvest brings a memory (MEMORY_CHANCE) and the ticks a conversion takes at a surface rift
(CONVERT_TICKS: the Daemonheim craters' stated 2); both ASSUMED, as is the walk between rift and springs.

Hall of Memories: a splash every 3 ticks (2 when re-clicked after each: "2-tick") pays the memory's xp and fills
the jar by its share; a full jar is 3,400 xp at the unstable rift. Memories move every 40 ticks: the page's 13
splashes a position idle, 20 two-ticked. A failed splash (half xp, nothing in the jar) has a chance by level that
is on no page: none are counted, so these rows are an upper bound and say so.

The Arc's energy springs pay per harvest with nothing to convert. The Gate of Elidinis' shards pay 1.5 x level
every 2 ticks, eight shards of ten a cycle. Colossi Divination is a cycle of seven murals: a memory stone charged
by 100 harvests at the remnants, ten deposits at a mural, the walk there and the way back.

Not modelled: enriched springs and chronicle fragments, boons, the scrimshaws, Guthixian Caches, core memory and
knowledge fragments, memory-storage bots, the elder divination outfit's effects.
"""

from __future__ import annotations

import json
from functools import cache

from .. import datapkg
from ..models import PlayerState
from . import bands, row
from .profile import outfit_bonus

HARVEST_TICKS = 3
CONVERT_TICKS = 2  # ASSUMED for surface rifts
MEMORY_CHANCE = 1.0  # ASSUMED: a memory with every harvest
WALK_SECONDS = 6.0  # ASSUMED: rift to springs and back, a backpack (wisps stay within 5 tiles of the rift)
MEMORIES = 27  # a backpack less the energy's slot
JAR_TRIP_SECONDS = 30.0  # ASSUMED: to the unstable rift and the jar depot and back, a backpack of jars
COLOSSI_RETURN_SECONDS = 10.0  # ASSUMED: the stonevein amulet back to the remnants after a mural
DIVINE_CONVERSION = "ARCH_RELIC_DIVINE_CONVERSION_UNLOCKED"  # the whole backpack converted in one action


@cache
def data() -> dict:
    path = datapkg.path("divination.json")
    return json.loads(path.read_text()) if path.is_file() else {}


def _step(table: list, level: int) -> float:
    return max((v for at, v in table if at <= level), default=table[0][1])


def wisp_rate(wisp: dict, player: PlayerState, level: int) -> tuple[float, list[str]]:
    """(xp an hour, assumptions) at a wisp colony, spending the energy harvested there on enhanced conversions."""
    d = data()
    crit = 0.0 if wisp["tier"] == "Pale" else _step(d["enriched_chance"], level)
    energy = _step(d["energy_per_harvest"], level)
    enhanced = min(1.0, energy / (5 * (1 - crit) + 10 * crit))
    per_memory = (1 + crit) * (wisp["harvest_xp"] / MEMORY_CHANCE + enhanced * wisp["enhanced_xp"]
                               + (1 - enhanced) * wisp["convert_xp"])
    one_go = bool((getattr(player, "vars", None) or {}).get(DIVINE_CONVERSION))
    convert = HARVEST_TICKS * 0.6 if one_go else MEMORIES * CONVERT_TICKS * 0.6
    seconds = MEMORIES * HARVEST_TICKS * 0.6 / MEMORY_CHANCE + convert + WALK_SECONDS
    outfit, what = outfit_bonus(player, "Divination")
    per_hour = MEMORIES * 3600 / seconds
    how = [f"{per_hour:,.0f} memories an hour: a harvest every {HARVEST_TICKS} ticks, a memory with each (ASSUMED: the "
           f"chance is on no page), " + ("the backpack converted in one action (Divine Conversion)" if one_go else
                                         f"{CONVERT_TICKS} ticks a memory converted (ASSUMED)")
           + f", {WALK_SECONDS:g} s walking a backpack (ASSUMED)",
           f"{per_memory:.1f} xp a memory: {crit:.0%} enriched, {enhanced:.0%} enhanced with the {energy:g} energy "
           f"harvested alongside"] + ([what] if what else [])
    return per_hour * per_memory * (1 + outfit), how


def hall_rate(memory: dict, player: PlayerState, mode: str) -> tuple[float, list[str]]:
    """(xp an hour, assumptions) on one memory type in the Hall of Memories, idle ("afk") or re-clicking ("2-tick")."""
    h = data()["hall_of_memories"]
    position = h["move_ticks"] * 0.6
    if ticks := (memory.get("splash_ticks") or {}).get(mode):  # faded memories: a slower splash, no positions
        return _hall(memory, player, ticks * 0.6, f"one every {ticks} ticks")
    splash = position / h["splashes_per_position"][mode]
    return _hall(memory, player, splash, f"{h['splashes_per_position'][mode]} a position of {position:g} s")


def _hall(memory: dict, player: PlayerState, splash: float, pace: str) -> tuple[float, list[str]]:
    h = data()["hall_of_memories"]
    hand_in = h["hand_in_ticks"] * 0.6 + JAR_TRIP_SECONDS / h["jars"]
    seconds = splash + memory["fill"] * hand_in
    xp = memory["xp"] + memory["fill"] * h["jar_xp"]
    outfit, what = outfit_bonus(player, "Divination")
    how = [f"{3600 / seconds:,.0f} splashes an hour ({pace}), "
           f"{memory['xp']:g} xp and {memory['fill']:.1%} of a {h['jar_xp']:,} xp jar each; jars handed in "
           f"{h['hand_in_ticks']} ticks each, {JAR_TRIP_SECONDS:g} s a backpack of {h['jars']} walking (ASSUMED)",
           "failed splashes (half xp, nothing in the jar; the chance is on no page) are NOT counted: an upper bound"]
    return xp * 3600 / seconds * (1 + outfit), how + ([what] if what else [])


def colossi_rate(player: PlayerState, level: int, mode: str) -> tuple[float, dict, dict, list[str]]:
    """(Divination xp an hour, side xp an hour, items an hour, assumptions) for the seven-mural cycle."""
    c = data()["colossi"]
    route = 2 if (player.level("Agility") >= c["shortcut_agility"] and player.level("Construction") >= c["canoe_construction"]) \
        else 1 if player.level("Agility") >= c["shortcut_agility"] else 0
    fail = c["fail_chance_99"]
    harvests = c["charge_harvests"] / (1 - fail)
    charge_seconds = harvests * c["charge_ticks"][mode] * 0.6
    charge_xp = c["charge_harvests"] * c["charge_xp"] + (harvests - c["charge_harvests"]) * c["fail_xp"]
    scale = min(1.0, level / 99)
    agility = min(1.0, player.level("Agility") / 99)
    murals = c["murals"]
    seconds = sum(charge_seconds + c["deposits"] * c["deposit_ticks"] * 0.6 + m["walk"][route] + COLOSSI_RETURN_SECONDS
                  for m in murals)
    xp = sum(charge_xp + m["xp"] * scale for m in murals)
    cycles = 3600 / seconds
    outfit, what = outfit_bonus(player, "Divination")
    how = [f"a cycle of seven murals in {seconds / 60:.1f} min: each stone {c['charge_harvests']} harvests of "
           f"{c['charge_ticks'][mode]} ticks ({fail:.0%} failing, the page's figure at 99), ten deposits, the walk "
           f"{('plain', 'with the Agility shortcuts', 'with the Agility shortcuts and canoes')[route]}, "
           f"{COLOSSI_RETURN_SECONDS:g} s back by stonevein amulet (ASSUMED)",
           "mural xp is the page's at level 99" + ("" if level >= 99 else f", scaled by level / 99 at {level} (ASSUMED)")]
    return (xp * cycles * (1 + outfit), {"Agility": sum(m["agility_xp"] for m in murals) * agility * cycles},
            {"Remnant energy": sum(c["remnant_energy"]) / 2 * cycles}, how + ([what] if what else []))


def method_rows(player: PlayerState) -> list[dict]:
    d = data()
    if not d:
        return []
    rows = []
    outfit, what = outfit_bonus(player, "Divination")
    for band in bands(player, "Divination"):
        top = band + 4
        for w in d["wisps"]:
            if w["level"] <= top:
                level = max(band, w["level"])
                rate, how = wisp_rate(w, player, level)
                rows.append(row("Divination", f"{w['tier']} wisps (simulated)", level, top, rate, assumptions=how,
                                activity=f"{w['tier']} wisps", requirements=w.get("requirements", "")))
        h = d["hall_of_memories"]
        for m in h["memories"]:
            if m["level"] <= top:
                for mode in ("afk", "2-tick"):
                    rate, how = hall_rate(m, player, mode)
                    rows.append(row("Divination", f"Hall of Memories: {m['memory'].lower()} memories "
                                                  f"({'AFK' if mode == 'afk' else '2-tick'}) (simulated)",
                                    max(band, m["level"]), top, rate, assumptions=how, activity="Hall of Memories",
                                    requirements=h["requirements"]))
        if h["faded"]["level"] <= top:
            for mode, label in (("afk", "AFK"), ("3-tick", "3-tick")):
                rate, how = hall_rate(h["faded"], player, mode)
                rows.append(row("Divination", f"Hall of Memories: faded memories ({label}) (simulated)",
                                max(band, h["faded"]["level"]), top, rate, assumptions=how, activity="Hall of Memories",
                                requirements=h["requirements"]))
        for s in d["springs"]:
            if s["level"] <= top:
                rows.append(row("Divination", f"{s['name']} (simulated)", max(band, s["level"]), top,
                                s["xp"] * 3600 / (s["ticks"] * 0.6) * (1 + outfit),
                                assumptions=[f"{s['xp']:g} xp a harvest every {s['ticks']} ticks, nothing to convert"]
                                + ([what] if what else []), activity=s["name"].split(" (")[0],
                                requirements=s["requirements"]))
        e = d["elidinis"]
        cycle_xp = e["shards"] * e["progress"] * e["xp_per_level"] * band
        rows.append(row("Divination", f"{e['name']} (simulated)", band, top, cycle_xp * 3600 / e["cycle_seconds"],
                        assumptions=[f"{e['xp_per_level']:g} x level xp every {e['ticks']} ticks, {e['shards']} shards of "
                                     f"{e['progress']} a cycle of {e['cycle_seconds']} s; {e['note']}"],
                        activity=e["name"], requirements=e["requirements"]))
        c = d["colossi"]
        if c["level"] <= top:
            level = max(band, c["level"])
            for mode in ("afk", "2-tick"):
                rate, side, items, how = colossi_rate(player, level, mode)
                rows.append(row("Divination", f"Colossi Divination ({'AFK' if mode == 'afk' else '2-tick'} charging) (simulated)",
                                level, top, rate, yields=items, side_xp=side, assumptions=how,
                                activity="Colossi Divination", requirements=c["requirements"]))
    return rows
