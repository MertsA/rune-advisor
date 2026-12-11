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


def test_herb_seeds_from_kills_and_seeds_planted():
    per = herb_runs.seeds_per_kill("Dark beast")
    assert per["Fellstalk seed"] == pytest.approx(0.0469 * 3, rel=0.01)
    assert "Bloodweed seed" not in herb_runs.seeds_per_kill("Abyssal demon")   # the Wilderness patch only
    assert herb_runs.seeds_from_kills({"Dark beast": 100})["Fellstalk seed"] == pytest.approx(100 * per["Fellstalk seed"])
    p = _player(Farming=99)
    p.vars = {gk.TIER_VAR: 1}                       # two seeds a patch
    used = {"Herb patch of Torstol seed (2 a patch)": 5, f"Herb patch of {herb_runs.RECEIVED} (2 a patch)": 9, "lamp": 1}
    assert herb_runs.seeds_planted(p, used) == {"Torstol seed": 10}


def test_a_joint_farming_goal_plants_the_seeds_other_goals_drop(monkeypatch):
    from rune_advisor.cost import CostModel
    from rune_advisor.recommend.base import Context
    from rune_advisor.recommend.joint import joint_plan

    p = _player(Farming=90, Slayer=90)
    ctx = Context(player=p, cost=CostModel.default())
    ctx.resources = ResourcePool([])
    monkeypatch.setattr(Context, "seed_drops", lambda self, skill, hours:
                        {"Torstol seed": 4.0 * hours} if skill == "Slayer" else {})
    jp = joint_plan(ctx, [("Farming", 95), ("Slayer", 95)])
    farming = next(st for st in jp.steps if st.skill == "Farming")
    slayer = next(st for st in jp.steps if st.skill == "Slayer")
    assert farming.plan.steps[0].startswith("herb seeds from the other goals' kills")
    assert any(n.startswith("Herb patch of Torstol seed") for n in farming.plan.resources_used)
    assert farming.plan.hours < farming.hours_alone
    # What the patches planted leaves the bank; the rest stays for later goals.
    planted = sum(n for k, n in farming.plan.resources_used.items() if k.startswith("Herb patch of Torstol"))
    dropped = int(4.0 * slayer.plan.grind_hours) if jp.steps[0] is slayer else int(4.0 * slayer.hours_alone)
    assert jp.player.bank.get("Torstol seed", 0) <= dropped - planted
    # The favour the patches earned, less the Plant Power tiers bought with it, is banked for later goals.
    earned = herb_runs.favour(p, farming.plan.resources_used)
    spent = sum(gk.PLANT_POWER[t - 1][0] for t in herb_runs.tiers_bought(p, farming.plan.resources_used))
    assert earned > 0 and jp.player.vars[gk.BALANCE_VAR] == min(gk.CAP, int(earned - spent))
    # And the herbs they yield.
    herbs = herb_runs.herbs_harvested(p, farming.plan.resources_used)
    assert herbs["Grimy torstol"] > planted and jp.player.bank.get("Grimy torstol", 0) >= int(herbs["Grimy torstol"])


def test_herb_runs_go_on_over_the_other_goals_days():
    """Context.herb_days (a joint plan's other goals, in days) widens only the herb patches' window: a player with
    more seeds than the Farming plan's own days can plant gets a shorter plan with the extra days."""
    from rune_advisor.cost import CostModel
    from rune_advisor.recommend.base import Context
    p = _player(Farming=90)
    p.inventories["BANK"] = {"Torstol seed": 5_000}
    ctx = Context(player=p, cost=CostModel.default())
    ctx.resources = ResourcePool(herb_runs.resources(p))
    own = ctx.level_plan("Farming", 95)
    wide = Context(player=p, cost=ctx.cost, resources=ctx.resources, herb_days=20.0).level_plan("Farming", 95)
    seeds = lambda plan: sum(herb_runs.seeds_planted(p, plan.resources_used).values())
    assert seeds(wide) > seeds(own) and wide.hours < own.hours - 1


