"""Divination from its mechanics (data/divination.json, hand-written from the wiki).

Wisps: a harvest every 3 ticks pays the wisp's xp, a memory and energy; a backpack of memories is then converted at
the rift, enhanced with the energy harvested alongside while it lasts (5 a memory, 10 for an enriched one), plain
for the rest. An enriched memory (15% of harvests at level 1 up to 25% at 99) pays double throughout. On no page:
the chance a harvest brings a memory (MEMORY_CHANCE) and the ticks a conversion takes at a surface rift
(CONVERT_TICKS: the Daemonheim craters' stated 2); both ASSUMED, as is the walk between rift and springs.

Hall of Memories (https://runescape.wiki/w/Hall_of_Memories, read 2026-12-09): a splash every 3 ticks (2 when
re-clicked after each: "2-tick") pays the memory's xp and fills the jar by its share; a full jar is 3,400 xp at the
unstable rift. Memories move every 40 ticks: the page's 13 splashes a position idle, 20 two-ticked, less the time
moving to the type's next node (MOVE_SECONDS, ASSUMED from the memory-storage bot page's example of 5 s a cycle).
A failed splash (half xp, nothing in the jar) has a chance by level that is on no page: none are counted, so these
rows are an upper bound and say so. Memory-storage bots: the five named ones are one-off resources
(hall_of_memories.py); backup bots, once those are done, are a row of their own from 95 (50 of each type, any
near node will do, 10,000 xp a bot, boosted by xp modifiers per the wiki). The Sword of Edicts bot doubles faded
memories' fill (read from Data Recovery's tests or DIVCHAMBER_RECOVERY_PROGRESS).

The Arc's energy springs pay per harvest with nothing to convert. The Gate of Elidinis' shards pay 1.5 x level
every 2 ticks, eight shards of ten a cycle. Colossi Divination is a cycle of seven murals: a memory stone charged
by 100 harvests at the remnants, ten deposits at a mural, the walk there and the way back.

Guthixian Caches (from 35, https://runescape.wiki/w/Guthixian_Cache, read 2026-12-09): every 800 memories converted
at a colony rift open one; a twin of each wisp row ("... with Guthixian Caches") plays each to its 100-point cap
(xp from the training guide's two figures, linear between; pace ASSUMED) and names the caches left for the
Diviner's outfit (a 50% chance a cache at one missing item, the add-on among them).

Not modelled: enriched springs and chronicle fragments, boons, the scrimshaws, core memories and knowledge
fragments (shared with the world, about once an hour; neither has a count on any page), the elder divination
outfit's effects, the Cres bot's +1 energy a memory converted to energy.
"""

from __future__ import annotations

import json
from functools import cache

from .. import datapkg
from ..models import PlayerState
from . import bands, profile, row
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


TIERS = ("Pale", "Flickering", "Bright", "Glowing", "Sparkling", "Gleaming", "Vibrant", "Lustrous", "Brilliant",
         "Radiant", "Luminous", "Incandescent")
ELDER_BOON_VAR = "EDIV_BOON85"


def boon_var(tier: str) -> str | None:
    if tier == "Elder":
        return ELDER_BOON_VAR
    return f"DIV_BOON{TIERS.index(tier) + 1}" if tier in TIERS[1:] else None


def boon_boost(player: PlayerState, tier: str, level: int) -> tuple[float, str | None]:
    """(conversion xp share, line) from the tier's boon. A boon is a one-off 100-2,250 energy of the tier or the one
    below, at the tier's own level: next to nothing against the +10% it pays on every later conversion, so a row from
    the tier's level counts it, made first when the export says it isn't (or doesn't say)."""
    b = data().get("boons") or {}
    need = (b.get("tiers") or {}).get(tier)
    var = boon_var(tier)
    if not need or not var or level < need[0]:
        return 0.0, None
    v = getattr(player, "vars", None) or {}
    boost = b.get("boost", 0.10)
    if v.get(var):
        return boost, f"the boon of {tier.lower()} energy (made): +{boost:.0%} conversion xp"
    state = "not made" if var in v else "not in the export"
    return boost, (f"the boon of {tier.lower()} energy ({state}): made first from {need[1]:,} energy of the tier or the "
                   f"one below, +{boost:.0%} conversion xp after")


