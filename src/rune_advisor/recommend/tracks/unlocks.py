"""Account unlocks the player lacks (unlocks.py): one-off quests, task sets, levels and shop buys that pay back for
the rest of the account.

Cost: the levels, quests (with their own chains), task set and purchase, net of the xp they earn (Plan.net_hours).
Value, in hours:
- measured where the planner models what the unlock does: the player's training to their goal levels
  (plans.goal_levels) planned again with the unlock in hand, as the scrolls and fort tracks do; full Slayer points
  are measured against the Slayer points the tool belt still wants;
- plus `Unlock.weight` x `Context.unlock_value_hours` (rune_advisor.toml; `[unlock_values]` overrides one unlock's
  hours by its key) for what no model covers: an inherent value the user sets, not a measurement, and the entry's
  reason says which part is which.
"""

from __future__ import annotations

import dataclasses
import math

from ... import currencies, recipe_unlocks, unlocks
from .. import gathering
from ..base import Candidate, Context
from ..plans import Plan, achievement_plan, goal_levels, quest_bundle, quests_plan, skill_plan, xp_hours_saved

SHOP_TRIP_HOURS = 2 / 60


def what_if(ctx: Context, u: unlocks.Unlock, levels_only: bool = False) -> Context:
    """The context with the unlock in hand: a player copy and fresh planner caches (tracks/scrolls.what_if).
    `levels_only`: at the levels it needs but without it (the context itself when the player has them)."""
    player = unlocks.with_levels(ctx.player, u) if levels_only else unlocks.grant(ctx.player, u)
    if player is None:
        return ctx
    cost = ctx.build_cost(player) if ctx.build_cost else ctx.cost
    return dataclasses.replace(ctx, player=player, cost=cost, _needs=None, _gatherer=None, _finding_needs=False,
                               _activities=None, _urn_options={}, _urn_xp={})


def saved_hours(ctx: Context, u: unlocks.Unlock, goals: dict[str, int]) -> tuple[float, list[str]]:
    """Hours the unlock takes off the planned training of the skills it touches, and a line per skill."""
    total, lines, alt, base = 0.0, [], None, None
    for skill in u.affects:
        target = goals.get(skill)
        if not target or ctx.player.level(skill) >= target:
            continue
        alt, base = alt or what_if(ctx, u), base or what_if(ctx, u, levels_only=True)
        before, after = base.level_plan(skill, target).hours, alt.level_plan(skill, target).hours
        if before - after > 0.05:
            total += before - after
            lines.append(f"{skill} {target}: {before:.1f}h -> {after:.1f}h")
    return total, lines


def slayer_points_saved(ctx: Context) -> tuple[float, list[str]]:
    """Hours full Slayer points save on the Slayer points the tool belt's open unlocks still cost."""
    from .toolbelt import currency_unlocks

    now = sum(hours for _, skill, what, hours in currency_unlocks(ctx) if "Slayer points" in what)
    if now <= 0:
        return 0.0, []
    return now / 2, [f"Slayer points for the tool belt: {now:.1f}h -> {now / 2:.1f}h of tasks"]


def purchase_plan(ctx: Context, u: unlocks.Unlock) -> Plan:
    price, currency = u.buy
    p = ctx.player
    if currency == unlocks.COINS:
        short, transfers = ctx.cover_coins(price)
        hours = max(0.0, short) / gathering.COINS_PER_HOUR
        return Plan(hours=SHOP_TRIP_HOURS + hours, steps=[*transfers, f"buy it for {price:,} coins"],
                    needs=[f"{price:,} coins" + (f" (~{hours:.1f}h of money making)" if hours > 0.05 else "")])
    balance = None if u.threshold else p.currencies.get(currency)
    short = price - (balance or 0)
    plan = Plan(hours=SHOP_TRIP_HOURS, steps=[f"buy it for {price:,} {currency}" if not u.threshold
                                              else f"buy it once {price:,} more {currency} are earned"])
    if short <= 0:
        plan.needs.append(f"spend {price:,} {currency} (you have {balance:,})")
        return plan
    earn = currencies.earning(ctx, currency)
    if earn is None:
        plan.add(Plan(hours=1.0, guessed_hours=1.0, uncertain=True, needs=[f"{short:,} {currency}"],
                      unknowns=[f"no rate for {currency} (guessed 1h)"]))
        return plan
    unknown = (f"your {currency} aren't exported: the step from the last threshold is costed (assumes you hold "
               f"just that much)" if u.threshold else f"your {currency} aren't exported: costed from 0")
    # The xp earned on the way (Livid Farm's Magic, Farming...; Reaper tasks' Slayer) saves training like a quest's.
    xp = {s: short * v for s, v in earn[2].items()}
    plan.add(Plan(hours=short * earn[0], needs=[f"{short:,} more {currency} ({earn[1]}, ~{short * earn[0]:.1f}h)"],
                  unknowns=[] if balance is not None else [unknown], xp=xp,
                  reward_hours=sum(xp_hours_saved(ctx, s, v) for s, v in xp.items())))
    if xp:
        plan.steps.append("earning them gives ~" + ", ".join(f"{v:,.0f} {s}" for s, v in
                                                            sorted(xp.items(), key=lambda kv: -kv[1])) + " xp")
    # What earning them uses up (Livid Farm's astral and nature runes), from the gatherer like a made item's inputs.
    inputs = currencies.earning_inputs(ctx, currency) or {}
    used = {item: math.ceil(short * per) for item, per in inputs.get("materials", {}).items()}
    if used:
        held = {item: p.holdings.get(item, 0) for item in used}
        plan.steps.append("uses " + ", ".join(f"{n:,} {item} (have {held[item]:,})" for item, n in used.items()))
        if missing := {item: n - held[item] for item, n in used.items() if n > held[item]}:
            g = ctx.gatherer.plan(missing)  # the gatherer takes what is still to get, not the whole need
            plan.add(Plan(hours=g.hours, steps=list(g.steps), calendar_hours=g.calendar_hours,
                          needs=[f"{n:,} more {item}" for item, n in missing.items()],
                          uncertain=bool(g.short), unknowns=[f"no source for {i}" for i in g.short]))
    return plan


