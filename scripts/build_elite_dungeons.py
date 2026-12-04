"""Build data/elite_dungeons.json: what is inside each of the three Elite Dungeons that are run from the door
(Temple of Aminishi, Dragonkin Laboratory, The Shadow Reef), and what the wiki's solo money making guide for a
full run assumes and uses up.

Usage: python scripts/build_elite_dungeons.py

Per dungeon: its three bosses in the order they are met, the pool its mini-bosses are drawn from and its ordinary
monsters (the "Monsters" galleries of the dungeon's page, each name matched to the drop tables' page name), and the
guide's runs an hour, recommended levels, weapon tier and inputs a run. The planner rates anything inside a dungeon
as a share of a run (rune_advisor.elite_dungeons), never as a monster to walk up to.

The Zamorakian Undercity is left out: its boss is reached without clearing the dungeon.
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

DATA = Path(__file__).resolve().parent.parent / "src/rune_advisor/data"
OUT = DATA / "elite_dungeons.json"
# Dungeon page -> (its money making guide's page, the quest its door wants: the dungeon pages' own statements).
DUNGEONS = {
    "Temple of Aminishi": ("Money making guide/Completing ED1 - Temple of Aminishi (Solo)", ["Impressing the Locals"]),
    "Dragonkin Laboratory": ("Money making guide/Completing ED2 - Dragonkin Laboratory", []),
    "The Shadow Reef": ("Money making guide/Completing ED3 - Shadow Reef", []),
}
GALLERY = re.compile(r"===\s*(Mobs|Minibosses|Bosses)\s*===\s*<gallery>(.*?)</gallery>", re.S)
LINK = re.compile(r"\[\[([^|\]]+)(?:\|[^\]]*)?\]\]")
REQ = re.compile(r"\{\{mmgreq\|([A-Z][a-z]+)\|(\d+)")
WEAPON_TIER = re.compile(r"txt=T(\d+)\+ \w+ weapons?")


def wikitext(client: CachedClient, page: str) -> str:
    data = client.get_json(wiki.API, params={"action": "parse", "page": page, "prop": "wikitext", "format": "json",
                                             "redirects": 1}, ttl=7 * 24 * 3600)
    return data.get("parse", {}).get("wikitext", {}).get("*", "")


def names_in(gallery: str) -> list[str]:
    """The monster each gallery line shows: its link's page, else the caption up to ", level"."""
    out = []
    for line in gallery.strip().splitlines():
        caption = line.split("|", 1)[1] if "|" in line else ""
        link = LINK.search(caption)
        name = link.group(1) if link else re.split(r",\s*level", caption)[0]
        if name := name.strip():
            out.append(name)
    return out


def resolve(name: str, dungeon: str, known: dict[str, str]) -> str | None:
    """The drop tables' page for a gallery name: as written, or with the dungeon's (or the shared) qualifier."""
    base = re.sub(r"\s*\([^)]*\)$", "", name)  # a page the tables keep under the shared qualifier
    for candidate in (f"{name} ({dungeon})", f"{name} (Elite Dungeons)", f"{base} (Elite Dungeons)", name, f"The {name}"):
        if candidate.lower() in known:
            return known[candidate.lower()]
    return None


def number(text: str) -> float:
    """A guide's quantity: a number or a plain fraction ("10/6")."""
    a, _, b = (text or "0").partition("/")
    try:
        return float(a) / float(b) if b else float(a)
    except ValueError:
        return 0.0


def guide(text: str) -> dict:
    """Runs an hour, recommended levels, the weapon tier asked for and the inputs a run from a guide's Mmgtable."""
    params = dict(re.findall(r"^\|\s*(\w+)\s*=\s*(.*?)\s*$", text, re.M))
    kph = number(params.get("kph"))
    levels: dict[str, int] = {}
    for skill, level in REQ.findall(text.split("|Item", 1)[0]):
        levels[skill] = max(levels.get(skill, 0), int(level))
    inputs = {}
    for key, item in params.items():
        if (m := re.fullmatch(r"Input(\d+)", key)) and item != "Coins" and kph:
            n = number(params.get(f"Input{m.group(1)}num"))
            hourly = params.get(f"Input{m.group(1)}isph", "").lower().startswith("y")
            inputs[item] = round(n / kph if hourly else n, 4)
    tier = WEAPON_TIER.search(text)
    return {"runs_per_hour": kph, "recommended": levels, "weapon_tier": int(tier.group(1)) if tier else None,
            "inputs_per_run": inputs}


def main() -> None:
    client = CachedClient()
    sources = json.loads((DATA / "drop_tables.json").read_text())
    known = {n.lower(): n for n in [*sources["sources"], *sources["monsters"]]}
    dungeons, missing = {}, []
    for name, (guide_page, quests) in DUNGEONS.items():
        text = wikitext(client, name)
        groups = {kind.lower(): names_in(body) for kind, body in GALLERY.findall(text)}
        entry = {"quests": quests, "guide": guide_page, **guide(wikitext(client, guide_page))}
        for kind in ("bosses", "minibosses", "mobs"):
            found = []
            for n in groups.get(kind, []):
                page = resolve(n, name, known)
                if page is None:
                    missing.append(f"{name}: {n}")
                elif page not in found:
                    found.append(page)
            entry[kind] = found
        dungeons[name] = entry
        print(f"{name}: {len(entry['bosses'])} bosses, {len(entry['minibosses'])} mini-bosses, {len(entry['mobs'])} "
              f"monsters; {entry['runs_per_hour']:g} runs/h, tier {entry['weapon_tier']}, {entry['recommended']}")
    if missing:
        print("not in the drop tables (left out):", "; ".join(missing))
    OUT.write_text(json.dumps({
        "source": "https://runescape.wiki dungeon pages and money making guides (CC BY-NC-SA 3.0)",
        # The Elite Dungeons page: four random mini-bosses a run; story mode's enemies have half the life points and
        # deal a tenth of the damage, and in these three dungeons drop nothing but the bosses' lore books.
        "minibosses_per_run": 4,
        "story_mode": {"life": 0.5, "damage": 0.1, "drops": "lore books only"},
        "dungeons": dungeons}, indent=1) + "\n")


if __name__ == "__main__":
    main()