def wisp_rate(wisp: dict, player: PlayerState, level: int) -> tuple[float, list[str]]:
    """(xp an hour, assumptions) at a wisp colony, spending the energy harvested there on enhanced conversions."""
    d = data()
    crit = 0.0 if wisp["tier"] == "Pale" else _step(d["enriched_chance"], level)
    energy = _step(d["energy_per_harvest"], level)
    enhanced = min(1.0, energy / (5 * (1 - crit) + 10 * crit))
    boon, boon_line = boon_boost(player, wisp["tier"], level)
    per_memory = (1 + crit) * (wisp["harvest_xp"] / MEMORY_CHANCE + (1 + boon) * (
        enhanced * wisp["enhanced_xp"] + (1 - enhanced) * wisp["convert_xp"]))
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
           f"harvested alongside"] + [x for x in (boon_line, what) if x]
    return per_hour * per_memory * (1 + outfit), how


CACHE_MEMORIES = 800  # memories converted at colony rifts that open a Guthixian Cache (any rift but the pale one)
CACHE_LEVEL = 35
CACHE_POINTS = 100  # a cache's cap: the most xp, the most outfit chance
CACHE_XP = ((35, 4700.0), (99, 36700.0))  # 100 points (the Divination training guide); linear between: ASSUMED
CACHE_MEMORY_POINTS = ((1, 2), (45, 3), (85, 5))  # tiny, raw, large memories carried to the unstable rift
CACHE_TRIP_SECONDS = 8.0  # ASSUMED: a memory from a wall deposit to the rift, distracting automatons with devices
CACHE_ENTRY_SECONDS = 20.0  # ASSUMED: in and out of the cache
OUTFIT = "Diviner's outfit"
OUTFIT_ITEMS = 6  # the five pieces and the headwear add-on: a cache gives one the player lacks
OUTFIT_CHANCE_PER_POINT = 0.005


def cache_xp(level: int) -> float:
    """Divination xp for a 100-point Guthixian Cache (not boostable): the guide's two figures, linear between."""
    (a, xa), (b, xb) = CACHE_XP
    return xa + (xb - xa) * (min(max(level, a), b) - a) / (b - a)


