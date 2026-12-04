"""What a new or low-level account showed up (synthetic snapshots, 2026-12-03): sources and quests the planner
offered that such an account cannot use."""

from __future__ import annotations

import json

import pytest

from rune_advisor import datapkg
from rune_advisor.cost import CostModel
from rune_advisor.models import Achievement, PlayerState, Skill
from rune_advisor.recommend import gathering
from rune_advisor.recommend.base import Context
from rune_advisor.recommend.gathering import Source
from rune_advisor.xp import xp_at


def _player(level: int = 10, **skills: int) -> PlayerState:
    names = ["Attack", "Strength", "Defence", "Hitpoints", "Mining", "Smithing", "Prayer", "Hunter", "Slayer"]
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, skills.get(s, level), xp_at(s, skills.get(s, level))) for s in names}
    return p


def test_quest_prerequisites_come_from_the_game():
    """The wiki's quest table carries skill levels only; the quests that must be done first, the quest points and
    the fight are the game's own quest definitions'. Dream Mentor was an hour's work for a new account."""
    from rune_advisor import planning
    from rune_advisor.sources import game_configs, wiki

    known = game_configs.quest_prereqs()
    assert known["Lunar Diplomacy"]["quests"] == ["The Fremennik Trials", "Lost City"]
    assert known["Lunar Diplomacy"]["skills"]["Magic"] == 65
    assert known["Dream Mentor"]["combat"] == 98  # "four level 88-98 enemies"
    assert known["Dragon Slayer"]["quest_points"] == 33
    assert known["Cook's Assistant"] == {"quests": [], "skills": {}, "quest_points": 0, "combat": 0}
    lookup = planning.with_game_prereqs(lambda t: wiki.QuestInfo(name=t, length="Short", skill_reqs={"Magic": 70, "quest points": 20}))
    info = lookup("Lunar Diplomacy")
    assert {"The Fremennik Trials", "Lost City"} <= set(info.linked_pages)
    assert info.skill_reqs["Magic"] == 70 and info.skill_reqs["Mining"] == 60  # the higher of the two, both lists
    assert "quest points" not in info.skill_reqs and info.quest_points == 20
    assert planning.with_game_prereqs(lambda t: None)("Dream Mentor").combat == 98


def test_a_source_wanting_a_level_can_beat_one_usable_now():
    """Before, any source usable now won: a level 10 account got steel bars from implings at two hours each,
    never by smelting at Smithing 20."""
    ctx = Context(player=_player(), cost=CostModel.default(use_wiki=False))
    g = ctx.gatherer
    implings = Source("drop", "implings", hours_per_unit=2.0)
    smelt = Source("craft", "smelt", hours_per_unit=0.01, unlock={"Smithing": 20})
    master = Source("craft", "a master's recipe", hours_per_unit=0.01, unlock={"Smithing": 99})
    broken = Source("craft", "an input nobody sells", hours_per_unit=0.0, unsourced=frozenset({"Thing"}))
    assert g._pick([implings, smelt, broken], gathering.UNLOCK_BREAKEVEN_UNITS) is smelt
    assert g._pick([implings, master], 1) is implings  # one unit isn't worth 89 levels
    assert g._pick([broken, implings], 1) is implings  # an unsourced chain loses to any without
    assert g._unlock_estimate(smelt) > 0 and g._unlock_estimate(implings) == 0


def test_ores_and_logs_are_not_guessed_at_scenery():
    """A level 10 miner was sent to the Living Rock Caverns' concentrated coal (Mining 77) at a guessed 60 an
    hour: an ore's rocks are simulated with their levels, so no flagged scenery rate stands in for them, and a rock
    above the player's level is a source with the level to train."""
    from rune_advisor import sim

    assert {"Coal", "Logs", "Iron ore"} <= sim.gathered_items()
    ctx = Context(player=_player(Mining=5), cost=CostModel.default(use_wiki=False))
    ctx.gatherer.source("Coal")
    spots = [spot for spot, *_ in ctx.gatherer._drops().get("Coal", [])]
    assert not any("ASSUMED" in s and "coal" in s.lower() for s in spots)
    mined = ctx.gatherer._boosted_gather_uncached("Coal")
    assert mined is not None and mined.unlock == {"Mining": 20}


def test_money_making_rate_follows_the_account_when_none_is_set():
    assert gathering.default_coins_per_hour(_player(10)) == gathering.MIN_COINS_PER_HOUR
    assert gathering.default_coins_per_hour(_player(99)) == gathering.DEFAULT_COINS_PER_HOUR
    assert 400_000 < gathering.default_coins_per_hour(_player(60)) < 800_000
    assert gathering.default_coins_per_hour(PlayerState(name="PlayerOne")) == gathering.DEFAULT_COINS_PER_HOUR


