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


def resources(player) -> list[Resource]:
    """One Farming resource per herb seed kind held, plus the seeds received a day ([players.X.boosts])."""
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
    out, mix = [], []
    for seed, n in sorted(player.holdings.items()):
        rec = recs.get(seed)
        if rec is None or n < spp:
            continue
        mix.append((rec, n))
        out.append(Resource(
            name=f"{PREFIX}{seed} ({spp} a patch)", source=f"the {n:,} held; {why}",
            xp_fn=lambda level, rec=rec: gk.patch_xp(player, rec, spp, level=level),
            units=n // spp, hours_per_unit=hours, skills={"Farming"}, min_level=rec["level"], verified=True,
            trained=True, day_cap=cap))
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


def favour(player, used: dict[str, int]) -> float:
    """Crux Eqal favour from the herb patches a plan used (Farming 50 and up)."""
    if player.level("Farming") < gk.MIN_LEVEL:
        return 0.0
    spp = seeds_a_patch(player)
    held = [(seed, n) for seed, n in player.holdings.items() if seed in gk.FAVOUR]
    total = sum(n for _, n in held) or 1
    mean = sum(gk.FAVOUR[s][0] * n for s, n in held) / total if held else 0.0
    out = 0.0
    for name, n in used.items():
        if not name.startswith(PREFIX):
            continue
        seed = name.removeprefix(PREFIX).rsplit(" (", 1)[0]
        out += n * spp * (gk.FAVOUR[seed][0] if seed in gk.FAVOUR else mean)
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
    spp = seeds_a_patch(player)
    out: dict[str, int] = {}
    for name, n in used.items():
        if name.startswith(PREFIX) and RECEIVED not in name:
            seed = name.removeprefix(PREFIX).rsplit(" (", 1)[0]
            out[seed] = out.get(seed, 0) + n * spp
    return out