def test_plant_power_tiers_bought_with_the_runs_favour():
    p = _player(Farming=99)
    p.vars = {gk.TIER_VAR: 1, gk.BALANCE_VAR: 200}     # two seeds a patch; 200 favour held
    # Torstol: 45 favour a seed, 90 a patch at tier 1. Tier 2 (1,200) after 12 patches (200 + 1,080 >= 1,200).
    assert herb_runs.tranches(p, {"Torstol seed": 200}) == {("Torstol seed", 1): 100}   # no climb by default
    parts = herb_runs.tranches(p, {"Torstol seed": 200}, max_tier=3)
    assert parts[("Torstol seed", 1)] == 12
    # Tier 2 (4 a patch, 180 favour): 80 left + 180 x 42 >= 7,500 after 42 patches; then tier 3 (7 a patch).
    assert parts[("Torstol seed", 2)] == 42
    assert parts[("Torstol seed", 3)] == (200 - 12 * 2 - 42 * 4) // 7
    assert herb_runs.tranches(p, {"Torstol seed": 200}, max_tier=1) == {("Torstol seed", 1): 100}
    # Tier 4 (25,000 more) is out of reach of 200 seeds: the climb stops at the tier the seeds pay for.
    assert herb_runs.tranches(p, {"Torstol seed": 200}, max_tier=4) == parts
    p.inventories["BANK"] = {"Torstol seed": 200}
    rs = {r.name: r for r in herb_runs.resources(p, max_tier=3)}
    assert rs["Herb patch of Torstol seed (4 a patch)"].min_level == 85     # the seed's level beats tier 2's 70
    assert rs["Herb patch of Torstol seed (4 a patch)"].forced and not rs["Herb patch of Torstol seed (7 a patch)"].forced
    # Climbing spends the seeds worth least at the top tier for their favour; torstol is kept for the top.
    mixed = herb_runs.tranches(p, {"Torstol seed": 200, "Guam seed": 2000}, max_tier=3)
    assert ("Torstol seed", 1) not in mixed and mixed[("Torstol seed", 3)] == 200 // 7
    p.skills["Farming"] = Skill("Farming", 99, xp_at("Farming", 99))
    # A plan's patches pay for a tier only with what was planted below it.
    full = {"Herb patch of Torstol seed (2 a patch)": 12, "Herb patch of Torstol seed (4 a patch)": 42,
            "Herb patch of Torstol seed (7 a patch)": 1}
    assert herb_runs.tier_reached(p, full) == 3 and herb_runs.tiers_bought(p, full) == [2, 3]
    short = dict(full, **{"Herb patch of Torstol seed (2 a patch)": 5})
    assert herb_runs.tier_reached(p, short) == 1
    assert herb_runs.favour(p, full) == (12 * 2 + 42 * 4 + 7) * 45


def test_uncharted_isles_nodes_are_a_days_worth_sharing_the_islands_three():
    from rune_advisor import sim, uncharted_isles

    p = _player(Woodcutting=99, Mining=99)
    nodes = {r.name: r for r in uncharted_isles.resources(p)}
    bamboo = nodes["Uncharted Isles: Golden Bamboo (a node's day)"]
    rate = next(x for x in sim.woodcutting_rates(p) if x.activity == "Golden Bamboo (tree)")
    assert bamboo.xp_fixed == pytest.approx(100 * rate.xp_per_item) and bamboo.skills == {"Woodcutting"}
    assert bamboo.day_cap == (uncharted_isles.GROUP, 3) and bamboo.per_day == 3 and bamboo.trained
    # Four days: twelve node-days at most, whatever the skill.
    sized = for_window(ResourcePool(list(nodes.values())), 4).resources
    assert sum(r.units for r in sized) == 12
    assert not uncharted_isles.resources(_player(Woodcutting=50, Mining=50))
    # Wobbegongs: 100 a spot a day, so a node's day and never a training row.
    fisher = _player(Fishing=99)
    wob = {r.name: r for r in uncharted_isles.resources(fisher)}["Uncharted Isles: Wobbegong (a node's day)"]
    assert wob.xp_fixed == pytest.approx(100 * 682.5, rel=0.1) and wob.skills == {"Fishing"} and wob.min_level == 96
    from rune_advisor.cost import limited_activity
    assert limited_activity({"skill": "Fishing", "method": "Wobbegong (wobbegong, simulated)", "activity": "Wobbegong"})
    free = _player(Woodcutting=99)
    free.members = False
    assert not uncharted_isles.resources(free)
