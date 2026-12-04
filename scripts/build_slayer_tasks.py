"""Build data/slayer_tasks.json: what each Slayer Master assigns, from the wiki's per-master assignment tables.

Usage: python scripts/build_slayer_tasks.py

Per master: the points a task pays (full, after Smoking Kills; the Slayer point page), what the master asks of the
player (the Slayer Masters page; hand-written here) and each assignment's amount range, weighting and unlock
requirements (Slayer level, combat level, "toggled on" purchases, anything else as text). The tables are rendered
by the wiki (`Slayer assignment/<Master>`), so the rendered rows are read, not the module behind them.

Left out: Turael and Spria (the wiki has no amounts or weightings for them), the Raptor (points depend on trophies; group and boss assignments), Mandrith (the Wilderness; the
planner sends nobody there by default) and Ling's Arc contracts.

Source: RuneScape Wiki (https://runescape.wiki, CC BY-NC-SA 3.0).
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from rune_advisor.http import CachedClient  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "src/rune_advisor/data/slayer_tasks.json"
API = "https://runescape.wiki/api.php"
# name: (points a task, combat level, Slayer level, quests, the page's master)
MASTERS = {
    "Jacquelyn": (1, 0, 0, [], "Jacquelyn"),
    "Vannaka": (2, 30, 0, [], "Vannaka"),
    "Mazchna": (4, 50, 0, [], "Mazchna"),
    "Chaeldar": (10, 75, 0, ["Lost City"], "Chaeldar"),
    "Sumona": (12, 90, 35, ["Smoking Kills"], "Sumona"),
    "Duradel": (15, 100, 50, ["Shilo Village"], "Duradel"),
    "Kuradal": (18, 110, 75, [], "Kuradal"),
    "Morvran": (20, 120, 85, ["Plague's End"], "Morvran"),
    "Laniakea": (22, 120, 90, [], "Laniakea"),
}
_TAG = re.compile(r"<[^>]+>")
_ICON = re.compile(r'<img[^>]*alt="([^"]*)"[^>]*>')
_LEVEL = re.compile(r"(\d+)\s*\[(Slayer|combat level)\]", re.I)


def _text(cell: str) -> str:
    return html.unescape(_TAG.sub("", cell)).replace("\xa0", " ").strip()


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def tasks(page_html: str) -> list[dict]:
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 6:
            continue
        name, low, high, weight = _text(cells[0]), _text(cells[1]), _text(cells[2]), _text(cells[-1])
        try:
            entry = {"task": name, "min": int(_number(low)), "max": int(_number(high)), "weight": _number(weight)}
        except ValueError:
            continue
        unlock = _text(_ICON.sub(r"[\1]", cells[-2]))
        for level, what in _LEVEL.findall(unlock):
            entry["slayer" if what.lower() == "slayer" else "combat"] = int(level)
        rest = [part.strip() for part in _LEVEL.sub("", unlock).split(",") if part.strip()]
        if any("toggled on" in part for part in rest):
            entry["toggle"] = True
        if other := [part for part in rest if "toggled on" not in part]:
            entry["needs"] = other
        out.append(entry)
    return out


def main() -> None:
    client = CachedClient()
    masters = {}
    for name, (points, combat, slayer, quests, page) in MASTERS.items():
        data = client.get_json(API, params={"action": "parse", "format": "json", "prop": "text",
                                            "page": f"Slayer assignment/{page}"}, ttl=24 * 3600)
        rows = tasks(data["parse"]["text"]["*"])
        if not rows:
            raise SystemExit(f"no assignments read for {name}")
        masters[name] = {"points": points, "combat": combat, "slayer": slayer, "quests": quests, "tasks": rows}
        print(f"{name}: {len(rows)} assignments, total weight {sum(r['weight'] for r in rows):g}")
    OUT.write_text(json.dumps({
        "source": "RuneScape Wiki: Slayer assignment/<Master>, Slayer point, Slayer Masters (CC BY-NC-SA 3.0)",
        # Slayer point page: nothing for the first tasks of a streak, x5 on every 10th, x15 on every 50th;
        # half before Smoking Kills.
        "streak": {"first_paid": 5, "tenth": 5, "fiftieth": 15},
        "change": {"cancel": 30, "block": 100, "extend": 30, "prefer": 100, "slots_per_quest_points": 50, "max_slots": 8},
        "masters": masters}, indent=1) + "\n")


if __name__ == "__main__":
    main()