def cache_seconds(level: int) -> float:
    """A 100-point cache: a memory per trip at the best memory the level carries (ASSUMED pace)."""
    points = _step(CACHE_MEMORY_POINTS, level)
    return -(-CACHE_POINTS // points) * CACHE_TRIP_SECONDS + CACHE_ENTRY_SECONDS


def outfit_caches(player: PlayerState) -> float:
    """Caches expected until the Diviner's outfit's five pieces are owned (0 when they are): a 50% chance a
    100-point cache, each time one of the items still missing, the add-on among them."""
    pieces = next((o["pieces"] for o in data_outfits() if o["set"] == OUTFIT), [])
    held = player.holdings
    missing = [p for p in pieces if p not in held]
    if not missing:
        return 0.0
    addon = "Diviner's headwear add-on" not in held and "Modified diviner's headwear" not in held
    # the add-on comes before the last missing piece with chance (left) / (left + 1): one success more
    successes = len(missing) + (len(missing) / (len(missing) + 1) if addon else 0.0)
    return successes / (CACHE_POINTS * OUTFIT_CHANCE_PER_POINT)


def data_outfits() -> list[dict]:
    from . import data as mechanics_data

    return mechanics_data().get("outfits", [])


def wisp_memories(player: PlayerState) -> float:
    """Memories an hour at a wisp colony (the timing wisp_rate uses)."""
    one_go = bool((getattr(player, "vars", None) or {}).get(DIVINE_CONVERSION))
    convert = HARVEST_TICKS * 0.6 if one_go else MEMORIES * CONVERT_TICKS * 0.6
    return MEMORIES * 3600 / (MEMORIES * HARVEST_TICKS * 0.6 / MEMORY_CHANCE + convert + WALK_SECONDS)


def with_caches(rate: float, player: PlayerState, level: int) -> tuple[float, list[str]]:
    """A wisp rate with the Guthixian Caches its memories open, each played to 100 points."""
    per_hour = wisp_memories(player) / CACHE_MEMORIES
    xp, secs = cache_xp(level), cache_seconds(level)
    out = (rate + per_hour * xp) / (1 + per_hour * secs / 3600)
    how = [f"a Guthixian Cache every {CACHE_MEMORIES} memories (~{per_hour:.1f} an hour), each 100 points in "
           f"~{secs / 60:.1f} min (ASSUMED pace: {CACHE_TRIP_SECONDS:g} s a memory carried) for {xp:,.0f} xp "
           f"(the guide's 4,700 at 35 to 36,700 at 99, linear between: ASSUMED)"]
    if n := outfit_caches(player):
        how.append(f"each cache a 50% chance at a missing {OUTFIT} piece: ~{n:.0f} caches (~{n / per_hour:.0f}h "
                   f"here) for the five (+6% Divination xp; the elite outfit inherits it)")
    return out, how


def energy_rate(wisp: dict, player: PlayerState, level: int) -> tuple[float, float]:
    """(energy an hour, xp an hour) at a wisp colony keeping the energy: the same harvests and conversions as
    wisp_rate, every memory converted plain (none of the energy spent on enhanced conversions)."""
    d = data()
    crit = 0.0 if wisp["tier"] == "Pale" else _step(d["enriched_chance"], level)
    energy = _step(d["energy_per_harvest"], level)
    one_go = bool((getattr(player, "vars", None) or {}).get(DIVINE_CONVERSION))
    convert = HARVEST_TICKS * 0.6 if one_go else MEMORIES * CONVERT_TICKS * 0.6
    seconds = MEMORIES * HARVEST_TICKS * 0.6 / MEMORY_CHANCE + convert + WALK_SECONDS
    memories = MEMORIES * 3600 / seconds
    outfit, _ = outfit_bonus(player, "Divination")
    boon, _ = boon_boost(player, wisp["tier"], level)
    xp = memories * (1 + crit) * (wisp["harvest_xp"] / MEMORY_CHANCE + (1 + boon) * wisp["convert_xp"]) * (1 + outfit)
    return memories / MEMORY_CHANCE * energy, xp


def best_wisp(level: int) -> dict:
    """The highest wisp tier open at `level` (Elder wisps left out: they need a quest)."""
    return max((w for w in data()["wisps"] if w["level"] <= level and not w.get("requirements")),
               key=lambda w: w["level"])


RECOVERY_VAR = "DIVCHAMBER_RECOVERY_PROGRESS"  # 1 with the Aagi bot in hand, n + 1 once n named bots are recovered
RECOVERY_ACHIEVEMENT = "Data Recovery"  # tests the variable at 2..6, one test a named bot
NAMED_BOTS = 5
MOVE_SECONDS = 5.0  # ASSUMED: following one memory type to its next node each position (the bot page's example)
MIXED_MOVE_SECONDS = 1.0  # ASSUMED: any type will do, standing among three nodes (the bot page's spot)
BOT_MEMORIES = 50  # of each of the five types, for a backup memory-storage bot
BOT_XP = 10_000  # a backup bot handed to the Archivist; "can be increased by experience modifiers"
BOT_SECONDS = 15.0  # ASSUMED: to the Archivist and back with each bot


def recovered_bots(player: PlayerState) -> tuple[int | None, str]:
    """(named memory-storage bots handed to the Archivist, how it is known); None when nothing says."""
    v = getattr(player, "vars", None) or {}
    if RECOVERY_VAR in v:
        return max(0, min(NAMED_BOTS, int(v[RECOVERY_VAR]) - 1)), "exported"
    a = (getattr(player, "achievements", None) or {}).get(RECOVERY_ACHIEVEMENT)
    if a is not None:
        if a.completed:
            return NAMED_BOTS, f"{RECOVERY_ACHIEVEMENT} done"
        done = max((int(r.get("currentValue") or 0) for r in a.requirements), default=0)
        return max(0, min(NAMED_BOTS, done - 1)), f"{RECOVERY_ACHIEVEMENT}'s tests"
    return None, "unknown"


def _splash(memory: dict, mode: str) -> float:
    h = data()["hall_of_memories"]
    if ticks := (memory.get("splash_ticks") or {}).get(mode):
        return ticks * 0.6
    return h["move_ticks"] * 0.6 / h["splashes_per_position"][mode]


def hall_splash_seconds(memory: dict, mode: str, move: float = MOVE_SECONDS) -> float:
    """Seconds a splash of one memory type takes, the moves between positions counted (faded memories stay put)."""
    h = data()["hall_of_memories"]
    interval = _splash(memory, mode)
    if memory.get("splash_ticks"):
        return interval
    position = h["move_ticks"] * 0.6
    return interval * position / max(position - move, interval)


def _fill(memory: dict, player: PlayerState) -> tuple[float, str | None]:
    if memory["memory"] == "Faded" and (recovered_bots(player)[0] or 0) >= 4:
        return 2 * memory["fill"], "faded memories fill 2% of a jar (the Sword of Edicts bot recovered)"
    return memory["fill"], None


def hall_rate(memory: dict, player: PlayerState, mode: str) -> tuple[float, list[str]]:
    """(xp an hour, assumptions) on one memory type in the Hall of Memories, idle ("afk") or re-clicking ("2-tick")."""
    h = data()["hall_of_memories"]
    position = h["move_ticks"] * 0.6
    fill, edicts = _fill(memory, player)
    if ticks := (memory.get("splash_ticks") or {}).get(mode):  # faded memories: a slower splash, no positions
        pace = f"one every {ticks} ticks"
    else:
        pace = (f"{h['splashes_per_position'][mode]} a position of {position:g} s, {MOVE_SECONDS:g} s of it moving "
                f"to the type's next node (ASSUMED)")
    xp, seconds, how = _hall(memory["xp"], fill, hall_splash_seconds(memory, mode), pace, memory["memory"].lower())
    outfit, what = outfit_bonus(player, "Divination")
    return xp * 3600 / seconds * (1 + outfit), how + [x for x in (edicts, what) if x]


def _hall(xp: float, fill: float, splash: float, pace: str, label: str) -> tuple[float, float, list[str]]:
    """(xp, seconds) of one splash with its share of the jar hand-ins, and the lines saying so."""
    h = data()["hall_of_memories"]
    hand_in = h["hand_in_ticks"] * 0.6 + JAR_TRIP_SECONDS / h["jars"]
    how = [f"{3600 / (splash + fill * hand_in):,.0f} splashes an hour ({pace}), {label}: {xp:g} xp and {fill:.2%} of a "
           f"{h['jar_xp']:,} xp jar each; jars handed in {h['hand_in_ticks']} ticks each, {JAR_TRIP_SECONDS:g} s a "
           f"backpack of {h['jars']} walking (ASSUMED)",
           "failed splashes (half xp, nothing in the jar; the chance is on no page) are NOT counted: an upper bound"]
    return xp + fill * h["jar_xp"], splash + fill * hand_in, how


def backup_bot_rate(player: PlayerState, mode: str) -> tuple[float, list[str]]:
    """(xp an hour, assumptions) filling backup memory-storage bots: 50 of each of the five types, whichever is near,
    with a bot's 10,000 xp (outfit-boosted, the bot page says) every 250 splashes."""
    h = data()["hall_of_memories"]
    ms = h["memories"]
    xp = sum(m["xp"] for m in ms) / len(ms)
    fill = sum(m["fill"] for m in ms) / len(ms)
    splash = sum(hall_splash_seconds(m, mode, MIXED_MOVE_SECONDS) for m in ms) / len(ms)
    per, seconds, how = _hall(xp, fill, splash, f"{h['splashes_per_position'][mode]} a position, "
                              f"{MIXED_MOVE_SECONDS:g} s moving (ASSUMED: any type will do)", "the five types evenly")
    n = BOT_MEMORIES * len(ms)
    per += BOT_XP / n
    seconds += BOT_SECONDS / n
    outfit, what = outfit_bonus(player, "Divination")
    how.append(f"a backup bot every {n} splashes: {BOT_XP:,} xp, {BOT_SECONDS:g} s to the Archivist (ASSUMED)")
    return per * 3600 / seconds * (1 + outfit), how + ([what] if what else [])


DG_WISPS_PER_FLOOR = 6  # ASSUMED: wisp rooms reached on a solo large floor ([players.X.boosts] dg_wisps_per_floor)
DG_RIFT_WALK_SECONDS = 20.0  # ASSUMED: back to the start room's rift, once a floor (memories stack)
TIME_WORN = "Time-worn Memories"
ETHEREAL = "Ethereal Connection"


def daemonheim_rate(player: PlayerState, level: int, mode: str) -> tuple[float, dict, list[str]] | None:
    """(Divination xp an hour, side xp an hour, assumptions) on solo large Dungeoneering floors, harvesting each wisp
    met to the spring's end and converting at the start room with Time-worn Memories; None below the lowest tier."""
    from .. import memorial_to_guthix, traits
    from . import dungeoneering

    dg = data().get("daemonheim")
    if not dg:
        return None
    w = max((w for w in dg["wisps"] if w["level"] <= level), key=lambda w: w["level"], default=None)
    if w is None:
        return None
    b = memorial_to_guthix.buffs(player)
    ethereal = b.usable(ETHEREAL) and b.slots >= 2
    spring = dg["spring_seconds"] + (dg["ethereal_seconds"] if ethereal else 0)
    tick = 2 if mode == "2-tick" else HARVEST_TICKS
    harvests = spring / (tick * 0.6)
    energy = harvests * _step(dg["energy_per_harvest"], level)
    memories = harvests * MEMORY_CHANCE
    enhanced = min(memories, energy / 5)
    mult = dg["time_worn"]
    xp = harvests * w["harvest_xp"] + mult * (enhanced * w["enhanced_xp"] + (memories - enhanced) * w["convert_xp"])
    seconds = spring + memories * dg["convert_ticks"] * 0.6
    own = profile.boosts(player).get("dg_wisps_per_floor")
    wisps = float(own) if own else DG_WISPS_PER_FLOOR
    minutes, mine = dungeoneering.floor_minutes(player)
    dg_level = player.level("Dungeoneering")
    floor_seconds = minutes * 60 + wisps * seconds + DG_RIFT_WALK_SECONDS
    outfit, what = outfit_bonus(player, "Divination")
    scroll = traits.GATHERING_XP if traits.has(player, "gathering") else 1.0
    per_hour = 3600 / floor_seconds
    how = [f"{wisps:g} {w['tier'].lower()} wisps a solo large floor ({'yours' if own else 'ASSUMED'}), each harvested "
           f"for its spring's {spring:g} s" + (" (Ethereal Connection +30 s)" if ethereal else "")
           + f", a siphon every {tick} ticks, a memory with each (ASSUMED), converted at the start room, "
           f"{dg['convert_ticks']} ticks a memory, with energy while it lasts",
           f"{TIME_WORN}: conversion xp x{mult:g}; " + b.line(TIME_WORN),
           f"the floor itself {minutes:g} min ({'yours' if mine else 'ASSUMED'}), its Dungeoneering xp as side xp",
           ("the scroll of gathering: xp x1.25" if scroll > 1 else "the scroll of gathering not read (x1.25 once read)"),
           "not counted: the ring of kinship's Gatherer class (\"chance of extra resources\", 20-33% by tier, no "
           "word on how that reaches Divination), other players at the springs"] + ([b.line(ETHEREAL)] if b.usable(ETHEREAL) and not ethereal else []) + ([what] if what else [])
    side = {"Dungeoneering": dungeoneering.floor_xp(dg_level) * per_hour} if dg_level else {}
    return wisps * xp * per_hour * (1 + outfit) * scroll, side, how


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
                if w["tier"] != "Pale" and top >= CACHE_LEVEL:
                    at = max(level, CACHE_LEVEL)
                    cached, extra = with_caches(wisp_rate(w, player, at)[0], player, at)
                    rows.append(row("Divination", f"{w['tier']} wisps with Guthixian Caches (simulated)", at, top,
                                    cached, assumptions=how + extra, activity=f"{w['tier']} wisps",
                                    requirements=w.get("requirements", "")))
        h = d["hall_of_memories"]
        for m in h["memories"]:
            if m["level"] <= top:
                for mode in ("afk", "2-tick"):
                    rate, how = hall_rate(m, player, mode)
                    rows.append(row("Divination", f"Hall of Memories: {m['memory'].lower()} memories "
                                                  f"({'AFK' if mode == 'afk' else '2-tick'}) (simulated)",
                                    max(band, m["level"]), top, rate, assumptions=how, activity="Hall of Memories",
                                    requirements=h["requirements"]))
        last = h["memories"][-1]
        if last["level"] <= top:
            bots, known = recovered_bots(player)
            for mode in ("afk", "2-tick"):
                rate, how = backup_bot_rate(player, mode)
                if bots != NAMED_BOTS:
                    how = how + ["after the five named bots (Cres, the last, needs 95: a resource of its own)"]
                rows.append(row("Divination", f"Hall of Memories: backup memory-storage bots "
                                              f"({'AFK' if mode == 'afk' else '2-tick'}) (simulated)",
                                max(band, last["level"]), top, rate, assumptions=how, activity="Hall of Memories",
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
        for mode in ("afk", "2-tick"):
            if (dg := daemonheim_rate(player, band, mode)) is not None:
                rate, side, how = dg
                rows.append(row("Divination", f"Daemonheim wisps with {TIME_WORN} "
                                              f"({'AFK' if mode == 'afk' else '2-tick'}) (simulated)",
                                band, top, rate, side_xp=side, assumptions=how, activity="Daemonheim wisps",
                                requirements=f"Dungeoneering floors; the Elder Sword echo ({TIME_WORN})"))
        c = d["colossi"]
        if c["level"] <= top:
            level = max(band, c["level"])
            for mode in ("afk", "2-tick"):
                rate, side, items, how = colossi_rate(player, level, mode)
                rows.append(row("Divination", f"Colossi Divination ({'AFK' if mode == 'afk' else '2-tick'} charging) (simulated)",
                                level, top, rate, yields=items, side_xp=side, assumptions=how,
                                activity="Colossi Divination", requirements=c["requirements"]))
    return rows
