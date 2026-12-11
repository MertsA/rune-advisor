"""Agility, Prayer, Firemaking and Divination rated from their mechanics (the user, 2026-12-05: these "seem
straightforward enough to model"): the guide's figures are the check, not the source."""

from __future__ import annotations

import pytest

from rune_advisor.cost import CostModel, limited_activity, replaced_by_sims
from rune_advisor.mechanics import agility, divination, firemaking, prayer
from rune_advisor.mechanics.processing import timed_row
from rune_advisor.models import Achievement, PlayerState, Skill
from rune_advisor.xp import xp_at


def _player(**levels: int) -> PlayerState:
    return PlayerState(name="PlayerOne", skills={s: Skill(s, lv, xp_at(s, lv)) for s, lv in levels.items()})


def _course(name: str) -> dict:
    return next(c for c in agility.courses() if c["name"].startswith(name))


def test_a_course_is_its_lap_xp_over_its_lap_time():
    # Gnome Stronghold: 130 xp a lap, the page's 33.6 s lap: its own "around 13,928.5" an hour. Nothing fails there.
    rate, laps, how = agility.rate(_course("Gnome"), _player(Agility=1), 1)
    assert rate == pytest.approx(13_928.5, abs=1) and laps == pytest.approx(3600 / 33.6)
    # Hefin pays more every five levels from 77; it cannot be failed.
    hefin = _course("Hefin")
    assert [round(agility.lap(hefin, _player(Agility=lv), lv)[0]) for lv in (77, 81, 82, 96, 99)] == [1200, 1200, 1400, 1800, 2000]
    assert agility.rate(hefin, _player(Agility=77), 77)[0] == pytest.approx(1200 * 3600 / 42)


def test_failed_obstacles_cost_time_until_the_level_ends_them():
    assert agility.success(180, 260, 35) == pytest.approx(207 / 255) and agility.success(180, 260, 93) == 1.0
    barbarian = _course("Barbarian")
    early, _, how = agility.rate(barbarian, _player(Agility=35), 35)
    late, _, _ = agility.rate(barbarian, _player(Agility=93), 93)
    assert early < late == pytest.approx(42_000) and "failed obstacles" in " ".join(how)
    # Bandos's jump to the ourg statue is a coin toss at 60 and a failure restarts the lap.
    bandos = _course("Bandos")
    assert agility.rate(bandos, _player(Agility=60), 60)[0] < 0.8 * agility.rate(bandos, _player(Agility=99), 99)[0]
    # The Agility cape's perk: nothing is failed.
    caped = _player(Agility=60)
    caped.inventories = {"BANK": {"Agility cape": 1}}
    if "Agility cape" in caped.holdings:
        assert agility.rate(bandos, caped, 60)[0] == pytest.approx(585 * 3600 / 31.2)


def test_anachronias_whole_lap_and_what_the_player_brings_to_it():
    whole = _course("Anachronia Agility Course: the whole island")
    plain = _player(Agility=85)
    assert agility.rate(whole, plain, 85)[0] == pytest.approx(210_000)  # 28,000 a lap, 8 minutes
    fast = _player(Agility=85)
    fast.vars = {"ARCH_RELIC_SHADOWS_GRACE_UNLOCKED": 1, "DINO_BASE_CAMP_BUILDING_TIER_SPA": 3}
    rate, _, how = agility.rate(whole, fast, 85)
    assert rate == pytest.approx(28_000 * 1.10 * 3600 / 390) and "Spa" in " ".join(how)
    rows = agility.method_rows(_player(Agility=68))
    names = {r["method"] for r in rows if r["level_min"] <= 68}
    assert any("Het's Oasis" in n for n in names) and not any("section C" in n or "Hefin" in n for n in names)
    assert any("section C" in r["method"] and r["level_min"] == 70 for r in rows)  # opens inside the next band
    bandos = next(r for r in rows if "Bandos" in r["method"])
    assert bandos["side_xp"]["Ranged"] > 0 and "Chosen Commander" in bandos["requirements"]


def _bones(method: str, xp: float, **extra) -> dict:
    return {"skill": "Prayer", "method": method, "level_min": 1, "level_max": None, "xp_per_hour_low": 1_000_000,
            "xp_per_hour_high": None, "figure": "typical",
            "recipe": {"output": f"Frost dragon bones ({method})", "match": "hand",
                       "variants": [{"output_qty": 1, "xp": xp, "ticks": None, "materials": [["Frost dragon bones", 1]]}]}, **extra}


