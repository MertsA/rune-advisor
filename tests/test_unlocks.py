"""Account unlocks (unlocks.py, tracks/unlocks.py): who has what, what a what-if grants, and the track's values."""

from __future__ import annotations

import pytest

from rune_advisor import currencies, recipe_unlocks, unlocks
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
    assert all(u.recipe is None or u.recipe in recipe_unlocks.data()["recipes"] for u in unlocks.UNLOCKS)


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
    levels = dict(Attack=70, Strength=70, Defence=70, Hitpoints=70, Slayer=40)
    full = currencies.slayer_points_per_hour(_player(done=("Smoking Kills",), **levels))
    assert full > 0
    assert currencies.slayer_points_per_hour(_player(**levels)) == pytest.approx(full / 2)
    assert "half" in currencies.slayer_points_how(_player(**levels))
    assert "half" not in currencies.slayer_points_how(_player(done=("Smoking Kills",), **levels))


def test_track_values_an_unmodelled_unlock_at_the_users_unlock_value():
    p = _player(done=tuple(QUESTS), sets=tuple(SETS), bank={"Bonecrusher": 1, "Charming imp": 1, "Anti-poison totem": 1,
                                                             "Twisted bird skull necklace": 1}, Agility=1, Necromancy=99, Herblore=96)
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


def test_salve_amulet_counts_against_the_undead_only():
    from rune_advisor.mechanics import combat

    undead = {**combat.REFERENCE, "susceptible_to": ["undead slayer"]}
    p = _player(bank={"Salve amulet (e)": 1, "Amulet of fury": 1}, Necromancy=90, Magic=90, Attack=90, Strength=90,
                Ranged=90, Defence=90)
    plain = combat.fitted_loadout(p, "melee", combat.REFERENCE)
    fitted = combat.fitted_loadout(p, "melee", undead)
    assert plain.slots["neck"].name == "Amulet of fury" and fitted.slots["neck"].name == "Salve amulet (e)"
    assert combat.target_bonus(fitted, undead) == (1.2, 1.2, 0.0)
    assert combat.target_bonus(fitted, combat.REFERENCE) == (1.0, 1.0, 0.0)
    # 20% damage and 20% accuracy (while the hit chance is under 100%): up to 1.44x, less the fury's bonus given up.
    gain = combat.fitted_dps(p, "melee", undead) / combat.fitted_dps(p, "melee", combat.REFERENCE)
    assert 1.2 < gain <= 1.44
    weaker = _player(bank={"Salve amulet": 1}, Attack=90, Strength=90)
    gain = combat.fitted_dps(weaker, "melee", undead) / combat.fitted_dps(weaker, "melee", combat.REFERENCE)
    assert 1.15 <= gain <= 1.15 ** 2 + 1e-6
    # A what-if grant of the unlock is enough for the sim to use it.
    granted = unlocks.grant(_player(Attack=90, Strength=90), unlocks.BY_KEY["salve"])
    assert combat.fitted_loadout(granted, "melee", undead).slots["neck"].name == "Salve amulet"


def test_monster_records_carry_susceptibilities_and_attacks():
    from rune_advisor.mechanics import combat

    hermod = combat.monster("Hermod, the Spirit of War")
    assert "undead slayer" in hermod["susceptible_to"]
    ghoul = combat.monster("Ghoul")
    assert ghoul["melee_max_hit"] > 0 and ghoul["primary_attack_style"] == "melee" and "undead slayer" not in ghoul["susceptible_to"]


