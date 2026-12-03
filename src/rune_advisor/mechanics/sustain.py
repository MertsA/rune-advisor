"""Staying alive in a fight: the damage a monster deals, what the player gets back for free, and the food and prayer
potions left to pay for. The aim is that anything that helps (a protection prayer, Soul Split, the Vampyrism aspect,
Devotion, a bone necklace with the bonecrusher, better food) shows up as fewer supplies per hour without being
listed anywhere as "good": it is in SOURCES below with what it does, and a player who has it gets its effect.

Incoming damage (the monster's wiki record, mechanics.json):
- it attacks every `attack_rate` ticks in its primary style, landing with the Hit chance page's formula turned
  round: affinity x its accuracy / the player's armour rating (worn armour + the Defence level's bonus), with the
  affinity of the armour worn against that style (player_affinity: 50 / 60 / 70 by class); tank armour takes
  its PvM reduction off the hit (tank_reduction);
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
- the style's own healing, as part of its rotation (STYLE_HEALS, in ability damage): Necromancy's vengeful ghost
  (level 40: 20% ability damage every 4.2 s, healing 140% of it, an ectoplasm per 42 s conjure) and Blood Siphon
  (36: about 4.5 hits of 25% healing 70%, every 45 s; assumed to land on a lone target); melee's Dismember,
  Slaughter and Massacre (Attack 50 / 60 / 75, since March 2026: bleeds of 240% / 540% / 720% ability damage healing
  4% / 6% / 12% of it, the chain assumed once every 36 s); a bleed heals in proportion to how much of it the target
  lives through;
- Regenerate between kills where there is a gap: 0.2% of max life points per 1% adrenaline, of the adrenaline the
  kill built (9% a global cooldown) that the rotation didn't spend (REGENERATE_KEPT, assumed half);
- a bone necklace with the bonecrusher: prayer points per bone the kill drops (twisted bird skull 50; split
  dragontooth 50/100/100 and demon horn 50/100/150 for ordinary/big/dragon-class bones).
Special attacks with a known figure (SPECIALS: the sanguine crawler's and creeper's floor burst, through
protection prayers in place of every sixth attack; measured) are damage on top, assumed taken (stepping off it isn't modelled).
An antisanguine potion (ANTISANGUINE: 20%, super and extreme 40% off those specials, a dose per 6 or 12 minutes) is
a setup of its own where the monster has such a special: held doses, else made by an ironman who can (level and
quest), its doses as backpack slots. Specials the wiki only names (the sanguine werewolf's stacking bleed, the
ravenous strigoi's life drain, the Ghrazi fight) aren't counted.
Measured on the beta, 2026-12-03 (private dev session notes): a sanguine bogolin hits the player when it dies
(DEATH_HITS: ~280 on average over ten deaths, 60-510; protection prayers don't reduce it, an antisanguine does, and
only being out of reach avoids it, which a melee monster closing in rarely allows: taken on every kill, the user's
rule), and three to four of them attack at once in their village (ATTACKERS; the cap is MAX_ATTACKERS = 4).
Every combination the player can use is a `Setup`; the caller picks the cheapest to supply (sustain_cost.py).

`upkeep` turns the cheapest setup into what a training spot feels: the food and potions an hour as backpack slots,
a bank trip per SUPPLY_SLOTS of them, and so the share of the hour spent fighting. A spot the player out-heals
loses nothing; one they don't loses time in proportion (bank trips, and for an ironman the time making the
supplies), which is how "not sustainable in this gear, fine with a Salve amulet" shows in a kill rate.

Not modelled yet: Blood Barrage and the other blood spells,
prayer bonus on drain, the rune cost of an aspect, a prayer renewal's six-minute trickle (counted as a lump), Rapid Renewal, the Regenerate ability between kills, eating's adrenaline cost, familiars.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

from ..models import PlayerState
from .combat import GCD_SECONDS, g

TICK_SECONDS = 0.6
# How easily a style lands on the player (the Affinity page, since the Combat Style Modernisation): each worn
# piece counts 70 against the style its class is weak to, 50 against the one it is strong against, 60 otherwise
# (hybrid, Necromancy and classless pieces, and Necromancy attacks: always 60), averaged by the pieces' armour.
PLAYER_AFFINITY = 60
WEAK_TO = {"melee": "magic", "ranged": "melee", "magic": "ranged"}  # armour class -> the style that lands on it
STRONG_AGAINST = {"melee": "ranged", "ranged": "magic", "magic": "melee"}
# Tank armour in PvM (the Armour page): each of head, body, legs, gloves, boots takes 0.02% a level off damage, a
# shield 0.1% a level. The equipment table doesn't say which pieces are tank: taken as class armour with no damage
# bonus (power armour's mark).
TANK_SLOTS = ("head", "torso", "legs", "hands", "feet")
TANK_PIECE, TANK_SHIELD = 0.0002, 0.001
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
# A style's own healing: (name, the skill and level it needs, ability damage healed per use, seconds between uses,
# seconds the target has to live for the whole of it: a bleed cut short by the kill heals that much less).
STYLE_HEALS = {
    "necromancy": [("Vengeful ghost", "Necromancy", 40, 1.40 * 0.20, 4.2, 0.0),
                   ("Blood Siphon", "Necromancy", 36, 0.70 * 4.5 * 0.25, 45.0, 5.4)],
    "melee": [("Dismember", "Attack", 50, 0.04 * 2.40, 36.0, 9.6), ("Slaughter", "Attack", 60, 0.06 * 5.40, 36.0, 10.8),
              ("Massacre", "Attack", 75, 0.12 * 7.20, 36.0, 14.4)],
}
ADRENALINE_PER_SECOND = 9 / 1.8  # a basic ability's 9% each global cooldown
REGENERATE_KEPT = 0.5  # assumption: the share of the adrenaline a kill builds that is left for Regenerate
REGENERATE_SHARE = 0.002  # of max life points per 1% adrenaline
REGENERATE_GAP_SECONDS = 3.0  # the gap between kills it needs (it can't be used in combat)
# Special attacks: {monster page: (damage, after every N attacks, what reduces it)}; they pass protection prayers.
# The burst takes the sixth attack's place. Measured on the beta, 2026-12-03, on creepers: 771 each time (the wiki
# says 1,114, "reduced by tank armour": the player wore a mix), 463 = 60% with a super antisanguine.
SPECIALS = {"Sanguine crawler": (771, 5, "antisanguine"), "Sanguine creeper": (771, 5, "antisanguine")}
# Monsters whose ordinary attacks the potion blunts as well (creepers: hits of 347-495 under a protection prayer
# fell to 211-294 with a super antisanguine, the same 40%; crawlers assumed alike).
SANGUINE_ATTACKS = {"Sanguine crawler", "Sanguine creeper"}
# Damage a monster deals to the player when it dies: {page: (mean life points, what reduces it)}. Measured.
DEATH_HITS = {"Sanguine bogolin": (280.0, "antisanguine")}
# How many attack at once where that was counted in game (else the spot's AoE factor stands in).
ATTACKERS = {"Sanguine bogolin": 3.5}
# Antisanguine potions, best first: (name, share of a sanguine special taken off, minutes a dose, Herblore level
# to make it, quest; Heralds of Crimson only needs starting for the super potion: asked in full here).
ANTISANGUINE = (("Extreme antisanguine", 0.4, 12, 85, "Heralds of Crimson"),
                ("Super antisanguine", 0.4, 6, 55, "Heralds of Crimson"),
                ("Antisanguine", 0.2, 6, 15, "Hearts of Sanguine"))
# A bleed that runs while the monster is fought (measured on the beta, 2026-12-03, runs W1-W4): (damage a tick of
# the bleed, ticks between them, the style it is dealt as, what blunts it). A sanguine werewolf's: ~265 (190-340)
# every 3 ticks from its first hit until ~12 ticks after its last, the same at 1 stack as at 7; untouched by
# Protect from Melee, halved by Deflect Magic, 40% off under a super antisanguine (which leaves its melee hits alone).
BLEEDS = {"Sanguine werewolf": (265.0, 3, "magic", "antisanguine")}
# A poisonous monster (the infobox's flag): the Poison page gives no figure per monster. Each has its own
# strength, readable in COMBATV2_POISON_DAMAGE once poisoned (beta, 2026-12-03): an exiled kalphite marauder's 75
# (max hit 280), a poison spider's 300 (max hit 600), so it doesn't follow the max hit closely. A hit lands every
# 16 ticks, 18-19 a poisoning, at ~0.35-1.1 of the strength (marauder 41-69 then 21-41 as it ran out, spider
# 108-327): ~0.8 on average. ASSUMED for monsters not measured: a strength of 0.45 of the largest max hit (the
# three read 0.27, 0.5 and 0.57). An antipoison's dose stops it for its minutes (each potion's page); the anti-poison totem (Daemonheim
# Rewards, pocket slot) for good.
# Getting poisoned takes a landed hit and luck (the user: the spider "took forever", the marauders were quick): the
# marauders' 4th landed hit did it, with several on the player, the spider's 7th, over 70 seconds of mostly misses.
# A poison scorpion's 3rd, and its next hit poisoned again: the counter went back to 19 with a poison hit at once.
# Taken as 1 in 5 landed hits (three poisonings in 14; a player's weapon poison is 1 in 8); a poisoning then runs
# its 18 hits, and each fresh one while poisoned adds a hit. So the poison taken follows how often the monster lands.
POISON_CHANCE, POISON_HITS = 1 / 5, 18
POISON_STRENGTH = {"Exiled kalphite marauder": 75.0, "Poison spider": 300.0, "Poison Scorpion": 400.0}  # max hit 700
POISON_SHARE, POISON_HIT, POISON_SECONDS = 0.45, 0.8, 9.6
# Flagged poisonous, but not this poison: a living wyvern's "strong wyvern poison" never touched the poison
# variables and took 1,473 / 603 / 2,493 / 3,571 in ten ticks beside its icy breath (beta, 2026-12-03: dead in 6 s
# at Slayer 95). A mechanic of its own, not modelled; an antipoison or the totem is not credited there.
NOT_ORDINARY_POISON = {"Wyvern"}
ANTIPOISONS = (("Antipoison++", 12), ("Super antipoison", 6), ("Antipoison", 3))
ANTIPOISON_TOTEM = "Anti-poison totem"
SUPPLY_SLOTS = 24  # assumption: backpack slots given to food and potions
BANK_TRIP_SECONDS = 90.0  # assumption: there and back
# An ironman's supplies are made by hand: seconds each (assumptions, until the gatherer's own costs are used here;
# recommend/supplies.py already costs boss supplies that way). Other accounts buy them: no time counted.
STOCK_HOURS = 20.0  # what the bank holds is free while it covers this many hours of the fight
MAX_ATTACKERS = 4.0  # an area spot's speed-up over one target says several die together, not how many hit at once
IRONMAN_FOOD_SECONDS = 12.0  # caught and cooked
IRONMAN_POTION_SECONDS = 120.0  # a four-dose prayer potion: herb, secondary, mixing
# The best fish a Cooking level cooks, for a player with no food in the bank.
COOKED_AT = {"Trout": 15, "Salmon": 25, "Tuna": 30, "Lobster": 40, "Swordfish": 45, "Monkfish": 62, "Shark": 80,
             "Cavefish": 88, "Rocktail": 93}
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


def _armour_pieces(worn) -> list:
    return [i for slot, i in worn.slots.items() if "weapon" not in slot and slot != "ammo" and i.armour > 0]


def player_affinity(worn, style: str) -> float:
    """The affinity of an attack in `style` against a gear.Loadout (None: the neutral 60)."""
    pieces = _armour_pieces(worn) if worn is not None else []
    total = sum(i.armour for i in pieces)
    if not total or style not in STRONG_AGAINST:
        return PLAYER_AFFINITY
    return sum(i.armour * (70 if WEAK_TO.get(i.cls) == style else 50 if STRONG_AGAINST.get(i.cls) == style else 60)
               for i in pieces) / total


def tank_reduction(worn) -> float:
    """The share of PvM damage a loadout's tank pieces take off."""
    if worn is None:
        return 0.0
    out = 0.0
    for slot, i in worn.slots.items():
        if i.cls in STRONG_AGAINST or i.cls == "necromancy":
            if i.armour > 0 and not i.bonus:
                out += TANK_PIECE * i.tier if slot in TANK_SLOTS else TANK_SHIELD * i.tier if slot == "off-hand" else 0.0
    return out


