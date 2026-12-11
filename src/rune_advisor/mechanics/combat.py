"""Combat from the wiki's damage formulas: ability damage, hit chance, crits, then kill time.

- Ability damage (Ability damage page): with the level term f(L) = 145 ln(1 + 0.6 L / 145) / ln 1.6
  (Strength for melee, else the style's skill), a main hand gives floor(2.5 f) + floor(9.6 t + b), an
  off-hand half of that, a two-hander floor(2.5 f) + floor(1.25 f) + floor(14.4 t + 1.5 b); t is the
  weapon tier (capped by the spell or ammo tier: assumed to match the weapon), b the style's bonus.
- Hit chance (Hit chance page): affinity% x accuracy / armour rating, at most 100%. Accuracy =
  g(level) + 2.5 g(weapon tier) with g(x) = x^3/1250 + 4x + 40 (Attack for melee); armour rating =
  armour + g(Defence). Affinity: the monster's affinity for the style (90 for the kind of weapon it is weak to), Necromancy
  the middle of the three (Bucket:Infobox_monster). In PvM hit chance scales damage.
- Crits: 10% chance; bonus damage rising from 10% at level 1 to 50% at 90.
- DPS = AD x hit chance x (1 + 0.1 x crit bonus) x the rotation's rate: the percent of ability damage per tick
  the style's Revolution bar deals, played out ability by ability (mechanics/rotation.py: cooldowns, adrenaline,
  channels, bleeds, conjures, the style's stacks and buffs) for the abilities the player's level and weapon form
  give, against a target as tough as this one (a short fight never reaches an ultimate; a bleed is wasted on a
  target that dies under it). Nothing is fitted to the guides' kill rates any more (it was one multiplier,
  2.05 abilities' worth per global cooldown for everyone, until 2026-11-29): scripts/calibrate_combat.py now only
  reports how the model compares with them. What the rotation leaves out (damage prayers and potions, auras,
  perks, codex-unlocked abilities, weapon specials) is missing from the damage, listed in rotation.py.
- Target bonuses: a monster's page lists what it is susceptible to ("undead slayer", "havensilver"...); `item_bonus`
  gives an item's damage, accuracy and hit chance against monsters with its tag (the Salve amulet: 15%, enchanted 20%,
  against the undead; Havensilver weapons and bolts: +50% damage and +75% hit chance against sanguine creatures).
  `fitted_loadout` wears such an item where it beats the slot's usual pick (a tier 60 halberd over a tier 90 weapon
  when the bonus makes up for it), so owning one shows up in the kill rate of the monsters it works on and nowhere
  else. Ammunition is only ever in a loadout this way, and caps its weapon at the ammunition's tier.
- Kill time = life points / DPS + an overhead per kill (respawns, finding the next target, looting),
  else DEFAULT_OVERHEAD_SECONDS. For spots a training guide names (method_rows), the guide's kill rate
  anchors it: slower than a typical setup's single-target kill means overhead, faster means several
  targets per kill time (AoE), and the player's DPS scales from there.
"""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass
from functools import cache

from ..models import PlayerState
from . import data, row
from .damage import BASE_CRIT_CHANCE, CRIT_DAMAGE, VOID_HELMS, additive_boost, base_ad, boosting, crit_chance, perk_multiplier

GCD_SECONDS = 1.8
CRIT_CHANCE = BASE_CRIT_CHANCE
DEFAULT_OVERHEAD_SECONDS = 6.0  # assumption: respawn/next target per kill
MAX_KILLS_PER_HOUR = 300  # single-target spots
# The gear a guide's rate is assumed to use when backing out its overhead: weapon tier = the guide's level
# (at most REF_MAX_TIER), REF_BONUS_PER_TIER bonus per tier, at the guide's level.
REF_MAX_TIER = 90
REF_BONUS_PER_TIER = 1.0
# A neutral target for comparing loadouts (gear scores): a tier-90-ish monster at neutral affinity.
REFERENCE = {"armour": 2500, "defence_level": 90, "melee_affinity": 60, "ranged_affinity": 60,
             "magic_affinity": 60, "life_points": 50_000}
DAMAGE_SKILL = {"melee": "Strength", "ranged": "Ranged", "magic": "Magic", "necromancy": "Necromancy"}
ACCURACY_SKILL = {"melee": "Attack", "ranged": "Ranged", "magic": "Magic", "necromancy": "Necromancy"}


def g(x: float) -> float:
    return x ** 3 / 1250 + 4 * x + 40


def level_term(level: float) -> float:
    return 145 * math.log(1 + 0.6 * level / 145) / math.log(1.6)


def ability_damage(level: int, two_h: float | None = None, main: float | None = None, off: float | None = None,
                   bonus: float = 0.0) -> float:
    """Ability damage from the style level, weapon tiers (2h, or main + off-hand) and the style bonus: damage.base_ad
    (rs-rotations' rounding, which its tests pin; ours floored the level term's parts and was a point or two low)."""
    return base_ad(level, two_h, main, off, bonus)


