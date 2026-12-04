"""A Revolution bar played out tick by tick: what a combat style's abilities add up to against a given target.

The abilities are the wiki's records (data/abilities.json, scripts/build_abilities.py): level, average damage in
percent of ability damage, adrenaline, cooldown, what must be wielded, and how the damage arrives. Revolution fires
the first ability on the bar that is off cooldown and affordable each time the player is free (the 3-tick global
cooldown, or the end of a channel). `simulate` plays that against a stream of identical targets:

- a target has `toughness`: the percent of ability damage it takes to kill (life points / damage of a 100% hit,
  hit chance and crits folded in by the caller), and `gap` ticks pass between one dying and the next arriving;
- damage arrives as the ability says: at once, spread over a channel that holds the player (and stops when the
  target dies), as damage over time on the target (lost when it dies), or from a conjured spirit that stays with
  the player for its minute;
- adrenaline: +9% a basic ability (as the record says), spent by enhanced abilities and ultimates, kept between
  targets;
- the interactions the tooltips state, encoded by hand below: melee's Bloodlust stacks and the abilities that spend
  them, Berserk, Chaos Roar, Meteor Strike's adrenaline, the Dismember -> Slaughter -> Massacre recast chain and
  Punish's bonus on a target below half; magic's Sunshine and Combust -> Dragon Breath; ranged's Death's Swiftness,
  Searing Winds, Imbue: Shadows and Piercing Shot's cut to Snipe; Necromancy's Necrosis and Finger of Death,
  Residual Souls and Volley of Souls, the Spectral Scythe recasts, the conjures (one of each at a time, a minute
  each, from the records' totals; Conjure Undead Army for all three) and Living Death.

- Archaeology relic powers that change adrenaline (RELICS): Persistent Rage (5% every 2 ticks while out of combat,
  so a fight starts on a full bar and the gaps between targets refill it), Fury of the Small (+1% a basic
  ability), Heightened Senses (a 110% bar) and Conservation of Energy (10% back after an ultimate).

Revolution fires whatever it can afford first, so a cheap spender high on the bar takes adrenaline an ultimate
below it is waiting for; but only while that spender is off cooldown. Between its casts the bar refills, and an
ultimate above it fires when the bar is full: which spenders can share a bar with an ultimate is a matter of their
cooldowns, and the search finds it.

The bar is taken to be the game's own: Auto Revolution (December 2026) sets up and reorders the first twelve
slots from the weapon, the combat levels and the unlocked abilities (the user, 2026-12-03: assume it; it isn't on
the beta yet, so its actual bars are unseen). ASSUMED as good as the best twelve-slot order found here; when the
beta has it, record its bars and play those instead.

`best_bar` orders the bar by hill-climbing on kill time (move one ability at a time), once for short fights and once
for long ones; `rate` is the resulting percent of ability damage per tick for a target of a given toughness,
interpolated over a grid. Nothing here is fitted: a different answer needs a different mechanic.

Left out (and so missing from the damage): abilities a codex or item unlocks ("Greater" versions, the Igneous cape
and set variants: ownership isn't in the export), abilities Revolution won't fire, crit-chance buffs (Fury,
Concentrated Blast, Smoke Tendrils' guaranteed crit beyond the record's figure), Flow, Tsunami's adrenaline on
crits, Pulverise's adrenaline on a kill, Haunted, the Phantom Guardian, weapon specials, auto-attacks between
abilities, familiars, damage-boosting prayers and potions, auras and perks, and anything a player does better by
hand than Revolution does.
"""

from __future__ import annotations

import json
import functools
import math
from functools import cache, lru_cache

from .. import datapkg

