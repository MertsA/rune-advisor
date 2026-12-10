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
- Blocks cost 100 Slayer points each (one slot per 50 quest points, 8 at most) and the user doesn't usually
  bother (2026-12-03): none is assumed. `Rated.blocked` only names the assignments that hold a master's xp an hour
  back the most and `Rated.blocked_xp_per_hour` what blocking them all would make it, as advice.

- Special Slayer contracts (Markus at the Slayer Tower, Erskine for the Wilderness; the wiki's pages): an assignment
  that is exactly one of their monsters can be fought there under a contract for 20% more Slayer xp and a combat training book
  (xp a kill, `CONTRACTS`); taken where that pays more Slayer xp an hour than the assignment's best monster.
- Which master (the user, 2026-12-03): not the best xp rate and not the best points rate as such. The player has
  things only assignments give: Slayer xp to a level, Slayer points for what they haven't bought (tool belt
  unlocks), and drops that only fall on assignment (hexcrest, focus sight: the Slayer helmet's magic and ranged
  halves). A master is the nine tasks in ten of a streak; every tenth always goes to the best-paying master the
  player can use. The streak is run until it has everything wanted but the xp; then the streak paying the most
  Slayer xp takes over (`Model.phases`, two method rows). The streak that gets through everything soonest that way is
  the one planned (`Model.choice`).

Not modelled: preferring and cancelling tasks, extending them, ordinary Slayer contracts (20% xp off
assignment), Soul Reaper assignments' Slayer xp, the Raptor,
Mandrith's Wilderness tasks, Turael / Spria (no weightings on the wiki), Slayer challenges, purchased ("toggled
on") assignments (taken as not bought), Slayer masks and VIP tickets, co-op Slayer, the first four unpaid tasks of
a new streak, the helmet's Slayer xp from codex souls.

Preferring (100 points an assignment, the slots shared with blocks): a second, silent roll, and a preferred
assignment wins if either roll lands on one, so a preferred set of chance p comes up 1 - (1 - p)^2 of the time.
Only the assignments a wanted drop needs are taken as preferred, their points added to what is wanted.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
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
# Special Slayer contracts: {assignment: (the monster, combat book xp a kill, where)}; +20% Slayer xp. Markus's
# are for kills inside the Slayer Tower, Erskine's (Edgeville) for kills in the Wilderness; one contract at a time.
# Where both offer a monster, Erskine's book pays more. (PvP in the Wilderness is opt-in: no risk to model.)
TOWER, WILDERNESS = "the Slayer Tower (Markus)", "the Wilderness (Erskine)"
CONTRACTS = {"Crawling hands": ("Crawling hand", 3.9, TOWER), "Banshees": ("Banshee", 19.0, TOWER),
             "Infernal mages": ("Infernal Mage", 20.0, TOWER), "Bloodveld": ("Bloodveld", 34.2, TOWER),
             "Aberrant spectres": ("Aberrant spectre", 45.9, TOWER), "Nechryael": ("Nechryael", 106.0, TOWER),
             "Gargoyles": ("Gargoyle", 143.2, WILDERNESS), "Abyssal demons": ("Abyssal demon", 192.9, WILDERNESS),
             "Greater demons": ("Greater demon", 75.0, WILDERNESS), "Hellhounds": ("Hellhound", 75.0, WILDERNESS),
             "Waterfiends": ("Waterfiend", 75.0, WILDERNESS), "Black demons": ("Black demon", 97.5, WILDERNESS),
             "Dark beasts": ("Dark beast", 210.0, WILDERNESS), "Ice strykewyrms": ("Ice strykewyrm", 240.0, WILDERNESS),
             "Lava strykewyrms": ("Lava strykewyrm", 262.5, WILDERNESS),
             "Kal'gerion demons": ("Kal'gerion demon", 300.0, WILDERNESS)}
