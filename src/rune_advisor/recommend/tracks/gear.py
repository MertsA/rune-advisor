"""Gear and tool upgrades from drops: the classic ironman grinds (Bandos for melee power armour,
Subjugation for magic, a dragon pickaxe from chaos dwarves).

For every equipment item a monster drops, check whether it beats what the player owns:
- combat gear: the best loadout for its style (gear.best_loadout) with the item added, scored by
  gear.damage_score; value is the % damage gained;
- pickaxes/hatchets: the simulated best Mining/Woodcutting xp/h at the player's level (sim.py) with it.
Upgrades are grouped by the monster that drops them (a boss's whole set is one goal, valued as the
loadout with every piece). Cost: expected kills to collect all of them (each piece its own drop
chance) at the boss's money-making-guide kill rate (drops.boss_kills_per_hour) or the generic kill
estimate for regular monsters, plus the unlock chain: the guide's required levels and quests and the
items' wear requirements, plus a supply tax (SUPPLY_TAX) for an ironman's potions and food.

Crafted upgrades (`_crafted`): gear made from drops (Deathdealer robes from Hermodic plates, Ek-ZekKil from
TzKal-Zuk's pieces). The recipe
chain is expanded through intermediate gear the player doesn't own (tier 60 -> 70 -> 80 -> 90); dropped
inputs, less what's held, cost kills at their fastest source; a craft with an unsourced input is skipped; other inputs go through the gatherer; each recipe's level
is a skill plan.

Weapons for one kind of target (`_target_weapons`): a weapon whose bonus only counts against some monsters
(combat.item_bonus: Havensilver against sanguine creatures) never beats the owned loadout on the neutral reference,
so it is judged where it works: against the training spots (guide rows' monsters) susceptible to it, as the gain
of combat.fitted_loadout with it in hand, and valued by planning the style's skills again with it. Cost as a
crafted upgrade. Ammunition (Havensilver bolts) isn't offered: what a training hour uses up isn't modelled.
Value points = % gained. Non-ironmen would buy these, so the track is ironman-only.
"""

from __future__ import annotations

import re

import dataclasses
from itertools import combinations

from ... import sim
from ...drops import ASSUMED_RATES, EXCLUDED_SOURCES, TASK_ONLY_DROPS, WAVE_FINALES, cannot_farm, source_quests, spawned_from, boss_kills_per_hour, bosses, estimated_kills_per_hour, level_needs, sources_of, tables, boss_sim_kills_per_hour, dungeon_kills_per_hour, BOSS_OVERHEAD_SECONDS
from ...gear import STYLES, _item, best_loadout, damage_score, equipment, owned_equipment, typical_damage
from .. import gathering
from ..base import HIGH_ALCH_SECONDS, Candidate, Context, drop_coins_per_kill
from ..supplies import supply_hours
from ..plans import MIN_REWARD_SHARE, Plan, quest_plan, skill_plan

# Ironman hours making potions/food per hour of bossing, where the monster's record gives the sustain model
# nothing to work from (supplies.supply_hours simulates the rest); collection logs and darts too.
SUPPLY_TAX = 0.25
MIN_GAIN = 0.01  # ignore goals (a whole set) under 1%
MIN_CHANCE = 1 / 50_000  # rare-table rolls of uniques aren't a plan
# A source is only offered if it's within this factor of the item's fastest source (boss minions
# drop boss uniques at 1/49,152: not worth listing next to the boss itself).
MAX_SOURCE_SLOWDOWN = 3.0
MAX_PIECES = 10  # inclusion-exclusion over the set is 2^n terms
TOOLS = {"pickaxe": ("Mining", "picks"), "hatchet": ("Woodcutting", "hatchets")}


def expected_kills(chances: list[float]) -> float:
    """Expected kills until every item (independent per-kill chances) has dropped at least once."""
    chances = sorted(chances, reverse=True)[:MAX_PIECES]
    total = 0.0
    for k in range(1, len(chances) + 1):
        for subset in combinations(chances, k):
            total += (-1) ** (k + 1) / sum(subset)
    return total


def _combat_gains(ctx: Context) -> dict[str, tuple[str, float]]:
    """{item: (style, gain)} for dropped combat gear that improves the player's best loadout."""
    p = ctx.player
    owned = {i.name for i in owned_equipment(p)}
    base = {s: best_loadout(p, s) for s in STYLES}
    score = {s: damage_score(p, l) for s, l in base.items()}
    out = {}
    for name in equipment()["items"]:
        if name in owned or not sources_of(name):
            continue
        item = _item(name)
        if item is None or not (item.damage or item.bonus):
            continue
        for style in ([item.cls] if item.cls in STYLES else STYLES if item.cls in ("hybrid", "all") else []):
            gain = damage_score(p, best_loadout(p, style, [item])) / score[style] - 1
            # Any single-piece gain counts here: a set of small upgrades can add up (MIN_GAIN per goal).
            if gain > 0 and gain > out.get(name, ("", 0))[1]:
                out[name] = (style, gain)
    return out


