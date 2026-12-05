"""Guide rows have no upper level, the guide's setup has its prayer, potion and relics, and boss kill rates are held
to the player's own best kill (the user, 2026-12-05: a method suggested for levels 80-90 is no worse at 91; a guide
probably assumes potions, prayers and relics; the game's personal best kill times bound what a player can do)."""

from __future__ import annotations

import pytest

from rune_advisor import boss_bests, cost, drops
from rune_advisor.cost import CostModel, method_key, open_ended, wiki_rate_bands
from rune_advisor.mechanics import combat, rotation
from rune_advisor.models import PlayerState, Skill
from rune_advisor.xp import xp_at


def _row(method: str, lo: int, hi: int | None, rate: float, skill: str = "Agility", **more) -> dict:
    return {"skill": skill, "method": method, "level_min": lo, "level_max": hi, "xp_per_hour_low": rate,
            "xp_per_hour_high": None, **more}


def test_only_a_methods_own_next_row_ends_it():
    rows = open_ended([_row("Course A", 1, 25, 10_000), _row("Course B", 25, 30, 20_000),
                       _row("Rock", 60, 64, 30_000), _row("Rock", 65, 69, 33_000), _row("Rock", 70, 74, 36_000),
                       _row("Making extracts (90-101)", 90, 101, 355_000), _row("Making extracts (102-111)", 102, 111, 297_000),
                       _row("Shafts (level 100-102)", 100, None, 54_000), _row("Shafts (level 103+)", 103, None, 108_000),
                       _row("Runespan (islands 16-23)", 50, 66, 40_000), _row("Runespan (islands 25-32)", 90, 94, 93_000)])
    tops = {(r["method"], r["level_min"]): r["level_max"] for r in rows}
    # A guide's "levels 1-25" ends nothing: another course starting there is another method.
    assert tops[("Course A", 1)] is None and tops[("Course B", 25)] is None
    # A sim's bands are one method rated level by level: each gives way to the next, the last is open.
    assert (tops[("Rock", 60)], tops[("Rock", 65)], tops[("Rock", 70)]) == (64, 69, None)
    # The guide's own later figure for the same method takes over, when the name only differs by its level range.
    assert tops[("Making extracts (90-101)", 90)] == 101 and tops[("Making extracts (102-111)", 102)] is None
    assert tops[("Shafts (level 100-102)", 100)] == 102
    assert method_key(_row("Runespan (islands 16-23)", 50, 66, 1)) != method_key(_row("Runespan (islands 25-32)", 90, 94, 1))
    assert tops[("Runespan (islands 16-23)", 50)] is None


def test_an_outgrown_method_still_sets_the_rate_where_nothing_beats_it():
    rows = open_ended([_row("Early", 1, 30, 50_000), _row("Middle", 30, 60, 120_000), _row("Slow late one", 60, None, 90_000),
                       _row("Other", 1, None, 10_000)])
    bands = dict((lvl, (rate, method)) for lvl, rate, method in wiki_rate_bands(rows)["Agility"])
    assert bands[30] == (120_000, "Middle")
    assert bands[60] == (120_000, "Middle")  # the guide moved on at 60; the method did not get worse
    model = CostModel.default(use_wiki=False)
    model.wiki_rows["Agility"], model.rate_source["Agility"] = rows, "wiki"
    assert [r["method"] for r in model.available_methods("Agility", 99)] == ["Middle", "Slow late one", "Early", "Other"]


def test_a_best_case_figure_is_weighed_against_the_fastest_three():
    # Every method that ever started is still on offer: the median that tempers a guide's "up to" is over the three
    # fastest, not over rows outgrown long ago.
    rows = open_ended([_row(f"old {n}", 1 + n, None, 10_000 + n) for n in range(6)]
                      + [_row("Up to", 50, None, 700_000, figure="max"), _row("Solid", 60, None, 380_000),
                         _row("Decent", 60, None, 330_000)])
    bands = dict((lvl, (rate, method)) for lvl, rate, method in wiki_rate_bands(rows)["Agility"])
    assert bands[60][0] == 380_000 and "median of 3" in bands[60][1]
    assert bands[50][0] == 10_005  # with nothing near it, a lone "up to" is not believed either


