"""Travel: where the planner's places are, which of them a player can reach, and the quickest way to a bank and back.

The table (data/travel.json.gz, see docs/data-package.md) holds only what the planner needs: places (banks, deposit
boxes, facilities, a few gathering nodes per tree / rock) with their coordinates and the id of the area they stand
in (a "set": the tiles a player can walk between); transports as edges between sets, each with what it needs;
teleport destinations with their set and arrival node; and walking distances in tiles between nodes (places, banks,
arrival tiles, transport ends), measured once on the game's map during development. No map ships.

For a player, `graph(player)` is a route graph in seconds: walks (tiles x SECONDS_PER_TILE), transport edges between
their two ends (requirement checked; an edge may join a set to itself: a ride between places one could walk
between), the fairy ring and spirit tree networks between their nodes (and any other network the table lists: the
Orthen teleportation devices and gnome gliders any node to any other, charter ships, magic carpets, balloons, canoes
and eagles only along their listed routes, each trip naming what it takes, a fare or a log), and teleports from
anywhere to their arrival for the teleports the player has (lodestones, spells by Magic level and spellbook quest,
held items). A bank round trip is two legs searched separately (`bank_trip`): the place -> any bank, that bank ->
back; the legs may use different means (a teleport out, a fairy ring back), and the answer names every step.

Requirements live on edges: a place carries none for getting there. A requirement the table only has as text (a
lodestone or fairy ring that must be built, a house's location) counts as met but flags whatever route uses it, as do
the guessed edges (`offset pair`, switchable with USE_OFFSET_PAIRS).

What is ASSUMED, and said where it is used: lodestones are unlocked (the export doesn't carry them) except the two
that must be built and those a quest opens; running the whole way, 2 tiles a game tick; a bank costs the same few
seconds as a bank chest beside the work (trips.BANK_SECONDS["bank"]); walks are two-way, edges too unless the
table marks one one-way; a use of a teleport, network or edge takes the table's seconds (no page states them); a teleport item counts while it is held in
any inventory, by name, and is taken as carried (a round trip passes a bank, where a banked one could be picked up).
Teleport charges and runes are named on the route (`Trip.consumes`), not costed.
"""

from __future__ import annotations

import gzip
import heapq
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cache

from . import datapkg, keyring
from .models import PlayerState, QuestStatus

TABLE = "travel.json.gz"
SECONDS_PER_TILE = 0.3  # running: 2 tiles a 0.6 s tick (ASSUMED: run energy kept up)
USE_OFFSET_PAIRS = True  # the guessed dungeon pairings (edges flagged "offset pair")
USE_MEASURED_TRIPS = True  # bank trips from the table; False = the planner's constants everywhere
FALLBACK_FACTOR = 1.2  # a pair with no stored path: straight line x 1.2 (ASSUMED, flagged)
# Skills as the table spells them -> as the planner does.
SKILL_ALIASES = {"Runecrafting": "Runecraft"}
ANY, FAIRY, SPIRIT = -1, -2, -3
OTHER_HUBS = -4  # the table's other networks get -4, -5, ... in name order
HOUSE_TEXT = "a house in that location"  # virtual nodes: "anywhere" (teleports), the two networks' hubs


@dataclass
class Place:
    index: int
    kind: str
    name: str
    loc: int | None
    x: int
    y: int
    plane: int
    set: int
    extra: dict


@dataclass
class Edge:
    index: int
    kind: str
    a: int
    b: int
    name: str | None
    loc: int | None
    x: int
    y: int
    plane: int
    requirement: list[dict]
    flags: list[str]


@dataclass
class Teleport:
    name: str
    kind: str
    destination: str
    x: int
    y: int
    plane: int
    set: int
    requirement: list[dict]
    arrival: int
    seconds: float
    consumes: list


