"""Account unlocks worth getting early: one-off quests, task sets, levels and shop buys whose reward is not xp or an
item a plan consumes but something the account keeps (an ability, a passive item, a teleport, a better rate).

The list is hand-written from what guides for new players recommend, checked against the wiki (requirements, what
each does). What the planner can measure it measures: an unlock with `affects` is granted to a copy of the player
(`grant`) and the level plans of those skills are planned again (tracks/unlocks.py). What it cannot model yet
(defensive abilities, passive healing, special attacks, teleports) is worth `weight` x the player's
`unlock_value_hours`, an inherent value the user sets: an artificial reward, said as such wherever it shows.

Not here because another track has them: Fort Forinthry buildings (fort), Dungeoneering scrolls (scrolls), fairy
rings to build (fairy_rings), tool belt slots (toolbelt). Penguin Hide and Seek needs no unlock.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field

from .currencies import SLAYER_POINTS_QUEST
from .mechanics import farming
from .models import PlayerState, QuestStatus

TOKENS = "Dungeoneering tokens"
COINS = "Coins"
# Skills whose supplies Managing Miscellania can bring in (kingdom.py: logs, fish, herbs, coal, flax, seeds).
KINGDOM_SKILLS = ("Firemaking", "Fletching", "Construction", "Cooking", "Herblore", "Smithing", "Crafting", "Farming")
# Skills trained by fighting: a combat unlock the sim models (the Salve amulet's bonus against the undead) is measured
# on their plans.
COMBAT_SKILLS = ("Attack", "Strength", "Defence", "Ranged", "Magic", "Necromancy", "Slayer")
_GRIMOIRE = re.compile(r"^Underworld Grimoire (\d)$")


@dataclass(frozen=True)
class Unlock:
    key: str
    title: str  # the guide's headline
    effect: str  # what it does, in the wiki's terms
    quests: tuple[str, ...] = ()  # to finish
    achievement: str | None = None  # a task set to complete
    levels: dict[str, int] = field(default_factory=dict)
    buy: tuple[int, str] | None = None  # (price, currency)
    items: tuple[str, ...] = ()  # holding any of these is having it (also what a what-if grants: the first)
    belt_vars: tuple[str, ...] = ()  # tool belt vars that count as holding it
    affects: tuple[str, ...] = ()  # skills whose plans the planner's models change with it: measured by re-planning
    weight: float = 1.0  # x unlock_value_hours for the part no model covers; 0 when the models cover what it does
    make: tuple[str, ...] = ()  # items got and used up for it (costed by the gatherer); had only when a var says so
    holding: tuple[str, ...] = ()  # offered only to a player holding an item whose name starts with one of these
    after: str | None = None  # another unlock that comes first (offered only once that one is had)
    recipe: str | None = None  # a recipe to learn (recipe_unlocks.py): had once the export shows it bought
    potion: str | None = None  # a combat potion it lets the player make (data/boosts.json): a what-if drinks it
    style: str | None = None  # only for players whose strongest combat style this is ("melee")
    notes: tuple[str, ...] = ()
    var: tuple[str, int] | None = None  # (variable, value): had once the export's variable reaches the value
    # `buy` is the step up from the previous unlock's threshold on a balance that isn't spent (Livid Farm's spells:
    # points are kept until the last one), not a price paid out of what the player holds.
    threshold: bool = False


UNLOCKS: tuple[Unlock, ...] = (
    Unlock("dive", "Get 30 Agility for Dive",
           "Dive: a second movement ability beside Surge (Agility 5); unlocks at Agility 30, with no quest since "
           "July 2026", levels={"Agility": 30}),
    Unlock("devotion", "Finish One Piercing Note for Devotion",
           "Devotion: protection prayers and deflect curses block 100% for 9.6 s (+4.8 s a kill, up to 19.2 s); "
           "15% adrenaline, 1 min cooldown", quests=("One Piercing Note",)),
    Unlock("explorers_ring", "Finish the Lumbridge Medium tasks for the Explorer's ring 3",
           "Explorer's ring 3: unlimited teleports to the cabbage patch south of Falador (beside a farming patch)",
           achievement="Lumbridge Set Tasks - Medium", items=("Explorer's ring 3", "Explorer's ring 4")),
    Unlock("salve", "Finish Haunted Mine for the Salve amulet",
           "Salve amulet: +15% damage and hit chance against undead", quests=("Haunted Mine",),
           items=("Salve amulet", "Salve amulet (e)"), affects=COMBAT_SKILLS, weight=0.5,
           notes=("measured on training only: faster undead bosses (Hermod, Rasial) show in the gear and boss log tracks "
                  "once it is owned",)),
    Unlock("salve_e", "Finish Lair of Tarn Razorlor for the Salve amulet (e)",
           "Salve amulet (e): +20% damage and hit chance against undead (Tarn's diary used on a Salve amulet)",
           quests=("Lair of Tarn Razorlor (miniquest)",), items=("Salve amulet (e)",), after="salve",
           affects=COMBAT_SKILLS, weight=0.5),
    Unlock("dragon_scimitar", "Buy a dragon scimitar after Monkey Madness",
           "Dragon scimitar's special attack (25% adrenaline): +25% hit chance with slash weapons for a minute; kept "
           "in the backpack as a switch", quests=("Monkey Madness",), levels={"Attack": 60}, buy=(100_000, COINS),
           items=("Dragon scimitar",), style="melee"),
    Unlock("knight_waves", "Beat the Knight Waves for Piety, Rigour and Augury",
           "Chivalry (Prayer 60, +7%) and Piety, Rigour, Augury (70; Sanctity from Selene at Necromancy 60): +8% damage "
           "and 8 levels of accuracy in their style, 200 prayer points a minute",
           quests=("King's Ransom",), achievement="Pious Prayers", levels={"Prayer": 70, "Defence": 70},
           affects=COMBAT_SKILLS, weight=0.0,
           notes=("measured on training spots, where the prayer is on only when it pays for its prayer potions; "
                  "boss kill rates don't count it yet",)),
    Unlock("curses", "Finish The Temple at Senntisten for the Ancient Curses",
           "Ancient Curses: Soul Split (Prayer 92) and Turmoil, Anguish, Torment, Sorrow (95): +10% damage and 10 "
           "levels of accuracy, 300 prayer points a minute", quests=("The Temple at Senntisten",),
           levels={"Prayer": 95}, affects=COMBAT_SKILLS, weight=0.5,
           notes=("measured on training spots; the curses' drain on the enemy and boss kill rates aren't counted",)),
    Unlock("spectral_lens", "Put an ensouled spectral lens on your Slayer helmet",
           "Ensouled spectral lens: a full Slayer helmet or better gives its damage and accuracy on assignment to "
           "Necromancy too, for good, on every full helmet you own (the lens drops from Profane Scabarites and is "
           "ensouled by a ritual)",
           levels={"Necromancy": 80}, make=("Ensouled spectral lens",),
           belt_vars=("SLAYER_HELMET_NECROMANCY_ATTACHMENT_UNLOCKED",),
           holding=("Full slayer helmet", "Reinforced slayer helmet", "Strong slayer helmet", "Mighty slayer helmet",
                    "Corrupted slayer helmet"),
           affects=("Slayer",), weight=0.0, style="necromancy",
           notes=("measured on Slayer training; the lens drops more often on a Scabarite assignment, not counted; "
                  "an export from before plugin 0.5.0 doesn't say: set spectral_lens = true under your boosts once it is on",)),
    Unlock("overloads", "Get 96 Herblore for overloads",
           "Overload: every combat skill +15% + 3 for six minutes a dose, re-applied so it never drains; made from an "
           "extreme potion of each combat skill and a torstol, no recipe to buy",
           levels={"Herblore": 96}, potion="Overload", affects=COMBAT_SKILLS, weight=0.5,
           notes=("measured on training spots and simulated bosses, drunk only where the kills pay for the doses "
                  "(an ironman's making time is the sim's flat guess a potion, not the overload's own chain); "
                  "bosses rated from a guide already assume them",)),
    Unlock("supreme_overloads", "Buy the supreme overload recipe",
           "Supreme overload: +16% + 4, an overload and a super potion of each combat skill in a crystal flask; the "
           "recipe is 900,000 coins at the Recipe Shop in Prifddinas",
           levels={"Herblore": 98}, recipe="Supreme overload potion", potion="Supreme overload potion",
           affects=COMBAT_SKILLS, after="overloads", weight=0.0,
           notes=("measured against plain overloads",)),
    Unlock("elder_overloads", "Buy the elder overload recipe",
           "Elder overload: +17% + 5, a supreme overload with primal extract and fellstalk; the recipe is 1,200,000 "
           "coins at the Recipe Shop in Prifddinas",
           levels={"Herblore": 106}, recipe="Elder overload potion", potion="Elder overload potion",
           affects=COMBAT_SKILLS, after="supreme_overloads", weight=0.0,
           notes=("measured against supreme overloads",)),
    Unlock("antipoison_totem", "Buy the anti-poison totem",
           "Anti-poison totem: worn in the pocket slot, no monster's poison takes hold (Vorkath's and toxic pools "
           "excepted): no antipoison doses to carry or make",
           levels={"Dungeoneering": 60, "Herblore": 70}, buy=(44_000, TOKENS), items=("Anti-poison totem",),
           affects=COMBAT_SKILLS, weight=0.0,
           notes=("measured on training spots against poisonous monsters; the size of their poison is assumed, and "
                  "the pocket slot's other uses aren't weighed",)),
    Unlock("aspects", "Finish Desert Treasure for the Vampyrism and Penance aspects",
           "Ancient Magicks: Vampyrism (Magic 69) heals 5% of damage dealt, Penance (Magic 67) restores 5% of damage "
           "taken as prayer points; 12 minutes a cast, one aspect at a time: the first passive healing most accounts get",
           quests=("Desert Treasure",), levels={"Magic": 69}, weight=2.0),
    Unlock("charming_imp", "Buy the charming imp",
           "Charming imp: picks up (or turns into xp) every Summoning charm dropped",
           levels={"Dungeoneering": 41, "Summoning": 21}, buy=(50_000, TOKENS), items=("Charming imp",),
           belt_vars=("TOOLBELT_CHARMING_IMP", "TOOLBELT_CHARMING_IMP_BOUGHT")),
    Unlock("bonecrusher", "Buy the bonecrusher",
           "Bonecrusher: buries dropped bones for their Prayer xp as they drop",
           levels={"Dungeoneering": 41, "Prayer": 21}, buy=(50_000, TOKENS), items=("Bonecrusher",),
           belt_vars=("TOOLBELT_BONECRUSHER", "TOOLBELT_BONECRUSHER_BOUGHT")),
    Unlock("bone_necklace", "Buy a twisted bird skull necklace to go with the bonecrusher",
           "Twisted bird skull necklace (Prayer 30; split dragontooth at 60, demon horn at 90): every bone buried or "
           "crushed restores prayer points, so prayers stay up while fighting",
           levels={"Prayer": 30}, buy=(6_500, TOKENS), after="bonecrusher",
           items=("Twisted bird skull necklace", "Split dragontooth necklace", "Demon horn necklace")),
    Unlock("grimoire_1", "Finish the Underworld Easy tasks for the Underworld Grimoire 1",
           "Underworld Grimoire 1: +3% ritual disturbance xp, +2.5% runes from impure essence, teleports to the City of Um",
           achievement="Underworld Set Tasks - Easy", items=("Underworld Grimoire 1",), affects=("Necromancy",), weight=0.5),
    Unlock("grimoire_2", "Finish the Underworld Medium tasks for the Underworld Grimoire 2",
           "Underworld Grimoire 2: +6% ritual disturbance xp, +5% necroplasm, +5% runes from impure essence",
           achievement="Underworld Set Tasks - Medium", items=("Underworld Grimoire 2",), affects=("Necromancy",),
           after="grimoire_1", weight=0.5),
    Unlock("grimoire_3", "Finish the Underworld Hard tasks for the Underworld Grimoire 3",
           "Underworld Grimoire 3: +9% ritual disturbance xp, +10% necroplasm, +7.5% runes from impure essence",
           achievement="Underworld Set Tasks - Hard", items=("Underworld Grimoire 3",), affects=("Necromancy",),
           after="grimoire_2", weight=0.5),
    Unlock("grimoire_4", "Finish the Underworld Elite tasks for the Underworld Grimoire 4",
           "Underworld Grimoire 4: +12% ritual disturbance xp, +15% necroplasm, +10% runes from impure essence",
           achievement="Underworld Set Tasks - Elite", items=("Underworld Grimoire 4",), affects=("Necromancy",),
           after="grimoire_3", weight=0.5),
    Unlock("slayer_points", f"Finish {SLAYER_POINTS_QUEST} for full Slayer points",
           "Slayer tasks pay their full Slayer points (half before the quest)", quests=(SLAYER_POINTS_QUEST,), weight=0.0),
    Unlock("giant_oyster", "Finish Beneath Cursed Tides for the Giant Oyster",
           "Giant Oyster: a monthly D&D paying Farming and Fishing xp by level and a clue-reward loot roll",
           quests=("Beneath Cursed Tides",)),
    Unlock("kingdom", "Finish Throne of Miscellania to manage the kingdom",
           "Managing Miscellania: 10 subjects gather logs, fish, herbs, coal or flax for coins while you do other things",
           quests=("Throne of Miscellania",), affects=KINGDOM_SKILLS, weight=0.0),
    Unlock("royal_trouble", "Finish Royal Trouble for a bigger kingdom",
           "Managing Miscellania: 15 subjects instead of 10, each coin gathers 50% more, hardwood and farm seeds added",
           quests=("Royal Trouble",), affects=KINGDOM_SKILLS, after="kingdom", weight=0.0),
    Unlock("puzzle_box", "Finish Succession for the Infernal Puzzle Box on the tool belt",
           "Infernal Puzzle Box: adrenaline no longer drains out of combat (tier 3, working from the tool belt after "
           "Succession), more damage in the Wilderness", quests=("Succession",), items=("Infernal Puzzle Box",),
           notes=("the box comes with Daughter of Chaos; its tiers are puzzles solved along the Zamorak quests",)),
    Unlock("magic_secateurs", "Finish A Fairy Tale I for magic secateurs",
           "Magic secateurs: +10% crop yield from herb, allotment, hops and flower patches",
           quests=("A Fairy Tale I - Growing Pains",), items=("Magic secateurs",),
           belt_vars=(farming.SECATEURS_BELT_VAR,), affects=("Herblore", "Farming"), weight=0.5),
    Unlock("fairy_rings", "Finish A Fairy Tale II for the fairy rings",
           "Fairy rings: a network of teleports across the world",
           quests=("A Fairy Tale II - Cure a Queen",), weight=2.0),
)


def _livid_spells() -> tuple[Unlock, ...]:
    """Livid Farm's spells (mechanics/livid_farm.py), bought in order at thresholds of produce points. Each is had
    once the export's count of spells bought reaches it; earning the points needs the farm's entry levels and casting
    the spell its own Magic level, so both are the unlock's levels."""
    from .mechanics import livid_farm as lf

    out, before, prev = [], 0, None
    for i, sp in enumerate(lf.SPELLS):
        key = "livid_" + re.sub(r"[^a-z]+", "_", sp.name.lower()).strip("_")
        out.append(Unlock(key, f"Buy {sp.name} at Livid Farm",
                          f"{sp.name} (Lunar spellbook, Magic {sp.cast_level}): {sp.effect}",
                          quests=(lf.QUEST,), levels={**lf.ENTRY_LEVELS, "Magic": max(lf.ENTRY_LEVELS["Magic"], sp.cast_level)},
                          buy=(sp.threshold - before, "Produce points"), threshold=True, after=prev,
                          var=(lf.SPELLS_VAR, i + 1),
                          notes=(f"spells are bought in order; this one at {sp.threshold:,} produce points held",)))
        before, prev = sp.threshold, key
    return tuple(out)


