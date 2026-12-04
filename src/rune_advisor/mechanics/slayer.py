"""Slayer as the game hands it out: xp only comes from kills on an assignment, and the player doesn't choose the
assignment, only the Slayer Master (the user's correction, 2026-12-03: the planner had trained Slayer at a guide's
best monster as if it could be farmed). So a master is rated over everything it can assign this player:

- data/slayer_tasks.json (scripts/build_slayer_tasks.py, the wiki's per-master tables): each assignment's
  weighting, amount range and unlock requirements; an assignment is drawn in proportion to its weighting among
  those the player qualifies for (the wiki's Slayer assignment page).
- An assignment is fought at whichever of its monsters pays the most Slayer xp an hour for this player: the combat
  sim's kill rate with the Slayer helmet's bonus (combat.best_buffed, on_task) at the spot a guide rates where
  there is one, and the upkeep of staying alive there.
- A master's xp an hour = the weighted xp of its assignments over their weighted time, with TASK_OVERHEAD a task
  for getting it and getting there (ASSUMED).
- Slayer points: a master's points a task (half before Smoking Kills), x5 on every 10th task of a streak and x15 on
  every 50th (the Slayer point page). Since the multiplier follows the streak and not the master, the most points
  an hour come from running nine tasks at the master with the quickest tasks and every tenth at the master paying
  the most (`streak_plan`); the wiki's quick-farming advice is the same idea.
- Block slots (one per 50 quest points, 8 at most, 100 points each): ASSUMED spent on the assignments that hold a
  master's xp an hour back the most; the list is the advice (`Rated.blocked`). The player's real block list isn't
  exported.

Not modelled: preferring and cancelling tasks, extending them, Slayer contracts at the Slayer Tower (20% xp, or
stacked on a matching assignment with a special contract), Soul Reaper assignments' Slayer xp, the Raptor,
Mandrith's Wilderness tasks, Turael / Spria (no weightings on the wiki), Slayer challenges, purchased ("toggled
on") assignments (taken as not bought), Slayer masks and VIP tickets, co-op Slayer, the first four unpaid tasks of
a new streak, the helmet's Slayer xp from codex souls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache

from .. import datapkg
from ..models import PlayerState
from . import combat, row

DATA = "slayer_tasks.json"
TASK_OVERHEAD_HOURS = 3 / 60  # ASSUMED: a new assignment (NPC Contact or a walk) and the trip to its monsters
POINTS_QUEST = "Smoking Kills"
CANDIDATES = 4  # monsters of an assignment tried in the combat sim (the best Slayer xp per life point)
ACTIVITY = "Slayer assignments"
# An Elite Dungeon's monsters and minibosses all drop these: a run through a dungeon, not a spot to stand at
# (Alanogard the Black and the Engorged lava strykewyrm count for "black dragons" and "lava strykewyrms").
ELITE_DUNGEON_DROP = "Dungeoneering token"
ELITE_DUNGEONS = ("(Dragonkin Laboratory)", "(The Shadow Reef)", "(Temple of Aminishi)", "(The Zamorakian Undercity)")


@cache
def data() -> dict:
    return datapkg.load_json(DATA)


def combat_level(p: PlayerState) -> int:
    """The combat level from the skills (the game's formula: the strongest style x 1.3, Defence, Constitution,
    half of Prayer and Summoning, over four)."""
    style = max(p.level("Attack") + p.level("Strength"), 2 * p.level("Magic"), 2 * p.level("Ranged"),
                2 * p.level("Necromancy"))
    return int((1.3 * style + p.level("Defence") + p.level("Hitpoints") + p.level("Prayer") // 2
                + p.level("Summoning") // 2) / 4)


def _quest_open(p: PlayerState, title: str) -> bool:
    q = p.quests.get(title)
    return q is not None and not q.done


def usable(p: PlayerState, master: dict) -> bool:
    return (p.level("Slayer") >= master["slayer"] and combat_level(p) >= master["combat"]
            and not any(_quest_open(p, q) for q in master["quests"]))


def assignable(p: PlayerState, task: dict) -> bool:
    """Whether a master can hand this assignment to the player: its Slayer and combat levels, not a purchased one,
    and no unfinished quest named in its requirements (other wording is taken as met)."""
    if p.level("Slayer") < task.get("slayer", 0) or combat_level(p) < task.get("combat", 0) or task.get("toggle"):
        return False
    return not any(title in need and _quest_open(p, title) for need in task.get("needs", ()) for title in p.quests)


@dataclass
class TaskRate:
    task: str
    monster: str
    kills_per_hour: float
    xp_per_kill: float
    style: str
    sustained: bool | None = None

    @property
    def xp_per_hour(self) -> float:
        return self.kills_per_hour * self.xp_per_kill


@dataclass
class Rated:
    master: str
    points: float  # a task, for this player
    xp_per_hour: float
    task_hours: float  # the average assignment, overhead included
    tasks: list[tuple[float, float, TaskRate]] = field(default_factory=list)  # (chance, amount, rate)
    blocked: list[str] = field(default_factory=list)
    unrated: list[str] = field(default_factory=list)  # assignable, but no monster the sim can rate

    @property
    def tasks_per_hour(self) -> float:
        return 1 / self.task_hours if self.task_hours else 0.0

    @property
    def points_per_hour(self) -> float:
        """Staying with this master for a whole streak: 40 plain tasks, four tenths and a fiftieth in 50."""
        return self.tasks_per_hour * self.points * streak_average()


def streak_average() -> float:
    s = data()["streak"]
    return (40 + 4 * s["tenth"] + s["fiftieth"]) / 50


def tenth_average() -> float:
    """The multiplier on a streak's every tenth task, on average (four at x5 and one at x15 in fifty)."""
    s = data()["streak"]
    return (4 * s["tenth"] + s["fiftieth"]) / 5