GCD_TICKS = 3
TICK_SECONDS = 0.6
SPIRIT_TICKS = 105  # measured: a conjure's spirits end 105 ticks after the cast, and it is recast on that tick
SPIRIT_ARRIVES = 5  # ticks from the cast until the spirit is out and can be commanded (measured)
AUTO_SLOTS = 12  # the slots Auto Revolution fills (two more are the player's utility slots)
VOLLEY_AT = 2  # Residual Souls at which Revolution fires Volley of Souls (measured: at 2 and 3, never at 1)
# A conjure's bar slot is its command while the spirit is out (measured): the skeleton's on its own cooldown, the
# ghost's once per conjure (Haunted's bonus damage is not modelled). The zombie's would blow it up: left alone.
COMMANDS = {"Conjure Skeleton Warrior": ("skeleton", "Command Skeleton Warrior"),
            "Conjure Vengeful Ghost": ("ghost", "Command Vengeful Ghost")}
# Death Skulls on one target: it can't hit the same target twice running, so alone it goes target, caster (no
# damage, a bounce used), target, caster, target: three hits of 250% (a player's account; measured per hit only).
DEATH_SKULLS_SINGLE = 750.0
BLOODLUST_MAX, NECROSIS_MAX, SOULS_MAX = 4, 12, 3
SHORT_FIGHT, LONG_FIGHT = 1_000.0, 15_000.0  # toughness the two bars are tuned on
H_GRID = (150.0, 400.0, 1_000.0, 2_500.0, 6_000.0, 15_000.0, 40_000.0, 100_000.0)
DEFAULT_GAP = 6  # ticks between targets
SPLIT = 4_000.0  # toughness from which the long-fight bar is used
TUNE_TICKS, TUNE_PASSES = 600, 2  # how long each trial order is played, and how many rounds of moves
# Relic powers the simulation carries: name -> monolith energy (the wiki's Relic powers page).
RELICS = {"Persistent Rage": 150, "Fury of the Small": 150, "Heightened Senses": 350, "Conservation of Energy": 350}
MAX_RELICS = 3
RAGE_PER_TICK = 2.5  # Persistent Rage: 5% every 1.2 s out of combat
# Not simulated: no damage of their own, or an effect the model doesn't carry (see the module docstring).
SKIPPED = {"Soul Strike", "Command Putrid Zombie", "Command Vengeful Ghost", "Conjure Phantom Guardian",
           "Command Phantom Guardian"}
EFFECT_ONLY = {"Berserk", "Death's Swiftness", "Living Death", "Imbue: Shadows"}  # no damage of their own
BUFFS = {"Berserk": ("melee", 1.75, 33), "Sunshine": ("magic", 1.5, 50), "Death's Swiftness": ("ranged", 1.5, 50)}
BLOODLUST_SPENDERS = {"Assault": 720.0, "Hurricane": 405.0,
                      # Flurry with Bloodlust: +1% per 1% of life the target is missing, at most 65%: ~44% over a
                      # whole fight (the mean of min(x, 0.65) for x from 0 to 1).
                      "Flurry": 520.0 * 1.44}
SPIRITS = {"Conjure Skeleton Warrior": ("skeleton",), "Conjure Putrid Zombie": ("zombie",),
           "Conjure Vengeful Ghost": ("ghost",), "Conjure Undead Army": ("skeleton", "zombie", "ghost")}
SCYTHE_STEP = {62: 0, 70: 1, 80: 2}  # the Spectral Scythe's three casts, by the level that unlocks each


@cache
def abilities() -> list[dict]:
    path = datapkg.path("abilities.json")
    return json.loads(path.read_text())["abilities"] if path.is_file() else []


@lru_cache(maxsize=1024)
def candidate_ids(style: str, level: int, form: str = "2h", conduit: bool = True) -> tuple[int, ...]:
    """Indices (into abilities()) of what a player of this level and weapon form can put on a bar and Revolution
    will fire."""
    out = []
    for i, a in enumerate(abilities()):
        if a["style"] != style or a["level"] > level or a.get("greater") or a.get("manual") or a["name"] in SKIPPED:
            continue
        eq = a["equipment"]
        if eq == "special" or (eq in ("2h", "dual", "main") and form != "any" and eq != form) \
                or (eq == "conduit" and not conduit):
            continue
        if a["damage"] is None and a["name"] not in EFFECT_ONLY:
            continue
        if a["adrenaline"] is None and a["name"] != "Finger of Death":
            continue
        out.append(i)
    return tuple(out)


