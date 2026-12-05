"""Processing skills (Herblore, Fletching, Crafting, Cooking, Smithing at furnaces, Construction,
Summoning, Runecrafting, Prayer...) from recipe ticks plus inventory trips.

A recipe's time per action is its `ticks` (Bucket:Recipe) plus its share of a trip: one trip per
backpack of materials (stackables take one slot), at a round-trip time set by where the recipe is made
(FACILITY_PLACE; the times are assumptions in trips.BANK_SECONDS). Recipes without ticks fall back to
the ticks of recipes made the same way (`assumed_ticks`), flagged. A recipe's rate is never clamped to the skill's
(the user, 2026-12-04: flag, don't cap): one far past it, or on assumed ticks, is named in the plan (`doubts`).

`effective(player, recipe)` applies what changes a recipe's xp or yield for this player:
- xp outfits, the Wise perk, clan avatar (profile.py);
- Summoning pouches at the Shrine of Inanna (boosts.shrine_recipe);
- Cooking burns: a share of the food burns, so xp and output per material drop. Foods whose page has a
  success chart (data `burn_charts`, 36) use it; the rest rise linearly from BURN_FLOOR (the charts'
  median at the recipe's level) to 100% at the no-burn level (with Cooking gauntlets if owned); "Never"
  stops at NEVER_CEILING;
- Herblore: Brooch of the Gods and the Botanist's amulet each give a 5% chance of an extra potion
  (Module:Skill calc/Herblore/data `brooch`, `botanist_amulet`);
- Runecrafting: runes per essence from the level (Module:Multiple runes), essence per trip from
  pouches (an altar crafts the whole inventory at once).
"""

from __future__ import annotations

from .. import travel
from ..models import PlayerState
from . import data, profile, trips

TICK = 0.6
DEFAULT_TICKS = 2
# A recipe this many times the skill's rate is named in the plans that use it (`doubts`). Most are right: one
# action on costly materials (an artefact restored, a pouch infused), so the supplies are what limit them.
MAX_OVER_RATE = 2.0
ALTAR_TICKS = 3  # crafting an inventory at an altar (one action)
EXALTED_TICKS = 3
OBELISK_TICKS = 3  # infusing an inventory of pouches
BURN_FLOOR = 0.76  # median success at the recipe's level over the foods with a success chart (34)
NEVER_CEILING = 0.95
NEVER_SPAN = 30  # levels from the recipe's level to NEVER_CEILING when burning never stops
# Where a facility is relative to a bank (assumptions; see trips.BANK_SECONDS).
FACILITY_PLACE = {
    # The Fort Forinthry sawmill has a bank chest beside it (its page: 2 ticks a plank and "roughly 2,800 planks an
    # hour taking banking into account", i.e. ~2.4 s of banking per 28 logs).
    "Runecrafting altar": "remote", "Ectofuntus": "remote", "Sawmill": "bank", "Tanner": "remote",
    "Anvil": "nearby", "Burial Anvil": "nearby", "Dragonkin anvil": "nearby", "Obelisk": "nearby",
    "Summoning obelisk": "nearby", "Furniture workbench": "nearby", "Soul forge": "nearby",
    "Creation kiln": "nearby", "Offering cradle": "nearby", "Bone grinder": "remote",
}
# Transcribed from Module:Multiple runes.
POUCHES = {"Small pouch": 2, "Medium pouch": 7, "Large pouch": 15, "Giant pouch": 26, "Massive pouch": 43,
           "Expansive pouch": 69}