def test_havensilver_weapons_count_against_sanguine_creatures():
    """A Havensilver weapon (tier 60 at +2) deals 50% more damage with +75% hit chance against sanguine creatures:
    it is wielded there over a stronger weapon when that deals more, and nowhere else; a pair of longswords is one
    bonus, an off-hand alone none, and bolts cap the crossbow firing them at their tier."""
    from rune_advisor.gear import Loadout, _item
    from rune_advisor.mechanics import combat

    bogolin = combat.monster("Sanguine bogolin")
    assert "havensilver" in bogolin["susceptible_to"]
    assert combat.item_bonus("Havensilver halberd +2") == combat.HAVENSILVER
    assert combat.item_bonus("Havensilver bolt") == combat.HAVENSILVER and combat.item_bonus("Rune halberd") is None

    p = _player(bank={"Havensilver halberd +2": 1, "Noxious scythe": 1}, Attack=90, Strength=90)
    assert combat.fitted_loadout(p, "melee", combat.REFERENCE).slots["2h weapon"].name == "Noxious scythe"
    fitted = combat.fitted_loadout(p, "melee", bogolin)
    assert fitted.slots["2h weapon"].name == "Havensilver halberd +2"
    assert combat.target_bonus(fitted, bogolin) == (1.5, 1.0, 0.75)
    assert combat.fitted_dps(p, "melee", bogolin) > combat.loadout_dps(p, combat.fitted_loadout(p, "melee", None), bogolin)

    # Not held: the same answer as a what-if, and nothing without it.
    bare = _player(bank={"Noxious scythe": 1}, Attack=90, Strength=90)
    assert combat.fitted_loadout(bare, "melee", bogolin).slots["2h weapon"].name == "Noxious scythe"
    what_if = combat.fitted_loadout(bare, "melee", bogolin, [_item("Havensilver halberd +2")])
    assert what_if.slots["2h weapon"].name == "Havensilver halberd +2"

    main, off = _item("Havensilver longsword +2"), _item("Havensilver off-hand longsword +2")
    pair = Loadout("melee", {"main hand weapon": main, "off-hand weapon": off})
    assert combat.target_bonus(pair, bogolin) == (1.5, 1.0, 0.75)
    assert combat.target_bonus(Loadout("melee", {"off-hand weapon": off}), bogolin) == (1.0, 1.0, 0.0)
    # Hands stay consistent: a two-hander empties both, a one-hander drops the two-hander.
    assert set(combat.wield(pair.slots, [_item("Havensilver halberd +2")])) == {"2h weapon"}
    assert "2h weapon" not in combat.wield({"2h weapon": _item("Noxious scythe")}, [main, off])

    bolts, crossbow = _item("Havensilver bolt +2"), _item("Ascension crossbow")
    assert combat.wield({"2h weapon": _item("Noxious longbow")}, [bolts]) is None  # a bow fires no bolts
    loaded = Loadout("ranged", combat.wield({"main hand weapon": crossbow}, [bolts]))
    archer = _player(Ranged=90)
    plain_ad, _ = combat.loadout_stats(archer, Loadout("ranged", {"main hand weapon": crossbow}))
    capped_ad, _ = combat.loadout_stats(archer, loaded)
    assert capped_ad < plain_ad and combat.target_bonus(loaded, bogolin) == (1.5, 1.0, 0.75)


def test_a_guide_row_rated_with_a_named_weapon_is_anchored_on_it():
    """The Sanguine bogolin rows quote a rate with Havensilver weapons: the typical setup the rate is compared with
    carries the weapon's tier and bonus, so the bonus isn't mistaken for extra targets."""
    from rune_advisor.cost import _load_wiki_rates
    from rune_advisor.mechanics import combat

    rows = [r for r in _load_wiki_rates(True) if r.get("guide_gear")]
    assert {r["guide_gear"] for r in rows} >= {"Havensilver halberd +2", "Havensilver bolt +2"}
    kph = 940_000 / 660
    _, plain = combat.anchor_from_guide("Sanguine bogolin", kph, 70, "melee")
    _, named = combat.anchor_from_guide("Sanguine bogolin", kph, 70, "melee", "Havensilver halberd +2")
    assert 1.0 <= named < plain

    with_it = _player(bank={"Havensilver halberd +2": 1, "Noxious scythe": 1}, Attack=90, Strength=90, Defence=90)
    without = _player(bank={"Noxious scythe": 1}, Attack=90, Strength=90, Defence=90)
    rate = lambda p: next(r["xp_per_hour"] for r in combat.method_rows(p)  # noqa: E731
                          if r["method"].startswith("Sanguine bogolins") and r["skill"] == "Melee")
    assert rate(with_it) > rate(without)


def test_a_melee_row_is_rated_in_the_melee_loadout():
    """A combat skill's row pays that style's xp: a far stronger style of another kind doesn't speed it up."""
    from rune_advisor.mechanics import combat

    melee = dict(Attack=70, Strength=70, Defence=70)
    weak = _player(bank={"Rune 2h sword": 1}, **melee)
    mixed = _player(bank={"Rune 2h sword": 1, "Death guard (tier 90)": 1, "Skull lantern (tier 90)": 1},
                    Necromancy=99, **melee)
    rates = lambda p: {r["method"]: r["xp_per_hour"] for r in combat.method_rows(p) if r["skill"] == "Melee"}  # noqa: E731
    assert rates(weak) and rates(mixed) == rates(weak)