def _tool_gains(ctx: Context) -> dict[str, tuple[str, float]]:
    """{item: (skill, gain)} for dropped pickaxes/hatchets that speed up the player's best method."""
    p, out = ctx.player, {}
    for kind, (skill, key) in TOOLS.items():
        rates = sim.mining_rates if skill == "Mining" else sim.woodcutting_rates
        best_now = max((r.xp_per_hour for r in rates(p)), default=0)
        if not best_now:
            continue
        for tool in sim.data()[key]:
            name = f"{tool['label']} {kind}"
            if name in p.holdings or not sources_of(name) or p.level(skill) < tool["level"]:
                continue
            kw = {"pick": tool} if skill == "Mining" else {"hatchet": tool}
            gain = max((r.xp_per_hour for r in rates(p, **kw)), default=0) / best_now - 1
            if gain >= MIN_GAIN:
                out[name] = (skill, gain)
    return out


def _kill_rate(ctx: Context, monster: str) -> tuple[float, str, bool] | None:
    """(kills/h, how, group content?) for a drop source."""
    if cannot_farm(monster):
        return None
    if monster in WAVE_FINALES:  # the Fight Cave / Fight Kiln: a whole run a kill, never the boss's own rate
        n, why = ASSUMED_RATES["wave"]
        return n, f"{n:g} an hour (ASSUMED: {why})", False
    if (spawn := spawned_from(monster)) is not None:  # a rare spawn is never a boss to walk up to
        est = estimated_kills_per_hour(ctx.player, monster, ctx.combat_style, levels=False)
        return (est[0], f"~{est[0]:.3g} an hour (appears after 1 in {1 / spawn[1]:,.0f} {spawn[0]} kills)", False) if est else None
    if (run := dungeon_kills_per_hour(ctx.player, monster)) is not None:  # inside an Elite Dungeon: a run a kill
        return run[0], f"~{run[0]:.2g} kills/h ({run[3]})", False
    boss = boss_kills_per_hour(ctx.player, monster)
    if boss:
        how = f"{boss.kills_per_hour:.0f} kills/h ({boss.guide.removeprefix('Money making guide/')}"
        if boss.gear_factor < 1:
            how += f", x{boss.gear_factor:.2f} for your {boss.style} weapon"
        return boss.kills_per_hour, how + ")", boss.group
    if monster in bosses():
        sim = boss_sim_kills_per_hour(ctx.player, monster)
        return (sim[0], f"~{sim[0]:.1f} kills/h (combat sim, no guide: {BOSS_OVERHEAD_SECONDS:.0f}s overhead a kill assumed)",
                False) if sim else None
    est = estimated_kills_per_hour(ctx.player, monster, ctx.combat_style, levels=False)  # levels: costed in _unlocks
    return (est[0], f"~{est[0]:.0f} kills/h (estimated from your {est[1]} rate; spawns and travel not modelled)",
            False) if est else None


CRAFT_BOOST_HOURS = 1 / 60  # how long a boost must hold to make one piece of gear (assumed: a minute)


def level_or_boost(ctx: Context, skill: str, level: int, work_hours: float, boostable: bool) -> Plan:
    """Train to `level`, or (a boostable gate) boost for the `work_hours` of gated work, whichever costs less: a
    temporary boost to make a primal pickaxe at 98 Smithing (the user did) or to kill a monster above the Slayer level
    off task. The boost's doses still to make are in its hours (the gatherer's per-unit cost)."""
    train = skill_plan(ctx, skill, level)
    if not boostable or ctx.player.level(skill) >= level:
        return train
    from ...level_boosts import plan_boost

    boost = plan_boost(ctx.gatherer, skill, level, work_hours)
    if boost is None or boost.hours >= train.hours:
        return train
    return Plan(hours=boost.hours, steps=[f"{boost.steps[0]} for {level} {skill}, instead of training "
                                          f"(~{train.hours:.1f}h)"], needs=[f"{level} {skill} (boosted)"])


def _unlocks(ctx: Context, monster: str, items: list[str], work_hours: float = 0.0) -> Plan:
    """Levels and quests to get and wear `items` from `monster`: the boss guide's levels and quests, the monster's
    Slayer level (boostable for the kills, `work_hours` of them, unless a drop only comes on a task) and each item's
    wear requirements (trained)."""
    plan = Plan()
    boss = boss_kills_per_hour(ctx.player, monster)
    needs: dict[str, int] = {}
    boostable: dict[str, bool] = {}
    if boss:
        needs.update(boss.row.get("skills") or {})
        for q in boss.row.get("quests") or []:
            if q in ctx.player.quests:
                plan.add(quest_plan(ctx, q))
    for q in source_quests(ctx.player, monster):  # the place itself is a quest's
        plan.add(quest_plan(ctx, q))
    for s, lvl in level_needs(ctx.player, monster).items():  # the monster's Slayer level, a guide's skills
        needs[s] = max(needs.get(s, 0), lvl)
        boostable[s] = not (s == "Slayer" and any(i in TASK_ONLY_DROPS for i in items))
    from ... import elite_dungeons

    for s in elite_dungeons.needs(ctx.player, monster):
        boostable[s] = False  # a dungeon guide's levels are for what they unlock (overloads, curses, perks), not a gate
    for name in items:
        for s, lvl in (_item(name).reqs if _item(name) else {}).items():
            if lvl > needs.get(s, 0):
                boostable[s] = False  # wearing it: the real level
            needs[s] = max(needs.get(s, 0), lvl)
    for s, lvl in needs.items():
        s2 = "Hitpoints" if s == "Constitution" else s
        plan.add(level_or_boost(ctx, s2, lvl, work_hours, boostable.get(s, False) and work_hours > 0))
    return plan


