#!/usr/bin/env python3
"""Write a snapshot of an account that has done nothing: every skill at one level, no quest started, no achievement
completed, a starter's bank. For checking what the planner tells an early or mid-game player
(`radv guide YourName --snapshot FILE`), since the developers' own accounts have most of the game behind them.

    uv run python scripts/synthetic_snapshot.py --level 40 --out state/synthetic/level40.json
    uv run python scripts/synthetic_snapshot.py --level 70 --combat 80 --item "Rune scimitar" --item "Coins=500000"
    uv run python scripts/synthetic_snapshot.py --level 60 --gear --out state/synthetic/level60.json

`--gear` adds the smithed kit of the level's metal (iron at 10 ... elder rune at 90: a two-handed weapon, the
armour pieces, pickaxe and hatchet), which an account of that level has made or bought long since: without it every
combat figure is a bronze sword's.

Requirement tests are left as the game configs have them (none passed), so every achievement and quest is costed
from scratch.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from rune_advisor.sources import game_configs
from rune_advisor.xp import xp_at

SKILLS = ["ATTACK", "DEFENCE", "STRENGTH", "HITPOINTS", "RANGED", "PRAYER", "MAGIC", "COOKING", "WOODCUTTING",
          "FLETCHING", "FISHING", "FIREMAKING", "CRAFTING", "SMITHING", "MINING", "HERBLORE", "AGILITY", "THIEVING",
          "SLAYER", "FARMING", "RUNECRAFTING", "HUNTER", "CONSTRUCTION", "SUMMONING", "DUNGEONEERING", "DIVINATION",
          "INVENTION", "ARCHAEOLOGY", "NECROMANCY"]
COMBAT = {"ATTACK", "DEFENCE", "STRENGTH", "HITPOINTS", "RANGED", "MAGIC", "NECROMANCY"}
STARTER = {"Bronze sword": 1, "Coins": 10_000}
METALS = [(90, "Elder rune"), (80, "Bane"), (70, "Necronium"), (60, "Orikalkum"), (50, "Rune"), (40, "Adamant"),
          (30, "Mithril"), (20, "Steel"), (10, "Iron"), (1, "Bronze")]
KIT = ("2h sword", "2h warhammer", "2h greataxe", "full helm", "platebody", "platelegs", "armoured boots", "gauntlets",
       "pickaxe", "hatchet")


def smithed_kit(level: int) -> dict[str, int]:
    """The level's metal's two-handed weapon, armour, pickaxe and hatchet, by the names the equipment table has."""
    from rune_advisor import datapkg

    metal = next(name for at, name in METALS if level >= at)
    known = json.loads(datapkg.path("equipment.json").read_text())["items"]
    names = {f"{metal} {piece}" for piece in KIT} & set(known)
    for tool in ("pickaxe", "hatchet"):  # tools aren't all in the equipment table
        names.add(f"{metal} {tool}")
    return {n: 1 for n in sorted(names)}


def snapshot(level: int, combat: int | None = None, items: dict[str, int] | None = None) -> dict:
    configs = game_configs.load()
    if configs is None:
        raise SystemExit("no game configs in the data package")

    def skill(name: str) -> dict:
        lvl = max(10 if name == "HITPOINTS" else 1, combat if combat and name in COMBAT else level)
        if name == "INVENTION" and level < 80:
            lvl = 1  # the elite skill opens with Crafting, Divination and Smithing at 80
        return {"level": lvl, "xp": xp_at(name.capitalize(), lvl)}

    bank = [{"id": -1, "name": name, "config": "", "count": n, "placeholder": False}
            for name, n in (STARTER if items is None else items).items()]
    return {"schema": 2, "player": "PlayerOne", "exportedAt": time.time(), "source": "synthetic", "combatLevel": None,
            "membersWorld": True, "skills": {s: skill(s) for s in SKILLS}, "vars": {}, "itemLog": {},
            "quests": [{"id": i, "started": False, "finished": False, "canStart": None, "progress": 0}
                       for i in sorted(configs.quests)],
            "achievements": [{"id": i, "progress": 0} for i in sorted(configs.achievements)],
            "inventories": {"BANK": {"exportedAt": time.time(), "items": bank}}, "notes": [],
            "configs": configs.fingerprint}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--level", type=int, required=True, help="every skill's level")
    ap.add_argument("--combat", type=int, help="the combat skills' level, when different")
    ap.add_argument("--item", action="append", default=[], help="an item in the bank (\"Name\" or \"Name=N\"); "
                    "replaces the starter's bronze sword and coins")
    ap.add_argument("--gear", action="store_true", help="add the smithed kit of the level's metal")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    items = {n: int(c or 1) for n, _, c in (i.partition("=") for i in a.item)} if a.item else None
    if a.gear:
        items = {**(items or STARTER), **smithed_kit(a.combat or a.level)}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(snapshot(a.level, a.combat, items)))
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
