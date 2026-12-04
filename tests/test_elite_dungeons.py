"""Elite Dungeons: anything inside one is a share of a solo run, with the guide's levels, never a monster to walk
up to (the user, 2026-12-04: Masuta's warspear read as six minutes' work)."""

from __future__ import annotations

from rune_advisor import drops, elite_dungeons as ed
from rune_advisor.models import Achievement, PlayerState, Quest, QuestStatus, Skill
from rune_advisor.xp import xp_at

SKILLS = ["Attack", "Strength", "Defence", "Hitpoints", "Ranged", "Magic", "Necromancy", "Prayer", "Summoning",
          "Herblore", "Invention", "Slayer"]


def _player(level: int = 99, **skills: int) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, skills.get(s, level), xp_at(s, skills.get(s, level))) for s in SKILLS}
    return p


def _killed(p: PlayerState, boss: str) -> None:
    p.achievements[boss] = Achievement(name=boss, runescore=5, completed=False, category="Combat",
                                       requirements=[{"kind": "varTotal", "complete": True}, {"kind": "varTotal", "complete": False}])


def test_where_things_are():
    assert ed.place("Masuta the Ascended") == ed.Place("Temple of Aminishi", "boss", 1)
    assert ed.place("Seiryu the Azure Serpent") == ed.Place("Temple of Aminishi", "boss", 2)
    assert ed.place("Black stone dragon").dungeon == "Dragonkin Laboratory"
    assert ed.place("Elite Sotapanna").role == "mob" and ed.place("Ahoeitu the Chef").role == "miniboss"
    assert ed.place("Masuta the Descended") == ed.Place("The Shadow Reef", "miniboss", 0)
    assert ed.place("Abyssal demon") is None and ed.place("Zamorak, Lord of Chaos") is None
    d = ed.data()["dungeons"]["Temple of Aminishi"]
    assert d["runs_per_hour"] == 3 and d["weapon_tier"] == 90 and d["recommended"]["Herblore"] == 96
    assert len(d["minibosses"]) == 13 and d["inputs_per_run"]["Rocktail"] == 30


def test_a_boss_is_a_share_of_a_run():
    p = _player()
    masuta, seiryu, guardian = (ed.rate(p, b) for b in ("Masuta the Ascended", "Seiryu the Azure Serpent", "The Sanctum Guardian"))
    # No kill on record: a third of the guide's pace, whatever the gear; never more than the guide's three runs.
    assert masuta.proven is None and masuta.runs_per_hour <= 3 * ed.UNPROVEN_PACE + 1e-9
    assert seiryu.per_hour == seiryu.runs_per_hour  # the last boss: one a full run
    assert abs(masuta.per_hour - masuta.runs_per_hour * 1.5) < 1e-9  # two thirds of a run, ASSUMED
    assert abs(guardian.per_hour - guardian.runs_per_hour * 3) < 1e-9
    assert masuta.per_hour < 2 and "ASSUMED" in masuta.how and "not modelled" in masuta.how  # it was ~21 an hour
    # Every way a rate is asked for gives the run, not the fight alone.
    assert drops.boss_sim_kills_per_hour(p, "Masuta the Ascended")[0] == masuta.per_hour
    assert drops.estimated_kills_per_hour(p, "Masuta the Ascended", ("Necromancy", 1e6), levels=False)[0] == masuta.per_hour
    assert drops.dungeon_kills_per_hour(p, "Abyssal demon") is None


def test_a_kill_outside_story_mode_is_the_guides_pace():
    p = _player()
    before = ed.rate(p, "Masuta the Ascended")
    _killed(p, "Masuta the Ascended")
    after = ed.rate(p, "Masuta the Ascended")
    assert after.proven is True and abs(after.per_hour - before.per_hour / ed.UNPROVEN_PACE) < 1e-9
    assert "on record" not in after.how
    # An open achievement with no kill counted says so.
    p.achievements["The Sanctum Guardian"] = Achievement(name="The Sanctum Guardian", runescore=5, completed=False,
                                                         requirements=[{"kind": "varTotal", "complete": False}])
    assert ed.rate(p, "The Sanctum Guardian").proven is False


def test_minibosses_and_monsters():
    p = _player()
    run = ed.rate(p, "Seiryu the Azure Serpent").runs_per_hour
    assert abs(ed.rate(p, "Ahoeitu the Chef").per_hour - run * 4 / 13) < 1e-9  # four of thirteen a run
    assert abs(ed.rate(p, "Elite Sotapanna").per_hour - run * ed.MOBS_PER_RUN) < 1e-9
    # An ordinary monster of a dungeon was rated like one in the open (up to 300 kills an hour).
    assert drops.estimated_kills_per_hour(p, "Elite Sotapanna", ("Necromancy", 1e6))[0] == run * ed.MOBS_PER_RUN


def test_the_guides_levels_and_the_door():
    low = _player(60, Necromancy=70)
    need = drops.level_needs(low, "Masuta the Ascended")
    assert need["Necromancy"] == 90 and "Attack" not in need  # one combat skill: the player's best
    assert {k: need[k] for k in ("Summoning", "Herblore", "Prayer", "Invention")} == {"Summoning": 96, "Herblore": 96, "Prayer": 95, "Invention": 89}
    assert drops.estimated_kills_per_hour(low, "Masuta the Ascended", ("Necromancy", 1e5)) is None
    assert drops.estimated_kills_per_hour(low, "Elite Sotapanna", ("Necromancy", 1e5)) is None
    assert drops.estimated_kills_per_hour(low, "Masuta the Ascended", ("Necromancy", 1e5), levels=False) is not None
    assert not ed.needs(_player(), "Masuta the Ascended")
    low.quests["Impressing the Locals"] = Quest("Impressing the Locals", QuestStatus.NOT_STARTED, 1)
    assert drops.source_quests(low, "Masuta the Ascended") == ["Impressing the Locals"]
    assert drops.source_quests(low, "Black stone dragon") == []
    assert ed.rate(PlayerState(name="PlayerTwo", members=False), "Masuta the Ascended") is None


def test_a_dungeons_log_is_full_runs_over_its_three_bosses():
    from rune_advisor.recommend.tracks import collection_logs as logs

    assert ed.bosses_of("Elite Sotapanna")[-1] == "Seiryu the Azure Serpent" and ed.bosses_of("Abyssal demon") == []
    # The warspear is Masuta's, not Seiryu's: a run kills both, at the solo line's 1 in 20.
    assert logs._chance("Masuta's warspear", None, "Seiryu the Azure Serpent") == 0.05
    assert logs._chance("Masuta's warspear", None, "General Graardor") is None