CONTRACT_DUNGEONEERING = {"Kal'gerion demons": 90}
CONTRACT_XP = 1.2
GUIDE_COMBAT_LEVEL = 99  # ASSUMED: the combat level the Slayer guide's best-case figures are for
MAX_GUIDE_KILLS = 1500.0  # kills an hour above this aren't believed (drops.py's rule): "Greater demons (Berserkers)" gave 8,000
# Drops that only fall on assignment and that a player without a full Slayer helmet wants: {item: assignment}.
TASK_ONLY_WANTS = {"Hexcrest": "Jungle strykewyrms", "Focus sight": "Desert strykewyrms"}
ELITE_DUNGEON_DROP = "Dungeoneering token"
ELITE_DUNGEONS = ("(Dragonkin Laboratory)", "(The Shadow Reef)", "(Temple of Aminishi)", "(The Zamorakian Undercity)")
# Versions of a monster that only exist inside an activity (a D&D, a minigame): no spot to fight a task at.
ACTIVITY_ONLY = ("(Sinkholes)", "(Temple Trekking)", "(Heart of Gielinor)", "(Wilderness Flash Events)",
                 "(Faction PvP)", "(Dominion Tower)")
# Monsters that only appear beside another (the wiki's pages): the God Wars Dungeon generals' bodyguards respawn
# with their general, and the Summoned skeleton is raised in the Shadow Reef elite dungeon. Each had been picked
# as a task's best spot (goblins, lesser demons, skeletons) at the sim's capped kill rate.
NOT_SPOTS = frozenset({
    "Sergeant Strongstack", "Sergeant Steelwill", "Sergeant Grimspike",  # General Graardor
    "Starlight", "Growler", "Bree",  # Commander Zilyana
    "Tstanon Karlak", "Zakl'n Gritch", "Balfrug Kreeyath",  # K'ril Tsutsaroth
    "Flight Kilisa", "Flockleader Geerin", "Wingman Skree",  # Kree'arra
    "Summoned skeleton"})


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
    book_xp_per_kill: float = 0.0  # a special Slayer contract's combat training book
    contract: str = ""  # where the contract's kills are made
    over_guide: float | None = None  # x the guide's kill rate at the monster, when past combat.OVER_GUIDE_FLAG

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
    blocked: list[str] = field(default_factory=list)  # worth blocking, were the points spent: advice, not assumed
    blocked_xp_per_hour: float = 0.0  # the xp an hour with all of them blocked
    unrated: list[str] = field(default_factory=list)  # assignable, but no monster the sim can rate

    def preferring(self, wanted: set[str]) -> "Rated":
        """This master with `wanted` assignments on the prefer list (those it assigns)."""
        p = sum(c for c, _, t in self.tasks if t.task in wanted)
        if not 0 < p < 1:
            return self
        q = 1 - (1 - p) ** 2
        tasks = [(c * (q / p if t.task in wanted else (1 - q) / (1 - p)), n, t) for c, n, t in self.tasks]
        hours = sum(c * (n / t.kills_per_hour + TASK_OVERHEAD_HOURS) for c, n, t in tasks)
        xp = sum(c * n * t.xp_per_kill for c, n, t in tasks) / hours
        return replace(self, tasks=tasks, task_hours=hours, xp_per_hour=xp)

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


@dataclass
class Wants:
    xp: float  # Slayer xp to `level`
    level: int
    points: float  # Slayer points for unbought tool belt unlocks, less the balance
    drops: list[tuple[str, str]]  # (item, the assignment it only drops on)


@dataclass
class Strategy:
    master: Rated  # nine tasks in ten
    tenth: Rated  # every tenth
    xp_per_hour: float
    points_per_hour: float
    book_xp_per_hour: float  # special contracts' combat training books
    needs: dict[str, float]  # {what is wanted: hours of this streak until it is had}
    prefers: list[str] = field(default_factory=list)  # assignments put on the prefer list (100 points each)

    @property
    def hours(self) -> float:
        """They are all earned at once, so the longest one is how long the streak runs."""
        return max(self.needs.values(), default=0.0)

    @property
    def name(self) -> str:
        if self.master.master == self.tenth.master:
            return f"Slayer assignments from {self.master.master}"
        return f"Slayer assignments from {self.master.master}, every tenth from {self.tenth.master}"


