"""Travel (data/travel.json.gz, rune_advisor.travel): the table, who can reach what, and measured bank trips."""

from __future__ import annotations

import pytest

from rune_advisor import datapkg, travel
from rune_advisor.mechanics import processing
from rune_advisor.models import PlayerState, Quest, QuestStatus, Skill
from rune_advisor.xp import xp_at

pytestmark = pytest.mark.skipif(not datapkg.exists(travel.TABLE), reason="no travel table in the data")

SKILLS = ["Attack", "Strength", "Defence", "Hitpoints", "Magic", "Crafting", "Cooking", "Fishing", "Ranged",
          "Agility", "Smithing", "Mining", "Woodcutting", "Prayer", "Summoning"]
FAIRY = ["A Fairy Tale I - Growing Pains", "A Fairy Tale II - Cure a Queen", "A Fairy Tale III - Battle at Ork's Rift"]


def _player(level: int = 99, quests=(), items=()) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, level, xp_at(s, level)) for s in SKILLS}
    for q in quests:
        p.quests[q] = Quest(q, QuestStatus.COMPLETED, 1)
    p.inventories = {"BANK": {i: 1 for i in items}}
    return p


def test_the_table_loads():
    t = travel.table()
    assert t.source and "[REVIEW]" not in t.source
    kinds = t.by_kind
    assert len(kinds["bank"]) > 300 and kinds["anvil"] and kinds["furnace"]
    n_nodes = t.base_edge + 2 * len(t.edges)
    assert all(0 <= a < n_nodes and 0 <= b < n_nodes and 0 <= d <= t.max_tiles for a, b, d in t.walks)
    assert all(0 <= tp.arrival < len(t.arrivals) and tp.seconds > 0 for tp in t.teleports)
    assert {tp.kind for tp in t.teleports} >= {"lodestone", "spell", "item", "fairy ring", "spirit tree"}
    assert not [p for p in t.places if p.extra.get("requirement")]  # requirements live on edges


def test_a_quest_on_an_edge_opens_its_area():
    """The Legends' Guild's door is the only way into its grounds: shut before Legends' Quest, open after."""
    t = travel.table()
    door = next(e for e in t.edges if e.name == "Legends' Guild")
    assert door.requirement == [{"quest": "Legends' Quest"}]
    assert door.b not in travel.reachable(_player()).sets
    assert door.b in travel.reachable(_player(quests=["Legends' Quest"])).sets
    assert door.b in travel.reachable(_player(), travel.Assume(
        frozenset({"Legends' Quest"}))).sets


def test_an_item_on_an_edge_opens_the_crafting_guild():
    t = travel.table()
    door = next(e for e in t.edges if e.name == "Crafting Guild")
    assert door.b not in travel.reachable(_player()).sets
    assert door.b in travel.reachable(_player(items=["Brown apron"])).sets
    assert door.b not in travel.reachable(_player(level=30, items=["Brown apron"])).sets  # Crafting 40 too


@pytest.mark.parametrize("kind", ["furnace", "anvil"])
def test_the_nearest_bank_for_a_furnace_and_an_anvil(kind):
    trip = travel.bank_trip(kind, _player())
    assert trip is not None and trip.measured
    assert trip.place.kind == kind and trip.bank.kind == "bank"
    assert trip.tiles <= 40 and 3 <= trip.seconds <= 20
    assert "measured path" in trip.how and f"the {trip.place.name} at {trip.place.x},{trip.place.y}" in trip.how


def test_the_fallback_is_flagged():
    t = travel.table()
    place, bank = t.by_kind["furnace"][0], t.by_kind["bank"][0]
    trip = travel.fallback_trip(place, bank)
    assert not trip.measured and trip.tiles == 2 * travel.fallback_tiles((place.x, place.y), (bank.x, bank.y))
    assert "ASSUMED" in trip.how and trip.flags


