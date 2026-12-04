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
