"""The Garden of Kharid: the Crux Eqal druids' favour and Sydekix's Shop of Balance, costed as herb runs.

Favour is earned on harvesting the last herb of any herb patch, from level 50 Farming once Polletix has been spoken
to: so much a seed planted (FAVOUR, the wiki's table), 50 a seed for the day's herb (random per player and day; the
Garden of Kharid page). Plant Power plants several seeds in one patch (1, 2, 4, 7, 10 by tier), so it multiplies the
favour of a run. The balance caps at 100,000 and is the export's CURRENCY_DESERT_FARM.

The shop's permanent unlocks (SHOP: price, Farming level, the game's bit) are three achievements' tests: Power
Planter I (Plant Power tier 1), Power Planter II (tier 4) and A Druid's Sidekick (tier 4 and six more, 193,950
favour in all). The tier is DESERT_FARM_MULTISEEDING_TIER_UNLOCKED (0-4), which the tests carry as their current
value; the other bits travel with A Druid's Sidekick's tests.

Cost: buy in the wiki's order (Plant Power tiers first, each raising the favour of every later run; Speedy Growth
after), each stretch of favour earned by herb runs at the seeds a patch the tiers bought so far allow, with the seed
costing least per favour: the gatherer's hours a seed (ironmen grow from seeds they find) plus the run's time
(gathering.PATCHES or [farming]: patches and minutes a run), over the favour it gives. The day's herb is an option
too: ASSUMED planted every run (seeds of each kind it can be kept in stock), costed at the mean of those seeds.
Each run waits a herb's 80-minute growth (calendar time). Farming xp: each seed's planting xp, and the harvests from
the lives Plant Power gives a patch (MULTI_LIVES, plus the planner's compost) at the seed's keep chance; the herbs
themselves aren't valued. Seeds already held aren't taken off.

Source: RuneScape Wiki, Garden of Kharid, Crux Eqal favour, Sydekix's Shop of Balance, Plant Power, the
achievement pages (CC BY-NC-SA 3.0).
"""

from __future__ import annotations

from dataclasses import dataclass, field

BALANCE_VAR = "CURRENCY_DESERT_FARM"
TIER_VAR = "DESERT_FARM_MULTISEEDING_TIER_UNLOCKED"
CAP = 100_000
MIN_LEVEL = 50
DAILY_FAVOUR = 50
SEEDS = [1, 2, 4, 7, 10]                       # seeds a patch at Plant Power tier 0-4
MULTI_LIVES = {1: 3, 2: 5, 4: 8, 7: 12, 10: 15}  # harvest lives a patch with no compost (Plant Power page)
GROW_MINUTES, SPEEDY_MINUTES = 80, 60

# Favour a seed (not the day's herb), and whether the seed can be the day's herb (the wiki's table).
FAVOUR = {"Guam seed": (10, True), "Marrentill seed": (10, True), "Tarromin seed": (15, True),
          "Harralander seed": (15, True), "Ranarr seed": (20, True), "Spirit weed seed": (20, True),
          "Toadflax seed": (25, True), "Irit seed": (25, True), "Wergali seed": (25, True),
          "Avantoe seed": (30, True), "Kwuarm seed": (30, True), "Bloodweed seed": (35, False),
          "Erzille seed": (30, False), "Snapdragon seed": (35, True), "Argway seed": (30, False),
          "Cadantine seed": (35, True), "Ugune seed": (30, False), "Lantadyme seed": (40, True),
          "Shengo seed": (30, False), "Arbuck seed": (40, True), "Dwarf weed seed": (40, True),
          "Samaden seed": (30, False), "Torstol seed": (45, True), "Fellstalk seed": (45, True)}

# The shop's permanent unlocks: (favour, Farming level, the game's bit); Plant Power by tier.
PLANT_POWER = [(250, 50), (1200, 70), (7500, 90), (25000, 110)]
SHOP = {"Speedy Growth": (25000, 0, "DESERT_FARM_HERB_GROWTH_UNLOCKED"),
        "Bountiful Harvest": (15000, 0, "DESERT_FARM_BONUS_PRODUCE_UNLOCKED"),
        "Buckets All the Way Down": (10000, 0, "DESERT_FARM_BUCKETLESS_COMPOST_UNLOCKED"),
        "Quick-cense": (30000, 0, "DESERT_FARM_FAST_INCENSE_CREATION_UNLOCKED"),
        "Makes-cense": (30000, 0, "DESERT_FARM_INCENSE_CREATION_BONUS"),
        "Honorary druid": (50000, 0, "DESERT_FARM_TITLE_UNLOCKED")}
# Achievement -> (Plant Power tier wanted, other unlocks wanted)
ACHIEVEMENTS = {"Power Planter I": (1, []), "Power Planter II": (4, []),
                "A Druid's Sidekick": (4, list(SHOP))}


def balance(player) -> int:
    return int((getattr(player, "vars", None) or {}).get(BALANCE_VAR) or 0)


def tier(player) -> int:
    """Plant Power tier bought: the variable if exported, else the achievement tests' current value."""
    v = getattr(player, "vars", None) or {}
    if TIER_VAR in v:
        return int(v[TIER_VAR])
    best = 0
    for name, (want, _) in ACHIEVEMENTS.items():
        a = player.achievements.get(name)
        if a is None:
            continue
        if a.completed:
            best = max(best, want)
        elif want == len(PLANT_POWER):   # the tier 4 test carries the tier bought as its current value
            best = max([best] + [int(r.get("currentValue") or 0) for r in a.requirements
                                 if r.get("totalValue") == want and r.get("currentValue") is not None])
    return best