def attack(player: PlayerState, monster: dict, armour: float = 0.0, worn=None) -> Attack | None:
    """The monster's attack on this player (wearing the gear.Loadout `worn`, when given), or None when its record
    has no max hit."""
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
    chance = min(1.0, player_affinity(worn, style) / 100 * accuracy / max(1.0, rating)) if accuracy else 1.0
    return Attack(style, float(max_hit) * (1 - tank_reduction(worn)), (monster.get("attack_rate") or 4) * TICK_SECONDS, chance)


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
    doses: float = 0.0  # doses a second of another potion carried for the fight (an antisanguine)
    dose_item: str | None = None
    dose_made: bool = False  # not in the bank: an ironman makes them
    carried: list[tuple[str, float, bool]] = field(default_factory=list)  # further potions: (item, doses a second, made)

    @property
    def food(self) -> float:
        """Life points a second that food has to cover."""
        return max(0.0, self.damage - self.healing)

    @property
    def potions(self) -> float:
        """Prayer points a second that potions have to cover."""
        return max(0.0, self.drain - self.restore)


def style_heals(player: PlayerState, style: str | None, ability_damage: float, kill_seconds: float = 0.0
                ) -> list[tuple[str, float]]:
    """(name, life points a second) of the healing a style's own abilities give this player, against targets that
    live `kill_seconds` (0: long enough for everything)."""
    out = []
    for name, skill, level, share, every, over in STYLE_HEALS.get(style, ()):
        if player.level(skill) >= level:
            lands = min(1.0, kill_seconds / over) if over and kill_seconds else 1.0
            out.append((name, share * ability_damage / every * lands))
    return out


