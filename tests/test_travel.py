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
    assert t.source.startswith("[REVIEW]")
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
    """A rune altar's way in (the ruins) has no known far end in the table: the planner keeps its own trip."""
    assert travel.bank_trip("air altar", _player()) is None
    recipe = {"skill": "Runecraft", "output": "Air rune", "facility": "Runecrafting altar (elemental)",
              "materials": [["Pure essence", 1]]}
    _, how = processing.trip_seconds(recipe, _player())
    assert how.endswith("(ASSUMED)")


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
