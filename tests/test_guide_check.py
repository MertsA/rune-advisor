"""The training guides are a check on the planner, never a source (the user, 2026-12-05: a guide's million xp an
hour against the planner's 50k is a discrepancy to chase, not a figure to take)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rune_advisor import guide_check
from rune_advisor.cost import CostModel
from rune_advisor.guide_check import Check
from rune_advisor.models import PlayerState, Skill
from rune_advisor.recommend.base import Context
from rune_advisor.xp import xp_at


def _row(skill: str, method: str, lo: int, rate: float, **more) -> dict:
    return {"skill": skill, "method": method, "level_min": lo, "level_max": None, "xp_per_hour_low": rate,
            "xp_per_hour_high": None, **more}


def _player(**levels: int) -> PlayerState:
    return PlayerState(name="PlayerOne", skills={s: Skill(s, lv, xp_at(s, lv)) for s, lv in levels.items()})


def test_what_to_chase_first():
    sets = Check("Agility", "Course", 1, 200_000, "none", source=True, sets_rate=True)
    used = Check("Agility", "Other course", 1, 900_000, "none", source=True)
    far = Check("Smithing", "Burial sets", 1, 1_000_000, "recipe", 50_000, source=True)
    near = Check("Fletching", "Darts", 1, 1_000_000, "recipe", 990_000, source=True)
    own = Check("Mining", "Rock", 1, 100_000, "sim", 30_000)
    assert far.ratio == pytest.approx(0.05) and used.ratio is None
    # A guide figure behind one of the player's rates, then one with nothing of the planner's own, then the widest
    # disagreement; rows the planner already rates itself last.
    assert guide_check.ranked([own, near, far, used, sets]) == [sets, used, far, near, own]


def test_each_guide_method_is_set_beside_the_planners_own(monkeypatch):
    guide = [_row("Agility", "Course", 1, 60_000), _row("Mining", "Banite rock", 80, 90_000),
             _row("Mining", "Seren stones", 89, 120_000), _row("Agility", "Too high", 99, 500_000)]
    monkeypatch.setattr(guide_check, "_load_wiki_rates", lambda members: guide)
    model = CostModel.default(use_wiki=False)
    model.wiki_rows["Agility"] = [guide[0]]
    model.wiki_rows["Mining"] = [_row("Mining", "Banite rock (simulated)", 80, 30_000, basis="simulated",
                                      activity="Banite rock"), guide[2]]
    model.methods[("Agility", 1)] = "Course"
    ctx = SimpleNamespace(player=_player(Agility=50, Mining=90), cost=model)
    by = {c.method: c for c in guide_check.check(ctx)}
    assert "Too high" not in by  # not usable yet
    # Nothing of the planner's own: the guide's figure is the whole basis, and here it sets the rate.
    assert (by["Course"].kind, by["Course"].source, by["Course"].sets_rate) == ("none", True, True)
    # A simulated rock: the planner's rate is its own, and a third of the guide's is the discrepancy to chase.
    rock = by["Banite rock"]
    assert (rock.kind, rock.source) == ("sim", False) and rock.ratio == pytest.approx(1 / 3)
    assert (by["Seren stones"].kind, by["Seren stones"].source) == ("none", True)


def test_a_plan_says_when_its_rate_is_only_the_guides():
    model = CostModel.default(use_wiki=False)
    model.methods.update({("Agility", 1): "Course", ("Agility", 60): "Simulated course", ("Agility", 80): "Late course"})
    model.band_basis.update({("Agility", 1): "quoted", ("Agility", 60): "simulated", ("Agility", 80): "quoted"})
    ctx = Context(player=_player(Agility=50), cost=model)
    assert ctx.guide_bands("Agility", 50, 99) == [(50, "Course"), (80, "Late course")]
    assert ctx.guide_bands("Agility", 60, 75) == []
