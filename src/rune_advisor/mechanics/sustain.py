"""Staying alive in a fight: the damage a monster deals, what the player gets back for free, and the food and prayer
potions left to pay for. The aim is that anything that helps (a protection prayer, Soul Split, the Vampyrism aspect,
Devotion, a bone necklace with the bonecrusher, better food) shows up as fewer supplies per hour without being
listed anywhere as "good": it is in SOURCES below with what it does, and a player who has it gets its effect.

Incoming damage (the monster's wiki record, mechanics.json):
- it attacks every `attack_rate` ticks in its primary style, landing with the Hit chance page's formula turned
  round: affinity x its accuracy / the player's armour rating (worn armour + the Defence level's bonus), with the
  neutral player affinity (55);
- a landed hit averages half its max hit (assumed uniform). A boss's mechanics, specials and phases are not in the
  record: for bosses this is a rough figure, and callers flag it. A listed max hit of the player's whole life
  points or more is a mechanic to avoid, not an attack to out-eat: no estimate then.

What comes back (each needs what the wiki says it needs; `Setup` lists the ones in use):
- natural regeneration: 0.1% of max life points (100 x Constitution) every 6 s;
- one overhead prayer: a protection prayer (half the damage of its style, 150 prayer points a minute), or Soul Split
  (Prayer 92, The Temple at Senntisten: 10% of a hit's first 2,000 damage, 5% of the next 2,000, 1.25% beyond; 300
  points a minute);
- Devotion (One Piercing Note): protection blocks everything for 9.6 s of each minute it is used on cooldown;
- one aspect (Desert Treasure): Vampyrism (Magic 69) heals 5% of each hit dealt, at most 50; Penance (Magic 67)
  turns 5% of each hit taken into prayer points, at most 100;
  both assumed to stay up whatever style is fought with (cast from the Ancient book, 12 minutes a cast);
- a bone necklace with the bonecrusher: prayer points per bone the kill drops (twisted bird skull 50; split
  dragontooth 50/100/100 and demon horn 50/100/150 for ordinary/big/dragon-class bones).
Every combination the player can use is a `Setup`; the caller picks the cheapest to supply (sustain_cost.py).

Not modelled yet: Necromancy's own healing (Blood Siphon, the vengeful ghost), tank armour's damage reduction,
prayer bonus on drain, the rune cost of an aspect, a prayer renewal's six-minute trickle (counted as a lump), Rapid Renewal, the Regenerate ability between kills, eating's adrenaline cost, familiars.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

from ..models import PlayerState
from .combat import GCD_SECONDS, g

TICK_SECONDS = 0.6
PLAYER_AFFINITY = 55  # neutral; the armour's style can move it +-10 (not modelled)
HITS_PER_GCD = 2.0  # assumption: the average ability lands its damage in two hits (per-hit caps depend on it)
REGEN_SHARE_PER_SECOND = 0.001 / 6
PROTECT_LEVEL = {"magic": 37, "ranged": 40, "melee": 43, "necromancy": 46}
PROTECT_REDUCTION = 0.5
PROTECT_DRAIN = 150 / 60  # prayer points a second
SOUL_SPLIT = {"level": 92, "quest": "The Temple at Senntisten", "drain": 300 / 60}
DEVOTION = {"quest": "One Piercing Note", "seconds": 9.6, "cooldown": 60.0}
ASPECT_QUEST = "Desert Treasure"
VAMPYRISM = {"level": 69, "share": 0.05, "cap": 50}
PENANCE = {"level": 67, "share": 0.05, "cap": 100}
# Prayer points a bone restores with each necklace worn and the bonecrusher crushing: (ordinary, big, dragon-class).
NECKLACES = {"Twisted bird skull necklace": (50, 50, 50), "Split dragontooth necklace": (50, 100, 100),
             "Demon horn necklace": (50, 100, 150)}
BONE_CLASS = {**dict.fromkeys(("Bones", "Burnt bones", "Bat bones"), 0),
              **dict.fromkeys(("Big bones", "Baby dragon bones", "Jogre bones", "Wyvern bones"), 1),
              **dict.fromkeys(("Dragon bones", "Dinosaur bones", "Dagannoth bones", "Ourg bones", "Airut bones",
                               "Frost dragon bones", "Hardened dragon bones", "Reinforced dragon bones"), 2)}
BONECRUSHER_VARS = ("TOOLBELT_BONECRUSHER", "TOOLBELT_BONECRUSHER_BOUGHT")
# Life points a food heals (the wiki's Food page; since March 2026 the full value at any Constitution level).
FOOD = {"Trout": 375, "Salmon": 625, "Tuna": 750, "Lobster": 1200, "Swordfish": 1400, "Monkfish": 1600, "Shark": 2000,
        "Sea turtle": 2050, "Great white shark": 2100, "Cavefish": 2200, "Manta ray": 2275, "Rocktail": 2300,
        "Sailfish": 2400, "Tuna potato": 2125, "Rocktail soup": 2500, "Sailfish soup": 2600,
        "Blue blubber jellyfish": 2250, "Green blubber jellyfish": 1500}
# Prayer points a dose restores at a Prayer level: (per level, flat). The renewal's come over six minutes.
PRAYER_DOSES = {"Prayer potion": (2.5, 70), "Super restore": (2.5, 80), "Super prayer": (3.5, 70),
                "Prayer renewal": (4.3, 120)}


def _done(player: PlayerState, quest: str) -> bool:
    q = player.quests.get(quest)
    return q is not None and q.done


@dataclass(frozen=True)
class Attack:
    style: str
    max_hit: float
    interval: float  # seconds between attacks
    hit_chance: float

    @property
    def per_hit(self) -> float:
        return self.max_hit / 2

    @property
    def per_second(self) -> float:
        return self.hit_chance * self.per_hit / self.interval


def max_life_points(player: PlayerState) -> float:
    return 100.0 * max(10, player.level("Constitution" if "Constitution" in player.skills else "Hitpoints"))


def attack(player: PlayerState, monster: dict, armour: float = 0.0) -> Attack | None:
    """The monster's attack on this player, or None when its record has no max hit."""
    hits = {s: monster.get(f"{s}_max_hit") or 0 for s in ("melee", "ranged", "magic")}
    style = monster.get("primary_attack_style")
    if not hits.get(style):
        # A style the record has no max hit for (Necromancy; a boss listing only its special): the largest it lists.
        best = max(hits, key=hits.get)
        if hits[best]:
            style = style if style in PROTECT_LEVEL else best
            max_hit = hits[best]
        elif monster.get("special_max_hit"):
            style, max_hit = style if style in PROTECT_LEVEL else "melee", monster["special_max_hit"]
        else:
            return None
    else:
        max_hit = hits[style]
    if max_hit >= max_life_points(player):
        return None  # a figure that would kill in one hit is a mechanic to be avoided, not the attack to out-eat
    accuracy = monster.get(f"{style}_accuracy") or max(monster.get(f"{s}_accuracy") or 0 for s in hits)
    rating = armour + g(player.level("Defence"))
    chance = min(1.0, PLAYER_AFFINITY / 100 * accuracy / max(1.0, rating)) if accuracy else 1.0
    return Attack(style, float(max_hit), (monster.get("attack_rate") or 4) * TICK_SECONDS, chance)


