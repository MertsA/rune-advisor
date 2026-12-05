"""Prayer from its mechanics: bones buried or offered one after another, an inventory at a time.

The guide's bone rows already carry what one bone pays (the bone's xp x the place's multiplier,
scripts/build_prayer_rows.py; the Fort's chapel at the player's tier, fort.adjust_row). This rates them: seconds a
bone = its ticks + its share of the trip to refill the backpack, so the planner's bones an hour replace the guide's.

Burying is one tick a bone (the guides: 5,999 an hour "if tick perfect"). The ticks between offerings at an altar
are on no wiki page: OFFER_TICKS is ASSUMED, to be timed once in game (an inventory of 28 at the chapel). With it the
Chaos Temple page's own figures (about 1,400 an hour banking with Simon, about 2,000 un-noting with Harrison) come
out at 1,337 and 1,888.

Not modelled: the Ectofuntus (worship and grinder ticks are on no page: its rows keep the guide's figure), a beast
of burden's extra bones a trip, the chapel burners' saved offerings, powder of burials.
"""

from __future__ import annotations

import re

from ..models import PlayerState
from . import trips
from .profile import outfit_bonus

BURY_TICKS = 1
OFFER_TICKS = 3  # ASSUMED: not on the wiki
BACKPACK = 28
CHAOS_TIERS = ("Easy", "Medium", "Hard")  # +50% of the bone's xp each at the Chaos altar; the Elite rows have theirs
CHAOS_BASE = 1.5

_BONE = re.compile(r"^(?:Burying|Offering) (.+?)(?: at |$)")


def _done(player: PlayerState, name: str) -> bool:
    got = player.achievements.get(name)
    return got is not None and got.completed


def own(row: dict, player: PlayerState) -> dict | None:
    """What one bone of a guide's burying or offering row takes for this player: xp, ticks, seconds with its share
    of the refill trip, and how; None for any other row."""
    method = row.get("method", "")
    if row.get("skill") != "Prayer" or not method.startswith(("Burying ", "Offering ")):
        return None
    variants = (row.get("recipe") or {}).get("variants")
    if not variants:
        return None
    xp, notes = variants[0]["xp"], []
    hard = _done(player, "Wilderness Set Tasks - Hard")
    if method.startswith("Burying"):
        ticks, place, where = BURY_TICKS, "bank", "at a bank chest"
    elif "Fort Forinthry chapel" in method:
        ticks, place, where = OFFER_TICKS, "bank", "the chapel's bank chest"
    elif "Chaos altar" in method:
        ticks = OFFER_TICKS
        place, where = ("bank", "Harrison un-noting beside the altar (Hard Wilderness)") if hard else \
            ("nearby", "Simon outside the temple walls as the bank")
        if "Elite Wilderness" not in method:
            # The plain row is written at the altar's +50% for anyone: each task set below Elite adds 50% more.
            tiers = sum(_done(player, f"Wilderness Set Tasks - {t}") for t in CHAOS_TIERS)
            if tiers:
                xp *= (CHAOS_BASE + 0.5 * tiers) / CHAOS_BASE
                notes.append(f"{CHAOS_BASE + 0.5 * tiers:.0%} of the bone's xp with {tiers} Wilderness task sets")
    else:  # a player-owned house's altar
        ticks, place, where = OFFER_TICKS, "nearby", "a teleport to a bank and back to the house"
    outfit, what = outfit_bonus(player, "Prayer")
    if outfit:
        xp *= 1 + outfit
        notes.append(what)
    trip = trips.BANK_SECONDS[place]
    seconds = ticks * 0.6 + trip / BACKPACK
    how = (f"{xp:g} xp a bone, {ticks} tick{'s' if ticks > 1 else ''} each"
           f"{' (ASSUMED: the ticks between offerings are on no wiki page)' if ticks == OFFER_TICKS else ''}, "
           f"{BACKPACK} a trip with a {trip:g} s refill ({where}; ASSUMED): {3600 / seconds:,.0f} an hour")
    return {"xp": xp, "ticks": ticks, "seconds": seconds, "output": row["recipe"]["output"],
            "materials": variants[0]["materials"], "how": "; ".join([how] + notes)}


CREMATION = {"Vyrelord", "Vyrelady"}
LEGS_BONUS = 0.5  # Morytania legs 4: cremation's Prayer xp "increased by 50%" (whether the Firemaking xp too: on no page)
CREMATION_XP = [(90, 280.0, 200.0), (60, 210.0, 150.0), (1, 78.0, 150.0)]  # (Prayer level, Prayer xp, Firemaking xp)


def cremation_rows(player: PlayerState, rows: list[dict]) -> list[dict]:
    """Prayer from the Sunspear's cremation of vyres: each kill of the combat sim's Sunspear rows pays Prayer and
    Firemaking xp (the Vyrelord page: 210 and 150 a kill, 280 and 200 "at level 90", taken as Prayer 90; +50% with
    Morytania legs 4, not read). The kills an hour are the combat sim's for that spot."""
    from ..drops import tables
    from . import row as sim_row

    monsters = tables()["monsters"]
    level = player.level("Prayer")
    prayer_xp, fire_xp = next((p, f) for at, p, f in CREMATION_XP if level >= at)
    best = None
    for r in rows:
        src = next((s for s in r.get("drop_sources") or [] if s in CREMATION), None)
        if not src or "Sunspear" not in r["method"] or r.get("base_method") or r.get("consumes"):
            continue
        per_kill = (monsters.get(src) or {}).get("xp")
        if not per_kill or r["level_min"] > player.level(r["skill"]):
            continue
        kills = r["xp_per_hour"] / per_kill
        if best is None or kills > best[0]:
            best = (kills, r)
    if best is None:
        return []
    kills, base = best
    legs = "Morytania legs 4" in player.holdings
    if legs:
        prayer_xp *= 1 + LEGS_BONUS
    return [sim_row("Prayer", "Vyres cremated by the Sunspear (simulated)", max(level, 1), None, kills * prayer_xp,
                    side_xp={"Firemaking": kills * fire_xp, base["skill"]: base["xp_per_hour"]},
                    assumptions=[f"{kills:,.0f} kills an hour of {base['method']} (the combat sim's), "
                                 f"{prayer_xp:g} Prayer and {fire_xp:g} Firemaking xp a cremation"
                                 + (f" (Prayer +{LEGS_BONUS:.0%} with Morytania legs 4)" if legs else "")]
                    + list(base.get("assumptions") or [])[:2],
                    activity="Vyrelords with the Sunspear", requirements="The Lord of Vampyrium; Sunspear",
                    drop_sources=list(base.get("drop_sources") or []))]