def owned(player, unlock: str) -> bool:
    return bool((getattr(player, "vars", None) or {}).get(SHOP[unlock][2]))


@dataclass
class Purchase:
    name: str
    favour: int
    level: int
    seeds_before: int          # seeds a patch while earning it


def purchases(player, achievement: str) -> list[Purchase]:
    """What is still to buy for an achievement, in buying order."""
    want_tier, others = ACHIEVEMENTS[achievement]
    have = tier(player)
    out = [Purchase(f"Plant Power (Tier {t + 1})", price, level, SEEDS[t])
           for t, (price, level) in enumerate(PLANT_POWER) if have <= t < want_tier]
    seeds = SEEDS[max(have, want_tier)]
    for name in others:
        if not owned(player, name):
            price, level, _ = SHOP[name]
            out.append(Purchase(name, price, level, seeds))
    return out


@dataclass
class SeedChoice:
    seed: str                  # a seed, or "the day's herb"
    favour: float              # favour a seed
    hours: float               # gatherer hours a seed
    xp: float                  # Farming xp a patch at this many seeds
    note: str = ""


def patch_xp(player, rec: dict, seeds_a_patch: int, compost: int | None = None, level: int | None = None) -> float:
    """Farming xp of one herb patch planted with `seeds_a_patch` seeds of `rec` (a gathering.seeds() record): each
    seed's planting xp and the harvests from Plant Power's lives (MULTI_LIVES plus compost) at the seed's keep chance
    (at Farming `level`, default the player's)."""
    from .mechanics.farming import COMPOST_LIVES, DEFAULT_COMPOST, expected_yield
    from .mechanics.profile import boosts

    return seeds_a_patch * rec["plant_xp"] + rec["harvest_xp"] * patch_crops(player, rec, seeds_a_patch, compost, level)


def patch_crops(player, rec: dict, seeds_a_patch: int, compost: int | None = None, level: int | None = None) -> float:
    """Herbs one patch planted with `seeds_a_patch` seeds of `rec` yields: a single-seed patch's crops scaled by Plant
    Power's lives (MULTI_LIVES plus compost) over the seed's own."""
    from .mechanics.farming import COMPOST_LIVES, DEFAULT_COMPOST, expected_yield
    from .mechanics.profile import boosts

    if compost is None:
        compost = COMPOST_LIVES.get(boosts(player).get("compost") or DEFAULT_COMPOST, 0)
    one = expected_yield(player, rec, level)   # crops a single-seed patch: lives / (1 - keep)
    lives = rec["harvest_life"] + compost
    return one * (MULTI_LIVES[seeds_a_patch] + compost) / lives if one else 0.0


def seed_choices(ctx, seeds_a_patch: int) -> list[SeedChoice]:
    """Every herb seed the player can plant and the gatherer fully sources, and the day's herb."""
    from .mechanics.farming import COMPOST_LIVES, DEFAULT_COMPOST
    from .mechanics.profile import boosts
    from .recommend.gathering import seeds as all_seeds

    p, g = ctx.player, ctx.gatherer
    level = p.level("Farming")
    compost = COMPOST_LIVES.get(boosts(p).get("compost") or DEFAULT_COMPOST, 0)
    out, daily = [], []
    for rec in all_seeds():
        name = rec["seed"]
        if name not in FAVOUR or rec["level"] > level or FAVOUR[name][0] <= 0:
            continue
        src = g.complete_source(name) if g is not None else None
        if src is None:
            continue
        xp = patch_xp(p, rec, seeds_a_patch, compost)
        out.append(SeedChoice(name, FAVOUR[name][0], src.cost_per_unit, xp))
        if FAVOUR[name][1]:
            daily.append(out[-1])
    if daily:
        n = len(daily)
        out.append(SeedChoice("the day's herb", DAILY_FAVOUR, sum(c.hours for c in daily) / n,
                              sum(c.xp for c in daily) / n,
                              f"ASSUMED planted every run: any of {n} kinds, seeds of each kept in stock"))
    return out


@dataclass
class Stretch:
    """Favour earned at one Plant Power tier, by one seed."""
    favour: float
    seeds_a_patch: int
    choice: SeedChoice
    runs: float
    hours: float
    xp: float
    buys: list[str] = field(default_factory=list)


def stretches(ctx, achievement: str) -> list[Stretch]:
    """The favour still to earn for an achievement, as stretches at each tier with the cheapest seed for each."""
    p = ctx.player
    patches, _, minutes = ctx.gatherer.patches("Herb patch") if ctx.gatherer is not None else (9, 0, 8)
    held = balance(p)
    out: list[Stretch] = []
    for buy in purchases(p, achievement):
        need = max(0.0, buy.favour - held)
        held = max(0.0, held - buy.favour)
        if out and out[-1].seeds_a_patch == buy.seeds_before:
            out[-1].favour += need
            out[-1].buys.append(buy.name)
        else:
            out.append(Stretch(need, buy.seeds_before, None, 0, 0, 0, [buy.name]))
    for s in out:
        choices = seed_choices(ctx, s.seeds_a_patch)
        if not choices:
            continue

        def per_favour(c: SeedChoice) -> float:
            run_favour = patches * s.seeds_a_patch * c.favour
            return (minutes / 60 + patches * s.seeds_a_patch * c.hours) / run_favour

        s.choice = min(choices, key=per_favour)
        s.runs = s.favour / (patches * s.seeds_a_patch * s.choice.favour)
        s.hours = s.favour * per_favour(s.choice)
        s.xp = s.runs * patches * s.choice.xp
    return out
