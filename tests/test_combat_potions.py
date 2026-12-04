"""Combat potions made for a fight (the user, 2026-12-04: supreme overloads at the bogolins are worth it, and the
Herblore xp of making them counts): a "with <potion>" twin of a combat spot uses the potion up by the hour, and
the planner takes it where the kills pay for the making, net of what the Herblore xp is worth."""

from __future__ import annotations

import pytest

from rune_advisor import consumables
from rune_advisor.cost import CostModel
from rune_advisor.mechanics import combat
from rune_advisor.models import Achievement, PlayerState, Skill
from rune_advisor.recommend import gathering
from rune_advisor.recommend.base import POTION_XP_SKILLS, Context
from rune_advisor.recommend.materials import MaterialRun
from rune_advisor.xp import xp_at

COMBAT = ["Attack", "Strength", "Defence", "Hitpoints", "Ranged", "Magic", "Necromancy", "Prayer"]


def _player(herblore: int = 99, learned: tuple[str, ...] = ("Supreme overload potion",), bank: dict | None = None,
            level: int = 90) -> PlayerState:
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, level, xp_at(s, level)) for s in COMBAT}
    p.skills["Herblore"] = Skill("Herblore", herblore, xp_at("Herblore", herblore))
    p.achievements["Potion Mixer Master I"] = Achievement("Potion Mixer Master I", 25, False, requirements=[
        {"kind": "varTotal", "description": d, "complete": d in learned}
        for d in ("Supreme overload potion", "Supreme strength potion", "Supreme ranging potion", "Supreme magic potion")])
    p.achievements["Potion Mixer Master II"] = Achievement("Potion Mixer Master II", 10, False, requirements=[
        {"kind": "varTotal", "description": "Elder overload potion", "complete": "Elder overload potion" in learned}])
    p.inventories["BANK"] = {"Havensilver halberd +2": 1, "Noxious scythe": 1, **(bank or {})}
    return p


def test_the_form_herblore_makes():
    assert combat.potion_form("Supreme overload potion") == ("Supreme overload potion (6)", 6)
    assert combat.potion_form("Overload") == ("Overload (3)", 3)  # the four-dose one is a decant
    assert combat.potion_form("Extreme strength") == ("Extreme strength (3)", 3)
    assert combat.potion_form("Supreme overload potion", _player(learned=())) is None  # recipe not bought
    assert combat.potion_form("Supreme overload potion", _player(herblore=97)) is None
    assert combat.potion_form("Elder overload potion", _player(120)) is None


def test_what_a_player_could_make_for_a_fight():
    static, decaying = combat.makeable_potions(_player())
    assert static == ["Supreme overload potion"]  # the strongest that holds, once: it covers every style
    assert "Extreme strength" in decaying and "Extreme ranging" in decaying
    assert combat.makeable_potions(_player(learned=()))[0] == ["Overload"]
    assert combat.makeable_potions(_player(herblore=20, level=40)) == [["Magic potion", "Necromancy potion", "Ranging potion", "Strength potion"]]
    assert combat.makeable_potions(_player(herblore=1, level=40)) == []
    # One already counted as drunk (a stock in the bank, or listed) is in the plain rates: no twin of it.
    stocked = _player(bank={"Supreme overload potion (6)": 100})
    assert ["Supreme overload potion"] not in combat.makeable_potions(stocked)


