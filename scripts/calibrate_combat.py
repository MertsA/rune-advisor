"""Compare mechanics/combat.py with the money making guides' boss kill rates. A check, not a fit: the combat
model has no multiplier to tune any more (mechanics/rotation.py plays the abilities out).

Usage: python scripts/calibrate_combat.py

For every solo boss guide (data/boss_rates.json) whose boss has combat stats, the model's damage time per kill
(life points / DPS of a typical setup at the guide's gear tier, level 99, best style) is set against the guide's
time per kill. Bosses whose ratio is beyond OUTLIER (life points covering several phases, scripted fights) are
left out.
"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from rune_advisor.drops import GROUP_ACTIVITY, boss_rates  # noqa: E402
from rune_advisor.mechanics import combat  # noqa: E402

OUTLIER = 5.0


def ratios() -> list[tuple[float, str]]:
    out = []
    for name, rows in boss_rates().items():
        m = combat.monster(name)
        solo = [r for r in rows if not GROUP_ACTIVITY.search(r["activity"] or "")]
        if not m or not m.get("life_points") or not solo:
            continue
        r = sorted(solo, key=lambda r: r["kph"])[(len(solo) - 1) // 2]
        dps = max(combat.reference_dps(99, r.get("gear_tier") or 80, m, s) for s in combat.DAMAGE_SKILL)
        ratio = (m["life_points"] / dps) / (3600 / r["kph"])
        if 1 / OUTLIER <= ratio <= OUTLIER:
            out.append((ratio, name))
    return out


def main() -> None:
    rs = sorted(ratios())
    med = statistics.median(r for r, _ in rs)
    print(f"{len(rs)} solo boss guides; model damage time / guide time per kill: median {med:.2f}, "
          f"quartiles {rs[len(rs) // 4][0]:.2f} - {rs[3 * len(rs) // 4][0]:.2f}")
    print("(under 1: the model kills faster than the guide's whole kill, which also holds phases, walking and "
          "banking; over 1: the model is missing damage the guide's setup has)")
    for ratio, name in rs:
        print(f"  {ratio:5.2f}  {name}")


if __name__ == "__main__":
    main()
