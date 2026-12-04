"""Build data/recipe_unlocks.json: recipes a player has to learn before making them, beyond any level.

Usage: python scripts/build_recipe_unlocks.py

The combination potions (the wiki's Combination potions page and its table): each is bought once from the Recipe
Shop in Prifddinas' Meilyr district for coins; nine first need an unreadable page found in Daemonheim (or bought
there for Dungeoneering tokens). The holy aggroverload is learned from an item instead (the Orthen dig site's
recipe), hand-written below. The planner reads which a player has from the game's "Potion Mixer Master"
achievements (rune_advisor.recipe_unlocks).

Data: RuneScape Wiki, CC BY-NC-SA 3.0.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from rune_advisor.http import CachedClient  # noqa: E402
from rune_advisor.sources import wiki  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "src/rune_advisor/data/recipe_unlocks.json"
TABLE = "Template:Combination Potions table"
NAME = re.compile(r"\{\{plinkt\|([^}|]+)")
PRICE = re.compile(r"\{\{Coins\|(\d+)\}\}")
# Learned by reading an item, not bought (the potion's own page).
ITEMS = {"Holy aggroverload": "Holy aggroverload recipe"}
WITH = re.compile(r"unlocked with ([a-z' ]+)\)")  # the table's note: learned together with another recipe


def wikitext(client: CachedClient, page: str) -> str:
    data = client.get_json(wiki.API, params={"action": "parse", "page": page, "prop": "wikitext", "format": "json",
                                             "redirects": 1}, ttl=7 * 24 * 3600)
    return data.get("parse", {}).get("wikitext", {}).get("*", "")


def rows(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in text.split("\n|-")[1:]:
        name = NAME.search(row)
        cells = row.split("\n|")
        if not name or len(cells) < 10:
            continue
        unlock = cells[9]  # the "Unlock" column: the shop's price, and the page where one is needed
        price = PRICE.search(unlock)
        entry: dict = {"level": int(cells[2].strip())}
        if other := WITH.search(unlock):
            entry["with"] = other.group(1).strip().capitalize()
        elif price:
            entry["coins"] = int(price.group(1))
        if "Unreadable page" in unlock:
            entry["page"] = True
        if item := ITEMS.get(name.group(1)):
            entry["item"] = item
        if len(entry) > 1:
            out[name.group(1)] = entry
    return out


def main() -> None:
    found = rows(wikitext(CachedClient(), TABLE))
    pages = sum(1 for e in found.values() if e.get("page"))
    print(f"{len(found)} recipes to learn, {pages} needing an unreadable page, "
          f"{sum(e.get('coins', 0) for e in found.values()):,} coins in all")
    OUT.write_text(json.dumps({
        "source": "https://runescape.wiki/w/Combination_potions (CC BY-NC-SA 3.0)",
        # The Unreadable page page: a page is a random recipe the player has not found yet (the first is always the
        # super melee potion); the Daemonheim reward shop sells one for Dungeoneering tokens.
        "page_item": "Unreadable page",
        "recipes": found}, indent=1) + "\n")


if __name__ == "__main__":
    main()
