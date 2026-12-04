#!/usr/bin/env python3
"""Give the pay-to-play Prayer guide's rows what they use up and what they need, and add the plain methods the
guide leaves out. Hand-written from the wiki's bone, Chaos Temple (Wilderness), Powder of burials, Ectofuntus and
Bonecrusher pages; re-run after wiki_rates.json is re-extracted (idempotent).

The guide's table quotes xp an hour for bones nobody is assumed to lack, at altars it names in a word ("Elite
Wilderness achievements"). Without a recipe the planner took a level 10 account from Prayer 10 to 31 in a minute at
the Chaos altar's 1.2m xp an hour. Each bone row gets a recipe (the bone, a bucket of slime at the Ectofuntus, the
powder's share), xp a bone = the bone's buried xp x the place's multiplier, and a requirement the planner can check.

    uv run python scripts/build_prayer_rows.py
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "src" / "rune_advisor" / "data"
SOURCE = "https://runescape.wiki/w/Pay-to-play_Prayer_training"

# Prayer xp for burying one (the wiki's item pages).
BONE_XP = {"Bones": 4.5, "Big bones": 15, "Baby dragon bones": 30, "Dragon bones": 72, "Dragonkin bones": 160,
           "Dinosaur bones": 170, "Frost dragon bones": 180}
# (pattern in the method, xp multiplier, extra materials a bone, requirement text, achievement that must be done)
PLACES = [
    (r"Chaos altar \(Elite Wilderness", 3.5, {}, "Elite Wilderness achievements", "Wilderness Set Tasks - Elite"),
    (r"Powder of burials", 3.5, {"Powder of burials": None}, "Powder of burials", None),  # one powder: 30 minutes
    (r"Fort Forinthry chapel", 3.0, {}, None, None),  # fort.adjust_row scales it to the player's Chapel
    (r"gilded altar", 3.5, {}, "Gilded altar in a player-owned house (75 Construction)", None),
    (r"Ectofuntus", 4.0, {"Bucket of slime": 1}, "Ghosts Ahoy (ectophial)", None),
]
# Requirement texts the planner could not check, with what the wiki says each takes.
REQUIREMENTS = {
    "Bonecrusher; Dragon Rider amulet": "Bonecrusher (21 Dungeoneering); Dragon Rider amulet (One of a Kind)",
    "Bonecrusher; auto-sanctifier (70 Invention)": "Bonecrusher (21 Dungeoneering); auto-sanctifier (70 Invention)",
    "Hefin Clan (Prifddinas)": "Hefin Clan (Prifddinas); Plague's End",
}
FROST_DRAGONS = "85 Dungeoneering"  # the Asgarnian Ice Dungeon's resource dungeon
BURIED_PER_HOUR = 5_600  # the free-to-play guide's burying rate
ALTAR_PER_HOUR = 1_400  # Chaos Temple page: "roughly 1,400 bones an hour" banking with Simon
ALTAR_BASE = 1.5  # the Chaos altar for anyone: +50%


def recipe(output: str, xp: float, materials: dict[str, float]) -> dict:
    return {"output": output, "match": "hand", "source": SOURCE,
            "variants": [{"output_qty": 1, "xp": round(xp, 2), "ticks": None,
                          "materials": [[i, n] for i, n in materials.items()]}]}


def added(method: str, bone: str, per_hour: int, mult: float, note: str) -> dict:
    xp = BONE_XP[bone] * mult
    return {"skill": "Prayer", "method": method, "level_min": 1, "level_max": None,
            "xp_per_hour_low": round(xp * per_hour), "xp_per_hour_high": None, "requirements": "",
            "afk": False, "boosted": False, "solo": True, "regular_training": True, "suspicious": False,
            "bought_supplies": True, "figure": "typical", "section": "Hand-written", "hand": True,
            "quote": note, "source": SOURCE, "recipe": recipe(f"{bone} ({method})", xp, {bone: 1})}


def main() -> None:
    path = DATA / "wiki_rates.json"
    rows = [r for r in json.loads(path.read_text()) if not (r.get("skill") == "Prayer" and r.get("hand"))]
    catalogue = {r["output"]: r for r in json.loads((DATA / "recipe_catalogue.json").read_text())["recipes"]
                 if r.get("skill") == "Prayer"}
    done = 0
    for r in rows:
        if r.get("skill") != "Prayer":
            continue
        method = r["method"]
        r["requirements"] = REQUIREMENTS.get(r.get("requirements") or "", r.get("requirements") or "")
        if "frost dragons" in method and FROST_DRAGONS not in r["requirements"]:
            r["requirements"] += f"; {FROST_DRAGONS}"
        bone = next((b for b in sorted(BONE_XP, key=len, reverse=True) if b.lower() in method.lower()), None)
        place = next((p for p in PLACES if re.search(p[0], method)), None)
        if bone and place and not method.startswith(("Bonecrusher", "Killing")):
            _, mult, extra, req, achievement = place
            xp = BONE_XP[bone] * mult
            per_hour = (r.get("xp_per_hour_low") or r.get("xp_per_hour_high")) / xp
            materials = {bone: 1, **{i: (n if n is not None else 2 / per_hour) for i, n in extra.items()}}
            r["recipe"] = recipe(f"{bone} ({method})", xp, materials)
            if req:
                r["requirements"] = req
            if achievement:
                r["needs_achievement"] = achievement
            done += 1
        elif (c := catalogue.get(method.split(" (")[0])) or method == "Blessing extra fine sand" and (c := catalogue.get("Blessed sand")):
            r["recipe"] = recipe(c["output"], c["xp"], {i: n for i, n in c["materials"]})
            done += 1
    extra = []
    for bone in BONE_XP:
        extra.append(added(f"Burying {bone}", bone, BURIED_PER_HOUR, 1.0,
                           "burying: the bone's own xp, at the free-to-play guide's bones an hour"))
        extra.append(added(f"Offering {bone} at Chaos altar", bone, ALTAR_PER_HOUR, ALTAR_BASE,
                           "Chaos Temple (Wilderness): +50% for anyone, roughly 1,400 bones an hour"))
    path.write_text(json.dumps(rows + extra, indent=1, ensure_ascii=False))
    print(f"{done} Prayer rows given a recipe, {len(extra)} added")


if __name__ == "__main__":
    main()
