"""Turn goals into costed step lists, so tracks can share "what does it take" logic.

Nothing is treated as unavailable: a goal's plan includes every unlock step we can model
(prereq quests, skill levels via resources or training, prerequisite achievements).
Steps we can't model are costed with a default and mark the plan `uncertain`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, fields, replace
from functools import cache
from .. import datapkg

from ..models import QuestStatus
from ..sources.plugin_db import SKILLTYPE_TO_NAME
from ..cost import WIKI_SKILL_NAMES
from ..xp import SKILL_ALIASES, lamp_xp, level_cap, xp_at
from .base import Context
from .. import blessings, garden_of_kharid, hets_oasis, invention, lore, requirements, respect
from ..reputation import BEST_REP_PER_HOUR, FACTION_ACHIEVEMENTS
from . import gathering

STARTED_DISCOUNT = 0.75  # assume a started quest is a quarter done
DEFAULT_TEST_HOURS = 1.0  # unmodelled requirement (a flag, an intangible...)
# A tally ("excavate 2,500 artefacts") without a known rate: assume this long per unit, so cost
# scales with how many are left. A crude placeholder until per-activity rates exist.
DEFAULT_SECONDS_PER_TALLY_UNIT = 30
LIST_ITEM_HOURS = 0.1  # one unknown entry of a long list (a music track, a log slot)
MIN_PRIOR_SAMPLES = 5  # modelled achievements a category needs before its median stands in for a guess
ALL_CATEGORIES = "all achievements"  # the last fallback: every category pooled


def category_priors(ctx: Context) -> dict[str, tuple[float, int]]:
    """{wiki category: (median hours, samples)} of the activity and quest part (skill training left out) of the
    player's open achievements with no guessed hours: a typical cost for a flag in that category the planner
    can't model."""
    if ctx._category_priors is None:
        ctx._category_priors = {}  # while computing, fallbacks use the flat guess (no recursion)
        by_cat: dict[str, list[float]] = {}
        todo = [a for a in ctx.player.achievements.values() if not a.completed and a.category]
        for i, a in enumerate(todo):
            ctx.report(i, len(todo))  # the open ones only: they take the time
            plan = achievement_plan(ctx, a.name)
            # Only the activity/quest part: a flag is an activity, and level grinds would swamp the median.
            activity = plan.hours - plan.skill_hours
            if activity > 0 and plan.guessed_hours == 0 and not plan.needs_membership:
                by_cat.setdefault(a.category, []).append(activity)
                by_cat.setdefault(ALL_CATEGORIES, []).append(activity)
                if " / " in a.category:  # also pooled by main category ("Skills") for thin subcategories
                    by_cat.setdefault(a.category.split(" / ")[0], []).append(activity)
        ctx._category_priors = {c: (sorted(h)[len(h) // 2], len(h)) for c, h in by_cat.items()
                                if len(h) >= MIN_PRIOR_SAMPLES}
    return ctx._category_priors


def guess_hours(ctx: Context, name: str) -> tuple[float, str]:
    """(hours, why) for an unmodelled requirement of achievement `name`: its category's prior, else the flat guess."""
    a = ctx.player.achievements.get(name)
    priors = category_priors(ctx) if a and a.category else {}
    tier = area_task_tier(a.category) if a and a.category else None
    for cat in ((a.category, a.category.split(" / ")[0], ALL_CATEGORIES) if priors else ()):
        if tier and cat != a.category:
            break  # an area task with no prior of its own set: its tier says more than all achievements pooled
        if prior := priors.get(cat):
            hours, n = prior
            return hours, f"typical for {cat}: median of {n} modelled"
    if tier:
        return AREA_TASK_HOURS[tier], f"ASSUMED for a {tier.lower()} area task"
    return DEFAULT_TEST_HOURS, "flat guess"


# An area task the planner can't model, by its set's tier (the wiki's category, "Area Tasks / Beginner Lumbridge").
# ASSUMED: a beginner task is a conversation or a walk across town ("Talk to the Lumbridge Sage" was guessed at an
# hour, the median of all achievements, on a blank account: 25 h for the Lumbridge beginner set).
AREA_TASK_HOURS = {"Beginner": 2 / 60, "Easy": 5 / 60, "Medium": 0.25, "Hard": 0.5, "Elite": 1.0, "Master": 2.0}


def area_task_tier(category: str) -> str | None:
    main, _, sub = category.partition(" / ")
    word = sub.split(" ")[0] if sub else ""
    return word if main == "Area Tasks" and word in AREA_TASK_HOURS else None




@dataclass
class Plan:
    hours: float = 0.0
    steps: list[str] = field(default_factory=list)
    quest_points: int = 0
    quests: list[str] = field(default_factory=list)  # incomplete quests the plan finishes
    runescore: int = 0  # RuneScore from every achievement the plan completes, prereqs included
    uncertain: bool = False
    # Materials the plan consumes beyond the player's holdings (gathering not modelled yet).
    materials_short: dict[str, int] = field(default_factory=dict)
    needs_membership: bool = False  # some step is impossible on a free-to-play account
    # Training hours the xp this plan earns saves: quest rewards (data/quest_xp.json) and xp gained doing
    # the activities it costs (kills for a kill count). Kept apart from `hours`: candidates net it off their
    # cost like a by-product (never below MIN_REWARD_SHARE).
    reward_hours: float = 0.0
    # For the guide: the first unmet requirement of each part ("93 Summoning (have 92, ~1.5h)"), why the
    # hours may be off (`unknowns`, set wherever `uncertain` is), and what the plan trains (for mood tags).
    needs: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    skills: set[str] = field(default_factory=set)
    guessed_hours: float = 0.0  # hours that are placeholders (DEFAULT_TEST_HOURS, per-unit tally guesses)
    skill_hours: float = 0.0  # hours of skill training in `hours` (the rest is quests and activities)
    # Real-time hours the plan waits on beside its play (patch growth, weekly shop stock, a weekly points cap).
    # Parts wait side by side, so adding plans keeps the longest wait.
    calendar_hours: float = 0.0
    # Xp the plan's activities earn, by skill (Daemonheim floors' Dungeoneering xp): a roadmap counts it toward a
    # level goal that trains the skill (roadmap.Roadmap.xp_credit).
    xp: dict[str, float] = field(default_factory=dict)

    @property
    def net_hours(self) -> float:
        """Hours less what the xp earned on the way is worth (never below MIN_REWARD_SHARE of them)."""
        return max(MIN_REWARD_SHARE * self.hours, self.hours - self.reward_hours)

    def guide_fields(self) -> dict:
        """Candidate keyword arguments for the guide's view of this plan."""
        # Candidates cost net_hours, so the guessed part shrinks with it.
        share = self.net_hours / self.hours if self.hours else 1.0
        return {"needs": list(self.needs), "unknowns": list(self.unknowns), "skills": set(self.skills),
                "guessed_hours": self.guessed_hours * share, "calendar_hours": self.calendar_hours}

    def reward_note(self) -> str | None:
        if self.reward_hours < 0.05:
            return None
        return f"xp earned saves ~{self.reward_hours:.1f}h of training (cost {self.hours:.1f}h -> {self.net_hours:.1f}h)"

    def add(self, other: "Plan") -> "Plan":
        self.hours += other.hours
        self.steps += other.steps
        self.quest_points += other.quest_points
        self.runescore += other.runescore
        self.reward_hours += other.reward_hours
        for name, n in other.materials_short.items():
            self.materials_short[name] = self.materials_short.get(name, 0) + n
        self.quests += [q for q in other.quests if q not in self.quests]
        self.uncertain |= other.uncertain
        self.needs_membership |= other.needs_membership
        self.needs += [n for n in other.needs if n not in self.needs]
        self.unknowns += [u for u in other.unknowns if u not in self.unknowns]
        self.skills |= other.skills
        self.guessed_hours += other.guessed_hours
        self.skill_hours += other.skill_hours
        self.calendar_hours = max(self.calendar_hours, other.calendar_hours)
        for skill, xp in other.xp.items():
            self.xp[skill] = self.xp.get(skill, 0.0) + xp
        return self


MIN_REWARD_SHARE = 0.1  # earned xp can cut a plan's cost to this share of its hours, not to zero


@cache
def _reward_data(name: str) -> dict[str, dict]:
    return json.loads(datapkg.path(name).read_text())


def quest_xp() -> dict[str, dict]:
    """xp rewards per (mini)quest, from scripts/build_quest_xp.py (RuneScape Wiki)."""
    return _reward_data("quest_xp.json")


def achievement_xp() -> dict[str, dict]:
    """Lamp rewards per task set ("Ardougne Set Tasks - Elite"), from scripts/build_achievement_xp.py."""
    return _reward_data("achievement_xp.json")


# "Firemaking 110", "Herblore 113 (Halfway There)": a level as its own achievement, not an unlock.
LEVEL_MILESTONE = re.compile(r"^[A-Z][a-z]+ \d+( \(Halfway There\))?$")
GOAL_LEVEL_CAP = 120  # a 120 requirement is the skill's cap, a very long-term goal: never what a lamp is for


def goal_levels(ctx: Context) -> dict[str, int]:
    """Per skill, the highest level an open goal that *unlocks* something still needs, below 120: skill
    requirements of open achievements (the game's, and the wiki's trees) other than level milestones ("Firemaking
    110", "Halfway There", the bare "Skills" category: Master Skiller), incomplete quests' requirements, undiscovered
    Invention blueprints, wiki recipes the player's level doesn't make yet (masterwork gear at Crafting/Smithing 110,
    adrenaline renewals at Herblore 119, eternal gilded furniture to Construction 118), and 99 for any skill below
    it. Skills missing here have nothing left to unlock before 120 (2026-11-11: e.g. Firemaking at 100), so xp there
    is worth nothing to the free_xp track. Levels already reached are left out."""
    from ..invention import blueprints, discovered
    from .catalogue import catalogue

    p = ctx.player
    goals: dict[str, int] = {}

    def want(skill: str, level) -> None:
        skill = SKILL_ALIASES.get(skill, skill)
        level = int(level or 0)
        # Above the skill's cap is boost-only content, not a level to train to (Primal feast: Cooking 115 with the
        # cap at 99, the wiki's one such case; an extreme cooking potion gets there).
        if skill in p.skills and p.skills[skill].level < level < GOAL_LEVEL_CAP and level <= level_cap(skill, p.members):
            goals[skill] = max(goals.get(skill, 0), level)

    def leaves(node):
        if isinstance(node, dict):
            if node.get("type") == "skill":
                yield node
            for u in node.get("units") or []:
                yield from leaves(u)

    for name, a in p.achievements.items():
        if a.completed or LEVEL_MILESTONE.match(name) or (a.category or "") == "Skills":
            continue
        for r in a.requirements:
            if r.get("kind") == "skill" and len(r.get("skills") or []) == 1:
                want(SKILLTYPE_TO_NAME.get(r["skills"][0], r["skills"][0]), r.get("totalLevels"))
        for leaf in leaves((getattr(ctx, "achievement_reqs", None) or {}).get(name)):
            want(leaf.get("name", ""), leaf.get("level"))
    if quest_info := getattr(ctx, "quest_info", None):  # test doubles may lack these
        for title in incomplete_quests(ctx):
            if (info := quest_info(title)) is not None:
                for skill, level in info.skill_reqs.items():
                    want(skill, level)
    done = discovered(p) or {}
    for b in blueprints():
        if not done.get(b["name"]):
            want("Invention", b["level"])
    for r in catalogue():
        if r.get("skill") and not r.get("conversion"):
            want(r["skill"], r.get("level"))
    for skill, s in p.skills.items():
        if s.level < 99:
            want(skill, 99)
    return goals


def xp_hours_saved(ctx: Context, skill: str, xp: float) -> float:
    """Training hours `xp` in `skill` saves: only the part up to the skill's cap counts (xp past 99 Smithing
    saves nothing), at the planner's rate for the player's level."""
    p = ctx.player
    skill = SKILL_ALIASES.get(skill, skill)  # wiki "Runecrafting"/"Constitution" -> the player's names
    if skill not in p.skills:
        return 0.0
    to_cap = max(0, xp_at(skill, level_cap(skill, p.members)) - p.skills[skill].xp)
    return min(xp, to_cap) / max(1.0, ctx.cost.rate(skill, p.level(skill)))


def quest_reward_hours(ctx: Context, title: str) -> tuple[float, float]:
    """(training hours saved, xp) for a quest's xp rewards at the player's current levels and rates."""
    return reward_hours(ctx, quest_xp().get(title))


def reward_hours(ctx: Context, reward: dict | None) -> tuple[float, float]:
    """(training hours saved, xp) for xp rewards in data/quest_xp.json's shape: set xp per skill, and
    choices/lamps, which go to the allowed skill (at or above their minimum level) saving the most time."""
    p = ctx.player
    if not reward:
        return 0.0, 0.0

    def xp_in(skill: str, amount) -> float:
        level = p.level(SKILL_ALIASES.get(skill, skill))
        return lamp_xp(level, amount.split()[0]) if isinstance(amount, str) else float(amount)

    def hours(skill: str, amount) -> float:
        return xp_hours_saved(ctx, skill, xp_in(skill, amount))

    total_h = total_xp = 0.0
    for skill, amount in reward["set"].items():
        if SKILL_ALIASES.get(skill, skill) in p.skills:
            total_h, total_xp = total_h + hours(skill, amount), total_xp + xp_in(skill, amount)
    for choice in reward["choice"]:
        allowed = list(p.skills) if choice["skills"] == "any" else [SKILL_ALIASES.get(s, s) for s in choice["skills"]]
        usable = [s for s in allowed if s in p.skills and p.level(s) >= choice["min_level"]]
        if usable:
            best = max(usable, key=lambda s: hours(s, choice["xp"]))
            total_h, total_xp = total_h + hours(best, choice["xp"]), total_xp + xp_in(best, choice["xp"])
    return total_h, total_xp


def incomplete_quests(ctx: Context, include_unlisted: bool = False) -> dict:
    p = ctx.player
    return {t: q for t, q in p.quests.items()
            if q.status != QuestStatus.COMPLETED and (p.members or not q.members)
            and (q.listed or include_unlisted)}


def quest_bundle(ctx: Context, title: str) -> list[str]:
    """`title` plus its incomplete prerequisite quests (from wiki requirement links), prereqs first."""
    incomplete = incomplete_quests(ctx)
    order: list[str] = []

    def visit(t: str, seen: set[str]) -> None:
        if t in seen or t in order or t not in incomplete:
            return
        seen.add(t)
        info = ctx.quest_info(t) if ctx.quest_info else None
        for linked in (info.linked_pages if info else []):
            if linked != t:
                visit(linked, seen)
        order.append(t)

    visit(title, set())
    return order


def level_plan_once(ctx: Context, skill: str, level: int):
    """ctx.level_plan(skill, level), worked out once while nothing it depends on changes: the player's xp and
    holdings, the resource pool, the cost model, what other goals want. Costing every open achievement asks for the
    same levels thousands of times (a new account's category priors took twenty minutes, most of it here). Not
    remembered inside a joint plan, whose kingdom and base camp bookings move with every plan kept. Read only:
    the plan is shared between callers."""
    if (state := planning_state(ctx)) is None:
        return ctx.level_plan(skill, level)
    known = ctx.__dict__.setdefault("_level_plans", {})
    key = (skill, level, state)
    if key not in known:
        known[key] = ctx.level_plan(skill, level)
    return known[key]


def planning_state(ctx: Context) -> tuple | None:
    """Everything a costing depends on besides what is asked for: while it is the same, the same question has the
    same answer. None inside a joint plan, whose kingdom and base camp bookings move with every plan kept."""
    if ctx.kingdom is not None or ctx.base_camp is not None:
        return None
    p = ctx.player
    mates = tuple((name, id(held), len(held), sum(held.values())) for name, held in (p.group or {}).items())
    return (id(p), sum(s.xp for s in p.skills.values()), p.holdings_state, mates, id(ctx.resources), id(ctx.cost),
            ctx.urns, ctx.side_options, ctx.play_elapsed, ctx.herb_days, tuple(sorted(ctx.wanted.items())),
            frozenset(getattr(p, "assumed_traits", ()) or ()), gathering.COINS_PER_HOUR, gathering.PLAY_HOURS_PER_DAY)


def _fresh(plan: "Plan | None") -> "Plan | None":
    """A remembered plan handed out again: its own lists, since callers add to what they get."""
    if plan is None:
        return None
    return replace(plan, **{f.name: type(v)(v) for f in fields(plan)
                            if isinstance(v := getattr(plan, f.name), (list, dict, set))})


def skill_plan(ctx: Context, skill: str, level: int) -> Plan:
    p = ctx.player
    if p.level(skill) >= level:
        return Plan()
    if level > level_cap(skill, p.members):
        # Beyond the free-to-play cap: only reachable with membership.
        return Plan(uncertain=True, needs_membership=True, steps=[f"{level} {skill} needs membership"],
                    needs=[f"{level} {skill}"], unknowns=[f"{level} {skill} needs membership"])
    lp = level_plan_once(ctx, skill, level)
    short = lp.materials_short or lp.materials_unmodelled
    plan = Plan(hours=lp.hours, steps=[f"get {level} {skill} (have {p.level(skill)}, ~{lp.hours:.1f}h)", *lp.steps],
                materials_short=dict(lp.materials_short), skills={skill}, skill_hours=lp.hours,
                calendar_hours=lp.calendar_hours,
                needs=[f"{level} {skill} (have {p.level(skill)}, ~{lp.hours:.1f}h)"],
                unknowns=[*([f"{skill}: supplies not fully costed"] if short else []), *lp.flags])
    if skill == "Invention" and not invention.unlocked(p):
        # The elite skill opens with Crafting, Divination and Smithing at 80.
        for entry in invention.ENTRY_SKILLS:
            plan.add(skill_plan(ctx, entry, invention.ENTRY_LEVEL))
    return plan


ENEMY_LEVEL_PER_SKILL = 1.4  # a player with every combat skill at N has a combat level of about 1.4 N
HOURS_PER_QUEST_POINT = 0.4  # ASSUMED: what a quest point costs among the quests a requirement doesn't name


def quests_plan(ctx: Context, titles: list[str]) -> Plan:
    """Plan to finish a set of quests: their lengths plus the highest skill requirement among them."""
    incomplete = incomplete_quests(ctx, include_unlisted=True)
    plan, skill_reqs = Plan(), {}
    points, enemy = 0, (0, "")
    for t in titles:
        q = incomplete.get(t)
        if q is None:
            known = ctx.player.quests.get(t)
            if known is None:
                # Required but not in our quest data at all: cost it as a typical quest, never as free.
                plan.hours += ctx.cost.quest_hours(None)
                plan.uncertain = True
                plan.quests.append(t)
                plan.steps.append(f"do {t} (not in quest data)")
                plan.needs.append(f"quest {t}")
                plan.unknowns.append(f"{t} isn't in the quest data (costed as a typical quest)")
            elif not known.done and known.members and not ctx.player.members:
                plan.needs_membership = plan.uncertain = True
                plan.steps.append(f"{t} needs membership")
                plan.unknowns.append(f"{t} needs membership")
            continue
        info = ctx.quest_info(t) if ctx.quest_info else None
        hours = ctx.cost.quest_hours(info.length if info else None)
        plan.hours += hours * (STARTED_DISCOUNT if q.status == QuestStatus.STARTED else 1.0)
        plan.needs.append(f"quest {t} (~{hours:.1f}h)")
        plan.quest_points += q.quest_points
        plan.quests.append(t)
        plan.reward_hours += quest_reward_hours(ctx, t)[0]
        for skill, lvl in (info.skill_reqs if info else {}).items():
            skill_reqs[skill] = max(skill_reqs.get(skill, 0), lvl)
        # Items the quest needs that the player doesn't hold. A normal account buys them in minutes; an
        # ironman has to make, buy from a shop or loot them, which can dwarf the quest itself (the ring of
        # stone for Wandering Ga'al is a 1/5,000 drop).
        if ctx.player.ironman:
            holdings = ctx.player.holdings
            for item, qty in (info.items if info else {}).items():
                short = qty - holdings.get(item, 0)
                if short <= 0:
                    continue
                got = item_plan(ctx, item, short)
                if got is None and item.lower() not in requirements._known_items():
                    continue  # a linked page that is no item ("Runes", "Food"): advice, nothing to get
                if got is None:
                    plan.uncertain = True
                    plan.steps.append(f"get {item} for {t} (not in your export, no source known)")
                    plan.unknowns.append(f"{t} needs {item}: not in your export and no source known")
                    continue
                plan.add(got)
        if info is None and not q.eligible:
            plan.uncertain = True  # can't see why it's ineligible
            plan.unknowns.append(f"no wiki data on {t}'s requirements")
        points = max(points, info.quest_points if info else 0)
        if info and info.combat > enemy[0]:
            enemy = (info.combat, t)
    for skill, lvl in skill_reqs.items():
        plan.add(skill_plan(ctx, skill, lvl))
    if enemy[0]:
        # The toughest enemy the quests' combat notes name, as the level its fight is ASSUMED to take in the
        # player's best combat skill: an enemy's level / 1.4 is the skill level of a player of that combat
        # level, less the margin an ordinary monster gets (drops.FIGHT_MARGIN).
        from ..drops import COMBAT_STYLE_SKILLS, FIGHT_MARGIN

        best = max(COMBAT_STYLE_SKILLS, key=ctx.player.level)
        want = min(99, round(enemy[0] / ENEMY_LEVEL_PER_SKILL)) - FIGHT_MARGIN
        if want > max(ctx.player.level(best), skill_reqs.get(best, 0)):
            plan.add(skill_plan(ctx, best, want))
            plan.uncertain = True
            plan.unknowns.append(f"{enemy[1]} has a level {enemy[0]} enemy to defeat: {want} {best} ASSUMED enough")
    short = points - ctx.player.quest_points - sum(q.quest_points for t in plan.quests[:-1] if (q := incomplete.get(t)))
    if short > 0:
        # Quest points the bundle itself doesn't bring: other quests, at an ASSUMED time a point.
        plan.hours += short * HOURS_PER_QUEST_POINT
        plan.uncertain = True
        plan.needs.append(f"{points} quest points (have {ctx.player.quest_points}, ~{short * HOURS_PER_QUEST_POINT:.1f}h)")
        plan.unknowns.append(f"{short} more quest points from other quests: {HOURS_PER_QUEST_POINT:g}h a point ASSUMED")
    plan.steps.append("do " + ", ".join(plan.quests) if plan.quests else "")
    plan.steps = [s for s in plan.steps if s]
    return plan


def quest_plan(ctx: Context, title: str) -> Plan:
    return quests_plan(ctx, quest_bundle(ctx, title))


def total_level_plan(ctx: Context, skills: list[str], total: int) -> Plan:
    """Cheapest way to raise the summed level of `skills` to `total`, one level at a time."""
    p = ctx.player
    levels = {s: p.level(s) for s in skills}
    if len(skills) == 1:
        return skill_plan(ctx, skills[0], total)
    plan = Plan()
    targets = dict(levels)
    while sum(targets.values()) < total:
        options = [(ctx.level_plan(s, targets[s] + 1).hours - ctx.level_plan(s, targets[s]).hours, s)
                   for s in skills if targets[s] < level_cap(s, p.members)]
        if not options:
            plan.uncertain = True
            break
        _, best = min(options)
        targets[best] += 1
    for s in skills:
        if targets[s] > levels[s]:
            plan.add(skill_plan(ctx, s, targets[s]))
    return plan


def requirement_tree_plan(ctx: Context, node: dict, seen: set[str], paid: "Paid | None" = None) -> Plan:
    """Cost a wiki requirement tree: AND sums its parts, OR takes the cheapest branch (each branch costed on its
    own; only the one taken counts as paid for what follows)."""
    paid = paid if paid is not None else Paid()
    kind = node.get("type")
    if kind == "or":
        parts = [(requirement_tree_plan(ctx, unit, seen, scope), scope)
                 for unit in node.get("units", []) for scope in [paid.copy()]]
        if not parts:
            return Plan()
        best, scope = min(parts, key=lambda p: p[0].hours)
        paid.merge(scope)
        return best
    if kind == "and":
        plan = Plan()
        for unit in node.get("units", []):
            plan.add(requirement_tree_plan(ctx, unit, seen, paid))
        return plan
    if kind == "skill":
        skill = WIKI_SKILL_NAMES.get(node["name"], node["name"])
        return paid.level(ctx, skill, int(node["level"]))
    if kind == "quest":
        title = node["name"]
        known = ctx.player.quests.get(title)
        if known is None or known.done:
            return Plan()
        plan = paid.quest(ctx, title)
        plan.uncertain |= bool(node.get("partial"))  # only part of the quest is needed
        return plan
    if kind == "achievement":
        return achievement_plan(ctx, node["name"], seen, paid)
    # "intangible": an activity or unlock the wiki describes in prose.
    content = node.get("content", "unmodelled requirement")
    return Plan(hours=DEFAULT_TEST_HOURS, guessed_hours=DEFAULT_TEST_HOURS, uncertain=True, steps=[content], needs=[content],
                unknowns=[f"unmodelled: {content} (guessed {DEFAULT_TEST_HOURS:g}h)"])


def activity_xp_hours(ctx: Context, rate, hours: float) -> float:
    """Training hours saved by the xp earned doing an activity for `hours` (activities.Rate.xp_per_hour)."""
    return sum(xp_hours_saved(ctx, skill, xp_h * hours) for skill, xp_h in rate.xp_per_hour.items())


def item_plan(ctx: Context, item: str, qty: int = 1, gather: bool = True) -> Plan | None:
    """Hours to get `qty` of an item the player lacks, or None when no source is known. An ironman makes,
    shop-buys or loots it through the gatherer (recommend/gathering.py) unless its only source is a drop;
    otherwise it's expected kills at the best drop source the player can do. `gather=False` skips the
    gatherer (tallies of many items are costed per drop only). Worked out once per item while the planning state
    stands (quests and achievements name the same items over and over: 232,000 calls on a new account)."""
    if (state := planning_state(ctx)) is None:
        return _item_plan(ctx, item, qty, gather)
    known = ctx.__dict__.setdefault("_item_plans", {})
    key = (item, qty, gather, state)
    if key not in known:
        known[key] = _item_plan(ctx, item, qty, gather)
    return _fresh(known[key])


def _item_plan(ctx: Context, item: str, qty: int, gather: bool) -> Plan | None:
    desc = item if qty == 1 else f"{qty:,} {item}"
    if gather and ctx.player.ironman and (src := ctx.gatherer.source(item)) and src.kind != "drop":
        g = ctx.gatherer.plan({item: qty})
        # Shop coins: the money pouch and group mates' purses first, the rest earned at the money-making rate.
        short, transfers = ctx.cover_coins(g.coins)
        hours = g.hours + short / gathering.COINS_PER_HOUR
        if short > 0:
            transfers.append(f"earn ~{short:,.0f} more gp for the shops (~{short / gathering.COINS_PER_HOUR:.1f}h at "
                             f"{gathering.COINS_PER_HOUR / 1e6:g}m gp/h)")
        return Plan(hours=hours, uncertain=bool(g.short), needs=[f"{desc} (~{hours:.1f}h)"],
                    calendar_hours=g.calendar_hours,
                    unknowns=[f"no source known for {', '.join(g.short)}"] if g.short else [],
                    steps=[f"make/buy {desc}: ~{hours:.1f}h"] + ["  " + s for s in g.steps + transfers])
    if found := ctx.activities.item_hours(item):
        per_drop, r = found
        hours = per_drop * qty
        return _with_levels(ctx, r, Plan(
            hours=hours, reward_hours=activity_xp_hours(ctx, r, hours), skills=set(r.xp_per_hour),
            needs=[f"{desc} from {r.source} (~{hours:.1f}h)"],
            unknowns=["kill rate estimated from gear"] if r.how.startswith("estimated") else [],
            steps=[f"get {desc} as a drop: ~{hours:.1f}h at {r.how} ({r.source})"]))
    if gather and ctx.player.ironman and ctx.gatherer.source(item) is not None:
        # A drop only the gatherer rates (a flagged estimate at scenery or a creature): its plan, not "no source".
        g = ctx.gatherer.plan({item: qty})
        if item not in g.short:
            return Plan(hours=g.hours, uncertain=True, needs=[f"{desc} (~{g.hours:.1f}h)"],
                        calendar_hours=g.calendar_hours, unknowns=[f"{item}: a flagged estimate"],
                        steps=[f"get {desc}: ~{g.hours:.1f}h"] + ["  " + s for s in g.steps])
    return None


def _with_levels(ctx: Context, r, plan: Plan) -> Plan:
    """An activity plan plus the levels its source still wants (a monster's Slayer level...), trained first."""
    for skill, level in getattr(r, "needs", {}).items():
        plan.add(skill_plan(ctx, skill, level))
    return plan


def _open_flags(a) -> list[dict]:
    return [t for t in a.requirements if t.get("kind") not in ("skill", "quest", "achievement") and not t.get("complete")]


def lore_plan(ctx: Context, name: str, desc: str) -> Plan | None:
    """A Lore achievement's flag from where it is found (lore.py): a drop under another name, Daemonheim floors, a
    visit, a shop's currency. None when the table doesn't know it and no item matches."""
    from ..mechanics import dungeoneering as dg

    a = ctx.player.achievements.get(name)
    found = lore.spec(name, desc)
    if found is None:
        if not (a and lore.is_lore(a.category) and desc):
            return None
        for item in lore.item_names(desc):
            if got := item_plan(ctx, item, gather=False):
                return _lorehound(got)
        return None
    entry, s = found
    why = s.get("why") or entry.get("why", "")
    label = desc or name
    assumed = [why] if "ASSUMED" in why else []
    if "once" in s:
        flags = _open_flags(a) if a else []
        hours = s["once"] / max(1, len(flags))
        plan = Plan(hours=hours, uncertain=bool(assumed), unknowns=assumed, needs=[label],
                    steps=[f"{label}: ~{hours:.2f}h ({why})"])
        if not flags or flags[0].get("description", "") == desc:  # levels once, with the first open flag
            for skill, level in (entry.get("levels") or {}).items():
                plan.add(skill_plan(ctx, skill, int(level)))
        return plan
    if "units" in s:
        hours = s["units"] * entry["unit_hours"]
        return Plan(hours=hours, uncertain=True, unknowns=[why], needs=[f"{label} ({s['units']} {entry['unit']})"],
                    steps=[f"{label}: {s['units']} {entry['unit']} (~{hours:.1f}h: {why})"])
    if "item" in s and "kills" in s:
        r = ctx.activities.rate(s["source"])
        if r is None or not r.per_hour:
            return None
        hours = s["kills"] / r.per_hour
        return _lorehound(_with_levels(ctx, r, Plan(
            hours=hours, reward_hours=activity_xp_hours(ctx, r, hours), skills=set(r.xp_per_hour),
            needs=[f"{s['item']} from {r.source} (~{hours:.1f}h)"],
            unknowns=["kill rate estimated from gear"] if r.how.startswith("estimated") else [],
            steps=[f"get {s['item']}: ~{s['kills']:,.0f} kills of {r.source} (~{hours:.1f}h at {r.how}; {why})"])))
    if "item" in s:
        got = item_plan(ctx, s["item"], gather=False)
        return _lorehound(got) if got else None
    if "per_kill" in s:  # a monster's roll: kills on small floors
        hours = lore.kill_hours(s)
        return Plan(hours=hours, uncertain=True, skills={"Dungeoneering"}, needs=[f"{label} (~{hours:.1f}h)"],
                    unknowns=[f"{label}: {why}", f"{lore.DG_KILLS_PER_HOUR} Daemonheim kills an hour ASSUMED"],
                    steps=[f"{label}: ~{1 / s['per_kill']:,.0f} kills on its floors (~{hours:.1f}h at "
                           f"{lore.DG_KILLS_PER_HOUR} an hour; {why})"])
    # A Daemonheim find at a floor's end: solo large floors at the Dungeoneering model's pace, their xp earned.
    share = lore.shared_share(ctx.player, s)
    floors = lore.floors_expected(s) * share
    minutes, mine = dg.floor_minutes(ctx.player)
    hours = floors * minutes / 60
    level = ctx.player.level("Dungeoneering")
    xp = floors * dg.floor_xp(level, min(int(s["floor"]), dg.highest_floor(level)))
    shared = f", its share of {lore.theme(int(s['floor']))} floors hunted with the other finds there" if share < 1 else ""
    return Plan(hours=hours, reward_hours=xp_hours_saved(ctx, "Dungeoneering", xp), skills={"Dungeoneering"},
                xp={"Dungeoneering": xp}, uncertain=True, needs=[f"{label} (~{floors:.1f} floors)"],
                unknowns=[f"{label}: {why}"] + ([] if mine else [f"{minutes:g} min a solo large floor ASSUMED"]),
                steps=[f"{label}: ~{floors:.1f} Daemonheim floors{shared} (~{hours:.1f}h, ~{xp:,.0f} Dungeoneering "
                       f"xp; {why})"])


def _lorehound(plan: Plan) -> Plan:
    plan.uncertain = True
    plan.unknowns = plan.unknowns + [lore.LOREHOUND_NOTE]
    return plan


def tally_plan(ctx: Context, name: str, t: dict, many: bool = False) -> Plan:
    """Cost of a tally/flag test: from the activity it counts when we can tell (recommend/activities.py),
    or the item it names (made, bought or looted: recommend/gathering.py), else a generous guess (at
    least DEFAULT_TEST_HOURS, so unknown activities don't look free; `many` = one of a long list of
    small things, like music tracks, guessed at LIST_ITEM_HOURS each)."""
    total, current = t.get("totalValue") or 0, t.get("currentValue") or 0
    remaining = max(0, total - current) or 1
    desc = t.get("description") or ""
    acts = ctx.activities
    faction = next((f for f, a in FACTION_ACHIEVEMENTS.items() if a == name), None)
    if faction and total > 1:
        hours = remaining / BEST_REP_PER_HOUR
        return Plan(hours=hours, uncertain=True, needs=[f"{remaining:,.0f} {faction} reputation (~{hours:.0f}h)"],
                    unknowns=["reputation is daily-capped: calendar time is longer"], steps=[
            f"{remaining:,.0f} more {faction} reputation: ~{hours:.0f}h at soul obelisks (~{BEST_REP_PER_HOUR:,}/h, "
            "daily-capped), less whatever skilling in the district earns on the way"])
    if name in respect.ACHIEVEMENTS and desc in respect.PRICES:
        return respect_plan(ctx, desc)
    if (got := lore_plan(ctx, name, desc)) is not None:
        return got
    if desc and (got := item_plan(ctx, desc, gather=total <= 1)):
        return got
    wiki_desc = ctx.achievement_descriptions.get(name, "")
    if total > 1 and wiki_desc and (r := acts.source_in(wiki_desc)):
        hours = remaining / r.per_hour
        return _with_levels(ctx, r, Plan(
            hours=hours, reward_hours=activity_xp_hours(ctx, r, hours), skills=set(r.xp_per_hour),
            needs=[f"{remaining:,} more at {r.source} (~{hours:.1f}h)"],
            unknowns=["kill rate estimated from gear"] if r.how.startswith("estimated") else [],
            steps=[f"{remaining:,} more at {r.source} (~{r.per_hour:,.0f}/h via {r.how}, ~{hours:.1f}h)"]))
    if many and total <= 1:
        hours, how = LIST_ITEM_HOURS, "list entry"
    elif total > 1:
        hours, how = max(DEFAULT_TEST_HOURS, remaining * DEFAULT_SECONDS_PER_TALLY_UNIT / 3600), "per-unit guess"
    else:
        hours, how = guess_hours(ctx, name)
    # The game's test often has no description; the wiki's achievement description says what it is.
    label = desc or (f"{wiki_desc} ({current:,}/{total:,})" if wiki_desc and total > 1 else wiki_desc) \
        or (f"tally {current:,}/{total:,}" if total > 1 else "requirement flag")
    return Plan(hours=hours, guessed_hours=hours, uncertain=True, steps=[label], needs=[label],
                unknowns=[f"no rate for \"{label}\" (guessed {hours:.1f}h, {how})"])


def nested(name: str, plan: Plan) -> Plan:
    """A prerequisite achievement's plan with its needs folded into one line ("Abyssal Valet: 93 Summoning")."""
    if plan.needs:
        plan.needs = [f"{name}: " + "; ".join(plan.needs)]
    elif plan.hours:
        plan.needs = [name]
    return plan


def respect_plan(ctx: Context, reward: str) -> Plan:
    """One Artisans' Workshop reward: its respect as Smithing xp earned at the workshop's anvils (respect.py). The
    xp is training the player keeps, so it comes off as earned xp."""
    p = ctx.player
    price = respect.PRICES[reward]
    have = respect.held(p)
    # The balance is one pot for every open reward: each plan takes it off its own price (like currency balances).
    percent = max(0.0, price - (have or 0.0))
    xp = respect.xp_for(p, percent)
    hours = xp / max(1.0, ctx.cost.rate("Smithing", p.level("Smithing")))
    shield = f" ({respect.SHIELD} worn: +5%)" if respect.bonus(p) > 1 else ""
    if have is None:
        unknowns = ["respect held isn't exported: counted from 0; it caps at 100%, so spend it as it fills"]
        held_note = ""
    else:
        unknowns = []
        held_note = f", {min(have, price):g}% of it held"
    if percent <= 0:
        return Plan(hours=0.0, skills={"Smithing"}, needs=[f"{reward}: buy it from Egil ({price}% respect, held)"],
                    steps=[f"{reward}: buy it from Egil for {price}% respect (you hold {have:g}%)"])
    return Plan(hours=hours, reward_hours=xp_hours_saved(ctx, "Smithing", xp), skills={"Smithing"},
                uncertain=have is None, needs=[f"{reward}: {price}% Artisans' Workshop respect{held_note} (~{hours:.1f}h of smithing there)"],
                unknowns=unknowns,
                steps=[f"{reward}: {percent:g}% more respect = {xp:,.0f} Smithing xp from equipment finished at the "
                       f"Artisans' Workshop anvils{shield}, then buy it from Egil"])


def blessings_plan(ctx: Context) -> Plan:
    """The Shrine of the Spirit Wolves' unlocks: Blessings of the Wolf still short of 5,000, one per pouch infused
    at the Shrine of Inanna, at the cheapest pouch to make there (blessings.py)."""
    have = blessings.known_blessings(ctx.player)
    left = blessings.TOTAL - have
    pouch = blessings.cheapest_pouch(ctx)
    nxt = blessings.next_unlock(have)
    exported = blessings.exported_blessings(ctx.player)
    if exported is None:
        unknowns = ["the Blessings balance isn't exported: counted from the last reward unlocked (up to 599 more held)"]
    elif exported < blessings.proven_blessings(ctx.player):
        unknowns = [f"the exported Blessings ({exported:,}) are below an unlocked reward's threshold: rewards may "
                    "spend them, which this plan doesn't model"]
    else:
        unknowns = []
    if left <= 0:
        return Plan()
    if pouch is None:
        hours = left * DEFAULT_SECONDS_PER_TALLY_UNIT / 3600
        return Plan(hours=hours, guessed_hours=hours, uncertain=True, skills={"Summoning"},
                    needs=[f"{left:,} more pouches infused at the Shrine of Inanna"],
                    unknowns=unknowns + ["no pouch with a costed chain: per-unit guess"])
    name, each = pouch
    hours = left * each
    need = f"{left:,} more pouches infused at the Shrine of Inanna (~{hours:.1f}h as {name})"
    steps = [f"infuse {left:,} more pouches at the Shrine of Inanna's empowered obelisk for {left:,} Blessings of the "
             f"Wolf ({have:,} of {blessings.TOTAL:,} {'held' if exported is not None else 'proven'}): cheapest is {name}, ~{each * 60:.2f} min each with its "
             "materials, after swapping the pouches back for 70% of their shards",
             "any pouch infused there counts: Summoning training and pouches made to disassemble too"]
    if nxt:
        steps.append(f"next unlock: {nxt[0]} in {nxt[1]:,} pouches")
    return Plan(hours=hours, uncertain=bool(unknowns), skills={"Summoning"}, needs=[need], unknowns=unknowns, steps=steps)


def _oasis_loop(ctx: Context, loops, per_hour, left: float):
    """The Het's Oasis loop that earns `left` units (pieces of Het, whirligigs caught) cheapest, its levels paid and
    the xp it earns taken off (valued only up to the last level an open unlock needs): (loop, level plan, hours,
    hours its xp saves), or None when no loop earns any."""
    p = ctx.player
    goals = goal_levels(ctx)

    def useful(skill: str, xp: float) -> float:
        goal = goals.get(skill)
        if not goal or skill not in p.skills:
            return 0.0
        return xp_hours_saved(ctx, skill, min(xp, max(0, xp_at(skill, goal) - p.skills[skill].xp)))

    best = None
    for loop in loops:
        if per_hour(loop) <= 0:
            continue
        scope, level = Paid(), Plan()
        for skill, lv in loop.levels.items():
            level.add(scope.level(ctx, skill, lv))
        hours = left / per_hour(loop)
        saved = sum(useful(skill, xp * hours) for skill, xp in loop.xp.items())
        net = level.hours + hours - saved
        if best is None or net < best[0]:
            best = (net, loop, level, hours, saved)
    return best[1:] if best else None


def _oasis_plan(ctx: Context, loop, level: Plan, hours: float, saved: float) -> Plan:
    plan = Plan(needs_membership=True, uncertain=True)
    plan.add(level)
    plan.hours += hours
    plan.guessed_hours += hours
    plan.reward_hours += saved
    plan.skills |= set(loop.xp)
    return plan


def _xp_text(loop, hours: float) -> str:
    return ", ".join(f"{xp * hours:,.0f} {skill} xp" for skill, xp in loop.xp.items())


def het_statue_plan(ctx: Context) -> Plan:
    """Rebuilding the Statue of Het ("God of the Grind"): the pieces of Het still to earn, at the oasis loop that
    costs least once its levels and the xp it earns are counted (hets_oasis.py)."""
    p = ctx.player
    prog = hets_oasis.progress(p)
    if prog.whole:
        return Plan()
    left = prog.left
    unknowns = []
    if prog.steps is None:
        unknowns.append(f"the statue's repair step isn't exported (an exporter before manifest f9a83206): counted as "
                        f"none of the {hets_oasis.STEPS} done, so up to {hets_oasis.TOTAL - hets_oasis.PER_STEP:,} "
                        "pieces too many")
    have = (f"{hets_oasis.PER_STEP * (prog.steps or 0)} placed" if prog.steps is not None else "steps unknown") \
        + f", {prog.held} held"
    loops = hets_oasis.loops(p)
    best = _oasis_loop(ctx, loops, lambda x: x.pieces_per_hour, left)
    if best is None:
        hours = left * DEFAULT_SECONDS_PER_TALLY_UNIT / 3600
        return Plan(hours=hours, guessed_hours=hours, uncertain=True, needs_membership=True,
                    needs=[f"{left} more pieces of Het ({have})"],
                    unknowns=unknowns + ["no oasis activity rated: per-piece guess"])
    loop, level, hours, saved = best
    plan = _oasis_plan(ctx, loop, level, hours, saved)
    plan.needs.append(f"{left} more pieces of Het ({have}): ~{hours:.1f}h {loop.name}, "
                      f"~{loop.pieces_per_hour:.1f} an hour")
    plan.unknowns += unknowns + [
        f"pieces of Het: the wiki gives no chance, only 'Uncommon'; ASSUMED 1 in {1 / hets_oasis.roll_chance():.0f} "
        f"per Agility obstacle, crocodile trip or bush harvested, {hets_oasis.PER_DROP:g} a drop; luck of tier 2+ "
        "raises it by an unpublished amount"]
    plan.steps += [f"earn {left} pieces of Het by {loop.name} (~{loop.pieces_per_hour:.1f} an hour, ~{hours:.1f}h, "
                   f"{_xp_text(loop, hours)} on the way)"] + [f"  {h}" for h in loop.how]
    if loop.catches:
        plan.steps.append(f"  {loop.catches * hours:,.0f} whirligigs caught on the way: they count toward Dundee's "
                          "Crocodile Upgrades (The Crocodile Hunter at 3,000, The Golden Crocodile Hunter at 5,000)")
    for alt in sorted((x for x in loops if x is not loop), key=lambda x: -x.pieces_per_hour)[:2]:
        plan.steps.append(f"or {alt.name}: ~{alt.pieces_per_hour:.1f} pieces an hour (~{left / alt.pieces_per_hour:.1f}h)")
    plan.steps += [f"repair the statue in {hets_oasis.STEPS} steps of {hets_oasis.PER_STEP} ("
                   + ", ".join(hets_oasis.STEP_NAMES) + "): +10% xp skilling at the oasis (the Blessing of Het)",
                   f"complete {hets_oasis.ACHIEVEMENT}"]
    a = p.achievements.get(hets_oasis.ACHIEVEMENT)
    plan.runescore += a.runescore if a else 0
    return plan


def dundee_plan(ctx: Context, name: str) -> Plan:
    """Dundee's Crocodile Upgrades ("The Crocodile Hunter", "The Golden Crocodile Hunter"): the whirligigs still to
    catch, at the oasis whirligig loop that costs least net of its levels and xp, then each upgrade bought by hand."""
    p = ctx.player
    target = hets_oasis.DUNDEE[name]
    a = p.achievements.get(name)
    if a is not None and a.completed:
        return Plan()
    wanted = [u for u, (at, _) in hets_oasis.UPGRADES.items() if at <= target and not hets_oasis.owned(p, u)]
    count, exported = hets_oasis.caught(p)
    left = max(0, target - count)
    unknowns = [] if exported else [
        f"whirligigs caught aren't exported (an exporter before manifest f9a83206): counted as {count:,}, the "
        "dearest upgrade bought"]
    plan = Plan(needs_membership=True)
    if left:
        best = _oasis_loop(ctx, hets_oasis.whirligig_loops(p), lambda x: x.catches, left)
        if best is None:
            hours = left * DEFAULT_SECONDS_PER_TALLY_UNIT / 3600
            return Plan(hours=hours, guessed_hours=hours, uncertain=True, needs_membership=True,
                        needs=[f"{left:,} more whirligigs caught"], unknowns=unknowns + ["no whirligig loop rated"])
        loop, level, hours, saved = best
        plan = _oasis_plan(ctx, loop, level, hours, saved)
        plan.needs.append(f"{left:,} more whirligigs caught ({count:,} of {target:,}): ~{hours:.1f}h {loop.name}, "
                          f"~{loop.catches:,.0f} an hour")
        plan.unknowns += ["crocodile trips ASSUMED 7 s each with every stack taken; catch failures not modelled"]
        plan.steps += [f"catch {left:,} more whirligigs by {loop.name} (~{hours:.1f}h, {_xp_text(loop, hours)})"]
        plan.steps += [f"  {h}" for h in loop.how]
        if loop.rolls:
            plan.steps.append(f"  pieces of Het on the way: ~{loop.pieces_per_hour * hours:.0f} (ASSUMED rate) toward "
                              "the Statue of Het")
    plan.unknowns = unknowns + plan.unknowns
    plan.uncertain = plan.uncertain or bool(unknowns)
    for u in wanted:
        plan.steps.append(f"buy {u} from Dundee's shop (unlocked at {hets_oasis.UPGRADES[u][0]:,} caught; not automatic)")
    plan.runescore += a.runescore if a else 0
    return plan


def favour_plan(ctx: Context, name: str) -> Plan:
    """The Garden of Kharid's achievements: Sydekix's unlocks still to buy, the favour for them earned by herb runs
    (garden_of_kharid.py), the Farming levels the unlocks want paid first."""
    gk = garden_of_kharid
    p = ctx.player
    a = p.achievements.get(name)
    if a is not None and a.completed:
        return Plan()
    buys = gk.purchases(p, name)
    if not buys:
        return Plan()
    plan = Plan(needs_membership=True)
    scope = Paid()
    for lv in sorted({b.level for b in buys} | {gk.MIN_LEVEL}):
        plan.add(scope.level(ctx, "Farming", lv))
    parts = gk.stretches(ctx, name)
    total = sum(b.favour for b in buys)
    held = gk.balance(p)
    if any(s.choice is None for s in parts):
        hours = max(0, total - held) * DEFAULT_SECONDS_PER_TALLY_UNIT / 3600 / 100
        plan.hours += hours
        plan.guessed_hours += hours
        plan.uncertain = True
        plan.needs.append(f"{max(0, total - held):,} Crux Eqal favour")
        plan.unknowns.append("no herb seed the gatherer sources: favour guessed")
        return plan
    goals = goal_levels(ctx)
    goal = goals.get("Farming")
    farming_xp = sum(s.xp for s in parts)
    useful = 0.0
    if goal and "Farming" in p.skills:
        useful = xp_hours_saved(ctx, "Farming", min(farming_xp, max(0, xp_at("Farming", goal) - p.skills["Farming"].xp)))
    hours = sum(s.hours for s in parts)
    runs = sum(s.runs for s in parts)
    grow = gk.SPEEDY_MINUTES if gk.owned(p, "Speedy Growth") else gk.GROW_MINUTES
    plan.hours += hours
    plan.reward_hours += useful
    plan.calendar_hours = max(plan.calendar_hours, runs * grow / 60)
    plan.skills |= {"Farming"}
    plan.needs.append(f"{max(0, total - held):,} more Crux Eqal favour ({held:,} held): ~{runs:.0f} herb runs, "
                      f"~{hours:.1f}h")
    for s in parts:
        c = s.choice
        plan.steps.append(f"{s.favour:,.0f} favour at {s.seeds_a_patch} seed{'s' if s.seeds_a_patch > 1 else ''} a "
                          f"patch: ~{s.runs:.1f} runs of {c.seed} ({c.favour:g} favour a seed, ~{c.hours * 3600:.0f} s "
                          f"to get a seed), ~{s.hours:.1f}h; then buy {', '.join(s.buys)}"
                          + (f" ({c.note})" if c.note else ""))
    plan.steps.append(f"{farming_xp:,.0f} Farming xp on the way; the herbs aren't counted")
    plan.unknowns.append(f"herb runs: patches and minutes a run are the planner's assumptions; {grow} min growth "
                         "between runs is calendar time")
    if any(s.choice.note for s in parts):
        plan.uncertain = True
    plan.runescore += a.runescore if a else 0
    return plan


@dataclass
class Paid:
    """What an achievement's plan has already counted, so its parts don't count it again: a set of four boss feats
    each wanting the same two quests and the same combat level paid for them four times."""
    quests: set[str] = field(default_factory=set)
    levels: dict[str, int] = field(default_factory=dict)

    def copy(self) -> "Paid":
        return Paid(set(self.quests), dict(self.levels))

    def merge(self, other: "Paid") -> None:
        self.quests |= other.quests
        for skill, level in other.levels.items():
            self.levels[skill] = max(self.levels.get(skill, 0), level)

    def level(self, ctx: Context, skill: str, level: int) -> Plan:
        """skill_plan less what a lower level already counted cost."""
        had = self.levels.get(skill, 0)
        if had >= level:
            return Plan()
        plan = skill_plan(ctx, skill, level)
        if had > ctx.player.level(skill):
            before = skill_plan(ctx, skill, had)
            plan.hours = max(0.0, plan.hours - before.hours)
            plan.skill_hours = max(0.0, plan.skill_hours - before.skill_hours)
            plan.needs = [f"{level} {skill} ({had} counted above, ~{plan.hours:.1f}h more)"]
        self.levels[skill] = level
        return plan

    def quest(self, ctx: Context, title: str) -> Plan:
        """quest_plan less the quests of its chain already counted."""
        bundle = [t for t in quest_bundle(ctx, title) if t not in self.quests]
        self.quests.update(bundle)
        return quests_plan(ctx, bundle) if bundle else Plan()


def achievement_plan(ctx: Context, name: str, _seen: set[str] | None = None, _paid: Paid | None = None) -> Plan:
    """Cost of completing an achievement from its exported requirement tests.

    Tests in the same group are all needed; the achievement needs `required_groups` of its
    groups, so we take the cheapest ones. Quests and levels are counted once across its parts (Paid); where only
    some tests or groups are needed, each is costed on its own and only the ones kept count as paid.
    """
    seen = _seen or set()
    paid = _paid if _paid is not None else Paid()
    a = ctx.player.achievements.get(name)
    if a is None or a.completed:
        return Plan()
    if name in seen:
        return Plan(uncertain=True, unknowns=[f"{name} requires itself (circular requirement data)"])
    seen = seen | {name}
    if name == blessings.ACHIEVEMENT:
        return blessings_plan(ctx)
    if name == hets_oasis.ACHIEVEMENT:
        return het_statue_plan(ctx)
    if name in hets_oasis.DUNDEE:
        return dundee_plan(ctx, name)
    if name in garden_of_kharid.ACHIEVEMENTS:
        return favour_plan(ctx, name)

    # Tests by group: the plans of the ones still open, and how many already pass. A group may need
    # only some of its tests (a.group_needs: "any 3 of these 10"), so the cheapest open ones fill the gap.
    by_group: dict[int, list[dict]] = {}
    for t in a.requirements:
        by_group.setdefault(t.get("group", 0), []).append(t)
    some_groups = bool(a.required_groups) and a.required_groups < len(by_group)

    def test_plan(t: dict, scope: Paid) -> Plan:
        kind = t.get("kind")
        if kind == "skill":
            names = [SKILLTYPE_TO_NAME.get(s, s) for s in t.get("skills", [])]
            if len(names) == 1:
                return scope.level(ctx, names[0], t.get("totalLevels", 0))
            return total_level_plan(ctx, names, t.get("totalLevels", 0))
        if kind == "quest" and t.get("quest"):
            return scope.quest(ctx, t["quest"])
        if kind == "achievement" and t.get("achievement"):
            return nested(t["achievement"], achievement_plan(ctx, t["achievement"], seen, scope))
        return tally_plan(ctx, name, t)

    groups: dict[int, tuple[Plan, Paid]] = {}
    for g, tests in by_group.items():
        open_tests = [t for t in tests if not t.get("complete")]
        need = a.group_needs.get(g)
        left = None if need is None else max(0, need - (len(tests) - len(open_tests)))
        some_tests = left is not None and left < len(open_tests)
        base = paid.copy() if some_groups else paid
        costed = []
        for t in open_tests:
            scope = base.copy() if some_tests else base
            costed.append((test_plan(t, scope), scope))
        if some_tests:
            costed = sorted(costed, key=lambda c: c[0].hours)[:left]
            for _, scope in costed:
                base.merge(scope)
        total = Plan()
        for pl, _ in costed:
            total.add(pl)
        groups[g] = (total, base)

    plan = Plan()
    # The game often gates an achievement on a single flag ("re-enact an event at the museum")
    # and leaves the skill/quest requirements implicit; the wiki lists them.
    gated_by_flags_only = not any(t.get("kind") in ("skill", "quest", "achievement") for t in a.requirements)
    if gated_by_flags_only and ctx.achievement_reqs and name in ctx.achievement_reqs:
        plan.add(requirement_tree_plan(ctx, ctx.achievement_reqs[name], seen, paid))
    chosen = sorted(groups.values(), key=lambda g: g[0].hours)[: a.required_groups or len(groups)]
    for g, scope in chosen:
        plan.add(g)
        if some_groups:
            paid.merge(scope)
    # A boss's feats want the levels its fight does (the game's tests only say "do it").
    category = a.category or ""
    if category.startswith("Combat / "):
        from .. import drops

        for skill, level in drops.fight_needs(ctx.player, category.split(" / ", 1)[1]).items():
            fight = paid.level(ctx, skill, level)
            if fight.hours:
                fight.unknowns.append(f"{level} {skill} for the fight is ASSUMED from the boss's own levels")
                plan.uncertain = True
            plan.add(fight)
    plan.reward_hours += reward_hours(ctx, achievement_xp().get(name))[0]  # task-set lamps
    if not a.requirements:
        # We know nothing about what it takes; assume a generic activity.
        guess, how = guess_hours(ctx, name)
        plan.hours += guess * (1.0 - (a.progress or 0.0))
        plan.guessed_hours += guess * (1.0 - (a.progress or 0.0))
        plan.uncertain = True
        desc = ctx.achievement_descriptions.get(name, "")
        plan.needs.append(desc or name)
        plan.unknowns.append(f"no requirement data for {name} (guessed {guess:.1f}h, {how})")
    plan.runescore += a.runescore
    plan.steps.append(f"complete {name}")
    return plan