def test_damage_prayers_and_potions_are_buffs_a_fight_may_use():
    """The strongest damage prayer the player has unlocked, and a combat potion held in quantity or listed, raise
    the damage; the prayer costs prayer points and the potion backpack slots, which the upkeep counts."""
    from rune_advisor.mechanics import combat, sustain

    levels = dict(Attack=90, Strength=90, Defence=90, Constitution=90)
    weapon = {"Noxious scythe": 1}
    low = _player(bank=weapon, Prayer=40, **levels)
    assert combat.damage_prayer(low, "melee").using == ("Ultimate Strength",)
    assert combat.damage_prayer(low, "necromancy") is None  # Decay comes with Necromancy!

    mid = _player(bank=weapon, Prayer=99, **levels)
    assert combat.damage_prayer(mid, "melee").using == ("Ultimate Strength",)  # Piety and the curses are locked
    waves = unlocks.grant(mid, unlocks.BY_KEY["knight_waves"])
    piety = combat.damage_prayer(waves, "melee")
    assert piety.using == ("Piety",) and piety.damage == 1.08 and piety.drain == pytest.approx(200 / 60)
    cursed = unlocks.grant(mid, unlocks.BY_KEY["curses"])
    assert combat.damage_prayer(cursed, "melee").using == ("Turmoil",)
    cursed.boosts = {"praesul": ["Malevolence"]}
    assert combat.damage_prayer(cursed, "melee").using == ("Malevolence",)
    assert combat.damage_prayer(cursed, "ranged").using == ("Anguish",)  # only the codex pages read
    # A what-if grants the Prayer level the unlock needs, since the cost has it.
    assert unlocks.grant(low, unlocks.BY_KEY["curses"]).level("Prayer") == 95

    target = combat.REFERENCE
    plain = combat.fitted_dps(mid, "melee", target)
    assert combat.fitted_dps(cursed, "melee", target, buff=combat.damage_prayer(waves, "melee")) > plain * 1.07

    # Potions: a few doses in the bank are not a way of training; a stock or a listing is.
    few = _player(bank={**weapon, "Overload (4)": 2}, Prayer=40, **levels)
    assert combat.combat_potion(few, "melee") is None
    stocked = _player(bank={**weapon, "Overload (4)": 100}, Prayer=40, **levels)
    potion = combat.combat_potion(stocked, "melee")
    assert potion.using == ("Overload",) and potion.boost("Strength") == 16 and potion.doses == 10
    few.boosts = {"combat_potions": ["Overload"]}
    assert combat.combat_potion(few, "melee").using == ("Overload",)
    assert combat.fitted_dps(stocked, "melee", target, buff=potion) > combat.fitted_dps(stocked, "melee", target)
    assert len(combat.buffs(stocked, "melee")) == 4 and combat.buffs(stocked, "melee")[0] is combat.NO_BUFF

    # Upkeep: the prayer's drain is prayer potions to carry, the combat potion slots of its own.
    m = combat.monster("Sanguine bogolin")
    d = combat.fitted_dps(low, "melee", m)
    base = sustain.upkeep(low, m, d, 100)
    prayed = sustain.upkeep(low, m, d, 100, extra_drain=100 / 60, extra_using=("Ultimate Strength",))
    drunk = sustain.upkeep(low, m, d, 100, extra_doses=10)
    assert prayed.trips > base.trips and "Ultimate Strength" in prayed.setup.using
    assert drunk.trips > base.trips