def time_saved(gain: float) -> float:
    """Percent of kill time a damage gain takes off: what gear ranks by (Candidate.score)."""
    return 100 * gain / (1 + gain)


# Throwables from seasonal events that carry weapon stats: never an upgrade to offer.
NOVELTY = {"Snowball"}

STYLE_SKILLS = {"melee": ("Attack", "Strength", "Defence"), "ranged": ("Ranged",), "magic": ("Magic",),
                "necromancy": ("Necromancy",)}


def gain_words(player, gain: float, style: str, what: str = "", over: str = "", names=()) -> str:
    """How an upgrade's gain reads: "+33% ranged damage", or for a weapon of a style the player holds none of "your
    first ranged weapon" (a percentage over bare hands, +1,133%, says nothing; training plans for the style assume one)."""
    if style in STYLES and not best_loadout(player, style).ability_damage and any(
            (i := _item(n)) and i.cls == style and "weapon" in i.slot for n in names):
        return f"your first {style} weapon"
    return f"+{gain:.0%} {what or style + ' damage'}{over}"


def upgrade_hours_saved(ctx: Context, style: str, gain: float, names: tuple[str, ...] | list[str] = ()) -> float:
    """Training hours a damage gain saves: kills come gain x faster, so the player's remaining training to
    99 in the style's skills takes 1/(1+gain) as long (the roadmap's upgrade score x planned combat hours).
    Only training past the level `names` are worn at counts: a level 70 bow saves nothing on the way to 70 (a
    level 10 account's Winds of Waiko had paid for its own sixty levels with the training it "saved")."""
    p = ctx.player
    skills = [s for s in STYLE_SKILLS.get(style, ()) if s in p.skills and p.level(s) < 99]
    worn_at = max((lvl for n in names if _item(n) for s, lvl in _item(n).reqs.items()
                   if ("Hitpoints" if s == "Constitution" else s) in STYLE_SKILLS.get(style, ())), default=0)
    planned = 0.0
    later = False
    for s in skills:
        planned += ctx.level_plan(s, 99).hours
        if min(worn_at, 99) > p.level(s):
            planned -= ctx.level_plan(s, min(worn_at, 99)).hours
            later = True
    if later:
        # Worn levels from now, when today's loadout is long replaced: ASSUMED to beat a typical weapon
        # LATER_GEAR_GAP tiers below it, not the iron sword in the bank (drygores were +2,000% for a level 10
        # account, which paid for most of the Kalphite King's log).
        tier = min(worn_at, 99)
        new, old = typical_damage(style, tier), typical_damage(style, max(1, tier - LATER_GEAR_GAP))
        if new <= 1.0:  # a style with no two-handed weapons to take a median of (Necromancy): by tier
            new, old = float(tier), float(max(1, tier - LATER_GEAR_GAP))
        gain = min(gain, new / old - 1)
    return max(0.0, planned) * max(0.0, gain) / (1 + max(0.0, gain))


LATER_GEAR_GAP = 10  # tiers: what gear worn later is ASSUMED to replace


MAX_CHAIN = 12  # recipe steps followed through intermediate gear (Deathdealer tier 90 back to tier 10)


def _crafted_gains(ctx: Context) -> dict[str, tuple[str, float]]:
    """{item: (style, gain)} for combat gear a recipe makes that the player can wield now and that beats the owned
    loadout: smithed and crafted gear whether or not something also drops it (an ironman's rune 2h sword is
    smithed, not farmed), and gear made from drops."""
    from ..catalogue import catalogue

    p = ctx.player
    owned = {i.name for i in owned_equipment(p)}
    made = {r["output"] for r in catalogue()}
    base = {s: damage_score(p, best_loadout(p, s)) for s in STYLES}
    out = {}
    for name in equipment()["items"]:
        if name in owned or name not in made or name in NOVELTY:
            continue
        item = _item(name)
        if item is None or not (item.damage or item.bonus):
            continue
        if any(p.level(s) < lvl for s, lvl in item.reqs.items()):
            continue  # gear for later levels: offered once it can be wielded
        for style in ([item.cls] if item.cls in STYLES else STYLES if item.cls in ("hybrid", "all") else []):
            gain = damage_score(p, best_loadout(p, style, [item])) / base[style] - 1
            if gain >= MIN_GAIN and gain > out.get(name, ("", 0))[1]:
                out[name] = (style, gain)
    # One craft per style and slot: the bane crossbow isn't worth making next to the elder one.
    best: dict[tuple[str, str], str] = {}
    for name, (style, gain) in out.items():
        key = (style, _item(name).slot)
        if key not in best or gain > out[best[key]][1]:
            best[key] = name
    return {n: out[n] for n in best.values()}


