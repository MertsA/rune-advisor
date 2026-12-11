"""Herb runs on the seeds a player has anyway, as Farming xp resources that come in by the real day.

Herb patches are calendar-limited rather than time-limited: a run is a few minutes of play (gathering.PATCHES: 9
patches, 8 minutes), then the herbs grow for 80 minutes (60 with Sydekix's Speedy Growth). So a plan can only fit so
many runs into the days it lasts: RUNS_AWAY (one run after the time away from the game, the patches having grown)
plus one every growth cycle of the day's play (gathering.PLAY_HOURS_PER_DAY), ASSUMED. resources.for_window shares
that daily cap among the seed kinds.

The seeds are those the player holds (one resource per kind, a unit = one patch planted with as many seeds as Plant
Power allows: garden_of_kharid.SEEDS by tier), and seeds that come in anyway (Slayer and boss drops): no drop stream
is modelled, so that is `herb_seeds_per_day` in `[players.X.boosts]` (default 0), taken to be the held seeds' mix.
Buying or gathering seeds for runs is the ordinary Farming rows' business (mechanics/farming.py), not this.

Each patch pays its seeds' planting xp and the harvests from Plant Power's lives (garden_of_kharid.patch_xp). From
Farming 50 a harvested patch also earns Crux Eqal favour (the Garden of Kharid's table, so much a seed): listed with
the plan (favour()), not credited against the Garden's purchases.
"""

from __future__ import annotations

from . import garden_of_kharid as gk
from .resources import Resource

PREFIX = "Herb patch of "
GROUP = "herb patches"
PATCH = "Herb patch"
RUNS_AWAY = 1  # ASSUMED: one run a day on patches grown while away from the game
SEEDS_PER_DAY = "herb_seeds_per_day"
RECEIVED = "seeds received"


def seeds_a_patch(player) -> int:
    return gk.SEEDS[gk.tier(player)]


def grow_minutes(player) -> int:
    return gk.SPEEDY_MINUTES if gk.owned(player, "Speedy Growth") else gk.GROW_MINUTES


def runs_per_day(player) -> float:
    from .recommend.gathering import PLAY_HOURS_PER_DAY

    return RUNS_AWAY + PLAY_HOURS_PER_DAY * 60 / grow_minutes(player)


def _records() -> dict[str, dict]:
    from .recommend.gathering import seeds

    return {r["seed"]: r for r in seeds() if PATCH in r.get("patch", []) and r["seed"] in gk.FAVOUR}


def _patch_hours() -> float:
    from .recommend.gathering import PATCHES

    patches, _, minutes = PATCHES[PATCH]
    return minutes / 60 / patches