def candidates(style: str, level: int, form: str = "2h", conduit: bool = True) -> tuple[dict, ...]:
    return tuple(abilities()[i] for i in candidate_ids(style, level, form, conduit))


VIGOUR = "Ring of vigour"  # not a relic: passed with them, an effect that is simply on or off
IMBUE_PER_HIT = 5.0
# Hits that count for Shadow Imbued where the tooltip's hit count doesn't say (measured on a War's Retreat dummy,
# 2026-11-30): Ricochet paid for three hits (two more dummies stood beside the target: a lone target is
# unconfirmed); Deadshot paid 30% for its 60% cost.
IMBUE_HITS = {"Ricochet": 3, "Deadshot": 6}


@functools.lru_cache(maxsize=None)
def _plain(style: str) -> dict | None:
    """The style's plain attack: what Revolution casts when nothing on the bar is usable (measured: a bar without
    it still fired it, +9% each time)."""
    return next((a for a in abilities() if a["name"].endswith("(ability)") and a["style"] == style
                 and a["equipment"] == "any"), None)


@functools.lru_cache(maxsize=None)
def _named(name: str) -> dict | None:
    return next((a for a in abilities() if a["name"] == name), None)


def _with_plain(bar: tuple[dict, ...]) -> tuple[dict, ...]:
    if not bar or any(a["name"].endswith("(ability)") for a in bar):
        return bar
    plain = _plain(bar[0]["style"])
    return bar + (plain,) if plain else bar


def _key(a: dict) -> str:
    return f"{a['name']}@{a['level']}"  # the Spectral Scythe's three casts share a name