def _expand(ctx: Context, item: str, n: float, drops: dict, other: dict, levels: dict, held: dict, cache: dict,
            depth: int = 0, boostable: dict | None = None) -> bool:
    """Walk `item`'s recipe chain: dropped inputs (a monster with a kill rate drops them) into `drops`, gear
    made on the way recursed (gear no recipe makes goes to `other`), the rest into `other`, recipe levels into
    `levels`. False when the chain is longer than MAX_CHAIN."""
    from ..catalogue import catalogue

    take = min(n, held.get(item, 0))
    held[item] = held.get(item, 0) - take
    n -= take
    if n <= 0:
        return True
    recipes = [r for r in catalogue() if r["output"] == item and not r.get("conversion")]
    if depth >= MAX_CHAIN:
        return False
    if not recipes:  # the bottom of the chain comes from somewhere else (a shop, a quest): the gatherer's call
        other[item] = other.get(item, 0) + n
        return True
    # The recipe that uses a boss drop (the upgrade path), else the first.
    r = next((r for r in recipes if any(_drop_source(ctx, m, cache) for m, _ in r["materials"])), recipes[0])
    if r["level"] >= levels.get(r["skill"], 0) and boostable is not None:
        # The recipe data says which skill levels a boost may meet (catalogue `boostable`); the highest recipe decides.
        boostable[r["skill"]] = r["skill"] in (r.get("boostable") or [])
    levels[r["skill"]] = max(levels.get(r["skill"], 0), r["level"])
    for m, q in r["materials"]:
        need = q * n / (r["output_qty"] or 1)
        if _drop_source(ctx, m, cache) and not _made(ctx, m):
            take = min(need, held.get(m, 0))
            held[m] = held.get(m, 0) - take
            if need - take > 0:
                drops[m] = drops.get(m, 0) + need - take
        elif m in equipment()["items"]:
            if not _expand(ctx, m, need, drops, other, levels, held, cache, depth + 1, boostable):
                return False
        else:
            other[m] = other.get(m, 0) + need
    return True


def _made(ctx: Context, item: str) -> bool:
    """Whether the gatherer makes, buys or picks the item without a kill: then it is no dropped input, whatever
    also drops it (a bowstring was "~0 kills of Bulbous crawler", not flax spun)."""
    src = ctx.gatherer.source(item)
    # A simulated spot (a tree, a rock, a fishing spot) is a "drop" to the gatherer too.
    return src is not None and src.complete and (src.kind != "drop" or "(simulated" in src.how)


def _drop_source(ctx: Context, item: str, cache: dict) -> tuple[str, float, tuple] | None:
    """(monster, chance per kill, kill rate) of the source that drops `item` fastest, if any can be killed."""
    if item not in cache:
        best = None
        for s, c, q in sources_of(item):
            if not isinstance(c, (int, float)) or c * (q or 1) < MIN_CHANCE or not (rate := _kill_rate(ctx, s)):
                continue
            if best is None or c * (q or 1) * rate[0] > best[1] * best[2][0]:
                best = (s, c * (q or 1), rate)
        cache[item] = best
    return cache[item]