RUNE_LEVELS = {
    "Air rune": [1, 11, 22, 33, 44, 55, 66, 77, 88, 99, 110, 121, 132, 143],
    "Spirit rune": [1, 11, 22, 33, 44, 55, 66, 77, 88, 99, 110, 121, 132, 143],
    "Mind rune": [1, 14, 28, 42, 56, 70, 84, 98, 112, 126, 140],
    "Water rune": [5, 19, 38, 57, 76, 95, 114, 133, 152], "Earth rune": [9, 26, 52, 78, 104, 130],
    "Fire rune": [14, 35, 70, 105, 140], "Body rune": [20, 46, 92, 138], "Bone rune": [20, 46, 92, 138],
    "Cosmic rune": [27, 59, 118, 177], "Chaos rune": [35, 74, 148], "Astral rune": [40, 82, 164],
    "Flesh rune": [40, 82, 164], "Nature rune": [44, 91, 182], "Law rune": [54, 110, 220],
    "Miasma rune": [60, 120, 180], "Death rune": [65, 131], "Blood rune": [77, 154], "Time rune": [100, 200],
}
# Savvy runecrafting (its wiki page; in the game since 29 September 2025, when the Abyss's own xp boost went): extra
# xp for crafting runes at an altar, by Runecrafting level. Not at the Necromantic Rune Temple's altars, not for
# unstable essence. (level, bonus), the total at that level.
SAVVY = [(25, 0.75), (35, 1.5), (60, 2.0), (70, 2.5), (95, 2.75), (105, 3.0)]
NECROMANCY_RUNES = {"Spirit rune", "Bone rune", "Flesh rune", "Miasma rune"}
# The Soul altar (Template:Soul rune crafting): essence goes into a charger, 4 essence a charge, 10 xp and 6 seconds
# a charge (the charger works by itself; it holds 100 essence and the altar 100 charges); binding pays 220 xp a
# charge and 12 runes per 5 charges. The recipe data's "5 essence, 220 xp, 3 runes" is replaced by one charge.
SOUL_CHARGE = {"essence": 4.0, "xp": 220.0 + 10.0, "runes": 12 / 5, "seconds": 6.0}
HERBLORE_EXTRA = {"Brooch of the Gods": "brooch", "Botanist's amulet": "botanist_amulet"}


def doubts(used: list[tuple[dict, float, float]], player: PlayerState | None = None) -> list[str]:
    """What a plan says about the recipes it leans on, [(recipe, its xp an hour, the skill's rate at that level)]:
    one line for those whose ticks are assumed, one for those far past the skill's rate. Their rates are used as
    they are; this is where a wrong one shows."""
    assumed, fast = {}, {}
    for recipe, rate, skill_rate in used:
        if not timed(recipe, player):
            assumed[recipe["output"]] = assumed_ticks(recipe)
        if skill_rate and rate > MAX_OVER_RATE * skill_rate:
            fast[recipe["output"]] = max(fast.get(recipe["output"], 0), rate / skill_rate)

    def listed(d: dict, fmt) -> str:
        top = sorted(d.items(), key=lambda kv: -kv[1])[:DOUBTS_NAMED]
        return ", ".join(fmt(k, v) for k, v in top) + (f" and {len(d) - len(top)} more" if len(d) > len(top) else "")

    out = []
    if assumed:
        out.append("ASSUMED ticks (not on the recipe's page; taken from recipes made the same way): "
                   + listed(assumed, lambda k, v: f"{k} ({v:g})"))
    if fast:
        out.append("UNCHECKED recipe rates, far past the skill's usual rate (their supplies are what limits them): "
                   + listed(fast, lambda k, v: f"{k} x{v:.1f}"))
    return out


DOUBTS_NAMED = 4  # recipes named in one flag line


def trip_seconds(recipe: dict, player: PlayerState | None, where: str | None = None,
                 forged: bool = False) -> tuple[float, str]:
    """A recipe's bank round trip in seconds and how it was had: the travel table's quickest measured trip from a
    facility of the recipe's kind the player can reach (travel.bank_trip), else trips.BANK_SECONDS for its kind of
    place (ASSUMED). Recipes made anywhere keep the bank-chest time."""
    where = where or place(recipe)
    kinds = travel.facility_kinds(recipe) or (["anvil"] if forged else None)
    if player is not None and kinds and (t := travel.bank_trip(kinds, player)) is not None:
        return t.seconds, t.how
    return trips.BANK_SECONDS[where], f"{trips.BANK_SECONDS[where]:g} s bank trip (ASSUMED)"


def trip_note(recipe: dict, player: PlayerState | None) -> str:
    forged = forge_ticks(recipe, player) is not None
    return trip_seconds(recipe, player, FACILITY_PLACE["Anvil"] if forged else None, forged)[1]


def place(recipe: dict) -> str:
    facility = (recipe.get("facility") or "").split(",")[0].strip()
    for key, where in FACILITY_PLACE.items():
        if facility.startswith(key):
            return where
    if at_altar(recipe):  # "Air altar", "Soul altar"...: every rune altar is a trip from a bank
        return "remote"
    return "bank"