def test_bones_are_timed_a_backpack_at_a_time():
    p = _player(Prayer=70)
    buried = prayer.own(_bones("Burying Frost dragon bones", 180), p)
    assert buried["ticks"] == 1 and 3600 / buried["seconds"] == pytest.approx(28 * 3600 / (28 * 0.6 + 3))
    chapel = prayer.own(_bones("Offering Frost dragon bones at Fort Forinthry chapel (tier 3)", 540), p)
    assert chapel["ticks"] == prayer.OFFER_TICKS and "ASSUMED" in chapel["how"]
    assert 1_700 < 3600 / chapel["seconds"] < 2_000  # the guide: 1,800 an hour with the chapel's bank chest
    # The Chaos altar with no Wilderness task set: Simon outside the walls is the bank, and 150% of the bone's xp.
    plain = prayer.own(_bones("Offering Frost dragon bones at Chaos altar", 270), p)
    assert plain["xp"] == 270 and 1_250 < 3600 / plain["seconds"] < 1_450  # the Chaos Temple page: about 1,400
    done = _player(Prayer=70)
    done.achievements = {f"Wilderness Set Tasks - {t}": Achievement(name=f"Wilderness Set Tasks - {t}", completed=True, runescore=0)
                         for t in ("Easy", "Medium", "Hard")}
    hard = prayer.own(_bones("Offering Frost dragon bones at Chaos altar", 270), done)
    assert hard["xp"] == pytest.approx(540) and 3600 / hard["seconds"] > 1_800  # Harrison un-notes beside the altar
    assert prayer.own(_bones("Worshipping Ectofuntus with Frost dragon bones", 720), p) is None  # no model: guide's figure
    row = timed_row(_bones("Burying Frost dragon bones", 180, hand=True), p)
    assert row["basis"] == "simulated" and row["guide_rate"] is None  # a hand-written row has no guide figure
    assert row["xp_per_hour_low"] == pytest.approx(180 * 3600 / buried["seconds"])


def test_a_line_of_fires_uses_up_its_logs():
    p = _player(Firemaking=90)
    row = {"skill": "Firemaking", "method": "Line Firemaking: elder logs", "level_min": 90, "level_max": 100,
           "xp_per_hour_low": 521_160, "xp_per_hour_high": None, "figure": "typical", "bought_supplies": True}
    lit = firemaking.own(row, p)
    assert lit["ticks"] == 4 and lit["materials"] == [["Elder logs", 1.0]]
    own = timed_row(row, p)
    assert own["recipe"]["variants"][0]["materials"] == [["Elder logs", 1.0]]  # the guide's row used nothing up
    assert 1_200 < own["xp_per_hour_low"] / lit["xp"] < 1_350  # the guide assumes 1,200 logs an hour
    shards = firemaking.own({**row, "method": "Line Firemaking: sharp shell shards"}, p)
    assert shards["materials"] == [["Sharp shell shard", 1.0]] and 3600 / shards["seconds"] == pytest.approx(1200)
    assert firemaking.own({**row, "method": "Curly roots at Jadinko Lair (Superheat Form)"}, p) is None
    # Superheat Form burns what is cut: Firemaking there is the Woodcutting sim's roots an hour.
    roots = firemaking.method_rows(_player(Firemaking=90, Woodcutting=90))
    if roots:
        assert roots[0]["side_xp"]["Woodcutting"] > 0 and roots[0]["xp_per_hour"] > 100_000


def test_wisps_and_the_hall_of_memories():
    d = divination.data()
    incandescent = next(w for w in d["wisps"] if w["tier"] == "Incandescent")
    rate, how = divination.wisp_rate(incandescent, _player(Divination=99), 99)
    # 25% enriched, 3 energy a harvest against 6.25 a memory: 78 xp a memory; the guide's 82,000 with harvested energy.
    assert 78_000 < rate < 95_000 and "ASSUMED" in how[0]
    pale = next(w for w in d["wisps"] if w["tier"] == "Pale")
    assert divination.wisp_rate(pale, _player(Divination=1), 1)[0] < 8_000  # no enriched pale memories
    hall = d["hall_of_memories"]
    top = hall["memories"][-1]
    afk, how = divination.hall_rate(top, _player(Divination=99), "afk")
    two, _ = divination.hall_rate(top, _player(Divination=99), "2-tick")
    assert two == pytest.approx(afk * 1.5, rel=0.05) and "upper bound" in " ".join(how)
    assert afk < 2_000 * (24 + 0.038 * 3400)  # under the no-movement, no-hand-in ceiling