def _crafted(ctx: Context) -> list[Candidate]:
    p, out, cache = ctx.player, [], {}
    for name, (style, gain) in _crafted_gains(ctx).items():
        drops, other, levels, held, boostable = {}, {}, {}, dict(p.holdings), {}
        if not _expand(ctx, name, 1, drops, other, levels, held, cache, boostable=boostable) or not (drops or other):
            continue
        hours, lines, unknowns = 0.0, [], []
        for m, n in drops.items():
            src, chance, rate = _drop_source(ctx, m, cache)
            kills = n / chance
            supply, supply_note = supply_hours(ctx, src, kills / rate[0], rate[0], SUPPLY_TAX)
            unknowns.append(supply_note)
            hours += kills / rate[0] + supply
            lines.append(f"{n:,.0f} more {m}: ~{kills:,.0f} kills of {src} (~{kills / rate[0]:.1f}h + {supply:.1f}h supplies)")
            if "estimated" in rate[1]:
                unknowns.append("kill rate estimated from gear")
        plan = Plan()
        for s, lvl in levels.items():
            plan.add(level_or_boost(ctx, s, lvl, CRAFT_BOOST_HOURS, boostable.get(s, False)))
        g = ctx.gatherer.plan({m: int(-(-q // 1)) for m, q in other.items()}) if other else None
        gather_h = (g.hours + g.coins / gathering.COINS_PER_HOUR) if g else 0.0
        if g and g.short:
            continue  # an input with no known source: the cost would be a fiction
        hours += gather_h + plan.hours
        saved = upgrade_hours_saved(ctx, style, gain, [name])
        gross, hours = hours, max(MIN_REWARD_SHARE * hours, hours - saved)
        out.append(Candidate(
            track="gear", title=f"craft {name} ({gain_words(p, gain, style, names=[name])})", value=round(100 * gain, 1), unit="% gain", score=time_saved(gain),
            cost_hours=round(hours, 2),
            details=[*lines, *(f"gather the other inputs: ~{gather_h:.1f}h" for _ in [0] if other), *plan.steps],
            uncertain=bool(unknowns) or plan.uncertain, why=f"{gain_words(p, gain, style, names=[name])}, " + ("crafted from drops" if drops else "made from gathered materials")
            + (f"; faster kills save ~{saved:.1f}h of your remaining {style} training (cost {gross:.1f}h -> {hours:.1f}h)"
               if saved >= 0.05 else ""),
            skills=set(plan.skills), needs=plan.needs + [l.split(" (~")[0] for l in lines],
            unknowns=unknowns + plan.unknowns,
        ))
    return out


def _bought_gains(ctx: Context) -> dict[str, tuple[str, float]]:
    """{item: (style, gain)} for combat gear a shop sells (coins or a reward currency: chaotics and gravite for
    Dungeoneering tokens) that beats the owned loadout, the best per style and slot."""
    p = ctx.player
    owned = {i.name for i in owned_equipment(p)}
    base = {s: damage_score(p, best_loadout(p, s)) for s in STYLES}
    out = {}
    for name in equipment()["items"]:
        if name in owned:
            continue
        src = ctx.gatherer.complete_source(name)
        if src is None or not (src.kind == "shop" or (src.recipe or {}).get("currency_shop")):
            continue
        item = _item(name)
        if item is None or not (item.damage or item.bonus):
            continue
        for style in ([item.cls] if item.cls in STYLES else STYLES if item.cls in ("hybrid", "all") else []):
            gain = damage_score(p, best_loadout(p, style, [item])) / base[style] - 1
            if gain >= MIN_GAIN and gain > out.get(name, ("", 0))[1]:
                out[name] = (style, gain)
    best: dict[tuple[str, str], str] = {}
    for name, (style, gain) in out.items():
        key = (style, _item(name).slot)
        if key not in best or gain > out[best[key]][1]:
            best[key] = name
    return {n: out[n] for n in best.values()}



def _shop_quest(ctx: Context, name: str) -> Plan | None:
    """The quest a shop selling `name` needs, as a plan (None: no gate known, or done)."""
    from ..gathering import shop_quest, tables_shops

    for seller, *_ in tables_shops().get(name, []):
        quest = shop_quest(seller)
        if quest and (q := ctx.player.quests.get(quest)) is not None and not q.done:
            plan = quest_plan(ctx, quest)
            plan.unknowns.append(f"{seller} opens a tier at a time with {quest}'s subquests: costed as the whole quest")
            return plan
        if quest and quest not in ctx.player.quests:
            return Plan(unknowns=[f"{seller} needs {quest} (not in the export: uncosted)"], uncertain=True)
    return None


def _bought(ctx: Context) -> list[Candidate]:
    """Shop gear that beats the owned loadout: its price from the balance the player holds (reward currencies are the
    gatherer's stock: player.sync_currency_inventory), the rest earned, plus the levels to wear it."""
    out = []
    for name, (style, gain) in _bought_gains(ctx).items():
        g = ctx.gatherer.plan({name: 1})
        gate = _shop_quest(ctx, name)
        if g.short and gate is not None:
            # Only sold behind a quest (the gatherer leaves such shops out): its price there, the quest costed.
            price = min((offer[2] for offer in gathering.tables_shops().get(name, []) if gathering.shop_quest(offer[0])),
                        default=None)
            if price is None:
                continue
            g = gathering.Gathering(coins=price, steps=[f"buy {name} ({price:,.0f} gp) once the quest is done"])
        elif g.short:
            continue
        unlocks = _unlocks(ctx, "", [name])
        if gate is not None:
            unlocks.add(gate)
        gross = g.hours + g.coins / gathering.COINS_PER_HOUR + unlocks.hours
        saved = upgrade_hours_saved(ctx, style, gain, [name])
        hours = max(MIN_REWARD_SHARE * gross, gross - saved)
        out.append(Candidate(
            track="gear", title=f"buy {name} ({gain_words(ctx.player, gain, style, names=[name])})", value=round(100 * gain, 1), unit="% gain", score=time_saved(gain),
            cost_hours=round(hours, 2), details=[*g.steps, *unlocks.steps], uncertain=unlocks.uncertain,
            why=f"{gain_words(ctx.player, gain, style, over=' over your best owned', names=[name])}, from a shop"
            + (f"; faster kills save ~{saved:.1f}h of your remaining {style} training (cost {gross:.1f}h -> {hours:.1f}h)"
               if saved >= 0.05 else ""),
            skills=set(unlocks.skills), needs=unlocks.needs, unknowns=unlocks.unknowns))
    return out


def _wanted(ctx: Context) -> list[Candidate]:
    """Items the user asked for (overrides.toml `wanted`), costed like crafted upgrades: dropped inputs as kills,
    the rest gathered, no damage-gain test (the user's reasons are their own)."""
    p, out, cache = ctx.player, [], {}
    for name in p.wanted_items:
        if name in p.holdings:
            continue
        drops, other, levels, held, boostable = {}, {}, {}, dict(p.holdings), {}
        if not _expand(ctx, name, 1, drops, other, levels, held, cache, boostable=boostable):
            continue
        hours, lines, unknowns = 0.0, [], []
        for m, n in drops.items():
            src, chance, rate = _drop_source(ctx, m, cache)
            kills = n / chance
            supply, supply_note = supply_hours(ctx, src, kills / rate[0], rate[0], SUPPLY_TAX)
            unknowns.append(supply_note)
            hours += kills / rate[0] + supply
            lines.append(f"{n:,.0f} more {m}: ~{kills:,.0f} kills of {src} (~{kills / rate[0]:.1f}h + {supply:.1f}h supplies)")
            if "estimated" in rate[1] or "sim" in rate[1]:
                unknowns.append(f"kill rate at {src}: {rate[1]}")
        plan = Plan()
        for s, lvl in levels.items():
            plan.add(level_or_boost(ctx, s, lvl, CRAFT_BOOST_HOURS, boostable.get(s, False)))
        g = ctx.gatherer.plan({m: int(-(-q // 1)) for m, q in other.items()}) if other else None
        gather_h = (g.hours + g.coins / gathering.COINS_PER_HOUR) if g else 0.0
        if g and g.short:
            unknowns.append("no known source for " + ", ".join(f"{n:,} {k}" for k, n in g.short.items()))
        hours += gather_h + plan.hours
        out.append(Candidate(
            track="gear", title=f"get {name} (wanted)", value=1.0, unit="wanted", cost_hours=round(hours, 2),
            details=[*lines, *(f"gather the other inputs: ~{gather_h:.1f}h" + (f" ({', '.join(g.steps[:4])})" if g and g.steps else "")
                               for _ in [0] if other), *plan.steps],
            uncertain=bool(unknowns) or plan.uncertain, why="on your wanted list (overrides.toml)",
            skills=set(plan.skills), needs=plan.needs + [l.split(" (~")[0] for l in lines],
            unknowns=unknowns + plan.unknowns,
        ))
    return out


def _chain_quests(names: list[str]) -> list[str]:
    """Quests the recipes making `names` (and the gear they are upgraded from) need."""
    from ..catalogue import catalogue

    by_output: dict[str, dict] = {}
    for r in catalogue():
        if not r.get("conversion"):
            by_output.setdefault(r["output"], r)
    quests, todo, seen = [], list(names), set()
    while todo:
        name = todo.pop()
        if name in seen or (r := by_output.get(name)) is None:
            continue
        seen.add(name)
        quests += [q for q in r.get("quests") or [] if q not in quests]
        todo += [m for m, _ in r["materials"] if m in equipment()["items"]]
    return quests


def _with_items(ctx: Context, names: list[str]) -> Context:
    """The context with `names` in the bank: a player copy and fresh planner caches (tracks/unlocks.what_if)."""
    from ..joint import _copy_player

    player = _copy_player(ctx.player)
    bank = player.inventories.setdefault("BANK", {})
    for n in names:
        bank[n] = bank.get(n, 0) + 1
    cost = ctx.build_cost(player) if ctx.build_cost else ctx.cost
    return dataclasses.replace(ctx, player=player, cost=cost, _needs=None, _gatherer=None, _finding_needs=False,
                               _activities=None, _urn_options={}, _urn_xp={})


def _spot_gains(ctx: Context) -> dict[tuple[str, ...], tuple[str, str, float]]:
    """{weapons: (style, monster, gain)}: unowned weapons with a target bonus (one two-hander, or a main and
    off-hand pair) that a recipe makes, with the training spot where wielding them gains the most damage."""
    from ...cost import _load_wiki_rates, usable_wiki_rows
    from ...mechanics import combat
    from ..catalogue import catalogue

    p = ctx.player
    owned = {i.name for i in owned_equipment(p)}
    made = {r["output"] for r in catalogue()}
    weapons = [i for n in equipment()["items"] if n not in owned and n in made and combat.item_bonus(n)
               and (i := _item(n)) is not None and i.cls in STYLES and "weapon" in i.slot]
    sets = [(i,) for i in weapons if i.slot == "2h weapon"]
    sets += [(a, b) for a in weapons for b in weapons if a.slot == "main hand weapon" and b.slot == "off-hand weapon"
             and a.tier == b.tier]
    spots = {s for row in usable_wiki_rows(_load_wiki_rates(p.members)) for s in row.get("drop_sources") or []}
    out: dict[tuple[str, ...], tuple[str, str, float]] = {}
    base: dict[tuple[str, str], float] = {}
    for spot in sorted(spots):
        m = combat.monster(spot)
        tags = (m or {}).get("susceptible_to") or ()
        if int((m or {}).get("slayer_level") or 0) > p.level("Slayer"):
            continue  # a spot the player can't fight at yet says nothing about the weapon's worth now
        for items in sets:
            if combat.item_bonus(items[0].name)[0] not in tags:
                continue
            style = items[0].cls
            if (style, spot) not in base:
                base[style, spot] = combat.fitted_dps(p, style, m)
            # Judged at the level that wields it: the levels are part of the cost.
            trial = dataclasses.replace(p, skills={**p.skills, **{
                s: dataclasses.replace(p.skills[s], level=max(p.level(s), lvl))
                for i in items for s, lvl in i.reqs.items() if s in p.skills}})
            gain = combat.fitted_dps(trial, style, m, items) / max(1e-9, base[style, spot]) - 1
            key = tuple(i.name for i in items)
            if gain >= MIN_GAIN and gain > out.get(key, ("", "", 0.0))[2]:
                out[key] = (style, spot, gain)
    # One per style: the biggest gain, then the longer reach (a halberd over a greatsword), then the fewer pieces.
    best: dict[str, tuple[str, ...]] = {}
    for key, (style, _spot, gain) in out.items():
        rank = (gain, max(_item(n).reach for n in key), -len(key))
        if style not in best or rank > (out[best[style]][2], max(_item(n).reach for n in best[style]), -len(best[style])):
            best[style] = key
    return {k: out[k] for k in best.values()}


def _target_weapons(ctx: Context) -> list[Candidate]:
    from ..plans import goal_levels, quests_plan

    p, out, cache = ctx.player, [], {}
    gains = _spot_gains(ctx)
    goals = goal_levels(ctx) if gains else {}
    for names, (style, spot, gain) in gains.items():
        drops, other, levels, held, boostable = {}, {}, {}, dict(p.holdings), {}
        if not all(_expand(ctx, n, 1, drops, other, levels, held, cache, boostable=boostable) for n in names):
            continue
        hours, lines, unknowns = 0.0, [], []
        for m, n in drops.items():
            src, chance, rate = _drop_source(ctx, m, cache)
            kills = n / chance
            supply, supply_note = supply_hours(ctx, src, kills / rate[0], rate[0], SUPPLY_TAX)
            if supply_note:
                unknowns.append(supply_note)
            hours += kills / rate[0] + supply
            lines.append(f"{n:,.0f} more {m}: ~{kills:,.0f} kills of {src} (~{kills / rate[0]:.1f}h + {supply:.1f}h supplies)")
            if "estimated" in rate[1]:
                unknowns.append("kill rate estimated from gear")
        plan = Plan()
        for s, lvl in levels.items():
            plan.add(level_or_boost(ctx, s, lvl, CRAFT_BOOST_HOURS, boostable.get(s, False)))
        for s, lvl in {s: lvl for n in names for s, lvl in _item(n).reqs.items()}.items():
            plan.add(skill_plan(ctx, s, lvl))  # wielding it: the real level
        open_quests = [q for q in _chain_quests(list(names)) if (k := p.quests.get(q)) is None or not k.done]
        if open_quests:
            plan.add(quests_plan(ctx, open_quests))
            unknowns.append("the recipe's quest may only need starting: costed to its end")
        g = ctx.gatherer.plan({m: int(-(-q // 1)) for m, q in other.items()}) if other else None
        gather_h = (g.hours + g.coins / gathering.COINS_PER_HOUR) if g else 0.0
        if g and g.short:
            continue  # an input with no known source: the cost would be a fiction
        gross = hours + gather_h + plan.hours
        # Worth: the style's training to its goal levels, planned again with the weapon in the bank.
        saved, saves, alt = 0.0, [], None
        for s in STYLE_SKILLS.get(style, ()):
            target = goals.get(s)
            if not target or p.level(s) >= target:
                continue
            alt = alt or _with_items(ctx, list(names))
            before, after = ctx.level_plan(s, target).hours, alt.level_plan(s, target).hours
            if before - after > 0.05:
                saved += before - after
                saves.append(f"{s} {target}: {before:.1f}h -> {after:.1f}h")
        net = max(MIN_REWARD_SHARE * gross, gross - saved)
        what = " and ".join(names)
        why = f"+{gain:.0%} {style} damage on {spot}s, the bonus of its metal against them"
        why += (f"; saves ~{saved:.1f}h on " + ", ".join(saves) + f" (cost {gross:.1f}h -> {net:.1f}h)") if saves \
            else "; nothing planned it would shorten yet"
        out.append(Candidate(
            track="gear", title=f"make {what} (+{gain:.0%} {style} damage on {spot}s)", value=round(100 * gain, 1),
            unit="% gain", score=time_saved(gain), cost_hours=round(net, 2),
            details=[*lines, *(f"gather the other inputs: ~{gather_h:.1f}h" + (f" ({', '.join(g.steps[:4])})" if g.steps else "")
                               for _ in [0] if g), *plan.steps, *saves],
            uncertain=bool(unknowns) or plan.uncertain, why=why, skills=set(plan.skills),
            needs=plan.needs + [l.split(" (~")[0] for l in lines], unknowns=unknowns + plan.unknowns, play_hours=gross))
    return out


_OFFER = re.compile(r"^(?:Farm .+? for|craft|buy) (.+) \((?:\+[\d,]+% (.+)|your first (\w+) weapon)\)$")
SAME_HOURS = 0.1  # offers this close in hours are told apart by their gain alone


def _competes(c: Candidate) -> tuple[str, frozenset[str]] | None:
    """(what it improves, the slots it fills) of a farm / craft / buy offer; hands count as one slot. None for the
    other kinds of entry (wanted items, a weapon for one target), which stand on their own."""
    m = _OFFER.match(c.title)
    if not m:
        return None
    slots = set()
    for name in m[1].split(", "):
        slot = (_item(name).slot if _item(name) else "") or name
        slots.add("hands" if "weapon" in slot or slot == "off-hand" else slot)
    return m[2] or f"{m[3]} damage", frozenset(slots)


def undominated(cands: list[Candidate]) -> list[Candidate]:
    """Offers left once each one beaten on both counts is gone: another for the same style, filling every slot it
    fills, gives at least the gain for at most the hours (an iron javelin from hobgoblins next to a rune crossbow to make).
    A bigger gain also beats one within SAME_HOURS of it (a first weapon is offered a dozen ways, all minutes of
    work), though a guessed cost never beats a modelled one that way; of offers equal on both counts the first is kept."""
    keys = [_competes(c) for c in cands]
    out = []
    for i, (c, k) in enumerate(zip(cands, keys)):
        beaten = k is not None and any(
            o is not c and ok is not None and ok[0] == k[0] and ok[1] >= k[1]
            and (o.value > c.value and o.cost_hours <= c.cost_hours + (SAME_HOURS if c.uncertain or not o.uncertain else 0)
                 or o.value == c.value and (o.cost_hours < c.cost_hours or o.cost_hours == c.cost_hours and j < i))
            for j, (o, ok) in enumerate(zip(cands, keys)))
        if not beaten:
            out.append(c)
    return out


class _Gear:
    name = "gear"
    description = "Ironman gear/tool upgrades from drops (Bandos, Subjugation, dragon pickaxe...): % damage or speed vs hours"

    def candidates(self, ctx: Context) -> list[Candidate]:
        p = ctx.player
        if not p.ironman:
            return []
        gains = {n: g for n, g in {**_combat_gains(ctx), **_tool_gains(ctx)}.items() if n not in NOVELTY}
        by_source: dict[str, dict[str, float]] = {}
        rates: dict[str, tuple[float, str, bool] | None] = {}
        for name in gains:
            per_hour = {}
            for src, chance, qty in sources_of(name):
                if not isinstance(chance, (int, float)) or chance * (qty or 1) < MIN_CHANCE or EXCLUDED_SOURCES.search(src):
                    continue
                if src not in rates:
                    rates[src] = _kill_rate(ctx, src)
                if rates[src]:
                    per_hour[src] = max(per_hour.get(src, 0), chance * (qty or 1) * rates[src][0])
            fastest = max(per_hour.values(), default=0)
            for src, ph in per_hour.items():
                if ph * MAX_SOURCE_SLOWDOWN >= fastest:
                    by_source.setdefault(src, {})[name] = ph / rates[src][0]
        out = []
        monsters = tables()["monsters"]
        for src, items in by_source.items():
            if not p.members and monsters.get(src, {}).get("members", True):
                continue  # a free-to-play player can't fight members' monsters, whatever the guide rate says
            kph, how, group = rates[src]
            # One goal per thing improved (melee armour, Mining...): pieces for other styles are separate.
            for target in sorted({gains[i][0] for i in items}):
                names = [i for i in items if gains[i][0] == target]
                if target in STYLES:
                    # Only pieces the improved loadout wears: one of the Drygore variants, not all six.
                    new = best_loadout(p, target, [_item(n) for n in names])
                    names = [n for n in names if any(i.name == n for i in new.slots.values())]
                    gain = damage_score(p, new) / damage_score(p, best_loadout(p, target)) - 1
                    what = f"{target} damage"
                else:
                    names = [max(names, key=lambda n: gains[n][1])]  # one tool is enough
                    gain, what = gains[names[0]][1], f"{target} xp/h"
                if not names or gain < MIN_GAIN:
                    continue
                kills = expected_kills([items[n] for n in names])
                unlocks = _unlocks(ctx, src, names, kills / kph)
                # Potions and food, made by hand by an ironman: simulated from the monster's attack where it has one.
                supply, supply_note = supply_hours(ctx, src, kills / kph, kph, SUPPLY_TAX) if p.ironman else (0.0, "")
                gross = kills / kph + supply + unlocks.hours
                saved = upgrade_hours_saved(ctx, target, gain, names) if target in STYLES else 0.0
                # The rest of the loot: coins and alchables, as time at the money-making rate less the casting.
                gp, casts = drop_coins_per_kill(src, set(names))
                coin_hours = max(0.0, kills * (gp / gathering.LOOT_COINS_PER_HOUR - casts * HIGH_ALCH_SECONDS / 3600))
                hours = max(MIN_REWARD_SHARE * gross, gross - saved - coin_hours)
                pieces = ", ".join(sorted(names))
                out.append(Candidate(
                    track=self.name, title=f"Farm {src} for {pieces} ({gain_words(p, gain, target, what, names=names)})", value=round(100 * gain, 1), unit="% gain", score=time_saved(gain),
                    cost_hours=hours,
                    details=[f"~{kills:,.0f} kills for all {len(names)} ({' / '.join(f'1/{1 / items[n]:,.0f}' for n in sorted(names))}), {how}",
                             *unlocks.steps,
                             *(["group content: the guide's rate is for a team"] if group else []),
                             *([f"+{supply:.1f}h making supplies ({supply_note})"] if supply_note else []),
                             *([f"loot: ~{gp * kills / 1e6:,.1f}m gp in coins and alchables (~{coin_hours:.1f}h of money making)"]
                               if coin_hours >= 0.05 else [])],
                    uncertain=group or unlocks.uncertain or "estimated" in how or "ASSUMED" in how,
                    why=gain_words(p, gain, target, what, " over your best owned", names)
                    + (f"; faster kills save ~{saved:.1f}h of your remaining {target} training (cost {gross:.1f}h -> {hours:.1f}h)"
                       if saved >= 0.05 else ""), skills=set(unlocks.skills),
                    needs=unlocks.needs + [f"~{kills:,.0f} kills of {src} (~{kills / kph:.1f}h)"],
                    unknowns=unlocks.unknowns + (["group content: the guide's rate is for a team"] if group else [])
                    + ([supply_note] if supply_note else [])
                    + (["kill rate estimated from gear"] if "estimated" in how else [])
                    + ([how] if "ASSUMED" in how else []),
                ))
        out += _crafted(ctx)
        out += _bought(ctx)
        out += _wanted(ctx)
        out += _target_weapons(ctx)
        # The same pieces from several monsters (Morrigan's from every revenant): keep the fastest.
        best: dict[str, Candidate] = {}
        for c in out:
            key = c.title.split(" for ", 1)[1] if c.title.startswith("Farm ") else c.title
            if key not in best or c.cost_hours < best[key].cost_hours:
                best[key] = c
        return undominated(list(best.values()))


GearTrack = _Gear()