def test_no_route_keeps_the_constant():
    """Without a talisman (or a stand-in) and without the Abyss a rune altar has no way in: the planner keeps its own
    trip. With the talisman the ruins open and the trip is measured."""
    assert travel.bank_trip("air altar", _player()) is None
    recipe = {"skill": "Runecraft", "output": "Air rune", "facility": "Runecrafting altar (elemental)",
              "materials": [["Pure essence", 1]]}
    _, how = processing.trip_seconds(recipe, _player())
    assert how.endswith("(ASSUMED)")
    for key in ("Air talisman", "Omni-tiara", "Elemental talisman", "Wicked hood"):
        trip = travel.bank_trip("air altar", _player(items=[key]))
        assert trip is not None and any("Air ruins" in s.text for s in trip.back), key
    assert travel.bank_trip("nature altar", _player(items=["Elemental talisman"])) is None  # elemental runes only


def _abyss_player(level: int = 99, quests=("Enter the Abyss (miniquest)",), nexus: int = 0) -> PlayerState:
    p = _player(level=level, quests=quests)
    p.vars["ARCH_RELIC_NEXUS_MOD_UNLOCKED"] = nexus
    return p


def test_the_abyss_takes_a_player_to_any_altar_without_a_talisman():
    """The Mage of Zamorak (after the miniquest) into the outer ring, an obstacle (a skill at 30), a rift to the
    altar; Nexus Mod lands in the centre; the cosmic rift wants Lost City too."""
    trip = travel.bank_trip("nature altar", _abyss_player())
    assert trip is not None
    kinds = [s.kind for s in trip.back]
    assert kinds.index("abyss teleport") < kinds.index("abyss obstacle") < kinds.index("rift")
    assert any("Nature rift" in s.text for s in trip.back)
    nexus = travel.bank_trip("nature altar", _abyss_player(nexus=1))
    assert "abyss obstacle" not in [s.kind for s in nexus.back] and nexus.seconds < trip.seconds
    assert travel.bank_trip("nature altar", _abyss_player(quests=())) is None
    assert travel.bank_trip("nature altar", _abyss_player(level=20)) is None  # no skill at 30 for an obstacle
    assert travel.bank_trip("cosmic altar", _abyss_player()) is None
    assert travel.bank_trip("cosmic altar", _abyss_player(quests=("Enter the Abyss (miniquest)", "Lost City")))


def test_prifddinas_fairy_ring_is_gated_and_joined_to_the_city():
    """DJS lands in Prifddinas's streets (it had been a one-tile pocket beside the ring) and only after Plague's End,
    arriving and leaving alike."""
    t = travel.table()
    djs = next(tp for tp in t.teleports if tp.kind == "fairy ring" and tp.destination == "DJS")
    lode = next(tp for tp in t.teleports if tp.name == "Prifddinas Lodestone (spell)")
    assert djs.set == lode.set
    node = t.base_arrival + djs.arrival
    for quests, offered in ((FAIRY, False), (FAIRY + ["Plague's End"], True)):
        g = travel.graph(_player(quests=quests))
        assert (node in {m for m, _, _ in g.adj.get(travel.FAIRY, [])}) is offered
        assert (travel.FAIRY in {m for m, _, _ in g.adj.get(node, [])}) is offered
    g = travel.graph(_player(quests=FAIRY + ["Plague's End"]))
    dist, _ = travel._dijkstra(g, {node: 0.0})
    banks = {p.index for p in t.by_kind["bank"]}
    assert min(d for n, d in dist.items() if n in banks and n not in (travel.ANY,)) < 30  # a bank on foot


def test_a_ring_that_must_be_built_reads_the_export():
    t = travel.table()
    cjs = next(tp for tp in t.teleports if tp.kind == "fairy ring" and tp.destination == "CJS")
    p = _player(quests=["Legends' Quest"])
    assert travel.meets(cjs.requirement, p) is None  # the export doesn't say
    p.vars["FAIRYRING_KHARAZI_UNLOCKED"] = 0
    assert travel.meets(cjs.requirement, p) is False
    p.vars["FAIRYRING_KHARAZI_UNLOCKED"] = 1
    assert travel.meets(cjs.requirement, p) is True