def test_the_colossi_cycle_and_divinations_rows():
    p = _player(Divination=99, Agility=99, Construction=99)
    fast, side, items, how = divination.colossi_rate(p, 99, "2-tick")
    slow, _, _, _ = divination.colossi_rate(p, 99, "afk")
    assert 650_000 < fast < 850_000 and slow < fast  # the guide: ~800,000 for active play at 99
    assert side["Agility"] > 0 and items["Remnant energy"] > 0
    walking = divination.colossi_rate(_player(Divination=99, Agility=50, Construction=1), 99, "2-tick")[0]
    assert walking < fast  # no shortcuts, no canoes
    rows = divination.method_rows(_player(Divination=92, Agility=80, Construction=80))
    names = {r["method"] for r in rows if r["level_min"] <= 92}
    assert any("Luminous wisps" in n for n in names) and not any("Incandescent" in n for n in names)
    assert any("energy springs" in n for n in names) and any("Colossi" in n for n in names)
    shards = next(r for r in rows if "Elidinis" in r["method"] and r["level_min"] == 92)
    assert shards["xp_per_hour"] == pytest.approx(8 * 10 * 1.5 * 92 * 24)
    # The guide's rows for these activities are replaced by the planner's own; the capped ones are no training.
    guide = [{"skill": "Divination", "method": "Hall of Memories: faded memories (AFK) at 90 Divination", "level_min": 90,
              "xp_per_hour_low": 85_000}, {"skill": "Divination", "method": "Luminous wisps (bought energy / without bought energy)",
                                           "level_min": 90, "xp_per_hour_low": 71_000}]
    from rune_advisor.cost import custom_row
    kept, replaced = replaced_by_sims(guide + [custom_row(r) for r in rows])
    assert {m for _, m, _ in replaced} == {g["method"] for g in guide}
    assert limited_activity({"skill": "Divination", "method": "Ancestral energy from dead moai (Uncharted Isles)"})
    assert limited_activity({"skill": "Divination", "method": "Senntisten crystals (transmuting empowered crystals)"})


def test_guthixian_caches_ride_on_wisps_and_name_the_outfit():
    """Every 800 memories open a cache (from 35): a twin of each wisp row plays it to 100 points; the Diviner's
    outfit is a 50% chance a cache at one missing item, the add-on among them."""
    p = _player(Divination=50)
    p.members = True
    rows = {r["method"]: r for r in divination.method_rows(p)}
    plain, cached = rows["Gleaming wisps (simulated)"], rows["Gleaming wisps with Guthixian Caches (simulated)"]
    assert cached["xp_per_hour"] > plain["xp_per_hour"] * 1.2
    assert any("Diviner's outfit" in a for a in cached["assumptions"])
    assert "Pale wisps with Guthixian Caches (simulated)" not in rows
    assert divination.cache_xp(35) == 4700 and divination.cache_xp(99) == 36700 and divination.cache_xp(120) == 36700
    # none owned: five pieces, and the add-on before the last of them 5 times in 6, at 50% a cache
    assert divination.outfit_caches(p) == pytest.approx((5 + 5 / 6) / 0.5)
    p.inventories = {"BANK": {n: 1 for n in ("Diviner's headwear", "Diviner's robe", "Diviner's legwear", "Diviner's handwear",
                                       "Diviner's footwear")}}
    assert divination.outfit_caches(p) == 0


