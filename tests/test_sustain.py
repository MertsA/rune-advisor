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
    # 60% affinity (no armour class) x accuracy 1,000 / (armour 1,000 + the Defence 70 bonus).
    assert atk.hit_chance == pytest.approx(0.60 * 1000 / (1000 + 70 ** 3 / 1250 + 4 * 70 + 40))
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


def test_a_styles_own_healing():
    necro = _player(Necromancy=40)
    heals = dict(sustain.style_heals(necro, "necromancy", 1000))
    assert heals["Vengeful ghost"] == pytest.approx(1.4 * 0.2 * 1000 / 4.2) and "Blood Siphon" in heals
    assert sustain.style_heals(_player(Necromancy=30), "necromancy", 1000) == []
    melee = _player(Attack=75)
    assert [n for n, _ in sustain.style_heals(melee, "melee", 1000)] == ["Dismember", "Slaughter", "Massacre"]
    assert [n for n, _ in sustain.style_heals(_player(Attack=55), "melee", 1000)] == ["Dismember"]
    # A bleed cut short by the kill heals that much less; the ghost keeps attacking whatever dies.
    full, short = dict(sustain.style_heals(melee, "melee", 1000)), dict(sustain.style_heals(melee, "melee", 1000, 3.6))
    assert short["Massacre"] == pytest.approx(full["Massacre"] * 3.6 / 14.4)
    assert dict(sustain.style_heals(necro, "necromancy", 1000, 2.0))["Vengeful ghost"] == heals["Vengeful ghost"]
    assert sustain.style_heals(melee, "ranged", 1000) == []


def test_upkeep_turns_missing_healing_into_lost_time():
    hard = {**MONSTER, "melee_max_hit": 2000}
    p = _player(Cooking=80)
    keep = sustain.upkeep(p, hard, dps=500, kills_per_hour=100)
    assert not keep.sustainable and keep.food[0] == "Shark" and keep.trips == pytest.approx(keep.food[1] / 24)
    assert keep.uptime == pytest.approx(1 / (1 + keep.trips * 90 / 3600)) and "bank trip" in keep.describe()
    # An ironman also makes the food, unless the bank already holds plenty.
    p.ironman = True
    iron = sustain.upkeep(p, hard, dps=500, kills_per_hour=100)
    assert iron.making == pytest.approx(iron.food[1] * 12 / 3600) and iron.uptime < keep.uptime
    p.inventories["BANK"]["Shark"] = 1_000_000
    assert sustain.upkeep(p, hard, dps=500, kills_per_hour=100).making == 0
    # Enough healing and nothing is lost.
    easy = sustain.upkeep(_player(Necromancy=99), {**MONSTER, "melee_max_hit": 100}, dps=2000, kills_per_hour=100,
                          style="necromancy", ability_damage=1500)
    assert easy.sustainable and easy.uptime == 1 and "sustained with Vengeful ghost" in easy.describe()
    # Several at once hit harder, up to a cap; a gap between kills lets Regenerate work.
    assert sustain.upkeep(p, hard, 500, 100, attackers=50).setup.damage == pytest.approx(sustain.MAX_ATTACKERS * keep.setup.damage)
    assert sustain.upkeep(p, hard, 500, 100, gap_seconds=6).setup.healing > keep.setup.healing
    assert sustain.upkeep(p, {"life_points": 5}, 500, 100) is None


def test_a_salve_amulet_can_make_an_undead_spot_cheaper_to_hold():
    from rune_advisor.mechanics import combat

    undead = {"page": "Test wight", "life_points": 6000, "armour": 600, "defence_level": 40, "melee_affinity": 60,
              "ranged_affinity": 60, "magic_affinity": 60, "attack_rate": 4, "melee_max_hit": 900, "melee_accuracy": 900,
              "primary_attack_style": "melee", "susceptible_to": ["undead slayer"]}
    gear = {"Rune scimitar": 1, "Off-hand rune scimitar": 1, "Rune platebody": 1, "Rune platelegs": 1}

    def spot(bank):
        p = _player(bank=bank, Attack=60, Strength=60, Cooking=45)
        p.ironman = True
        d = combat.fitted_dps(p, "melee", undead)
        kph = 3600 / (undead["life_points"] / d + 6)
        keep = combat.spot_upkeep(p, "Test wight", undead, "melee", d, kph)
        return kph, keep

    plain_kph, plain = spot(gear)
    salve_kph, salve = spot({**gear, "Salve amulet": 1})
    assert not plain.sustainable
    # Faster kills take less damage each and the bleeds heal more: less food per kill, more of the hour fighting.
    assert salve.food[1] / salve_kph < plain.food[1] / plain_kph and salve.uptime > plain.uptime
    assert salve_kph * salve.uptime > 1.1 * plain_kph * plain.uptime


