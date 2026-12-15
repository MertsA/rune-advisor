"""Livid Farm (mechanics/livid_farm.py): the round model, produce points as a currency, the spells as unlocks."""

from __future__ import annotations

import pytest

from rune_advisor import currencies, unlocks
from rune_advisor.cost import CostModel
from rune_advisor.mechanics import livid_farm, magic
from rune_advisor.models import PlayerState, Quest, QuestStatus, Skill
from rune_advisor.recommend.base import Context
from rune_advisor.xp import xp_at


def _player(magic_level: int = 99, spells: int | None = None, quest_done: bool = True) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    levels = {**livid_farm.ENTRY_LEVELS, "Magic": magic_level}
    p.skills = {s: Skill(s, lvl, xp_at(s, lvl)) for s, lvl in levels.items()}
    p.quests = {livid_farm.QUEST: Quest(title=livid_farm.QUEST, quest_points=2,
                                        status=QuestStatus.COMPLETED if quest_done else QuestStatus.NOT_STARTED)}
    if spells is not None:
        p.vars = {livid_farm.SPELLS_VAR: spells}
    return p


def test_a_full_cycle_matches_the_wikis_totals():
    # The wiki: 1,580 points a cycle (18,960 an hour) with every task done at 91+ Magic, and 88 astral and 40 nature
    # runes a cycle (its 83-cycle rune totals for every spell).
    c = livid_farm.cycle(91)
    assert c.points == 1580
    assert c.runes == {"Astral rune": 88, "Nature rune": 40}
    assert livid_farm.per_hour(91).points == pytest.approx(18_960)
    assert c.xp == pytest.approx({"Magic": 5155.5, "Farming": 4131, "Construction": 819, "Crafting": 1620,
                                  "Agility": 763.5})


def test_below_a_tasks_magic_level_it_pays_half_points_and_no_magic_xp():
    c = livid_farm.cycle(70)  # only curing (66) is at full pay
    assert c.points == 15 * 20 + 15 * 10 + 10 * 10 + 4 * 60 + 3 * 50
    assert c.xp["Magic"] == 15 * 90
    assert c.xp["Farming"] == livid_farm.cycle(99).xp["Farming"]  # other xp in full
    assert c.runes == livid_farm.cycle(99).runes  # runes are still used
    assert len(c.half_point_tasks) == 4


def test_produce_points_are_earned_with_the_farms_xp_and_runes():
    ctx = Context(player=_player(94), cost=CostModel.default(use_wiki=False))
    hours, how, xp, calendar = currencies.earning(ctx, "Produce points")
    assert hours == pytest.approx(1 / 18_960)
    assert "ASSUMED" in how and calendar == 0
    assert xp["Magic"] == pytest.approx(5155.5 / 1580)
    inputs = currencies.earning_inputs(ctx, "produce points")
    assert inputs["materials"]["Astral rune"] == pytest.approx(88 / 1580)
    assert inputs["quests"] == [livid_farm.QUEST]
    assert "export doesn't say" in inputs["flag"]
    ctx = Context(player=_player(94, spells=11), cost=CostModel.default(use_wiki=False))
    assert currencies.earning_inputs(ctx, "Produce points")["flag"] is None  # wishes open after every spell


def test_spells_are_unlocks_in_order_had_from_the_exported_count():
    keys = [u.key for u in unlocks.UNLOCKS if u.var and u.var[0] == livid_farm.SPELLS_VAR]
    assert len(keys) == len(livid_farm.SPELLS) == 11
    first, sixth = unlocks.BY_KEY[keys[0]], unlocks.BY_KEY[keys[5]]
    assert first.buy == (10_000, "Produce points") and first.threshold and first.after is None
    assert sixth.buy == (15_000, "Produce points") and sixth.after == keys[4]  # the step from 60,000 to 75,000
    assert unlocks.BY_KEY[keys[-1]].levels["Magic"] == 99
    p = _player(spells=5)
    assert [unlocks.has(p, unlocks.BY_KEY[k]) for k in keys[4:6]] == [True, False]
    assert [u.key for u in unlocks.open_unlocks(p) if u.key in keys] == [keys[5]]  # only the next one
    assert unlocks.has(_player(), first) is None  # an export without the count can't say
    assert unlocks.has(unlocks.grant(p, sixth), sixth)


def test_the_magic_sim_casts_only_livid_spells_bought_and_lunar_spells_need_the_quest():
    names = lambda p: {s["name"] for s in magic.spells(p, 99)}  # noqa: E731
    assert "Trollheim Farm Teleport" not in names(_player(spells=5))
    assert "Trollheim Farm Teleport" in names(_player(spells=9))
    lunar = [r for r in magic.method_rows(_player(spells=11)) if r["activity"] == "Moonclan Teleport"]
    assert all(r["requirements"] == "Lunar Diplomacy" for r in lunar)


def test_training_rows_for_magic_and_farming_use_up_runes():
    rows = livid_farm.method_rows(_player(94))
    by_skill = {}
    for r in rows:
        by_skill.setdefault(r["skill"], []).append(r)
    assert [r["level_min"] for r in by_skill["Magic"]] == [70, 80, 83, 86, 91]
    assert by_skill["Magic"][-1]["xp_per_hour"] == pytest.approx(5155.5 * 12)
    farming = by_skill["Farming"][0]
    assert farming["xp_per_hour"] == pytest.approx(4131 * 12)
    assert farming["side_xp"]["Magic"] == pytest.approx(5155.5 * 12)
    assert farming["consumes"] == {"Astral rune": 88 * 12, "Nature rune": 40 * 12}
    assert "Lunar Diplomacy" in farming["requirements"]


def test_a_gathered_produce_points_source_uses_held_runes_first():
    def plan(held: int):
        p = _player(94, spells=11)
        p.inventories = {"BANK": {"Astral rune": held, "Nature rune": held}}
        ctx = Context(player=p, cost=CostModel.default(use_wiki=False))
        return ctx.gatherer.plan({"Produce points": 1580})

    covered, bare = plan(10_000), plan(0)
    assert covered.hours == pytest.approx(1 / 12)  # one cycle, its 88 astral and 40 nature runes held
    assert any("88 Astral rune" in s and "held" in s for s in covered.steps)
    assert bare.hours > covered.hours  # the runes gathered as well