class Model:
    """Slayer for one player; assignments are rated once and shared between masters."""

    def __init__(self, player: PlayerState):
        self.p = player
        self._rates: dict[str, TaskRate | None] = {}
        self._anchors: dict[str, tuple[float, float, float]] | None = None
        self._rated: dict[str, Rated | None] = {}
        self._wants: Wants | None = None
        self._strategies: list[Strategy] | None = None

    def anchors(self) -> dict[str, tuple[float, float, float]]:
        """{monster: (overhead s, AoE factor, guide kills/h)} for the spots a training guide rates."""
        if self._anchors is None:
            from ..cost import _load_wiki_rates, typical_rate, usable_wiki_rows
            from ..drops import tables

            monsters = tables()["monsters"]
            self._anchors = {}
            rated: dict[str, tuple] = {}
            for g in usable_wiki_rows(_load_wiki_rates(self.p.members)):
                src = next((s for s in g.get("drop_sources") or [] if s in monsters), None)
                if src is None or g.get("actions_per_hour") or (g["skill"] != "Slayer" and g["skill"] not in combat.GUIDE_STYLE):
                    continue
                per_kill = monsters[src].get("slayer_xp" if g["skill"] == "Slayer" else "xp")
                try:
                    rate = typical_rate(g)
                except (TypeError, ValueError):
                    continue
                # Several guides can rate one monster: the Slayer guide's own figure first, else the one for the
                # highest level (the setup nearest a Slayer player's).
                rank = (g["skill"] == "Slayer", g["level_min"])
                if per_kill and rate and (src not in rated or rank > rated[src][0]):
                    rated[src] = (rank, g, rate / per_kill)
            for src, (_rank, g, kph) in rated.items():
                style = combat.GUIDE_STYLE.get(g["skill"]) or "melee"
                # A Slayer row's level is the Slayer level the assignment wants, not the fighter's: its figure
                # is the guide's best case, taken as a maxed setup's on assignment (ASSUMED). Read as a level 1
                # fighter's it made every kill a crowd of thousands, which the old cap at 1.1 x the guide had hidden.
                on_task = g["skill"] == "Slayer"
                level = GUIDE_COMBAT_LEVEL if on_task else g["level_min"]
                self._anchors[src] = (*combat.anchor_from_guide(src, kph, level, style, g.get("guide_gear"), on_task), kph)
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
                    or name.endswith(ELITE_DUNGEONS) or name.endswith("(summoned)") or name.endswith(ACTIVITY_ONLY) \
                    or name in NOT_SPOTS \
                    or any(line[0] == ELITE_DUNGEON_DROP for line in sources.get(name, ())):
                continue
            out.append((name, record, m["slayer_xp"]))
        out.sort(key=lambda t: -t[2] / t[1]["life_points"])
        return [(n, r) for n, r, _ in out[:CANDIDATES]]

    def rate(self, task: str) -> TaskRate | None:
        if task not in self._rates:
            from ..drops import tables

            best = None
            tower = CONTRACTS.get(task)
            if tower and self.p.level("Dungeoneering") < CONTRACT_DUNGEONEERING.get(task, 0):
                tower = None
            candidates = self.monsters(task)
            if tower and tower[0] not in [n for n, _ in candidates] and (rec := combat.monster(tower[0])) \
                    and (tables()["monsters"].get(tower[0], {}).get("slayer_level") or 0) <= self.p.level("Slayer"):
                candidates.append((tower[0], rec))
            for name, m in candidates:
                overhead, aoe, guide = self.anchors().get(name, (combat.DEFAULT_OVERHEAD_SECONDS, 1.0, None))
                if guide is not None and guide > MAX_GUIDE_KILLS:  # a guide row whose xp isn't this monster's kills
                    overhead, aoe, guide = combat.DEFAULT_OVERHEAD_SECONDS, 1.0, None
                style = combat.best_style(self.p, m)[0]
                fought = combat.best_buffed(self.p, name, m, style, overhead, aoe, on_task=True)
                if fought is None:
                    continue
                kph, _d, keep, _buff = fought
                if guide is None:
                    kph = min(kph, combat.MAX_KILLS_PER_HOUR)
                if keep is not None:
                    kph *= keep.uptime
                contract = tower is not None and name == tower[0]
                r = TaskRate(task, name, kph, tables()["monsters"][name]["slayer_xp"] * (CONTRACT_XP if contract else 1.0),
                             style, keep.sustainable if keep is not None else None, tower[1] if contract else 0.0,
                             tower[2] if contract else "", combat.over_guide(kph, guide))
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

        everything = list(pool)
        blocked = []
        keep = {task for _item, task in self.wants().drops}  # never block an assignment whose drop is wanted
        for _ in range(self.block_slots()):  # the block that raises the xp an hour most, while one does
            free = [t for t in pool if t[2].task not in keep]
            if len(pool) < 2 or not free:
                break
            trial = max(free, key=lambda t: xp_rate([x for x in pool if x is not t]))
            if xp_rate([x for x in pool if x is not trial]) <= xp_rate(pool) * 1.001:
                break
            pool.remove(trial)
            blocked.append(trial[2].task)
        with_blocks = xp_rate(pool)
        pool = everything  # rated with nothing blocked
        weight = sum(w for w, *_ in pool)
        q = self.p.quests.get(POINTS_QUEST)
        points = master["points"] * (0.5 if q is not None and not q.done else 1.0)
        return Rated(name, points, xp_rate(pool), sum(w * h for w, _, _, h in pool) / weight,
                     [(w / weight, n, r) for w, n, r, _ in pool], blocked, unrated=unrated,
                     blocked_xp_per_hour=with_blocks)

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

    def wants(self) -> "Wants":
        """What only assignments give that this player is still short of."""
        if self._wants is None:
            from ..recommend.tracks import toolbelt as tb
            from ..xp import level_cap, xp_at

            p = self.p
            cap = level_cap("Slayer", p.members)
            target = 99 if p.level("Slayer") < min(99, cap) else cap
            xp = max(0.0, xp_at("Slayer", min(target, cap)) - p.xp("Slayer"))
            points = 0.0
            for item, names in tb.belt_vars(p.vars).items():
                if not any(p.vars.get(v) for v in names) and (m := tb.BELT_UNLOCK.search(tb.toolbelt()[item]["note"])):
                    points += int(m[1].replace(",", ""))
            points = max(0.0, points - (p.currencies or {}).get("Slayer points", 0))
            held = {**(p.inventories.get(combat.HELMET_STAND) or {}), **p.holdings}
            full = any(n.startswith(prefix) for n, c in held.items() if c
                       for prefix, _d, _a, only in combat.SLAYER_HELMETS if only is None)
            drops = [] if full else [(item, task) for item, task in TASK_ONLY_WANTS.items()
                                     if not any(c and n.startswith(item) for n, c in held.items())]
            self._wants = Wants(xp, target, points, drops)
        return self._wants

    def tenth_master(self) -> Rated | None:
        """Where every tenth task of a streak goes: the usable master paying the most points."""
        return max(self.masters(), key=lambda r: (r.points, r.xp_per_hour), default=None)

    def strategies(self) -> list["Strategy"]:
        """Each usable master as the nine tasks in ten, the tenth from `tenth_master`, with the hours it takes to
        get through everything wanted."""
        from ..drops import tables

        if self._strategies is not None:
            return self._strategies
        best_payer, want = self.tenth_master(), self.wants()
        wanted = {task for _item, task in want.drops}
        slots = self.block_slots()
        out = []
        for r in self.masters():
            prefers = sorted(wanted & {t.task for _, _, t in r.tasks} | wanted & {t.task for _, _, t in best_payer.tasks})[:slots]
            tenth = best_payer.preferring(set(prefers))
            r = r.preferring(set(prefers))
            want = replace(self.wants(), points=self.wants().points + (100 * len(prefers) if prefers else 0))
            hours = 9 * r.task_hours + tenth.task_hours
            xp = (9 * r.task_hours * r.xp_per_hour + tenth.task_hours * tenth.xp_per_hour) / hours
            points = (9 * r.points + tenth_average() * tenth.points) / hours
            book = sum(share * sum(c * n * t.book_xp_per_kill for c, n, t in m.tasks)
                       for share, m in ((9, r), (1, tenth))) / hours
            needs = {}
            if want.xp:
                needs[f"Slayer {want.level}"] = want.xp / xp
            if want.points:
                needs[f"{want.points:,.0f} Slayer points"] = want.points / points
            for item, task in want.drops:
                # Hours of play per drop: the kills it takes over the assignment's kills an hour of this streak.
                kills = sum(share * c * n for share, m in ((9, r), (1, tenth)) for c, n, t in m.tasks if t.task == task) / hours
                chance = max((line[1] for src, lines in tables()["sources"].items() for line in lines
                              if line[0] == item and src in [t.monster for m in (r, tenth) for _, _, t in m.tasks if t.task == task]),
                             default=0.0)
                needs[f"{item} (only on a {task} assignment)"] = 1 / (kills * chance) if kills and chance else float("inf")
            out.append(Strategy(r, tenth, xp, points, book, needs, prefers))
        self._strategies = out
        return out

    def reachable(self) -> set[str]:
        """The wants some streak open to the player gets to. A drop whose assignment no usable master gives (the
        hexcrest before Sumona) is out of reach whatever is chosen, so it decides nothing."""
        return {what for s in self.strategies() for what, hours in s.needs.items() if hours != float("inf")}

    def best_xp(self) -> "Strategy | None":
        """The streak paying the most Slayer xp an hour: the one to train on once nothing else is wanted."""
        return max(self.strategies(), key=lambda s: s.xp_per_hour, default=None)

    def first_hours(self, s: Strategy) -> float:
        """Hours of the streak until it has everything wanted but the xp (points, task-only drops), within reach."""
        within, xp = self.reachable(), f"Slayer {self.wants().level}"
        return max((h for what, h in s.needs.items() if what in within and what != xp), default=0.0)

    def total_hours(self, s: Strategy) -> float:
        """Hours to everything wanted when `s` runs until all but the xp is had and the most-xp streak finishes
        the xp (`phases`)."""
        best, first = self.best_xp(), self.first_hours(s)
        left = max(0.0, self.wants().xp - s.xp_per_hour * first)
        return first + (left / best.xp_per_hour if left and best.xp_per_hour else 0.0)

    def choice(self) -> "Strategy | None":
        """The streak to start on: the one that gets through everything wanted soonest when the most-xp streak
        takes over once only xp is left (`phases`); most xp an hour when nothing is wanted."""
        return min(self.strategies(), key=lambda s: (self.total_hours(s), -s.xp_per_hour), default=None)

    def phases(self) -> list[tuple["Strategy", float | None]]:
        """[(streak, hours)]: the chosen streak until it has all but the xp, then the most-xp streak with no end.
        Until 2026-12-10 the chosen streak (points first: Jacquelyn's quick tasks) was the rate all the way to
        Slayer 115, half the xp an hour of Laniakea's assignments."""
        pick, best = self.choice(), self.best_xp()
        if pick is None:
            return []
        first = self.first_hours(pick)
        if pick is best or first <= 0:
            return [(pick, None)]
        return [(pick, first), (best, None)]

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
    """Slayer training as assignments: the one streak `Model.choice` picks for what the player still wants from
    Slayer. It replaces every guide row for the skill (`whole_skill`): a guide's monster can't be chosen."""
    mdl = model(player)
    pick = mdl.choice()
    if pick is None:
        return []
    now = mdl.current()
    r = pick.master
    slowest = sorted(r.tasks, key=lambda t: t[2].xp_per_hour)[:3]
    contracts = sorted({f"{t.task} in {t.contract}" for _, _, t in r.tasks if t.contract})
    others = sorted((s for s in mdl.strategies() if s is not pick), key=mdl.total_hours)[:3]
    assumptions = [
        *([f"first your {now[1]:,} {now[0]} left" + (f" (~{now[2]:.1f}h)" if now[2] is not None else "")] if now else []),
        "chosen for what only assignments give you (the most-xp streak finishing the xp): "
        + (", ".join(f"{k} in ~{h:,.0f}h" for k, h in pick.needs.items())
                                                           or "nothing left but xp"),
        *([f"prefer {', '.join(pick.prefers)} (100 points each): about twice as likely to be assigned"] if pick.prefers else []),
        *([f"against {', '.join(f'{s.master.master} ~{mdl.total_hours(s):,.0f}h' for s in others)}"] if others else []),
        f"~{pick.points_per_hour:,.0f} Slayer points an hour ({r.points:g} a task; every tenth task from {pick.tenth.master}: "
        "x5, x15 on the 50th)",
        f"{len(r.tasks)} assignments by their weighting; ~{r.task_hours * 60:.0f} min a task with "
        f"{TASK_OVERHEAD_HOURS * 60:.0f} min ASSUMED to get one and get there",
        *([f"no blocks assumed; blocking {', '.join(r.blocked)} (100 points each) would make {r.master}'s tasks "
           f"~{r.blocked_xp_per_hour:,.0f} xp/h"] if r.blocked else []),
        *([f"with a special Slayer contract (+20% Slayer xp, ~{pick.book_xp_per_hour:,.0f} combat book xp an hour) "
           f"on: {', '.join(contracts)}"] if contracts else []),
        "slowest: " + ", ".join(f"{t.task} at {t.monster} ({t.xp_per_hour:,.0f} xp/h)" for _, _, t in slowest),
        *([f"no rate for: {', '.join(r.unrated)} (left out)"] if r.unrated else [])]
    # Assignments fought faster than a guide rates their monster: kept as the sim has them, and flagged.
    over = sorted((t for s in {id(pick.master): pick.master, id(pick.tenth): pick.tenth}.values() for _, _, t in s.tasks
                   if t.over_guide), key=lambda t: -t.over_guide)
    over = list({t.task: t for t in over}.values())
    if over:
        assumptions.append("ASSUMED rate: " + ", ".join(
            f"{t.task} at {t.monster} {t.kills_per_hour:,.0f} kills an hour (x{t.over_guide:.2f} the guide's)"
            for t in over[:6]) + (f" and {len(over) - 6} more" if len(over) > 6 else "")
            + " (the sim's figures, unchecked: spawns may not keep up)")
    out = [row("Slayer", pick.name, 1, None, pick.xp_per_hour, activity=ACTIVITY, whole_skill=True, assumptions=assumptions,
               **({"over_guide": round(over[0].over_guide, 2)} if over else {}))]
    phases = mdl.phases()
    if len(phases) > 1:
        from ..xp import level_at_xp, level_cap

        first, (best, _) = phases[0][1], phases[1]
        # The most-xp streak from the first level after the chosen streak's hours: "only the same method's next
        # row ends it" (cost.open_ended), so the faster row takes over there.
        start = level_at_xp("Slayer", player.xp("Slayer") + pick.xp_per_hour * first) + 1
        if start <= level_cap("Slayer", player.members):
            out.append(row("Slayer", best.name, start, None, best.xp_per_hour, activity=ACTIVITY, whole_skill=True,
                           assumptions=[f"after ~{first:,.0f}h of {pick.name} (until "
                                        + ", ".join(k for k in pick.needs if k != f"Slayer {mdl.wants().level}")
                                        + " are had): the streak paying the most Slayer xp",
                                        f"~{best.points_per_hour:,.0f} Slayer points an hour",
                                        f"{len(best.master.tasks)} assignments by their weighting; "
                                        f"~{best.master.task_hours * 60:.0f} min a task"]))
    return out


def kills(player: PlayerState, hours: float) -> dict[str, float]:
    """Kills of each monster in `hours` of Slayer as planned (`Model.phases`): each streak's nine tasks in ten from
    its master and every tenth from the tenth's, each assignment by its weighting and average amount, overhead
    included. What the assignments drop comes from these (herb seeds for herb runs: Context.seed_drops)."""
    out: dict[str, float] = {}
    for s, length in model(player).phases():
        spent = hours if length is None else min(hours, length)
        for m, k in _kills_per_hour(s).items():
            out[m] = out.get(m, 0.0) + k * spent
        hours -= spent
        if hours <= 0:
            break
    return out


def _kills_per_hour(pick: Strategy) -> dict[str, float]:
    kills: dict[str, float] = {}
    hours = 0.0
    for rated, share in ((pick.master, 9), (pick.tenth, 1)):
        hours += share * rated.task_hours
        for chance, amount, t in rated.tasks:
            kills[t.monster] = kills.get(t.monster, 0.0) + share * chance * amount
    return {m: k / hours for m, k in kills.items()} if hours else {}