def antisanguine(player: PlayerState) -> tuple[str, float, float, bool] | None:
    """(potion, share taken off, doses a second, whether it still has to be made) of the best antisanguine the
    player holds, else the best they can make."""
    held = {name for name, *_ in ANTISANGUINE if any(player.holdings.get(f"{name} ({d})") for d in range(1, 7))}
    herblore = player.level("Herblore")
    for name, share, minutes, level, quest in ANTISANGUINE:
        if name in held:
            return name, share, 1 / (minutes * 60), False
    for name, share, minutes, level, quest in ANTISANGUINE:
        if herblore >= level and _done(player, quest):
            return name, share, 1 / (minutes * 60), True
    return None


def antipoison(player: PlayerState) -> tuple[str, float, bool] | None:
    """(what stops poison, doses a second, whether it has to be made): the totem when owned (no doses), else the
    longest antipoison held, else plain antipoison made."""
    if player.holdings.get(ANTIPOISON_TOTEM):
        return ANTIPOISON_TOTEM, 0.0, False
    for name, minutes in ANTIPOISONS:
        if any(player.holdings.get(f"{name} ({d})") for d in range(1, 7)):
            return name, 1 / (minutes * 60), False
    name, minutes = ANTIPOISONS[-1]
    return name, 1 / (minutes * 60), True