def _tree_trip(player):
    return travel.bank_trip("tree: Mahogany", player)


def test_tokkul_zo_out_and_a_fairy_ring_back():
    """The user's example (2026-12-05): bank by teleport to a spot beside a bank, come back through a fairy ring that
    lands near the work. TzHaar's banks lie by the TokKul-Zo's landings and its own ring (BLP)."""
    base = _player(quests=FAIRY)
    without = _tree_trip(base)
    with_ring = _tree_trip(_player(quests=FAIRY, items=["TokKul-Zo"]))
    assert with_ring.seconds < without.seconds
    assert with_ring.out[0].kind == "teleport" and "TokKul-Zo" in with_ring.out[0].text
    assert any(s.kind == "fairy ring" for s in with_ring.back)
    assert with_ring.bank.set != with_ring.place.set  # the route spans several sets
    assert not any("TokKul" in s.text for s in without.out + without.back)
    assert "TokKul-Zo" in with_ring.how and "fairy ring" in with_ring.how
    assert with_ring.consumes == []  # its teleports use no charges (the wiki)


def test_an_attuned_crystal_seed_to_a_district_bank():
    """Prifddinas's districts each have a seed landing; the seed takes the way out to a bank (Trahaearn) where
    the player would otherwise use another teleport, and the trip names it."""
    quests = ["Plague's End", "The Eyes of Glouphrie"]
    without = travel.bank_trip("bone grinder", _player(quests=quests + FAIRY))
    seeded = travel.bank_trip("bone grinder", _player(quests=quests + FAIRY, items=["Attuned crystal teleport seed"]))
    assert seeded.seconds < without.seconds
    assert any("crystal teleport seed" in s.text for s in seeded.out)
    assert not any("crystal teleport seed" in s.text for s in without.out + without.back)
    assert seeded.bank.set != seeded.place.set


def test_a_recipe_row_names_the_measured_trip():
    from rune_advisor.cost import _load_wiki_rates

    row = next(r for r in _load_wiki_rates() if r["method"] == "Trout")
    player = _player()
    timed = processing.timed_row(dict(row), player)
    assert timed is not None
    text = " ".join(timed["assumptions"]) if isinstance(timed["assumptions"], list) else timed["assumptions"]
    assert "bank trip" in text and "measured path" in text and "ASSUMED)" in text
    old = travel.USE_MEASURED_TRIPS
    try:
        travel.USE_MEASURED_TRIPS = False
        plain = processing.timed_row(dict(row), _player())
    finally:
        travel.USE_MEASURED_TRIPS = old
    text = " ".join(plain["assumptions"]) if isinstance(plain["assumptions"], list) else plain["assumptions"]
    assert "3 s bank trip (ASSUMED)" in text and "measured" not in text


def test_a_network_of_its_own_joins_any_device_to_any_other():
    """The Orthen teleportation devices: a network the table lists beside the fairy rings, any node to any other
    through a hub of its own once each device is open (the export doesn't carry the devices' state: not known)."""
    t = travel.table()
    kind = "orthen teleportation device"
    if kind not in t.networks:
        pytest.skip("the table has no Orthen network")
    nodes = [tp for tp in t.teleports if tp.kind == kind]
    assert len(nodes) >= 4
    hub = travel.OTHER_HUBS - sorted(n for n in t.networks if n not in ("fairy ring", "spirit tree")).index(kind)
    p = _player()
    p.skills.update({s: Skill(s, 99, xp_at(s, 99)) for s in ("Archaeology", "Runecraft", "Divination")})
    assert not travel.graph(p).adj.get(hub)  # no associate qualification: no device works
    from rune_advisor.models import Achievement
    p.achievements = {n: Achievement(n, 0, True) for n in ("Qualification - Associate", "Know Thy Measure")}
    g = travel.graph(p)
    reached = {m for m, _, _ in g.adj.get(hub, [])}
    assert reached == {t.base_arrival + tp.arrival for tp in nodes}
    assert all(step.flag for _, _, step in g.adj[hub])  # each device's activation is not exported


