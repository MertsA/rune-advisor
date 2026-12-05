"""Firemaking from its mechanics.

Line firemaking: a log is lit every 4 ticks when fires are lit in a line (the Firemaking guide's own note), a
backpack of logs at a time, then the walk back along the line to the bank (LINE_TRIP_SECONDS, ASSUMED). The xp a
log is the catalogue's ("Fire" from that log, the item pages' figure); the logs are the method's supplies, which
the guide's rows left out. Sharp shell shards stack and burn in runs of 60, one every 5 ticks: no trips.

Curly roots in Superheat Form: the form burns what is cut as it is cut, so Firemaking there is the Woodcutting
sim's curly roots an hour (sim.gather_rate) x the root's xp, with the Woodcutting xp on the side.

Not modelled: bonfires (their xp a log rises with the level by a formula no page gives), the chance a fire fails
to light, the form's prayer drain (100 points a minute) as potions.
"""

from __future__ import annotations

from functools import cache

from ..models import PlayerState
from .profile import outfit_bonus

LINE_TICKS = 4
SHARD_TICKS = 5
LINE_TRIP_SECONDS = 12.0  # ASSUMED: back along a line of 28 fires to the bank, and the refill
BACKPACK = 28
STACKED = {"Sharp shell shard": SHARD_TICKS}  # burnt from a stack: nothing to refill
OTHER_XP = {"Sharp shell shard": 341.9}  # its page: lit like a log, no "Fire" recipe in the catalogue
CURLY_ROOT_XP = 378.7  # Curly root page
SUPERHEAT = "Curly roots at Jadinko Lair (Superheat Form)"


@cache
def line_xp() -> dict[str, float]:
    """Firemaking xp for lighting one of each log (the recipe catalogue's "Fire")."""
    from ..recommend.catalogue import by_output

    return {**{r["materials"][0][0]: r["xp"] for r in by_output().get("Fire", ())
               if r["skill"] == "Firemaking" and len(r["materials"]) == 1 and r.get("xp")}, **OTHER_XP}


def _item(method: str) -> str | None:
    name = method.partition(": ")[2].strip()
    name = name[:1].upper() + name[1:]
    known = line_xp()
    return name if name in known else name[:-1] if name.endswith("s") and name[:-1] in known else None


def own(row: dict, player: PlayerState) -> dict | None:
    """What one log of a guide's "Line Firemaking: <logs>" row takes for this player; None for any other row."""
    method = row.get("method", "")
    if row.get("skill") != "Firemaking" or not method.startswith("Line Firemaking: "):
        return None
    item = _item(method)
    if item is None:
        return None
    outfit, what = outfit_bonus(player, "Firemaking")
    xp = line_xp()[item] * (1 + outfit)
    if item in STACKED:
        ticks = STACKED[item]
        seconds = ticks * 0.6
        how = f"{xp:g} xp each, one every {ticks} ticks from the stack: {3600 / seconds:,.0f} an hour"
    else:
        ticks = LINE_TICKS
        seconds = ticks * 0.6 + LINE_TRIP_SECONDS / BACKPACK
        how = (f"{xp:g} xp a log, {ticks} ticks each in a line, {BACKPACK} a trip with {LINE_TRIP_SECONDS:g} s back "
               f"to the bank (ASSUMED): {3600 / seconds:,.0f} an hour")
    return {"xp": xp, "ticks": ticks, "seconds": seconds, "output": "Fire", "materials": [[item, 1.0]],
            "how": how + (f"; {what}" if what else "")}


def method_rows(player: PlayerState) -> list[dict]:
    from .. import sim
    from . import row

    got = sim.gather_rate(player, "Curly root")
    if got is None:
        return []
    skill, rate = got
    roots = rate.yields().get("Curly root", 0)
    if not roots:
        return []
    outfit, what = outfit_bonus(player, "Firemaking")
    how = [f"{roots:,.0f} curly roots an hour (the Woodcutting sim: {rate.tool}), each burnt as it is cut for "
           f"{CURLY_ROOT_XP * (1 + outfit):g} Firemaking xp",
           "Superheat Form's prayer drain (100 points a minute) is not costed"] + ([what] if what else [])
    return [row("Firemaking", f"{SUPERHEAT} (simulated)", 83, None, roots * CURLY_ROOT_XP * (1 + outfit),
                side_xp={skill: rate.xp_per_hour}, assumptions=how, activity=SUPERHEAT,
                requirements="Jadinko Lair; Superheat Form (91 Prayer; The Light Within); 83 Woodcutting")]