def crit_bonus(level: int) -> float:
    """A critical strike's extra damage by combat level (Critical strike page): 10% below 20, +5% each 10 levels
    from 20, 50% from 90. (Until 2026-12-10 a straight line from 10% at 1 to 50% at 90.)"""
    return 0.10 if level < 20 else min(CRIT_DAMAGE, 0.15 + 0.05 * ((level - 20) // 10))


# A monster's specific weakness (its infobox: "arrows", "slash", "fire"...) and the style that can use it. The
# weakness affinity (usually 90) only counts for an attack of that kind: arrows, not any ranged weapon. A weakness
# to a whole style uses that style's own affinity (the Hit chance page). Magic's elements are a choice of spell,
# taken as made.
WEAKNESS_STYLE = {"stab": "melee", "slash": "melee", "crush": "melee", "arrows": "ranged", "bolts": "ranged",
                  "thrown": "ranged", "air": "magic", "water": "magic", "earth": "magic", "fire": "magic",
                  "necromancy": "necromancy"}


def weakness_met(monster: dict, style: str, attack: str | None = None) -> bool:
    """Whether an attack in `style` with a weapon of kind `attack` (gear.Item.attack; None: whatever suits, as a
    typical setup would bring) lands on the monster's specific weakness."""
    weak = monster.get("weakness")
    if weak is None:  # a record without the specific weakness: by style
        return monster.get("weakness_by_class") == style
    return any(WEAKNESS_STYLE.get(w) == style and (style in ("magic", "necromancy") or attack in (None, "", w))
               for w in weak)


def affinity(monster: dict, style: str, attack: str | None = None) -> float:
    vals = [monster.get(f"{s}_affinity") or 60 for s in ("melee", "ranged", "magic")]
    base = sorted(vals)[1] if style == "necromancy" else monster.get(f"{style}_affinity") or 60
    if monster.get("weakness_affinity") and weakness_met(monster, style, attack):
        return max(monster["weakness_affinity"], base)
    return base


def hit_chance(accuracy: float, monster: dict, style: str, bonus: float = 0.0, attack: str | None = None) -> float:
    """Chance to hit; `bonus` is a hit chance buff, added to the result (the game's "+N% hit chance"); `attack`
    the weapon's kind, for a monster weak to one."""
    rating = math.floor((monster.get("armour") or 0) + g(monster.get("defence_level") or 1))
    return min(1.0, affinity(monster, style, attack) / 100 * accuracy / max(1, rating) + bonus)


# Item -> (the susceptibility it needs on the target, extra damage, extra accuracy), from the items' wiki pages.
TARGET_BONUS: dict[str, tuple[str, float, float]] = {
    "Salve amulet": ("undead slayer", 0.15, 0.15),
    "Salve amulet (e)": ("undead slayer", 0.20, 0.20),
}
# Weapons and ammunition with a passive against a kind of target: (susceptibility, extra damage, hit chance added),
# each from the item's wiki page. The class weapons' enchantments (+5% damage) aren't read; Keris's hit chance is
# without the desert amulet; the Gadderhammer's figure is its average (25%, 1 in 20 double). The other bane
# ammunition is taken to work as dragonbane does (the page gives dragonbane's figures).
WEAPON_BONUS: dict[str, tuple[str, float, float]] = {
    "Hexhunter bow": ("hexhunter", 0.125, 0.10), "Augmented hexhunter bow": ("hexhunter", 0.125, 0.10),
    "Inquisitor staff": ("inquisitor", 0.125, 0.10), "Augmented Inquisitor staff": ("inquisitor", 0.125, 0.10),
    "Terrasaur maul": ("terrasaur", 0.125, 0.10), "Augmented terrasaur maul": ("terrasaur", 0.125, 0.10),
    "Keris": ("keris", 0.33, 0.15),
    "Balmung": ("balmung", 0.125, 0.0), "Augmented Balmung": ("balmung", 0.125, 0.0),
    "Gadderhammer": ("gadderhammer", 0.2875, 0.0),
    "Dragonbane arrow": ("dragon slayer", 0.40, 0.30), "Dragonbane bolts": ("dragon slayer", 0.40, 0.30),
    "Jas dragonbane arrow": ("dragon slayer", 0.30, 0.20), "Jas demonbane arrow": ("demon slayer", 0.30, 0.20),
    "Abyssalbane arrow": ("abyssal bane", 0.40, 0.30), "Abyssalbane bolts": ("abyssal bane", 0.40, 0.30),
    "Basiliskbane arrow": ("basilisk bane", 0.40, 0.30), "Basiliskbane bolts": ("basilisk bane", 0.40, 0.30),
    "Wallasalkibane arrow": ("wallasalki bane", 0.40, 0.30), "Wallasalkibane bolts": ("wallasalki bane", 0.40, 0.30),
}
# Silverlight and Darklight against demons (their pages): ability damage x (base + ((Attack + Strength) / 2 -
# 2 x the demon's Defence) / 100), held between base and base + 0.99, and a hit chance buff.
DEMON_BLADES = {"Silverlight": (1.25, 0.25), "Silverlight (dyed)": (1.25, 0.25), "Darklight": (1.50, 0.35)}
DEMON_TAG = "demon slayer"
# Targets only some weapons can harm at all (the user: vampyres are "only susceptible to" blisterwood, not weaker
# to it): the tag, and what a striking weapon's name must hold. Any other weapon deals nothing.
# Turoths and kurasks (the Turoth page): leaf-bladed melee weapons, broad arrows and bolts, royal and ascension bolts;
# Magic only through Slayer Dart (no spell choice here: magic deals nothing) and Necromancy not at all.
ONLY_HARMED_BY = {"blisterwood": ("blisterwood", "sunspear", "ivandis flail"),
                  "leaf-bladed": ("leaf-bladed", "broad arrow", "broad-tipped bolts", "royal bolts", "ascension bolts")}


def can_harm(name: str, tag: str) -> bool:
    return any(k in name.lower() for k in ONLY_HARMED_BY[tag])


def harming_weapon(m: dict, style: str) -> str | None:
    """For a target only some weapons can harm: the highest-tier weapon of the style that can (what a guide's player
    fights it with), else None (any weapon will do, or none of the style can)."""
    from ..gear import _item, equipment

    tags = [t for t in (m.get("susceptible_to") or ()) if t in ONLY_HARMED_BY]
    if not tags:
        return None
    fits = [i for n in equipment()["items"] if any(can_harm(n, t) for t in tags)
            and (i := _item(n)) is not None and i.cls == style and "weapon" in i.slot]
    return max(fits, key=lambda i: (i.tier, i.damage)).name if fits else None


# Havensilver weapons (greatsword, halberd, longswords, bolts, at any upgrade) against sanguine creatures, from the
# wiki's Havensilver weapons page: the target takes 50% more damage and the attacker gets a 75% hit chance buff, read
# added to the hit chance (confirmed on the beta, 2026-12-03: a base greatsword read 100% where a bronze one read 41%). (30% against the Ghrazi Blood Knights:
# not told apart.) It is the weapon's effect: counted once, for the weapon in hand or the bolts fired.
HAVENSILVER = ("havensilver", 0.50, 0.0, 0.75)
HAND_SLOTS = ("2h weapon", "main hand weapon", "off-hand weapon", "off-hand")
STRIKING_SLOTS = ("2h weapon", "main hand weapon", "ammo")
# What each kind of ammunition is fired from (equipment.json's attack style of the weapon = the ammo's own).
AMMO_SLOT = "ammo"


def item_bonus(name: str) -> tuple[str, float, float, float] | None:
    """(susceptibility tag, extra damage, extra accuracy, hit chance added) of an item with a bonus against some
    targets, else None."""
    if name.startswith("Havensilver "):
        return HAVENSILVER
    b = TARGET_BONUS.get(name)
    if b:
        return (*b, 0.0)
    if w := WEAPON_BONUS.get(name):
        return w[0], w[1], 0.0, w[2]
    for tag in ONLY_HARMED_BY:
        if can_harm(name, tag):
            return tag, 0.0, 0.0, 0.0
    if name in DEMON_BLADES:  # the damage depends on the fight: target_bonus works it out
        return DEMON_TAG, DEMON_BLADES[name][0] - 1, 0.0, DEMON_BLADES[name][1]
    return None


def target_bonus(loadout, monster: dict | None, player: PlayerState | None = None) -> tuple[float, float, float]:
    """(damage multiplier, accuracy multiplier, hit chance added) of the worn items' bonuses against this target.
    A weapon's bonus counts once and only for what strikes (two Havensilver longswords are one bonus; an off-hand
    alone is none)."""
    tags = (monster or {}).get("susceptible_to") or ()
    damage = accuracy = 1.0
    hit = 0.0
    struck = set()
    for slot, item in loadout.slots.items():
        b = item_bonus(item.name)
        if not b or b[0] not in tags:
            continue
        if "weapon" in slot or slot == AMMO_SLOT:
            if slot not in STRIKING_SLOTS or b[0] in struck:
                continue
            struck.add(b[0])
        extra = b[1]
        if item.name in DEMON_BLADES and player is not None:
            base = DEMON_BLADES[item.name][0]
            scaled = base + ((player.level("Attack") + player.level("Strength")) / 2
                             - 2 * (monster.get("defence_level") or 1)) / 100
            extra = min(base + 0.99, max(base, scaled)) - 1
        damage *= 1 + extra
        accuracy *= 1 + b[2]
        hit += b[3]
    for tag in ONLY_HARMED_BY:
        if tag in tags and not any(can_harm(i.name, tag) for slot, i in loadout.slots.items() if slot in STRIKING_SLOTS):
            damage = 0.0
    return damage, accuracy, hit


# Damage prayers and curses (each prayer's wiki page): (name, style, Prayer level, damage, levels added for
# accuracy, prayer points a minute, what unlocks it). One is on at a time, beside the overhead prayer. The curses'
# drains on the enemy aren't modelled.
KNIGHT_WAVES = "Pious Prayers"  # the achievement testing the Knight Waves' eight waves (Chivalry, Piety, Rigour, Augury)
CURSES_QUEST = "The Temple at Senntisten"
NECROMANCY_QUEST = "Necromancy!"
DAMAGE_PRAYERS = (
    ("Burst of Strength", "melee", 4, 0.02, 0, 10, None), ("Superhuman Strength", "melee", 13, 0.04, 0, 40, None),
    ("Ultimate Strength", "melee", 31, 0.06, 0, 100, None), ("Chivalry", "melee", 60, 0.07, 7, 150, "knight waves"),
    ("Piety", "melee", 70, 0.08, 8, 200, "knight waves"),
    ("Unstoppable Force", "ranged", 8, 0.02, 0, 10, None), ("Unrelenting Force", "ranged", 26, 0.04, 0, 40, None),
    ("Overpowering Force", "ranged", 44, 0.06, 0, 100, None), ("Rigour", "ranged", 70, 0.08, 8, 200, "knight waves"),
    ("Super Charge", "magic", 27, 0.04, 0, 50, None), ("Overcharge", "magic", 45, 0.06, 0, 100, None),
    ("Augury", "magic", 70, 0.08, 8, 200, "knight waves"),
    ("Decay", "necromancy", 10, 0.02, 0, 10, "necromancy"),
    ("Accelerated Decay", "necromancy", 46, 0.06, 0, 100, "necromancy"),
    ("Sanctity", "necromancy", 70, 0.08, 8, 200, "sanctity"),
    ("Turmoil", "melee", 95, 0.10, 10, 300, "curses"), ("Anguish", "ranged", 95, 0.10, 10, 300, "curses"),
    ("Torment", "magic", 95, 0.10, 10, 300, "curses"), ("Sorrow", "necromancy", 95, 0.10, 10, 300, "curses"),
    ("Malevolence", "melee", 99, 0.12, 12, 400, "codex"), ("Desolation", "ranged", 99, 0.12, 12, 400, "codex"),
    ("Affliction", "magic", 99, 0.12, 12, 400, "codex"), ("Ruination", "necromancy", 99, 0.12, 12, 400, "codex"),
)
OVERLOAD_MINUTES = 6  # a dose of a boost that holds (overloads)
POTION_STOCK_HOURS = 20.0  # a held potion counts while the bank covers this many hours of fighting (as sustain's food)


@dataclass(frozen=True)
class Buff:
    """What is switched on or drunk for a fight beside the gear: a damage prayer and a combat potion."""
    using: tuple[str, ...] = ()
    damage: float = 1.0  # the prayer's multiplier
    accuracy_levels: int = 0  # levels the prayer adds for accuracy
    levels: tuple[tuple[str, int], ...] = ()  # (skill, levels) a potion adds, averaged over a dose
    drain: float = 0.0  # prayer points a second
    doses: float = 0.0  # potion doses an hour
    poison: float = 0.0  # a weapon poison: the share of ability damage each poison hit deals
    accuracy: float = 1.0  # an accuracy multiplier (a Slayer helmet on task)
    head: object = None  # a gear.Item that has to be worn on the head for it (a Slayer helmet not on the stand)
    potion: tuple[str, float] | None = None  # the combat potion drunk (data/boosts.json's name) and its doses an hour

    def boost(self, skill: str) -> int:
        return dict(self.levels).get(skill, 0)


NO_BUFF = Buff()


def _unlocked(player: PlayerState, needs: str | None) -> bool:
    def quest(title):
        q = player.quests.get(title)
        return bool(q and q.done)

    if needs is None:
        return True
    if needs == "knight waves":
        a = player.achievements.get(KNIGHT_WAVES)
        return bool(a and a.completed)
    if needs == "curses":
        return quest(CURSES_QUEST)
    if needs == "necromancy":
        return quest(NECROMANCY_QUEST)
    if needs == "sanctity":  # from Selene after the Knight Waves, at Necromancy 60
        return quest(NECROMANCY_QUEST) and _unlocked(player, "knight waves") and player.level("Necromancy") >= 60
    return False


def damage_prayer(player: PlayerState, style: str) -> Buff | None:
    """The strongest damage prayer or curse the player can switch on for a style. The Praesul codex's curses aren't
    in the export: `praesul = ["Ruination", ...]` under the player's boosts lists the ones read."""
    level = player.level("Prayer")
    read = set((getattr(player, "boosts", None) or {}).get("praesul") or ())
    usable = [r for r in DAMAGE_PRAYERS if r[1] == style and level >= r[2]
              and (r[0] in read and _unlocked(player, "curses") if r[6] == "codex" else _unlocked(player, r[6]))]
    if not usable:
        return None
    name, _style, _lvl, damage, levels, drain, _needs = max(usable, key=lambda r: r[3])
    return Buff((name,), 1 + damage, levels, drain=drain / 60)


def combat_potion(player: PlayerState, style: str) -> Buff | None:
    """The best combat potion the player has for a style (data/boosts.json: the levels it adds to the style's
    skills): one named in `combat_potions = [...]` under the player's boosts, or one the bank holds
    POTION_STOCK_HOURS' doses of. A boost that decays is drunk again once gone, so it counts at half; one that
    holds (overloads) in full, a dose per OVERLOAD_MINUTES. Making potions for the purpose is the planner's what-if
    (tracks/unlocks), not assumed here."""
    from ..level_boosts import _DOSE, boosted, boosts

    skills = {DAMAGE_SKILL[style], ACCURACY_SKILL[style]}
    listed = set((getattr(player, "boosts", None) or {}).get("combat_potions") or ())
    held: dict[str, int] = {}
    for item, n in player.holdings.items():
        if m := _DOSE.match(item):
            held[m[1]] = held.get(m[1], 0) + n * int(m[2])
    best = None
    for b in boosts():
        if not skills & set(b["skills"]) or b.get("daily_minutes") or b.get("xp_per_level"):
            continue
        gains, top = [], 0
        for s in sorted(skills & set(b["skills"])):
            full = boosted(player.level(s), b) - player.level(s)
            top = max(top, full)
            gains.append((s, full if b["static"] else full // 2))
        if top <= 0:
            continue
        doses = 60 / (b.get("minutes", OVERLOAD_MINUTES) if b["static"] else top + 1)
        if b["name"] not in listed and b["label"] not in listed and held.get(b["name"], 0) < doses * POTION_STOCK_HOURS:
            continue
        rank = (sum(v for _, v in gains), -doses)
        if best is None or rank > best[0]:
            best = (rank, Buff((b["label"],), levels=tuple(gains), doses=doses, potion=(b["name"], doses)))
    return best[1] if best else None


def potion_form(name: str, player: PlayerState | None = None) -> tuple[str, int] | None:
    """(item, doses) of a potion as Herblore makes it ("Supreme overload potion (6)", "Overload (3)"), or None when
    no recipe makes it; with `player`, only a recipe they can use now (its level, its recipe learned, its quests)."""
    from ..recommend.catalogue import _usable, by_output

    for doses in (6, 4, 3):
        item = f"{name} ({doses})"
        for r in by_output().get(item, ()):
            if r["skill"] == "Herblore" and not r.get("conversion") and not r.get("facility") and \
                    (player is None or (player.level("Herblore") >= r["level"] and _usable(r, player))):
                return item, doses
    return None


def makeable_potions(player: PlayerState) -> list[list[str]]:
    """Combat potions the player could make for a fight and isn't already counted as drinking (combat_potion: held
    for POTION_STOCK_HOURS, or listed), as lists to try one at a time: the strongest that holds its boost (the
    overloads), and each style's strongest that decays (an extreme, a super). Only the last step is checked here
    (the potion's own recipe, level and learned recipe); whether its inputs can be had is the planner's to cost."""
    from ..level_boosts import boosted, boosts

    using = {b.potion[0] for style in DAMAGE_SKILL if (b := combat_potion(player, style)) and b.potion}
    static, decaying = None, {}
    for b in boosts():
        if b.get("daily_minutes") or b.get("xp_per_level") or b["name"] in using:
            continue
        styles = [st for st in DAMAGE_SKILL if {DAMAGE_SKILL[st], ACCURACY_SKILL[st]} & set(b["skills"])]
        if not styles or potion_form(b["name"], player) is None:
            continue
        for style in styles:
            skill = DAMAGE_SKILL[style]
            gain = boosted(player.level(skill), b) - player.level(skill) if skill in b["skills"] else 0
            if gain <= 0:
                continue
            # Among equals the plainest: fewer skills boosted is fewer ingredients.
            rank = (gain, -len(b["skills"]), b["name"])
            if b["static"]:
                if static is None or rank > static[0]:
                    static = (rank, b["name"])
            elif style not in decaying or rank > decaying[style][0]:
                decaying[style] = (rank, b["name"])
    out = [[static[1]]] if static else []
    if decaying:
        out.append(sorted({name for _, name in decaying.values()}))
    return out


# Weapon poison (the Poison page): while the buff is on, each hit has a 1 in 8 chance to poison the target, which
# deals a poison hit at once: 20% of ability damage at tier 1 and 5 points more a tier, x 0.65-1.3 (0.975 on
# average). Only those hits are counted: the slow ticks between (every 9.6 s) restart with each one. Two hits a
# global cooldown as sustain assumes; a dose lasts 12 minutes (the +++ page; taken for every tier). Not for a target
# immune to poison (the infobox's flag). Cinderbane gloves, Bik arrows and incense aren't modelled.
WEAPON_POISONS = (("Weapon poison+++", 4), ("Weapon poison++", 3), ("Weapon poison+", 2), ("Weapon poison", 1))
POISON_HITS_PER_SECOND = 2 / GCD_SECONDS / 8
POISON_DOSE_MINUTES = 12


def weapon_poison(player: PlayerState, monster: dict | None = None) -> Buff | None:
    """The strongest weapon poison the player has for this fight (held for POTION_STOCK_HOURS, or named in
    `combat_potions`), unless the target can't be poisoned."""
    from ..level_boosts import _DOSE

    if monster is not None and monster.get("susceptible_to_poison") is False:
        return None
    listed = set((getattr(player, "boosts", None) or {}).get("combat_potions") or ())
    held: dict[str, int] = {}
    for item, n in player.holdings.items():
        if m := _DOSE.match(item):
            held[m[1]] = held.get(m[1], 0) + n * int(m[2])
    doses = 60 / POISON_DOSE_MINUTES
    for name, tier in WEAPON_POISONS:
        if name in listed or held.get(name, 0) >= doses * POTION_STOCK_HOURS:
            return Buff((name,), doses=doses, poison=(0.20 + 0.05 * (tier - 1)) * 0.975)
    return None


# Slayer helmets against the current assignment (each tier's wiki page): (name starts with, damage, accuracy,
# style), the best first. The plain helmet and its parts work for one style; the full helmet and better for melee,
# ranged and magic, and for Necromancy once an ensouled spectral lens (Profane Scabarites' drop, ensouled by a
# ritual) has been used on it: a permanent, per-player upgrade to every full helmet (the user's pointer,
# 2026-12-03). A helmet on the base camp's stand works unworn.
SLAYER_HELMETS = (("Corrupted slayer helmet", 0.095, 0.145, None), ("Mighty slayer helmet", 0.09, 0.14, None),
                  ("Strong slayer helmet", 0.085, 0.135, None), ("Reinforced slayer helmet", 0.08, 0.13, None),
                  ("Full slayer helmet", 0.075, 0.125, None), ("Slayer helmet", 0.075, 0.125, "melee"),
                  ("Black mask", 0.075, 0.125, "melee"), ("Hexcrest", 0.075, 0.125, "magic"),
                  ("Focus sight", 0.075, 0.125, "ranged"), ("Ensouled spectral lens", 0.075, 0.125, "necromancy"),
                  ("Spectral lens", 0.075, 0.125, "necromancy"))
LENS_VAR = "SLAYER_HELMET_NECROMANCY_ATTACHMENT_UNLOCKED"  # exported since 0.5.0; else `spectral_lens = true` under boosts


def lens_attached(player: PlayerState) -> bool:
    from . import profile

    return bool(player.vars.get(LENS_VAR) or profile.boosts(player).get("spectral_lens"))


HELMET_STAND = "SLAYER_HELMET_STAND"


def slayer_helmet(player: PlayerState, style: str) -> Buff | None:
    """The best Slayer helmet the player has for a style, as a Buff for kills on assignment: off the stand when it
    is there, else worn in place of the usual headgear (`Buff.head`)."""
    from ..gear import _item

    stand = player.inventories.get(HELMET_STAND) or {}
    for prefix, damage, accuracy, only in SLAYER_HELMETS:
        if only not in (None, style) or (only is None and style == "necromancy" and not lens_attached(player)):
            continue
        for held, where in ((stand, "on the stand"), (player.holdings, "worn")):
            name = next((n for n, c in held.items() if c and n.startswith(prefix)), None)
            if name is None:
                continue
            item = None if held is stand else _item(name)
            if held is not stand and (item is None or any(player.level(k) < v for k, v in item.reqs.items())):
                continue
            return Buff((f"{name} ({where}, on assignment)",), 1 + damage, accuracy=1 + accuracy, head=item)
    return None


def buffs(player: PlayerState, style: str, monster: dict | None = None, on_task: bool = False) -> list[Buff]:
    """Every way to fight in a style: nothing, the damage prayer, the potion, both, each with and without a weapon
    poison. The caller keeps the one that pays once the prayer points and backpack slots it takes are counted
    (sustain.upkeep). `on_task`: the kills are a Slayer assignment's, so each way is also tried with the player's
    Slayer helmet."""
    if on_task and (helmet := slayer_helmet(player, style)):
        plain = buffs(player, style, monster)
        return plain + [dataclasses.replace(b, using=b.using + helmet.using, damage=b.damage * helmet.damage,
                                            accuracy=helmet.accuracy, head=helmet.head) for b in plain]
    out = [NO_BUFF]
    prayer, potion = damage_prayer(player, style), combat_potion(player, style)
    out += [b for b in (prayer, potion) if b]
    if prayer and potion:
        out.append(Buff(prayer.using + potion.using, prayer.damage, prayer.accuracy_levels, potion.levels,
                        prayer.drain, potion.doses, potion=potion.potion))
    if poison := weapon_poison(player, monster):
        out += [dataclasses.replace(b, using=b.using + poison.using, doses=b.doses + poison.doses, poison=poison.poison)
                for b in out]
    return out


def loadout_stats(player: PlayerState, loadout, buff: Buff = NO_BUFF) -> tuple[float, float]:
    """(ability damage, accuracy) of a gear.Loadout for the player, with a buff's levels (not its damage)."""
    style = loadout.style
    slots = loadout.slots
    # Ammunition caps the weapon firing it at its own tier (Havensilver bolts +2 make any crossbow tier 60).
    cap = slots[AMMO_SLOT].tier if AMMO_SLOT in slots else 999
    tier = lambda s: min(slots[s].tier, cap) if s in slots else None  # noqa: E731
    ad = ability_damage(player.level(DAMAGE_SKILL[style]) + buff.boost(DAMAGE_SKILL[style]), tier("2h weapon"),
                        tier("main hand weapon"), tier("off-hand weapon"), loadout.damage_bonus)
    accuracy_level = player.level(ACCURACY_SKILL[style]) + buff.boost(ACCURACY_SKILL[style]) + buff.accuracy_levels
    acc = g(accuracy_level) + 2.5 * g(min(loadout.weapon_tier, cap) or 1)
    return ad, acc


def weapon_form(loadout) -> tuple[str, bool]:
    """(the weapon form melee's abilities care about, whether a Necromancy conduit is wielded)."""
    slots = loadout.slots
    if "2h weapon" in slots:
        return "2h", False
    off = "off-hand weapon" in slots
    return ("dual" if off else "main"), off


# Monolith energy by Archaeology level (the wiki's Relic powers page): what caps the relic powers active together.
MONOLITH_ENERGY = ((120, 650), (90, 500), (70, 400), (40, 250), (5, 150))
NO_RELICS = (frozenset(),)


def relic_options(player: PlayerState) -> tuple[frozenset, ...]:
    """The combinations of simulated relic powers (rotation.RELICS) this player can have active: unlocked (the
    export's ARCH_RELIC_<NAME>_UNLOCKED; `relics = [...]` under [players.X.boosts] names the ones in use instead),
    three at most, within the monolith energy of their Archaeology level. Which powers are actually set at the
    monolith isn't exported: the best combination for the fight is assumed."""
    from . import profile, rotation

    key = (player.level("Archaeology"), id(player.vars))
    cached = player.__dict__.get("_relic_options")
    if cached and cached[0] == key:
        return cached[1]
    listed = profile.boosts(player).get("relics")
    if listed is not None:
        have = {n for n in rotation.RELICS if n.lower() in {str(x).lower() for x in listed}}
    else:
        have = {n for n in rotation.RELICS if player.vars.get(f"ARCH_RELIC_{n.upper().replace(' ', '_')}_UNLOCKED")}
    energy = next((e for lvl, e in MONOLITH_ENERGY if player.level("Archaeology") >= lvl), 0)
    # The Ring of vigour's effect is on or off, no slot: an owned ring is assumed worn; the passive unlocked after
    # Extinction has no known variable, so `vigour = true` under [players.X.boosts] says so.
    from .. import drops

    vigour = bool(profile.boosts(player).get("vigour")) or drops.owned(player, "Ring of vigour")
    out = tuple(r for r in rotation.relic_sets() if (rotation.VIGOUR in r) == vigour and r - {rotation.VIGOUR} <= have
                and sum(rotation.RELICS[n] for n in r - {rotation.VIGOUR}) <= energy)
    player.__dict__["_relic_options"] = (key, out or NO_RELICS)
    return out or NO_RELICS


def dps(ad: float, acc: float, level: int, monster: dict, style: str, ability_level: int | None = None,
        form: str = "2h", conduit: bool = True, relics: tuple[frozenset, ...] = NO_RELICS,
        hit_bonus: float = 0.0, attack: str | None = None, crit: float = CRIT_CHANCE) -> float:
    """Damage a second: one 100% hit's worth (ability damage x hit chance x crits) times what the style's
    Revolution bar makes of it against a target this tough (rotation.rate, percent per tick). `ability_level` is
    the level that unlocks the style's abilities (Attack for melee) where it differs from the damage level;
    `relics` the relic power combinations to choose from (the best for this target counts)."""
    from . import rotation

    hit = ad * hit_chance(acc, monster, style, hit_bonus, attack) * (1 + crit * crit_bonus(level))
    if hit <= 0:
        return 0.0
    toughness = 100 * (monster.get("life_points") or REFERENCE["life_points"]) / hit
    best = max(rotation.rate(style, ability_level or level, form, conduit, toughness, r) for r in relics)
    return hit * best / 100 / rotation.TICK_SECONDS


def loadout_dps(player: PlayerState, loadout, monster: dict | None = None, buff: Buff = NO_BUFF) -> float:
    ad, acc = loadout_stats(player, loadout, buff)
    damage, accuracy, hit = target_bonus(loadout, monster, player)
    form, conduit = weapon_form(loadout)
    # The gear's crit chance and additive boosts and the style's perks (damage.py, ported from rs-rotations).
    perks = style_perks(player, loadout.style)
    eq, eruptive, biting = perks.get("Equilibrium", 0), perks.get("Eruptive", 0), perks.get("Biting", 0)
    boosted = ad * perk_multiplier(eruptive, eq) * (1 + additive_boost(loadout))
    return dps(boosted * damage * buff.damage, acc * accuracy * buff.accuracy, player.level(DAMAGE_SKILL[loadout.style]),
               monster or REFERENCE, loadout.style, player.level(ACCURACY_SKILL[loadout.style]), form, conduit,
               relic_options(player), hit, weapon_attack(loadout), crit_chance(loadout, eq, biting)) \
        + ad * buff.poison * POISON_HITS_PER_SECOND


# Combat perks the damage counts (damage.py): the export carries no perks, so they come from overrides.toml,
# `perks = { melee = ["Biting 4", "Eruptive 2"], ranged = [...] }` under [players.X.boosts], by style. Precise and
# Aftershock want each ability's min and max hit, which the rotation's averages don't keep: not counted.
COMBAT_PERKS = ("Equilibrium", "Eruptive", "Biting")


def style_perks(player: PlayerState, style: str) -> dict[str, int]:
    from .profile import perks

    return {k: v for k, v in perks(player, style).items() if k in COMBAT_PERKS}


def weapon_attack(loadout) -> str:
    """The kind of attack a loadout's weapon makes ("slash", "arrows"...; "" unarmed): the main hand's."""
    weapon = loadout.slots.get("2h weapon") or loadout.slots.get("main hand weapon")
    return weapon.attack if weapon else ""


def wield(slots: dict, items) -> dict | None:
    """`slots` with `items` put on, hands kept consistent (a two-hander empties both hands, a one-hander drops the
    two-hander); None when they can't be used together (ammunition the weapon in hand doesn't fire)."""
    out = dict(slots)
    for item in sorted(items, key=lambda i: i.slot == AMMO_SLOT):  # weapons first, then what they fire
        if item.slot == "2h weapon":
            for s in HAND_SLOTS:
                out.pop(s, None)
        elif item.slot in ("main hand weapon", "off-hand weapon", "off-hand"):
            out.pop("2h weapon", None)
            if item.slot != "main hand weapon":
                out.pop("off-hand weapon" if item.slot == "off-hand" else "off-hand", None)
        elif item.slot == AMMO_SLOT:
            firing = [i for s, i in out.items() if "weapon" in s]
            if not firing or any(i.attack != item.attack for i in firing):
                return None
        out[item.slot] = item
    return out


def fitted_loadout(player: PlayerState, style: str, monster: dict | None, extra=()):
    """The player's best loadout for a style against this target: the usual best one, with the owned items whose
    bonus applies to the target (`item_bonus`: a Salve amulet, Havensilver weapons) worn wherever that deals more
    damage, singly or as a pair (both longswords; bolts with nothing else changed). `extra` adds items the player
    doesn't hold, for a what-if."""
    from ..gear import Loadout, best_loadout, owned_equipment

    out = best_loadout(player, style)
    tags = (monster or {}).get("susceptible_to") or ()
    usable = [i for i in [*owned_equipment(player), *extra] if i.cls in (style, "hybrid", "all", "none")
              and all(player.level(s) >= lvl for s, lvl in i.reqs.items())]
    # Items whose worth is a crit chance or a damage boost (damage.py), not the bonus best_loadout ranks by: each
    # tried in its slot, a set (void knight) all together.
    boosters = [i for i in usable if boosting(i.name)]
    void = tuple(i for i in boosters if "void knight" in i.name.lower()
                 and ("helm" not in i.name.lower() or i.name.lower().endswith(VOID_HELMS.get(style, "-"))))
    sets = [(i,) for i in boosters if i not in void] + ([void] if void else [])
    if not tags and not (monster or {}).get("weakness") and not sets:
        return out
    fits = [i for i in usable if (b := item_bonus(i.name)) and b[0] in tags]
    sets += [(i,) for i in fits] + [(a, b) for a in fits for b in fits
                                    if a.slot == "main hand weapon" and b.slot == "off-hand weapon"]
    # A monster weak to one kind of weapon (arrows, slash): the best owned of that kind may beat a stronger other.
    for kind in [w for w in (monster or {}).get("weakness") or () if WEAKNESS_STYLE.get(w) == style]:
        of_kind = [i for i in usable if i.cls == style and i.attack == kind]
        best = {slot: max((i for i in of_kind if i.slot == slot), key=lambda i: (i.damage, i.accuracy), default=None)
                for slot in ("2h weapon", "main hand weapon")}
        sets += [(i,) for i in best.values() if i]
    best = loadout_dps(player, out, monster)
    for items in sets:
        slots = wield(out.slots, items)
        if slots is None:
            continue
        trial = Loadout(style, slots)
        if (d := loadout_dps(player, trial, monster)) > best:
            out, best = trial, d
    return out


def with_head(loadout, buff: Buff):
    """The loadout a buff is fought in: its own headgear (a worn Slayer helmet) in place of the usual."""
    from ..gear import Loadout

    return loadout if buff.head is None else Loadout(loadout.style, {**loadout.slots, buff.head.slot: buff.head})


def fitted_dps(player: PlayerState, style: str, monster: dict | None, extra=(), buff: Buff = NO_BUFF) -> float:
    return loadout_dps(player, with_head(fitted_loadout(player, style, monster, extra), buff), monster, buff)


def reference_dps(level: int, tier: int, monster: dict, style: str, damage: float = 1.0, hit_bonus: float = 0.0,
                  buff: Buff = NO_BUFF, relics: tuple[frozenset, ...] = NO_RELICS) -> float:
    """DPS of a typical setup at a level and weapon tier (a two-hander, REF_BONUS_PER_TIER bonus); `damage` and
    `hit_bonus` are a target bonus the setup's weapon carries, `buff` and `relics` what it has switched on
    (guide_setup: what a guide's figure takes as read)."""
    tier = min(tier, REF_MAX_TIER)
    skill, accuracy = DAMAGE_SKILL[style], ACCURACY_SKILL[style]
    ad = ability_damage(level + buff.boost(skill), two_h=tier, bonus=REF_BONUS_PER_TIER * tier)
    acc = g(level + buff.boost(accuracy) + buff.accuracy_levels) + 2.5 * g(tier)
    # a two-hander; a conduit for Necromancy
    return dps(ad * damage * buff.damage, acc * buff.accuracy, level, monster, style, relics=relics, hit_bonus=hit_bonus)


GUIDE_HELMET = ("Full slayer helmet", 0.075, 0.125)  # what a Slayer guide's setup wears on assignment (ASSUMED)


@cache
def _potion_level(name: str) -> int | None:
    """The Herblore level that makes a potion (its lowest recipe), None when Herblore doesn't."""
    from ..recommend.catalogue import by_output

    form = potion_form(name)
    levels = [r["level"] for r in by_output().get(form[0], ()) if r["skill"] == "Herblore"] if form else []
    return min(levels, default=None)


@cache
def guide_setup(level: int, style: str, on_task: bool = False) -> tuple[Buff, tuple[frozenset, ...]]:
    """What a training guide's kill rate is taken to assume beside the weapon (the user, 2026-12-05: "the guide
    was probably assuming potions, prayers, and relics"): the strongest damage prayer or curse of the level, the
    strongest combat potion Herblore makes by that level for each of the style's skills (a boost that decays at
    half, as combat_potion counts it), and any relic powers within the monolith energy of that level; on a Slayer assignment, a full Slayer
    helmet. All of it ASSUMED had and on: every unlock, and Prayer, Herblore and Archaeology at the level the row
    is for (99 at most). The Ring of vigour is left out."""
    from ..level_boosts import boosted, boosts
    from . import rotation

    skills = {DAMAGE_SKILL[style], ACCURACY_SKILL[style]}
    using, damage, accuracy_levels, levels = [], 1.0, 0, ()
    prayers = [r for r in DAMAGE_PRAYERS if r[1] == style and r[2] <= min(level, 99)]
    if prayers:
        name, _style, _lvl, gain, accuracy_levels, _drain, _needs = max(prayers, key=lambda r: r[3])
        using.append(name)
        damage = 1 + gain
    # A potion for each of the style's skills (a super attack beside a super strength), the plainest among equals.
    drunk: dict[str, tuple] = {}
    for b in boosts():
        if not skills & set(b["skills"]) or b.get("daily_minutes") or b.get("xp_per_level"):
            continue
        made = _potion_level(b["name"])
        if made is None or made > level:
            continue
        gain = boosted(level, b) - level if b["static"] else (boosted(level, b) - level) // 2
        rank = (gain, -len(b["skills"]), b["name"])
        for s in skills & set(b["skills"]):
            if gain > 0 and (s not in drunk or rank > drunk[s][0]):
                drunk[s] = (rank, b["label"])
    using += sorted({label for _rank, label in drunk.values()})
    levels = tuple(sorted((s, rank[0]) for s, (rank, _label) in drunk.items()))
    accuracy = 1.0
    if on_task:
        using.append(GUIDE_HELMET[0])
        damage *= 1 + GUIDE_HELMET[1]
        accuracy = 1 + GUIDE_HELMET[2]
    energy = next((e for lvl, e in MONOLITH_ENERGY if level >= lvl), 0)
    relics = tuple(r for r in rotation.relic_sets() if rotation.VIGOUR not in r
                   and sum(rotation.RELICS[n] for n in r) <= energy) or NO_RELICS
    return Buff(tuple(using), damage, accuracy_levels, levels, accuracy=accuracy), relics


@cache
def _monsters() -> dict[str, dict]:
    return data().get("monsters") or {}


# Infobox versions that aren't the fight a player farms: replays, minigames, quest encounters, easier or team modes.
OTHER_VERSIONS = re.compile(r"rumble|dominion tower|dimension of disaster|story|duo|quest|siege|ritual of the mahjarrat"
                            r"|the world wakes|the mighty fall|gregorovic", re.I)


@cache
def monster(name: str) -> dict | None:
    """A monster's stats by page name. A page with versions (keyed "Page#Version") gives its normal-mode version,
    else the toughest one left once replays, minigames, quests, story/duo modes are set aside: for a fight in
    phases that is the main body (Solak's 2,000,000 lifepoints, not a 35,000-lifepoint leg)."""
    m = _monsters().get(name)
    if m is not None:
        return m
    for page in dict.fromkeys((name, name.split(" (")[0])):
        if (m := _monsters().get(page)) is not None:
            return m
        versions = {k.partition("#")[2]: v for k, v in _monsters().items() if v.get("page") == page}
        if not versions:
            continue
        normal = {k: v for k, v in versions.items() if re.search(r"\bnormal\b", k, re.I) and not OTHER_VERSIONS.search(k)}
        pool = normal or {k: v for k, v in versions.items() if not OTHER_VERSIONS.search(k)} or versions
        return max(pool.values(), key=lambda v: v.get("life_points") or 0)
    return None


def best_fight(player: PlayerState, target: dict) -> tuple[str, float, Buff]:
    """(style, DPS, Buff) of the hardest the player can hit a target: the best owned loadout with the damage
    prayer, combat potion and weapon poison they have. For a boss, where everything is switched on; what that
    takes in prayer points is the caller's to cost (recommend/supplies.py)."""
    from ..gear import STYLES

    return max(((s, fitted_dps(player, s, target, buff=b), b) for s in STYLES for b in buffs(player, s, target)),
               key=lambda t: t[1])


def best_style(player: PlayerState, target: dict, buffed: bool = False) -> tuple[str, float]:
    """(style, DPS) of the player's best owned loadout against a target; `buffed` as best_fight."""
    from ..gear import STYLES

    if buffed:
        return best_fight(player, target)[:2]
    return max(((s, fitted_dps(player, s, target)) for s in STYLES), key=lambda t: t[1])


def kills_per_hour(player: PlayerState, name: str, overhead: float = DEFAULT_OVERHEAD_SECONDS, buffed: bool = False
                   ) -> tuple[float, str, float] | None:
    """(kills/h, style, seconds per kill) on a monster with the player's best style; `buffed` as best_fight."""
    m = monster(name)
    if not m or not m.get("life_points"):
        return None
    style, d = best_style(player, m, buffed)
    if d <= 0:
        return None
    seconds = m["life_points"] / d + overhead
    return min(MAX_KILLS_PER_HOUR, 3600 / seconds), style, seconds


def anchor_from_guide(name: str, guide_kph: float, level: int, style: str, gear: str | None = None,
                      on_task: bool = False) -> tuple[float, float]:
    """(overhead seconds per kill, AoE factor) implied by a guide's kill rate, with a guide's setup at
    the guide's level (guide_setup: a typical weapon of the level with the prayer, potion and relics of that
    level on): slower than that setup's single-target kill time means overhead; faster means
    several targets die per kill time (AoE), by the ratio. `gear` names the weapon a guide's rate is for when it
    is not the typical one (a row's `guide_gear`: Havensilver halberd +2): its tier and its bonus on the target.
    `on_task`: the figure is for kills on a Slayer assignment."""
    m = monster(name)
    if not m or not m.get("life_points") or guide_kph <= 0:
        return DEFAULT_OVERHEAD_SECONDS, 1.0
    tier, damage, hit = level, 1.0, 0.0
    if gear:
        from ..gear import _item

        if (item := _item(gear)) is not None:
            tier = min(level, item.tier)
            if (b := item_bonus(gear)) and b[0] in (m.get("susceptible_to") or ()):
                damage, hit = 1 + b[1], b[3]
    buff, relics = guide_setup(level, style, on_task)
    kill = m["life_points"] / max(1e-9, reference_dps(level, tier, m, style, damage, hit, buff, relics))
    per_kill = 3600 / guide_kph
    return (per_kill - kill, 1.0) if per_kill >= kill else (0.0, kill / per_kill)


# A guide's rate reflects a good setup and the spot's spawns, and the sim's rate at a guide's spot was held to 1.1 x
# it until 2026-12-04. The user: that hid the model's errors behind a figure that looked reasonable. A rate past
# this multiple of the guide's is now kept as the sim gives it and flagged: `over_guide` on the row, an "ASSUMED
# rate" line in its assumptions, in the plans that use it and in `radv estimates`. Nothing limits it but the kill
# time and the guide-derived overhead, so where spawns are the real limit the figure is too high: those are the
# errors to find.
OVER_GUIDE_FLAG = 1.1


def over_guide(kph: float, guide_kph: float | None) -> float | None:
    """How many times the guide's kill rate a rate is, when that is past OVER_GUIDE_FLAG; None when it isn't (or
    there is no guide rate to hold it against)."""
    if not guide_kph or kph <= OVER_GUIDE_FLAG * guide_kph:
        return None
    return kph / guide_kph


def over_guide_note(ratio: float, kph: float, where: str = "") -> str:
    return (f"ASSUMED rate: {where + ': ' if where else ''}{kph:,.0f} kills an hour, x{ratio:.2f} the guide's "
            f"{kph / ratio:,.0f} (the sim's figure, unchecked: spawns may not keep up)")


def spot_upkeep(player: PlayerState, name: str, m: dict, style: str, d: float, kph: float, aoe: float = 1.0,
                overhead: float = DEFAULT_OVERHEAD_SECONDS, buff: Buff = NO_BUFF):
    """sustain.Upkeep for fighting `m` (page `name`) in `style` at `kph`, `aoe` of them at a time, with `buff` on."""
    from ..drops import tables
    from . import sustain

    loadout = with_head(fitted_loadout(player, style, m), buff)
    bones = [item for item, chance, *_ in tables()["sources"].get(name, [])
             if item in sustain.BONE_CLASS and isinstance(chance, (int, float)) and chance >= 0.99]
    # Healing abilities heal a share of the damage they deal: ability damage with the target's bonus and the hit chance.
    ad, acc = loadout_stats(player, loadout, buff)
    damage, accuracy, hit = target_bonus(loadout, m, player)
    dealt = ad * damage * buff.damage * hit_chance(acc * accuracy * buff.accuracy, m, style, hit, weapon_attack(loadout))
    return sustain.upkeep(player, m, d, kph, loadout.armour, bones, style, dealt, attackers=aoe, gap_seconds=overhead,
                          extra_drain=buff.drain, extra_doses=buff.doses, extra_using=buff.using, worn=loadout)


def best_buffed(player: PlayerState, name: str, m: dict, style: str, overhead: float, aoe: float,
                on_task: bool = False):
    """(kills/h before upkeep, DPS, sustain.Upkeep or None, Buff) for the way of fighting `m` in `style` that kills
    most once upkeep is counted: a damage prayer and a potion are used where the kills they add outweigh the prayer
    potions and backpack slots they take. `on_task`: with the player's Slayer helmet (kills for an assignment)."""
    best = None
    for buff in buffs(player, style, m, on_task):
        d = fitted_dps(player, style, m, buff=buff)
        if d <= 0:
            continue
        seconds = (m["life_points"] / d) / aoe + overhead
        kph = 3600 / seconds
        keep = spot_upkeep(player, name, m, style, d, kph, aoe, overhead, buff)
        net = kph * (keep.uptime if keep is not None else 1.0)
        if best is None or net > best[0] * 1.001:  # a tie goes to the simpler way
            best = (net, kph, d, keep, buff)
    return best[1:] if best else None


GUIDE_STYLE = {"Attack": "melee", "Strength": "melee", "Defence": "melee", "Melee": "melee", "Ranged": "ranged",
               "Magic": "magic", "Necromancy": "necromancy"}


GUIDE_GEAR_BONUS = 1.5  # what a weapon a guide's rate is quoted for adds on its target (Havensilver: +50% damage)


def method_rows(player: PlayerState) -> list[dict]:
    """Combat and Slayer training spots the guides name, re-rated for the player's gear: the guide sets
    the spot and (through its kill rate) the overhead per kill; the kill time is the player's."""
    from ..cost import _load_wiki_rates, typical_rate, usable_wiki_rows
    from ..drops import tables
    from ..gear import STYLES, best_loadout, typical_damage

    monsters = tables()["monsters"]
    rows = []
    for g_row in usable_wiki_rows(_load_wiki_rates(player.members)):
        skill = g_row["skill"]
        sources = [s for s in g_row.get("drop_sources") or [] if s in monsters]
        # Slayer is not trained at a spot of the player's choosing: mechanics/slayer.py rates the masters.
        if skill not in GUIDE_STYLE or not sources or g_row.get("actions_per_hour"):
            continue
        try:
            rate = typical_rate(g_row)
        except (TypeError, ValueError):
            continue
        src = sources[0]
        key = "slayer_xp" if skill == "Slayer" else "xp"
        per_kill = monsters[src].get(key)
        if not per_kill or not rate:
            continue
        guide_kph = rate / per_kill
        style = GUIDE_STYLE.get(skill) or "melee"
        m = monster(src)
        if not m or not m.get("life_points"):
            continue
        overhead, aoe = anchor_from_guide(src, guide_kph, g_row["level_min"], style, g_row.get("guide_gear"))
        # A combat skill's row is fought in that skill's style, with the player's best loadout for it: the xp is
        # that style's, however much stronger another of the player's styles is. Slayer xp comes in any style.
        used = GUIDE_STYLE[skill] if skill in GUIDE_STYLE else best_style(player, m)[0]
        if skill != "Slayer" and not best_loadout(player, used).ability_damage:
            # No weapon of the style in the bank. A plan to train the style takes getting one as read (the gear track
            # offers it): the spot is rated at the guide's figure x what a typical weapon of the player's level deals
            # against the guide's gear, ASSUMED, not for bare hands (a level 60 account with a warhammer and no bow
            # was 2,267 h from 99 Ranged at 5,000 xp an hour).
            level = min(99, player.level(STYLES[used]))
            guide_tier = min(REF_MAX_TIER, max(g_row["level_min"], level))
            share = min(1.0, typical_damage(used, level) / typical_damage(used, guide_tier))
            if g_row.get("guide_gear"):
                share /= GUIDE_GEAR_BONUS
            rows.append(row(skill, g_row["method"], g_row["level_min"], None, rate * share,
                            requirements=g_row.get("requirements", ""), drop_sources=g_row.get("drop_sources"),
                            assumptions=[f"you hold no {used} weapon: a typical tier {level} one ASSUMED, the guide's "
                                         f"rate x {share:.2f}"],
                            activity=g_row["method"], kills_per_hour=guide_kph * share,
                            figure=g_row.get("figure", "typical")))
            continue
        # Staying alive there (sustain.py): a spot the player doesn't out-heal loses time to bank trips. A damage
        # prayer and a potion are on where they pay for their own upkeep.
        # Slayer xp only comes on assignment: those rows have the Slayer helmet's bonus.
        fought = best_buffed(player, src, m, used, overhead, aoe, on_task=skill == "Slayer")
        if fought is None:
            continue
        kph, _d, keep, buff = fought
        if keep is not None:
            kph *= keep.uptime
        how = f"~{aoe:.1f} targets per kill time (AoE, from the guide)" if aoe > 1 else \
            f"{overhead:.0f}s overhead per kill (from the guide)"
        over = over_guide(kph, guide_kph)
        setup = guide_setup(g_row["level_min"], style)[0].using
        # The row has no upper level (cost.open_ended) and is the sim's own figure, whatever kind the guide's was:
        # a best-case guide figure is in the anchor, and said.
        rows.append(row(skill, g_row["method"], g_row["level_min"], None, kph * per_kill,
                        requirements=g_row.get("requirements", ""), drop_sources=g_row.get("drop_sources"),
                        assumptions=[how, "your Revolution bar simulated ability by ability; "
                                          "guide setup ASSUMED = level " + str(g_row["level_min"]) + ", "
                                          + (g_row.get("guide_gear") or f"tier {min(g_row['level_min'], REF_MAX_TIER)}")
                                          + "".join(f", {u}" for u in setup) + ", relic powers",
                                     *(["the guide's figure is its best case"] if g_row.get("figure") == "max" else []),
                                     *([keep.describe()] if keep is not None else []),
                                     *(u for u in buff.using if "on assignment" in u),
                                     *([over_guide_note(over, kph)] if over else [])],
                        sustained=keep.sustainable if keep is not None else None,
                        activity=g_row["method"], kills_per_hour=kph,
                        **({"over_guide": round(over, 2)} if over else {}),
                        **({"potion": list(buff.potion)} if buff.potion else {})))
    return rows