def test_a_key_on_the_steel_key_ring_opens_its_door():
    """The ring's keys are the tests of "Are You The Keymaster?" (one bit each): a key on it counts as held."""
    from rune_advisor import keyring
    from rune_advisor.models import Achievement
    tests = [{"kind": "varBit", "description": k, "complete": k == "Dusty key"} for k in keyring.KEYS]
    p = _player()
    cond = {"key": "Dusty key"}
    assert travel.check(cond, p) is None  # nothing exported about the ring: unknown
    p.achievements = {keyring.ACHIEVEMENT: Achievement(keyring.ACHIEVEMENT, 0, False, requirements=tests)}
    assert keyring.on_ring(p) == {"Dusty key"}
    assert travel.check(cond, p) is True
    assert travel.check({"key": "Brass key"}, p) is False
    assert travel.check({"key": "Brass key"}, _player(items=["Brass key"])) is True
    p.achievements = {keyring.ACHIEVEMENT: Achievement(keyring.ACHIEVEMENT, 0, True)}
    assert keyring.on_ring(p) == set(keyring.KEYS)


def test_key_doors_in_the_table_name_their_key():
    """Every door a ring key opens is gated on the key condition, never on the item alone."""
    from rune_advisor import keyring
    t = travel.table()

    def keys(conds):
        for c in conds:
            yield from keys(c.get("any", []) + c.get("all", []))
            if "key" in c:
                yield c["key"]
            if c.get("item") in keyring.KEYS:
                raise AssertionError(f"{c['item']} is tested as an item")

    used = {k for e in t.edges for k in keys(e.requirement)}
    assert used <= set(keyring.KEYS)
    assert {"Brass key", "Dusty key", "New key", "Shortcut key"} <= used


def test_an_achievement_test_reads_one_route_unlock():
    """Balloon destinations are the tests of "Around the World in Six Ways" (one var bit each, named by the test's
    description): met when the achievement is done, else the test's own state, unknown with no achievement data."""
    from rune_advisor.models import Achievement
    a = "Around the World in Six Ways"
    cond = {"achievement_test": a, "test": "Varrock (10 willow logs)"}
    p = _player()
    assert travel.check(cond, p) is None
    tests = [{"kind": "varBit", "description": "Varrock (10 willow logs)", "complete": True},
             {"kind": "varBit", "description": "Castle Wars (10 yew logs)", "complete": False}]
    p.achievements = {a: Achievement(a, 0, False, requirements=tests)}
    assert travel.check(cond, p) is True
    assert travel.check({"achievement_test": a, "test": "Castle Wars (10 yew logs)"}, p) is False
    assert travel.check({"achievement_test": a, "test": "Nowhere"}, p) is None
    p.achievements = {a: Achievement(a, 0, True)}
    assert travel.check({"achievement_test": a, "test": "Castle Wars (10 yew logs)"}, p) is True


def _route_steps(g, t, kind):
    """(from destination, to destination) -> step for every route link of a network in a player's graph."""
    node_dest = {t.base_arrival + tp.arrival: tp.destination for tp in t.teleports if tp.kind == kind}
    return {(node_dest[a], node_dest[b]): step for a, outs in g.adj.items() if a in node_dest
            for b, _, step in outs if b in node_dest and step.kind == kind}