def tranches(player, stock: dict[str, int], max_tier: int | None = None,
             grind: float | None = None) -> dict[tuple[str, int], int]:
    """Patches by (seed, Plant Power tier), climbing from the tier owned to `max_tier` (None: no climb). While
    climbing, the seeds planted are those worth least at the top tier for the favour they earn (xp a seed at
    `max_tier` over favour a seed), each patch with the seeds the tier bought so far allows, the next tier bought
    as soon as the favour held (the balance plus what the patches so far earned) pays for it. Once at the top, every
    seed left goes in at the top tier. With the skill's training rate `grind` (xp an hour), a seed's worth for
    climbing is its net cost in hours a favour instead: the patch's time less its xp now, plus the hours it would
    have saved at the top tier (if worth planting there at all), over its favour. A tier's Farming level isn't
    checked here: each tranche's resource waits for it (min_level)."""
    recs = _records()
    t = gk.tier(player)
    top = t if max_tier is None else max(t, max_tier)
    bal = float(gk.balance(player))
    left = {s: n for s, n in stock.items() if s in recs}
    out: dict[tuple[str, int], int] = {}

    hours = _patch_hours()

    def worth(seed: str) -> float:
        rec, f = recs[seed], gk.FAVOUR[seed][0]
        if not grind:
            return gk.patch_xp(player, rec, gk.SEEDS[top]) / gk.SEEDS[top] / f
        now, k = gk.SEEDS[t], gk.SEEDS[top]
        kept = max(0.0, gk.patch_xp(player, rec, k) / grind - hours) / k
        return (hours / now - gk.patch_xp(player, rec, now) / grind / now + kept) / f

    for seed in sorted(left, key=worth):
        while t < top:
            while t < top and bal >= gk.PLANT_POWER[t][0]:
                bal -= gk.PLANT_POWER[t][0]
                t += 1
            if t >= top or left[seed] < gk.SEEDS[t]:
                break
            out[(seed, t)] = out.get((seed, t), 0) + 1
            left[seed] -= gk.SEEDS[t]
            bal += gk.SEEDS[t] * gk.FAVOUR[seed][0]
    if t < top:            # not enough seeds to climb all the way: no climb at all past what was paid for
        return tranches(player, stock, t, grind) if t > gk.tier(player) else {
            (s, t): n // gk.SEEDS[t] for s, n in stock.items() if s in recs and n >= gk.SEEDS[t]}
    for seed, n in left.items():
        if n >= gk.SEEDS[top]:
            out[(seed, top)] = out.get((seed, top), 0) + n // gk.SEEDS[top]
    return out


def resources(player, max_tier: int | None = None, grind: float | None = None) -> list[Resource]:
    """Farming resources for the herb seeds held, one per seed kind and Plant Power tier (tranches: climbing to
    `max_tier` on the favour of the patches below it, which are then `forced`; None: the tier owned), plus the seeds
    received a day ([players.X.boosts], at the current tier)."""
    from .mechanics.profile import boosts
    from .recommend.gathering import PATCHES

    if not player.members:
        return []
    patches, _, minutes = PATCHES[PATCH]
    spp = seeds_a_patch(player)
    per_day = patches * runs_per_day(player)
    hours = minutes / 60 / patches
    cap = (GROUP, per_day)
    why = (f"up to {per_day:.0f} patches a day: {patches} a run, {RUNS_AWAY} run after time away and one every "
           f"{grow_minutes(player)} min of play (ASSUMED)")
    recs = _records()
    held = {seed: n for seed, n in player.holdings.items() if seed in recs}
    out = []
    parts = tranches(player, held, max_tier, grind)
    top = max((t for _, t in parts), default=gk.tier(player))
    climbing = top > gk.tier(player)   # the patches below the top tier are planted for the favour (forced)
    for (seed, t), n in sorted(parts.items()):
        rec, k = recs[seed], gk.SEEDS[t]
        bought = t > gk.tier(player)
        out.append(Resource(
            name=f"{PREFIX}{seed} ({k} a patch)",
            source=f"the {held[seed]:,} held" + (f", once Plant Power tier {t} is bought with the runs' favour"
                                                if bought else "") + f"; {why}",
            xp_fn=lambda level, rec=rec, k=k: gk.patch_xp(player, rec, k, level=level),
            units=n, hours_per_unit=hours, skills={"Farming"},
            min_level=max(rec["level"], gk.PLANT_POWER[t - 1][1] if bought else 1), verified=True,
            trained=True, day_cap=cap, forced=climbing and t < top))
    mix = [(recs[seed], n) for seed, n in held.items()]
    received = float(boosts(player).get(SEEDS_PER_DAY) or 0)
    if received > 0:
        if not mix:
            mix = [(r, 1) for r in recs.values() if r["level"] <= player.level("Farming")]
        total = sum(n for _, n in mix) or 1

        def mixed(level: int) -> float:
            return sum(n * gk.patch_xp(player, r, spp, level=level) for r, n in mix) / total

        out.append(Resource(
            name=f"{PREFIX}{RECEIVED} ({spp} a patch)",
            source=f"{received:g} seeds a day ({SEEDS_PER_DAY}), ASSUMED the held seeds' mix; {why}",
            xp_fn=mixed, per_day=received / spp, hours_per_unit=hours, skills={"Farming"},
            min_level=min(r["level"] for r, _ in mix), verified=True, trained=True, day_cap=cap))
    return out


def _parse(name: str) -> tuple[str, int] | None:
    """(seed, seeds a patch) from a herb patch resource's name."""
    if not name.startswith(PREFIX):
        return None
    seed, _, rest = name.removeprefix(PREFIX).rpartition(" (")
    count = rest.split(" ", 1)[0]
    return (seed, int(count)) if seed and count.isdigit() else None


def tier_reached(player, used: dict[str, int]) -> int:
    """The highest Plant Power tier the patches a plan used pay for: each tier's price (and the ones before it, less
    the balance) covered by the favour of the patches planted at lower tiers. A plan that leans on a tier its own
    patches didn't earn is re-planned without it (Context.level_plan)."""
    cur = gk.tier(player)
    earned_below = {t: 0.0 for t in range(len(gk.SEEDS))}
    top = cur
    for name, n in used.items():
        parsed = _parse(name)
        if parsed is None or parsed[0] not in gk.FAVOUR or parsed[1] not in gk.SEEDS:
            continue
        seed, k = parsed
        t = gk.SEEDS.index(k)
        top = max(top, t)
        for above in range(t + 1, len(gk.SEEDS)):
            earned_below[above] += n * k * gk.FAVOUR[seed][0]
    price, reached = -float(gk.balance(player)), cur
    for t in range(cur + 1, top + 1):
        price += gk.PLANT_POWER[t - 1][0]
        if earned_below[t] < price:
            break
        reached = t
    return reached


def tiers_bought(player, used: dict[str, int]) -> list[int]:
    """Plant Power tiers a plan's patches were planted at beyond the one owned."""
    cur = gk.tier(player)
    out = set()
    for name in used:
        parsed = _parse(name)
        if parsed and parsed[1] in gk.SEEDS and gk.SEEDS.index(parsed[1]) > cur:
            out.add(gk.SEEDS.index(parsed[1]))
    return sorted(out)


def favour(player, used: dict[str, int]) -> float:
    """Crux Eqal favour from the herb patches a plan used (Farming 50 and up)."""
    if player.level("Farming") < gk.MIN_LEVEL:
        return 0.0
    held = [(seed, n) for seed, n in player.holdings.items() if seed in gk.FAVOUR]
    total = sum(n for _, n in held) or 1
    mean = sum(gk.FAVOUR[s][0] * n for s, n in held) / total if held else 0.0
    out = 0.0
    for name, n in used.items():
        parsed = _parse(name)
        if parsed is None:
            continue
        seed, k = parsed
        out += n * k * (gk.FAVOUR[seed][0] if seed in gk.FAVOUR else mean)
    return out


def seeds_per_kill(source: str) -> dict[str, float]:
    """Herb seeds (those a herb patch grows) one kill of `source` drops on average, by the drop tables."""
    from .recommend.base import drop_tables

    recs = _records()
    out: dict[str, float] = {}
    for item, chance, qty, _ in drop_tables()["sources"].get(source, []):
        if item in recs and isinstance(chance, (int, float)):
            out[item] = out.get(item, 0.0) + chance * (qty or 1)
    return out


def seeds_from_kills(kills: dict[str, float]) -> dict[str, float]:
    """Herb seeds from so many kills of each monster."""
    out: dict[str, float] = {}
    for monster, n in kills.items():
        for seed, per in seeds_per_kill(monster).items():
            out[seed] = out.get(seed, 0.0) + n * per
    return out


def seeds_planted(player, used: dict[str, int]) -> dict[str, int]:
    """Seeds the herb patches a plan used take out of the bank (held kinds only; received seeds never were held)."""
    out: dict[str, int] = {}
    for name, n in used.items():
        parsed = _parse(name)
        if parsed and RECEIVED not in name:
            out[parsed[0]] = out.get(parsed[0], 0) + n * parsed[1]
    return out


def herbs_harvested(player, used: dict[str, int]) -> dict[str, float]:
    """Grimy herbs the herb patches a plan used yield (held seed kinds; the received seeds' kinds are unknown): Herblore
    supply for later goals of a joint plan."""
    records = _records()
    out: dict[str, float] = {}
    for name, n in used.items():
        parsed = _parse(name)
        if not parsed or RECEIVED in name or (rec := records.get(parsed[0])) is None or not rec.get("crops"):
            continue
        herb = rec["crops"][0]
        out[herb] = out.get(herb, 0.0) + n * gk.patch_crops(player, rec, parsed[1])
    return out