def test_prayer_guide_rows_use_up_bones_and_check_their_altar():
    """The guide quotes xp an hour at altars it names in a word: a level 10 account went from Prayer 10 to 31 in a
    minute at the Chaos altar's 1.2m xp an hour, with no bones and no Elite Wilderness set."""
    rows = {r["method"]: r for r in json.loads(datapkg.path("wiki_rates.json").read_text()) if r["skill"] == "Prayer"}
    altar = rows["Offering Frost dragon bones at Chaos altar (Elite Wilderness achievements)"]
    assert altar["needs_achievement"] == "Wilderness Set Tasks - Elite"
    assert altar["recipe"]["variants"][0] == {"output_qty": 1, "xp": 630.0, "ticks": None, "materials": [["Frost dragon bones", 1]]}
    slime = dict(rows["Worshipping Ectofuntus with Dragon bones"]["recipe"]["variants"][0]["materials"])
    assert slime == {"Dragon bones": 1, "Bucket of slime": 1}
    assert rows["Burying Bones"]["recipe"]["variants"][0]["xp"] == 4.5
    assert "75 Construction" in rows["Offering Dragon bones at gilded altar (player-owned house)"]["requirements"]
    # every bone row is costed in bones
    assert all(r.get("recipe") for m, r in rows.items() if m.startswith(("Burying", "Offering", "Worshipping")))
    p = _player()
    excluded = {m for _, m, _ in CostModel.default(player=p).excluded}
    assert altar["method"] in excluded and "Burying Bones" not in excluded
    p.achievements["Wilderness Set Tasks - Elite"] = Achievement("Wilderness Set Tasks - Elite", 0, True)
    assert altar["method"] not in {m for _, m, _ in CostModel.default(player=p).excluded}


def test_a_boss_feat_wants_the_levels_its_fight_does():
    """The game's tests for a boss feat say "do it". Its Combat subcategory names the boss, whose own levels are the
    levels the fight is assumed to take; a boss or dungeon the tables give no levels for wants 80."""
    from rune_advisor import drops
    from rune_advisor.recommend import plans

    p = _player(10)
    assert drops.boss_named("Seiryu") == "Seiryu the Azure Serpent" and drops.boss_named("Giant Mole") == "Giant mole"
    assert drops.fight_needs(p, "Giant Mole") == {"Attack": 65}
    assert drops.fight_needs(p, "Elite Dungeon: Shadow Reef") == {"Attack": 80}  # no one boss: ASSUMED
    assert drops.fight_needs(p, "Boss Pets") == {}
    assert drops.fight_needs(_player(99), "Giant Mole") == {}

    p.achievements = {"Mole Feat": Achievement("Mole Feat", 10, False, category="Combat / Giant Mole",
                                               requirements=[{"kind": "varBit", "group": 0, "description": "Do it."}])}
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False))
    plan = plans.achievement_plan(ctx, "Mole Feat")
    assert any(n.startswith("65 Attack") for n in plan.needs)
    assert plan.hours >= plans.skill_plan(ctx, "Attack", 65).hours > 0


def test_parts_of_an_achievement_share_what_they_need():
    """A set of feats that each want the same level (or quest) pays for it once."""
    from rune_advisor.recommend import plans

    p = _player(10)
    test = {"kind": "skill", "group": 0, "skills": ["Mining"], "totalLevels": 40}
    p.achievements = {
        "One": Achievement("One", 5, False, requirements=[dict(test)]),
        "Two": Achievement("Two", 5, False, requirements=[dict(test, totalLevels=50)]),
        "Both": Achievement("Both", 5, False, requirements=[
            {"kind": "achievement", "group": 0, "achievement": "One"},
            {"kind": "achievement", "group": 0, "achievement": "Two"}]),
    }
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False))
    one, two = plans.achievement_plan(ctx, "One").hours, plans.achievement_plan(ctx, "Two").hours
    assert 0 < one < two
    assert plans.achievement_plan(ctx, "Both").hours == pytest.approx(two)  # Mining 50 covers Mining 40

    paid = plans.Paid()
    assert paid.level(ctx, "Mining", 40).hours == pytest.approx(one)
    assert paid.level(ctx, "Mining", 50).hours == pytest.approx(two - one)
    assert paid.level(ctx, "Mining", 45).hours == 0