UNLOCKS = UNLOCKS + _livid_spells()
BY_KEY = {u.key: u for u in UNLOCKS}


def _quest_done(player: PlayerState, title: str) -> bool | None:
    q = player.quests.get(title)
    return None if q is None else q.done


def _item_seen(player: PlayerState, u: Unlock) -> bool:
    if any(player.vars.get(v) for v in u.belt_vars) or any(i in player.holdings for i in u.items):
        return True
    if (m := _GRIMOIRE.match(u.items[0])) if u.items else None:  # a higher tier replaces the lower ones
        return any((h := _GRIMOIRE.match(name)) and int(h[1]) >= int(m[1]) for name in player.holdings)
    return False


def has(player: PlayerState, u: Unlock) -> bool | None:
    """Whether the player has the unlock; None when the export can't say (a quest it doesn't list)."""
    if _item_seen(player, u):
        return True
    if u.key == "spectral_lens" and profile_boost(player, "spectral_lens"):
        return True
    if u.recipe:  # a recipe is had when the export's test for it says so, and usable at its level
        from . import recipe_unlocks

        state = recipe_unlocks.known(player)
        if state is None:
            return None
        return bool(state.get(u.recipe)) and all(player.level(s) >= lvl for s, lvl in u.levels.items())
    if u.var:  # a counter the export carries (Livid Farm's spells bought)
        value = player.vars.get(u.var[0])
        return None if not isinstance(value, (int, float)) else value >= u.var[1]
    if u.buy or u.make:  # bought and made things are only had when seen (the bank, the tool belt, a var)
        return False
    if u.achievement:
        a = player.achievements.get(u.achievement)
        return None if a is None else a.completed
    if u.quests:
        done = [_quest_done(player, q) for q in u.quests]
        return None if None in done else all(done)
    return all(player.level(s) >= lvl for s, lvl in u.levels.items())