def test_a_known_special_attack_is_damage_and_an_antisanguine_blunts_it():
    """The sanguine creeper's floor burst (771 in place of every sixth attack, through prayers) is taken beside its
    attacks; an antisanguine potion held, or one the player can make, takes its share off as a setup of its own."""
    from rune_advisor.mechanics import combat, sustain
    from rune_advisor.models import PlayerState, Quest, QuestStatus, Skill
    from rune_advisor.xp import xp_at

    def player(bank=None, quests=(), **levels):
        p = PlayerState(name="PlayerOne", members=True, ironman=True)
        p.skills = {s: Skill(s, lvl, xp_at(s, lvl)) for s, lvl in {"Constitution": 80, "Defence": 80, **levels}.items()}
        p.quests = {q: Quest(title=q, status=QuestStatus.COMPLETED, quest_points=1) for q in quests}
        p.inventories = {"BANK": dict(bank or {})}
        return p

    creeper, bogolin = combat.monster("Sanguine creeper"), combat.monster("Sanguine bogolin")
    bare = player()
    plain = sustain.setups(bare, creeper, 1000)
    atk = sustain.attack(bare, creeper)
    burst = 771 / (6 * atk.interval)  # in place of every sixth attack, as measured
    assert all(any("special attack" in u for u in s.using) for s in plain)
    assert min(s.damage for s in plain) >= burst  # prayers don't touch it
    assert not any("special attack" in u for s in sustain.setups(bare, bogolin, 1000) for u in s.using)
    assert sustain.antisanguine(bare) is None

    maker = player(quests=("Hearts of Sanguine",), Herblore=20)
    assert sustain.antisanguine(maker) == ("Antisanguine", 0.2, pytest.approx(1 / 360), True)
    holder = player(bank={"Super antisanguine (3)": 10})
    assert sustain.antisanguine(holder)[:2] == ("Super antisanguine", 0.4) and not sustain.antisanguine(holder)[3]
    with_potion = [s for s in sustain.setups(holder, creeper, 1000) if s.dose_item]
    without = [s for s in sustain.setups(holder, creeper, 1000) if not s.dose_item]
    assert len(with_potion) == len(without) > 0
    # The potion takes 40% off the burst and off the creeper's ordinary attacks too (measured).
    least = lambda ss: min(ss, key=lambda s: s.damage)  # noqa: E731
    assert least(with_potion).damage == pytest.approx(0.6 * least(without).damage)
    # Drinking it costs backpack slots: the upkeep takes it where the food it saves is more.
    keep = sustain.upkeep(holder, creeper, 1000, 100)
    assert keep.setup.dose_item == "Super antisanguine" and keep.trips > 0


def test_a_bogolin_hits_at_each_death_and_several_attack_at_once():
    """Measured on the beta: a sanguine bogolin's death costs ~280 life points whatever prayer is on, an
    antisanguine takes its share off, and three to four of them attack together."""
    from rune_advisor.mechanics import combat, sustain
    from rune_advisor.models import PlayerState, Skill
    from rune_advisor.xp import xp_at

    p = PlayerState(name="PlayerOne", members=True)
    p.skills = {s: Skill(s, 90, xp_at(s, 90)) for s in ("Constitution", "Defence", "Prayer")}
    p.inventories = {"BANK": {}}
    m = combat.monster("Sanguine bogolin")
    dps, kph = 1000.0, 300.0
    atk = sustain.attack(p, m)
    fighting = m["life_points"] / dps * kph / 3600
    dying = 280 * kph / 3600 / fighting
    plain = {tuple(s.using): s for s in sustain.setups(p, m, dps, kph)}
    bare = next(s for u, s in plain.items() if not any("Protect" in x for x in u))
    assert bare.damage == pytest.approx(atk.per_second * 3.5 + dying)
    prayed = next(s for u, s in plain.items() if any("Protect" in x for x in u))
    assert prayed.damage == pytest.approx(atk.per_second * 3.5 * 0.5 + dying)  # the prayer doesn't touch it
    p.inventories["BANK"]["Super antisanguine (4)"] = 5
    drunk = min((s for s in sustain.setups(p, m, dps, kph) if s.dose_item and not any("Protect" in x for x in s.using)),
                key=lambda s: s.damage)
    assert drunk.damage == pytest.approx(atk.per_second * 3.5 + 0.6 * dying)
    assert sustain.MAX_ATTACKERS == 4


