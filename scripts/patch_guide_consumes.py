#!/usr/bin/env python3
"""What a guide's training row uses up each hour where the guide only quotes xp: hand-written `consumes` for
wiki_rates.json rows, so the planner costs the supplies (cost.consuming_row). Re-run after the table is
re-extracted (idempotent).

    uv run python scripts/patch_guide_consumes.py
"""

from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "src" / "rune_advisor" / "data"
# (skill, method): ({item: per hour}, where the figure comes from)
CONSUMES = {
    # A thrown chinchompa is gone. Chinchompas attack every 4 ticks (2.4 s): 1,500 an hour of unbroken combat,
    # ASSUMED (the guide's 702k xp/h AFK figure says nothing of the count). Without this the row was free, and a
    # level 60 account with no ranged weapon reached 99 Ranged in 20 hours.
    ("Ranged", "Abyss (red chinchompa)"): ({"Red chinchompa": 1500},
                                           "one thrown per 4-tick attack, unbroken combat ASSUMED"),
    # The guide's 200,000-550,000 xp an hour is 4,000 gems an hour at both ends (sapphires at 50 xp, dragonstones
    # at 137.5). The row's middle figure is taken as half rubies, half diamonds (96.25 xp a gem, ASSUMED). Without
    # this the uncut gems were free and the row set the Crafting rate; the user, 2026-12-05: the xp an hour is
    # real, but mining the gems takes longer than the cutting pays.
    ("Crafting", "Cutting gems"): ({"Uncut ruby": 2000, "Uncut diamond": 2000},
                                   "4,000 gems an hour from the guide's range; the ruby / diamond mix ASSUMED"),
}


def main() -> int:
    path = DATA / "wiki_rates.json"
    rows = json.loads(path.read_text())
    done = 0
    for r in rows:
        if (hit := CONSUMES.get((r["skill"], r["method"]))) is not None:
            r["consumes"], r["consumes_note"] = hit
            done += 1
    path.write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    print(f"{done} of {len(CONSUMES)} rows given what they use up")
    return 0 if done == len(CONSUMES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
