"""Which recipe a skill with no training method (Summoning) is trained on: chosen by what the whole plan pays for its
supplies, not by each input's cost per unit alone (2026-12-05: a furnace trip of 3 s -> 7.8 s flipped a near tie per
unit and a level 60's Summoning plan went from 14.5 h to 20.6 h)."""

from __future__ import annotations

from types import SimpleNamespace

from rune_advisor.cost import CostModel
from rune_advisor.models import PlayerState, Skill
from rune_advisor.recommend import base
from rune_advisor.recommend.base import Context
from rune_advisor.recommend.gathering import Source
from rune_advisor.resources import LevelPlan
from rune_advisor.xp import xp_at

XP = 100.0  # a recipe's xp an action
ACTIONS = 1_000


class _Gatherer:
    """Alpha charms cost 0.010 h each bought singly, but a source wanting a level first (2 h) brings in any number at
    0.002 h each, so a plan of a thousand pays 4 h. Beta charms are 0.0101 h each however many."""

    def complete_source(self, item):  # per unit, no level to train: what a per-unit comparison sees
        return Source("drop", item, hours_per_unit={"Alpha charm": 0.010, "Beta charm": 0.0101}[item])

    def plan(self, short, stock=None, training="", play_before=0.0, play_of=None):
        hours = 0.0
        for item, n in short.items():
            hours += min(n * 0.010, 2.0 + n * 0.002) if item == "Alpha charm" else n * 0.0101
        return SimpleNamespace(hours=hours, coins=0.0, short={})


def _recipes(alpha_seconds: float):
    return [{"skill": "Summoning", "output": "Alpha pouch", "output_qty": 1, "level": 1, "xp": XP,
             "materials": [["Alpha charm", 1]], "seconds": alpha_seconds},
            {"skill": "Summoning", "output": "Beta pouch", "output_qty": 1, "level": 1, "xp": XP,
             "materials": [["Beta charm", 1]], "seconds": 3.0}]


def _whole_plan_hours(monkeypatch, alpha_seconds: float) -> float:
    monkeypatch.setattr(base, "catalogue", lambda: _recipes(alpha_seconds))
    monkeypatch.setattr(base, "_usable", lambda r, p: True)
    monkeypatch.setattr(base, "effective", lambda p, r: r)
    monkeypatch.setattr(base, "_recipe_seconds", lambda r, p: r["seconds"])
    player = PlayerState(name="PlayerOne", members=True, ironman=True)
    player.skills = {"Summoning": Skill("Summoning", 50, xp_at("Summoning", 50))}
    ctx = Context(player=player, cost=CostModel.default(use_wiki=False))
    ctx._gatherer = _Gatherer()
    plan = LevelPlan(hours=0.0, steps=[])
    start = xp_at("Summoning", 50)
    assert ctx._recipe_rest(plan, "Summoning", start, ACTIONS * XP, {}, [])
    # What the plan pays in all: making the pouches (less the skill's rate it replaced) and gathering the shortfall,
    # as Context._gather will.
    return plan.hours + ctx.gatherer.plan(plan.materials_short).hours


def test_a_slightly_slower_trip_costs_no_more_than_the_trip(monkeypatch):
    """At 3 s an action Alpha pouches are cheapest per unit and in the whole plan. One second more a pouch makes Beta
    pouches cheaper per unit, but Alpha's charms still cost the plan 6 h less: the plan may rise by the second a
    pouch (ACTIONS s), never by switching to the recipe whose charms take far longer to gather."""
    before = _whole_plan_hours(monkeypatch, 3.0)
    after = _whole_plan_hours(monkeypatch, 4.0)
    assert after - before <= ACTIONS * 1.0 / 3600 + 1e-6
