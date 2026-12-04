"""Recipes to learn (recipe_unlocks.py) and binding contracts: the user, 2026-12-04, on a dungeon's supplies read
as "no source": overloads are ordinary Herblore, the combination potions want their recipe bought first, and an
Ancient Summoning contract is bound by a kill."""

from __future__ import annotations

from rune_advisor import elite_dungeons as ed
from rune_advisor import recipe_unlocks as ru
from rune_advisor.cost import CostModel
from rune_advisor.mechanics.processing import ASSUMED_KILLS_PER_HOUR, action_seconds
from rune_advisor.models import Achievement, PlayerState, Skill
from rune_advisor.recommend.base import Context
from rune_advisor.recommend.catalogue import _usable, by_output
from rune_advisor.xp import xp_at

SKILLS = ["Attack", "Strength", "Defence", "Hitpoints", "Ranged", "Magic", "Necromancy", "Prayer", "Summoning",
          "Herblore", "Invention", "Slayer", "Farming", "Cooking", "Dungeoneering"]


def _player(level: int = 99, learned: tuple[str, ...] | None = (), **skills: int) -> PlayerState:
    """`learned`: the recipes the Potion Mixer achievements show as bought; None = an export without them."""
    p = PlayerState(name="PlayerOne", members=True, ironman=True)
    p.skills = {s: Skill(s, skills.get(s, level), xp_at(s, skills.get(s, level))) for s in SKILLS}
    if learned is not None:
        tests = [{"kind": "varTotal", "description": d, "complete": d in learned}
                 for d in ("Supreme overload potion", "Overload salve", "Supreme overload salve", "Replenishment potion")]
        p.achievements["Potion Mixer Master I"] = Achievement("Potion Mixer Master I", 25, False, requirements=tests)
        p.achievements["Potion Mixer Master II"] = Achievement("Potion Mixer Master II", 10, False, requirements=[
            {"kind": "varTotal", "description": d, "complete": d in learned}
            for d in ("Spiritual prayer", "Elder overload potion", "Elder overload salve")])
    return p


def _ctx(p: PlayerState) -> Context:
    return Context(player=p, cost=CostModel.default(use_wiki=False))


def test_the_table():
    recipes = ru.data()["recipes"]
    assert recipes["Elder overload potion"] == {"level": 106, "coins": 1200000}
    assert recipes["Overload salve"]["page"] and recipes["Supreme overload salve"]["page"]
    assert sum(1 for e in recipes.values() if e.get("page")) == 9
    assert recipes["Enhanced replenishment potion"]["with"] == "Replenishment potion"
    assert ru.recipe_for("Elder overload potion (6)") == "Elder overload potion"
    assert ru.recipe_for("Elder overload potion (6) (unfinished)") == "Elder overload potion"
    assert ru.recipe_for("Overload (4)") is None and ru.recipe_for("Prayer potion (4)") is None


def test_what_a_player_has_learned():
    p = _player(learned=("Supreme overload potion", "Replenishment potion"))
    assert ru.locked(p, "Supreme overload potion (6)") is None
    assert ru.locked(p, "Elder overload potion (6)") == "Elder overload potion"
    assert ru.locked(p, "Spiritual prayer potion (6)") == "Spiritual prayer potion"  # the test's own wording
    assert ru.locked(p, "Enhanced replenishment potion (6)") is None  # comes with the replenishment potion
    assert ru.locked(_player(), "Enhanced replenishment potion (6)") == "Replenishment potion"
    # An export that doesn't carry the achievements says nothing: nothing is assumed locked.
    assert ru.locked(_player(learned=None), "Elder overload potion (6)") is None
    # A page is a random recipe not found yet: a particular one of nine is the fifth on average.
    coins, items = ru.cost(p, "Overload salve")
    assert coins == 800000 and items == {"Unreadable page": (9 + 1) / 2}  # none of the nine page recipes learned
    ru.grant(p, ["Elder overload potion"])
    assert ru.locked(p, "Elder overload potion (6)") is None