def test_a_specific_weakness_needs_that_kind_of_weapon():
    """A sanguine crawler is weak to arrows (affinity 90), not to ranged as such (70): a bow gets it, a crossbow
    doesn't, and the loadout takes a weaker bow over a stronger crossbow where that deals more."""
    from rune_advisor.mechanics import combat

    crawler = combat.monster("Sanguine crawler")
    assert crawler["weakness"] == ["arrows"] and crawler["weakness_affinity"] == 90
    assert combat.affinity(crawler, "ranged", "arrows") == 90 and combat.affinity(crawler, "ranged", "bolts") == 70
    assert combat.affinity(crawler, "ranged") == 90  # a typical setup brings the right weapon
    assert combat.affinity(crawler, "melee", "slash") == 50
    fire = {"magic_affinity": 60, "weakness_affinity": 90, "weakness": ["fire"]}
    assert combat.affinity(fire, "magic", "spell-casting") == 90  # the element is a choice of spell
    assert combat.affinity({"ranged_affinity": 50, "weakness_affinity": 90, "weakness": ["ranged"]}, "ranged", "bolts") == 50

    tough = {"life_points": 50_000, "armour": 2400, "defence_level": 90, "ranged_affinity": 60,
             "weakness_affinity": 90, "weakness": ["arrows"]}
    p = _player(bank={"Eldritch crossbow": 1, "Zaryte bow": 1}, Ranged=95)
    assert combat.fitted_loadout(p, "ranged", combat.REFERENCE).slots["2h weapon"].name == "Eldritch crossbow"
    assert combat.fitted_loadout(p, "ranged", tough).slots["2h weapon"].name == "Zaryte bow"
    assert combat.fitted_loadout(p, "ranged", {**tough, "weakness": ["bolts"]}).slots["2h weapon"].name == "Eldritch crossbow"


def test_weapon_passives_count_against_their_targets_and_poison_needs_a_target_that_takes_it():
    from rune_advisor.gear import Loadout, _item
    from rune_advisor.mechanics import combat

    mage = {"life_points": 10_000, "armour": 1000, "defence_level": 70, "susceptible_to": ["hexhunter"]}
    bow = Loadout("ranged", {"2h weapon": _item("Hexhunter bow")})
    assert combat.target_bonus(bow, mage) == (1.125, 1.0, 0.10)
    assert combat.target_bonus(bow, {**mage, "susceptible_to": ["inquisitor"]}) == (1.0, 1.0, 0.0)
    # Darklight: 1.5 + ((Attack + Strength) / 2 - 2 x Defence) / 100, held to 1.5 - 2.49.
    demon = {"life_points": 10_000, "armour": 500, "defence_level": 30, "susceptible_to": ["demon slayer"]}
    blade = Loadout("melee", {"main hand weapon": _item("Darklight")})
    p = _player(Attack=90, Strength=90)
    assert combat.target_bonus(blade, demon, p)[0] == pytest.approx(1.5 + (90 - 60) / 100)
    assert combat.target_bonus(blade, {**demon, "defence_level": 90}, p)[0] == pytest.approx(1.5)
    assert combat.target_bonus(blade, demon, p)[2] == 0.35

    poisoner = _player(bank={"Weapon poison++ (4)": 100}, Attack=90, Strength=90)
    buff = combat.weapon_poison(poisoner, demon)
    assert buff.using == ("Weapon poison++",) and buff.poison == pytest.approx(0.30 * 0.975) and buff.doses == 5
    assert combat.weapon_poison(poisoner, {**demon, "susceptible_to_poison": False}) is None
    assert combat.weapon_poison(_player(), demon) is None
    assert combat.fitted_dps(poisoner, "melee", demon, buff=buff) > combat.fitted_dps(poisoner, "melee", demon)
    assert len(combat.buffs(poisoner, "melee", demon)) == 2 * len(combat.buffs(poisoner, "melee", {**demon, "susceptible_to_poison": False}))


def test_a_vampyre_is_only_harmed_by_blisterwood_or_the_sunspear():
    from rune_advisor.gear import Loadout, _item
    from rune_advisor.mechanics import combat

    vyre = {"life_points": 10_000, "armour": 1000, "defence_level": 70, "susceptible_to": ["blisterwood"]}
    assert combat.target_bonus(Loadout("melee", {"2h weapon": _item("Noxious scythe")}), vyre)[0] == 0
    assert combat.target_bonus(Loadout("melee", {"2h weapon": _item("Sunspear (melee)")}), vyre)[0] == 1
    p = _player(bank={"Noxious scythe": 1, "Sunspear (melee)": 1}, Attack=90, Strength=90)
    assert combat.fitted_loadout(p, "melee", vyre).slots["2h weapon"].name == "Sunspear (melee)"
    assert combat.fitted_dps(_player(bank={"Noxious scythe": 1}, Attack=90, Strength=90), "melee", vyre) == 0



