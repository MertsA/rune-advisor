#!/usr/bin/env python3
"""Give the Construction guide's contract rows what a contract uses up. Hand-written from the wiki's Construction
Contracts page; re-run after wiki_rates.json is re-extracted (idempotent).

The guide quotes xp an hour per plank type and says nothing of the planks, so the planner took an ironman from
Construction 60 to 99 in 24 hours with no plank cut. The page gives a contract's xp (15,000, plus each plank's own
building xp) and each furniture piece's planks (4 to 10); how many pieces a contract asks for varies, so the planks
a contract takes are ASSUMED (PLANKS_PER_CONTRACT). Nails, cloth and candles are left out (pennies beside the
planks), as is the unstated bonus for better planks. The fastest rows are for the master constructor's outfit's
teleports: they need the outfit. The guide has eternal planks with the outfit only: rows for the other two ways of
travelling are added at the mahogany rows' ratios (ASSUMED), and the mahogany rows lose their "to level 100" (the
guide's band; nothing in the game ends them there, and they use a quarter of the planks plain furniture does).

    uv run python scripts/build_contract_rows.py
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "src" / "rune_advisor" / "data"
SOURCE = "https://runescape.wiki/w/Construction_Contracts"
CONTRACT_XP = 15_000
PLANKS_PER_CONTRACT = 35  # ASSUMED: about five pieces of furniture at seven planks
PLANK_XP = {"plank": ("Plank", 28), "oak plank": ("Oak plank", 60), "teak plank": ("Teak plank", 90),
            "mahogany plank": ("Mahogany plank", 140), "eternal plank": ("Eternal plank", 520)}
OUTFIT = "Master constructor's outfit"
ROW = re.compile(r"^Construction Contracts \((.+?), (.+)\)$")


def main() -> int:
    path = DATA / "wiki_rates.json"
    rows = json.loads(path.read_text())
    done = 0
    for r in rows:
        m = ROW.match(r["method"]) if r["skill"] == "Construction" else None
        if not m or m.group(1) not in PLANK_XP:
            continue
        plank, xp = PLANK_XP[m.group(1)]
        r["recipe"] = {"output": f"Construction contract ({plank.lower()}s)", "match": "hand", "source": SOURCE,
                       "variants": [{"output_qty": 1, "xp": CONTRACT_XP + PLANKS_PER_CONTRACT * xp, "ticks": None,
                                     "materials": [[plank, PLANKS_PER_CONTRACT]]}]}
        r["review_note"] = (f"a contract: {CONTRACT_XP:,} xp + {PLANKS_PER_CONTRACT} {plank.lower()}s at {xp} xp "
                            f"(planks a contract ASSUMED)")
        if "outfit" in m.group(2):
            r["needs_item"] = OUTFIT
        if plank == "Mahogany plank":
            r["level_max"] = None
        done += 1
    by_name = {r["method"]: r for r in rows if r["skill"] == "Construction"}
    outfit = by_name["Construction Contracts (eternal plank, master constructor's outfit)"]
    mahogany = by_name["Construction Contracts (mahogany plank, master constructor's outfit)"]["xp_per_hour_low"]
    added = 0
    for travel in ("lodestone travel", "instant teleports"):
        name = f"Construction Contracts (eternal plank, {travel})"
        if name in by_name:
            continue
        share = by_name[f"Construction Contracts (mahogany plank, {travel})"]["xp_per_hour_low"] / mahogany
        row = {**outfit, "method": name, "xp_per_hour_low": round(outfit["xp_per_hour_low"] * share, -3),
               "requirements": "", "quote": "", "hand": True,
               "review_note": outfit["review_note"] + f"; the outfit row's rate x {share:.2f}, the share {travel} "
                                                      "has of it with mahogany planks (ASSUMED)"}
        row.pop("needs_item", None)
        rows.insert(rows.index(outfit), row)
        added += 1
    print(f"{added} eternal plank rows added")
    path.write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    print(f"{done} contract rows given a recipe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