def profile_boost(player: PlayerState, key: str) -> bool:
    from .mechanics import profile

    return bool(profile.boosts(player).get(key))


STYLE_SKILLS = {"melee": ("Attack", "Strength"), "ranged": ("Ranged",), "magic": ("Magic",), "necromancy": ("Necromancy",)}


def strongest_style(player: PlayerState) -> str:
    """The combat style of the player's highest damage skill (melee on a tie: where a new account starts)."""
    return max(STYLE_SKILLS, key=lambda s: max(player.level(k) for k in STYLE_SKILLS[s]))


def open_unlocks(player: PlayerState) -> list[Unlock]:
    """Unlocks the player lacks, leaving out those whose predecessor is still open, which the export can't judge,
    or which serve a combat style that isn't the player's strongest."""
    state = {u.key: has(player, u) for u in UNLOCKS}
    style = strongest_style(player)
    return [u for u in UNLOCKS if state[u.key] is False and (u.after is None or state[u.after])
            and u.style in (None, style)
            and (not u.holding or any(n.startswith(u.holding) and c for n, c in player.holdings.items()))]


def _raise_levels(p: PlayerState, u: Unlock) -> bool:
    """Levels the unlock needs that aren't themselves being measured (Prayer for a damage prayer): had, as the
    cost says. True when any was raised."""
    raised = False
    for skill, lvl in u.levels.items():
        if skill not in u.affects and (sk := p.skills.get(skill)) is not None and sk.level < lvl:
            p.skills = {**p.skills, skill: dataclasses.replace(sk, level=lvl)}
            raised = True
    return raised


