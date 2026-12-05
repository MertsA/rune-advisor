"""Recipes rated by the planner itself, with the guide's figure kept only as a check (the user, 2026-12-05: "Keep the
guide figures that we don't have a model for yet, start working on finding and fixing discrepancies"). Each test
here is a discrepancy the check found and the mechanic that settled it."""

from __future__ import annotations

import pytest

from rune_advisor.cost import open_ended
from rune_advisor.mechanics import processing, smithing
from rune_advisor.mechanics.processing import action_seconds, effective, off_guide, timed_row
from rune_advisor.models import PlayerState, Skill
from rune_advisor.recommend.catalogue import by_output, current
from rune_advisor.xp import xp_at


def _player(**levels: int) -> PlayerState:
    return PlayerState(name="PlayerOne", skills={s: Skill(s, lv, xp_at(s, lv)) for s, lv in levels.items()})


def _recipe(output: str, **want) -> dict:
    return next(r for r in by_output()[output] if all(r.get(k) == v for k, v in want.items()))


def test_a_burial_set_takes_half_its_last_upgrades_progress_and_pays_five_percent_more():
    # Burial armour page: a burial item needs half the progress of the item's last upgrade for the same xp; a set
    # is one operation with its pieces' progress and 5% more xp. The recipe data has no ticks: it was 2 ticks a set.
    p = _player(Smithing=99, Firemaking=99)
    upgrade, burial = smithing.step_ticks(p, "Elder rune platebody + 5"), smithing.step_ticks(p, "Elder rune burial platebody")
    assert 0.45 < burial / upgrade < 0.55
    pieces = ["full helm", "platebody", "platelegs", "gauntlets", "armoured boots"]
    whole = smithing.step_ticks(p, "Elder rune burial set")
    assert whole == pytest.approx(sum(smithing.step_ticks(p, f"Elder rune burial {x}") for x in pieces), rel=0.05)
    made = effective(p, _recipe("Elder rune burial set"))
    assert made["xp"] == pytest.approx(192_000 * 1.05)
    # ~1.3 million xp an hour for the burying alone, where the guide says 1.26 million.
    assert 1_100_000 < made["xp"] * 3600 / action_seconds(made, p) < 1_500_000


def test_a_forged_item_is_its_whole_chain_from_bars():
    p = _player(Smithing=99, Firemaking=99)
    chain = smithing.forged(p, "Elder rune platebody + 5")
    assert chain["materials"] == [["Elder rune bar", 160.0]] and chain["xp"] == pytest.approx(160_000)
    assert chain["ticks"] == sum(smithing.step_ticks(p, "Elder rune platebody" + (f" + {k}" if k else "")) for k in range(6))
    assert smithing.forged(p, "Elder rune platebody") is None and smithing.forged(p, "Elder rune burial set") is None


def test_savvy_runecrafting_and_the_trip_to_an_altar():
    assert [processing.savvy(lv) for lv in (24, 25, 60, 96, 105)] == [0, 0.75, 2.0, 2.75, 3.0]
    p = _player(Runecraft=96)
    air = _recipe("Air rune", materials=[["Pure essence", 1.0]])
    assert effective(p, air)["xp"] == pytest.approx(5 * 3.75)
    bone = next(r for r in by_output()["Bone rune"] if r["skill"] == "Runecraft" and processing.at_altar(r))
    assert effective(p, bone)["xp"] == pytest.approx(bone["xp"])  # not at the necromancy altars
    # "Air altar" is a trip from a bank like every rune altar (it had counted as standing at a bank chest).
    assert processing.place(air) == "remote"
    assert action_seconds(air, p) == pytest.approx((3 * 0.6 + 60) / 28)
    # A staff ascended at the Ourania altar is no essence crafted into runes: its own ticks.
    staff = by_output()["Eternal magic staff (ascended)"][0]
    assert not processing.at_altar(staff) and action_seconds(staff, p) > staff["ticks"] * 0.6 - 1e-9


def test_the_soul_altar_is_charged_four_essence_a_charge():
    p = _player(Runecraft=96)
    soul = effective(p, next(r for r in by_output()["Soul rune"] if r["skill"] == "Runecraft"))
    assert soul["materials"] == [["Pure essence", 4.0]] and soul["output_qty"] == pytest.approx(2.4)
    assert soul["xp"] == pytest.approx(230 * 3.75)
    assert action_seconds(soul, p) == pytest.approx(60 * 4 / 28)  # carrying is slower than the charger with no pouch
    p.inventories = {"BANK": {"Massive pouch": 1}}
    if "Massive pouch" in p.holdings:
        assert action_seconds(soul, p) == pytest.approx(6.0)  # 4 essence in 3.4 s of trips: the charger's 6 s a charge