def poison_taken(monster: dict, landed_per_second: float | None = None) -> float:
    """Life points a second a poisonous monster's poison takes (measured for a few, else assumed: POISON_SHARE)."""
    if not monster.get("is_poisonous") or monster.get("page") in NOT_ORDINARY_POISON:
        return 0.0
    top = max(monster.get(f"{s}_max_hit") or 0 for s in ("melee", "ranged", "magic"))
    strength = POISON_STRENGTH.get(monster.get("page") or "", POISON_SHARE * top)
    full = strength * POISON_HIT / POISON_SECONDS
    if landed_per_second is None:  # while poisoned
        return full
    # Waiting 1 / rate for a poisoning that then lasts its hits: the share of the time it is running.
    fresh = landed_per_second * POISON_CHANCE  # poisonings a second
    lasting = fresh * POISON_HITS * POISON_SECONDS
    share = lasting / (1 + lasting)
    return full * share + fresh * share * strength * POISON_HIT


def setups(player: PlayerState, monster: dict, dps: float, kills_per_hour: float = 0.0, armour: float = 0.0,
           bones: list[str] = (), style: str | None = None, ability_damage: float = 0.0, attackers: float = 1.0,
           gap_seconds: float = 0.0, extra_drain: float = 0.0, extra_using: tuple[str, ...] = (),
           worn=None) -> list[Setup]:
    """Every combination of overhead prayer and aspect the player can use against this monster, fought in `style`
    with `attackers` of them hitting at once and `gap_seconds` between kills."""
    atk = attack(player, monster, armour, worn)
    if atk is None:
        return []
    prayer_level, magic = player.level("Prayer"), player.level("Magic")
    page = monster.get("page") or ""
    bleed = BLEEDS.get(page)
    overheads = [("none", None)]
    # A protection prayer against the monster's attacks, or against its bleed where that is another style's damage.
    for against in dict.fromkeys([atk.style, *([bleed[2]] if bleed else [])]):
        if prayer_level >= PROTECT_LEVEL.get(against, 999):
            overheads.append(("protect", against))
    if prayer_level >= SOUL_SPLIT["level"] and _done(player, SOUL_SPLIT["quest"]):
        overheads.append(("soul split", None))
    bleeding = bleed[0] / (bleed[1] * TICK_SECONDS) * (1 - tank_reduction(worn)) if bleed else 0.0
    poisoned = poison_taken(monster, atk.hit_chance / atk.interval
                            * min(MAX_ATTACKERS, max(1.0, attackers, ATTACKERS.get(page, 0.0))))
    cure = antipoison(player) if poisoned else None
    aspects = ["none"]
    if _done(player, ASPECT_QUEST):
        aspects += [name for name, a in (("vampyrism", VAMPYRISM), ("penance", PENANCE)) if magic >= a["level"]]
    devotion = _done(player, DEVOTION["quest"])
    regen = max_life_points(player) * REGEN_SHARE_PER_SECOND
    kill_seconds = monster["life_points"] / dps if dps > 0 and monster.get("life_points") else 0.0
    own = style_heals(player, style, ability_damage, kill_seconds)
    # Regenerate between kills: the adrenaline a second of fighting builds and keeps, as life points.
    regenerate = (ADRENALINE_PER_SECOND * REGENERATE_KEPT * REGENERATE_SHARE * max_life_points(player)
                  if gap_seconds >= REGENERATE_GAP_SECONDS and kill_seconds > 0 else 0.0)
    hit_dealt = dps * GCD_SECONDS / HITS_PER_GCD
    hits_dealt = HITS_PER_GCD / GCD_SECONDS  # a second
    per_kill, necklace = bone_prayer(player, list(bones))
    out = []
    # A special with a known figure, a second, from each attacker; with and without the potion that blunts it.
    special = SPECIALS.get(page)
    burst = special[0] * (1 - tank_reduction(worn)) / ((special[1] + 1) * atk.interval) if special else 0.0
    ordinary = special[1] / (special[1] + 1) if special else 1.0  # the attacks the special doesn't replace
    # A hit at each death, a second of fighting: the kills an hour over the share of the hour spent fighting.
    death = DEATH_HITS.get(page)
    dying = 0.0
    if death and kill_seconds > 0:
        dying = death[0] * (kills_per_hour / 3600 / min(1.0, kill_seconds * kills_per_hour / 3600)
                            if kills_per_hour else 1 / kill_seconds)
    blunted = {x[2] for x in (special,) if x} | {x[1] for x in (death,) if x} | {x[3] for x in (bleed,) if x}
    potion = antisanguine(player) if "antisanguine" in blunted else None
    attackers = max(attackers, ATTACKERS.get(page, 0.0))
    cures = (False,) if not poisoned else (True,) if cure[1] == 0 else (False, True)  # an owned totem is just worn
    for (overhead, against), aspect, drunk, cured in product(overheads, aspects, (False, True) if potion else (False,),
                                                            cures):
        attackers = min(MAX_ATTACKERS, max(1.0, attackers))
        s = Setup(healing=regen + sum(h for _, h in own) + regenerate,
                  damage=atk.per_second * attackers * ordinary * (1 - potion[1] if drunk and page in SANGUINE_ATTACKS else 1.0),
                  drain=extra_drain)  # a damage prayer on beside the overhead (combat.Buff)
        s.using += [*extra_using] + [name for name, _ in own] + (["Regenerate between kills"] if regenerate else [])
        landed = atk.per_hit
        bled = bleeding * (1 - potion[1] if drunk else 1.0)
        if overhead == "protect":
            blocked = PROTECT_REDUCTION
            s.using.append(f"Protect from {against.title()}")
            if devotion:
                up = DEVOTION["seconds"] / DEVOTION["cooldown"]
                blocked += (1 - PROTECT_REDUCTION) * up
                s.using.append("Devotion on cooldown")
            if against == atk.style:
                s.damage *= 1 - blocked
                landed *= 1 - PROTECT_REDUCTION
            if bleed and against == bleed[2]:
                bled *= 1 - blocked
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
            s.restore += min(PENANCE["cap"], PENANCE["share"] * landed) * atk.hit_chance / atk.interval * attackers
        if per_kill and s.drain:
            s.using.append(f"{necklace} with the bonecrusher")
            s.restore += per_kill * kills_per_hour / 3600
        if burst:
            s.damage += burst * attackers * (1 - potion[1] if drunk else 1.0)
            s.using.append(f"its special attack taken ({special[0]:,} every {special[1]} attacks)")
        if dying:
            s.damage += dying * (1 - potion[1] if drunk else 1.0)
            s.using.append(f"a hit of ~{death[0]:.0f} at each death (measured)")
        if bled:
            s.damage += bled
            s.using.append(f"its bleed taken (~{bleed[0]:.0f} every {bleed[1]} ticks, measured)")
        if poisoned and cured:
            s.using.append(cure[0])
            if cure[1]:
                s.carried.append((cure[0], cure[1], cure[2]))
        elif poisoned:
            s.damage += poisoned
            how = "measured" if page in POISON_STRENGTH else "ASSUMED size"
            s.using.append(f"its poison taken (~{poisoned * POISON_SECONDS:.0f} every {POISON_SECONDS:g} s, {how})")
        if drunk:
            s.using.append(potion[0])
            s.doses, s.dose_item, s.dose_made = potion[2], potion[0], potion[3]
        out.append(s)
    return out