def test_a_turoth_is_only_harmed_by_leaf_bladed_weapons_and_broad_ammunition():
    from rune_advisor.gear import Loadout, _item
    from rune_advisor.mechanics import combat

    turoth = {"life_points": 4200, "armour": 850, "defence_level": 50, "susceptible_to": ["leaf-bladed"]}
    assert combat.target_bonus(Loadout("melee", {"2h weapon": _item("Sunspear (melee)")}), turoth)[0] == 0
    assert combat.target_bonus(Loadout("melee", {"2h weapon": _item("Leaf-bladed spear")}), turoth)[0] == 1
    p = _player(bank={"Sunspear (melee)": 1, "Leaf-bladed spear": 1}, Attack=90, Strength=90, Slayer=55)
    assert combat.fitted_loadout(p, "melee", turoth).slots["2h weapon"].name == "Leaf-bladed spear"
    assert combat.harming_weapon(turoth, "melee") is not None
    assert combat.harming_weapon({"life_points": 1}, "melee") is None


def test_seedicide_pays_twice_the_planting_xp_of_the_seeds_a_kill_drops_that_the_player_can_plant():
    from rune_advisor.mechanics import seedicide

    assert seedicide.monster_of("Seedicide: killing tortoises (Tree Gnome Stronghold)") == "Tortoise"
    assert seedicide.monster_of("Seedicide: Turoth") == "Turoth"
    below, at = seedicide.xp_per_kill("Turoth", 73), seedicide.xp_per_kill("Turoth", 74)
    spores = next(n for s, n, lvl, xp in seedicide._seed_drops("Turoth") if s == "Morchella mushroom spore")
    assert at - below == pytest.approx(2 * spores * 160.0)  # 3 spores 10/128 of kills, 160 xp to plant one
    assert 74 in seedicide.breakpoints("Turoth", 55)

def test_a_slayer_helmet_counts_on_assignment_from_the_stand_or_the_head():
    from rune_advisor.mechanics import combat
    from rune_advisor.models import PlayerState

    p = PlayerState(name="PlayerOne")
    assert combat.slayer_helmet(p, "melee") is None
    p.inventories["SLAYER_HELMET_STAND"] = {"Reinforced slayer helmet (e)": 1}
    stand = combat.slayer_helmet(p, "ranged")
    assert stand.damage == pytest.approx(1.08) and stand.accuracy == pytest.approx(1.13) and stand.head is None
    q = PlayerState(name="PlayerTwo")
    q.inventories["BANK"] = {"Black mask": 1}
    q.skills = {k: Skill(k, 50, 101_333) for k in ("Defence", "Strength", "Attack")}
    assert combat.slayer_helmet(q, "magic") is None
    worn = combat.slayer_helmet(q, "melee")
    assert worn is not None and worn.head is not None and worn.damage == pytest.approx(1.075)
    assert len(combat.buffs(p, "melee", on_task=True)) == 2 * len(combat.buffs(p, "melee"))
    assert combat.slayer_helmet(p, "necromancy") is None  # no spectral lens on it
    p.vars[combat.LENS_VAR] = 1
    assert combat.slayer_helmet(p, "necromancy").damage == pytest.approx(1.08)


def test_an_unlock_is_measured_against_the_player_at_its_levels():
    curses = next(u for u in unlocks.UNLOCKS if u.key == "curses")
    low = _player(Prayer=40, Attack=40)
    base = unlocks.with_levels(low, curses)
    assert base.level("Prayer") == 95 and low.level("Prayer") == 40
    assert unlocks.with_levels(_player(Prayer=95), curses) is None


def test_slayer_is_trained_on_assignments_not_at_a_monster_of_choice():
    from rune_advisor.mechanics import slayer

    low = _player(Attack=40, Strength=40, Defence=40, Hitpoints=40, Slayer=20)
    high = _player(done=("Smoking Kills", "Shilo Village", "Lost City"), Attack=99, Strength=99, Defence=99,
                   Hitpoints=99, Prayer=95, Slayer=80)
    assert slayer.combat_level(high) > 110 > slayer.combat_level(low)
    usable = {r.master for r in slayer.model(high).masters()}
    assert {"Kuradal", "Duradel", "Sumona"} <= usable and "Laniakea" not in usable and "Morvran" not in usable
    assert "Kuradal" not in {r.master for r in slayer.model(low).masters()}
    kuradal = slayer.model(high).rated("Kuradal")
    assert sum(chance for chance, _, _ in kuradal.tasks) == pytest.approx(1.0)
    assert all(t.xp_per_hour > 0 for _, _, t in kuradal.tasks) and kuradal.points == 18
    # Purchased assignments and ones above the Slayer level are never handed out.
    names = {t.task for _, _, t in kuradal.tasks} | set(kuradal.blocked)
    assert "Aquanites" not in names and "Airut" not in names
    fast, tenth, points, _xp = slayer.model(high).streak_plan()
    assert points >= kuradal.points_per_hour
    rows = slayer.method_rows(high)
    assert rows and all(r["whole_skill"] and r["skill"] == "Slayer" for r in rows)
    assert slayer.streak_average() == pytest.approx(1.5) and slayer.tenth_average() == pytest.approx(7.0)