def at_altar(recipe: dict) -> bool:
    """Essence crafted into runes at a Runecrafting altar (not the staves and orbs ascended at the Ourania one)."""
    return recipe["skill"] == "Runecraft" and "altar" in (recipe.get("facility") or "").lower() \
        and any("essence" in name.lower() for name, _ in recipe["materials"])


def assumed_ticks(recipe: dict) -> float:
    """Ticks for a recipe whose page gives none: the median of the recipes made the same way (same skill, same
    facility) that do say, else DEFAULT_TICKS. ASSUMED either way (cooking on a range is 4 ticks for every food
    that states it; sweetcorn's page states none)."""
    if (recipe.get("facility") or "") == ADORNING:
        return adorning_ticks(recipe)
    return _typical_ticks().get((recipe["skill"], recipe.get("facility") or ""), DEFAULT_TICKS)


# Adorning a full + 5 set at a tailor's display (Tailoring page: "similar to creating burial equipment in
# Smithing"; the recipe's time is "Varies" and no page gives it). ASSUMED to follow burial sets: half the progress
# of the pieces' last upgrades, in one go. Apex hide: 2,304 ticks of + 5 steps -> 1,152 ticks for 304,128 xp.
ADORNING = "Tailor's display"
ADORNING_PROGRESS = 0.5
ADORNED_XP = ((109, 0.10), (106, 0.05))  # Tailoring page: +5% xp for adorned sets at Crafting 106, +10% at 109


def adorning_ticks(recipe: dict) -> float:
    from ..recommend.catalogue import by_output

    ticks = 0.0
    for name, qty in recipe["materials"]:
        if " + " not in name:
            continue  # the thread
        last = [r["ticks"] for r in by_output().get(name, ()) if r.get("ticks")]
        ticks += qty * min(last, default=0.0)
    return ticks * ADORNING_PROGRESS or DEFAULT_TICKS


def _typical_ticks() -> dict[tuple[str, str], float]:
    global _TYPICAL
    if _TYPICAL is None:
        from statistics import median

        from ..recommend.catalogue import catalogue

        seen: dict[tuple[str, str], list[float]] = {}
        for r in catalogue():
            if r["skill"] and r.get("ticks") and r.get("xp") and not r.get("conversion"):
                seen.setdefault((r["skill"], r.get("facility") or ""), []).append(r["ticks"])
        _TYPICAL = {k: median(v) for k, v in seen.items() if len(v) >= 5}
    return _TYPICAL


_TYPICAL: dict[tuple[str, str], float] | None = None


def timed(recipe: dict, player: PlayerState | None = None) -> bool:
    """Whether a recipe's time comes from its page or a model of ours, not from `assumed_ticks`."""
    if recipe.get("ticks") or recipe.get("kill") or at_altar(recipe):  # 0 ticks on a page is no time either
        return True
    return forge_ticks(recipe, player) is not None


def forge_ticks(recipe: dict, player: PlayerState | None) -> float | None:
    """The forging model's ticks for a Smithing recipe worked at an anvil (progress-based: its page has no ticks);
    also one whose page names no facility but whose item the model forges (off-hand warhammers)."""
    facility = recipe.get("facility") or ""
    if recipe["skill"] != "Smithing" or player is None or recipe.get("ticks") or (facility and "nvil" not in facility):
        return None
    from .smithing import step_ticks

    return step_ticks(player, recipe["output"])


def essence_per_trip(player: PlayerState) -> int:
    pouch = max((n for name, n in POUCHES.items() if name in player.holdings), default=0)
    return trips.INVENTORY + pouch


def savvy(level: int) -> float:
    """Savvy runecrafting's xp bonus at a Runecrafting level (0.75 = +75%)."""
    return max((bonus for at, bonus in SAVVY if level >= at), default=0.0)


def runes_per_essence(rune: str, level: int) -> int:
    return max(1, sum(1 for lv in RUNE_LEVELS.get(rune, [1]) if level >= lv))


ASSUMED_KILLS_PER_HOUR = 60.0  # a kill-bound recipe with no player or no record of the creature


