"""mechanics/damage.py, ported from weirdgloop/rs-rotations (MIT): the checks are its own tests' figures
(src/lib/calc/__tests__/unit/base-ad.test.ts and crit-chance.test.ts at e85546c5)."""

import pytest

from rune_advisor.gear import Item, Loadout
from rune_advisor.mechanics import combat, damage


def _item(name, slot, cls="none", attack=""):
    return Item(name, slot, cls, 0, 0.0, 0.0, 0.0, 0.0, {}, attack)


@pytest.mark.parametrize("level, tier, expected", [(99, 75, 1477), (101, 75, 1483), (120, 100, 1906), (115, 60, 1314),
                                                   (113, 50, 1164)])
def test_two_handed_ability_damage_matches_rs_rotations(level, tier, expected):
    assert damage.base_ad(level, two_h=tier) == expected
    assert combat.ability_damage(level, two_h=tier) == expected


def test_eruptive_and_equilibrium_multiply_ability_damage_floored():
    base = damage.base_ad(99, two_h=75)
    assert damage.base_ad(99, two_h=75, eruptive=4) == int(base * 1.02)
    assert damage.base_ad(99, two_h=75, equilibrium=4) == int(base * 1.14)
    assert damage.base_ad(99, two_h=0) > 0


def test_dual_wield_is_a_main_hand_and_half_an_off_hand():
    lv = damage.level_damage(106)
    main = int(lv + 9.6 * 80)
    assert damage.base_ad(106, main=80, off=80) == main + int(0.5 * main)
    assert damage.base_ad(106, main=80, off=80, defender=True) == main + int(0.5 * int(lv + 9.6 * 40))


def test_crit_chance_from_worn_items():
    melee = Loadout("melee", {"2h weapon": _item("Noxious scythe", "2h weapon", "melee", "slash")})
    assert damage.crit_chance(melee) == pytest.approx(0.10)
    assert damage.crit_chance(melee, biting=4) == pytest.approx(0.18)
    assert damage.crit_chance(melee, equilibrium=4) == 0.0
    grim = Loadout("melee", {**melee.slots, "pocket": _item("Erethdor's grimoire", "pocket")})
    assert damage.crit_chance(grim) == pytest.approx(0.22)
    assert damage.crit_chance(grim, biting=4) == pytest.approx(0.30)
    assert damage.crit_chance(Loadout("melee", {**melee.slots, "ring": _item("Reaver's ring", "ring")})) == pytest.approx(0.15)
    # Style-bound: the Champion's ring for melee only, the Stalker's ring for a bow only.
    assert damage.crit_chance(Loadout("magic", {"ring": _item("Champion's ring", "ring")})) == pytest.approx(0.10)
    bow = _item("Bow of the Last Guardian", "2h weapon", "ranged", "arrows")
    xbow = _item("Eldritch crossbow", "main hand weapon", "ranged", "bolts")
    ring = _item("Stalker's ring", "ring")
    assert damage.crit_chance(Loadout("ranged", {"2h weapon": bow, "ring": ring})) == pytest.approx(0.13)
    assert damage.crit_chance(Loadout("ranged", {"main hand weapon": xbow, "ring": ring})) == pytest.approx(0.10)
    tectonic = Loadout("magic", {"head": _item("Elite tectonic mask (blood)", "head", "magic"),
                                 "torso": _item("Tectonic robe top", "torso", "magic")})
    assert damage.crit_chance(tectonic) == pytest.approx(0.13)


def test_a_void_helm_boosts_its_style_only_with_the_rest_of_the_set():
    body = {"torso": _item("Void knight top", "torso"), "legs": _item("Void knight robes", "legs"),
            "hands": _item("Void knight gloves", "hands")}
    assert damage.additive_boost(Loadout("ranged", {**body, "head": _item("Void knight ranger helm", "head")})) == 0.05
    assert damage.additive_boost(Loadout("melee", {**body, "head": _item("Void knight ranger helm", "head")})) == 0.0
    assert damage.additive_boost(Loadout("ranged", {"head": _item("Superior void knight ranger helm", "head")})) == 0.0
    sup = {k: _item("Superior " + v.name[0].lower() + v.name[1:], v.slot) for k, v in body.items()}
    assert damage.additive_boost(Loadout("ranged", {**sup, "head": _item("Superior void knight ranger helm", "head")})) == 0.07


def test_crit_damage_steps_with_combat_level():
    assert combat.crit_bonus(1) == 0.10 and combat.crit_bonus(20) == pytest.approx(0.15)
    assert combat.crit_bonus(89) == pytest.approx(0.45) and combat.crit_bonus(90) == 0.50 == combat.crit_bonus(120)


def test_style_perks_from_overrides_reach_the_damage():
    """Perks aren't exported: [players.X.boosts] perks by style. Biting adds crit chance, Equilibrium trades crits for
    ability damage, Eruptive adds ability damage; a pickaxe's perks don't touch combat."""
    from rune_advisor.models import PlayerState, Skill
    from rune_advisor.xp import xp_for_level

    p = PlayerState(name="PlayerOne", members=True,
                    skills={s: Skill(s, 99, xp_for_level(99)) for s in ("Attack", "Strength", "Defence", "Constitution")})
    p.inventories["BANK"] = {"Abyssal whip": 1}
    loadout = combat.fitted_loadout(p, "melee", None)
    plain = combat.loadout_dps(p, loadout)
    p.boosts = {"perks": {"pickaxe": ["Honed 6"], "melee": ["Biting 4"]}}
    assert combat.style_perks(p, "melee") == {"Biting": 4} and combat.style_perks(p, "ranged") == {}
    assert combat.loadout_dps(p, loadout) > plain
    p.boosts = {"perks": {"melee": ["Eruptive 4"]}}
    assert combat.loadout_dps(p, loadout) == pytest.approx(plain * 1.02, rel=0.02)
    assert damage.perk_multiplier(0, 4) == pytest.approx(1.14)