def test_wine_ferments_by_itself():
    wine = next(r for r in by_output()["Jug of wine"] if r["skill"] == "Cooking")
    assert sorted(m for m, _ in wine["materials"]) == ["Grapes", "Jug of water"]
    assert wine["xp"] == pytest.approx(201) and wine["ticks"] == 1 and wine["waited"] == 26


def test_only_the_levels_current_version_of_a_recipe_applies():
    extracts = [r for r in by_output()["Primal extract"] if r["skill"] == "Herblore"]
    assert len(extracts) == 3
    assert [r["output_qty"] for r in current(extracts, _player(Herblore=95))] == [1]
    assert [r["output_qty"] for r in current(extracts, _player(Herblore=104))] == [2]
    assert [r["output_qty"] for r in current(extracts, _player(Herblore=115))] == [3]
    # Different materials are different recipes, whatever their levels.
    shafts = [r for r in by_output()["Shaft"] if r["skill"] == "Fletching"]
    assert len(current(shafts, _player(Fletching=99))) == len(shafts)


def test_ticks_a_page_leaves_out_are_those_of_recipes_made_the_same_way():
    corn = _recipe("Cooked sweetcorn")
    assert corn["ticks"] is None and processing.assumed_ticks(corn) == 4  # every food on a range that says, says 4
    assert not processing.timed(corn) and processing.timed(_recipe("Trout"))
    assert processing.place(_recipe("Plank", skill="Construction")) == "bank"  # the Fort's sawmill has a bank chest


def test_a_guides_recipe_method_is_rated_by_the_planner():
    p = _player(Fletching=99, Runecraft=50, Crafting=50)
    darts = {"skill": "Fletching", "method": "Dragon dart", "level_min": 95, "level_max": 99, "xp_per_hour_low": 1_500_000,
             "xp_per_hour_high": None, "figure": "typical", "recipe": {"output": "Dragon dart", "variants": [], "match": "high"}}
    [row] = open_ended([darts])
    own = timed_row(row, p)
    assert own["basis"] == "simulated" and own["guide_rate"] == 1_500_000 and "figure" not in own
    assert own["xp_per_hour_low"] == pytest.approx(own["guide_ratio"] * 1_500_000)
    assert 0.9 < own["guide_ratio"] < 1.2 and not off_guide(own)
    assert all(v["xp"] and v["materials"] for v in own["recipe"]["variants"])
    # Past the levels the guide's figure was for, a difference is no disagreement.
    far = {**own, "guide_ratio": 3.0}
    assert off_guide(far) and off_guide(far, 99) and not off_guide(far, 105)
    # A method that is more than its recipe keeps the guide's figure: siphoning a Runespan node isn't an altar trip.
    node = {**darts, "skill": "Runecrafting", "method": "Runespan node: vine", "recipe": {"output": "Nature rune", "variants": [], "match": "low"}}
    assert timed_row(node, p) is None
    assert timed_row({**darts, "method": "Crafteneering (protoleather bodies)", "skill": "Crafting",
                      "recipe": {"output": "Protoleather body", "variants": [], "match": "high"}}, p) is None
    assert timed_row({**darts, "basis": "simulated"}, p) is None and timed_row({**darts, "recipe": None}, p) is None


# No recipe's rate is clamped to the skill's (the user, 2026-12-04: "Rather than capping... uncap it and flag those
# cases"). What the clamp had been hiding, and what a plan now says about the rates it leans on.

def test_a_recipes_rate_is_its_own_and_the_plan_says_which_to_check():
    from rune_advisor.recommend.catalogue import bank_mix

    p = _player(Archaeology=99)
    artefact = next(r for r in by_output()["Ork cleaver sword"] if r["skill"] == "Archaeology")
    p.inventories = {"BANK": {name: int(qty) * 3 for name, qty in artefact["materials"]}}
    mix = bank_mix(p, "Archaeology", xp_at("Archaeology", 99), 20_000, lambda lvl: 300_000)
    made = next(run for run in mix.runs if run[0] == "Ork cleaver sword")
    own_rate = effective(p, artefact)["xp"] * 3600 / action_seconds(effective(p, artefact), p)
    assert own_rate > 2 * 300_000  # a restoration is seconds of work for thousands of xp: its supplies limit it
    assert mix.hours == pytest.approx(mix.xp / own_rate, rel=0.3)  # not the hours 300,000 an hour would take
    said = processing.doubts(mix.leaned_on, p)
    assert len(said) == 1 and said[0].startswith("UNCHECKED recipe rates") and "Ork cleaver sword x" in said[0]
    # Ticks a page leaves out (or gives as 0) are said too; a recipe within reach of the skill's rate is not named.
    sweetcorn = _recipe("Cooked sweetcorn")
    assert processing.doubts([(sweetcorn, 100_000, 300_000)], p)[0].startswith("ASSUMED ticks")
    assert not processing.timed({**sweetcorn, "ticks": 0.0}, p)
    assert processing.doubts([(_recipe("Elder rune bar"), 100_000, 300_000)], p) == []


