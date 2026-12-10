"""Recurring xp resources (the user, 2026-12-09): herb runs on seeds held, and D&Ds by their reset, counted over the
real days a level plan lasts."""

from __future__ import annotations

import pytest

from rune_advisor import dnd, herb_runs
from rune_advisor import garden_of_kharid as gk
from rune_advisor.models import PlayerState, Skill
from rune_advisor.resources import Resource, ResourcePool, for_window, recurring
from rune_advisor.xp import xp_at


def _player(**levels: int) -> PlayerState:
    return PlayerState(name="PlayerOne", members=True, ironman=True,
                       skills={s: Skill(s, lv, xp_at(s, lv)) for s, lv in levels.items()})


def test_a_window_adds_units_by_the_day_and_holds_a_group_to_its_daily_cap():
    weekly = Resource("weekly", xp_fixed=1000, hours_per_unit=0.1, per_day=1 / 7)
    good = Resource("good seed", xp_fixed=500, units=100, hours_per_unit=0.01, day_cap=("patches", 10))
    poor = Resource("poor seed", xp_fixed=100, units=100, hours_per_unit=0.01, day_cap=("patches", 10))
    lamp = Resource("lamp", xp_fixed=50, units=3)
    pool = ResourcePool([lamp, poor, good, weekly])
    assert recurring(pool) and not recurring(ResourcePool([lamp]))
    sized = {r.name: r.units for r in for_window(pool, 14).resources}
    # Two weeks: two resets; 140 patches shared, the better seed first; stock resources untouched.
    assert sized == {"lamp": 3, "poor seed": 40, "good seed": 100, "weekly": 2}
    assert {r.name: r.units for r in for_window(pool, 3).resources} == {"lamp": 3, "poor seed": 0, "good seed": 30,
                                                                      "weekly": 0}


def test_herb_patches_from_held_seeds_at_the_plant_power_tier(monkeypatch):
    from rune_advisor.recommend import gathering

    monkeypatch.setattr(gathering, "PLAY_HOURS_PER_DAY", 4.0)
    p = _player(Farming=99)
    p.inventories["BANK"] = {"Torstol seed": 25, "Guam seed": 1, "Bloodweed seed": 30}
    p.vars = {gk.TIER_VAR: 2}                       # four seeds a patch
    rs = herb_runs.resources(p)
    # Guam: fewer than a patch's seeds. Bloodweed only grows in the Wilderness patch.
    assert [r.name for r in rs] == ["Herb patch of Torstol seed (4 a patch)"]
    torstol = rs[0]
    assert torstol.units == 6 and torstol.min_level == 85 and torstol.trained
    # 9 patches a run: one run after time away plus 4 h / 80 min.
    assert torstol.day_cap[0] == herb_runs.GROUP and torstol.day_cap[1] == pytest.approx(9 * (1 + 4 * 60 / 80))
    assert torstol.hours_per_unit == pytest.approx(8 / 60 / 9)
    rec = next(r for r in gathering.seeds() if r["seed"] == "Torstol seed")
    assert torstol.xp_per_unit(99) == pytest.approx(gk.patch_xp(p, rec, 4, level=99))
    assert herb_runs.favour(p, {torstol.name: 6}) == 6 * 4 * 45
    # Speedy Growth: a run every hour of play.
    p.vars[gk.SHOP["Speedy Growth"][2]] = 1
    assert herb_runs.runs_per_day(p) == pytest.approx(5)
    # Seeds received a day: a recurring resource of the held mix.
    p.boosts = {herb_runs.SEEDS_PER_DAY: 20}
    received = [r for r in herb_runs.resources(p) if herb_runs.RECEIVED in r.name]
    assert received and received[0].per_day == pytest.approx(5) and received[0].units == 0
    p.members = False
    assert herb_runs.resources(p) == []


def test_dnds_come_in_by_their_reset():
    p = _player(Farming=60, Hunter=60, Herblore=60, Construction=60, Dungeoneering=60)
    rs = {r.name: r for r in dnd.resources(p)}
    wisps = rs["Wisps of the Grove (Farming xp)"]
    assert wisps.per_day == pytest.approx(1 / 7) and wisps.units == 0 and wisps.skills == {"Farming"}
    assert rs["Wisps of the Grove (Hunter xp)"].hours_per_unit == pytest.approx(10 / 60)
    # A choice reward's minutes are shared by its units.
    penguins = next(r for n, r in rs.items() if n.startswith("Penguin Hide and Seek"))
    assert penguins.skills is None and penguins.per_day == pytest.approx(dnd.PENGUIN_POINTS_PER_WEEK / 7)
    # Blocked (God Statues: Construction 75) and the D&Ds with no xp are left out.
    assert not any(n.startswith(("God Statues", "Familiarisation", "Memory of Nomad")) for n in rs)
    assert any(n.startswith("Sinkholes") for n in rs)
    p.group_ironman = True                          # Sinkholes needs other players: not for Group Ironmen
    assert not any(r.name.startswith("Sinkholes") for r in dnd.resources(p))


def test_a_level_plan_takes_recurring_xp_over_its_own_days():
    from rune_advisor.cost import CostModel
    from rune_advisor.recommend.base import Context
    from rune_advisor.recommend import gathering

    p = _player(Farming=90)
    ctx = Context(player=p, cost=CostModel.default())
    rate = ctx.cost.rate("Farming", 90)
    # A patch worth ten times the grind's hour in a minute: as many as the days allow, no more.
    patch = Resource("Herb patch of test seed", xp_fixed=rate / 6, units=10_000, hours_per_unit=1 / 60,
                     skills={"Farming"}, day_cap=("patches", 20), verified=True)
    ctx.resources = ResourcePool([patch])
    plan = ctx.level_plan("Farming", 95)
    used = plan.resources_used.get(patch.name, 0)
    days = plan.hours / gathering.PLAY_HOURS_PER_DAY
    assert 0 < used <= 20 * days + 21     # within a bisection step's day of the cap
    assert used >= 20 * days * 0.8
    alone = Context(player=p, cost=ctx.cost)
    alone.resources = ResourcePool([])
    assert plan.hours < alone.level_plan("Farming", 95).hours