def simulate(bar: tuple[dict, ...], toughness: float, gap: int = DEFAULT_GAP, min_ticks: int = 1_500,
             casts: dict | None = None, relics: frozenset = frozenset(), max_ticks: int | None = None,
             start_adrenaline: float | None = None, trace: list | None = None) -> float:
    """Ticks of fighting per kill for this bar order against targets of `toughness` percent, with these relic
    powers active. `max_ticks` stops the fight there (a dummy that never dies: toughness = math.inf),
    `start_adrenaline` replaces the usual start, and `trace` collects (tick, ability key, adrenaline before the
    cast, after it) for comparing with a recorded fight (private/scripts/combat_log.py)."""
    t = busy = fight = kills = at_kill = 0
    rage = "Persistent Rage" in relics
    small = 1.0 if "Fury of the Small" in relics else 0.0
    # 10% kept after an ultimate, from the relic and from the Ring of vigour (worn, or its passive unlocked after
    # Extinction); the wiki says the two add. Measured with the passive alone: Death's Swiftness left 10%.
    conserve = (10.0 if "Conservation of Energy" in relics else 0.0) + (10.0 if VIGOUR in relics else 0.0)
    full = 110.0 if "Heightened Senses" in relics else 100.0
    adr = (full if rage else 0.0) if start_adrenaline is None else float(start_adrenaline)
    hp = toughness
    cd: dict[str, int] = {}
    streams: list[list] = []  # [end tick, damage per tick, bound to the target, name]
    until: dict[str, int] = {}  # buffs, spirits and timed windows by name
    lust = necrosis = 0
    souls = 0.0
    dis_step = scy_step = 0
    roar = False
    waiting = 0
    channel_end = gcd_end = 0
    limit = max_ticks if max_ticks is not None else max(60_000, int(toughness))
    bar = _with_plain(bar)
    commanded: dict[str, int] = {}  # a once-per-conjure command -> the conjure (its end tick) it was given to
    drip_end = 0  # a channel under Shadow Imbued: 5% adrenaline with each later hit, one a tick
    while t < limit and not (kills and fight >= min_ticks):
        if waiting:
            waiting -= 1
            t += 1
            if rage:
                adr = min(full, adr + RAGE_PER_TICK)
            continue
        if until.get("Meteor Strike", 0) > t:
            adr = min(full, adr + 4.5)
        if drip_end > t and until.get("Imbue: Shadows", 0) > t:
            adr = min(full, adr + IMBUE_PER_HIT)
        if t >= busy:
            for a in bar:
                name = a["name"]
                if name in COMMANDS and until.get(COMMANDS[name][0], 0) > t:
                    spirit, command = COMMANDS[name]
                    if until[spirit] - t > SPIRIT_TICKS - SPIRIT_ARRIVES or commanded.get(command) == until[spirit]:
                        continue
                    a = _named(command)
                    if a is None:
                        continue
                    name = command
                    if not a["cooldown"]:
                        commanded[command] = until[spirit]
                key = _key(a)
                if cd.get(key, 0) > t:
                    continue
                delta = a["adrenaline"]
                dmg = a["damage"] or 0.0
                dot, channel = a.get("dot", 0), a.get("channel", 0)
                # What this cast needs beyond its cooldown.
                if name == "Finger of Death":
                    delta = -max(0.0, 60.0 - 10.0 * min(6, necrosis))
                elif name == "Slaughter":
                    if dis_step != 1 or until.get("dismember", 0) < t:
                        continue
                elif name == "Massacre":
                    if dis_step != 2 or until.get("dismember", 0) < t:
                        continue
                elif name == "Spectral Scythe":
                    step = SCYTHE_STEP[a["level"]]
                    if step != (scy_step if until.get("scythe", 0) >= t else 0) or (step == 0 and cd.get("scythe", 0) > t):
                        continue
                elif name == "Volley of Souls":
                    if souls < VOLLEY_AT:
                        continue
                    dmg = 150.0 * int(souls)
                elif name == "Command Skeleton Warrior":
                    if until.get("skeleton", 0) <= t or until["skeleton"] - t > SPIRIT_TICKS - SPIRIT_ARRIVES:
                        continue
                elif name in SPIRITS:
                    if any(until.get(s, 0) > t for s in SPIRITS[name]):
                        continue
                elif name in BUFFS or name in EFFECT_ONLY:
                    if until.get(name, 0) > t:
                        continue
                if adr + delta < 0:
                    continue
                # Cast it.
                if name == "Death Skulls":
                    dmg = DEATH_SKULLS_SINGLE
                    cool = 17 if until.get("Living Death", 0) > t else a["cooldown"]
                elif name == "Overpower" and until.get("Berserk", 0) > t:
                    cool = 15
                else:
                    cool = a["cooldown"]
                basic = a["type"] == "Basic"
                gain = delta + (small if basic and delta > 0 else 0.0) + (conserve if a["type"] == "Ultimate" else 0.0)
                adr_before = adr
                if basic and until.get("Meteor Strike", 0) > t:
                    gain *= 1.5
                if name == "Touch of Death" and until.get("Living Death", 0) > t:
                    gain += 6.0
                if until.get("Imbue: Shadows", 0) > t and dmg:
                    if channel:  # the first hit lands with the cast, the rest one a tick while the buff lasts
                        gain += IMBUE_PER_HIT
                        drip_end = t + a.get("hits", 1)
                    else:
                        gain += IMBUE_PER_HIT * IMBUE_HITS.get(name, a.get("hits", 1))
                adr = max(0.0, min(full, adr + gain))
                berserk = until.get("Berserk", 0) > t
                if name in BLOODLUST_SPENDERS and lust >= BLOODLUST_MAX:
                    dmg = BLOODLUST_SPENDERS[name]
                    lust -= BLOODLUST_MAX
                elif a.get("bloodlust") and name != "Berserk":
                    lust = min(BLOODLUST_MAX * (2 if berserk else 1), lust + a["bloodlust"] * (2 if berserk else 1))
                if name == "Punish" and hp < toughness / 2:
                    dmg = a.get("damage_low_target", dmg)
                elif name == "Dragon Breath" and until.get("dot:Combust", 0) > t:
                    dmg *= 1.25
                elif name == "Finger of Death":
                    necrosis -= min(6, necrosis)
                    if until.get("Living Death", 0) > t:
                        dmg *= 1.5
                elif name == "Touch of Death":
                    necrosis = min(NECROSIS_MAX, necrosis + 4)
                elif name == "Necromancy (ability)" and until.get("Living Death", 0) > t:
                    necrosis = min(NECROSIS_MAX, necrosis + 2)
                elif name == "Soul Sap":
                    souls = min(SOULS_MAX, souls + 1)
                elif name == "Volley of Souls":
                    souls -= int(souls)
                elif name == "Spectral Scythe":
                    souls = min(SOULS_MAX, souls + 0.25)
                    if SCYTHE_STEP[a["level"]] == 0:
                        cd["scythe"] = t + a["cooldown"]  # the first cast's cooldown gates the next chain
                    scy_step = (SCYTHE_STEP[a["level"]] + 1) % 3
                    until["scythe"] = t + 25
                    cool = 0
                elif name == "Dismember":
                    dis_step, until["dismember"] = 1, t + 40
                elif name == "Slaughter":
                    dis_step, until["dismember"] = 2, t + 40
                elif name == "Massacre":
                    dis_step = 0
                elif name == "Piercing Shot":
                    cd["Snipe@7"] = cd.get("Snipe@7", 0) - 4 * a.get("hits", 1)
                elif name == "Galeshot":
                    until["winds"] = t + 10
                elif name == "Rapid Fire" and until.get("winds", 0) > t:
                    until["winds"] += 8
                elif name == "Living Death":
                    until[name] = t + 50
                    cd["Touch of Death@13"] = cd["Death Skulls@28"] = 0
                elif name == "Meteor Strike":
                    until[name] = t + 50
                elif name == "Imbue: Shadows":
                    until[name] = t + 50
                elif name == "Shadow Tendrils" and until.get("Imbue: Shadows", 0) > t:
                    until["Imbue: Shadows"] += 6
                elif name == "Berserk":
                    until[name] = t + BUFFS[name][2]
                    lust = min(2 * BLOODLUST_MAX, lust + 4)
                elif name in BUFFS:
                    until[name] = t + BUFFS[name][2]
                # The style's damage buffs on what this cast deals.
                mult = 1.0
                for buff, (_style, factor, _ticks) in BUFFS.items():
                    if buff != name and until.get(buff, 0) > t:
                        mult *= factor
                if until.get("winds", 0) > t and name != "Galeshot":
                    mult *= 1.2
                if roar and dmg:
                    mult *= 1.75
                    roar = False
                if name == "Chaos Roar":
                    roar = True
                dmg *= mult
                if dmg:
                    if name in SPIRITS:
                        for s in SPIRITS[name]:
                            until[s] = t + SPIRIT_TICKS
                        for _spirit, command in COMMANDS.values():  # a fresh spirit takes a command at once (measured)
                            cd.pop(_key(_named(command)), None)
                        streams.append([t + SPIRIT_TICKS, dmg / SPIRIT_TICKS, False, name])
                    elif name == "Sunshine":
                        streams.append([t + 50, dmg / 50, False, name])
                    elif channel:
                        streams.append([t + channel, dmg / channel, True, name])
                        channel_end = t + channel
                    elif dot:
                        # Revolution recasts a damage over time that is still running (measured: Bloat twice in
                        # 6 ticks); the new one replaces the old.
                        streams = [x for x in streams if x[3] != name]
                        streams.append([t + dot, dmg / dot, True, name])
                        until["dot:" + name] = t + dot
                    else:
                        streams.append([t + 1, dmg, True, name])
                cd[key] = t + cool
                gcd_end = t + GCD_TICKS
                busy = t + max(GCD_TICKS, channel)
                if casts is not None:
                    casts[key] = casts.get(key, 0) + 1
                if trace is not None:
                    trace.append((t, key, adr_before, adr))
                break
        dealt = 0.0
        if streams:
            keep = []
            for s in streams:
                dealt += s[1]
                if s[0] > t + 1:
                    keep.append(s)
            streams = keep
        hp -= dealt
        fight += 1
        t += 1
        if hp <= 0:
            kills += 1
            at_kill = fight
            hp = toughness
            streams = [s for s in streams if not s[2]]
            for k in [k for k in until if k.startswith("dot:")]:
                del until[k]
            dis_step = 0 if until.get("dismember", 0) < t else dis_step
            if channel_end > t:  # the channel's target died: free again once the global cooldown is up
                busy = max(t, gcd_end)
                channel_end = 0
            waiting = gap
    if kills:
        return at_kill / kills
    done = toughness - hp
    return fight * toughness / done if done > 0 else math.inf


