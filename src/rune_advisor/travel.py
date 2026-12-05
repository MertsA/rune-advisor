"""Travel: where the planner's places are, which of them a player can reach, and the quickest way to a bank and back.

The table (data/travel.json.gz, see docs/data-package.md) holds only what the planner needs: places (banks, deposit
boxes, facilities, a few gathering nodes per tree / rock) with their coordinates and the id of the area they stand
in (a "set": the tiles a player can walk between); transports as edges between sets, each with what it needs;
teleport destinations with their set and arrival node; and walking distances in tiles between nodes (places, banks,
arrival tiles, transport ends), measured once on the game's map during development. No map ships.

For a player, `graph(player)` is a route graph in seconds: walks (tiles x SECONDS_PER_TILE), transport edges between
their two ends (requirement checked), the fairy ring and spirit tree networks between their nodes, and teleports from
anywhere to their arrival for the teleports the player has (lodestones, spells by Magic level and spellbook quest,
held items). A bank round trip is two legs searched separately (`bank_trip`): the place -> any bank, that bank ->
back; the legs may use different means (a teleport out, a fairy ring back), and the answer names every step.

Requirements live on edges: a place carries none for getting there. A requirement the table only has as text (a
lodestone or fairy ring that must be built, a house's location) counts as met but flags whatever route uses it, as do
the guessed edges (`offset pair`, switchable with USE_OFFSET_PAIRS).

What is ASSUMED, and said where it is used: lodestones are unlocked (the export doesn't carry them) except the two
that must be built and those a quest opens; running the whole way, 2 tiles a game tick; a bank costs the same few
seconds as a bank chest beside the work (trips.BANK_SECONDS["bank"]); edges and walks are two-way; a use of a
teleport, network or edge takes the table's seconds (no page states them); a teleport item counts while it is held in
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

from . import datapkg
from .models import PlayerState, QuestStatus

TABLE = "travel.json.gz"
SECONDS_PER_TILE = 0.3  # running: 2 tiles a 0.6 s tick (ASSUMED: run energy kept up)
USE_OFFSET_PAIRS = True  # the guessed dungeon pairings (edges flagged "offset pair")
USE_MEASURED_TRIPS = True  # bank trips from the table; False = the planner's constants everywhere
FALLBACK_FACTOR = 1.2  # a pair with no stored path: straight line x 1.2 (ASSUMED, flagged)
EXACT_CANDIDATES = 4  # places tried exactly when the quick bound's best bank and place disagree
# Skills as the table spells them -> as the planner does.
SKILL_ALIASES = {"Runecrafting": "Runecraft"}
ANY, FAIRY, SPIRIT = -1, -2, -3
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


def check(cond: dict, player: PlayerState, assume: Assume = Assume()) -> bool | None:
    """True / False for a condition the planner can test; None for one it can't (free text, a lodestone to build)."""
    if cond.get("unknown"):
        return None
    if "any" in cond:
        results = [check(c, player, assume) for c in cond["any"]]
        if any(r is True for r in results):
            return True
        return None if any(r is None for r in results) else False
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
    if "achievement" in cond:
        a = player.achievements.get(cond["achievement"])
        return bool(a and a.completed)
    if "lodestone" in cond:
        return True  # ASSUMED unlocked (the export doesn't carry lodestones); said in Reach.assumed
    return None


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
        if "skill" in c:
            return f"{c['skill']} {c['level']}"
        if "skills_total" in c:
            return f"{' + '.join(c['skills_total'])} {c['level']}"
        if "quest_started" in c:
            return f"{c['quest_started']} started"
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
    adj: dict[int, list[tuple[int, float, Step]]]
    radj: dict[int, list[tuple[int, float, Step]]]
    assumed: list[str]


def _state_key(player: PlayerState) -> tuple:
    return (tuple(sorted((k, v.level) for k, v in player.skills.items())),
            tuple(sorted(q for q, v in player.quests.items() if v.done or v.status == QuestStatus.STARTED)),
            player.holdings_state, sum(1 for a in player.achievements.values() if a.completed))


def _cached(player: PlayerState, key: tuple, make):
    store = player.__dict__.setdefault("_travel_cache", {})
    full = key + (_state_key(player), USE_OFFSET_PAIRS)
    if full not in store:
        store[full] = make()
    return store[full]


def graph(player: PlayerState, assume: Assume = Assume()) -> Graph | None:
    t = table()
    if t is None:
        return None
    return _cached(player, ("graph", assume), lambda: _build(t, player, assume))