def test_invention_opens_with_its_three_skills_at_80():
    from rune_advisor import invention
    from rune_advisor.recommend import plans

    names = ("Invention", "Crafting", "Divination", "Smithing")
    p = PlayerState(name="PlayerOne", members=True, ironman=False)
    p.skills = {s: Skill(s, 1 if s == "Invention" else 60, xp_at(s, 1 if s == "Invention" else 60)) for s in names}
    assert not invention.unlocked(p)
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False))
    plan = plans.skill_plan(ctx, "Invention", 10)
    assert {n.split(" (")[0] for n in plan.needs} == {"10 Invention", "80 Crafting", "80 Divination", "80 Smithing"}
    for s in names[1:]:
        p.skills[s] = Skill(s, 80, xp_at(s, 80))
    assert invention.unlocked(p)
    assert [n.split(" (")[0] for n in plans.skill_plan(ctx, "Invention", 10).needs] == ["10 Invention"]


def test_dnds_wait_for_their_requirements():
    from rune_advisor import dnd

    blocked = {r.dnd: r.blocked for r in dnd.rewards(_player(10))}
    assert blocked["Big Chinchompa"] == ["Hunter 78"]
    assert not {r.dnd: r.blocked for r in dnd.rewards(_player(10, Hunter=80))}["Big Chinchompa"]


def test_gear_worn_later_is_measured_against_gear_of_its_time():
    """A weapon worn eighty levels from now does not replace today's iron sword: its gain is capped at what it adds
    over a typical weapon ten tiers below it."""
    from rune_advisor.gear import typical_damage
    from rune_advisor.recommend.tracks import gear as gear_track

    p = _player(10)
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False))
    name = "Drygore longsword"
    saved_now = gear_track.upgrade_hours_saved(ctx, "melee", 20.0)
    saved_later = gear_track.upgrade_hours_saved(ctx, "melee", 20.0, [name])
    cap = typical_damage("melee", 90) / typical_damage("melee", 80) - 1
    assert 0 < cap < 0.5 and 0 < saved_later < saved_now * 0.2


def test_construction_contracts_use_up_planks():
    """The guide quotes contracts in xp an hour; a contract is 15,000 xp plus its planks' own (the wiki's page), so
    each row is costed in planks. The outfit's rows need the outfit; mahogany contracts don't end at level 100."""
    rows = {r["method"]: r for r in json.loads(datapkg.path("wiki_rates.json").read_text()) if r["skill"] == "Construction"}
    teak = rows["Construction Contracts (teak plank, lodestone travel)"]
    (variant,) = teak["recipe"]["variants"]
    (plank, n), = variant["materials"]
    assert plank == "Teak plank" and variant["xp"] == 15_000 + n * 90
    assert rows["Construction Contracts (mahogany plank, master constructor's outfit)"]["needs_item"] == "Master constructor's outfit"
    assert rows["Construction Contracts (mahogany plank, instant teleports)"]["level_max"] is None
    assert rows["Construction Contracts (eternal plank, lodestone travel)"]["hand"]

    p = _player(60, Construction=60)
    p.skills["Construction"] = Skill("Construction", 60, xp_at("Construction", 60))
    usable = {m["method"] for m in CostModel.default(player=p).available_methods("Construction", 60)}
    assert "Construction Contracts (teak plank, lodestone travel)" in usable
    assert "Construction Contracts (teak plank, master constructor's outfit)" not in usable
    p.inventories = {"BANK": {"Master constructor's outfit": 1}}
    usable = {m["method"] for m in CostModel.default(player=p).available_methods("Construction", 60)}
    assert "Construction Contracts (teak plank, master constructor's outfit)" in usable


def test_a_daily_search_and_a_clue_chest_are_not_hourly_sources():
    """The aquarium's mermaid's purse is searched once a day (the wiki calls it scenery, like a tree: it was 21,665
    mahogany planks at 60 an hour), and the Triskelion chest opens with clue rewards, not daily."""
    from rune_advisor import drops

    assert drops.source_kind("Mermaid's purse") == "other"  # searched once a day, not 60 an hour
    assert drops.EXCLUDED_SOURCES.search("Triskelion Treasures")