def test_memorial_engrams_come_first_for_a_new_diviner():
    """The first engram (500 pale energy, Orla's 80 strands) is a lump worth tens of levels at level 1 (the floor
    is ASSUMED), so a new account's Divination plan starts with it and spends each later engram at its energy
    tier's level; the plan to 50 is a fraction of the one without."""
    from rune_advisor import memorial_to_guthix as m
    from rune_advisor.recommend.base import Context
    from rune_advisor.resources import ResourcePool, load_pool

    assert m.engram_xp(1) == pytest.approx(29_250) and m.engram_xp(99) == pytest.approx(68_769.1)
    assert m.prestige_xp(99) == pytest.approx(40_512)
    p = _player(Divination=1, Agility=30, Magic=30)
    p.members = True
    s = m.state(p)
    assert s.prestige == 0 and not s.handed_in and s.strands == m.TUTORIAL_STRANDS
    pool = load_pool(p)
    engrams = [r for r in pool.resources if r.name.startswith("Memorial to Guthix")]
    assert len(engrams) == 14 and all(r.skills == {"Divination"} for r in engrams)  # twelve, then the prestiges
    cost = CostModel.default(use_wiki=False)
    ctx = Context(player=p, cost=cost)
    ctx.resources = pool
    plan = ctx.level_plan("Divination", 50)
    assert plan.steps[0].startswith("use 1 x Memorial to Guthix: Naragi engram")
    assert any(st.startswith("at Divination ") for st in plan.steps)  # later engrams where their tier opens
    ctx.resources = ResourcePool([r for r in pool.resources if r not in engrams])
    assert plan.hours < ctx.level_plan("Divination", 50).hours / 2
    # an export with the round's echoes: those handed in are gone from the pool
    p.vars = {m.ECHO_VAR.format(1): 1, m.ECHO_VAR.format(2): 3, m.PRESTIGE_VAR: 0, m.STRANDS_VAR: 500}
    names = {r.name for r in m.resources(p)}
    assert "Memorial to Guthix: Naragi engram" not in names and "Memorial to Guthix: Elder Sword engram" not in names
    assert m.state(p).strands == 500
    # the achievement's tests when nothing is exported
    p.vars = {}
    p.achievements = {m.ACHIEVEMENT: Achievement(m.ACHIEVEMENT, 20, False, requirements=[
        {"description": "Naragi engram", "currentValue": 1, "totalValue": 1},
        {"description": "Druid engram", "currentValue": 0, "totalValue": 1}])}
    assert m.state(p).handed_in == {"Naragi engram"}
    assert not m.resources(PlayerState(name="PlayerTwo", members=False))


def test_a_resource_opening_at_a_higher_level_is_spent_there():
    """plan_level trains up to a resource's level floor and spends it there (an elite task set's lamps at 85)."""
    from rune_advisor.resources import Resource, ResourcePool, plan_level

    cost = CostModel.default(use_wiki=False)
    lamp = Resource(name="Elite lamp", xp_fixed=50_000, units=1, skills={"Mining"}, min_level=85, verified=True)
    start = xp_at("Mining", 80)
    plan = plan_level(cost, ResourcePool([lamp]), "Mining", start, 80, xp_at("Mining", 90))
    assert plan.resources_used == {"Elite lamp": 1} and plan.steps[0].startswith("at Mining 85: use 1 x Elite lamp")
    plain = plan_level(cost, ResourcePool([]), "Mining", start, 80, xp_at("Mining", 90))
    assert plan.grind_hours < plain.grind_hours
    # below the floor all the way: unused, and the plan is the plain one
    short = plan_level(cost, ResourcePool([lamp]), "Mining", start, 80, xp_at("Mining", 84))
    assert not short.resources_used and short.hours == pytest.approx(
        plan_level(cost, ResourcePool([]), "Mining", start, 80, xp_at("Mining", 84)).hours)


def test_engrams_are_travel_places():
    """The engrams' MultiLoc parents are places in the travel table: a route from anywhere by the player's
    teleports (Naragun is not reachable yet)."""
    from rune_advisor import travel

    if travel.table() is None:
        pytest.skip("no travel table in this data package")
    p = _player(Magic=50)
    p.members = True
    v = travel.visit("engram", p, "Druid engram")
    assert v is not None and v.place.name == "Druid engram" and 0 < v.seconds < 120
    assert travel.visit("engram", p, "Naragi engram") is None
    assert travel.teleport_seconds("Memory strand") is not None


