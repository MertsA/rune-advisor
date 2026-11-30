"""Account unlocks (unlocks.py, tracks/unlocks.py): who has what, what a what-if grants, and the track's values."""

from __future__ import annotations

import pytest

from rune_advisor import currencies, unlocks
from rune_advisor.mechanics import farming
from rune_advisor.models import Achievement, PlayerState, Quest, QuestStatus, Skill
from rune_advisor.recommend.base import Context
from rune_advisor.cost import CostModel
from rune_advisor.recommend.tracks.unlocks import UnlocksTrack, inherent_hours
from rune_advisor.xp import xp_at

QUESTS = sorted({q for u in unlocks.UNLOCKS for q in u.quests})
SETS = sorted({u.achievement for u in unlocks.UNLOCKS if u.achievement})


def _player(done: tuple[str, ...] = (), sets: tuple[str, ...] = (), bank: dict | None = None, **levels) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True)
    p.skills = {s: Skill(s, lvl, xp_at(s, lvl)) for s, lvl in levels.items()}
    p.quests = {q: Quest(title=q, status=QuestStatus.COMPLETED if q in done else QuestStatus.NOT_STARTED, quest_points=1)
                for q in QUESTS}
    p.achievements = {a: Achievement(name=a, runescore=0, completed=a in sets) for a in SETS}
    p.inventories = {"BANK": dict(bank or {})}
    return p


def _open(p: PlayerState) -> set[str]:
    return {u.key for u in unlocks.open_unlocks(p)}


def test_keys_are_unique_and_predecessors_exist():
    assert len(unlocks.BY_KEY) == len(unlocks.UNLOCKS)
    assert all(u.after is None or u.after in unlocks.BY_KEY for u in unlocks.UNLOCKS)
    assert all(u.quests or u.achievement or u.levels or u.buy for u in unlocks.UNLOCKS)


def test_a_new_account_is_offered_the_first_of_each_chain():
    keys = _open(_player())
    assert {"dive", "devotion", "aspects", "salve", "kingdom", "grimoire_1", "bonecrusher", "fairy_rings",
            "dragon_scimitar", "magic_secateurs", "slayer_points"} <= keys
    # Later steps wait for the one before.
    assert not keys & {"salve_e", "royal_trouble", "grimoire_2", "bone_necklace"}


def test_having_it_comes_from_quests_sets_items_and_the_tool_belt():
    p = _player(done=("Haunted Mine", "Throne of Miscellania"), sets=("Underworld Set Tasks - Easy",), Agility=30)
    keys = _open(p)
    assert not keys & {"dive", "salve", "kingdom", "grimoire_1"} and {"salve_e", "royal_trouble", "grimoire_2"} <= keys
    # A higher grimoire in the bank covers the lower tiers; a bought thing is only had when seen.
    p = _player(bank={"Underworld Grimoire 3": 1, "Split dragontooth necklace": 1})
    p.vars = {"TOOLBELT_BONECRUSHER": 1, farming.SECATEURS_BELT_VAR: 1}
    keys = _open(p)
    assert "grimoire_4" in keys and not keys & {"grimoire_1", "grimoire_2", "grimoire_3", "bonecrusher",
                                                 "bone_necklace", "magic_secateurs"}
    # A quest the export doesn't list is not judged.
    p = _player()
    del p.quests["One Piercing Note"]
    assert unlocks.has(p, unlocks.BY_KEY["devotion"]) is None and "devotion" not in _open(p)


def test_the_scimitar_is_for_melee_accounts():
    assert "dragon_scimitar" in _open(_player(Attack=40, Magic=30))
    assert "dragon_scimitar" not in _open(_player(Attack=70, Necromancy=99))


def test_grant_gives_the_quest_the_item_or_the_belt_slot():
    p = _player(bank={"Underworld Grimoire 1": 1})
    g = unlocks.grant(p, unlocks.BY_KEY["royal_trouble"])
    assert g.quests["Royal Trouble"].done and not p.quests["Royal Trouble"].done
    g = unlocks.grant(p, unlocks.BY_KEY["grimoire_2"])
    assert g.holdings.get("Underworld Grimoire 2") == 1 and "Underworld Grimoire 1" not in g.holdings
    assert p.holdings.get("Underworld Grimoire 1") == 1
    g = unlocks.grant(p, unlocks.BY_KEY["magic_secateurs"])
    assert farming.has_magic_secateurs(g) and not farming.has_magic_secateurs(p)


def test_slayer_points_are_halved_before_smoking_kills():
    full = currencies.SLAYER_POINTS_PER_HOUR
    assert currencies.slayer_points_per_hour(PlayerState(name="PlayerOne")) == full  # quest not in the export
    assert currencies.slayer_points_per_hour(_player()) == full / 2
    assert currencies.slayer_points_per_hour(_player(done=("Smoking Kills",))) == full
    assert "half" in currencies.slayer_points_how(_player())


def test_track_values_an_unmodelled_unlock_at_the_users_unlock_value():
    p = _player(done=tuple(QUESTS), sets=tuple(SETS), bank={"Bonecrusher": 1, "Charming imp": 1,
                                                             "Twisted bird skull necklace": 1}, Agility=1, Necromancy=99)
    p.skills["Agility"] = Skill("Agility", 29, xp_at("Agility", 29))
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False), unlock_value_hours=3.0)
    (dive,) = UnlocksTrack.candidates(ctx)
    assert dive.title == "Get 30 Agility for Dive" and dive.value == 3.0 and dive.cost_hours > 0
    assert "not measured" in dive.why and any("30 Agility" in n for n in dive.needs)
    ctx.unlock_values = {"dive": 0.5}
    assert inherent_hours(ctx, unlocks.BY_KEY["dive"]) == 0.5
    assert inherent_hours(ctx, unlocks.BY_KEY["aspects"]) == pytest.approx(2 * 3.0)
    assert inherent_hours(ctx, unlocks.BY_KEY["royal_trouble"]) == 0  # the kingdom model measures it
    p.members = False
    assert UnlocksTrack.candidates(ctx) == []
