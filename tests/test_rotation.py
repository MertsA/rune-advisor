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
        rage = frozenset({"Persistent Rage"})
        assert rotation.curve(style, level, form, relics=rage) == pytest.approx(
            rotation.live_curve(ids, rotation.DEFAULT_GAP, rage), abs=0.002)


def test_combat_dps_follows_the_rotation():
    target = {**combat.REFERENCE, "life_points": 50_000}
    low = combat.reference_dps(40, 40, target, "melee")
    high = combat.reference_dps(99, 90, target, "melee")
    assert high > 3 * low > 0
    # One 100% hit a global cooldown would be hit / 1.8 s: the bar does better than that.
    ad = combat.ability_damage(99, two_h=90, bonus=90)
    hit = ad * combat.hit_chance(combat.g(99) + 2.5 * combat.g(90), target, "melee") * (1 + 0.1 * combat.crit_bonus(99))
    assert 2 < high / (hit / 1.8) < 4


def test_an_ultimate_fires_between_a_spenders_cooldowns():
    # Asphyxiate takes 25% every 34 ticks; the basics between its casts make more than that, so the bar fills and
    # Sunshine (first on the bar, 100%) gets its turn. Wild Magic (9 ticks) would have spent it all first.
    casts: dict = {}
    rotation.simulate(_bar("Sunshine", "Asphyxiate", "Magic (ability)", style="magic"), 100_000.0, gap=0, casts=casts)
    assert casts["Sunshine@76"] > 3 and casts["Asphyxiate@59"] > casts["Sunshine@76"]


def test_relic_powers_change_the_adrenaline():
    bar = _bar("Sunshine", "Asphyxiate", "Magic (ability)", style="magic")
    rage = frozenset({"Persistent Rage"})
    # A full bar at the start: Sunshine opens the fight, which is most of a short one.
    plain, opened = {}, {}
    slow = rotation.simulate(bar, 900.0, gap=0, min_ticks=0, casts=plain)
    fast = rotation.simulate(bar, 900.0, gap=0, min_ticks=0, casts=opened, relics=rage)
    assert "Sunshine@76" in opened and "Sunshine@76" not in plain and fast < slow
    # Between targets it refills the bar: a run of short kills goes faster.
    assert rotation.simulate(bar, 500.0, gap=10, relics=rage) < rotation.simulate(bar, 500.0, gap=10)
    # +1% a basic ability: a spender gets cast more often.
    spender = _bar("Wild Magic", "Magic (ability)", style="magic")
    without, with_fury = {}, {}
    rotation.simulate(spender, 100_000.0, gap=0, casts=without)
    rotation.simulate(spender, 100_000.0, gap=0, casts=with_fury, relics=frozenset({"Fury of the Small"}))
    assert with_fury["Wild Magic@3"] / sum(with_fury.values()) > without["Wild Magic@3"] / sum(without.values())
    # Every combination of the four that fits three slots, each with and without the Ring of vigour's effect.
    assert len(rotation.relic_sets()) == 30


def test_a_players_relic_options_follow_unlocks_and_monolith_energy():
    from rune_advisor.models import PlayerState, Skill
    from rune_advisor.xp import xp_at

    def player(arch, *unlocked, **boosts):
        p = PlayerState(name="PlayerOne")
        p.skills = {"Archaeology": Skill("Archaeology", arch, xp_at("Archaeology", arch))}
        p.vars = {f"ARCH_RELIC_{n.upper().replace(' ', '_')}_UNLOCKED": 1 for n in unlocked}
        if boosts:
            p.boosts = boosts
        return p

    assert combat.relic_options(player(99)) == (frozenset(),)
    two = combat.relic_options(player(99, "Persistent Rage", "Fury of the Small", "Heightened Senses"))
    # 500 energy at 90: Rage + Fury (300) fit together, either with Heightened Senses (500) does too, all three don't.
    assert frozenset({"Persistent Rage", "Fury of the Small"}) in two
    assert frozenset({"Persistent Rage", "Heightened Senses"}) in two
    assert frozenset({"Persistent Rage", "Fury of the Small", "Heightened Senses"}) not in two
    assert combat.relic_options(player(30, "Persistent Rage", "Fury of the Small")) == (
        frozenset(), frozenset({"Fury of the Small"}), frozenset({"Persistent Rage"}))  # 150 energy: one at a time
    assert combat.relic_options(player(99, "Persistent Rage", relics=[])) == (frozenset(),)  # overrides: none in use
    # The Ring of vigour's passive takes no slot and is always on for who has it.
    assert combat.relic_options(player(30, "Persistent Rage", vigour=True)) == (
        frozenset({rotation.VIGOUR}), frozenset({"Persistent Rage", rotation.VIGOUR}))
