"""Object sources: scenery the player gathers from that no drop table or recipe names (solver-backlog "Object
sources"), as gatherer options (recommend/gathering.py).

A source is a placed loc picked over and over with no depleted state. Where it is lives in the travel table, as places
of kind "object source" (private/scripts/travel/places.py OBJECT_SOURCES), and getting there is the travel graph's
business: `travel.visit` finds the way from wherever the player stands by their teleports, and a place no route
reaches is no option. The requirements are on the edges into the place's set, never written on the source (the
user, 2026-12-05); a requirement of the action itself (picking, not access) would be the source's own.

The first one, the user's example: the glowing fungus on level 4 of the Abandoned Mine. Picked, then dropped, it
crumbles to ashes ("It crumbles when dropped, too", the Glowing fungus page; "may respawn immediately"), and the
ashes are picked up: the money making guide's way to ashes for Necromancy ink. With an Underworld Grimoire held
the ashes picked up go straight to the bank (the same pages); without one, a bank trip every backpack (travel's
measured trip from the fungus).

ASSUMED, flagged on the option: ACTION_TICKS game ticks a cycle (pick, drop, pick up; no page states the pace), and
one trip there an hour of picking. The money making guide's 2,800 ashes an hour is the check.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import PlayerState

KIND = "object source"
BACKPACK = 27  # the fungus takes a slot while it is picked
SESSION_HOURS = 1.0  # ASSUMED: one trip there an hour of picking


@dataclass(frozen=True)
class ObjectSource:
    place: str       # the travel table's place name (kind "object source")
    item: str        # what the cycle yields
    per_cycle: float
    ticks: float     # game ticks a cycle, ASSUMED unless a page states it
    how: str
    banked_by: str = ""  # an item whose name starts with this banks the yield as it is picked up
    check: str = ""      # the guide figure that checks the pace


SOURCES = [
    ObjectSource("Glowing fungus", "Ashes", 1.0, 2.0,
                 "pick glowing fungus on level 4 of the Abandoned Mine and drop it: it crumbles to ashes",
                 banked_by="Underworld Grimoire", check="the money making guide: 2,800 ashes an hour"),
]


@dataclass
class Option:
    source: ObjectSource
    hours_per_unit: float
    how: str
    flag: str


def _holds(player: PlayerState, prefix: str) -> bool:
    return bool(prefix) and any(n.startswith(prefix) for n in player.holdings)


def options(player: PlayerState, item: str) -> list[Option]:
    """The object sources of `item` the player can reach, costed per unit."""
    from . import travel

    out = []
    for s in SOURCES:
        if s.item != item:
            continue
        there = travel.visit(KIND, player, s.place)
        if there is None:
            continue  # no table, or no route the player has
        cycle_s = s.ticks * 0.6
        per_hour = 3600 / cycle_s * s.per_cycle
        notes = [f"{s.ticks:g} ticks a cycle (ASSUMED; {s.check})" if s.check else f"{s.ticks:g} ticks a cycle (ASSUMED)"]
        seconds_per_unit = cycle_s / s.per_cycle
        if _holds(player, s.banked_by):
            notes.append(f"the {s.banked_by} banks them as they are picked up")
        else:
            trip = travel.bank_trip(KIND, player)
            bank_s = trip.seconds if trip is not None else 60.0
            seconds_per_unit += bank_s / BACKPACK
            notes.append(f"a bank trip every {BACKPACK} ({bank_s:.0f} s" + ("" if trip else ", ASSUMED") + ")")
        seconds_per_unit += there.seconds / (per_hour * SESSION_HOURS)
        notes.append(f"getting there {there.seconds:.0f} s, once an hour of picking (ASSUMED)")
        how = f"{s.how} (~{3600 / seconds_per_unit:,.0f} an hour: " + "; ".join(notes) + f"; {there.how})"
        out.append(Option(s, seconds_per_unit / 3600, how, f"object source pace: {s.ticks:g} ticks a cycle"))
    return out