class Model:
    """Slayer for one player; assignments are rated once and shared between masters."""

    def __init__(self, player: PlayerState):
        self.p = player
        self._rates: dict[str, TaskRate | None] = {}
        self._anchors: dict[str, tuple[float, float, float]] | None = None
        self._rated: dict[str, Rated | None] = {}

    def anchors(self) -> dict[str, tuple[float, float, float]]:
        """{monster: (overhead s, AoE factor, guide kills/h)} for the spots a training guide rates."""
        if self._anchors is None:
            from ..cost import _load_wiki_rates, typical_rate, usable_wiki_rows
            from ..drops import tables

            monsters = tables()["monsters"]
            self._anchors = {}
            for g in usable_wiki_rows(_load_wiki_rates(self.p.members)):
                src = next((s for s in g.get("drop_sources") or [] if s in monsters), None)
                if src is None or g.get("actions_per_hour") or (g["skill"] != "Slayer" and g["skill"] not in combat.GUIDE_STYLE):
                    continue
                per_kill = monsters[src].get("slayer_xp" if g["skill"] == "Slayer" else "xp")
                try:
                    rate = typical_rate(g)
                except (TypeError, ValueError):
                    continue
                if per_kill and rate and src not in self._anchors:
                    kph = rate / per_kill
                    style = combat.GUIDE_STYLE.get(g["skill"]) or "melee"
                    self._anchors[src] = (*combat.anchor_from_guide(src, kph, g["level_min"], style, g.get("guide_gear")), kph)
        return self._anchors

    def monsters(self, task: str) -> list[tuple[str, dict]]:
        """The assignment's monsters this player can go and kill, the most Slayer xp per life point first."""
        from ..drops import bosses, cannot_farm, source_quests, spawned_from, tables

        out = []
        key = task.lower()
        sources = tables()["sources"]
        for name, m in tables()["monsters"].items():
            record = combat.monster(name)
            if not record or key not in [c.lower() for c in record.get("slayer_category") or ()]:
                continue
            if not m.get("slayer_xp") or not record.get("life_points") or name in bosses() or cannot_farm(name) \
                    or source_quests(self.p, name) or (m.get("slayer_level") or 0) > self.p.level("Slayer") \
                    or (m.get("members", True) and not self.p.members) or spawned_from(name) \
                    or name.endswith(ELITE_DUNGEONS) \
                    or any(line[0] == ELITE_DUNGEON_DROP for line in sources.get(name, ())):
                continue
            out.append((name, record, m["slayer_xp"]))
        out.sort(key=lambda t: -t[2] / t[1]["life_points"])
        return [(n, r) for n, r, _ in out[:CANDIDATES]]

    def rate(self, task: str) -> TaskRate | None:
        if task not in self._rates:
            from ..drops import tables

            best = None
            for name, m in self.monsters(task):
                overhead, aoe, guide = self.anchors().get(name, (combat.DEFAULT_OVERHEAD_SECONDS, 1.0, None))
                style = combat.best_style(self.p, m)[0]
                fought = combat.best_buffed(self.p, name, m, style, overhead, aoe, guide, on_task=True)
                if fought is None:
                    continue
                kph, _d, keep, _buff = fought
                if guide is None:
                    kph = min(kph, combat.MAX_KILLS_PER_HOUR)
                if keep is not None:
                    kph *= keep.uptime
                r = TaskRate(task, name, kph, tables()["monsters"][name]["slayer_xp"], style,
                             keep.sustainable if keep is not None else None)
                if best is None or r.xp_per_hour > best.xp_per_hour:
                    best = r
            self._rates[task] = best
        return self._rates[task]

    def block_slots(self) -> int:
        change = data()["change"]
        return min(change["max_slots"], self.p.quest_points // change["slots_per_quest_points"])

    def rated(self, name: str) -> Rated | None:
        """The master over everything it can assign the player, None when the player can't use it."""
        if name not in self._rated:
            self._rated[name] = self._rate_master(name)
        return self._rated[name]

    def _rate_master(self, name: str) -> Rated | None:
        master = data()["masters"][name]
        if not usable(self.p, master):
            return None
        pool, unrated = [], []
        for t in master["tasks"]:
            if not assignable(self.p, t):
                continue
            r = self.rate(t["task"])
            if r is None or r.kills_per_hour <= 0:
                unrated.append(t["task"])
                continue
            amount = (t["min"] + t["max"]) / 2
            pool.append((t["weight"], amount, r, amount / r.kills_per_hour + TASK_OVERHEAD_HOURS))
        if not pool:
            return None

        def xp_rate(rows) -> float:
            return sum(w * n * r.xp_per_kill for w, n, r, _ in rows) / sum(w * h for w, _, _, h in rows)

        blocked = []
        for _ in range(self.block_slots()):  # the block that raises the xp an hour most, while one does
            if len(pool) < 2:
                break
            trial = max(pool, key=lambda t: xp_rate([x for x in pool if x is not t]))
            if xp_rate([x for x in pool if x is not trial]) <= xp_rate(pool) * 1.001:
                break
            pool.remove(trial)
            blocked.append(trial[2].task)
        weight = sum(w for w, *_ in pool)
        q = self.p.quests.get(POINTS_QUEST)
        points = master["points"] * (0.5 if q is not None and not q.done else 1.0)
        return Rated(name, points, xp_rate(pool), sum(w * h for w, _, _, h in pool) / weight,
                     [(w / weight, n, r) for w, n, r, _ in pool], blocked, unrated)

    def masters(self) -> list[Rated]:
        return [r for name in data()["masters"] if (r := self.rated(name)) is not None]

    def streak_plan(self) -> tuple[Rated, Rated, float, float] | None:
        """(the master for nine tasks in ten, the master for every tenth, points/h, xp/h) paying the most Slayer
        points an hour."""
        best = None
        rated = self.masters()
        for fast in rated:
            for tenth in rated:
                hours = 9 * fast.task_hours + tenth.task_hours
                points = (9 * fast.points + tenth_average() * tenth.points) / hours
                xp = (9 * fast.task_hours * fast.xp_per_hour + tenth.task_hours * tenth.xp_per_hour) / hours
                if best is None or points > best[2]:
                    best = (fast, tenth, points, xp)
        return best

    def current(self) -> tuple[str, int, float | None] | None:
        """(assignment, kills left, hours to finish it) for the task in hand: the only Slayer xp there is until it
        is done."""
        task = self.p.slayer_task
        if not task:
            return None
        r = self.rate(task[0])
        return task[0], task[1], (task[1] / r.kills_per_hour if r and r.kills_per_hour else None)


_MODELS: dict[int, Model] = {}


def model(player: PlayerState) -> Model:
    m = _MODELS.get(id(player))
    if m is None or m.p is not player:
        _MODELS.clear()  # one player at a time: a copy (what-ifs) gets its own
        m = _MODELS[id(player)] = Model(player)
    return m


def points_per_hour(player: PlayerState) -> tuple[float, str] | None:
    plan = model(player).streak_plan()
    if plan is None:
        return None
    fast, tenth, points, _xp = plan
    how = (f"{fast.master}'s tasks" if fast is tenth else f"nine tasks in ten from {fast.master}, every tenth from {tenth.master}")
    q = player.quests.get(POINTS_QUEST)
    half = f"; half until {POINTS_QUEST}" if q is not None and not q.done else ""
    return points, f"Slayer assignments: {how} (~{points:,.0f} points an hour over a streak{half})"


def method_rows(player: PlayerState) -> list[dict]:
    """Slayer training as assignments: a row per usable master and one for the streak that pays the most points.
    They replace every guide row for the skill (`whole_skill`): a guide's monster can't be chosen."""
    mdl = model(player)
    rows = []
    now = mdl.current()
    first = [f"first your {now[1]:,} {now[0]} left" + (f" (~{now[2]:.1f}h)" if now[2] is not None else "")] if now else []
    for r in mdl.masters():
        slowest = sorted(r.tasks, key=lambda t: t[2].xp_per_hour)[:3]
        rows.append(row("Slayer", f"Slayer assignments from {r.master}", 1, None, r.xp_per_hour, activity=ACTIVITY,
                        whole_skill=True, assumptions=[
                            *first,
                            f"{len(r.tasks)} assignments by their weighting; ~{r.task_hours * 60:.0f} min a task with "
                            f"{TASK_OVERHEAD_HOURS * 60:.0f} min ASSUMED to get one and get there",
                            f"~{r.points_per_hour:,.0f} Slayer points an hour ({r.points:g} a task, x5 every 10th, x15 every 50th)",
                            *([f"block (ASSUMED done, {len(r.blocked)} of your {mdl.block_slots()} slots): {', '.join(r.blocked)}"]
                              if r.blocked else []),
                            "slowest: " + ", ".join(f"{t.task} at {t.monster} ({t.xp_per_hour:,.0f} xp/h)" for _, _, t in slowest),
                            *([f"no rate for: {', '.join(r.unrated)} (left out)"] if r.unrated else [])]))
    if (plan := mdl.streak_plan()) and plan[0] is not plan[1]:
        fast, tenth, points, xp = plan
        rows.append(row("Slayer", f"Slayer assignments: nine in ten from {fast.master}, every tenth from {tenth.master}",
                        1, None, xp, activity=ACTIVITY, whole_skill=True, assumptions=[
                            *first, f"the most Slayer points an hour: ~{points:,.0f}"]))
    return rows