def _initial(cands: list[dict]) -> list[dict]:
    """A starting order: buffs and ultimates, enhanced abilities by damage, basics by damage, the style's plain
    attack last (it is always ready, so nothing below it ever fires)."""
    rank = {"Ultimate": 0, "Enhanced": 1, "Threshold": 1, "Basic": 2}
    return sorted(cands, key=lambda a: (a["cooldown"] <= GCD_TICKS and a["type"] == "Basic" and not a.get("channel"),
                                        rank[a["type"]], -(a["damage"] or 1e9)))


def _climb(order: list[dict], toughness: float, gap: int, relics: frozenset = frozenset()) -> tuple[list[dict], float]:
    best = simulate(tuple(order), toughness, gap, TUNE_TICKS, None, relics)
    for _ in range(TUNE_PASSES):
        improved = False
        for i in range(len(order)):
            for j in range(len(order)):
                if i == j:
                    continue
                trial = order[:]
                trial.insert(j, trial.pop(i))
                score = simulate(tuple(trial), toughness, gap, TUNE_TICKS, None, relics)
                if score < best * (1 - 1e-6):
                    order, best, improved = trial, score, True
        if not improved:
            break
    return order, best


def _seeds(cands: list[dict]) -> list[list[dict]]:
    """Starting orders for the climb: everything by the usual ranking, and one per ultimate with the adrenaline
    saved for it. Revolution spends adrenaline on the first thing it can afford, so an ultimate only ever fires
    when the cheaper spenders sit below the always-ready plain attack (off the bar, in effect): one move at a time
    never gets there."""
    base = _initial(cands)
    out = [base]
    spenders = [a for a in base if a["type"] != "Ultimate" and (a["adrenaline"] or 0) < 0 or a["name"] == "Finger of Death"]
    for ult in (a for a in base if a["type"] == "Ultimate"):
        others = [a for a in base if a["type"] == "Ultimate" and a is not ult]
        kept = [a for a in base if a not in spenders and a not in others]
        out.append(kept + spenders + others)
    return out