def with_levels(player: PlayerState, u: Unlock) -> PlayerState | None:
    """A copy of `player` at the levels the unlock needs but without it: what a what-if is measured against, so
    the unlock isn't credited with what its levels bring on their own (Prayer 95 has Soul Split with or without
    the damage curses). None when the player has the levels."""
    from .recommend.joint import _copy_player

    p = _copy_player(player)
    raised = _raise_levels(p, u)
    # A better potion is measured against the one before it, which the player can make by then.
    if u.potion and (before := BY_KEY.get(u.after or "")) is not None and before.potion:
        _drink(p, before.potion)
        raised = True
    return p if raised else None


def _drink(p: PlayerState, potion: str) -> None:
    """List a combat potion as in use (mechanics/combat.combat_potion: `combat_potions` under the boosts)."""
    p.boosts = {**(p.boosts or {}), "combat_potions": [*((p.boosts or {}).get("combat_potions") or ()), potion]}


def grant(player: PlayerState, u: Unlock) -> PlayerState:
    """A copy of `player` with the unlock in hand, for a what-if plan: its quests finished, its item in the bank
    (or on the tool belt)."""
    from .recommend.joint import _copy_player

    p = _copy_player(player)
    if u.quests:
        p.quests = dict(p.quests)
        for title in u.quests:
            if (q := p.quests.get(title)) is not None:
                p.quests[title] = dataclasses.replace(q, status=QuestStatus.COMPLETED)
    if u.achievement and (a := p.achievements.get(u.achievement)) is not None:
        p.achievements = {**p.achievements, u.achievement: dataclasses.replace(a, completed=True)}
    _raise_levels(p, u)
    if u.recipe:
        from . import recipe_unlocks

        recipe_unlocks.grant(p, [u.recipe])
    if u.potion:
        _drink(p, u.potion)
    if u.var:
        p.vars = {**p.vars, u.var[0]: max(int(p.vars.get(u.var[0]) or 0), u.var[1])}
    if u.belt_vars:
        p.vars = {**p.vars, u.belt_vars[0]: 1}
    elif u.items:
        bank = p.inventories.setdefault("BANK", {})
        if _GRIMOIRE.match(u.items[0]):
            for inv in p.inventories.values():
                for name in [n for n in inv if _GRIMOIRE.match(n)]:
                    del inv[name]
        bank[u.items[0]] = bank.get(u.items[0], 0) + 1
    return p