def test_slayer_master_follows_what_only_assignments_give():
    from rune_advisor.mechanics import slayer

    levels = dict(Attack=99, Strength=99, Defence=99, Hitpoints=99, Prayer=95, Slayer=80)
    p = _player(done=("Smoking Kills", "Shilo Village", "Lost City"), **levels)
    mdl = slayer.model(p)
    want = mdl.wants()
    assert want.level == 99 and want.xp > 0
    assert want.drops == [("Hexcrest", "Jungle strykewyrms"), ("Focus sight", "Desert strykewyrms")]
    pick = mdl.choice()
    # Every tenth task goes to the best payer; the master for the rest is one that assigns both strykewyrms.
    assert pick.tenth.master == "Kuradal" and pick.master.master in ("Sumona", "Duradel")
    assert all(h < float("inf") for h in pick.needs.values()) and pick.hours == max(pick.needs.values())
    assert not {"Jungle strykewyrms", "Desert strykewyrms"} & set(pick.master.blocked)
    (row,) = slayer.method_rows(p)
    assert row["method"] == pick.name and any("Hexcrest" in a for a in row["assumptions"])
    # With a full helmet nothing but xp is wanted: the fastest xp streak.
    owner = _player(done=("Smoking Kills", "Shilo Village", "Lost City"), bank={"Full slayer helmet": 1}, **levels)
    best = slayer.model(owner)
    assert not best.wants().drops
    assert best.choice().xp_per_hour == max(s.xp_per_hour for s in best.strategies())
    # A special Slayer contract: the tower's monster at 20% more Slayer xp, with a combat book.
    nech = best.rate("Nechryael")
    assert nech.monster == "Nechryael" and nech.book_xp_per_kill == 106.0
    assert nech.xp_per_kill == pytest.approx(251.6 * 1.2) and nech.contract == slayer.TOWER
    # Erskine's Wilderness contracts cover what the tower doesn't; Kal'gerion demons need Dungeoneering 90.
    assert slayer.CONTRACTS["Hellhounds"] == ("Hellhound", 75.0, slayer.WILDERNESS)
    assert slayer.CONTRACTS["Gargoyles"] == ("Gargoyle", 143.2, slayer.WILDERNESS)
    for task, (monster, book, where) in slayer.CONTRACTS.items():  # taken only where the contract's monster is the pick
        if (r := best.rate(task)) is not None:
            assert (r.contract == where and r.book_xp_per_kill == book) if r.monster == monster else not r.contract
    kal = best.rate("Kal'gerion demons")  # no Dungeoneering level on this player
    assert kal is None or not kal.contract
    assert slayer.CONTRACT_DUNGEONEERING == {"Kal'gerion demons": 90}