def _build(t: Table, player: PlayerState, assume: Assume) -> Graph:
    adj: dict[int, list] = defaultdict(list)

    def link(a: int, b: int, seconds: float, step: Step, both: bool = True) -> None:
        adj[a].append((b, seconds, step))
        if both:
            adj[b].append((a, seconds, step))

    for a, b, tiles in t.walks:
        link(a, b, tiles * SECONDS_PER_TILE, Step("walk", f"walk {tiles} tiles", tiles))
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
        what = {"climb": "climb", "gated door": "through", "hand": "through", "offset": "through"}.get(e.kind, "via")
        link(t.base_edge + 2 * e.index, t.base_edge + 2 * e.index + 1, t.edge_seconds.get(e.kind, 3.0),
             Step(e.kind, f"{what} the {e.name} at {e.x},{e.y}", flag=flag))
    fairy = meets(t.networks["fairy ring"]["requirement"], player, assume)
    spirit = meets(t.networks["spirit tree"]["requirement"], player, assume)
    any_to_any = meets(t.networks["spirit tree"]["any_to_any"], player, assume)
    hubs = {name: meets(req, player, assume) for name, req in t.networks["spirit tree"]["hubs"].items()}
    trees = []
    for tp in t.teleports:
        node = t.base_arrival + tp.arrival
        ok = meets(tp.requirement, player, assume)
        if tp.kind == "fairy ring":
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
               "walks and edges two-way, uses of teleports and edges at the table's ASSUMED seconds"]
    return Graph(adj, radj, assumed)


def _and(a: bool | None, b: bool | None) -> bool | None:
    if a is False or b is False:
        return False
    return None if a is None or b is None else True


def _dijkstra(g: Graph, sources: dict[int, float], reverse: bool = False, sure_only: bool = False):
    """Seconds from the sources (forward) or to them (reverse), with the step taken into each node. Forward, the
    "anywhere" node is free from every source (a teleport can be cast where you stand); reverse, reaching it means
    every node gets there at that cost (dist_to_target(n) = min(dist[n], dist[ANY]))."""
    adj = g.radj if reverse else g.adj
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
        dist[n] = d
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


def _trip_for(t: Table, g: Graph, place: Place, banks: set[int]):
    """The best round trip from one place: (seconds, bank node, out steps, back steps)."""
    fd, fp = _dijkstra(g, {place.index: 0.0})
    rd, rp = _dijkstra(g, {place.index: 0.0}, reverse=True)
    any_back = rd.get(ANY, math.inf)
    best = None
    for b in banks:
        if b not in fd:
            continue
        back = min(rd.get(b, math.inf), any_back)
        if back == math.inf:
            continue
        total = fd[b] + back
        if best is None or total < best[0]:
            best = (total, b)
    if best is None:
        return None
    total, b = best
    out = _path(fp, b, False)
    if rd.get(b, math.inf) <= any_back:
        back = _path(rp, b, True)
    else:
        back = _path(rp, ANY, True)
    return total, b, out, back


def bank_trip(kinds: str | list[str], player: PlayerState, deposit: bool = False,
              assume: Assume = Assume()) -> Trip | None:
    """The quickest bank round trip from any place of these kinds the player can reach: the two legs searched over
    the route graph (walks at SECONDS_PER_TILE, edges, networks, teleports), + the bank's own seconds. `deposit`: a
    deposit box will do (gathering). None when no place of the kinds connects to a bank (the caller keeps its own
    constant)."""
    if not USE_MEASURED_TRIPS:
        return None
    t = table()
    if t is None:
        return None
    kinds = [kinds] if isinstance(kinds, str) else list(kinds)
    return _cached(player, ("trip", tuple(kinds), deposit, assume),
                   lambda: _bank_trip(t, kinds, player, deposit, assume))


def _bank_trip(t: Table, kinds: list[str], player: PlayerState, deposit: bool, assume: Assume) -> Trip | None:
    from .mechanics.trips import BANK_SECONDS

    g = graph(player, assume)
    reach = reachable(player, assume)
    places = [p for k in kinds for p in t.by_kind.get(k, ()) if p.index in reach.nodes]
    if not places:
        return None
    bank_kinds = ("bank", "deposit box") if deposit else ("bank",)
    banks = {p.index for k in bank_kinds for p in t.by_kind.get(k, ())}
    # quick bound: from all places at once, and back to all of them at once, labelled by the place
    sources = {p.index: 0.0 for p in places}
    fd, fp = _dijkstra(g, sources)
    rd, rp = _dijkstra(g, sources, reverse=True)

    def origin(prev, n, reverse):
        seen = set()
        while n in prev and n not in seen:
            seen.add(n)
            n = prev[n][0]
        return n

    bound = []
    any_back = rd.get(ANY, math.inf)
    for b in banks:
        if b in fd:
            back = min(rd.get(b, math.inf), any_back)
            if back < math.inf:
                bound.append((fd[b] + back, b))
    if not bound:
        return None
    bound.sort()
    candidates = []
    for _, b in bound:
        for n in (origin(fp, b, False), origin(rp, b if rd.get(b, math.inf) <= any_back else ANY, True)):
            if 0 <= n < t.base_arrival and n not in candidates and t.places[n].kind in kinds:
                candidates.append(n)
        if len(candidates) >= EXACT_CANDIDATES:
            break
    best = None
    for n in candidates:
        r = _trip_for(t, g, t.places[n], banks)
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