def test_routed_networks_follow_their_routes():
    """Charters, carpets, canoes, balloons, eagles and gliders join only their listed routes: a glider can land at
    Lemanto Andra but not leave it, a canoe's reach grows with Woodcutting, a charter names its fare."""
    t = travel.table()
    if "charter ship" not in t.networks:
        pytest.skip("the table has no routed networks")
    p = _player(quests=["The Grand Tree", "Cabin Fever", "Priest in Peril"])
    p.skills["Woodcutting"] = Skill("Woodcutting", 27, xp_at("Woodcutting", 27))
    g = travel.graph(p)
    glider = _route_steps(g, t, "gnome glider")
    assert ("Kar-Hewo (Al Kharid)", "Lemanto Andra (Varrock Dig Site)") in glider
    assert not [k for k in glider if k[0] == "Lemanto Andra (Varrock Dig Site)"]
    canoe = _route_steps(g, t, "river lum canoe")
    assert ("Lumbridge", "Barbarian Village") in canoe and ("Lumbridge", "Edgeville") not in canoe
    charter = _route_steps(g, t, "charter ship")
    step = charter[("Port Sarim", "Catherby")]
    assert step.consumes and step.consumes[0][0] == "Coins"
    assert not [k for k in charter if "Port Tyras" in k]  # Regicide not started


def test_a_balloon_flies_only_to_unlocked_destinations():
    from rune_advisor.models import Achievement
    t = travel.table()
    if "hot air balloon" not in t.networks:
        pytest.skip("the table has no balloon network")
    a = "Around the World in Six Ways"
    p = _player(quests=["Enlightened Journey"])
    p.skills["Firemaking"] = Skill("Firemaking", 99, xp_at("Firemaking", 99))
    tests = [{"kind": "varBit", "description": d, "complete": d.startswith("Varrock")}
             for d in ("Crafting Guild (10 oak logs)", "Varrock (10 willow logs)", "Castle Wars (10 yew logs)",
                       "Grand Tree (3 magic logs)")]
    p.achievements = {a: Achievement(a, 0, False, requirements=tests)}
    routes = _route_steps(travel.graph(p), t, "hot air balloon")
    assert ("Taverley", "Varrock") in routes and not routes[("Taverley", "Varrock")].flag
    assert ("Taverley", "Castle Wars") not in routes
    assert routes[("Taverley", "Varrock")].consumes[0][:2] == ("Balloon log charges", 3)


def test_a_rope_rack_makes_the_eagle_free():
    """A consumed item may name what makes it free: a flight from an eyrie with its rope rack built uses no rope;
    with the rack not exported the rope stays, saying so."""
    from rune_advisor.travel import _used
    rope = [["Rope", 1, "used on the eagle", [{"var": "CONSTRUCTION_SHORTCUT_PEAK_EAGLE", "text": "the rack built"}]]]
    p = _player()
    p.vars = {"CONSTRUCTION_SHORTCUT_PEAK_EAGLE": 1}
    assert _used(rope, p) == ()
    p.vars = {"CONSTRUCTION_SHORTCUT_PEAK_EAGLE": 0}
    assert _used(rope, p) == (("Rope", 1, "used on the eagle"),)
    p.vars = {}
    (item, n, note), = _used(rope, p)
    assert item == "Rope" and "free if the rack built (not known)" in note
    assert _used([["Coins", 5, "fare"]], p) == (("Coins", 5, "fare"),)


def test_reaper_portal_needs_the_exported_assignment():
    """A Reaper portal route counts only for the boss of the exported Soul Reaper assignment with kills left;
    an export without BSLAY_TARGET opens none (nothing assumed)."""
    from rune_advisor.player import reaper_task_from_vars

    cond = {"reaper": ["The Gate of Elidinis"]}
    p = _player()
    assert travel.check(cond, p) is False  # older export: no assignment known, none assumed
    p.vars = {"BSLAY_TARGET": 53, "BSLAY_KILLS_LEFT": 4}
    assert reaper_task_from_vars(p.vars) == ("The Gate of Elidinis", 4)  # data/reaper_targets.json
    assert travel.check(cond, p) is True
    assert travel.check({"reaper": ["Vorago"]}, p) is False
    p.vars = {"BSLAY_TARGET": 53, "BSLAY_KILLS_LEFT": 0}  # the task's kills done: the portal has nowhere to go
    assert travel.check(cond, p) is False
    assert "Soul Reaper assignment to Vorago" in travel.describe([{"reaper": ["Vorago"]}])