def test_slayer_switches_to_the_most_xp_streak_once_only_xp_is_left():
    from rune_advisor.cost import CostModel
    from rune_advisor.mechanics import slayer
    from dataclasses import replace

    from rune_advisor.xp import level_at_xp

    p = _player(done=("Smoking Kills", "Shilo Village", "Lost City"), bank={"Full slayer helmet": 1}, Attack=99,
                Strength=99, Defence=99, Hitpoints=99, Prayer=95, Slayer=80)
    mdl = slayer.model(p)
    assert mdl.phases() == [(mdl.best_xp(), None)]  # nothing but xp wanted: the most-xp streak from the start
    # Points still to earn and little xp: the quickest points streak first, then the most-xp streak. (With much xp
    # wanted, the points come along on the most-xp streak sooner.)
    p = _player(done=("Smoking Kills", "Shilo Village", "Lost City"), bank={"Full slayer helmet": 1}, Attack=99,
                Strength=99, Defence=99, Hitpoints=99, Prayer=95, Slayer=80)
    mdl = slayer.model(p)
    mdl._wants = replace(mdl.wants(), xp=100_000.0, points=2_000.0)
    best = mdl.best_xp()
    phases = mdl.phases()
    assert len(phases) == 2 and phases[-1] == (best, None)
    assert mdl.total_hours(mdl.choice()) == min(mdl.total_hours(s) for s in mdl.strategies())
    (pick, first), _ = phases
    assert first > 0 and pick.xp_per_hour < best.xp_per_hour
    rows = slayer.method_rows(p)
    assert [r["method"] for r in rows] == [pick.name, best.name]
    start = rows[1]["level_min"]
    assert start == level_at_xp("Slayer", p.xp("Slayer") + pick.xp_per_hour * first) + 1
    cost = CostModel.default(extra_methods=rows)
    assert cost.rate("Slayer", start - 1) == pytest.approx(pick.xp_per_hour)
    assert cost.rate("Slayer", start) == pytest.approx(best.xp_per_hour)
    # Kills follow the phases: past the first, the most-xp streak's monsters.
    late = slayer.kills(p, first + 10)
    assert sum(late.values()) > sum(slayer.kills(p, first).values())


def test_task_spots_skip_bodyguards_and_activity_only_monsters():
    from rune_advisor.mechanics import slayer

    p = _player(Attack=99, Strength=99, Defence=99, Hitpoints=99, Prayer=95, Slayer=80)
    picked = {n for task in ("Goblins", "Lesser demons", "Skeletons", "Bats", "Dogs", "Shades")
              for n, _ in slayer.model(p).monsters(task)}
    assert not picked & slayer.NOT_SPOTS
    assert not any(n.endswith(slayer.ACTIVITY_ONLY) for n in picked)


def test_one_whole_skill_row_sets_the_skills_rate_and_no_blocks_are_assumed():
    from rune_advisor.cost import CostModel
    from rune_advisor.mechanics import row, slayer

    only = row("Slayer", "Slayer assignments from Someone", 1, None, 123_456.0, activity=slayer.ACTIVITY, whole_skill=True)
    cost = CostModel.default(extra_methods=[only])
    assert cost.rate("Slayer", 96) == pytest.approx(123_456.0)  # not the hand-written rate for want of more rows
    p = _player(done=("Smoking Kills", "Shilo Village", "Lost City"), Attack=99, Strength=99, Defence=99,
                Hitpoints=99, Prayer=95, Slayer=80)
    kuradal = slayer.model(p).rated("Kuradal")
    assigned = {t.task for _, _, t in kuradal.tasks}
    assert set(kuradal.blocked) <= assigned  # named as advice, still in the rate
    assert kuradal.blocked_xp_per_hour >= kuradal.xp_per_hour


def test_preferring_the_assignment_a_wanted_drop_needs(monkeypatch):
    from rune_advisor.mechanics import slayer

    kw = dict(done=("Smoking Kills", "Shilo Village", "Lost City"), Attack=99, Strength=99, Defence=99,
              Hitpoints=99, Prayer=95, Slayer=80)
    plain = slayer.model(_player(**kw)).choice()  # no quest points: no prefer slot
    assert not plain.prefers
    monkeypatch.setattr(slayer.Model, "block_slots", lambda self: 8)
    pick = slayer.model(_player(**kw)).choice()
    assert pick.prefers == ["Desert strykewyrms", "Jungle strykewyrms"]
    drop = "Hexcrest (only on a Jungle strykewyrms assignment)"
    assert pick.needs[drop] < 0.75 * plain.needs[drop]  # about twice as likely to be assigned
    assert pick.needs["200 Slayer points"] > 0  # the two preferences are paid for
    sumona = slayer.model(_player(**kw)).rated("Sumona")
    preferred = sumona.preferring({"Jungle strykewyrms"})
    p = next(c for c, _, t in sumona.tasks if t.task == "Jungle strykewyrms")
    q = next(c for c, _, t in preferred.tasks if t.task == "Jungle strykewyrms")
    assert q == pytest.approx(1 - (1 - p) ** 2) and sum(c for c, _, _ in preferred.tasks) == pytest.approx(1.0)