@lru_cache(maxsize=2048)
def _best_order(ids: tuple[int, ...], toughness: float, gap: int, rage: bool = False) -> tuple[int, ...]:
    """The order of these abilities that kills targets of `toughness` fastest: hill-climbing, one move at a time,
    from each seed order. Tuned with or without Persistent Rage, the relic that changes what a bar can afford."""
    table = abilities()
    relics = frozenset({"Persistent Rage"}) if rage else frozenset()
    order, _ = min((_climb(seed, toughness, gap, relics) for seed in _seeds([table[i] for i in ids])), key=lambda r: r[1])
    if len(order) > AUTO_SLOTS:
        # The slots past the twelfth aren't the game's to fill. Two ways down to twelve, the better kept: the top
        # twelve as ordered, or dropping whichever ability is missed least, one at a time.
        cut = _climb(list(order[:AUTO_SLOTS]), toughness, gap, relics)
        rest = list(order)
        while len(rest) > AUTO_SLOTS:
            rest = min(([a for a in rest if a is not out] for out in rest),
                       key=lambda bar: simulate(tuple(bar), toughness, gap, TUNE_TICKS, None, relics))
        order, _ = min(cut, _climb(rest, toughness, gap, relics), key=lambda r: r[1])
    index = {id(a): i for i, a in enumerate(table)}
    return tuple(index[id(a)] for a in order)