def soul_split_heal(hit: float) -> float:
    return 0.10 * min(hit, 2000) + 0.05 * max(0.0, min(hit, 4000) - 2000) + 0.0125 * max(0.0, hit - 4000)


def bone_prayer(player: PlayerState, bones: list[str]) -> tuple[float, str | None]:
    """(prayer points a kill restores, the necklace) from the bones a kill always drops."""
    if not (any(player.vars.get(v) for v in BONECRUSHER_VARS) or "Bonecrusher" in player.holdings):
        return 0.0, None
    held = [n for n in NECKLACES if n in player.holdings]
    classes = [BONE_CLASS[b] for b in bones if b in BONE_CLASS]
    if not held or not classes:
        return 0.0, None
    best = max(held, key=lambda n: sum(NECKLACES[n][c] for c in classes))
    return float(sum(NECKLACES[best][c] for c in classes)), best


@dataclass
class Setup:
    """One way to stand in the fight: what is switched on, and what it leaves to cover per second of fighting."""
    using: list[str] = field(default_factory=list)
    damage: float = 0.0  # life points lost a second after reductions
    healing: float = 0.0  # life points back a second, free
    drain: float = 0.0  # prayer points spent a second
    restore: float = 0.0  # prayer points back a second, free

    @property
    def food(self) -> float:
        """Life points a second that food has to cover."""
        return max(0.0, self.damage - self.healing)

    @property
    def potions(self) -> float:
        """Prayer points a second that potions have to cover."""
        return max(0.0, self.drain - self.restore)


def setups(player: PlayerState, monster: dict, dps: float, kills_per_hour: float = 0.0, armour: float = 0.0,
           bones: list[str] = ()) -> list[Setup]:
    """Every combination of overhead prayer and aspect the player can use against this monster."""
    atk = attack(player, monster, armour)
    if atk is None:
        return []
    prayer_level, magic = player.level("Prayer"), player.level("Magic")
    overheads = ["none"]
    if prayer_level >= PROTECT_LEVEL.get(atk.style, 999):
        overheads.append("protect")
    if prayer_level >= SOUL_SPLIT["level"] and _done(player, SOUL_SPLIT["quest"]):
        overheads.append("soul split")
    aspects = ["none"]
    if _done(player, ASPECT_QUEST):
        aspects += [name for name, a in (("vampyrism", VAMPYRISM), ("penance", PENANCE)) if magic >= a["level"]]
    devotion = _done(player, DEVOTION["quest"])
    regen = max_life_points(player) * REGEN_SHARE_PER_SECOND
    hit_dealt = dps * GCD_SECONDS / HITS_PER_GCD
    hits_dealt = HITS_PER_GCD / GCD_SECONDS  # a second
    per_kill, necklace = bone_prayer(player, list(bones))
    out = []
    for overhead, aspect in product(overheads, aspects):
        s = Setup(healing=regen, damage=atk.per_second)
        landed = atk.per_hit
        if overhead == "protect":
            blocked = PROTECT_REDUCTION
            s.using.append(f"Protect from {atk.style.title()}")
            if devotion:
                up = DEVOTION["seconds"] / DEVOTION["cooldown"]
                blocked += (1 - PROTECT_REDUCTION) * up
                s.using.append("Devotion on cooldown")
            s.damage *= 1 - blocked
            landed *= 1 - PROTECT_REDUCTION
            s.drain += PROTECT_DRAIN
        elif overhead == "soul split":
            s.using.append("Soul Split")
            s.healing += soul_split_heal(hit_dealt) * hits_dealt
            s.drain += SOUL_SPLIT["drain"]
        if aspect == "vampyrism":
            s.using.append("Vampyrism aspect")
            s.healing += min(VAMPYRISM["cap"], VAMPYRISM["share"] * hit_dealt) * hits_dealt
        elif aspect == "penance":
            if not s.drain:
                continue  # prayer points with nothing to spend them on
            s.using.append("Penance aspect")
            s.restore += min(PENANCE["cap"], PENANCE["share"] * landed) * atk.hit_chance / atk.interval
        if per_kill and s.drain:
            s.using.append(f"{necklace} with the bonecrusher")
            s.restore += per_kill * kills_per_hour / 3600
        out.append(s)
    return out