def best_food(player: PlayerState) -> tuple[str, float]:
    """(food, life points) of the best food the player holds, else the best fish their Cooking level cooks."""
    held = [f for f in FOOD if player.holdings.get(f)]
    if held:
        best = max(held, key=FOOD.get)
        return best, FOOD[best]
    cooking = player.level("Cooking")
    best = max((f for f, lvl in COOKED_AT.items() if lvl <= cooking), key=FOOD.get, default="Trout")
    return best, FOOD[best]


def prayer_dose(player: PlayerState) -> tuple[str, float]:
    """(potion, prayer points a dose) of the best prayer potion held, else the plain prayer potion."""
    level = player.level("Prayer")
    held = [f for f in PRAYER_DOSES if any(player.holdings.get(f"{f} ({d})") for d in range(1, 7))]
    best = max(held or ["Prayer potion"], key=lambda f: PRAYER_DOSES[f][0] * level + PRAYER_DOSES[f][1])
    return best, PRAYER_DOSES[best][0] * level + PRAYER_DOSES[best][1]


@dataclass
class Upkeep:
    uptime: float  # share of the hour left for fighting once bank trips (and an ironman's supply making) are taken out
    setup: Setup
    food: tuple[str, float]  # (item, an hour of fighting)
    potions: tuple[str, float]  # (potion, four-dose potions an hour of fighting)
    trips: float  # bank trips an hour of fighting
    making: float = 0.0  # an ironman's hours making the supplies, per hour of fighting

    @property
    def sustainable(self) -> bool:
        return self.trips < 0.05

    def describe(self) -> str:
        how = " + ".join(self.setup.using) or "no prayer or healing"
        if self.sustainable:
            return f"sustained with {how}"
        parts = [f"{n:,.0f} {item}" for item, n in (self.food, self.potions) if n >= 0.5]
        making = (f", ~{self.making * 60:.0f} min making them (assumed {IRONMAN_FOOD_SECONDS:.0f}s a food, "
                  f"{IRONMAN_POTION_SECONDS:.0f}s a potion)") if self.making else ""
        return (f"not sustained ({how}): ~{' and '.join(parts)} an hour of fighting, a bank trip every "
                f"{60 / self.trips:.0f} min{making} ({self.uptime:.0%} of the time left for kills)")


