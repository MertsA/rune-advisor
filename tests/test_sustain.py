"""Staying alive in a fight (mechanics/sustain.py) and what it costs in supplies (recommend/supplies.py)."""

from __future__ import annotations

import pytest

from rune_advisor.mechanics import sustain
from rune_advisor.models import PlayerState, Quest, QuestStatus, Skill
from rune_advisor.xp import xp_at

MONSTER = {"life_points": 10_000, "attack_rate": 4, "melee_max_hit": 1000, "melee_accuracy": 1000,
           "primary_attack_style": "melee"}


def _player(quests: tuple[str, ...] = (), bank: dict | None = None, **levels) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True)
    levels = {"Hitpoints": 80, "Defence": 70, **levels}
    p.skills = {s: Skill(s, lvl, xp_at(s, lvl)) for s, lvl in levels.items()}
    p.quests = {q: Quest(title=q, status=QuestStatus.COMPLETED, quest_points=1) for q in quests}
    p.inventories = {"BANK": dict(bank or {})}
    return p


def _by_name(setups) -> dict[str, sustain.Setup]:
    return {" + ".join(s.using) or "nothing": s for s in setups}


def test_the_monsters_attack_from_its_record():
    atk = sustain.attack(_player(), MONSTER, armour=1000)
    assert atk.style == "melee" and atk.interval == pytest.approx(2.4) and atk.per_hit == 500
    # 55% affinity x accuracy 1,000 / (armour 1,000 + the Defence 70 bonus).
    assert atk.hit_chance == pytest.approx(0.55 * 1000 / (1000 + 70 ** 3 / 1250 + 4 * 70 + 40))
    assert sustain.attack(_player(), MONSTER, armour=0).hit_chance > atk.hit_chance  # more armour, fewer hits
    assert sustain.attack(_player(), {"life_points": 1}) is None
    # A listed hit of the player's whole life points is a mechanic, not something to out-eat.
    assert sustain.attack(_player(), {**MONSTER, "melee_max_hit": 8000}) is None


def test_setups_follow_what_the_player_has():
    plain = _by_name(sustain.setups(_player(Prayer=1), MONSTER, dps=1000))
    assert list(plain) == ["nothing"] and plain["nothing"].food > 0 and plain["nothing"].potions == 0
    prayer = _by_name(sustain.setups(_player(Prayer=43), MONSTER, dps=1000))
    assert prayer["Protect from Melee"].damage == pytest.approx(plain["nothing"].damage / 2)
    assert prayer["Protect from Melee"].drain == pytest.approx(150 / 60)
    # Devotion blocks the other half for 9.6 s of each minute.
    devoted = _by_name(sustain.setups(_player(("One Piercing Note",), Prayer=43), MONSTER, dps=1000))
    assert devoted["Protect from Melee + Devotion on cooldown"].damage == pytest.approx(
        plain["nothing"].damage * (0.5 - 0.5 * 9.6 / 60))
    # The aspects need Desert Treasure and their Magic level; Penance only where prayer is being spent.
    aspects = _by_name(sustain.setups(_player(("Desert Treasure",), Prayer=43, Magic=69), MONSTER, dps=4000))
    # 5% of each hit, at most 50, two hits a global cooldown.
    assert aspects["Vampyrism aspect"].healing - plain["nothing"].healing == pytest.approx(50 * 2 / 1.8)
    assert "Penance aspect" not in aspects and aspects["Protect from Melee + Penance aspect"].restore > 0
    assert "Vampyrism aspect" not in _by_name(sustain.setups(_player(("Desert Treasure",), Magic=68), MONSTER, dps=1000))
    split = _by_name(sustain.setups(_player(("The Temple at Senntisten",), Prayer=92), MONSTER, dps=1000))
    assert split["Soul Split"].healing > aspects["Vampyrism aspect"].healing and split["Soul Split"].drain == 5


def test_soul_split_heals_less_of_a_big_hit():
    assert sustain.soul_split_heal(1000) == 100
    assert sustain.soul_split_heal(6000) == pytest.approx(325)  # the wiki's example


def test_bone_necklace_needs_the_bonecrusher_and_bones():
    p = _player(bank={"Split dragontooth necklace": 1, "Twisted bird skull necklace": 1})
    assert sustain.bone_prayer(p, ["Dragon bones"]) == (0.0, None)
    p.vars = {"TOOLBELT_BONECRUSHER": 1}
    assert sustain.bone_prayer(p, ["Dragon bones"]) == (100.0, "Split dragontooth necklace")
    assert sustain.bone_prayer(p, ["Big bones", "Big bones"])[0] == 200 and sustain.bone_prayer(p, []) == (0.0, None)
    praying = _by_name(sustain.setups(_player(bank={"Demon horn necklace": 1, "Bonecrusher": 1}, Prayer=43), MONSTER,
                                      dps=1000, kills_per_hour=120, bones=["Dragon bones"]))
    setup = praying["Protect from Melee + Demon horn necklace with the bonecrusher"]
    assert setup.restore == pytest.approx(150 * 120 / 3600) and setup.potions < setup.drain


def test_supplies_take_the_cheapest_setup_and_the_bank_first():
    from rune_advisor.cost import CostModel
    from rune_advisor.recommend.base import Context
    from rune_advisor.recommend.supplies import supplies, supply_hours

    player = _player(bank={"Shark": 100_000}, Attack=70, Strength=70, Prayer=1)
    assert supplies(Context(player=player, cost=CostModel.default(use_wiki=False)), "No such monster", 1.0, 10) is None
    ctx = Context(player=player, cost=CostModel.default(use_wiki=False))
    est = supplies(ctx, "General Graardor", 2.0, 20)
    assert est is not None and est.hours == 0 and any("Shark" in line for line in est.lines) and est.food_per_hour > 0
    hours, note = supply_hours(ctx, "General Graardor", 2.0, 20, 0.25)
    assert hours == 0 and "simulated" in note
    assert supply_hours(ctx, "No such monster", 2.0, 20, 0.25) == (0.5, "supplies: 25% of kill time assumed")