def test_the_guides_setup_has_its_prayer_potion_and_relics():
    buff, relics = combat.guide_setup(99, "melee")
    assert "Malevolence" in buff.using and buff.damage == pytest.approx(1.12)
    assert any("overload" in u.lower() for u in buff.using) and buff.boost("Strength") >= 18
    assert any(r for r in relics) and all(rotation.VIGOUR not in r for r in relics)
    low, _ = combat.guide_setup(40, "melee")
    assert low.using[0] == "Ultimate Strength" and low.damage == pytest.approx(1.06)
    task, _ = combat.guide_setup(99, "melee", True)
    assert task.damage == pytest.approx(1.12 * 1.075) and task.accuracy == pytest.approx(1.125)
    m = combat.monster("Abyssal savage")
    plain = combat.reference_dps(99, 90, m, "melee")
    assert combat.reference_dps(99, 90, m, "melee", buff=buff, relics=relics) > 1.15 * plain
    # A stronger guide setup reads the same guide figure as a smaller crowd (or more overhead): the player's rate
    # against it falls.
    overhead, crowd = combat.anchor_from_guide("Abyssal savage", 2_000, 99, "melee")
    kill = m["life_points"] / plain
    assert overhead == 0 and 1 < crowd < kill / (3600 / 2_000)


def test_combat_rows_have_no_upper_level_and_are_the_sims_own_figure():
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, 99, xp_at(s, 99)) for s in ("Attack", "Strength", "Defence", "Hitpoints", "Ranged",
                                                        "Magic", "Necromancy", "Prayer", "Slayer")}
    p.inventories["BANK"] = {"Noxious scythe": 1}
    rows = combat.method_rows(p)
    fought = [r for r in rows if any("guide setup ASSUMED" in a for a in r["assumptions"])]  # a weapon of the style held
    assert fought and all(r["level_max"] is None for r in rows) and all("figure" not in r for r in fought)


def test_a_boss_rate_is_held_to_the_players_best_kill():
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    assert boss_bests.best_seconds(p, "General Graardor") is None  # an export without the field says nothing
    assert boss_bests.held(p, "General Graardor", 90.0) == (90.0, None)
    p.vars = {"BOSS_INSTANCE_SCORES_GRAARDOR": 100, "BOSS_INSTANCE_SCORES_KRIL": 0}
    assert boss_bests.best_seconds(p, "General Graardor") == pytest.approx(60.0)
    assert boss_bests.best_seconds(p, "K'ril Tsutsaroth") is None  # 0: never killed
    kph, why = boss_bests.held(p, "General Graardor", 90.0)
    assert kph == pytest.approx(60.0) and "held to your best kill, 60 s" in why
    assert boss_bests.held(p, "General Graardor", 40.0) == (40.0, None)  # slower than the record: untouched
    assert "1 bosses" in boss_bests.note(p)
    # The guide's rate and the sim's both go through it.
    p.skills = {s: Skill(s, 99, xp_at(s, 99)) for s in ("Attack", "Strength", "Defence", "Hitpoints", "Ranged",
                                                        "Magic", "Necromancy", "Prayer")}
    p.inventories["BANK"] = {"Noxious scythe": 1}
    free = drops.boss_kills_per_hour(PlayerState(name="PlayerTwo", members=True, skills=p.skills,
                                                 inventories=p.inventories), "General Graardor")
    p.vars = {"BOSS_INSTANCE_SCORES_GRAARDOR": int(3600 / (free.kills_per_hour / 2) / boss_bests.UNIT_SECONDS)}
    slow = drops.boss_kills_per_hour(p, "General Graardor")
    assert slow.kills_per_hour == pytest.approx(free.kills_per_hour / 2, rel=0.02) and "held to your best kill" in slow.guide


def test_every_best_time_field_read_is_exported():
    from pathlib import Path

    lua = (Path(__file__).resolve().parent.parent / "plugins/rune_advisor_export/lib/exported_vars.lua").read_text()
    for boss, field in boss_bests.FIELDS.items():
        assert f'"{boss_bests.PREFIX}{field}"' in lua, boss
