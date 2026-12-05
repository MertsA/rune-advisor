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
