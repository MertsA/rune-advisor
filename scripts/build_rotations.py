"""Build data/rotations.json: the tuned Revolution bars and their damage curves (mechanics/rotation.py), so the
planner never tunes a bar while planning (slow, and far slower in a browser).

Usage: python scripts/build_rotations.py

One entry per style, weapon form and level at which the style gains an ability: the bar order for short and for
long fights (ability names, for reading) and the percent of ability damage per tick at each rotation.H_GRID
toughness. Re-run after build_abilities.py or any change to the simulator's mechanics; a test checks the file
against a fresh simulation of a few entries.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rune_advisor.mechanics import rotation  # noqa: E402

OUT = ROOT / "src/rune_advisor/data/rotations.json"


def main() -> None:
    out, started = {}, time.time()
    for style, form, conduit in rotation.SETUPS:
        rows, seen = [], None
        levels = sorted({a["level"] for a in rotation.abilities() if a["style"] == style})
        for level in levels:
            ids = rotation.candidate_ids(style, level, form, conduit)
            if not ids or ids == seen:
                continue
            seen = ids
            curve = rotation.live_curve(ids)
            bars = {name: [rotation.abilities()[i]["name"] for i in rotation._best_order(ids, h, rotation.DEFAULT_GAP)]
                    for name, h in (("short", rotation.SHORT_FIGHT), ("long", rotation.LONG_FIGHT))}
            rows.append({"level": level, "curve": [round(c, 3) for c in curve], **bars})
            print(f"{style} {form} conduit={conduit} level {level}: {[round(3 * c) for c in curve]} "
                  f"({time.time() - started:.0f}s)", file=sys.stderr)
        out[rotation.setup_key(style, form, conduit)] = rows
    OUT.write_text(json.dumps({
        "source": "Simulated by mechanics/rotation.py from data/abilities.json (RuneScape Wiki ability records, "
                  "CC BY-NC-SA 3.0)",
        "gap": rotation.DEFAULT_GAP, "toughness": list(rotation.H_GRID), "setups": out}, indent=1))
    print(f"{sum(len(v) for v in out.values())} entries -> {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
