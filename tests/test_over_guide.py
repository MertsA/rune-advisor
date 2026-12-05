"""A combat spot's rate is the sim's, not held to the guide's (the user, 2026-12-04: the cap at 1.1 x the guide hid
the model's errors behind a figure that looked reasonable). Past 1.1 x it is flagged: on the row, in the plans
that use it and in `radv estimates`."""

from __future__ import annotations

import pytest

from rune_advisor import cli, drops
from rune_advisor.cost import CostModel
from rune_advisor.mechanics import combat, row, slayer
from rune_advisor.models import PlayerState, Skill
from rune_advisor.recommend import plans
from rune_advisor.recommend.base import Context
from rune_advisor.xp import xp_at

COMBAT = ["Attack", "Strength", "Defence", "Hitpoints", "Ranged", "Magic", "Necromancy", "Prayer", "Slayer"]
FLAG = "ASSUMED rate: "


def _player(level: int = 99) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, level, xp_at(s, level)) for s in COMBAT}
    p.inventories["BANK"] = {"Noxious scythe": 1, "Noxious longbow": 1, "Noxious staff": 1}
    return p


def test_the_flag_is_a_multiple_of_the_guides_kills():
    assert combat.over_guide(1200, 1000) == pytest.approx(1.2)
    assert combat.over_guide(1100, 1000) is None and combat.over_guide(900, 1000) is None
    assert combat.over_guide(5000, None) is None  # no guide rate to hold it against
    note = combat.over_guide_note(1.5, 1500)
    assert note.startswith(FLAG) and "1,500 kills an hour, x1.50 the guide's 1,000" in note


def test_spots_are_rated_past_the_guide_and_say_so(monkeypatch):
    p = _player()
    # Nothing but the kill time and the guide-derived overhead and crowd sets the rate.
    m = combat.monster("Abyssal savage")
    kph, d, _keep, _buff = combat.best_buffed(p, "Abyssal savage", m, "melee", 0.0, 30.0)
    assert kph == pytest.approx(3600 * 30 * d / m["life_points"]) and kph > 10_000
    for r in combat.method_rows(p):
        assert bool([a for a in r["assumptions"] if a.startswith(FLAG)]) == bool(r.get("over_guide"))
    # Where the guide implies a crowd the player's damage clears far faster than the guide's setup, the row runs
    # past the guide and carries the flag (it was held to 1.1 x).
    monkeypatch.setattr(combat, "anchor_from_guide", lambda *a, **k: (0.0, 50.0))
    rows = combat.method_rows(p)
    over = [r for r in rows if r.get("over_guide")]
    assert over and max(r["over_guide"] for r in over) > 2
    for r in rows:
        said = [a for a in r["assumptions"] if a.startswith(FLAG)]
        assert bool(said) == bool(r.get("over_guide"))
        assert not said or f"x{r['over_guide']:.2f} the guide's" in said[0]


def test_a_slayer_rows_level_is_not_the_fighters():
    # The Slayer guide rates black demons from Slayer level 1; read as a level 1 fighter's figure that was ~7,900
    # demons per kill time, and 5 million kills an hour for the player once nothing capped it.
    mdl = slayer.Model(_player())
    assert mdl.anchors(), "the guide rates some assignment's monster"
    assert max(aoe for _, aoe, _ in mdl.anchors().values()) < 20
    for master in ("Laniakea", "Duradel"):
        rated = mdl.rated(master)
        assert rated is not None and all(t.kills_per_hour < 10_000 for _, _, t in rated.tasks)


def test_a_simulated_rows_kills_are_believed():
    quoted = {"skill": "Melee", "method": "Spot", "drop_sources": ["Sanguine bogolin"]}
    xp = drops.tables()["monsters"]["Sanguine bogolin"]["xp"]
    assert drops.kills_per_hour(quoted, "Strength", 2000 * xp) is None  # a guide's xp that isn't this monster's kills
    assert drops.kills_per_hour({**quoted, "basis": "simulated"}, "Strength", 2000 * xp) == pytest.approx(2000)


def test_a_plan_on_a_flagged_spot_says_so(monkeypatch):
    p = _player(90)
    said = combat.over_guide_note(1.5, 1500)
    spot = row("Strength", "Spot A", 1, None, 9_000_000, activity="Spot A", over_guide=1.5,
               assumptions=["0s overhead per kill (from the guide)", said])
    plain = row("Strength", "Spot B", 1, None, 8_000_000, activity="Spot B")
    ctx = Context(player=p, cost=CostModel.default(player=p, extra_methods=[spot, plain]))
    assert ctx.cost.method("Strength", 90) == "Spot A"
    assert [r["method"] for r in ctx.over_guide_rows("Strength", 90, 99)] == ["Spot A"]
    lp = ctx.level_plan("Strength", 92)
    assert lp.flags == [f"{FLAG}Spot A: {said.removeprefix(FLAG)}"] and lp.flags[0] in lp.steps
    assert lp.flags[0] in plans.skill_plan(ctx, "Strength", 92).unknowns
    # Hitpoints is trained on the side of the fastest combat skill: its plan carries that spot's flag.
    assert ctx.level_plan("Hitpoints", 92).flags == lp.flags
    # `radv estimates` lists it, the spots that set a rate first.
    monkeypatch.setattr(plans, "goal_levels", lambda c: {"Strength": 99})
    listed = cli.over_guide_rows(ctx)
    assert listed[0][0] == ["Strength"] and listed[0][1]["method"] == "Spot A"
    # Unflagged: no note.
    other = Context(player=p, cost=CostModel.default(player=p, extra_methods=[plain]))
    assert other.level_plan("Strength", 92).flags == []
