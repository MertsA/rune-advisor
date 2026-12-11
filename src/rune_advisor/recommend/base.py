"""Shared types for recommendation tracks.

Every track turns a PlayerState into Candidates with a track-specific `value` (QP, RuneScore,
milestone points...) and a common `cost_hours`. Within a track we rank by value per hour;
across tracks we normalise so each track's best candidate scores 1.0 before weighting.
"""

from __future__ import annotations

import dataclasses
import json
import math
from functools import cache
from .. import datapkg
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..cost import COMBAT_SKILLS, CONSTITUTION_SHARE, CostModel, basis, row_skills, typical_rate
from ..drops import DropNote, kills_per_hour, notable_drops, player_needs
from ..drops import tables as drop_tables
from ..gear import best_style
from ..models import PlayerState
from ..boosts import STAFF_RUNES, best_urn, prayer_urn, urns
from ..mechanics.processing import doubts, effective

# Recipes a gathering band can turn to (Context._recipe_band_run): restoring at the workbench is fed by the band's
# own excavating, and token boxes by its floors, so the gathering, costed separately, is what limits them.
FED_BY_GATHERING = {"Archaeologist's workbench", "Daemonheim Rewards"}
from ..resources import LevelPlan, Resource, ResourcePool, for_window, plan_level, recurring
from ..sources.wiki import QuestInfo
from ..xp import level_at_xp, level_cap, xp_at
from .catalogue import MIN_RATE_SHARE, _recipe_seconds, _usable, bank_mix, catalogue, current, recipe_level
from .activities import Activities
from . import gathering
from .gathering import Gatherer
from .materials import MaterialRun, choose_run, material_run

@dataclass
class Banded:
    """Material runs over level bands (Context._banded_runs)."""
    hours: float = 0.0
    shortfall: dict[str, int] = field(default_factory=dict)
    used: dict[str, int] = field(default_factory=dict)
    covered: bool = True  # every band's materials are in stock
    any: bool = False  # at least one band has recipe data
    runs: list = field(default_factory=list)
    # Hours a consumable boost (a familiar, juju) took off bands that had no recipe method, against their plain
    # rate (Context._boosted_run): plans that keep the plain grind hours subtract it.
    boost_saving: float = 0.0
    # Hours a workbench recipe took off gathering bands (Context._recipe_band_run: restoring artefacts instead of
    # only excavating), against their plain rate: plans subtract it from their hours and grind.
    recipe_saving: float = 0.0

    @property
    def steps(self) -> list[str]:
        """Each band's run, with consecutive bands using the same method merged into one step."""
        merged: list = []
        for run in self.runs:
            last = merged[-1] if merged else None
            if last and last.method == run.method and last.output == run.output:
                last.actions += run.actions
                last.produced += run.produced
                totals = {n: (need, have) for n, need, have in last.needs}
                for n, need, have in run.needs:
                    pn, ph = totals.get(n, (0, 0))
                    totals[n] = (pn + need, ph + min(need, have))
                last.needs = [(n, need, have) for n, (need, have) in totals.items()]
                moved: dict[tuple[str, str], int] = {}
                for m, item, k in last.transfers + run.transfers:
                    moved[(m, item)] = moved.get((m, item), 0) + k
                last.transfers = [(m, item, k) for (m, item), k in moved.items()]
            else:
                merged.append(dataclasses.replace(run, needs=list(run.needs), transfers=list(run.transfers)))
        return [line for run in merged for line in run.describe()]


def p_ok(recipe: dict, player: PlayerState) -> bool:
    """A recipe the player can do now: its level and the catalogue's other requirements."""
    return player.level(recipe["skill"]) >= recipe["level"] and _usable(recipe, player)


# High Level Alchemy on drops (ironman coins): worth a cast from this value; 3 s per cast, 65 Magic xp.
# Skills whose xp from making a combat potion counts at its standing value (Context.standing_xp_value): the making
# itself. The chain's other xp (herbs farmed, monsters killed for secondaries) only counts in joint plans.
POTION_XP_SKILLS = frozenset({"Herblore"})
MIN_ALCH_GP = 1_000
HIGH_ALCH_SECONDS = 3.0
HIGH_ALCH_XP = 65


@cache
def alch_values() -> dict[str, int]:
    path = datapkg.path("alch_values.json")
    return json.loads(path.read_text())["values"] if path.is_file() else {}


def drop_coins_per_kill(source: str, exclude: set[str] = frozenset()) -> tuple[float, float]:
    """(gp, alch casts) per kill of `source`: coin drops plus the high-alch value of drops worth MIN_ALCH_GP or
    more, leaving out `exclude` (items wanted for something else: other plans' needs, log uniques)."""
    values = alch_values()
    gp = casts = 0.0
    for item, chance, qty, _ in drop_tables()["sources"].get(source, []):
        if not isinstance(chance, (int, float)) or item in exclude:
            continue
        n = chance * (qty or 1)
        if item == "Coins":
            gp += n
        elif values.get(item, 0) >= MIN_ALCH_GP:
            gp, casts = gp + n * values[item], casts + chance
    return gp, casts


# A side option (a method whose drops feed another goal) is suggested if it's at least this fast.
SIDE_OPTION_SHARE = 0.75
# Added to every cost so near-free goals don't get infinite scores.
OVERHEAD_HOURS = 0.25
# Context._recipe_rest: the cheapest recipes per unit at each level that are tried against the whole plan, and how many
# passes over the stretches are made.
RECIPE_CHOICE_ALTERNATIVES = 3
RECIPE_CHOICE_PASSES = 3


@dataclass
class Candidate:
    track: str
    title: str
    value: float
    cost_hours: float
    unit: str = ""
    details: list[str] = field(default_factory=list)
    # Nothing is truly unavailable: cost always includes the unlock chain. This flags that the
    # chain has requirements we don't model yet, so the hours are a lower bound.
    uncertain: bool = False
    # For the guide (recommend/guide.py): a one-line reason, the first unmet requirement of each part,
    # why the hours may be off, the skills it trains (mood tags) and how many of its hours are guesses.
    why: str = ""
    needs: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    skills: set[str] = field(default_factory=set)
    guessed_hours: float = 0.0
    # Hours actually spent playing. `cost_hours` is net of the xp the goal earns (lamps, quest rewards:
    # Plan.net_hours), which is right for ranking but not for filling a session: the lamp comes after.
    play_hours: float | None = None
    calendar_hours: float = 0.0  # real time it waits on beside the play (Plan.calendar_hours)
    # What ranks it where `value` (what is shown) would mislead: a damage gain of +27,000% over no weapon at all
    # is not ten times a gain of +2,700%, so gear ranks by the share of kill time saved (gain / (1 + gain)).
    score: float | None = None

    @property
    def efficiency(self) -> float:
        return (self.value if self.score is None else self.score) / (self.cost_hours + OVERHEAD_HOURS)



def _may_consume(method: dict, skill: str) -> bool:
    """Whether a recipe-less method may use up something an ironman must gather. Our own sims and measured rows say
    what they consume (a recipe, `consumes`, bought supplies), so only those that do; a guide row doesn't say, so
    a skill with recipes in the catalogue may. (Until 2026-12-10 every such skill was flagged, floors, assignments
    and excavation included: most of a roadmap read as rough.)"""
    if method.get("recipe"):
        return False
    if method.get("bought_supplies") or method.get("consumes"):
        return True
    return method.get("basis") not in ("simulated", "measured") and any(r["skill"] == skill for r in catalogue())

