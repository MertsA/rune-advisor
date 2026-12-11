"""Hit damage pieces ported from weirdgloop/rs-rotations (the calculator behind rs-analysis.xyz), MIT licensed:
`src/lib/calc/damage_calc_rb.js` (calc_level_damage, calc_base_ad, calc_additive_boosts) and `src/lib/calc/crit.ts`
(calc_crit_chance), at commit e85546c5 (2026-11-07). Its copyright and permission notice is kept in
LICENSE.rs-rotations beside this file, as the licence asks. The checks in tests/test_damage.py are its test suite's
figures (`__tests__/unit/base-ad.test.ts`, `crit-chance.test.ts`).

- Ability damage (base_ad): the level term round(145 x 2.5 x ln(1 + 0.6 L / 145) / ln 1.6) (Strength for melee);
  a hand deals floor(level term + 9.6 x tier + bonus); a two-hander that plus floor(half of it), a main hand that
  plus floor(half of an off-hand's own), a defender as an off-hand of half its tier. Eruptive (+0.5% a rank) and
  Equilibrium (+6% + 2% a rank) multiply it, floored.
- Critical strikes (crit_chance): 10% plus what the gear adds (Reaver's ring 5%, Erethdor's grimoire 12%, the
  Champion's ring 3% for melee, the Stalker's ring 3% for ranged with a bow, tectonic 1% a piece and elite tectonic
  2% for magic, Warpriest of Tuska 1% a piece), at most 100%; none at all with Equilibrium. A crit adds 50% (at combat
  level 90 and up: combat.crit_bonus scales it down below).
- Additive damage boosts (additive_boost): a void knight helm with the rest of the set (5%; superior 7%) for its
  style, the Berserker necklace with Ek-ZekKil (5%).

Left out of the port so far, for want of the player's state or a model of the fight: perks (not exported; the
perks track rates them itself), familiars, ability-by-ability effects (Fury, Concentrated Blast, Channeller's ring,
Smoke Cloud), Scripture books and Erethdor's grimoire's charges (the grimoire is counted, its charge isn't costed),
Vulnerability, the per-ability min / max ranges (the rotation uses each ability's average) and Revolution itself
(rotation.py's own).
"""

from __future__ import annotations

import math
import re

BASE_CRIT_CHANCE = 0.10
CRIT_DAMAGE = 0.50

# Worn item -> (style it works for, or None for any; crit chance it adds). A name matches with any variant suffix
# ("Elite tectonic mask (blood)").
ITEM_CRIT_CHANCE: dict[str, tuple[str | None, float]] = {
    "Reaver's ring": (None, 0.05),
    "Erethdor's grimoire": (None, 0.12),
    "Champion's ring": ("melee", 0.03),
    "Stalker's ring": ("ranged", 0.03),  # with a bow (crit_chance checks)
    "Tectonic mask": ("magic", 0.01), "Tectonic robe top": ("magic", 0.01), "Tectonic robe bottom": ("magic", 0.01),
    "Elite tectonic mask": ("magic", 0.02), "Elite tectonic robe top": ("magic", 0.02),
    "Elite tectonic robe bottom": ("magic", 0.02),
    **{f"Warpriest of Tuska {p}": (None, 0.01) for p in ("helm", "cuirass", "robe legs", "gauntlets", "boots", "cape")},
}
VOID_HELMS = {"melee": "melee helm", "ranged": "ranger helm", "magic": "mage helm"}
VOID_BODY = ("top", "robe", "gloves")
_SUFFIX = re.compile(r"\s*\([^)]*\)$")


def base_name(name: str) -> str:
    return _SUFFIX.sub("", name)


def level_damage(level: float) -> int:
    return round(145 * 2.5 * math.log(1 + 0.6 * level / 145) / math.log(1.6))


def base_ad(level: int, two_h: float | None = None, main: float | None = None, off: float | None = None,
            bonus: float = 0.0, defender: bool = False, eruptive: int = 0, equilibrium: int = 0) -> int:
    """Ability damage from the style level, the weapon tiers (a two-hander, or a main hand and an off-hand; a
    `defender` off-hand counts at half its tier) and the gear's bonus, with the Eruptive / Equilibrium ranks."""
    lv = level_damage(level)
    if two_h:
        hand = math.floor(lv + 9.6 * two_h + bonus)
        ad = hand + math.floor(0.5 * hand)
    else:
        ad = math.floor(lv + 9.6 * (main or 0) + bonus)
        if off:
            tier = math.floor(0.5 * off) if defender else off
            ad += math.floor(0.5 * math.floor(lv + 9.6 * tier + bonus))
    return math.floor(ad * perk_multiplier(eruptive, equilibrium))


def perk_multiplier(eruptive: int = 0, equilibrium: int = 0) -> float:
    """What Eruptive and Equilibrium do to ability damage (base_ad's buff, for an AD worked out without them)."""
    return 1 + 0.005 * eruptive + (0.06 + 0.02 * equilibrium if equilibrium else 0)


def _worn(loadout) -> list[str]:
    return [i.name for i in loadout.slots.values()]


def crit_chance(loadout, equilibrium: int = 0, biting: int = 0) -> float:
    """Chance of a critical strike in a gear.Loadout (perk ranks as given)."""
    if equilibrium:
        return 0.0
    style = loadout.style
    chance = BASE_CRIT_CHANCE + 0.02 * biting
    two_h = loadout.slots.get("2h weapon")
    for name in _worn(loadout):
        hit = ITEM_CRIT_CHANCE.get(name) or ITEM_CRIT_CHANCE.get(base_name(name))
        if not hit or hit[0] not in (None, style):
            continue
        if base_name(name) == "Stalker's ring" and not (two_h and two_h.attack == "arrows"):
            continue
        chance += hit[1]
    return min(1.0, chance)


def additive_boost(loadout) -> float:
    """The additive damage boosts a gear.Loadout's items give its style."""
    style, worn = loadout.style, [n.lower() for n in _worn(loadout)]
    boost = 0.0
    if helm := VOID_HELMS.get(style):
        if all(any(f"void knight {p}" in n for n in worn) for p in VOID_BODY):
            for n in worn:
                if n.endswith(f"void knight {helm}"):
                    boost += 0.07 if n.startswith("superior") else 0.05
    two_h = loadout.slots.get("2h weapon")
    if "berserker necklace" in worn and two_h and base_name(two_h.name) == "Ek-ZekKil":
        boost += 0.05
    return boost


def boosting(name: str) -> bool:
    """Whether an item does something here that its bonus and armour don't show (gear choice must try it)."""
    low = name.lower()
    return name in ITEM_CRIT_CHANCE or base_name(name) in ITEM_CRIT_CHANCE or name == "Berserker necklace" \
        or any(f"void knight {p}" in low for p in (*VOID_BODY, *VOID_HELMS.values()))
