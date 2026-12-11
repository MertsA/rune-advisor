"""The Uncharted Isles' daily nodes as recurring xp resources (resources.for_window), like the D&Ds: a claimed
island's golden bamboo and Alaea crablets give so much a day (sim.DAILY_NODES, the wiki's node pages) before they are
"exhausted for today" (reset 00:00 UTC), so they are no training row (cost.limited_activity) but a day's worth is
xp at the pace the sims give while a node lasts.

A unit is one node for one day: its units (100 logs, 200 salt) at the sim's items an hour, its xp the sim's xp an
item. A claimed island holds at most ISLAND_NODES of crablet / bamboo / tortle / wobbegong (the Uncharted Isles
page), so the nodes share a day cap (`day_cap`): a plan takes the ones paying best. ASSUMED: the player chooses the
island's nodes, and TRAVEL_MINUTES a day to get there and back, spread over the day's nodes.
Wobbegong spots (100 a day, the Raw wobbegong page) at the Fishing sim's pace while the spot lasts.
Not modelled: tortles (no cap: "an unlimited number", so ordinary Hunter training), Ancestral energy from dead moai
(100 harvests of 53.5 xp a moai a day, 5,350 Divination xp: under two minutes of training at its level 95, not worth
a resource), augmented tools' Invention xp on the nodes.
"""

from __future__ import annotations

from . import sim
from .models import PlayerState
from .resources import Resource

ISLAND_NODES = 3
TRAVEL_MINUTES = 5.0  # ASSUMED: a day's trip to the claimed island and back
GROUP = "Uncharted Isles nodes"
SKILLS = {"Golden Bamboo (tree)": ("Woodcutting", sim.woodcutting_rates), "Alaea crablet": ("Mining", sim.mining_rates)}


WOBBEGONGS = 100  # a spot a day (Raw wobbegong page)


def _wobbegong(player: PlayerState) -> Resource | None:
    """A wobbegong spot's day at the Fishing sim's catches an hour (spots moving included, as its rows have them)."""
    from .mechanics import fishing

    spot = next((s for s in fishing.spot_rates(player) if s["top"]["text"] == "Wobbegong"), None)
    catch = next(((ph, xp) for item, _, ph, xp in spot["fish"] if item == "Raw wobbegong" and ph > 0), None) if spot else None
    if catch is None:
        return None
    move = fishing.SPOT_LIFETIME_SECONDS / (fishing.SPOT_LIFETIME_SECONDS + fishing.SPOT_MOVE_SECONDS)
    per_hour, xp = catch[0] * move, catch[1]
    return Resource(
        name="Uncharted Isles: Wobbegong (a node's day)",
        source=f"{WOBBEGONGS} raw wobbegong a day a spot at {per_hour:,.0f}/h (simulated); at most {ISLAND_NODES} nodes "
               f"on a claimed island, ASSUMED of the player's choosing, {TRAVEL_MINUTES:g} min a day to get there",
        xp_fixed=WOBBEGONGS * xp, skills={"Fishing"}, hours_per_unit=WOBBEGONGS / per_hour + TRAVEL_MINUTES / 60 / ISLAND_NODES,
        min_level=spot["top"]["level"], per_day=ISLAND_NODES, day_cap=(GROUP, ISLAND_NODES), cadence="daily",
        trained=True, verified=True)


def resources(player: PlayerState) -> list[Resource]:
    if not player.members:
        return []
    out = [w] if (w := _wobbegong(player)) else []
    for node, (_nodes, units) in sim.DAILY_NODES.items():
        skill, rates = SKILLS[node]
        r = next((x for x in rates(player) if x.activity == node and x.items_per_hour > 0), None)
        if r is None:  # below the node's level, or no tool
            continue
        need = next((t["level"] for t in sim.data()["trees"] + sim.data()["rocks"] if t.get("name") == node), 1)
        hours = units / r.items_per_hour + TRAVEL_MINUTES / 60 / ISLAND_NODES
        out.append(Resource(
            name=f"Uncharted Isles: {node.removesuffix(' (tree)')} (a node's day)",
            source=f"{units} {r.item} a day a node at {r.items_per_hour:,.0f}/h (simulated); at most {ISLAND_NODES} "
                   f"nodes on a claimed island, ASSUMED of the player's choosing, {TRAVEL_MINUTES:g} min a day to get there",
            xp_fixed=units * r.xp_per_item, skills={skill}, hours_per_unit=hours, min_level=need, per_day=ISLAND_NODES,
            day_cap=(GROUP, ISLAND_NODES), cadence="daily", trained=True, verified=True))
    return out