@dataclass
class Context:
    player: PlayerState
    cost: CostModel
    # Looks up wiki quest data by title; None disables requirement-aware quest costing.
    quest_info: Callable[[str], QuestInfo | None] | None = None
    # Lamps, penguin points, D&Ds... spent before grinding when they're cheaper.
    resources: ResourcePool | None = None
    # Wiki requirement tree by achievement name (see wiki.fetch_achievement_requirements), used
    # when the game only exposes a done/not-done flag for an achievement.
    achievement_reqs: dict[str, dict] | None = None
    # Names of members-only achievements (wiki), excluded when planning for free-to-play.
    members_only_achievements: set[str] = field(default_factory=set)
    # Farming patch assumptions from rune_advisor.toml ([farming."Herb patch"] ...), see gathering.PATCHES.
    farming: dict[str, dict] = field(default_factory=dict)
    # Usefulness weights per skill from rune_advisor.toml ([skill_weights]; 1.0 when unset): the free_xp track
    # multiplies the hours a lamp saves in a skill by them when choosing where it goes.
    skill_weights: dict[str, float] = field(default_factory=dict)
    # The player's targets (rune_advisor.toml `[players.X] targets`): what roadmap and the guide's "target" tag use.
    targets: list[str] = field(default_factory=list)
    # rune_advisor.toml's bonus_xp_skill: the skill bonus xp that must be placed now goes to (free_xp).
    bonus_xp_skill: str | None = None
    # Hours per xp that other goals' own plans take (set by joint plans/roadmaps): a method's side xp
    # in these skills counts against its cost at that rate (side_value_per_xp).
    wanted: dict[str, float] = field(default_factory=dict)
    side_options: bool = True
    # Managing Miscellania's bookings shared by plans made in sequence (joint plans): each kept plan's gathering adds
    # its subject-days, so a later goal can't book the same subjects. None: every plan has the kingdom to itself.
    kingdom: object | None = None
    # The base camp's bookings and store (basecamp.ledger) shared by plans made in sequence the same way: worker-days
    # on each resource, the spare store and compacted resources stations dropped. None: every plan has the camp alone.
    base_camp: object | None = None
    # Play hours earlier goals of a sequence took (joint plans): passive supplies kept bringing things in meanwhile.
    play_elapsed: float = 0.0
    # Days of the other goals' play a Farming goal's herb runs go on alongside (joint._seeds_for_farming): the patches
    # grow whatever is being trained, so their window is the plan's own days plus these.
    herb_days: float = 0.0
    # Builds the cost model for another version of the player (a what-if with a scroll read: tracks/scrolls.py), whose
    # simulated rows (Archaeology's restoring loop, forging) depend on it. None: the cost model is reused.
    build_cost: Callable | None = field(default=None, repr=False)
    # GE prices (prices.Prices) for a normal account's bought supplies: their gp counts as time at
    # gathering.COINS_PER_HOUR. None (tests, offline, ironmen) leaves bought supplies uncosted.
    prices: object | None = None
    unique_value_hours: float = 0.0  # rune_advisor.toml unique_value_hours: what a missing log unique is worth
    unlock_value_hours: float = 2.0  # rune_advisor.toml: what an unlock is worth for itself when it competes with xp
    # [unlock_values] in rune_advisor.toml: hours for one unlock by its key (unlocks.py), replacing weight x the above.
    unlock_values: dict[str, float] = field(default_factory=dict)
    _advance_time: object | None = field(default=None, repr=False)  # advance_time.allocation, worked out once
    # Recipes whose own rate a plan may lean on, for its flags (processing.doubts): {(skill, method label): (recipe,
    # xp an hour, the skill's rate)} from _recipe_methods, and the bank mix's of the plan being built, by skill.
    _recipe_doubts: dict = field(default_factory=dict, repr=False)
    _mix_doubts: dict = field(default_factory=dict, repr=False)
    prefer_exquisite_urns: bool = False  # rune_advisor.toml: exquisite urns whenever they can be made, cost aside
    _urn_options: dict = field(default_factory=dict, repr=False)
    _urn_xp: dict = field(default_factory=dict, repr=False)
    urns: bool = True  # carry urns on the skills that have them (boosts.best_urn)
    _needs: dict[str, str] | None = field(default=None, repr=False)
    _finding_needs: bool = field(default=False, repr=False)
    _gatherer: Gatherer | None = field(default=None, repr=False)

    # Wiki achievement descriptions by name ("Cleanse the Gate of Elidinis. (X/5)"), for tally costs.
    achievement_descriptions: dict[str, str] = field(default_factory=dict)
    _combat_style: tuple[str, float] | None = field(default=None, repr=False)
    _category_priors: dict[str, tuple[float, int]] | None = field(default=None, repr=False)
    # Progress within the step being run (views.Steps): slow loops call report(i, n) as they go.
    _report: Callable[[int, int], None] | None = field(default=None, repr=False)
    _activities: Activities | None = field(default=None, repr=False)

    @property
    def activities(self) -> Activities:
        if self._activities is None:
            self._activities = Activities(self)
        return self._activities

    @property
    def combat_style(self) -> tuple[str, float]:
        """(skill, xp/h) of the player's best combat style with their own gear, for monsters the
        training guides don't cover."""
        if self._combat_style is None:
            _style, skill, rate = best_style(self.player, self.cost.baseline_rate)
            self._combat_style = (skill, rate)
        return self._combat_style

    def side_value_per_xp(self, skill: str) -> float:
        """Hours one xp in `skill` saves: what that goal's own plan spends per xp (0 if no goal wants it)."""
        return self.wanted.get(skill, 0.0)

    def standing_xp_value(self, skill: str) -> float:
        """Hours one xp in `skill` saves the player whatever is being planned: their own plan from here to the last
        level an open goal needs (plans.goal_levels), supplies and all and with no lamps spent, per xp of it, x the
        skill's weight; 0 with nothing left to unlock. The average over the whole way, not the next level's: xp
        gained on the side shortens the plan at its far end, where the bank's stock is long gone. Herblore xp from
        potions made for a fight is worth this (the user, 2026-12-04: Herblore is an ironman's long-term
        bottleneck, so the potions are "worth it" even where the fight alone wouldn't pay for them). 0 while a
        skill's value is being worked out, so its plan can't lean on itself."""
        from ..xp import level_cap, xp_at
        from .plans import goal_levels, planning_state
        from .tracks.free_xp import training_hours

        state = planning_state(self)
        known = self.__dict__.get("_standing")
        if known is None or known[0] != state or state is None:
            known = self.__dict__["_standing"] = (state, {}, set())
        _, values, busy = known
        if skill in values:
            return values[skill]
        if busy:
            return 0.0
        busy.add(skill)
        try:
            goals = goal_levels(self)
            room = 0.0
            if skill in goals:
                cap = min(level_cap(skill, self.player.members), goals[skill])
                room = max(0.0, xp_at(skill, cap) - self.player.xp(skill))
            values[skill] = (training_hours(self, skill, room, goals) / room * self.skill_weights.get(skill, 1.0)
                             if room > 0 else 0.0)
        finally:
            busy.discard(skill)
        return values[skill]

    @property
    def gatherer(self) -> Gatherer:
        if self._gatherer is None:
            self._gatherer = Gatherer(self)
        return self._gatherer

    def needs(self) -> dict[str, str]:
        """Items worth getting as drops (other goals' shortfalls, Summoning charms), from plans to 99."""
        if self._needs is None:
            self._finding_needs = True  # plans made while finding needs don't look for side options
            p = self.player
            try:
                plans = {s: self.level_plan(s, min(99, level_cap(s, p.members))) for s in p.skills
                         if s != "Hitpoints" and p.level(s) < min(99, level_cap(s, p.members))}
            finally:
                self._finding_needs = False
            self._needs = player_needs(plans, p)
        return self._needs

    def method_drops(self, skill: str, level: int) -> list[tuple[dict, float, list[DropNote]]]:
        """Available wiki methods at a level, fastest first, with the drops that matter to this player."""
        needs = self.needs()
        return [(m, typical_rate(m), notable_drops(m, skill, typical_rate(m), self.player, needs))
                for m in self.cost.available_methods(skill, level)]

    def side_option(self, skill: str, level: int) -> str | None:
        """For an ironman: a method nearly as fast as the best one whose drops feed another goal."""
        if not self.player.ironman or self._finding_needs or not self.side_options:
            return None
        options = self.method_drops(skill, level)
        if not options:
            return None
        best_rate = options[0][1]
        for m, rate, drops in options:
            useful = [d for d in drops if d.kind in ("need", "charm")] or [d for d in drops if d.worth_chasing]
            if useful and rate >= SIDE_OPTION_SHARE * best_rate:
                pct = "" if rate >= best_rate else f", {1 - rate / best_rate:.0%} slower"
                return (f"side option: {m['method']} (~{rate:,.0f} xp/h{pct}) also drops "
                        + "; ".join(d.describe() for d in useful[:3]))
        return None

    def report(self, done: int, total: int) -> None:
        """How far a slow loop is (views.Steps turns it into the progress bar); nothing when no one is watching."""
        if self._report is not None and total:
            self._report(done, total)

    def level_plan(self, skill: str, target_level: int) -> LevelPlan:
        p = self.player
        target_xp = xp_at(skill, target_level)
        if skill == "Hitpoints" and skill not in self.cost.overridden:
            return self._constitution_plan(target_xp)
        urn = self._urn(skill, target_xp - p.xp(skill)) if self.urns else None
        plan = self._plan_with_station(skill, target_xp, urn)
        if skill == "Farming":
            plan = self._settle_plant_power(skill, target_xp, urn, plan)
        urn_items = dict(plan.items_used)  # urn runes; _apply_materials replaces items_used
        if plan.urn_xp and urn and urn.prereq:
            plan.steps.append(urn.prereq)
        if self.urns and plan.grind_hours and not (urn and urn.prereq) and (note := self._exquisite_note(skill)):
            plan.steps.append(note)
        self._apply_materials(plan, skill, target_xp)
        for k, v in urn_items.items():
            plan.items_used[k] = max(plan.items_used.get(k, 0), v) if k in plan.items_used else v
        # Methods that also train other skills (a [[methods]] entry's side_xp) give that xp along the way.
        methods = self.cost.available_methods(skill, p.level(skill))
        if methods and methods[0].get("side_xp") and plan.grind_hours:
            for s, v in methods[0]["side_xp"].items():
                plan.byproduct_xp[s] = plan.byproduct_xp.get(s, 0) + v * plan.grind_hours
            plan.steps.append(f"{methods[0]['method']} also gives " + ", ".join(
                f"~{v * plan.grind_hours:,.0f} {s} xp" for s, v in methods[0]["side_xp"].items()))
        # Prayer urns fill with the ashes of the method's kills (demons): Prayer xp on the side.
        top = self._top_method(skill)
        if top and plan.grind_hours and self.urns and (pu := prayer_urn(p, top, skill, typical_rate(top))):
            n = pu.urns_per_hour * plan.grind_hours
            xp = pu.prayer_xp_per_hour * plan.grind_hours
            plan.byproduct_xp["Prayer"] = plan.byproduct_xp.get("Prayer", 0) + xp
            plan.hours += n * pu.hours_each
            if pu.rune:
                plan.items_used[pu.rune] = plan.items_used.get(pu.rune, 0) + math.ceil(n)
            plan.steps.append(f"carry {math.ceil(n):,} {pu.name}s: +{xp:,.0f} Prayer xp from the kills' ashes")
        if plan.hours and (side := self.side_option(skill, p.level(skill))):
            plan.steps.append(side)
        if plan.grind_hours:
            self._flag_rates(plan, skill, p.level(skill), target_level)
        return plan

    def over_guide_rows(self, skill: str, level: int, target_level: int) -> list[dict]:
        """Rows that set `skill`'s rate somewhere from `level` to `target_level` and are rated past the guide's kill
        rate (combat.OVER_GUIDE_FLAG; the sim isn't held to the guide, so these are the figures to check)."""
        cost = self.cost
        starts = {level, *(lv for (s, lv) in cost.methods if s == skill and level < lv < target_level)}
        names = {cost.method(skill, lv) for lv in starts}
        return [r for r in cost.wiki_rows.get(skill, []) if r.get("over_guide") and r["method"] in names]

    def guide_bands(self, skill: str, level: int, target_level: int) -> list[tuple[int, str]]:
        """(level, what sets the rate) for each stretch of `skill` from `level` to `target_level` whose rate is a
        guide's quoted figure: nothing of the planner's own stands behind it (guide_check.py; the user, 2026-12-05:
        the guide is a check on the planner, never a source)."""
        cost = self.cost
        keys = sorted(lv for (s, lv) in cost.methods if s == skill)
        first = max((lv for lv in keys if lv <= level), default=None)
        return [(max(lv, level), cost.methods[skill, lv]) for lv in keys
                if (lv == first or level < lv < target_level) and cost.band_basis.get((skill, lv)) == "quoted"]

    def _flag_rates(self, plan: LevelPlan, skill: str, level: int, target_level: int) -> None:
        """Say in the plan which of its rates are flagged: its bands' methods, and the consumable twins its steps name."""
        for lv, what in self.guide_bands(skill, level, target_level):
            note = (f"GUIDE'S figure, not the planner's own: {skill} from {lv} at ~{self.cost.rate(skill, lv):,.0f} "
                    f"xp/h ({what}); unchecked")
            plan.flags.append(note)
        # A step on a method with nothing of the planner's own behind it (a supply-free guide method the plan chose
        # over the band's: Eggsperimentation at the guide's 600,000).
        said = " ".join(plan.flags)
        for r in self.cost.wiki_rows.get(skill, []):
            if basis(r) == "quoted" and r["method"] not in said and any(st.startswith(r["method"]) for st in plan.steps):
                plan.flags.append(f"GUIDE'S figure, not the planner's own: {r['method']} at ~{typical_rate(r):,.0f} xp/h; "
                                  f"unchecked")
        # Recipes the plan leans on whose own rate is one to check (assumed ticks, far past the skill's rate).
        leaned = list(self._mix_doubts.pop(skill, []))
        leaned += [v for (s, label), v in self._recipe_doubts.items()
                   if s == skill and any(st.startswith(label + ":") for st in plan.steps)]
        plan.flags += doubts(leaned, self.player)
        from ..mechanics.processing import off_guide

        # A rate of the planner's own that the guide disagrees with: one of the two is wrong.
        names = {self.cost.method(skill, lv) for lv in
                 {level, *(lv for (s, lv) in self.cost.methods if s == skill and level < lv < target_level)}}
        for r in self.cost.wiki_rows.get(skill, []):
            if r["method"] in names and off_guide(r, level):
                plan.flags.append(f"DISAGREES with the guide: {r['method']}: the planner's ~{typical_rate(r):,.0f} xp/h "
                                  f"is x{r['guide_ratio']:.2f} the guide's {r['guide_rate']:,.0f} "
                                  f"({'; '.join(r.get('assumptions') or [])})")
        rows = {r.get("base_method") or r["method"]: r for r in self.over_guide_rows(skill, level, target_level)}
        for twin in self.cost.boosted.get(skill, []):
            if twin.get("over_guide") and any(st.startswith(twin["method"]) or f": {twin['method']} " in st
                                              for st in plan.steps):
                rows[twin.get("base_method") or twin["method"]] = twin
        for r in rows.values():
            said = next((a for a in r.get("assumptions") or [] if a.startswith("ASSUMED rate: ")), None)
            note = f"ASSUMED rate: {r['method']}: " + (
                said.removeprefix("ASSUMED rate: ") if said else
                f"x{r['over_guide']:.2f} the guide's kills an hour (the sim's figure, unchecked)")
            plan.steps.append(note)
            plan.flags.append(note)

    STATION_PASSES = 8  # bisection steps for a station's window

    def _plan_with_station(self, skill: str, target_xp: float, urn) -> LevelPlan:
        """plan_level, with the skill's Dream of Iaia station (basecamp.py) sized to the plan: its stored xp, the base
        camp's spare store and what the camp's workers can gather on the station's resource over the plan's window (all
        of them moved to it if need be: a workforce booking, workforce.py), plus Advance Time days. A few passes: the
        plan's length depends on the station's xp. A kept plan's bookings and the compacted resources its station
        actions drop go to Context.base_camp, so later goals of a joint plan see them."""
        from .. import basecamp

        p = self.player
        per_day = gathering.PLAY_HOURS_PER_DAY
        start = self.play_elapsed / per_day

        def run(pool, window: float | None = None):
            """plan_level; recurring resources (herb patches, D&Ds) sized to the days from this plan's start to
            `window` (days played since the joint plan began), or left at their stock without one."""
            if window is not None and recurring(pool):
                days = max(0.0, window - start)
                if self.herb_days:
                    from .. import herb_runs
                    herbs = [r for r in pool.resources if r.name.startswith(herb_runs.PREFIX)]
                    rest = [r for r in pool.resources if not r.name.startswith(herb_runs.PREFIX)]
                    pool = ResourcePool(for_window(ResourcePool(rest), days).resources
                                        + for_window(ResourcePool(herbs), days + self.herb_days).resources)
                else:
                    pool = for_window(pool, days)
            return plan_level(self.cost, pool, skill, p.xp(skill), p.level(skill), target_xp,
                              p.bonus_xp.get(skill, 0), use_bonus=p.members, urn=urn)

        def settle(attempt):
            """The window must be the plan's own play (earlier goals' included): more xp coming in over a longer
            window shortens the plan, so (play / play-a-day) - window falls as the window grows and has one root.
            Bisect for it, keeping the low end (a window the plan's play covers). Play here is plan_level's (training
            and resources): gathering a plan's materials comes after (_apply_materials) and isn't in it, so the
            window is on the short side (conservative: a re-plan per bisection step would cost a whole level plan)."""
            lo = start
            plan, extra = attempt(lo)
            hi = (self.play_elapsed + plan.hours) / per_day
            for _ in range(self.STATION_PASSES):
                if hi - lo < 0.05:
                    break
                mid = (lo + hi) / 2
                trial, trial_extra = attempt(mid)
                if (self.play_elapsed + trial.hours) / per_day >= mid:
                    lo, plan, extra = mid, trial, trial_extra
                else:
                    hi = mid
            return plan, extra

        iaia = basecamp.data()["dream_of_iaia"]
        resource = iaia["stations"].get(skill)
        if (self.resources is None or resource is None or not basecamp.known(p)
                or not basecamp.station_built(p, skill)):
            if not recurring(self.resources):
                return run(self.resources)
            plan, _ = settle(lambda window: (run(self.resources, window), None))
            return self._recurring_notes(plan)
        name = f"Dream of Iaia {skill} station"
        stored = basecamp._var(p, basecamp.STATION_XP_VAR.format(skill.upper())) or 0
        camp = (self.base_camp or basecamp.ledger(p, self)).copy()
        per_action, per_xp = iaia["xp_per_action"], iaia["resources_per_xp"]
        others = [r for r in self.resources.resources if r.name != name]
        template = next((r for r in self.resources.resources if r.name == name), None) or Resource(
            name=name, source="Dream of Iaia", xp_fixed=per_action, skills={skill},
            hours_per_unit=basecamp.seconds_per_action() / 3600, verified=True, trained=True)
        stock = camp.stock.get(resource, 0.0)

        def attempt(window: float):
            """The plan when the workers gather over `window` days played (plus Advance Time days)."""
            days = window + basecamp.advance_days(self, window)
            gatherable = camp.capacity(resource, resource, basecamp.GATHER, days=days)
            xp = stored + (stock + gatherable) / per_xp
            station = dataclasses.replace(
                template, units=int(xp // per_action),
                source=f"Dream of Iaia ({stored:,} xp stored, {stock / per_xp:,.0f} from the base camp's spare "
                       f"{basecamp.NAMES[resource]}, up to {gatherable / per_xp:,.0f} more from its workers over "
                       f"~{days:.1f} days)")
            return run(ResourcePool(others + [station]), window), days

        plan, days = settle(attempt)
        self._recurring_notes(plan)
        actions = plan.resources_used.get(name, 0)
        if actions:
            need = max(0.0, actions * per_action - stored) * per_xp
            from_stock = camp.take_stock(resource, need)
            _, gathered, worker_days = camp.take(resource, need - from_stock, resource, basecamp.GATHER, days=days)
            moves = []
            if from_stock:
                moves.append(f"{from_stock:,.0f} {basecamp.NAMES[resource]} from the store")
            if worker_days:
                crew = basecamp.workers(p).get(resource, 0)
                moves.append(f"{gathered:,.0f} gathered: ~{worker_days:,.0f} worker-days on {basecamp.NAMES[resource]} "
                             f"(~{worker_days / max(days, 1e-9):.0f} workers over ~{days:.1f} days; {crew} on it now)")
            if moves:
                plan.steps.append("stock the station: " + "; ".join(moves))
            gained, lines = basecamp.station_drops(p, skill, actions)
            for r, n in gained.items():
                camp.add_stock(r, n)
            plan.steps.append(f"the station's {actions:,} actions also drop: " + "; ".join(lines))
            if self.base_camp is not None:
                self.base_camp.adopt(camp)
        return plan

    def _recurring_notes(self, plan: LevelPlan) -> LevelPlan:
        """What a plan's recurring resources bring besides the xp: the Plant Power tiers its herb patches buy, and
        their Crux Eqal favour (a joint plan banks what is left for later goals: joint._bank_favour)."""
        from .. import garden_of_kharid as gk
        from .. import herb_runs

        used = plan.resources_used
        tiers = herb_runs.tiers_bought(self.player, used)
        spent = sum(gk.PLANT_POWER[t - 1][0] for t in tiers)
        if tiers:
            plan.steps.append("buy " + ", ".join(
                f"Plant Power tier {t} ({gk.PLANT_POWER[t - 1][0]:,} favour, Farming {gk.PLANT_POWER[t - 1][1]})"
                for t in tiers) + " from Sydekix with the runs' favour as it comes in: the later patches take "
                + " / ".join(str(gk.SEEDS[t]) for t in tiers) + " seeds")
        favour = herb_runs.favour(self.player, used)
        if favour:
            plan.steps.append(f"the herb patches earn ~{favour:,.0f} Crux Eqal favour"
                              + (f", {spent:,} of it spent on Plant Power" if spent else "")
                              + " (Garden of Kharid)")
        return plan

    def _settle_plant_power(self, skill: str, target_xp: float, urn, plan: LevelPlan) -> LevelPlan:
        """A Farming plan with herb patches: also planned climbing Plant Power to each tier above the one owned
        (herb_runs.tranches: the patches below the top tier planted for their favour, forced), keeping the plan
        with the fewest hours whose patches pay for the tiers they use (herb_runs.tier_reached)."""
        from .. import garden_of_kharid as gk
        from .. import herb_runs

        if self.resources is None or not any(r.name.startswith(herb_runs.PREFIX) for r in self.resources.resources):
            return plan
        p = self.player
        pool, best = self.resources, plan
        others = [r for r in pool.resources if not r.name.startswith(herb_runs.PREFIX)]
        for top in range(gk.tier(p) + 1, len(gk.PLANT_POWER) + 1):
            herbs = herb_runs.resources(p, max_tier=top, grind=self.cost.rate(skill, p.level(skill)))
            if not any(r.forced for r in herbs):
                continue   # not enough seeds to climb to it
            self.resources = ResourcePool(others + herbs)
            try:
                trial = self._plan_with_station(skill, target_xp, urn)
            finally:
                self.resources = pool
            used = trial.resources_used
            if herb_runs.tier_reached(p, used) >= max(herb_runs.tiers_bought(p, used), default=0) \
                    and trial.hours < best.hours:
                best = trial
        return best

    def _top_method(self, skill: str) -> dict | None:
        """The fastest method at the player's level, with its monsters named: guide rows don't always link
        them, so the method's name does ("Abyssal demons (lords)" -> Abyssal demon, not its variants)."""
        methods = self.cost.available_methods(skill, self.player.level(skill))
        top = methods[0] if methods else None
        if top and not top.get("drop_sources"):
            named = sorted(self.activities.named_sources(top["method"], need_verb=False))
            top = {**top, "drop_sources": [n for n in named if " (" not in n] or named}
        return top

    def supply_bound(self, row: dict, xp_per_hour: float) -> tuple[float, str] | None:
        """The row's xp an hour once gathering what it uses up is counted (an ironman's view of a quoted rate that
        assumes free supplies; ironman-gap-map 1.16): xp/h / (1 + gathering hours an hour of the method). Inputs from
        the recipe's first variant with xp (per action) or `consumes` (per hour), each at the gatherer's net cost.
        None when the row uses nothing up; an input with no source is named and left out."""
        per_hour: dict[str, float] = {}
        variants = [v for v in (row.get("recipe") or {}).get("variants") or [] if v.get("xp")]
        if variants:
            actions = xp_per_hour / variants[0]["xp"]
            for name, qty in variants[0]["materials"]:
                per_hour[name] = per_hour.get(name, 0.0) + qty * actions
        for name, n in (row.get("consumes") or {}).items():
            per_hour[name] = per_hour.get(name, 0.0) + n
        if not per_hour or xp_per_hour <= 0:
            return None
        hours, missing = 0.0, []
        for name, n in per_hour.items():
            src = self.gatherer.complete_source(name)
            if src is None:
                missing.append(name)
            else:
                hours += n * self.gatherer.net_cost(src)
        note = f"{hours:.2f}h gathering an hour of it" + (f"; no source for {', '.join(missing)}" if missing else "")
        return xp_per_hour / (1 + hours), note

    def alch_income(self, skill: str, hours: float) -> tuple[float, int]:
        """(gp, casts) from High Level Alchemy on what `hours` of the skill's top method drops (kills only):
        items worth at least MIN_ALCH_GP each that no plan needs, plus coin drops (no cast)."""
        top = self._top_method(skill)
        kph = kills_per_hour(top, skill, typical_rate(top)) if top and hours > 0 else None
        if not kph:
            return 0.0, 0
        needs = self.needs() if not self._finding_needs else {}
        best = max((drop_coins_per_kill(src, set(needs)) for src in top.get("drop_sources") or []), default=(0.0, 0.0))
        return best[0] * kph * hours, int(best[1] * kph * hours)

    def seed_drops(self, skill: str, hours: float) -> dict[str, float]:
        """Herb seeds `hours` of the skill's training drops: Slayer's from the planned streak's assignments
        (slayer.kills), any other skill's from its top method's kills (as alch_income). Herb runs on them
        are the Farming goal's (joint plans, herb_runs)."""
        from .. import herb_runs
        from ..mechanics import slayer

        if hours <= 0:
            return {}
        top = self._top_method(skill)
        if top is None:
            return {}
        if top.get("activity") == slayer.ACTIVITY:
            kills = slayer.kills(self.player, hours)
        else:
            kph = kills_per_hour(top, skill, typical_rate(top))
            sources = top.get("drop_sources") or []
            if not kph or not sources:
                return {}
            kills = {sources[0]: kph * hours}
        return herb_runs.seeds_from_kills(kills)

    def _exquisite_note(self, skill: str) -> str | None:
        """When the player's Crafting is short of the skill's exquisite urn: what reaching it would pay."""
        p = self.player
        rows = [u for u in urns() if u["exquisite"] and (u["skill"] == skill or u["skill"] == "Runecrafting"
                                                          and skill == "Runecraft") and u["crafting"] > p.level("Crafting")]
        if not rows or not p.members:
            return None
        u = min(rows, key=lambda u: u["crafting"])
        regular = best_urn(p, skill, p.level(skill))
        now = f"{regular.share:.0%} from {regular.name}s" if regular else "no urn"
        return (f"at {u['crafting']} Crafting (have {p.level('Crafting')}) {u['name']}s would pay "
                f"{u['payout_xp'] / u['fill_xp']:.0%} of trained xp (now {now})")

    def _urn(self, skill: str, trained_xp: float = 0.0):
        """The urn worth carrying: the best regular one, or an exquisite one when its extra payout beats the
        time gathering its porcelain clay and gem takes (both per trained xp, at the skill's rate). Below the
        exquisite urn's Crafting level, the Crafting training it needs is spread over the urns this grind
        uses (`trained_xp`) and the urn says so (`prereq`)."""
        p = self.player
        regular = best_urn(p, skill, p.level(skill))
        if not p.ironman or not p.members:
            return regular or best_urn(p, skill, p.level(skill), exquisite=True)
        if regular is not None:
            regular.material_xp = self._urn_material_xp(regular.name)
        option = self._exquisite_option(skill)
        if option is None:
            return regular
        fancy, each, prereq_hours, prereq, boost_each, boost_text = option
        fancy = dataclasses.replace(fancy, hours_each=each, material_xp=self._urn_material_xp(fancy.name))
        if prereq_hours:
            n = fancy.count(trained_xp / (1 + fancy.share))
            if not n:
                return regular
            if boost_each is not None and boost_each * n < prereq_hours:
                # Boosting Crafting while making the urns beats training to their level.
                fancy.hours_each += boost_each
                fancy.prereq = f"{boost_text} for the {n:,} {fancy.name}s, instead of training (~{prereq_hours:.1f}h)"
            else:
                fancy.hours_each += prereq_hours / n
                fancy.prereq = prereq
        if self.prefer_exquisite_urns:
            return fancy  # the player's choice: exquisite urns, getting their Crafting level first if needed
        rate = max(1.0, self.cost.rate(skill, p.level(skill)))

        def worth(u):
            """Extra xp per trained xp, less the making time (as xp at the skill's rate), plus what the inputs'
            xp is worth: this skill's counts as trained xp, other skills' at what the goals wanting them spend."""
            own = u.material_xp.get(skill, 0.0) * (1 + u.share)
            side = sum(v * self.side_value_per_xp(s) * rate for s, v in u.material_xp.items() if s != skill)
            return u.share - (u.hours_each * rate - own - side) / u.fill_xp

        return max((u for u in (regular, fancy) if u), key=worth)

    def _exquisite_option(self, skill: str):
        """(urn, hours to make one, Crafting hours it needs first, step text) for the skill's exquisite urn, cached
        per skill and levels (level plans run thousands of times)."""
        p = self.player
        key = (skill, p.level(skill), p.level("Crafting"))
        if key in self._urn_options:
            return self._urn_options[key]
        option = None
        ctx, prereq_hours, prereq, boost_each, boost_text = self, 0.0, None, None, None
        fancy = best_urn(p, skill, p.level(skill), exquisite=True)
        if fancy is None and "Crafting" in p.skills:
            rows = [u for u in urns() if u["exquisite"] and u["crafting"] > p.level("Crafting") and
                    (u["skill"] == skill or u["skill"] == "Runecrafting" and skill == "Runecraft")]
            if rows:
                need = min(u["crafting"] for u in rows)
                self._urn_options[key] = None  # guards the Crafting plan below against re-entry
                prereq_hours = self.level_plan("Crafting", need).hours
                raised = dataclasses.replace(p, skills={**p.skills, "Crafting": dataclasses.replace(
                    p.skills["Crafting"], level=need, xp=max(p.xp("Crafting"), xp_at("Crafting", need)))})
                ctx = dataclasses.replace(self, player=raised, _gatherer=None, _needs={}, _activities=None,
                                          _urn_options={}, _urn_xp={})
                fancy = best_urn(raised, skill, p.level(skill), exquisite=True)
                prereq = f"get {need} Crafting first for {fancy.name}s (~{prereq_hours:.1f}h, counted in the urns)" \
                    if fancy else None
                if fancy is not None:
                    boost_each, boost_text = self._urn_boost(fancy.name, need)
        if fancy is not None:
            each = next((h for n in (f"{fancy.name} (empty)", f"{fancy.name} (no rune)")
                         if (h := ctx._urn_chain_hours(n, fancy.name)) is not None), None)
            if each is not None:
                option = (fancy, each, prereq_hours, prereq, boost_each, boost_text)
        self._urn_options[key] = option
        return option

    def _urn_boost(self, name: str, need: int, batch: int = 100) -> tuple[float | None, str | None]:
        """(hours per urn, step text) for boosting Crafting to `need` while making `name`s, when the wiki marks
        their Crafting steps boostable and a boost reaches it (level_boosts). Costed over `batch` urns, since a
        dose covers many."""
        from ..level_boosts import plan_boost

        steps = [r for stage in ("(unfired)", "(no gem)", "(no rune)") for r in catalogue()
                 if r["output"] == f"{name} {stage}" and r["skill"] == "Crafting" and r["level"] >= need]
        if not steps or not all("Crafting" in r.get("boostable", []) for r in steps):
            return None, None
        seconds = sum(min(_recipe_seconds(r, self.player) for r in steps if r["output"] == out)
                      for out in {r["output"] for r in steps})
        boost = plan_boost(self.gatherer, "Crafting", need, batch * seconds / 3600)
        if boost is None:
            return None, None
        if boost.doses:
            how = f"{boost.boost} (~1 dose per {batch / boost.doses:,.0f} urns)"
        else:
            how = f"the banner (~{batch * 24 / boost.calendar_hours:,.0f} urns per daily session)"
        return boost.hours / batch, f"boost Crafting to {boost.level} with {how}"

    def _urn_material_xp(self, name: str) -> dict[str, float]:
        """Xp per urn from getting its inputs: the gatherer's xp for each input that isn't an urn stage (porcelain
        clay mined, the gem mined and cut), followed down the chain like _urn_chain_hours (cached per urn)."""
        if name in self._urn_xp:
            return self._urn_xp[name]
        self._urn_xp[name] = {}
        xp: dict[str, float] = {}

        def walk(item: str, times: float, depth: int) -> None:
            recipes = [r for r in catalogue() if r["output"] == item]
            if not recipes or depth > 6:
                return
            r = min(recipes, key=lambda r: len(r["materials"]))
            per = times / (r["output_qty"] or 1)
            for m, q in r["materials"]:
                if m.startswith(name):
                    walk(m, per * q, depth + 1)
                elif m not in STAFF_RUNES and (src := self.gatherer.complete_source(m)):
                    for s, v in src.xp_per_unit.items():
                        xp[s] = xp.get(s, 0.0) + per * q * v
        top = next((n for n in (f"{name} (empty)", f"{name} (no rune)", name)
                    if any(r["output"] == n for r in catalogue())), None)
        if top:
            walk(top, 1.0, 0)
        self._urn_xp[name] = {s: v for s, v in xp.items() if v > 0}
        return self._urn_xp[name]

    def _urn_chain_hours(self, item: str, family: str, depth: int = 0) -> float | None:
        """Hours to make one `item` of an urn's chain (unfired -> no gem -> no rune -> empty): each step's
        recipe time, with the steps' own outputs followed down and other inputs (porcelain clay, the gem, runes
        a staff doesn't cover) from the gatherer. None if a step or input can't be made."""
        if depth > 6:
            return None
        recipes = [r for r in catalogue() if r["output"] == item and p_ok(r, self.player)]
        if not recipes:
            return None
        r = min(recipes, key=lambda r: len(r["materials"]))  # the plain step (no rune variants)
        hours = _recipe_seconds(r, self.player) / 3600
        for m, q in r["materials"]:
            if m.startswith(family):
                sub = self._urn_chain_hours(m, family, depth + 1)
            elif m in STAFF_RUNES:
                continue
            else:
                src = self.gatherer.complete_source(m)
                sub = src.cost_per_unit if src else None
            if sub is None:
                return None
            hours += q * sub
        return hours / (r["output_qty"] or 1)

    def _banded_runs(self, skill: str, from_xp: float, xp: float, stock: dict[str, int],
                     group: dict[str, dict[str, int]] | None) -> Banded:
        """Material runs for `xp` of training from `from_xp`, split where the available guide methods
        change (a method that starts at level 10 isn't used from level 1; nothing ends one but its own next row,
        cost.open_ended). Each band takes the fastest
        method the stock covers, else the fastest method (whose materials become a shortfall)."""
        rows = self.cost.wiki_rows.get(skill, [])
        lo, hi = level_at_xp(skill, from_xp), level_at_xp(skill, from_xp + xp)
        cuts = sorted({r["level_min"] for r in rows if lo < r["level_min"] <= hi}
                      | {r["level_max"] + 1 for r in rows if r.get("level_max") and lo < r["level_max"] + 1 <= hi})
        bounds = [from_xp] + [xp_at(skill, c) for c in cuts] + [from_xp + xp]
        out, stock = Banded(), dict(stock)
        for a, b in zip(bounds, bounds[1:]):
            seg = b - a
            if seg <= 0:
                continue
            level = level_at_xp(skill, a)
            # Guide rows sometimes start below the recipe's real level (spinning flax needs 10 Crafting).
            methods = [m for m in self.cost.available_methods(skill, level)
                       if not m.get("recipe") or recipe_level(skill, m["recipe"]["output"]) <= level]
            run = choose_run(methods, seg, stock, group, self.player.name, self.player.members)
            if self.player.ironman and run is not None and not run.covered:
                run = self._cheapest_to_gather(methods, seg, stock, group) or run
            plain_hours = None
            if run is None and self.player.ironman and \
                    (made := self._recipe_band_run(methods, seg, stock, group,
                                                   plain_hours := self.cost.hours_for_xp(skill, int(a), int(b)))):
                # A gathering band where a workbench recipe fed by gathering (restoring artefacts dug up and
                # materials from caches) beats gathering alone: the band is that recipe; its inputs are gathered
                # (Context._gather, which also counts the gathering's xp in this skill toward the goal).
                run = made
                out.recipe_saving += plain_hours - seg / run.rate
            if run is None and (twins := self.cost.boosted_methods(skill, level)):
                # A gathering band (no recipe): a familiar or juju kept up, where it beats the plain rate with its
                # consumables costed.
                plain = self.cost.hours_for_xp(skill, int(a), int(b))
                if (boosted := self._boosted_run(twins, seg, stock, group, plain)) is not None:
                    run = boosted
                    out.boost_saving += plain - seg / run.rate
            if run is None or not (run.covered or run.method == methods[0]["method"] or self.player.ironman):
                out.hours += self.cost.hours_for_xp(skill, int(a), int(b))
                out.covered = False
                continue
            out.any = True
            out.covered &= run.covered
            out.hours += seg / run.rate if run.covered else self.cost.hours_for_xp(skill, int(a), int(b))
            run.from_level = level if a > from_xp else 0
            out.runs.append(run)
            for name, need, have in run.needs:
                take = min(need, stock.get(name, 0))
                stock[name] = stock.get(name, 0) - take
                out.used[name] = out.used.get(name, 0) + take
            for name, n in run.shortfall.items():
                out.shortfall[name] = out.shortfall.get(name, 0) + n
        return out

    def _cheapest_to_gather(self, methods: list[dict], xp: float, stock: dict[str, int],
                            group: dict[str, dict[str, int]] | None) -> MaterialRun | None:
        """For an ironman: the method whose run, counting the time to gather what the stock lacks, is
        cheapest (the fastest guide method can need a million dart tips)."""
        best = None
        skill = row_skills(methods[0])[0] if methods else ""
        for m in methods + self._recipe_methods(methods, xp):
            run = material_run(m, xp, stock, group, self.player.name, self.player.members)
            if run is None:
                continue
            hours, same_skill = xp / run.rate, 0.0
            for name, n in run.shortfall.items():
                src = self.gatherer.complete_source(name)
                # Making the inputs with this skill (unfinished potions, supers for extremes) trains it too.
                same_skill += n * src.xp_per_unit.get(skill, 0) if src else 0
            # Net of by-products (side xp other goals want, reputation still needed); a capped passive supply
            # only for what it brings in (Gatherer.bulk_cost). A spot's whole catch is costed as one visit.
            hours += self._shortfall_hours(m, run.shortfall, hours)
            per_xp = hours / (xp + same_skill)
            if best is None or per_xp < best[0]:
                best = (per_xp, run)
        # A method that uses nothing up (the guide says no supplies are bought: Het's Oasis flowers) beats a run
        # whose supplies take longer to gather than the slower rate costs. Before 2026-12-04 a recipe method always
        # won: Farming 60 to 99 was limpwurt runs on 27,876 seeds from 1,306 h of skeletal hands.
        # The planner's own rows (simulated, measured) list what they use up as `consumes` or a recipe, so one with
        # neither uses nothing: a combat spot beats casting teleports on half a million law runes.
        free = [m for m in methods if not m.get("recipe") and not m.get("consumes") and typical_rate(m) > 0
                and (m.get("bought_supplies") is False or m.get("basis") in ("simulated", "measured"))]
        if free:
            m = max(free, key=typical_rate)
            if best is None or 1 / typical_rate(m) < best[0]:
                return MaterialRun(method=m["method"], output="", actions=0, produced=0, rate=typical_rate(m))
        return best[1] if best and best[0] < float("inf") else None

    def _shortfall_hours(self, method: dict, shortfall: dict[str, int], play_hours: float = 0.0) -> float:
        """Hours to gather a run's shortfall. For a catch mix (`spot`: everything one multi-yield spot brings in, each
        processed), the cheaper of the items' own sources and that spot's visit, whose hours cover every item at once
        (the longest need sets it); per item, each would be charged the whole visit."""
        # Passive supplies bring in what they make while the run is played (Gatherer.window_days).
        each = sum(self.gatherer.bulk_cost(name, n, play_hours) for name, n in shortfall.items())
        spot = method.get("spot")
        if not spot or not shortfall:
            return each
        per_hour = self.gatherer.multi_yield_spots().get(spot, {})
        if any(not per_hour.get(name) for name in shortfall):
            return each
        visit = max(n / per_hour[name] for name, n in shortfall.items()) * self.gatherer.spot_hours(spot)
        return min(each, visit)

    def _recipe_band_run(self, methods: list[dict], xp: float, stock: dict[str, int],
                         group: dict[str, dict[str, int]] | None, plain_hours: float) -> MaterialRun | None:
        """For a band with no recipe method (gathering: Archaeology's excavation): the workbench recipe whose run,
        with what the stock lacks gathered, beats `plain_hours`. The gathering's xp in this skill counts (excavating
        the artefacts is Archaeology too), as Context._gather will."""
        if not methods:
            return None
        skill = row_skills(methods[0])[0]
        best = None
        for m in self._recipe_methods(methods, xp):
            if not m.get("fed_by_gathering"):
                continue  # only recipes the band's own gathering feeds (FED_BY_GATHERING)
            run = material_run(m, xp, stock, group, self.player.name, self.player.members)
            if run is None:
                continue
            hours, same = xp / run.rate, 0.0
            for name, n in run.shortfall.items():
                src = self.gatherer.complete_source(name)
                hours += self.gatherer.bulk_cost(name, n, xp / run.rate)
                same += n * src.xp_per_unit.get(skill, 0) if src else 0
            hours *= xp / (xp + same)
            if hours < plain_hours and (best is None or hours < best[0]):
                best = (hours, run)
        return best[1] if best else None

    def _boosted_run(self, twins: list[dict], xp: float, stock: dict[str, int],
                     group: dict[str, dict[str, int]] | None, plain_hours: float) -> MaterialRun | None:
        """The consumable-boost twin (consumables.boosted_rows) that gets `xp` cheapest, counting the time to make what
        the stock lacks net of its by-products (making pouches is Summoning xp other goals may want), or None
        when none beats `plain_hours`. Consumables already held are used first and cost nothing."""
        best = None
        for m in twins:
            run = material_run(m, xp, stock, group, self.player.name, self.player.members)
            if run is None:
                continue
            hours = xp / run.rate
            # A combat potion made for the fight: its Herblore xp counts at what the player's Herblore costs them.
            standing = POTION_XP_SKILLS - set(row_skills(m)) if m.get("combat_potion") else None
            for name, n in run.shortfall.items():
                hours += self.gatherer.bulk_cost(name, n, xp / run.rate, standing)
            if hours < plain_hours and (best is None or hours < best[0]):
                best = (hours, run)
        return best[1] if best else None

    def _recipe_methods(self, methods: list[dict], xp: float) -> list[dict]:
        """Every catalogue recipe for the skill at this level, as pseudo guide rows (speed from its ticks and trips,
        never clamped: one far past the skill's rate or on assumed ticks is remembered for the plan's flags,
        Context._recipe_doubts), so an ironman's method can be any recipe that's cheap to gather for."""
        if not methods:
            return []
        skill = row_skills(methods[0])[0]
        level = max(m["level_min"] for m in methods)
        level = self.player.level(skill) if level < self.player.level(skill) else level
        cap = self.cost.rate(skill, level)
        rows = []
        extra = []
        single: dict[str, tuple[float, float]] = {}  # input -> (this skill's xp per unit, xp/h) of its best recipe
        if skill == "Archaeology":  # restoring what each hotspot digs up, mixed as it's found
            from ..mechanics.archaeology import restoration_mixes
            extra = restoration_mixes(level)
        if skill == "Dungeoneering":  # Dragonkin token boxes opened and their tokens traded for xp
            from ..mechanics.dungeoneering import box_recipes
            extra = box_recipes(self.player, level)
        for r in current([r for r in catalogue() + extra if r["skill"] == skill], self.player):
            if r.get("conversion") or r.get("daemonheim") or r["level"] > level \
                    or not _usable(r, self.player):  # Daemonheim recipes: inside a dungeon only, no training
                continue
            r = effective(self.player, r)
            fed = r.get("facility") in FED_BY_GATHERING
            rate = r["xp"] * 3600 / _recipe_seconds(r, self.player)
            if rate < MIN_RATE_SHARE * self.cost.baseline_rate(skill, level):
                continue
            label = (f"restore what {r['mix']} digs up (workbench)" if r.get("mix")
                     else f"{r['output']} (wiki recipe{', ' + r['boost'] if r.get('boost') else ''})")
            if not fed and not r.get("mix"):
                self._recipe_doubts[skill, label] = (r, rate, cap)
            rows.append({"skill": skill, "method": label, "level_min": r["level"],
                         "xp_per_hour_low": rate, "xp_per_hour_high": None, **({"fed_by_gathering": True} if fed else {}),
                         "recipe": {"output": r["output"], "variants": [
                             {"output_qty": 1, "xp": r["xp"] / r["output_qty"], "ticks": r["ticks"],
                              "materials": [[n, q / r["output_qty"]] for n, q in r["materials"]]}]}})
            if len(r["materials"]) == 1:  # one input, one at a time (cooking a fish): a catch mix can use it
                (name, q), = r["materials"]
                per = (r["xp"] / q, rate)
                if per[0] > single.get(name, (0, 0))[0]:
                    single[name] = per
        if self.player.ironman:
            rows += self._catch_mixes(skill, single)
        return rows

    def _catch_mixes(self, skill: str, single: dict[str, tuple[float, float]]) -> list[dict]:
        """A recipe per multi-yield spot whose items this skill processes (the fish farm's four fish, all cooked):
        one action is one average item of the spot's catch, so the catch is costed as one visit
        (Context._shortfall_hours) instead of each item paying for the whole visit."""
        rows = []
        for spot, per_hour in self.gatherer.multi_yield_spots().items():
            used = {i: n for i, n in per_hour.items() if i in single and n > 0}
            if len(used) < 2:
                continue
            total = sum(used.values())
            xp = sum(n * single[i][0] for i, n in used.items()) / total
            hours = sum(n * single[i][0] / single[i][1] for i, n in used.items()) / total
            # Processed where the skill usually is (a range by a bank: the recipes' own bank trips), not at the spot;
            # the catch comes back noted or banked (the fish farm's Maya notes raw fish).
            rows.append({"skill": skill, "method": f"take {spot}'s catch to the bank and process it there"
                                                   f" ({', '.join(used)})",
                         "level_min": 1, "xp_per_hour_low": xp / hours, "xp_per_hour_high": None, "spot": spot,
                         "recipe": {"output": f"processed fish from {spot}" if all(i.startswith("Raw ") for i in used)
                                    else f"processed catch of {spot}", "variants": [
                             {"output_qty": 1, "xp": xp, "ticks": hours * 6000,
                              "materials": [[i, n / total] for i, n in used.items()]}]}})
        return rows

    def _apply_materials(self, plan: LevelPlan, skill: str, target_xp: int) -> None:
        """Make the grind concrete: which recipe, how many, from what's in the bank."""
        start_xp = self.player.xp(skill) + plan.resource_xp
        # Bonus xp and urns come on top of each action, so only the trained part needs materials.
        grind_xp = target_xp - start_xp - plan.bonus_xp - plan.urn_xp
        if grind_xp <= 0:
            return
        p = self.player
        methods = self.cost.available_methods(skill, level_at_xp(skill, start_xp))
        # An ironman gathers whatever a recipe-less method consumes: we can't say how long that takes.
        if p.ironman and methods and _may_consume(methods[0], skill):
            plan.materials_unmodelled = True
        banded = self._banded_runs(skill, start_xp, grind_xp, p.holdings, p.group)
        steps = [s for s in plan.steps if not s.startswith(f"then train {skill}")]
        if banded.any and banded.covered:
            plan.hours += banded.hours - plan.grind_hours  # bank-covered methods may be slower
            plan.steps, plan.items_used = steps + banded.steps, banded.used
            return
        # Not all covered. An ironman can't buy the fastest methods' supplies, so use what the bank
        # can make first, then the guide's methods; anyone else buys them.
        if not p.ironman:
            if banded.any:
                plan.steps, plan.materials_short = steps + banded.steps, banded.shortfall
                plan.hours -= banded.boost_saving
                self._buy(plan)
            return
        mix = bank_mix(p, skill, start_xp, grind_xp, lambda lvl: self.cost.rate(skill, lvl), p.group,
                       min_rate=lambda lvl: MIN_RATE_SHARE * self.cost.baseline_rate(skill, lvl))
        self._mix_doubts[skill] = mix.leaned_on
        rest = grind_xp - mix.xp
        plan.items_used = {k: math.ceil(v) for k, v in mix.used.items()}
        stock = mix.stock if mix.xp else p.holdings
        rest_runs = self._banded_runs(skill, start_xp + mix.xp, rest, stock, None if mix.xp else p.group) \
            if rest > 0 else Banded(covered=True)
        if mix.xp:
            plan.hours += mix.hours + rest_runs.hours - plan.grind_hours
            steps += mix.describe(skill)
        if rest_runs.any:
            steps += rest_runs.steps
            if not mix.xp:  # with a bank mix, the hours above already come from the runs
                plan.hours -= rest_runs.boost_saving
            plan.hours -= rest_runs.recipe_saving  # restoring at the workbench, not excavating, for those bands
            plan.grind_hours -= rest_runs.recipe_saving
            plan.materials_short = rest_runs.shortfall
            for name, n in rest_runs.used.items():
                plan.items_used[name] = plan.items_used.get(name, 0) + n
        elif rest > 0 and mix.xp:
            after = self.cost.available_methods(skill, level_at_xp(skill, start_xp + mix.xp))
            consumes = not after or _may_consume(after[0], skill)
            plan.materials_unmodelled |= consumes
            hours = self.cost.hours_for_xp(skill, int(target_xp - rest), target_xp)
            steps.append(f"then ~{rest:,.0f} more {skill} xp beyond what the bank covers (~{hours:.1f}h"
                         + ("; materials not modelled)" if consumes else f" at {after[0]['method']})"))
        # Only skills with no guide method at all here (Summoning) fall back to the cheapest recipe; a guide
        # method without recipe data (Abyss Surge: runes) is faster than any recipe, just not costed.
        no_guide = not self.cost.available_methods(skill, level_at_xp(skill, start_xp + mix.xp))
        if rest > 0 and not rest_runs.any and no_guide and \
                self._recipe_rest(plan, skill, start_xp + mix.xp, rest, mix.stock, steps):
            steps = plan.steps
        if mix.xp or rest_runs.any:
            plan.steps = steps
        self._gather(plan, mix.stock, skill, grind_xp)

    def _buy(self, plan: LevelPlan) -> None:
        """A normal account gets what the bank lacks the cheaper way, per item: buy it (the GE price as time at
        the money-making rate) or gather it like an ironman would (gathering.Gatherer)."""
        if self.prices is None or not plan.materials_short:
            return
        gp, bought, gathered, unpriced = 0.0, 0, [], []
        for item, n in plan.materials_short.items():
            v = self.prices.value(item)
            src = self.gatherer.complete_source(item)
            buy_h = v.gp * n / gathering.COINS_PER_HOUR if v else None
            gather_h = n * self.gatherer.net_cost(src) if src else None
            if gather_h is not None and (buy_h is None or gather_h < buy_h):
                plan.hours += gather_h
                gathered.append(f"{n:,} {item}: {src.how} (~{gather_h:.1f}h, cheaper than buying)")
            elif buy_h is not None:
                gp += v.gp * n
                bought += 1
            else:
                unpriced.append(item)
        hours = gp / gathering.COINS_PER_HOUR
        plan.hours += hours
        plan.gather_coins += gp
        if bought or unpriced:
            plan.steps.append(f"buy the rest on the GE: ~{gp / 1e6:,.1f}m gp (~{hours:.1f}h at "
                              f"{gathering.COINS_PER_HOUR / 1e6:g}m gp/h)"
                              + (f"; no price or source for {', '.join(unpriced[:3])}" if unpriced else ""))
        plan.steps += [f"gather {g}" for g in gathered]

    def _recipe_rest(self, plan: LevelPlan, skill: str, from_xp: float, rest: float, stock: dict[str, int],
                     steps: list[str]) -> bool:
        """No guide method for the xp the bank can't cover (Summoning): pick the recipe that's cheapest to
        gather for, and plan its materials as a shortfall."""
        level = level_at_xp(skill, from_xp)
        last = level_at_xp(skill, from_xp + rest - 1)
        g = self.gatherer
        usable = []  # (level, hours per xp, recipe): what can be made somewhere on the way, by the level it opens at
        for r in catalogue():
            if r["skill"] != skill or r.get("conversion") or r.get("daemonheim") or r["level"] > last \
                    or not _usable(r, self.player):  # Daemonheim recipes: inside a dungeon only, no training
                continue
            r = effective(self.player, r)
            srcs = [g.complete_source(m) for m, _ in r["materials"]]
            if any(s is None for s in srcs):
                continue
            unit = _recipe_seconds(r, self.player) / 3600 + sum(q * s.cost_per_unit for (_, q), s in zip(r["materials"], srcs))
            usable.append((r["level"], unit / r["xp"], r))
        if not any(lvl <= level for lvl, _, _ in usable):
            return False
        # A stretch per level a recipe opens at (before 2026-12-04 the recipe open now made the whole grind: Summoning
        # 10 to 60 was 19,541 dreadfowl pouches, 306 h).
        spans: list[tuple[float, float, list]] = []  # (from xp, to xp, recipes open there, cheapest per unit first)
        at = from_xp
        for stop in sorted({lvl for lvl, _, _ in usable if lvl > level}) + [None]:
            end = from_xp + rest if stop is None else min(from_xp + rest, xp_at(skill, stop))
            if end > at:
                open_ = sorted((u for u in usable if u[0] <= level_at_xp(skill, at)), key=lambda u: u[1])
                recipes = [r for _, _, r in open_[:RECIPE_CHOICE_ALTERNATIVES]]
                spans.append((at, end, recipes))
                at = end
        # Per unit, the cheapest recipe at each level; then the whole plan decides (Context._recipe_rest_hours): the
        # per-unit figure prices each input alone at its cheapest complete source, so it misses a source that drops
        # two recipes' inputs at once, one worth a level first for thousands of units, or a bulk supply running out.
        # Moves, kept while they lower the whole plan's hours: one recipe made in every stretch that has it among its
        # cheapest (a shared source or a level first pays only at volume), and a run of stretches with the same
        # cheapest recipes moved to another of them, whole or only its first or last stretch.
        # The same question asked again while nothing it depends on has changed (plans.planning_state: the gear track
        # asks for the same levels many times) gets the same choice.
        from .plans import planning_state
        state = planning_state(self)
        key = state and (state, skill, from_xp, rest, tuple(sorted(stock.items())),
                         tuple(tuple(r["output"] for r in recipes) for _, _, recipes in spans))
        chosen = self.__dict__.setdefault("_recipe_choices", {})
        pick = list(chosen.get(key, [0] * len(spans))) if key else [0] * len(spans)
        search = key not in chosen and any(len(recipes) > 1 for _, _, recipes in spans)
        memo: dict = {}  # shortfall -> hours: moves often give the same need
        best = self._recipe_rest_hours(skill, spans, pick, stock, memo) if search else 0.0
        everywhere = list({id(r): r for _, _, recipes in spans for r in recipes}.values())
        groups: list[tuple[int, int]] = []  # runs of stretches with the same cheapest recipes: [start, end)
        for i, (_, _, recipes) in enumerate(spans):
            if groups and [id(r) for r in spans[groups[-1][0]][2]] == [id(r) for r in recipes]:
                groups[-1] = (groups[-1][0], i + 1)
            else:
                groups.append((i, i + 1))
        for _ in range(RECIPE_CHOICE_PASSES if search else 0):
            trials = [[next((j for j, x in enumerate(recipes) if x is r), k) for (_, _, recipes), k in zip(spans, pick)]
                      for r in everywhere]
            for a, b in groups:  # a run of stretches as a whole, or where it starts or ends
                for lo, hi in dict.fromkeys([(a, b), (a, a + 1), (b - 1, b)]):
                    trials += [pick[:lo] + [j] * (hi - lo) + pick[hi:] for j in range(len(spans[a][2]))]
            moved = False
            for trial in trials:
                if trial != pick and (hours := self._recipe_rest_hours(skill, spans, trial, stock, memo)) < best - 1e-6:
                    best, pick, moved = hours, trial, True
            if not moved:
                break
        if key:
            chosen[key] = tuple(pick)
        stretches = self._recipe_stretches(spans, pick)
        need, grind = self._recipe_need(stretches)
        made = []
        for r, xp in stretches:
            made.append(f"{math.ceil(xp / r['xp']):,} {r['output']}" + (f" ({r['boost']})" if r.get("boost") else ""))
        plan.hours += grind
        for m in need:
            used = min(need[m], stock.get(m, 0))
            plan.items_used[m] = plan.items_used.get(m, 0) + used
            need[m] -= used
        plan.hours -= self.cost.hours_for_xp(skill, int(from_xp), int(from_xp + rest))
        plan.steps = [s for s in steps if not s.startswith(f"then ~{rest:,.0f} more")] + [
            f"then make {', then '.join(made)} for the last ~{rest:,.0f} xp (cheapest to gather for at each level)"]
        plan.materials_short = {m: n for m, n in need.items() if n > 0}
        plan.materials_unmodelled = False
        return True

    @staticmethod
    def _recipe_stretches(spans: list[tuple[float, float, list]], pick: list[int]) -> list[list]:
        """[recipe, xp] per run of spans making the same recipe."""
        stretches: list[list] = []
        for (at, end, recipes), j in zip(spans, pick):
            r = recipes[j]
            if stretches and stretches[-1][0] is r:
                stretches[-1][1] += end - at
            else:
                stretches.append([r, end - at])
        return stretches

    def _recipe_need(self, stretches: list[list]) -> tuple[dict[str, int], float]:
        """The materials a set of stretches uses and the hours of making them."""
        need: dict[str, int] = {}
        grind = 0.0
        for r, xp in stretches:
            actions = math.ceil(xp / r["xp"])
            for m, q in r["materials"]:
                need[m] = need.get(m, 0) + math.ceil(q * actions)
            grind += actions * _recipe_seconds(r, self.player) / 3600
        return need, grind

    def _recipe_rest_hours(self, skill: str, spans: list[tuple[float, float, list]], pick: list[int],
                           stock: dict[str, int], memo: dict) -> float:
        """What a choice of recipes costs the plan: making them, and gathering the whole of what the stock lacks the
        way Context._gather will (one gatherer plan: shared drops, levels trained first, coins earned)."""
        need, grind = self._recipe_need(self._recipe_stretches(spans, pick))
        short = {m: n - min(n, stock.get(m, 0)) for m, n in need.items() if n > stock.get(m, 0)}
        if not short:
            return grind
        key = (tuple(sorted(short.items())), round(grind, 6))
        if key not in memo:
            g = self.gatherer.plan(short, stock, training=skill, play_before=grind)
            coins, _ = self.cover_coins(g.coins)
            # An input with no source (g.short) can't be priced: such a choice loses to any that can be.
            memo[key] = grind + g.hours + max(coins, 0.0) / gathering.COINS_PER_HOUR \
                + (float("inf") if g.short else 0.0)
        return memo[key]

    def _gather(self, plan: LevelPlan, stock: dict[str, int] | None = None, skill: str = "",
                grind_xp: float = 0.0) -> None:
        """For an ironman: cost the materials a plan is short of (shops, drops, crafting).

        Crafting the inputs can train the plan's own skill (supers on the way to extremes): that xp
        counts toward the goal, so the whole run (crafting and gathering) shrinks to fit."""
        if not self.player.ironman or not plan.materials_short:
            return
        def play_of(gg: gathering.Gathering) -> float:
            # The plan's play hours with this gathering, scaled as below when making the inputs trains the skill.
            same = gg.xp.get(skill, 0.0) if skill else 0.0
            keep = grind_xp / (grind_xp + same) if same > 0 and grind_xp > 0 else 1.0
            return plan.hours - (1 - keep) * plan.grind_hours + keep * gg.hours

        g = self.gatherer.plan(plan.materials_short, stock, training=skill, play_before=plan.hours, play_of=play_of)
        if self.kingdom is not None and g.kingdom is not None:
            self.kingdom.adopt(g.kingdom)
        same = g.xp.pop(skill, 0.0) if skill else 0.0
        if same > 0 and grind_xp > 0:
            keep = grind_xp / (grind_xp + same)
            plan.hours -= (1 - keep) * plan.grind_hours
            g.hours *= keep
            g.coins *= keep
            g.calendar_hours *= keep
            g.xp = {k: v * keep for k, v in g.xp.items()}
            g.steps.append(f"making the inputs also gives ~{same:,.0f} {skill} xp, so only ~{keep:.0%} of the above "
                           f"is needed")
        plan.hours += g.hours
        short, transfers = self.cover_coins(g.coins)
        g.steps += transfers
        if short > 0:
            # Combat training's drops, alched on the way, pay for part of it.
            alch_gp, casts = self.alch_income(skill, plan.grind_hours) if skill else (0.0, 0)
            used = min(short, alch_gp)
            if used > 0:
                casts = int(casts * used / alch_gp)
                plan.hours += casts * HIGH_ALCH_SECONDS / 3600
                plan.items_used["Nature rune"] = plan.items_used.get("Nature rune", 0) + casts
                plan.byproduct_xp["Magic"] = plan.byproduct_xp.get("Magic", 0) + casts * HIGH_ALCH_XP
                g.steps.append(f"high-alch the training's drops: ~{used:,.0f} gp ({casts:,} casts, "
                               f"~{casts * HIGH_ALCH_SECONDS / 3600:.1f}h, {casts:,} nature runes)")
                short -= used
                plan.alch_gp += used
            if short > 0:
                extra = short / gathering.COINS_PER_HOUR
                plan.hours += extra
                g.steps.append(f"earn ~{short:,.0f} more gp for the shops (~{extra:.1f}h at "
                               f"{gathering.COINS_PER_HOUR / 1e6:g}m gp/h)")
        plan.gather_coins += g.coins
        plan.calendar_hours += g.calendar_hours
        for f, v in g.reputation.items():
            plan.reputation[f] = plan.reputation.get(f, 0) + v
        for s, v in g.xp.items():
            plan.byproduct_xp[s] = plan.byproduct_xp.get(s, 0) + v
        plan.steps = [s for s in plan.steps if not s.startswith("still need")] + ["gather:"] + ["  " + s for s in g.steps]
        if g.short:
            plan.steps.append("still need " + ", ".join(f"{n:,} {k}" for k, n in g.short.items()) + " (no known source)")
        plan.materials_short = g.short

    def cover_coins(self, gp: float) -> tuple[float, list[str]]:
        """Coins a plan spends, less the money pouch and what group mates can send through group storage
        (coins move like any other item): (gp still to earn, transfer steps). Group mates' coins come from their
        snapshot's money pouch (`PlayerState.group`), biggest purse first."""
        short = gp - self.player.holdings.get("Coins", 0)
        steps: list[str] = []
        for member, stock in sorted(self.player.group.items(), key=lambda kv: kv[1].get("Coins", 0), reverse=True):
            if short <= 0:
                break
            if (take := min(short, stock.get("Coins", 0))) > 0:
                steps.append(f"{member}: put {take:,.0f} coins in group storage (or trade them) for {self.player.name}")
                short -= take
        return max(0.0, short), steps

    def _constitution_plan(self, target_xp: int) -> LevelPlan:
        """Constitution isn't trained on its own: it's 0.33x the xp of whatever combat skill is trained."""
        p = self.player
        source, source_rate = self.cost.best_combat_source({s: p.level(s) for s in COMBAT_SKILLS})
        cost = self.cost.with_flat_rate("Hitpoints", source_rate * CONSTITUTION_SHARE)
        plan = plan_level(cost, self.resources, "Hitpoints", p.xp("Hitpoints"), p.level("Hitpoints"), target_xp,
                          p.bonus_xp.get("Hitpoints", 0), use_bonus=p.members)
        combat_xp_needed = max(0, target_xp - p.xp("Hitpoints") - plan.resource_xp - plan.bonus_xp) / CONSTITUTION_SHARE
        if combat_xp_needed > 0:
            plan.steps = [s for s in plan.steps if not s.startswith("then train Hitpoints")]
            plan.steps.append(f"train {source} (~{source_rate:,.0f} xp/h): ~{combat_xp_needed / source_rate:.1f}h, "
                              f"+{combat_xp_needed:,.0f} {source} xp on the side")
            self._flag_rates(plan, source, p.level(source), p.level(source) + 1)
        return plan


class Track(Protocol):
    name: str
    description: str

    def candidates(self, ctx: Context) -> list[Candidate]: ...


def rank(cands: list[Candidate]) -> list[Candidate]:
    return sorted(cands, key=lambda c: c.efficiency, reverse=True)


def combine(per_track: dict[str, list[Candidate]], weights: dict[str, float] | None = None) -> list[tuple[float, Candidate]]:
    weights = weights or {}
    merged: list[tuple[float, Candidate]] = []
    for track, cands in per_track.items():
        if not cands:
            continue
        best = max(c.efficiency for c in cands) or 1.0
        w = weights.get(track, 1.0)
        merged += [(w * c.efficiency / best, c) for c in cands]
    return sorted(merged, key=lambda t: t[0], reverse=True)