def action_seconds(recipe: dict, player: PlayerState | None = None) -> float:
    """Seconds per action including its share of the trip."""
    skill = recipe["skill"]
    if target := recipe.get("kill"):  # done by killing something (a binding contract's creature): one kill an action
        from .combat import kills_per_hour

        rate = kills_per_hour(player, target) if player is not None else None
        return 3600 / (rate[0] if rate and rate[0] > 0 else ASSUMED_KILLS_PER_HOUR)
    where = place(recipe)
    if (forged := forge_ticks(recipe, player)) is not None:
        where = FACILITY_PLACE["Anvil"]
    trip, _ = trip_seconds(recipe, player, where, forged is not None)
    if at_altar(recipe):
        per_trip = essence_per_trip(player) if player else trips.INVENTORY
        essence = sum(q for name, q in recipe["materials"] if "essence" in name.lower()) or 1
        if recipe["output"] == "Soul rune":
            # The charger and the carrying run side by side: whichever is slower sets the pace.
            return max(SOUL_CHARGE["seconds"], trip * essence / per_trip) * essence / SOUL_CHARGE["essence"]
        if any(name == "Exalted essence" for name, _ in recipe["materials"]):
            # Exalted essence is bound one at a time, 3 ticks each (Exalted essence page).
            return EXALTED_TICKS * TICK * essence + trip * essence / per_trip
        return (ALTAR_TICKS * TICK + trip) * essence / per_trip
    if skill == "Summoning" and "belisk" in (recipe.get("facility") or "") and (recipe.get("ticks") or 1) <= 1:
        n = trips.actions_per_inventory(recipe["materials"])
        return (OBELISK_TICKS * TICK + trip) / n
    ticks = recipe.get("ticks")
    if forged is not None:
        # Forging is progress-based (no recipe ticks): the forging model's ticks for this item or "+k" step.
        ticks = forged
    ticks = max(ticks or assumed_ticks(recipe), 1)
    n = trips.actions_per_inventory(recipe["materials"])
    return ticks * TICK + trip / n


# Guide methods whose recipe is not the whole activity, so the recipe's own time says nothing about them: Runespan
# nodes are siphoned and Crafteneering gathers its hides on the spot. Matched on the start of the method's name; they
# keep the guide's figure, flagged.
NOT_THE_RECIPE = ("Runespan", "Crafteneering")
UNMODELLED_OUTPUTS: dict[str, str] = {}  # {product: why the planner can't time it yet}
SPELL_WORDS = ("telekinetic", "superglass", "lunar", "spell")  # a guide method's name saying it is cast
GUIDE_AGREES = (0.8, 1.25)  # the planner's own figure within this of the guide's is taken as agreeing


def timed_row(row: dict, player: PlayerState) -> dict | None:
    """A guide's method that is a recipe, rated by the planner itself: the recipe's xp for this player over its
    ticks and trips (action_seconds), for every way the catalogue makes the product. The guide's figure stays on
    the row as `guide_rate`, for the check only (guide_check.py); `guide_ratio` is ours over the guide's. None when
    the method isn't a recipe the planner can time (it then keeps the guide's figure)."""
    from ..cost import typical_rate
    from ..recommend.catalogue import _usable, by_output, current
    from ..xp import SKILL_ALIASES

    if row.get("basis"):
        return None
    from . import firemaking, prayer

    # Methods timed by hand-written mechanics (an altar's offerings, a line of fires): xp, ticks and trip there.
    for own in (prayer.own, firemaking.own):
        if (t := own(row, player)) is not None:
            return rated(row, t["xp"] * 3600 / t["seconds"], t["output"],
                         [{"output_qty": 1, "xp": t["xp"], "ticks": t["ticks"], "materials": t["materials"]}], t["how"])
    recipe = row.get("recipe")
    if not recipe or recipe.get("match") == "low" or row["method"].startswith(NOT_THE_RECIPE) \
            or recipe["output"] in UNMODELLED_OUTPUTS:
        return None
    skill = SKILL_ALIASES.get(row["skill"], row["skill"])
    output = recipe["output"]
    made, how = None, ""
    if output not in by_output() and recipe.get("variants") and all(v.get("ticks") for v in recipe["variants"]):
        # A recipe the catalogue lacks, written out on the row with its ticks (a cleansing crystal's two minutes).
        made = [{"skill": skill, "output": output, "facility": "", "level": row["level_min"], **v}
                for v in recipe["variants"]]
        made = [{**r, "xp": r["xp"] * (1 + xp_bonus(player, skill))} for r in made]
    if skill == "Smithing":
        from .smithing import forged

        if (chain := forged(player, output)) is not None:
            # A guide's "forging X + 5" is the item made from bars, every upgrade on the way: the forging model's chain.
            made = [chain]
            how = f"forged from bars through every upgrade, {chain['ticks']:,.0f} ticks (forging model)"
    if made is None:
        made = [effective(player, r) for r in current(
            [r for r in by_output().get(output, ()) if SKILL_ALIASES.get(r["skill"], r["skill"]) == skill
             and r.get("xp") and not r.get("conversion") and _usable(r, player)], player)]
        # Like with like: a batch cast from the Lunar book (Telekinetic Grind: a backpack ground in one action) is
        # another method than the same product made by hand, and the guides rate the two apart.
        cast = [r for r in made if r.get("lunar")]
        if cast and len(cast) < len(made):
            spell = any(w in row["method"].lower() for w in SPELL_WORDS)
            made = cast if spell else [r for r in made if not r.get("lunar")]
        if not made or not all(timed(r, player) or assumed_ticks(r) for r in made):
            return None
    rated_recipes = [(r["xp"] * 3600 / (action_seconds(r, player) if "seconds" not in r else r["seconds"]), r)
                     for r in made]
    rate, best = max(rated_recipes, key=lambda t: t[0])
    if not how:
        seconds = action_seconds(best, player)
        how = (f"{best['xp']:g} xp an action, {seconds:.2f} s an action with its share of a "
               f"{trip_note(best, player)}"
               + ("" if timed(best, player) else f"; ticks not on its page, {assumed_ticks(best):g} ASSUMED"))
    return rated(row, rate, output, [
        {"output_qty": r["output_qty"], "xp": r["xp"], "ticks": r.get("ticks"), "materials": r["materials"]}
        for _, r in rated_recipes], how, max(row["level_min"], min(r.get("level") or 1 for r in made)))