@dataclass
class Table:
    source: str
    max_tiles: int
    places: list[Place]
    edges: list[Edge]
    teleports: list[Teleport]
    arrivals: list[list[int]]
    walks: list[list[int]]
    networks: dict
    edge_seconds: dict[str, float]
    base_arrival: int
    base_edge: int
    set_plane: dict[int, int]
    by_kind: dict[str, list[Place]] = field(default_factory=dict)

    def node_set(self, node: int) -> int | None:
        if node < 0:
            return None
        if node < self.base_arrival:
            return self.places[node].set
        if node < self.base_edge:
            return self.arrivals[node - self.base_arrival][3]
        e = self.edges[(node - self.base_edge) // 2]
        return e.b if (node - self.base_edge) % 2 else e.a

    def node_xy(self, node: int) -> tuple[int, int, int] | None:
        if node < 0:
            return None
        if node < self.base_arrival:
            p = self.places[node]
            return p.x, p.y, p.plane
        if node < self.base_edge:
            x, y, plane, _ = self.arrivals[node - self.base_arrival]
            return x, y, plane
        e = self.edges[(node - self.base_edge) // 2]
        return e.x, e.y, e.plane


@cache
def table() -> Table | None:
    """The travel table, or None when the data has none (an older package)."""
    if not datapkg.exists(TABLE):
        return None
    raw = json.loads(gzip.decompress(datapkg.path(TABLE).read_bytes()))
    places = [Place(i, *row) for i, row in enumerate(raw["places"])]
    t = Table(raw.get("source", ""), raw.get("max_tiles", 0), places,
              [Edge(i, *row) for i, row in enumerate(raw["edges"])],
              [Teleport(*row) for row in raw["teleports"]], raw["arrivals"], raw["walks"], raw["networks"],
              raw["edge_seconds"], raw["nodes"]["arrivals"][0], raw["nodes"]["edge_ends"][0],
              {s: plane for s, plane in raw["sets"]})
    for p in places:
        t.by_kind.setdefault(p.kind, []).append(p)
    return t


# ---- requirements ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Assume:
    """What-if: quests taken as done, levels as reached (for valuing an unlock later)."""
    quests: frozenset[str] = frozenset()
    levels: tuple[tuple[str, int], ...] = ()

    def level(self, player: PlayerState, skill: str) -> int:
        skill = SKILL_ALIASES.get(skill, skill)
        return max([player.level(skill)] + [lv for s, lv in self.levels if s == skill])


def _quest_done(player: PlayerState, name: str, assume: Assume) -> bool:
    if name in assume.quests:
        return True
    q = player.quests.get(name)
    return bool(q and q.done)


def _quest_started(player: PlayerState, name: str, assume: Assume) -> bool:
    if name in assume.quests:
        return True
    q = player.quests.get(name)
    return bool(q and (q.done or q.status == QuestStatus.STARTED))


def _holds(player: PlayerState, item: str) -> bool:
    """An item held in any inventory, by name or a charged form of it ("Ring of duelling (8)")."""
    low = item.lower()
    cached = player.__dict__.get("_travel_held")
    if cached is None or cached[0] != player.holdings_state:
        cached = player.__dict__["_travel_held"] = (player.holdings_state, {n.lower() for n in player.holdings})
    names = cached[1]
    return low in names or any(n.startswith(low + " (") for n in names)


def _test_done(player: PlayerState, achievement: str, test: str) -> bool | None:
    """One of an achievement's tests: met when the achievement is complete (its tests aren't sent then), else the
    test's own state; None when the export has neither (no achievement data, or no test by that description)."""
    a = (getattr(player, "achievements", None) or {}).get(achievement)
    if a is None:
        return None
    if a.completed:
        return True
    for r in a.requirements or []:
        if r.get("description") == test:
            return bool(r.get("complete"))
    return None


def check(cond: dict, player: PlayerState, assume: Assume = Assume()) -> bool | None:
    """True / False for a condition the planner can test; None for one it can't (free text, a lodestone to build)."""
    if cond.get("unknown"):
        return None
    if "any" in cond:
        results = [check(c, player, assume) for c in cond["any"]]
        if any(r is True for r in results):
            return True
        return None if any(r is None for r in results) else False
    if "all" in cond:
        return meets(cond["all"], player, assume)
    if "var" in cond:  # an exported variable (a ring built, a relic unlocked); not known when the export lacks it
        value = (getattr(player, "vars", None) or {}).get(cond["var"])
        return value >= cond.get("min", 1) if isinstance(value, int) and not isinstance(value, bool) else None
    if "skill" in cond:
        return assume.level(player, cond["skill"]) >= cond["level"]
    if "skills_total" in cond:
        return sum(assume.level(player, s) for s in cond["skills_total"]) >= cond["level"]
    if "quest" in cond:
        return _quest_done(player, cond["quest"], assume)
    if "quest_started" in cond:
        return _quest_started(player, cond["quest_started"], assume)
    if "quest_points" in cond:
        return player.quest_points >= cond["quest_points"]
    if "item" in cond:
        return _holds(player, cond["item"])
    if "key" in cond:  # a key held, or on the steel key ring (keyring.py); not known when the ring isn't exported
        if _holds(player, cond["key"]):
            return True
        ring = keyring.on_ring(player)
        return None if ring is None else cond["key"] in ring
    if "achievement_test" in cond:  # one test of an achievement, named by its description (a balloon route unlocked)
        return _test_done(player, cond["achievement_test"], cond["test"])
    if "achievement" in cond:
        a = player.achievements.get(cond["achievement"])
        return bool(a and a.completed)
    if "lodestone" in cond:
        return True  # ASSUMED unlocked (the export doesn't carry lodestones); said in Reach.assumed
    if "reaper" in cond:  # a Soul Reaper assignment to one of these bosses with kills left (player.reaper_task)
        task = reaper_task(player)
        return task is not None and task[0] in cond["reaper"]
    return None


def reaper_task(player: PlayerState) -> tuple[str, int] | None:
    """(boss, kills left) of the player's Soul Reaper assignment, from BSLAY_TARGET (data/reaper_targets.json) and
    BSLAY_KILLS_LEFT; None when there is none or the export doesn't carry it (an older plugin: then no Reaper portal
    route counts, rather than one assumed)."""
    from .player import reaper_task_from_vars
    return reaper_task_from_vars(getattr(player, "vars", None) or {})


def _used(consumes, player: PlayerState, assume: Assume = Assume()) -> tuple:
    """What a trip uses up, as (item, count, note) tuples. An entry may carry a fourth element, a requirement under
    which it is free (a rope rack built at an eagles' eyrie): left out when that is met, kept and said when it can't
    be told."""
    out = []
    for c in consumes:
        item, n, note, *free = c
        if free:
            ok = meets(free[0], player, assume)
            if ok is True:
                continue
            if ok is None:
                note = f"{note}; free if {describe(free[0])} (not known)"
        out.append((item, n, note))
    return tuple(out)


def meets(requirement: list[dict], player: PlayerState, assume: Assume = Assume()) -> bool | None:
    """All conditions: False if any fails, None if none fails but one can't be tested."""
    results = [check(c, player, assume) for c in requirement]
    if any(r is False for r in results):
        return False
    return None if any(r is None for r in results) else True


def describe(requirement: list[dict]) -> str:
    def one(c: dict) -> str:
        if "any" in c:
            return "one of (" + ", ".join(one(x) for x in c["any"]) + ")"
        if "all" in c:
            return " and ".join(one(x) for x in c["all"])
        if "var" in c:
            return c.get("text") or f"{c['var']} {c.get('min', 1)}+"
        if "skill" in c:
            return f"{c['skill']} {c['level']}"
        if "skills_total" in c:
            return f"{' + '.join(c['skills_total'])} {c['level']}"
        if "quest_started" in c:
            return f"{c['quest_started']} started"
        if "key" in c:
            return f"{c['key']} (held or on the key ring)"
        if "achievement_test" in c:
            return c.get("text") or f"{c['achievement_test']}: {c['test']}"
        if "reaper" in c:
            return "a Soul Reaper assignment to " + " or ".join(c["reaper"])
        for k in ("quest", "item", "achievement", "lodestone"):
            if k in c:
                return str(c[k])
        if "quest_points" in c:
            return f"{c['quest_points']} quest points"
        return c.get("text", "?")
    return "; ".join(one(c) for c in requirement) or "nothing"


# ---- the route graph ------------------------------------------------------------------------------------------------

@dataclass
class Step:
    kind: str          # walk, teleport, fairy ring, spirit tree, or an edge kind (climb, gated door, hand, offset)
    text: str          # what to do: "walk 12 tiles", "TokKul-Zo (Main Plaza)", "Staircase at 3204,3207"
    tiles: int = 0
    consumes: tuple = ()
    flag: str | None = None


@dataclass
class Graph:
    adj: dict[int, list[tuple[int, float, Step]]]    # what depends on the player: edges, teleports, networks
    radj: dict[int, list[tuple[int, float, Step]]]
    assumed: list[str]
    walk: dict = field(default_factory=dict)          # walks, the same for everyone (shared, built once a table)
    rwalk: dict = field(default_factory=dict)


@cache
def _relevant() -> tuple[frozenset, frozenset, frozenset, frozenset, frozenset, frozenset]:
    """What any requirement in the table names: skills, quests, items (lower case), achievements, variables and
    achievement tests. A player's travel answers depend on these alone, so answers are shared by every player (or
    copy) that agrees on them."""
    t = table()
    skills, quests, items, cheevos, variables, tests = set(), set(), set(), set(), set(), set()

    def walk(conds):
        for c in conds:
            if "any" in c:
                walk(c["any"])
            if "all" in c:
                walk(c["all"])
            if "var" in c:
                variables.add(c["var"])
            if "skill" in c:
                skills.add(SKILL_ALIASES.get(c["skill"], c["skill"]))
            for s in c.get("skills_total", ()):
                skills.add(SKILL_ALIASES.get(s, s))
            if "quest" in c:
                quests.add(c["quest"])
            if "quest_started" in c:
                quests.add(c["quest_started"])
            if "item" in c:
                items.add(c["item"].lower())
            if "key" in c:
                items.add(c["key"].lower())
            if "achievement" in c:
                cheevos.add(c["achievement"])
            if "achievement_test" in c:
                tests.add((c["achievement_test"], c["test"]))
            if "reaper" in c:
                variables.update(("BSLAY_TARGET", "BSLAY_KILLS_LEFT"))

    for e in t.edges:
        walk(e.requirement)
    for tp in t.teleports:
        walk(tp.requirement)
    for net in t.networks.values():
        walk(net.get("requirement", []))
        walk(net.get("any_to_any", []))
        for req in net.get("hubs", {}).values():
            walk(req)
        for r in net.get("routes", []):
            walk(r[4])
        for c in net.get("consumes", []) + [c for r in net.get("routes", []) for c in r[3] or []]:
            walk(c[3] if len(c) > 3 else [])
    return (frozenset(skills), frozenset(quests), frozenset(items), frozenset(cheevos), frozenset(variables),
            frozenset(tests))


def _state_key(player: PlayerState) -> tuple:
    """The player's state as far as the table's requirements can see it (see _relevant)."""
    skills, quests, items, cheevos, variables, tests = _relevant()
    held = player.__dict__.get("_travel_key_held")
    if held is None or held[0] != player.holdings_state:
        held = player.__dict__["_travel_key_held"] = (player.holdings_state,
                                                      frozenset(i for i in items if _holds(player, i)))
    qs = []
    for q in sorted(quests):
        v = player.quests.get(q)
        if v is not None and (v.done or v.status == QuestStatus.STARTED):
            qs.append((q, bool(v.done)))
    ring = keyring.on_ring(player)
    return (tuple(player.level(s) for s in sorted(skills)), tuple(qs), held[1], player.quest_points,
            None if ring is None else tuple(sorted(ring)),
            tuple(sorted(a for a in cheevos if (x := player.achievements.get(a)) and x.completed)),
            tuple((v, (getattr(player, "vars", None) or {}).get(v)) for v in sorted(variables)),
            tuple(_test_done(player, a, s) for a, s in sorted(tests)))


_CACHE: dict[tuple, object] = {}
CACHE_SIZE = 4096  # answers kept across players; cleared whole when full


def _cached(player: PlayerState, key: tuple, make):
    """Answers are shared by every player whose travel-relevant state is the same (planning copies a player often:
    joint plans, what-ifs), so they are kept per that state, not per player object."""
    full = key + (_state_key(player), USE_OFFSET_PAIRS, USE_MEASURED_TRIPS, id(table()))
    if full not in _CACHE:
        if len(_CACHE) >= CACHE_SIZE:
            _CACHE.clear()
        _CACHE[full] = make()
    return _CACHE[full]


def graph(player: PlayerState, assume: Assume = Assume()) -> Graph | None:
    t = table()
    if t is None:
        return None
    return _cached(player, ("graph", assume), lambda: _build(t, player, assume))


_WALKS: dict[int, dict] = {}


def _walk_graph(t: Table) -> dict[int, list]:
    """The walks as an adjacency (two-way, so it serves both directions): the bulk of the graph, built once."""
    if id(t) in _WALKS:
        return _WALKS[id(t)]
    _WALKS.clear()
    adj: dict[int, list] = defaultdict(list)
    for a, b, tiles in t.walks:
        step = Step("walk", f"walk {tiles} tiles", tiles)
        adj[a].append((b, tiles * SECONDS_PER_TILE, step))
        adj[b].append((a, tiles * SECONDS_PER_TILE, step))
    _WALKS[id(t)] = dict(adj)
    return _WALKS[id(t)]


def _build(t: Table, player: PlayerState, assume: Assume) -> Graph:
    adj: dict[int, list] = defaultdict(list)

    def link(a: int, b: int, seconds: float, step: Step, both: bool = True) -> None:
        adj[a].append((b, seconds, step))
        if both:
            adj[b].append((a, seconds, step))
    for e in t.edges:
        if "offset pair" in e.flags and not USE_OFFSET_PAIRS:
            continue
        ok = meets(e.requirement, player, assume)
        if ok is False:
            continue
        flag = None
        if ok is None:
            flag = f"{e.name}: {describe(e.requirement)} (not known)"
        elif "offset pair" in e.flags:
            flag = f"{e.name} at {e.x},{e.y}: a guessed pairing (offset pair)"
        what = {"climb": "climb", "gated door": "through", "hand": "through", "offset": "through",
                "ruins": "enter", "abyss teleport": "teleport with the", "abyss obstacle": "cross the",
                "rift": "through", "wall": "cross the"}.get(e.kind, "via")
        what = what if what.endswith("the") else what + " the"
        link(t.base_edge + 2 * e.index, t.base_edge + 2 * e.index + 1, t.edge_seconds.get(e.kind, 3.0),
             Step(e.kind, f"{what} {e.name} at {e.x},{e.y}", flag=flag), both="one-way" not in e.flags)
    fairy = meets(t.networks["fairy ring"]["requirement"], player, assume)
    spirit = meets(t.networks["spirit tree"]["requirement"], player, assume)
    any_to_any = meets(t.networks["spirit tree"]["any_to_any"], player, assume)
    hubs = {name: meets(req, player, assume) for name, req in t.networks["spirit tree"]["hubs"].items()}
    # any other network (the Orthen teleportation devices): any node to any other, through a hub of its own
    other = sorted(n for n in t.networks if n not in ("fairy ring", "spirit tree"))
    other_hub = {name: OTHER_HUBS - i for i, name in enumerate(other)}
    stops: dict[str, dict[str, tuple]] = defaultdict(dict)  # a network with routes: destination -> (node, ok, stop)
    trees = []
    for tp in t.teleports:
        node = t.base_arrival + tp.arrival
        ok = meets(tp.requirement, player, assume)
        if tp.kind in other_hub:
            net = t.networks[tp.kind]
            ok = _and(ok, meets(net["requirement"], player, assume))
            if ok is False:
                continue
            if "routes" in net:  # only the listed routes (charters, carpets, canoes, eagles): linked below
                stops[tp.kind][tp.destination] = (node, ok, tp)
                continue
            flag = None if ok else f"{tp.name} {tp.destination}: {describe(net['requirement'] + tp.requirement)} " \
                                   f"(not known)"
            hub = other_hub[tp.kind]
            link(node, hub, net["seconds"], Step(tp.kind, f"{tp.name} from {tp.destination}",
                                                 consumes=_used(net.get("consumes", []), player, assume), flag=flag),
                 both=False)
            link(hub, node, 0.0, Step(tp.kind, f"to {tp.destination}", flag=flag), both=False)
        elif tp.kind == "fairy ring":
            ok = _and(ok, fairy)
            if ok is False:
                continue
            flag = None if ok else f"fairy ring {tp.destination}: {describe(tp.requirement)} (not known)"
            sec = t.networks["fairy ring"]["seconds"]
            link(node, FAIRY, sec, Step("fairy ring", f"fairy ring from {tp.destination}", flag=flag), both=False)
            link(FAIRY, node, 0.0, Step("fairy ring", f"to {tp.destination}", flag=flag), both=False)
        elif tp.kind == "spirit tree":
            ok = _and(ok, spirit)
            if ok is not False:
                trees.append((tp, node, ok))
        else:
            if ok is False or any(c.get("text") == HOUSE_TEXT for c in tp.requirement):
                continue  # the house's location isn't exported: a house teleport would land at every location at once
            flag = None
            if ok is None:
                flag = f"{tp.name}: {describe(tp.requirement)} (not known)"
            elif tp.kind == "lodestone" and any("built" in c for c in tp.requirement):
                flag = f"{tp.name}: the lodestone must be built (not known)"
            label = tp.name if tp.destination in ("", tp.name) else f"{tp.name} ({tp.destination})"
            link(ANY, node, tp.seconds, Step("teleport", label, consumes=tuple(map(tuple, tp.consumes)), flag=flag),
                 both=False)
    # networks with routes: each route [from, to, seconds or None, consumes or None, requirement] one-way between its
    # two stops (None = the network's own seconds / consumes)
    for key, by_dest in stops.items():
        net = t.networks[key]
        for a, b, sec, consumes, req in net["routes"]:
            if a not in by_dest or b not in by_dest:
                continue
            (na, oka, tpa), (nb, okb, tpb) = by_dest[a], by_dest[b]
            ok = _and(_and(oka, okb), meets(req, player, assume))
            if ok is False:
                continue
            flag = None if ok else (f"{tpa.name} {a} to {b}: "
                                    f"{describe(net['requirement'] + tpa.requirement + tpb.requirement + req)} "
                                    f"(not known)")
            used = net.get("consumes", []) if consumes is None else consumes
            link(na, nb, net["seconds"] if sec is None else sec,
                 Step(key, f"{tpa.name} from {a} to {b}", consumes=_used(used, player, assume), flag=flag),
                 both=False)
    # spirit trees: any to any after The Path of Glouphrie, else each tree to and from the hubs the player has
    sec = t.networks["spirit tree"]["seconds"]
    for tp, node, ok in trees:
        flag = None if ok else f"spirit tree {tp.destination}: {describe(tp.requirement)} (not known)"
        if any_to_any is not False:
            f2 = flag or (None if any_to_any else "The Path of Glouphrie (not known)")
            link(node, SPIRIT, sec, Step("spirit tree", f"spirit tree from {tp.destination}", flag=f2), both=False)
            link(SPIRIT, node, 0.0, Step("spirit tree", f"to {tp.destination}", flag=f2), both=False)
        else:
            for hub_tp, hub_node, hub_ok in trees:
                if hub_tp.destination in hubs and hubs[hub_tp.destination] is not False and hub_node != node:
                    f2 = flag or (None if hub_ok and hubs[hub_tp.destination] else
                                  f"spirit tree hub {hub_tp.destination} (not known)")
                    link(node, hub_node, sec, Step("spirit tree", f"spirit tree {tp.destination} to "
                                                   f"{hub_tp.destination}", flag=f2))
    radj: dict[int, list] = defaultdict(list)
    for a, outs in adj.items():
        for b, s, step in outs:
            radj[b].append((a, s, step))
    assumed = [("lodestones ASSUMED unlocked unless a quest opens them (the export doesn't say); the two that must "
                "be built are flagged"),
               "teleport items held anywhere ASSUMED carried",
               "house teleports left out (the house's location isn't exported)",
               ("walks and edges two-way unless the table says one-way, uses of teleports and edges at the "
                "table's ASSUMED seconds")]
    walk = _walk_graph(t)
    return Graph(dict(adj), dict(radj), assumed, walk, walk)


def _and(a: bool | None, b: bool | None) -> bool | None:
    if a is False or b is False:
        return False
    return None if a is None or b is None else True


def _dijkstra(g: Graph, sources: dict[int, float], reverse: bool = False, sure_only: bool = False,
              limit: float = math.inf):
    """Seconds from the sources (forward) or to them (reverse), with the step taken into each node. Forward, the
    "anywhere" node is free from every source (a teleport can be cast where you stand); reverse, reaching it means
    every node gets there at that cost (dist_to_target(n) = min(dist[n], dist[ANY])). Nodes further than `limit`
    are left out (the search stops there)."""
    adjs = (g.rwalk, g.radj) if reverse else (g.walk, g.adj)
    dist: dict[int, float] = {}
    prev: dict[int, tuple[int, Step]] = {}
    heap = [(d, n) for n, d in sources.items()]
    if not reverse:
        heap.append((min(sources.values()), ANY))
        prev[ANY] = (min(sources, key=sources.get), Step("start", "where you stand"))
    heapq.heapify(heap)
    best = dict(sources)
    if not reverse:
        best[ANY] = min(sources.values())
    while heap:
        d, n = heapq.heappop(heap)
        if n in dist:
            continue
        if d > limit:
            break
        dist[n] = d
        for adj in adjs:
            for m, s, step in adj.get(n, ()):
                if sure_only and step.flag:
                    continue
                nd = d + s
                if nd < best.get(m, math.inf):
                    best[m] = nd
                    prev[m] = (n, step)
                    heapq.heappush(heap, (nd, m))
    return dist, prev


def _path(prev, node: int, reverse: bool) -> list[Step]:
    steps = []
    seen = set()
    while node in prev and node not in seen:
        seen.add(node)
        n, step = prev[node]
        if step.kind != "start":
            steps.append(step)
        node = n
    return steps if reverse else steps[::-1]


# ---- reachability ---------------------------------------------------------------------------------------------------

@dataclass
class Reach:
    sets: set[int]            # every set the player can reach (sure or flagged)
    sure: set[int]            # reached through teleports and edges whose requirements are all known to be met
    why: dict[int, str]       # a flagged set: the first doubtful thing on the way in
    assumed: list[str]        # what the whole answer assumes
    nodes: set[int] = field(default_factory=set)       # nodes the player can get to
    sure_nodes: set[int] = field(default_factory=set)  # ... with no doubtful step

    def flag(self, s: int) -> str | None:
        return None if s in self.sure else self.why.get(s)


def reachable(player: PlayerState, assume: Assume = Assume()) -> Reach | None:
    """The sets the player can reach from their teleports. None when there is no table. Cached per player state."""
    t = table()
    if t is None:
        return None

    def make():
        g = graph(player, assume)
        dist, prev = _dijkstra(g, {ANY: 0.0})
        sure_dist, _ = _dijkstra(g, {ANY: 0.0}, sure_only=True)
        sets, sure, why = set(), set(), {}
        for n in dist:
            s = t.node_set(n)
            if s is None:
                continue
            sets.add(s)
            if n in sure_dist:
                sure.add(s)
            elif s not in why:
                why[s] = next((st.flag for st in _path(prev, n, False) if st.flag), "a doubtful step")
        return Reach(sets, sure, {s: w for s, w in why.items() if s not in sure}, g.assumed, set(dist), set(sure_dist))
    return _cached(player, ("reach", assume), make)


# ---- trips ----------------------------------------------------------------------------------------------------------

@dataclass
class Trip:
    seconds: float      # the round trip, bank time included
    tiles: int          # tiles walked, both legs
    place: Place
    bank: Place
    out: list[Step]     # place -> bank
    back: list[Step]    # bank -> place
    measured: bool      # stored shortest paths (False: straight line x FALLBACK_FACTOR, ASSUMED)
    flags: list[str]

    @property
    def consumes(self) -> list[tuple]:
        return [c for s in self.out + self.back for c in s.consumes]

    @property
    def via(self) -> list[Step]:
        return [s for s in self.out + self.back if s.kind != "walk"]

    @staticmethod
    def _leg(steps: list[Step]) -> str:
        parts = []
        for s in steps:
            if s.kind == "walk" and not s.tiles:
                continue
            if s.kind == "walk" and parts and parts[-1][0] == "walk":
                parts[-1] = ("walk", parts[-1][1] + s.tiles)
            elif s.kind == "walk":
                parts.append(("walk", s.tiles))
            elif s.kind in ("fairy ring", "spirit tree") and s.text.startswith("to ") and parts \
                    and parts[-1][0] == s.kind:
                parts[-1] = (s.kind, parts[-1][1] + " " + s.text)
            else:
                parts.append((s.kind, s.text))
        words = [f"walk {v} tile{'s' if v != 1 else ''}" if k == "walk" else (v if k != "teleport" else f"teleport by {v}")
                 for k, v in parts]
        return ", ".join(words) or "nothing"

    @property
    def how(self) -> str:
        from .mechanics.trips import BANK_SECONDS

        name = "the bank" if self.bank.name == "List of bank locations" else self.bank.name
        bank = f"{name} at {self.bank.x},{self.bank.y}"
        place = f"the {self.place.name} at {self.place.x},{self.place.y}"
        if not self.via:
            what = "measured path" if self.measured else f"straight line x{FALLBACK_FACTOR:g}, ASSUMED: no stored path"
            s = f"bank trip: {self.tiles // 2} tiles from {bank} to {place}, {what}"
        else:
            s = (f"bank trip, measured paths: from {place} to {bank}: {self._leg(self.out)}; back: "
                 f"{self._leg(self.back)}")
        s += (f"; {self.seconds:.1f} s round trip (running 2 tiles a tick, {BANK_SECONDS['bank']:g} s at the bank, "
              f"teleports and climbs at set seconds: ASSUMED)")
        if self.consumes:
            s += "; uses " + ", ".join(f"{c[1]} {c[0]}" + (f" ({c[2]})" if len(c) > 2 else "")
                                       for c in self.consumes) + " a trip (not costed)"
        if self.flags:
            s += "; relies on " + "; ".join(self.flags)
        return s


def _trip_for(t: Table, g: Graph, place: Place, banks: set[int], limit: float = math.inf):
    """The best round trip from one place: (seconds, bank node, out steps, back steps); None when there is none
    under `limit` seconds. The way back is searched whole, the way out only as far as could still beat `limit`."""
    rd, rp = _dijkstra(g, {place.index: 0.0}, reverse=True)
    any_back = rd.get(ANY, math.inf)
    back_of = {b: min(rd.get(b, math.inf), any_back) for b in banks}
    least_back = min(back_of.values(), default=math.inf)
    if least_back == math.inf:
        return None
    fd, fp = _dijkstra(g, {place.index: 0.0}, limit=limit - least_back)
    best = None
    for b in banks:
        if b not in fd or back_of[b] == math.inf:
            continue
        total = fd[b] + back_of[b]
        if total <= limit and (best is None or total < best[0] or (total == best[0] and b < best[1])):
            best = (total, b)
    if best is None:
        return None
    total, b = best
    out = _path(fp, b, False)
    back = _path(rp, b, True) if rd.get(b, math.inf) <= any_back else _path(rp, ANY, True)
    return total, b, out, back


@dataclass
class _Fields:
    """Seconds to the nearest bank and from the nearest bank (any bank each way) for every node, with the searches'
    steps: their sum is a lower bound on a round trip from there, and the trip itself when both ways reach the same
    bank. Shared by every kind of place a player asks about."""
    to_bank: dict
    to_prev: dict
    from_bank: dict
    from_prev: dict

    def bound(self, n: int) -> float:
        return min(self.to_bank.get(n, math.inf), self.to_bank.get(ANY, math.inf)) + self.from_bank.get(n, math.inf)

    def same_bank_trip(self, n: int):
        """(seconds, bank, out steps, back steps) when the nearest bank out is the nearest bank back, else None."""
        start = n if self.to_bank.get(n, math.inf) <= self.to_bank.get(ANY, math.inf) else ANY
        if n not in self.from_bank or start not in self.to_bank:
            return None
        out_bank, back_bank = _origin(self.to_prev, start), _origin(self.from_prev, n)
        if back_bank == ANY:  # back by a teleport from wherever the player banked
            back_bank = out_bank
        if out_bank == ANY or out_bank != back_bank:
            return None
        return (self.bound(n), out_bank, _path(self.to_prev, start, True), _path(self.from_prev, n, False))


def _origin(prev, node: int) -> int | None:
    """The bank a search's path to `node` starts from; ANY when the path starts with a teleport cast where the player
    stands (any bank will do); None when nothing reached it."""
    seen = set()
    while node in prev and node not in seen:
        seen.add(node)
        n, step = prev[node]
        if step.kind == "start":
            return ANY
        node = n
    return node


def _bank_fields(t: Table, g: Graph, banks: frozenset[int]) -> _Fields:
    sources = {b: 0.0 for b in banks}
    to_bank, to_prev = _dijkstra(g, sources, reverse=True)
    from_bank, from_prev = _dijkstra(g, sources)
    return _Fields(to_bank, to_prev, from_bank, from_prev)


def bank_trip(kinds: str | list[str], player: PlayerState, deposit: bool = False,
              assume: Assume = Assume(), name: str | None = None) -> Trip | None:
    """The quickest bank round trip from any place of these kinds the player can reach: the two legs searched over
    the route graph (walks at SECONDS_PER_TILE, edges, networks, teleports), + the bank's own seconds. `deposit`: a
    deposit box will do (gathering). `name`: only places so named (a boss: kind "boss", the boss portal's
    destination). None when no place of the kinds connects to a bank (the caller keeps its own constant)."""
    if not USE_MEASURED_TRIPS:
        return None
    t = table()
    if t is None:
        return None
    kinds = [kinds] if isinstance(kinds, str) else list(kinds)
    return _cached(player, ("trip", tuple(kinds), deposit, assume, name),
                   lambda: _bank_trip(t, kinds, player, deposit, assume, name))


def _bank_trip(t: Table, kinds: list[str], player: PlayerState, deposit: bool, assume: Assume,
               name: str | None = None) -> Trip | None:
    from .mechanics.trips import BANK_SECONDS

    g = graph(player, assume)
    reach = reachable(player, assume)
    places = [p for k in kinds for p in t.by_kind.get(k, ())
              if p.index in reach.nodes and (name is None or p.name == name)]
    if not places:
        return None
    bank_kinds = ("bank", "deposit box") if deposit else ("bank",)
    banks = frozenset(p.index for k in bank_kinds for p in t.by_kind.get(k, ()))
    # every place's lower bound (nearest bank each way), then exact searches in that order until none can win
    fields = _cached(player, ("bank fields", deposit, assume), lambda: _bank_fields(t, g, banks))
    order = sorted((fields.bound(p.index), p.index) for p in places)
    best = None
    for lb, n in order:
        if lb == math.inf or (best is not None and lb >= best[0][0]):
            break
        r = fields.same_bank_trip(n) or _trip_for(t, g, t.places[n], banks, best[0][0] if best else math.inf)
        if r and (best is None or r[0] < best[0][0]):
            best = (r, n)
    if best is None:
        return None
    (total, b, out, back), n = best
    flags = []
    for s in out + back:
        if s.flag and s.flag not in flags:
            flags.append(s.flag)
    if n not in reach.sure_nodes:
        why = reach.why.get(t.places[n].set) or "a doubtful step"
        if why not in flags:
            flags.append("getting there: " + why)
    tiles = sum(s.tiles for s in out + back)
    return Trip(total + BANK_SECONDS["bank"], tiles, t.places[n], t.places[b], out, back, True, flags)


def nearest(kind: str, player: PlayerState, deposit: bool = False, assume: Assume = Assume()) -> Trip | None:
    """The reachable place of `kind` with the quickest bank round trip (bank_trip for one kind)."""
    return bank_trip(kind, player, deposit, assume)


def what_if(player: PlayerState, kinds: str | list[str], quests: tuple[str, ...] = (),
            levels: dict[str, int] | None = None, deposit: bool = False) -> Trip | None:
    """bank_trip with quests taken as done and levels as reached: for valuing an unlock later."""
    return bank_trip(kinds, player, deposit, Assume(frozenset(quests), tuple(sorted((levels or {}).items()))))


@dataclass
class Visit:
    seconds: float      # from wherever the player stands (by their teleports) to the place, one way
    place: Place
    steps: list[Step]
    flags: list[str]

    @property
    def how(self) -> str:
        s = f"to the {self.place.name} at {self.place.x},{self.place.y}: {Trip._leg(self.steps)}, {self.seconds:.0f} s"
        return s + ("; relies on " + "; ".join(self.flags) if self.flags else "")


def visit(kind: str, player: PlayerState, name: str | None = None, assume: Assume = Assume()) -> Visit | None:
    """The quickest way from anywhere to a reachable place of `kind` (named `name`, when given): a teleport the
    player has, then walks, edges and networks. One way. None when there is no table or no such place is reachable
    (the caller keeps its own estimate and says so)."""
    t = table()
    if t is None:
        return None

    def search():
        return _dijkstra(graph(player, assume), {ANY: 0.0})

    dist, prev = _cached(player, ("from anywhere", assume), search)
    places = [p for p in t.by_kind.get(kind, ()) if (name is None or p.name == name) and p.index in dist]
    if not places:
        return None
    place = min(places, key=lambda p: (dist[p.index], p.index))
    steps = _path(prev, place.index, False)
    flags = []
    for s in steps:
        if s.flag and s.flag not in flags:
            flags.append(s.flag)
    return Visit(dist[place.index], place, steps, flags)


def teleport_seconds(page: str) -> float | None:
    """The table's seconds for a teleport by its wiki page ("Memory strand"), or None when the table has none."""
    t = table()
    return next((tp.seconds for tp in t.teleports if tp.name == page), None) if t else None


def fallback_tiles(a: tuple[int, int], b: tuple[int, int]) -> int:
    """A pair with no stored path: straight line x FALLBACK_FACTOR (ASSUMED; the caller must say so)."""
    return math.ceil(math.hypot(a[0] - b[0], a[1] - b[1]) * FALLBACK_FACTOR)


def fallback_trip(place: Place, bank: Place) -> Trip:
    """A bank trip for a pair with no stored path (same plane assumed walkable between them), flagged as such."""
    from .mechanics.trips import BANK_SECONDS

    tiles = fallback_tiles((place.x, place.y), (bank.x, bank.y))
    leg = [Step("walk", f"walk {tiles} tiles", tiles)]
    return Trip(tiles * SECONDS_PER_TILE * 2 + BANK_SECONDS["bank"], 2 * tiles, place, bank, leg, list(leg), False,
                [f"straight line x{FALLBACK_FACTOR:g} (no stored path)"])


# ---- facilities the recipes name ------------------------------------------------------------------------------------

# A recipe's facility (its first-named one) -> the table's kinds. Kinds are the game's names, lower case; a recipe
# naming a generic facility takes every kind that is one.
FACILITY_KINDS = {
    "anvil": ["anvil"], "burial anvil": ["burial anvil"], "dragonkin anvil": ["dragonkin anvil"],
    "barbarian anvil": ["barbarian anvil"], "kethsian anvil": ["kethsian anvil"], "imcando anvil": ["imcando anvil"],
    "furnace": ["furnace"], "range": ["range", "cooking range"], "loom": ["loom"],
    "spinning wheel": ["spinning wheel"], "potter's wheel": ["potter's wheel"], "pottery oven": ["pottery oven"],
    "obelisk": ["summoning obelisk"], "summoning obelisk": ["summoning obelisk"], "sawmill": ["sawmill"],
    "water source": ["water source"], "archaeologist's workbench": ["archaeologist's workbench"],
    "inventor's workbench": ["inventor's workbench"], "fletching workbench": ["fletching workbench"],
    "furniture workbench": ["furniture workbench"], "soul forge": ["soul forge"], "dairy churn": ["dairy churn"],
    "scrimshaw crafter": ["scrimshaw crafter"], "tailor's display": ["tailor's display"],
    "ectofuntus": ["ectofuntus"], "creation kiln": ["creation kiln"], "offering cradle": ["offering cradle"],
    "essence processor": ["essence processor"],
}


def facility_kinds(recipe: dict) -> list[str] | None:
    """The table kinds a recipe is made at, None for a recipe made anywhere (or at a facility the table lacks)."""
    facility = (recipe.get("facility") or "").split(",")[0].split("|")[0].strip().lower()
    if not facility:
        return None
    if facility.startswith("runecrafting altar") or facility.endswith(" altar"):
        rune = recipe.get("output", "").lower().removesuffix(" rune").removesuffix(" runes")
        return [f"{rune} altar"] if rune else None
    return FACILITY_KINDS.get(facility)