def unlock_plan(ctx: Context, u: unlocks.Unlock) -> Plan:
    plan = Plan()
    for skill, level in u.levels.items():
        plan.add(skill_plan(ctx, skill, level))
    titles: list[str] = []
    for q in u.quests:
        known = ctx.player.quests.get(q)
        if known is None or not known.done:
            titles += [t for t in quest_bundle(ctx, q) if t not in titles]
    if titles:
        plan.add(quests_plan(ctx, titles))
    if u.achievement:
        plan.add(achievement_plan(ctx, u.achievement))
    if u.buy:
        plan.add(purchase_plan(ctx, u))
    if u.recipe:  # the Recipe Shop's coins, and a page recipe's unreadable pages
        coins, items = recipe_unlocks.cost(ctx.player, u.recipe)
        if coins:
            plan.add(purchase_plan(ctx, dataclasses.replace(u, buy=(coins, unlocks.COINS))))
        if items:
            g = ctx.gatherer.plan({item: math.ceil(n) for item, n in items.items()})
            plan.add(Plan(hours=g.hours, steps=list(g.steps), needs=[f"~{n:g} {item} (~{g.hours:.1f}h)" for item, n in items.items()],
                          uncertain=bool(g.short), unknowns=[f"no source for {i}" for i in g.short]))
    if u.make:
        g = ctx.gatherer.plan({item: 1 for item in u.make})
        plan.add(Plan(hours=g.hours, steps=list(g.steps), calendar_hours=g.calendar_hours, needs=[f"{item} (~{g.hours:.1f}h)" for item in u.make],
                      uncertain=bool(g.short), unknowns=[f"no source for {i}" for i in g.short]))
    return plan


def inherent_hours(ctx: Context, u: unlocks.Unlock) -> float:
    override = ctx.unlock_values.get(u.key)
    return float(override) if override is not None else u.weight * ctx.unlock_value_hours


class _Unlocks:
    name = "unlocks"
    description = "Account unlocks you lack (abilities, passive items, teleports, better rates): what each is worth against getting it"

    def candidates(self, ctx: Context) -> list[Candidate]:
        p = ctx.player
        if not p.members:
            return []
        todo = unlocks.open_unlocks(p)
        goals = goal_levels(ctx) if any(u.affects for u in todo) else {}
        out = []
        for i, u in enumerate(todo):
            ctx.report(i, len(todo))
            plan = unlock_plan(ctx, u)
            if plan.needs_membership:
                continue
            saved, lines = slayer_points_saved(ctx) if u.key == "slayer_points" else saved_hours(ctx, u, goals)
            inherent = inherent_hours(ctx, u)
            parts = []
            if lines:
                parts.append(f"saves ~{saved:.1f}h on " + ", ".join(lines))
            elif u.affects or u.key == "slayer_points":
                parts.append("nothing planned it would shorten yet")
            if inherent:
                parts.append(f"{inherent:.1f}h for the unlock itself (your unlock value, not measured)")
            why = f"{u.effect}; " + "; ".join(parts)
            if note := plan.reward_note():
                why += f"; {note}"
            fields = plan.guide_fields()
            out.append(Candidate(
                track=self.name, title=u.title, value=round(saved + inherent, 1), unit="h worth",
                cost_hours=plan.net_hours, details=[u.effect, *u.notes, *lines, *plan.steps], why=why,
                uncertain=plan.uncertain, play_hours=plan.hours, **fields))
        return sorted(out, key=lambda c: (-(c.value - c.cost_hours), c.cost_hours))


UnlocksTrack = _Unlocks()
