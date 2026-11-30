"""The Revolution bar simulator (mechanics/rotation.py) and its precomputed curves (data/rotations.json)."""

from __future__ import annotations

import pytest

from rune_advisor.mechanics import combat, rotation


def _bar(*names: str, style: str) -> tuple[dict, ...]:
    by = {a["name"]: a for a in rotation.abilities() if a["style"] == style and a["equipment"] in ("any", "conduit")}
    return tuple(by[n] for n in names)


def test_abilities_table_has_the_styles_basics_and_no_removed_abilities():
    names = {a["name"] for a in rotation.abilities()}
    assert {"Attack (ability)", "Magic (ability)", "Ranged (ability)", "Necromancy (ability)", "Dismember", "Slaughter",
            "Massacre", "Berserk", "Sunshine", "Death's Swiftness", "Living Death"} <= names
    assert "Kick" not in names  # removed in March 2026
    basic = next(a for a in rotation.abilities() if a["name"] == "Attack (ability)")
    assert (basic["damage"], basic["adrenaline"], basic["cooldown"]) == (120.0, 9.0, 3)


def test_a_plain_attack_every_global_cooldown():
    # 100% every 3 ticks against a 1,000% target: ten casts, the last landing on tick 28.
    bar = _bar("Magic (ability)", style="magic")
    assert rotation.simulate(bar, 1000.0, gap=0, min_ticks=0) == pytest.approx(28)
    assert rotation.simulate(bar, 100_000.0, gap=0) == pytest.approx(3000, rel=0.01)


def test_adrenaline_gates_spenders_and_ultimates():
    casts: dict = {}
    rotation.simulate(_bar("Wild Magic", "Magic (ability)", style="magic"), 100_000.0, gap=0, casts=casts)
    # 25% a Wild Magic, 9% a basic attack: about one in four casts.
    share = casts["Wild Magic@3"] / sum(casts.values())
    assert 0.22 < share < 0.28
    # Sunshine needs a full bar: with a cheaper spender above the plain attack it never fires.
    starved: dict = {}
    rotation.simulate(_bar("Sunshine", "Wild Magic", "Magic (ability)", style="magic"), 100_000.0, gap=0, casts=starved)
    assert "Sunshine@76" not in starved
    saved: dict = {}
    rotation.simulate(_bar("Sunshine", "Magic (ability)", "Wild Magic", style="magic"), 100_000.0, gap=0, casts=saved)
    assert saved["Sunshine@76"] > 5 and "Wild Magic@3" not in saved


def test_a_bleed_is_lost_when_its_target_dies():
    bar = _bar("Combust", "Magic (ability)", style="magic")
    long_fight = 100_000.0 / rotation.simulate(bar, 100_000.0, gap=0)
    short = 150.0 / rotation.simulate(bar, 150.0, gap=0, min_ticks=3000)
    plain = 150.0 / rotation.simulate(_bar("Magic (ability)", style="magic"), 150.0, gap=0, min_ticks=3000)
    assert long_fight == pytest.approx(100 / 3 * 1.2)  # Combust's 300% over 18 s adds a lot when it runs its course
    assert short <= plain and short < 0.7 * long_fight  # and adds nothing on targets that die in two hits


def test_the_dismember_chain_needs_its_order():
    by = {a["name"]: a for a in rotation.abilities() if a["style"] == "melee"}
    casts: dict = {}
    rotation.simulate((by["Massacre"], by["Slaughter"], by["Dismember"], by["Attack (ability)"]), 100_000.0, gap=0, casts=casts)
    assert casts["Dismember@50"] >= casts["Slaughter@60"] >= casts["Massacre@75"] > 0
    alone: dict = {}
    rotation.simulate((by["Massacre"], by["Slaughter"], by["Attack (ability)"]), 100_000.0, gap=0, casts=alone)
    assert set(alone) == {"Attack (ability)@1"}  # no Dismember, no recasts


def test_more_levels_and_longer_fights_deal_more():
    for style, form in (("melee", "2h"), ("magic", "any"), ("ranged", "any"), ("necromancy", "any")):
        low, high = rotation.rate(style, 10, form), rotation.rate(style, 99, form)
        assert high > 1.25 * low > 0, style
        assert rotation.rate(style, 99, form, toughness=150.0) < rotation.rate(style, 99, form, toughness=15_000.0), style
    # A Necromancer without a conduit has no conjures.
    assert rotation.rate("necromancy", 99, conduit=False) < rotation.rate("necromancy", 99, conduit=True)


def test_precomputed_curves_match_a_fresh_simulation():
    assert set(rotation.precomputed()) == {rotation.setup_key(*s) for s in rotation.SETUPS}
    for style, level, form in (("melee", 21, "dual"), ("ranged", 36, "any")):
        ids = rotation.candidate_ids(style, level, form if style == "melee" else "2h", True)
        assert rotation.curve(style, level, form) == pytest.approx(rotation.live_curve(ids), abs=0.002)


def test_combat_dps_follows_the_rotation():
    target = {**combat.REFERENCE, "life_points": 50_000}
    low = combat.reference_dps(40, 40, target, "melee")
    high = combat.reference_dps(99, 90, target, "melee")
    assert high > 3 * low > 0
    # One 100% hit a global cooldown would be hit / 1.8 s: the bar does better than that.
    ad = combat.ability_damage(99, two_h=90, bonus=90)
    hit = ad * combat.hit_chance(combat.g(99) + 2.5 * combat.g(90), target, "melee") * (1 + 0.1 * combat.crit_bonus(99))
    assert 2 < high / (hit / 1.8) < 4