def test_a_locked_recipe_is_no_training_method_but_the_gatherer_costs_learning_it():
    p = _player(120)
    recipe = next(r for r in by_output()["Elder overload potion (6)"] if not r.get("facility"))
    assert not _usable(recipe, p) and _usable(recipe, p, levels=False)
    src = _ctx(p).gatherer.source("Elder overload potion (6)")
    assert "Elder overload potion" in src.recipes and not src.complete
    q = _player(120, learned=("Supreme overload potion", "Elder overload potion"))
    assert _usable(recipe, q)
    assert not _ctx(q).gatherer.source("Elder overload potion (6)").recipes
    # The plan pays for the recipe once, however many flasks.
    ctx = _ctx(p)
    p.inventories["BANK"] = {"Supreme overload potion (6)": 10, "Primal extract": 10, "Clean fellstalk": 10}
    g = ctx.gatherer.plan({"Elder overload potion (6)": 5})
    assert g.coins == 1200000 and not g.short
    assert sum("learn the Elder overload potion recipe" in s for s in g.steps) == 1


def test_overloads_are_ordinary_herblore():
    """No recipe to buy: a player with the level makes them."""
    assert ru.recipe_for("Overload (3)") is None
    assert any(r["skill"] == "Herblore" and r["level"] == 96 for r in by_output()["Overload (3)"])


def test_a_contract_is_bound_by_a_kill():
    recipe = by_output()["Binding contract (ripper demon)"][0]
    assert recipe["kill"] == "Ripper Demon" and recipe["achievement"] == "Dagon Bye"
    assert action_seconds(recipe) == 3600 / ASSUMED_KILLS_PER_HOUR  # was one tick
    p = _player(120)
    assert _usable(recipe, p, levels=False)
    p.achievements["Dagon Bye"] = Achievement("Dagon Bye", 5, False)
    assert not _usable(recipe, p, levels=False)  # the mystery that teaches Ancient Summoning
    assert not _usable(by_output()["Binding contract"][0], p, levels=False)


def test_dungeon_supplies_are_planned_not_refused():
    """The Temple's guide drinks elder overloads and summons a ripper demon. A player who can't make elder
    overloads yet uses the overload they hold; the contract is bound and its scrolls made, nothing is "no source"."""
    p = _player(120, learned=("Supreme overload potion",))
    p.inventories["BANK"] = {"Supreme overload potion (6)": 50, "Binding contract": 100}
    ctx = _ctx(p)
    assert ed._stand_in(ctx, "Elder overload potion (6)", 5) == "Supreme overload potion (6)"
    assert ed._stand_in(ctx, "Rocktail", 5) is None
    hours, note = ed.supply_hours(ctx, "Masuta the Ascended", 10)
    assert "Supreme overload potion (6) for Elder overload potion (6)" in note
    for item in ("Binding contract (ripper demon)", "Ripper Demon scroll (Death From Above)", "overload"):
        assert item not in note.partition("[no source")[2]
    assert "Binding contract (ripper demon)" in note and hours > 0


def test_overloads_as_account_unlocks():
    from rune_advisor import unlocks

    by = unlocks.BY_KEY
    low = _player(90, learned=())
    assert [u.key for u in unlocks.open_unlocks(low) if u.potion] == ["overloads"]  # the tiers come in order
    p = _player(99, learned=())
    assert unlocks.has(p, by["overloads"]) and unlocks.has(p, by["supreme_overloads"]) is False
    assert unlocks.has(_player(99, learned=None), by["supreme_overloads"]) is None  # the export can't say
    got = unlocks.grant(p, by["supreme_overloads"])
    assert unlocks.has(got, by["supreme_overloads"]) and got.boosts["combat_potions"] == ["Supreme overload potion"]
    assert not (p.boosts or {}).get("combat_potions")
    # Measured against the potion before it.
    assert unlocks.with_levels(p, by["supreme_overloads"]).boosts["combat_potions"] == ["Overload"]
