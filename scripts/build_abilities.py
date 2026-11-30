"""Build data/abilities.json: every combat ability a Revolution bar can hold, from the wiki's Bucket:Infobox_ability.

Usage: python scripts/build_abilities.py

Each record keeps what a rotation needs (mechanics/rotation.py): style, level, type, average damage in percent of
ability damage, adrenaline gained or spent, cooldown in ticks, what has to be wielded, and how the damage arrives
(at once, over a channel that holds the player, as damage over time on the target, or from a conjured spirit),
read from the infobox fields and the tooltip's lines. Abilities the game removed (the March 2026 Combat Style
Modernisation) are left out. The tooltip text is kept beside the parsed fields: the interactions the simulator
encodes by hand (stacks, buffs, chains) are checked against it.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rune_advisor.http import CachedClient  # noqa: E402
from rune_advisor.sources import wiki  # noqa: E402

OUT = ROOT / "src/rune_advisor/data/abilities.json"
STYLES = {"Melee": "melee", "Magic": "magic", "Ranged": "ranged", "Necromancy": "necromancy"}
TYPES = {"Basic", "Enhanced", "Threshold", "Ultimate"}
_LINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]")
_TAG = re.compile(r"<[^>]+>|\{\{[^}]*\}\}|'''?|\d+px(?:\|link=[^ |]*)?")
_NUM = r"(\d+(?:\.\d+)?)"
_TICKS = re.compile(r"\((\d+) ticks?\)")


def clean(text) -> str:
    text = _TAG.sub("", _LINK.sub(r"\1", str(text or "")))
    return re.sub(r"[ \t]+", " ", text).strip()


def lines(text) -> list[str]:
    return [line.strip(" *") for line in clean(text).splitlines() if line.strip(" *")]


def percent(text: str) -> float | None:
    """The leading figure of a damage field: "319.2% (including crit modifiers)" -> 319.2; a range -> its middle."""
    text = clean(text)
    if m := re.match(rf"(?:up to )?{_NUM}%?\s*[-–]\s*{_NUM}%", text):
        return (float(m[1]) + float(m[2])) / 2
    m = re.match(rf"(?:up to )?{_NUM}%", text)
    return float(m[1]) if m else None


def equipment(text: str) -> str:
    t = clean(text).lower()
    if t in ("any", "none", ""):
        return "any"
    if "two-handed" in t:
        return "2h"
    if "dual wield" in t:
        return "dual"
    if "no offhand" in t:
        return "main"
    if "conduit" in t:
        return "conduit"
    return "special"  # a named item (Igneous capes, set pieces, a Dark bow): a variant only its owners get


def record(page: str, sub: str | None, d: dict) -> dict | None:
    style = STYLES.get(d.get("skill"))
    if style is None or d.get("type") not in TYPES or d.get("removal"):
        return None
    tooltip = lines(d.get("description"))
    text = " | ".join(tooltip)
    cooldown = _TICKS.search(clean(d.get("cooldown")))
    adrenaline = clean(d.get("adrenaline")).replace("−", "-")
    adr = re.match(rf"([+-]?){_NUM}%$", adrenaline)
    out = {
        "name": page, "style": style, "level": int(d.get("level") or 0), "type": d["type"],
        "damage": percent(d.get("damage")), "adrenaline": (float(adr[2]) * (-1 if adr[1] == "-" else 1)) if adr else None,
        "cooldown": int(cooldown[1]) if cooldown else 0, "equipment": equipment(d.get("equipment")),
        "tooltip": tooltip,
    }
    if sub and sub != page:
        out["variant"] = sub
    if m := re.search(rf"\(({_NUM})%? with 4 Bloodlust\)|up to {_NUM}% with 4 Bloodlust", clean(d.get("damage"))):
        out["damage_bloodlust"] = float(m[2] or m[3])
    if m := re.search(rf"\({_NUM}% for targets below 50% life points\)", clean(d.get("damage"))):
        out["damage_low_target"] = float(m[1])
    hits = re.search(r"(\d+) hits", text) or re.search(r"Attack (\d+) times", text)
    if hits:
        out["hits"] = int(hits[1])
    if "Channelled" in text:
        m = re.search(r"Attack \d+ times over [\d.]+s \((\d+) ticks\)", text) \
            or re.search(r"after [\d.]+s \((\d+) ticks\)", text)
        every = re.search(r"per hit every [\d.]+s \((\d+) ticks\)", text)
        out["channel"] = int(m[1]) if m else (int(every[1]) * out.get("hits", 1) if every else 3)
    elif "Damage over time" in text or re.search(r"per hit every [\d.]+s", text):
        every = re.search(r"every [\d.]+s \((\d+) ticks\)", text)
        n = out.get("hits") or (int(m[1]) if (m := re.search(r"for (\d+) hits", text)) else 1)
        out["dot"] = (int(every[1]) if every else 3) * n
    if page.startswith("Conjure") and "Spirit" in text:
        out["spirit"] = True
    if m := re.search(rf"[Hh]eals (?:you )?for {_NUM}% of (?:the )?damage dealt", text):
        out["heals"] = float(m[1]) / 100
    if m := re.search(r"Generates (\d+) Bloodlust stacks?", text):
        out["bloodlust"] = int(m[1])
    if "Must be manually triggered" in text or "Revolution will not trigger" in text:
        out["manual"] = True
    if page.startswith("Greater "):
        out["greater"] = True
    return out


def main() -> None:
    rows = wiki.bucket_all(CachedClient(), "infobox_ability", ["page_name", "page_name_sub", "json"])
    abilities = [r for row in rows if (r := record(row["page_name"], row.get("page_name_sub"), json.loads(row["json"] or "{}")))]
    abilities.sort(key=lambda a: (a["style"], a["level"], a["name"], a.get("variant", ""), a["equipment"]))
    OUT.write_text(json.dumps({
        "source": "RuneScape Wiki, Bucket:Infobox_ability (ability infoboxes and tooltips); CC BY-NC-SA 3.0",
        "abilities": abilities}, indent=1, ensure_ascii=False))
    print(f"{len(abilities)} abilities -> {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
