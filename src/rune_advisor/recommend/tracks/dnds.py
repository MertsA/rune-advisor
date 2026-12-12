"""Distractions & Diversions worth turning up for: one completion of a daily, weekly or monthly D&D (dnd.rewards: xp
in fixed skills, choice xp, items) is worth the training it replaces toward something the skill still unlocks
(free_xp.training_hours with plans.goal_levels, weighted by [skill_weights]) plus the gathering time of items other
plans are short of, less the time the D&D itself takes. (The reset tokens that bought extra completions were removed
from the game on 2026-11-23; their track is retired.)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ...dnd import CADENCES, Reward, rewards, rules
from ...drops import SUMMONING_CHARMS
from ...xp import level_cap, xp_at
from ..base import Candidate, Context
from ..plans import goal_levels
from .free_xp import PASSIVE_SKILLS, training_hours

REFERENCE_XP = 50_000.0  # hours per xp are measured on this much xp (a lamp's worth) and scaled


@dataclass
class Valued:
    reward: Reward
    hours: float  # training (and gathering) hours one reset saves
    lines: list[str]

    @property
    def net(self) -> float:
        """Hours saved less the time the D&D takes: what a token is worth here."""
        return self.hours - self.reward.minutes / 60


class Valuer:
    """Hours one xp saves per skill, memoised: training_hours runs a level plan per skill, so it is called once
    per skill at a reference xp and scaled (xp past the skill's goal is worth nothing, as in training_hours)."""

    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.p = ctx.player
        self.goals = goal_levels(ctx)
        self.weights = getattr(ctx, "skill_weights", None) or {}
        self._rate: dict[str, float] = {}
        self._needs: dict[str, str] | None = None

    def room(self, skill: str) -> float:
        if skill not in self.goals or skill in PASSIVE_SKILLS:
            return 0.0
        cap = min(level_cap(skill, self.p.members), self.goals[skill])
        return max(0.0, xp_at(skill, cap) - self.p.xp(skill))

    def rate(self, skill: str) -> float:
        """Weighted hours saved per xp of `skill` (0 when nothing is left to unlock before 120)."""
        if skill not in self._rate:
            room = self.room(skill)
            ref = min(REFERENCE_XP, room)
            self._rate[skill] = (training_hours(self.ctx, skill, ref, self.goals) / ref if ref > 0 else 0.0) * self.weights.get(skill, 1.0)
        return self._rate[skill]

    def saved(self, skill: str, xp: float) -> float:
        return min(xp, self.room(skill)) * self.rate(skill)

    def _choice_hours(self, c) -> float:
        p = self.p
        return max((self.saved(s, c.units * c.xp(p.skills[s].level)) for s in p.skills
                    if p.skills[s].level >= c.min_level and s not in PASSIVE_SKILLS and (c.skills is None or s in c.skills)),
                   default=0.0) + sum(self.saved(s, xp) for s, xp in c.with_xp.items())

    @property
    def needs(self) -> dict[str, str]:
        if self._needs is None:
            self._needs = self.ctx.needs()
        return self._needs

    def value(self, r: Reward) -> Valued:
        p = self.p
        hours, lines = 0.0, []
        for skill, xp in sorted(r.xp.items(), key=lambda kv: -kv[1]):
            h = self.saved(skill, xp)
            hours += h
            lines.append(f"{xp:,.0f} {skill} xp ({h * 60:.0f} min of work)" if h > 0 else f"{xp:,.0f} {skill} xp (nothing left to unlock)")
        families = [c for c in r.choice if c.forgone]  # one session makes one kind of effigy: the better family counts
        for c in r.choice:
            if c.forgone and len(families) > 1 and c is not max(families, key=self._choice_hours):
                continue
            options = [s for s in p.skills if p.skills[s].level >= c.min_level and s not in PASSIVE_SKILLS
                       and (c.skills is None or s in c.skills)]
            if not options:
                continue
            for skill, xp in c.with_xp.items():
                h = self.saved(skill, xp)
                hours += h
                lines.append(f"{xp:,.0f} {skill} xp in the session ({h * 60:.0f} min of work)" if h > 0
                             else f"{xp:,.0f} {skill} xp in the session (nothing left to unlock)")
            scored = {s: self.saved(s, c.units * c.xp(p.skills[s].level)) for s in options}
            best = max(options, key=lambda s: scored[s])
            hours += scored[best]
            xp = c.units * c.xp(p.skills[best].level)
            lines.append(f"{c.what}: {xp:,.0f} {best} xp ({scored[best] * 60:.0f} min of work)" if scored[best] > 0
                         else f"{c.what}: {xp:,.0f} xp, no skill with an unlock left")
            if c.forgone and scored[best] > 0:
                # What the urns would have paid: in the skill among these where that xp is worth least (a skill
                # with nothing left to unlock costs nothing to fill in, the user's own use: fill on Mining).
                lost = min(self.saved(s, c.units * c.forgone) for s in options)
                hours -= min(lost, scored[best])
                if lost > 0:
                    lines.append(f"less the urn xp given up while they fill ({min(lost, scored[best]) * 60:.0f} min of work)")
        for item, qty in r.items.items():
            if item in self.needs and (g := self.ctx.gatherer.complete_source(item)):
                h = qty * self.ctx.gatherer.net_cost(g)
                hours += h
                lines.append(f"~{qty:g} {item} ({h * 60:.0f} min of gathering: {self.needs[item]})")
        if r.charm_buff_minutes and any(ch in self.needs for ch in SUMMONING_CHARMS):
            h = 2 * r.charm_buff_minutes / 60  # triple drops: 40 min yield what 120 min would
            hours += h
            lines.append(f"triple charms for {r.charm_buff_minutes:.0f} min (~{h * 60:.0f} min of charm farming saved, if your plans farm that long)")
        return Valued(r, hours, lines)


EVERY = {"daily": "every day", "weekly": "every week (resets Wednesday)", "monthly": "every month"}
PER_WEEK = {"daily": 7.0, "weekly": 1.0, "monthly": 12 / 52}


ALWAYS_LISTED = {"Tears of Guthix", "Skeletal Horror", "Wisps of the Grove", "Effigy Incubator"}


class _Dnds:
    """The Distractions & Diversions worth turning up for: each one's completion valued (Valuer), offered when it saves more of the player's planned work than it
    takes to play. Whether it has already been done this period isn't in the export."""
    name = "dnds"
    description = "Distractions & Diversions worth doing each day, week or month: the planned work one saves against its own time"

    def candidates(self, ctx: Context, today: date | None = None) -> list[Candidate]:
        if not ctx.player.members:
            return []
        data = rules()
        valuer = Valuer(ctx)
        out = []
        for r in rewards(ctx.player):
            v = valuer.value(r)
            # The significant ones are listed whatever the sums say (the user, 2026-12-03): their worth isn't all
            # in what the planner models (Skeletal Horror's clue).
            if r.blocked or (v.net <= 0 and r.dnd not in ALWAYS_LISTED):
                continue
            weekly = v.net * PER_WEEK[r.cadence]
            details = [*v.lines, f"comes round {EVERY[r.cadence]}: ~{weekly:.1f}h a week net when never missed",
                       *(f"assumes {a}" for a in r.assumptions), *r.notes]
            unknowns = ["the export doesn't say whether it is already done this " + {"daily": "day", "weekly": "week",
                                                                                        "monthly": "month"}[r.cadence],
                        "its duration is an assumption"]
            if r.players > 1:
                unknowns.append(f"needs {r.players}+ players")
            out.append(Candidate(
                track=self.name, title=f"Do {r.dnd} ({r.cadence})", value=round(v.hours, 2), unit="h saved",
                cost_hours=round(r.minutes / 60, 2), uncertain=True, details=details,
                why=f"~{v.hours * 60:.0f} min of your plans' work for ~{r.minutes:.0f} min, {EVERY[r.cadence]}"
                    + ("" if v.net > 0 else " (listed anyway: one of the D&Ds worth keeping up)"),
                needs=[f"{r.dnd} (~{r.minutes:.0f} min)"], unknowns=unknowns, skills=set(r.xp)))
        skipped = [n for c in CADENCES for n in data.get("not_valued", {}) if n in data["dnds"].get(c, [])]
        if out and skipped:
            out[0].details.append("not valued: " + ", ".join(skipped))
        return sorted(out, key=lambda c: -(c.value - c.cost_hours))


DndsTrack = _Dnds()