def test_building_a_facility_is_done_once():
    from rune_advisor.recommend.catalogue import catalogue, one_time_build

    # A Dream of Iaia station: 50,000 of four base camp resources for 15,000 xp, once.
    station = {"skill": "Crafting", "output": "Tannery", "facility": "Tannery", "materials": [["Wood", 50000.0]], "other_skills": []}
    assert one_time_build(station) and one_time_build({**station, "output": "Fletcher's hut", "facility": "Fletcher&#39;s hut"})
    assert one_time_build({**station, "skill": "Herblore", "output": "Apothecary", "facility": "Apothecary (scenery)"})
    # A quest's pig machine pays Crafting and Summoning too, and is listed under each.
    assert one_time_build({"skill": "Crafting", "output": "Pack pig machine", "facility": "", "materials": [],
                           "other_skills": [["Summoning", 44], ["Construction", 44]]})
    outputs = {r["output"] for r in catalogue()}
    assert not outputs & {"Tannery", "Apothecary", "Fletcher's hut", "Pack pig machine"}
    assert "Mahogany table" in outputs or "Mahogany plank" in outputs  # ordinary recipes stay


def test_a_lunar_cast_needs_the_book_and_is_compared_with_the_guides_cast():
    from rune_advisor.models import Quest, QuestStatus
    from rune_advisor.recommend.catalogue import _usable

    cast = _recipe("Harralander tar", output_qty=405.0)
    by_hand = _recipe("Harralander tar", output_qty=15.0)
    assert "Lunar Diplomacy" in cast["quests"] and "Lunar Diplomacy" not in by_hand["quests"]
    p = _player(Herblore=90, Magic=90)
    p.quests = {"Lunar Diplomacy": Quest("Lunar Diplomacy", QuestStatus.NOT_STARTED, 2)}
    assert not _usable(cast, p) and _usable(by_hand, p)
    # The guide rates the pestle and the spell apart (140,000 and "roughly 3.9 million" an hour): so does the check.
    guide = {"skill": "Herblore", "method": "Harralander tar (swamp tar and clean harralander)", "level_min": 44,
             "level_max": None, "xp_per_hour_low": 140_000, "xp_per_hour_high": None, "figure": "typical",
             "recipe": {"output": "Harralander tar", "match": "high", "variants": []}}
    done = _player(Herblore=90, Magic=90)
    assert 0.8 < timed_row(guide, done)["guide_ratio"] < 1.25
    spell = timed_row({**guide, "method": "Harralander tar by Telekinetic Grind (a backpack a cast)",
                       "xp_per_hour_low": 3_900_000}, done)
    assert spell["xp_per_hour_low"] > 1_500_000 and spell["recipe"]["variants"][0]["output_qty"] == 405.0


def test_adorning_a_set_is_assumed_to_go_as_burial_does():
    # Tailoring page: adorning is "similar to creating burial equipment"; its time is on no page ("Varies").
    adorned = _recipe("Apex hide armour (adorned)")
    assert processing.assumed_ticks(adorned) == pytest.approx((384 + 960 + 192 + 576 + 192) / 2)
    assert not processing.timed(adorned, _player(Crafting=100))
    assert effective(_player(Crafting=100), adorned)["xp"] == pytest.approx(304_128)
    assert effective(_player(Crafting=106), adorned)["xp"] == pytest.approx(304_128 * 1.05)
    assert effective(_player(Crafting=110), adorned)["xp"] == pytest.approx(304_128 * 1.10)
    rate = 304_128 * 3600 / action_seconds(adorned, _player(Crafting=100))
    assert 1_300_000 < rate < 1_700_000  # the + 5 steps before it pay 1.32 million an hour


def test_the_forging_model_covers_items_its_own_lists_lack():
    # The forging data lists a metal's armour and a few others; the catalogue's other anvil items (weapons) are
    # forged the same way from their bars. They had 2 assumed ticks, hidden by the clamp.
    p = _player(Smithing=100, Firemaking=99)
    assert smithing.step_ticks(p, "Primal warhammer") == smithing.step_ticks(p, "Primal full helm")  # both 2 bars
    plus5, burial = smithing.step_ticks(p, "Primal warhammer + 5"), smithing.step_ticks(p, "Primal burial warhammer")
    assert 0.45 < burial / plus5 < 0.55
    assert smithing.step_ticks(p, "Primal off hand burial warhammer") == burial  # the name the catalogue gives it
    # A page with no facility: still forged.
    off_hand = _recipe("Adamant off hand warhammer")
    assert not off_hand["facility"] and processing.timed(off_hand, p)
    assert action_seconds(off_hand, p) == pytest.approx(action_seconds(_recipe("Adamant warhammer"), p))
