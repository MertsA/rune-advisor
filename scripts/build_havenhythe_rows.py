#!/usr/bin/env python3
"""Hand-written training rows for Havenhythe's supply-limited methods (solver-backlog "Havenhythe follow-ups"), left
out until their inputs had a source. Re-run after wiki_rates.json is re-extracted (idempotent: rows it wrote before
are replaced).

Each row is a recipe the planner times itself (mechanics/processing.timed_row: the recipe's xp over its ticks and
trips), and an ironman's level plan takes it only where it is cheapest counting the gathering of what it uses up
(Context._cheapest_to_gather), so a fast row fed by slow supplies doesn't take over a plan. The figure written on
the row (`xp_per_hour_low`) is the recipe alone with no trips, for a model with no player behind it.

- Wolf statues (small, medium, large): furniture from essence lumps, chunks and slabs; the plans come from Inanna
  after Heralds of Crimson (Wolf statue (small) page). Recipes from the catalogue.
- Colossi statue: ten exalted essence slabs; the plans are One Ten-Thousandth of a Milly's reward (Colossi statue
  page).
- Apex hide armour, one row a piece: made from apex leather and sinew and upgraded to + 5, every step's xp, ticks
  and materials summed from the catalogue (the chain is the method: each upgrade uses the piece before it). The
  adorned set (Tailor's display) isn't a row: its ticks aren't on the page.

Not rows: bog lights (Bogolin glow orb), swamp braziers (Hardened knot) and the Fenmoor totems ('Perfect' petrified
log): their inputs have no source yet.

    uv run python scripts/build_havenhythe_rows.py
"""

from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "src" / "rune_advisor" / "data"
SECTION = "Hand-written (Havenhythe)"
TICK = 0.6
STATUES = {"Wolf statue (small)": "Heralds of Crimson", "Wolf statue (medium)": "Heralds of Crimson",
           "Wolf statue (large)": "Heralds of Crimson", "Colossi statue": ""}
STATUE_ACHIEVEMENTS = {"Colossi statue": "One Ten-Thousandth of a Milly"}
APEX = ["Apex hide cowl", "Apex hide body", "Apex hide vambraces", "Apex hide chaps", "Apex hide boots"]
UPGRADES = 5


def _catalogue() -> dict[str, dict]:
    cat = json.loads((DATA / "recipe_catalogue.json").read_text())
    rows = cat.get("recipes", cat) if isinstance(cat, dict) else cat
    rows = rows if isinstance(rows, list) else list(rows.values())
    return {r["output"]: r for r in rows if r.get("output") and r.get("xp") and not r.get("conversion")}


def _row(skill: str, method: str, level: int, xp: float, ticks: float, materials, quote: str, **extra) -> dict:
    output = extra.pop("output", None) or method
    return {"skill": skill, "method": method, "level_min": level, "level_max": None,
            "xp_per_hour_low": round(xp * 3600 / (ticks * TICK)), "xp_per_hour_high": None, "requirements": "",
            "afk": False, "boosted": False, "solo": True, "regular_training": True, "suspicious": False,
            "bought_supplies": True, "figure": "typical", "section": SECTION, "hand": True, "quote": quote,
            "source": "https://runescape.wiki/w/Havenhythe", **extra,
            "recipe": {"output": output, "match": "hand",
                       "variants": [{"output_qty": 1, "xp": xp, "ticks": ticks, "materials": materials}]}}


def rows() -> list[dict]:
    cat = _catalogue()
    out = []
    for name, quest in STATUES.items():
        r = cat[name]
        extra = {"requirements": quest} if quest else {}
        if name in STATUE_ACHIEVEMENTS:
            extra["needs_achievement"] = STATUE_ACHIEVEMENTS[name]
        row = _row("Construction", f"Furniture workbench: {name}", int(r["level"]), r["xp"], r["ticks"],
                   r["materials"], f"{r['xp']:g} xp from {', '.join(f'{q:g} {m}' for m, q in r['materials'])} "
                   f"in {r['ticks']:g} ticks (the catalogue)", **extra)
        row["recipe"]["output"] = name  # the catalogue's own recipe: timed_row finds it by output
        out.append(row)
    for piece in APEX:
        steps = [cat[piece]] + [cat[f"{piece} + {k}"] for k in range(1, UPGRADES + 1)]
        made = {piece} | {f"{piece} + {k}" for k in range(1, UPGRADES + 1)}
        xp = sum(s["xp"] for s in steps)
        ticks = sum(s["ticks"] for s in steps)
        mats: dict[str, float] = {}
        for s in steps:
            for m, q in s["materials"]:
                if m not in made:
                    mats[m] = mats.get(m, 0.0) + q
        level = max(int(s["level"]) for s in steps)
        target = f"{piece} + {UPGRADES}"
        out.append(_row("Crafting", f"Tailoring: {piece} to + {UPGRADES}", level, xp, ticks, sorted(mats.items()),
                        f"{piece} made and upgraded to + {UPGRADES}: {xp:,.0f} xp in {ticks:,.0f} ticks over "
                        f"{len(steps)} steps (the catalogue)", output=f"{target} (made from leather)"))
    return out


def main() -> int:
    path = DATA / "wiki_rates.json"
    data = json.loads(path.read_text())
    kept = [r for r in data if r.get("section") != SECTION]
    new = rows()
    path.write_text(json.dumps(kept + new, indent=1, ensure_ascii=False))
    print(f"{len(data) - len(kept)} old rows replaced by {len(new)}:")
    for r in new:
        print(f"  {r['skill']:12} {r['level_min']:3}  {r['xp_per_hour_low']:>10,}  {r['method']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