def test_armour_class_moves_the_monsters_hit_chance_and_tank_armour_its_damage():
    """Melee armour is weak to magic (affinity 70) and strong against ranged (50); hybrid and Necromancy pieces are
    60. Tank pieces (class armour without a damage bonus) take 0.02% a level off PvM damage, a shield 0.1%."""
    from rune_advisor.gear import Loadout, _item
    from rune_advisor.mechanics import sustain

    power = Loadout("melee", {"torso": _item("Bandos chestplate")})
    assert sustain.player_affinity(power, "magic") == 70 and sustain.player_affinity(power, "ranged") == 50
    assert sustain.player_affinity(power, "melee") == 60 and sustain.player_affinity(power, "necromancy") == 60
    assert sustain.player_affinity(None, "magic") == 60
    assert sustain.tank_reduction(power) == 0
    tank = Loadout("melee", {"torso": _item("Tetsu body")})
    assert sustain.tank_reduction(tank) == pytest.approx(0.0002 * _item("Tetsu body").tier)

    magic = {"life_points": 10_000, "attack_rate": 4, "magic_max_hit": 1000, "magic_accuracy": 1000,
             "primary_attack_style": "magic"}
    p = _player()
    bare = sustain.attack(p, magic, armour=1000)
    worn = sustain.attack(p, magic, armour=1000, worn=power)
    assert worn.hit_chance == pytest.approx(bare.hit_chance * 70 / 60) and worn.max_hit == bare.max_hit
    assert sustain.attack(p, magic, armour=1000, worn=tank).max_hit < bare.max_hit


def test_a_werewolfs_bleed_is_magic_damage_the_potion_blunts():
    """Measured on the beta: ~265 every 3 ticks whatever the stacks, through Protect from Melee, halved by a prayer
    against magic, 40% off under a super antisanguine."""
    wolf = {"page": "Sanguine werewolf", "life_points": 45_000, "attack_rate": 4, "melee_max_hit": 1800,
            "melee_accuracy": 2358, "primary_attack_style": "melee"}
    p = _player(bank={"Super antisanguine (4)": 100}, Prayer=70)
    by = {tuple(s.using): s for s in sustain.setups(p, wolf, 1000)}
    bleed = 265 / 1.8
    note = "its bleed taken (~265 every 3 ticks, measured)"
    hits = sustain.attack(p, wolf).per_second
    assert by[(note,)].damage == pytest.approx(hits + bleed)
    assert by[("Protect from Melee", note)].damage == pytest.approx(hits / 2 + bleed)
    assert by[("Protect from Magic", note)].damage == pytest.approx(hits + bleed / 2)
    assert by[("Protect from Melee", note, "Super antisanguine")].damage == pytest.approx(hits / 2 + bleed * 0.6)


def test_poison_is_taken_or_stopped_by_an_antipoison_or_the_totem():
    snake = {**MONSTER, "is_poisonous": True}
    took = sustain.poison_taken(snake)
    assert took == pytest.approx(0.45 * MONSTER["melee_max_hit"] * 0.8 / 9.6)
    assert sustain.poison_taken({**snake, "page": "Wyvern"}) == 0  # its "poison" is another mechanic
    assert sustain.poison_taken({**snake, "page": "Poison spider"}) == pytest.approx(300 * 0.8 / 9.6) and sustain.poison_taken(MONSTER) == 0
    # It takes a landed hit and a 1 in 5 chance: a monster that rarely lands poisons for less of the fight, one
    # that lands often poisons afresh, each time with a hit at once.
    often, rarely = sustain.poison_taken(snake, 1.0), sustain.poison_taken(snake, 0.01)
    assert rarely < took < often
    bare = sustain.setups(_player(), snake, 1000)
    plain = sustain.setups(_player(), MONSTER, 1000)[0].damage
    atk = sustain.attack(_player(), snake)
    part = sustain.poison_taken(snake, atk.hit_chance / atk.interval)
    assert {round(s.damage - plain, 6) for s in bare} == {0.0, round(part, 6)}
    cured = next(s for s in bare if s.carried)
    assert cured.carried == [("Antipoison", 1 / 180, True)]  # none held: plain antipoison, made
    held = sustain.setups(_player(bank={"Antipoison++ (4)": 5}), snake, 1000)
    assert next(s for s in held if s.carried).carried == [("Antipoison++", 1 / 720, False)]
    totem = sustain.setups(_player(bank={"Anti-poison totem": 1}), snake, 1000)
    assert all("Anti-poison totem" in s.using and not s.carried and s.damage == pytest.approx(plain) for s in totem)
