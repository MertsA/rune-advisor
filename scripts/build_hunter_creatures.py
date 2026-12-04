#!/usr/bin/env python3
"""Build data/hunter_creatures.json: the Hunter level and xp of each creature the wiki's Hunter calculator lists,
and the Slayer level a Big Game Hunter creature's page asks for.

Usage: uv run python scripts/build_hunter_creatures.py

Only data is taken (name, level, xp, bait) from the calculator's data table; none of its code is kept. The gatherer
uses it to hold a catch source to its level (drops.level_needs): a level 10 account was sent to Bagrada rex
(Hunter 75, Slayer 55) for dinosaur bones. Data: RuneScape Wiki, CC BY-NC-SA 3.0.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from rune_advisor import config  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "src/rune_advisor/data/hunter_creatures.json"
MODULE = "Module:Skill calc/Hunter/data"
SKIPPED = {"Urns", "Birdhouses", "Dungeoneering - Trapping"}  # not creatures to stand at; floor-only


def raw(title: str) -> str:
    url = "https://runescape.wiki/w/" + urllib.parse.quote(title.replace(" ", "_")) + "?action=raw"
    req = urllib.request.Request(url, headers={"User-Agent": config.USER_AGENT})
    return urllib.request.urlopen(req, timeout=30).read().decode()


def main() -> None:
    text = raw(MODULE)
    sections = re.split(r'trainMethod == "([^"]+)"', text)
    out: dict[str, dict] = {}
    for section, body in zip(sections[1::2], sections[2::2]):
        if section in SKIPPED:
            continue
        for block in re.findall(r"\{([^{}]*)\}", body):
            fields = dict(re.findall(r'\b(\w+)\s*=\s*"?([^",\n]+)"?', block))
            if "name" not in fields or not re.fullmatch(r"\d+", fields.get("level", "").strip()):
                continue
            name = fields["name"].strip()
            entry = {"level": int(fields["level"]), "xp": float(re.match(r"[\d.]+", fields.get("xp") or "0")[0]), "method": section}
            if fields.get("bait"):
                entry["bait"] = fields["bait"].strip()
            if name not in out or entry["level"] < out[name]["level"]:
                out[name] = entry
    for name, entry in out.items():
        if entry["method"] != "Big Game Hunting":
            continue
        page = raw(name)
        if m := re.search(r"(?:level\s+)?(\d+)\s+\[\[Slayer\]\]|\[\[Slayer\]\]\s+(?:level\s+)?(?:of\s+)?(\d+)|"
                          r"\{\{[Ss]cp\|Slayer\|(\d+)", page):
            entry["slayer"] = int(next(g for g in m.groups() if g))
    OUT.write_text(json.dumps({"source": "RuneScape Wiki, Hunter calculator data and creature pages (CC BY-NC-SA 3.0)",
                               "creatures": dict(sorted(out.items()))}, indent=1, ensure_ascii=False))
    print(f"{len(out)} creatures; Slayer levels: "
          + ", ".join(f"{n} {e['slayer']}" for n, e in out.items() if "slayer" in e))


if __name__ == "__main__":
    main()