def best_bar(style: str, level: int, form: str = "2h", conduit: bool = True, toughness: float = LONG_FIGHT,
             gap: int = DEFAULT_GAP, rage: bool = False) -> tuple[dict, ...]:
    """The bar order that kills targets of this toughness fastest, for what the player can use."""
    ids = candidate_ids(style, level, form, conduit)
    return tuple(abilities()[i] for i in _best_order(ids, toughness, gap, rage)) if ids else ()


def relic_key(relics) -> str:
    return "+".join(sorted(relics))


def relic_sets() -> list[frozenset]:
    """Every combination of the simulated relic powers that fits the three slots."""
    from itertools import combinations

    names = sorted(RELICS)
    sets = [frozenset(c) for n in range(min(MAX_RELICS, len(names)) + 1) for c in combinations(names, n)]
    return sets + [r | {VIGOUR} for r in sets]  # each with and without the Ring of vigour's effect (no relic slot)


@lru_cache(maxsize=8192)
def live_curve(ids: tuple[int, ...], gap: int = DEFAULT_GAP, relics: frozenset = frozenset()) -> tuple[float, ...]:
    """Percent of ability damage per tick at each H_GRID toughness, with the bar tuned for short or long fights:
    simulated now (slow: scripts/build_rotations.py keeps the answers in data/rotations.json)."""
    table = abilities()
    out = []
    for h in H_GRID:
        order = _best_order(ids, SHORT_FIGHT if h < SPLIT else LONG_FIGHT, gap, "Persistent Rage" in relics)
        ticks = simulate(tuple(table[i] for i in order), h, gap, relics=relics)
        out.append(h / ticks if ticks and ticks != math.inf else 0.0)
    return tuple(out)


# What changes the bar besides the level: melee's weapon form (Hurricane and Pulverise want a two-hander, Flurry two
# weapons), and whether a Necromancy conduit (the off-hand lantern) is wielded for the conjures and Soul Sap.
SETUPS = (("melee", "2h", True), ("melee", "dual", True), ("melee", "main", True), ("magic", "any", True),
          ("ranged", "any", True), ("necromancy", "any", True), ("necromancy", "any", False))


def setup_key(style: str, form: str, conduit: bool) -> str:
    form = form if style == "melee" else "any"
    return f"{style}|{form}|{'conduit' if conduit or style != 'necromancy' else 'no conduit'}"


@cache
def precomputed() -> dict[str, list[dict]]:
    path = datapkg.path("rotations.json")
    return json.loads(path.read_text())["setups"] if path.is_file() else {}


def curve(style: str, level: int, form: str = "2h", conduit: bool = True, relics: frozenset = frozenset()
          ) -> tuple[float, ...]:
    """The damage curve over H_GRID for a player of this level and setup with these relic powers active:
    precomputed where the data package has it, else simulated."""
    rows = precomputed().get(setup_key(style, form, conduit))
    if rows:
        usable = [r for r in rows if r["level"] <= level]
        return tuple(usable[-1]["curves"][relic_key(relics)]) if usable else ()
    ids = candidate_ids(style, level, form if style == "melee" else "2h", conduit)
    return live_curve(ids, DEFAULT_GAP, frozenset(relics)) if ids else ()


def rate(style: str, level: int, form: str = "2h", conduit: bool = True, toughness: float = LONG_FIGHT,
         relics: frozenset = frozenset()) -> float:
    """Percent of ability damage a tick the style's Revolution bar deals to targets of `toughness` percent
    (interpolated over H_GRID in log toughness)."""
    points = curve(style, level, form, conduit, relics)
    if not points:
        return 0.0
    h = min(max(toughness, H_GRID[0]), H_GRID[-1])
    for i in range(len(H_GRID) - 1):
        lo, hi = H_GRID[i], H_GRID[i + 1]
        if h <= hi:
            w = (math.log(h) - math.log(lo)) / (math.log(hi) - math.log(lo))
            return points[i] + w * (points[i + 1] - points[i])
    return points[-1]