def test_hall_of_memories_bots_and_their_effects():
    """The five named memory-storage bots are one-off xp resources at their memory's level; backup bots after them
    are a row from 95 (any near node will do, so less moving than one type); Sword of Edicts doubles faded fill and
    Seren adds strands to the engrams' price, both read from Data Recovery's tests."""
    from rune_advisor import hall_of_memories as h
    from rune_advisor import memorial_to_guthix as m

    p = _player(Divination=95)
    p.members = True
    bots = h.resources(p)
    assert [r.min_level for r in bots] == [70, 80, 85, 90, 95]
    assert bots[-1].xp_per_unit(95) == 50_000 and 0 < bots[0].train_hours <= bots[0].hours_per_unit < 0.25
    hall = divination.data()["hall_of_memories"]
    top = divination.hall_rate(hall["memories"][-1], p, "afk")[0]
    backup, how = divination.backup_bot_rate(p, "afk")
    assert backup > top and "10,000 xp" in " ".join(how)
    rows = [r for r in divination.method_rows(p) if "backup memory-storage bots" in r["method"]]
    assert rows and all(r["level_min"] >= 95 for r in rows)
    faded = divination.hall_rate(hall["faded"], p, "afk")[0]
    plain = m._cost(p, m.ENGRAMS[-1:], 0, 0)[0].strand_hours
    # Seren and Sword of Edicts recovered: Data Recovery's tests read the progress at 2..6
    p.achievements = {divination.RECOVERY_ACHIEVEMENT: Achievement(divination.RECOVERY_ACHIEVEMENT, 0, False, requirements=[
        {"description": "Memory-storage bot (Aagi)", "currentValue": 5}])}
    assert divination.recovered_bots(p)[0] == 4
    assert [r.name for r in h.resources(p)] == [h.RESOURCE.format("Cres")]
    assert divination.hall_rate(hall["faded"], p, "afk")[0] > faded * 1.5
    assert m._cost(p, m.ENGRAMS[-1:], 0, 0)[0].strand_hours < plain
    p.vars = {divination.RECOVERY_VAR: 6}
    assert not h.resources(p)


def test_boons_and_daemonheim_wisps_with_time_worn_memories():
    """Boons add 10% to a tier's conversion xp from its level (cheap enough to count as made first); Daemonheim
    wisps are a row whose conversions Time-worn Memories quadruples, with the floor's Dungeoneering xp beside;
    Ethereal Connection lengthens the springs once a second buff slot is free."""
    from rune_advisor import memorial_to_guthix as m

    d = divination.data()
    radiant = next(w for w in d["wisps"] if w["tier"] == "Radiant")
    p = _player(Divination=85, Dungeoneering=99)
    with_boon, how = divination.wisp_rate(radiant, p, 85)
    assert any("boon of radiant energy (not in the export)" in h for h in how)
    assert divination.wisp_rate(radiant, p, 84)[0] < with_boon  # below the boon's level: none
    p.vars = {"DIV_BOON10": 1}
    assert any("(made)" in h for h in divination.wisp_rate(radiant, p, 85)[1])
    assert divination.boon_var("Incandescent") == "DIV_BOON12" and divination.boon_var("Pale") is None
    rate, side, how = divination.daemonheim_rate(p, 85, "2-tick")
    assert side["Dungeoneering"] > 0 and "needs the Elder Sword engram" in " ".join(how)
    assert m.buffs(p).slots == 0
    p.vars = {m.PRESTIGE_VAR: 3, m.ACTIVE_VAR.format(2): 1}
    b = m.buffs(p)
    assert b.slots == 4 and b.active == {"Time-worn Memories"}
    longer, _, how = divination.daemonheim_rate(p, 85, "2-tick")
    assert longer > rate and "Ethereal Connection +30 s" in how[0] and "selected at the fountain" in how[1]
    rows = [r for r in divination.method_rows(p) if r["method"].startswith("Daemonheim wisps")]
    assert rows and all(r["side_xp"]["Dungeoneering"] > 0 for r in rows)
    assert "scroll of gathering not read" in " ".join(how)
    p.boosts = {"scrolls_read": ["Scroll of gathering"]}  # no achievement test carries it
    p.__dict__.pop("_traits_read", None)
    read, _, how = divination.daemonheim_rate(p, 85, "2-tick")
    assert read == pytest.approx(longer * 1.25) and "scroll of gathering: xp x1.25" in " ".join(how)
