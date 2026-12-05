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