def upkeep(player: PlayerState, monster: dict, dps: float, kills_per_hour: float, armour: float = 0.0,
           bones: list[str] = (), style: str | None = None, ability_damage: float = 0.0, attackers: float = 1.0,
           gap_seconds: float = 0.0, extra_drain: float = 0.0, extra_doses: float = 0.0,
           extra_using: tuple[str, ...] = (), worn=None) -> Upkeep | None:
    """What keeping the fight going costs in backpack supplies and bank trips, with the setup needing the fewest;
    None when the monster's record gives nothing to work from. `extra_drain` (prayer points a second) and
    `extra_doses` (an hour) are a damage prayer and a combat potion in use (`extra_using` names them)."""
    options = setups(player, monster, dps, kills_per_hour, armour, bones, style, ability_damage, attackers, gap_seconds,
                     extra_drain, extra_using, worn)
    if not options:
        return None
    food, heal = best_food(player)
    potion, dose = prayer_dose(player)
    # Per second of fighting; the share of the clock spent fighting is the kill time's share of each kill.
    kill_seconds = monster["life_points"] / dps if dps > 0 else 0.0
    fighting = min(1.0, kill_seconds * kills_per_hour / 3600) if kills_per_hour else 1.0

    def slots(s: Setup) -> tuple[float, float]:
        return s.food * 3600 * fighting / heal, s.potions * 3600 * fighting / (4 * dose)

    def other(s: Setup) -> float:  # four-dose potions an hour of the setup's own potions (antisanguine, antipoison)
        return (s.doses + sum(d for _, d, _ in s.carried)) * 3600 * fighting / 4

    def to_make(s: Setup) -> float:  # of those, the ones an ironman has to make
        return ((s.doses if s.dose_made else 0.0) + sum(d for _, d, m in s.carried if m)) * 3600 * fighting / 4

    def load(s: Setup) -> float:  # backpack slots, and for an ironman the making, in trip-equivalents
        made = to_make(s) * IRONMAN_POTION_SECONDS / BANK_TRIP_SECONDS * SUPPLY_SLOTS if player.ironman else 0
        return sum(slots(s)) + other(s) + made

    best = min(options, key=load)
    foods, pots = slots(best)
    # The combat potion and the setup's own ride in the same backpack.
    trips = (foods + pots + extra_doses * fighting / 4 + other(best)) / SUPPLY_SLOTS
    making = to_make(best) * IRONMAN_POTION_SECONDS / 3600 if player.ironman else 0.0
    if player.ironman:
        # The bank's own food and potions come first: nothing is made while they last STOCK_HOURS.
        held_lp = sum(FOOD[f] * n for f in FOOD if (n := player.holdings.get(f)))
        held_doses = sum(d * n for f in PRAYER_DOSES for d in range(1, 7) if (n := player.holdings.get(f"{f} ({d})")))
        if held_lp < foods * heal * STOCK_HOURS:
            making += foods * IRONMAN_FOOD_SECONDS / 3600
        if held_doses < pots * 4 * STOCK_HOURS:
            making += pots * IRONMAN_POTION_SECONDS / 3600
    return Upkeep(1 / (1 + trips * BANK_TRIP_SECONDS / 3600 + making), best, (food, foods), (f"{potion} (4)", pots),
                  trips, making)