def test_a_spot_gets_a_twin_that_uses_the_potion_up():
    p = _player()
    plain = {(r["skill"], r["method"]): r for r in combat.method_rows(p)}
    assert not any(r.get("potion") for r in plain.values())
    twins = [r for r in consumables.combat_rows(p) if r["combat_potion"] == "Supreme overload potion"]
    assert twins
    for t in twins:
        base = plain[t["base_skill"], t["base_method"]]
        assert t["method"] == f"{base['method']} with supreme overload potion"
        assert t["xp_per_hour"] > base["xp_per_hour"]
        # A dose every six minutes from a six-dose flask.
        assert t["consumes"] == {"Supreme overload potion (6)": pytest.approx(10 / 6)}
        assert t["recipe"]["variants"][0]["materials"] == [["Supreme overload potion (6)", pytest.approx(1 / 6)]]
    # In the cost model a "Melee" spot's twin is offered to each melee skill, apart from the plain rates.
    cost = CostModel.default(player=p, extra_methods=combat.method_rows(p) + consumables.combat_rows(p))
    for skill in ("Attack", "Strength", "Defence"):
        assert any(r.get("combat_potion") for r in cost.boosted_methods(skill, 90))
        assert not any(r.get("combat_potion") for r in cost.wiki_rows.get(skill, []))


def test_herblore_xp_counts_at_its_standing_value(monkeypatch):
    ctx = Context(player=_player(), cost=CostModel.default(use_wiki=False))
    monkeypatch.setattr(Context, "standing_xp_value", lambda self, skill: {"Herblore": 10e-6}.get(skill, 5e-6))
    src = gathering.Source("craft", "make with Herblore", 0.1, xp_per_unit={"Herblore": 5000, "Farming": 2000})
    g = gathering.Gatherer(ctx)
    assert g.net_cost(src) == pytest.approx(0.1)  # no joint plan wants the xp
    # Made for a fight: the Herblore xp is 0.05 h of the player's own Herblore training; the herbs' Farming xp isn't counted.
    assert POTION_XP_SKILLS == {"Herblore"}
    assert g.net_cost(src, POTION_XP_SKILLS) == pytest.approx(0.05)
    # Never below a tenth of the cost, and a joint plan's own value wins where it is higher.
    rich = gathering.Source("craft", "make with Herblore", 0.1, xp_per_unit={"Herblore": 50000})
    assert g.net_cost(rich, POTION_XP_SKILLS) == pytest.approx(gathering.MIN_NET_SHARE * 0.1)
    ctx.wanted = {"Herblore": 15e-6}
    assert g.net_cost(src, POTION_XP_SKILLS) == pytest.approx(0.1 - 5000 * 15e-6)


def test_the_standing_value_is_the_whole_plan_per_xp(monkeypatch):
    from rune_advisor.recommend import plans
    from rune_advisor.recommend.tracks import free_xp

    p = _player(herblore=96)
    ctx = Context(player=p, cost=CostModel.default(use_wiki=False), skill_weights={"Herblore": 0.5})
    monkeypatch.setattr(plans, "goal_levels", lambda c: {"Herblore": 99})
    room = xp_at("Herblore", 99) - p.xp("Herblore")
    seen = []

    def hours(c, skill, xp, goals=None):
        seen.append((skill, xp))
        assert c.standing_xp_value("Farming") == 0.0  # a plan being valued can't start another valuation
        return 100.0

    monkeypatch.setattr(free_xp, "training_hours", hours)
    assert ctx.standing_xp_value("Herblore") == pytest.approx(100.0 / room * 0.5)
    assert ctx.standing_xp_value("Herblore") == pytest.approx(100.0 / room * 0.5) and seen == [("Herblore", room)]
    assert ctx.standing_xp_value("Prayer") == 0.0  # nothing left to unlock: worth nothing


def test_a_twin_reads_as_the_activity_not_a_recipe():
    run = MaterialRun("Bogolins with supreme overload potion", "Bogolins", 95, 95, 900000.0,
                      needs=[("Supreme overload potion (6)", 16, 20)])
    assert run.describe() == ["Bogolins with supreme overload potion (~900,000 xp/h), using 16 Supreme overload potion (6) (have 20)"]
    made = MaterialRun("Extreme magic (3)", "Extreme magic (3)", 5, 5, 1000.0, needs=[("Super magic potion (3)", 5, 5)])
    assert made.describe()[0].startswith("Extreme magic (3): make 5 Extreme magic (3)")