def rated(row: dict, rate: float, output: str, variants: list[dict], how: str, level_min: int | None = None) -> dict:
    """A guide's row with the planner's own rate in place of the guide's, which stays as `guide_rate` for the check."""
    from ..cost import typical_rate

    guide = None if row.get("hand") else typical_rate(row)  # a hand-written row has no guide figure behind it
    out = {**row, "xp_per_hour_low": rate, "xp_per_hour_high": None, "basis": "simulated", "source": "recipe timing",
           "activity": row["method"], "guide_rate": guide, "guide_ratio": rate / guide if guide else None,
           "level_min": row["level_min"] if level_min is None else level_min,
           "recipe": {"output": output, "variants": variants}, "assumptions": [how]}
    out.pop("figure", None)
    return out


def xp_bonus(player: PlayerState, skill: str) -> float:
    """The xp share a skill's outfit adds for this player (profile.outfit_bonus)."""
    from .profile import outfit_bonus

    return outfit_bonus(player, skill)[0]


def off_guide(row: dict, level: int | None = None) -> bool:
    """A row the planner rates itself whose figure does not agree with the guide's (GUIDE_AGREES): one to chase.
    `level`: the player's; past the levels the guide's figure was for, the two aren't expected to agree."""
    ratio = row.get("guide_ratio")
    if level is not None and (top := row.get("guide_level_max")) is not None and level > top:
        return False
    return ratio is not None and not GUIDE_AGREES[0] <= ratio <= GUIDE_AGREES[1]


def cooking_success(player: PlayerState, recipe: dict) -> float:
    level, req = player.level("Cooking"), recipe["level"]
    chart = (data().get("burn_charts") or {}).get(recipe["output"])
    if chart:  # the food page's success chart: (interp(low, high) + 1) / 256
        from . import interpolate_by_level
        return min(1.0, (interpolate_by_level(chart[0], chart[1], min(level, 99)) + 1) / 256)
    stop = recipe.get("noburn")
    if recipe.get("gauntlets") and profile.has(player, "Cooking gauntlets", "*cooking gauntlets*"):
        stop = recipe["gauntlets"]
    try:
        stop = int(stop)
    except (TypeError, ValueError):
        stop = None
    if stop is None:
        if not recipe.get("noburn"):
            return 1.0  # no burn data: the recipe doesn't burn (most non-food steps)
        return min(NEVER_CEILING, BURN_FLOOR + (NEVER_CEILING - BURN_FLOOR) * max(0, level - req) / NEVER_SPAN)
    if level >= stop:
        return 1.0
    return BURN_FLOOR + (1 - BURN_FLOOR) * max(0, level - req) / max(1, stop - req)


