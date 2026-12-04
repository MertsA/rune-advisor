"""Recipes a player has to learn before making them (data/recipe_unlocks.json, scripts/build_recipe_unlocks.py).

The combination potions: each recipe is bought once from the Recipe Shop in Prifddinas' Meilyr district (100,000 to
1,500,000 coins, no level asked), and nine first need an unreadable page from Daemonheim. Before 2026-12-04 the
planner treated every one of them as known: an account could train on supreme overloads or be costed elder
overloads with nothing paid for the recipe.

Which a player has: the game's "Potion Mixer Master" achievements test one flag a recipe, so the export carries
them. An export without those achievements can't say, and then nothing is assumed locked. `recipes_unlocked = [...]`
under the player's boosts names ones the export doesn't cover (the holy aggroverload, learned from an item with no
flag known) or gets wrong.

A page is a random recipe the player has not found yet, so a particular one takes (pages left + 1) / 2 pages on
average; found pages whose recipe is not bought yet aren't exported, so every locked page recipe counts as not found.
"""

from __future__ import annotations

import json
import re
from functools import cache

from . import datapkg
from .models import PlayerState

DATA = "recipe_unlocks.json"
ACHIEVEMENTS = ("Potion Mixer Master I", "Potion Mixer Master II")
_DOSES = re.compile(r"\s*\(\d\)(?: \(unfinished\))?$")


@cache
def data() -> dict:
    path = datapkg.path(DATA)
    return json.loads(path.read_text()) if path.is_file() else {"recipes": {}, "page_item": "Unreadable page"}


def _key(name: str) -> str:
    return name.lower().removesuffix(" potion")


@cache
def _by_key() -> dict[str, str]:
    return {_key(name): name for name in data()["recipes"]}


def recipe_for(output: str) -> str | None:
    """The recipe to learn before making this item ("Elder overload potion (6)" -> "Elder overload potion")."""
    return _by_key().get(_key(_DOSES.sub("", output)))


def known(player: PlayerState) -> dict[str, bool] | None:
    """{recipe: learned} from the export's achievement tests; None when the export has neither achievement."""
    cached = player.__dict__.get("_recipe_unlocks")
    if cached is not None:
        return cached or None
    out: dict[str, bool] = {}
    for title in ACHIEVEMENTS:
        a = player.achievements.get(title)
        if a is None:
            continue
        for req in a.requirements or ():
            if name := _by_key().get(_key(req.get("description") or "")):
                out[name] = bool(a.completed or req.get("complete"))
    if out:
        for name in getattr(player, "boosts", None) and player.boosts.get("recipes_unlocked") or ():
            if full := _by_key().get(_key(str(name))):
                out[full] = True
        for name, entry in data()["recipes"].items():  # learned together with another, or from an item
            if name not in out:
                out[name] = bool(out.get(entry.get("with") or "", False))
    player.__dict__["_recipe_unlocks"] = out
    return out or None


def locked(player: PlayerState, output: str) -> str | None:
    """The recipe the player has yet to learn to make `output`; None when none is needed, it is learned, or the
    export can't say."""
    name = recipe_for(output)
    if name is None:
        return None
    state = known(player)
    if state is None or state.get(name):
        return None
    return data()["recipes"][name].get("with") or name


def cost(player: PlayerState, name: str) -> tuple[int, dict[str, float]]:
    """(coins, {item: how many}) to learn a recipe: the shop's price, and the pages a page recipe is expected to
    take or the item it is read from."""
    entry = data()["recipes"].get(name) or {}
    items: dict[str, float] = {}
    if entry.get("page"):
        state = known(player) or {}
        left = sum(1 for n, e in data()["recipes"].items() if e.get("page") and not state.get(n))
        items[data().get("page_item", "Unreadable page")] = (max(1, left) + 1) / 2
    if entry.get("item"):
        items[entry["item"]] = 1
    return int(entry.get("coins") or 0), items


def grant(player: PlayerState, names) -> None:
    """Mark recipes learned on a player copy (a what-if): its achievement tests, which copies of it keep."""
    want = {_key(n) for n in names}
    for title in ACHIEVEMENTS:
        a = player.achievements.get(title)
        for req in (a.requirements if a else ()) or ():
            if _key(req.get("description") or "") in want:
                req["complete"] = True
    player.__dict__.pop("_recipe_unlocks", None)