def test_a_method_that_uses_nothing_up_beats_a_run_that_costs_more_to_supply():
    """An ironman's band took a recipe method whenever one existed, whatever its supplies cost to gather. A guide
    method that buys no supplies competes at its own rate."""
    from rune_advisor.recommend.materials import MaterialRun

    p = _player(60)
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False))
    free = {"skill": "Farming", "method": "Picking flowers", "level_min": 1, "level_max": None,
            "xp_per_hour_low": 50_000, "xp_per_hour_high": None, "bought_supplies": False}
    unknown = dict(free, method="Something unmodelled", bought_supplies=None, xp_per_hour_low=900_000)
    run = ctx._cheapest_to_gather([unknown, free], 100_000, {}, None)
    assert isinstance(run, MaterialRun) and run.method == "Picking flowers" and run.covered
    assert run.describe() == ["Picking flowers (~50,000 xp/h, nothing used up)"]
    assert ctx._cheapest_to_gather([unknown], 100_000, {}, None) is None
    # Past the guide's upper level for it the method still works: it stays in the comparison, and the step says so.
    late = ctx._cheapest_to_gather([unknown], 100_000, {}, None, [dict(free, level_max=40)])
    assert late.rate == 50_000 and "ASSUMED still usable" in late.method


def test_the_nameless_quest_is_no_requirement():
    """The game's quest list has an entry with no name. An empty title is found in every requirement text, so an
    account that hadn't "done" it lost every method with a requirement."""
    from rune_advisor import requirements

    req = requirements.parse("Access to the Abyss; 88 Slayer", {"", "Lost City"})
    assert req.quests == [] and req.skills == {"Slayer": 88}
    assert requirements.parse("Lost City; 88 Slayer", {"", "Lost City"}).quests == ["Lost City"]


def test_a_style_with_no_weapon_is_rated_for_a_typical_one():
    """A guide's combat spot is re-rated for the player's gear; with no weapon of the style in the bank that was
    bare hands (5,000 xp an hour). The plan takes getting a weapon as read: a typical one of the player's level."""
    from rune_advisor.mechanics import combat

    p = _player(60, Ranged=60, Magic=60, Necromancy=60)
    p.skills.update({s: Skill(s, 60, xp_at(s, 60)) for s in ("Ranged", "Magic", "Necromancy")})
    rows = [r for r in combat.method_rows(p) if r["skill"] == "Ranged"]
    assert rows and all("ASSUMED" in r["assumptions"][0] for r in rows)
    assert min(r["xp_per_hour"] for r in rows) > 50_000
    chins = next(r for r in json.loads(datapkg.path("wiki_rates.json").read_text()) if r["method"] == "Abyss (red chinchompa)")
    assert chins["consumes"] == {"Red chinchompa": 1500}  # thrown ammunition is used up


def test_first_weapons_capes_and_quest_monsters():
    """Seen on a level 60 account with melee gear only: a dozen "+1,133% ranged damage" offers minutes apart, the
    Ranged master cape from its shop, Tokkul from a quest's boss, an enhanced ancient staff with no Elite Desert set."""
    from rune_advisor import drops
    from rune_advisor.gear import _item, cape_level
    from rune_advisor.recommend import gathering
    from rune_advisor.recommend.base import Candidate
    from rune_advisor.recommend.catalogue import FACILITY_ACHIEVEMENTS
    from rune_advisor.recommend.tracks.gear import gain_words, undominated

    p = _player(60)
    assert gain_words(p, 11.3, "ranged", names=["Magic shortbow"]) == "your first ranged weapon"
    assert gain_words(p, 0.13, "ranged", names=["Spined body"]) == "+13% ranged damage"
    assert cape_level("Ranged master cape") == {"Ranged": 120} and cape_level("Runecrafting cape (t)") == {"Runecraft": 99}
    assert cape_level("Obsidian cape") == {} and _item("Ranged master cape").reqs == {"Ranged": 120}
    assert drops.cannot_farm("TokTz-Ket-Dill (monster)") and not drops.cannot_farm("TzHaar-Ket")
    assert gathering.shop_quest("Eblis") == "Desert Treasure" and gathering.shop_quest("Oneiromancer") == "Lunar Diplomacy"
    assert FACILITY_ACHIEVEMENTS["Clay golem"] == "Desert Set Tasks - Elite"

    def offer(title, gain, hours, uncertain=False):
        return Candidate(track="gear", title=title, value=gain, unit="% gain", cost_hours=hours, uncertain=uncertain)

    knives = offer("Farm Throwing muspah for Dragon knife (your first ranged weapon)", 1749, 0.05, True)
    darts = offer("Farm Iron dragon for Rune dart (your first ranged weapon)", 1224, 0.02, True)
    rings = offer("craft Toktz-xil-ul (your first ranged weapon)", 1133, 0.0)
    kept = undominated([knives, darts, rings])
    assert knives in kept and darts not in kept  # minutes apart: the bigger gain
    assert rings in kept  # a guessed cost doesn't beat a modelled one on a tolerance