def effective(player: PlayerState, recipe: dict, for_xp: bool = True) -> dict:
    """The recipe as this player makes it: xp, output and materials per action after their boosts.
    `for_xp`: the output is made for the xp and can be traded back (Summoning pouches: boosts.pouch_swap);
    False when the output itself is wanted (the gatherer making an item)."""
    from ..boosts import pouch_swap, shrine_recipe

    r = shrine_recipe(player, recipe)
    if for_xp:
        r = pouch_swap(player, recipe, r)
    skill = r["skill"]
    if not skill:
        return r
    notes = [r["boost"]] if r.get("boost") else []
    xp_mult, out_mult = 1.0, 1.0
    p = profile.profile(player, skill)
    if p.xp_bonus:
        xp_mult += p.xp_bonus
        notes += p.notes
    from .. import fort

    fort_xp, fort_out, fort_mats, fort_burn, fort_notes = fort.recipe_perks(player, r)
    if fort_notes:
        xp_mult += fort_xp  # added to base experience, like an outfit
        out_mult *= fort_out
        if fort_out > 1:
            xp_mult *= fort_out  # the extra ammunition gives its full experience
        notes += fort_notes
    if skill == "Cooking":
        success = cooking_success(player, r)
        if success < 1 and fort_burn < 1:
            success = 1 - (1 - success) * fort_burn
        if success < 1:
            xp_mult *= success
            out_mult *= success
            notes.append(f"~{1 - success:.0%} burnt (assumed burn curve)")
    if skill == "Herblore" and ("potion" in r["output"].lower() or r["output"].endswith(("(3)", "(4)", "(6)"))):
        table = data().get("herblore") or {}
        for item, key in HERBLORE_EXTRA.items():
            if profile.has(player, item, f"{item}*") and key in table:
                out_mult *= 1 + table[key].get("p", 0)
                notes.append(f"{item} (+{table[key].get('p', 0):.0%} potions)")
    if skill == "Smithing" and r["output"].endswith(" burial set"):
        # A set pays 5% more than its pieces buried one by one (Burial armour page; the recipe's xp is the pieces').
        # Solemn Smith's further 5% from the Artisans' Workshop isn't read.
        xp_mult += (data().get("smithing") or {}).get("burial_set_xp", 0.05)
        notes.append("burial set +5%")
    if skill == "Crafting" and (r.get("facility") or "") == ADORNING:
        if bonus := next((b for lvl, b in ADORNED_XP if player.level("Crafting") >= lvl), 0):
            xp_mult += bonus
            notes.append(f"adorned set +{bonus:.0%}")
    if at_altar(r) and r["output"] == "Soul rune":
        r = {**r, "materials": [[m, SOUL_CHARGE["essence"] if "essence" in m.lower() else q] for m, q in r["materials"]],
             "xp": SOUL_CHARGE["xp"], "output_qty": SOUL_CHARGE["runes"]}
        notes.append("one charge: 4 essence, 10 xp charging + 220 binding (the 10 ASSUMED boosted like the 220)")
    if at_altar(r) and r["output"] not in NECROMANCY_RUNES and (bonus := savvy(player.level("Runecraft"))):
        xp_mult += bonus
        notes.append(f"Savvy runecrafting +{bonus:.0%}")
    if skill == "Runecraft" and r["output"] in RUNE_LEVELS and r["output_qty"] == 1:
        out_mult *= runes_per_essence(r["output"], player.level("Runecraft"))
    if skill == "Smithing" and r["output"].endswith(" bar") and not any(m.endswith(" bar") for m, _ in r["materials"]):
        from .smithing import double_bar_chance
        if double := double_bar_chance(player, r["output"]):
            out_mult *= 1 + double  # the extra bar gives no xp: xp stays per smelt
            notes.append(f"+{double:.1%} double bars")
    from .. import traits
    mats, ticks = traits.materials(player, r), traits.ticks(player, r)
    if fort_mats < 1:
        mats = [[m, q * fort_mats] for m, q in (mats if mats is not None else r["materials"])]
    if mats is not None or ticks is not None:
        notes.append("Dungeoneering scroll")
    if xp_mult == 1 and out_mult == 1 and not notes:
        return r
    return {**r, "xp": r["xp"] * xp_mult, "output_qty": r["output_qty"] * out_mult,
            **({"materials": mats} if mats is not None else {}), **({"ticks": ticks} if ticks is not None else {}),
            "boost": "; ".join(notes) if notes else r.get("boost")}
