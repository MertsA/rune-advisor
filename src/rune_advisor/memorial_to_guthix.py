"""The Memorial to Guthix outside (https://runescape.wiki/w/Memorial_to_Guthix, read 2026-12-09): twelve engrams, each
charged with one tier of divine energy and memory strands, handed to Orla Fairweather for a lump of Divination xp.

As the planner sees it, each engram still to hand in this prestige is an xp resource (resources.Resource) whose
price is the time to get it:
- the memory strands it takes, from Divination training at 288 an hour before any prestige (the wiki's average,
  more with each prestige up to the fifth: STRANDS_PER_HOUR), less the strands held. That training is Divination
  xp too: the level plan pays it at its own rate where the engram is spent (Resource.train_hours), so only the
  energy and the fetch compete with training;
- the energy, gathered at the tier's wisps keeping every harvest's energy (divination.energy_rate); a tier's energy
  needs its wisps' level, so the engram's level floor is the tier's (charging itself works at any level);
- the fetch: the quickest way from anywhere to the engram (travel.visit: the player's teleports, then walks,
  edges and networks), and back to Orla by the memory strand teleport. Orla hands over the Naragi engram at the
  tutorial; after a prestige it lies in Naragun (The World Wakes, partly done), which the travel table cannot reach
  yet: FETCH_FALLBACK_SECONDS, flagged.
Each later prestige is one more resource from level 95 (Incandescent energy): the prestige's own xp plus the twelve
engrams again, at 140% of the first round's strands and energy for the second, 180% from the third on.

ASSUMED (on no page; flagged where used):
- the xp curve below 99. The wiki gives 68,769.1 an engram and 40,512 a prestige at 99, both "scaling with the
  player's Divination level", and no formula. A 2017 talk-page report (13,125 an engram at 91, before the xp was
  quadrupled) and 17,192 at 99 the same month fit the lamp curve (resources' huge lamp, scaled to the 99 value);
  the Equilibrium League's page calls an engram "around 30,000 base experience", "468,000, minimum" at 16x, read
  as a floor of 29,250. So: max(floor, the 99 value x huge lamp(level) / huge lamp(99)). The floor is what makes
  the first engram worth so much at level 1; one hand-in at a low level would settle it.
- an echo's progress value of 1 or more (HOG_ECHO_n_PROGRESS, two bits) means handed in this prestige: the
  achievement Memories of Guthix tests each at 1.
- HAND_IN_SECONDS at the memorial after the strand teleport.
Not modelled: the Guthixian butterfly each engram's first pick-up spawns (xp in the lowest skill), the buffs
(listed, not valued), Orla's 1,000-strand rewards at 99 / 120 / 200m (the first completion's 1,000 is counted
towards the first prestige), memory strands turned in for lamp xp (far worse than prestiging, per the wiki). The
Hall of Memories' Seren bot (+60 strands an hour) counts once recovered, not ahead of it.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import travel
from .mechanics import divination
from .models import PlayerState
from .resources import Resource
from .xp import lamp_xp

ACHIEVEMENT = "Memories of Guthix"
PRESTIGE_ACHIEVEMENT = "Memorialised More Than Once"
STRANDS_VAR = "CURRENCY_HOG_MOTE"
PRESTIGE_VAR = "HOG_OVERALL_PRESTIGE"
ECHO_VAR = "HOG_ECHO_{}_PROGRESS"
ACTIVE_VAR = "HOG_REWARD_{}_ACTIVE"  # the buff selected at the fountain of energy, by echo number

# (engram, echo number, energy tier, energy, strands, buff): the wiki's charging table, first round.
ENGRAMS = [
    ("Naragi engram", 1, "Pale", 500, 80, "Harmony of Naragun"),
    ("Elder Sword engram", 2, "Flickering", 400, 100, "Time-worn Memories"),
    ("Sword of Edicts engram", 10, "Bright", 450, 120, "Decree of Mortality"),
    ("Guardians of Guthix engram", 11, "Glowing", 500, 140, "Guardian of Life"),
    ("World Gate engram", 5, "Sparkling", 400, 160, "Ethereal Connection"),
    ("Druid engram", 6, "Gleaming", 350, 180, "Shared Knowledge"),
    ("Balance Elemental engram", 12, "Vibrant", 500, 200, "Abyssal Transit"),
    ("Sheep engram", 8, "Lustrous", 300, 220, "Wisp Herder"),
    ("Time engram", 9, "Brilliant", 250, 240, "Sempiternal Souvenirs"),
    ("Fairy engram", 3, "Radiant", 300, 260, "Fairy Fire"),
    ("Gnome engram", 4, "Luminous", 250, 280, "Argento's Kindness"),
    ("Stone of Jas engram", 7, "Incandescent", 150, 300, "Stored Power"),
]
COST_SCALE = (1.0, 1.4, 1.8)  # by prestiges done: the first round, the second, every later one
STRANDS_PER_HOUR = (288, 312, 336, 360, 360, 384)  # by prestiges done, the last from the fifth on
TUTORIAL_STRANDS = 80  # Orla's, with the Naragi engram
FIRST_COMPLETION_STRANDS = 1000  # Orla's, once all twelve are in the first time
XP_99 = 68769.1
PRESTIGE_XP_99 = 40512
XP_FLOOR = 468000 / 16  # ASSUMED (module doc)
HAND_IN_SECONDS = 10.0  # ASSUMED: from the strand teleport's landing to Orla and the plinths
FETCH_FALLBACK_SECONDS = 120.0  # ASSUMED: an engram the travel table cannot reach (Naragun)
FUTURE_PRESTIGES = 10
SLOTS = (1, 2, 3, 4)  # buffs active at once by prestiges done; the Aagi memory-storage bot adds one, to five  # later rounds offered to a level plan
RESOURCE = "Memorial to Guthix: {}"
SEREN_STRANDS_PER_HOUR = 60  # the Seren memory-storage bot: 5 more a batch, a batch a minute at 20%


def engram_xp(level: int) -> float:
    """Divination xp for one charged engram handed in at `level` (ASSUMED curve, module doc)."""
    return max(XP_FLOOR, XP_99 * lamp_xp(level, "huge") / lamp_xp(99, "huge"))


def prestige_xp(level: int) -> float:
    """Divination xp for a prestige at `level`: the 99 figure on the engrams' curve (ASSUMED)."""
    return engram_xp(level) * PRESTIGE_XP_99 / XP_99


def _vars(player: PlayerState) -> dict:
    return getattr(player, "vars", None) or {}


def _tests(player: PlayerState, name: str) -> dict[str, int] | None:
    """An open achievement's tests by description -> current value; None when it is done or unknown."""
    a = (getattr(player, "achievements", None) or {}).get(name)
    if a is None or a.completed:
        return None
    return {r.get("description") or "": int(r.get("currentValue") or 0) for r in a.requirements}


def _done(player: PlayerState, name: str) -> bool:
    a = (getattr(player, "achievements", None) or {}).get(name)
    return bool(a and a.completed)


@dataclass
class State:
    prestige: int                   # prestiges done
    handed_in: set[str]             # engrams in this round
    strands: int
    notes: list[str]


def state(player: PlayerState) -> State:
    """Where the player stands: the exported variables, else the two achievements' tests (ASSUMED where said)."""
    v, notes = _vars(player), []
    if PRESTIGE_VAR in v:
        prestige = int(v[PRESTIGE_VAR])
    elif (t := _tests(player, PRESTIGE_ACHIEVEMENT)) is not None:
        prestige = max(t.values(), default=0)
    elif _done(player, PRESTIGE_ACHIEVEMENT):
        prestige = 3
        notes.append("prestiges done: at least 3 (Memorialised More Than Once; the count isn't exported)")
    else:
        prestige = 0
    if any(ECHO_VAR.format(n) in v for _, n, *_ in ENGRAMS):
        handed = {e for e, n, *_ in ENGRAMS if int(v.get(ECHO_VAR.format(n)) or 0) >= 1}
    elif (t := _tests(player, ACHIEVEMENT)) is not None:
        handed = {e for e, *_ in ENGRAMS if t.get(e, 0) >= 1}
    elif _done(player, ACHIEVEMENT) and prestige == 0:
        handed = {e for e, *_ in ENGRAMS}
    else:
        handed = set()
        if _done(player, ACHIEVEMENT):
            notes.append("this round's engrams aren't exported: taken as none handed in (ASSUMED)")
    strands = int(v.get(STRANDS_VAR) or 0)
    if not _done(player, ACHIEVEMENT) and prestige == 0 and not handed:
        strands += TUTORIAL_STRANDS  # Orla's tutorial gift comes with the Naragi engram
    return State(prestige, handed, strands, notes)


def _tier(name: str) -> dict:
    return next(w for w in divination.data()["wisps"] if w["tier"] == name)


@dataclass
class Fetch:
    seconds: float
    text: str


def fetch(player: PlayerState, engram: str, prestige: int) -> Fetch:
    """To the engram and back to Orla: the travel table's route, the strand teleport, the hand-in."""
    back = travel.teleport_seconds("Memory strand") or 0.0
    if engram == "Naragi engram" and prestige == 0:
        go, text = 0.0, "Orla hands it over"
    elif (route := travel.visit("engram", player, engram)) is not None:
        go, text = route.seconds, route.how
    else:
        go, text = FETCH_FALLBACK_SECONDS, (f"no route in the travel table: {FETCH_FALLBACK_SECONDS:g} s ASSUMED"
                                           + (" (Naragun: The World Wakes, partly done)" if engram == "Naragi engram" else ""))
    return Fetch(go + back + HAND_IN_SECONDS, text)


@dataclass
class Round:
    """What one engram (or a whole later round) costs and pays, before the engram xp itself."""
    hours: float            # strand training, energy gathering, fetching
    strand_hours: float     # the part that is Divination training at wisps
    energy_hours: dict[str, float]  # tier -> hours gathering its energy
    lines: list[str]

    def side_xp(self, player: PlayerState, level: int) -> float:
        """Divination xp from gathering the energy inside this cost, at `level` (the strands' training is paid by
        the level plan at its own rate: Resource.train_hours)."""
        xp = 0.0
        for tier, h in self.energy_hours.items():
            w = _tier(tier)
            xp += h * divination.energy_rate(w, player, max(level, w["level"]))[1]
        return xp


def _cost(player: PlayerState, engrams: list[tuple], prestige: int, strands_held: float) -> tuple[Round, float]:
    """(the cost of these engrams in this round, strands left over)."""
    scale = COST_SCALE[min(prestige, len(COST_SCALE) - 1)]
    per_hour = STRANDS_PER_HOUR[min(prestige, len(STRANDS_PER_HOUR) - 1)]
    if (divination.recovered_bots(player)[0] or 0) >= 2:
        per_hour += SEREN_STRANDS_PER_HOUR
    need = sum(e[4] for e in engrams) * scale
    used = min(strands_held, need)
    strand_hours = (need - used) / per_hour
    energy_hours, fetch_s, lines = {}, 0.0, []
    for name, _, tier, energy, _, _ in engrams:
        w = _tier(tier)
        per, _ = divination.energy_rate(w, player, w["level"])
        energy_hours[tier] = energy_hours.get(tier, 0.0) + energy * scale / per
        f = fetch(player, name, prestige)
        fetch_s += f.seconds
        if len(engrams) == 1:
            lines.append(f"fetch: {f.text}")
    hours = strand_hours + sum(energy_hours.values()) + fetch_s / 3600
    lines.insert(0, f"{need:,.0f} strands ({used:,.0f} held, ~{strand_hours:.1f}h of Divination training at {per_hour} "
                    f"an hour), " + ", ".join(f"{e[3] * scale:,.0f} {e[2].lower()} energy" for e in engrams[:3])
                 + (" ..." if len(engrams) > 3 else "") + f" (~{sum(energy_hours.values()):.2f}h at the wisps), "
                 f"~{fetch_s / 60:.1f} min fetching")
    return Round(hours, strand_hours, energy_hours, lines), strands_held - used


def resources(player: PlayerState) -> list[Resource]:
    """The engrams left this round, each a Divination xp resource from its energy tier's level, then the later
    rounds (prestige xp + twelve engrams) from level 95."""
    if not player.members:
        return []
    s = state(player)
    out = []
    held = float(s.strands)
    for e in ENGRAMS:  # in tier order: the strands held go to the first engrams
        if e[0] in s.handed_in:
            continue
        cost, held = _cost(player, [e], s.prestige, held)
        tier_level = _tier(e[2])["level"]
        out.append(Resource(
            name=RESOURCE.format(e[0]), source=f"Orla Fairweather ({'; '.join(cost.lines)}; xp ASSUMED below 99)",
            xp_fn=lambda lv, c=cost: engram_xp(lv) + c.side_xp(player, lv), units=1, hours_per_unit=cost.hours,
            train_hours=cost.strand_hours, skills={"Divination"}, cadence="once", min_level=tier_level))
    prestige = s.prestige + 1
    gift = FIRST_COMPLETION_STRANDS if s.prestige == 0 else 0
    first, _ = _cost(player, ENGRAMS, prestige, max(0.0, held) + gift)
    later, _ = _cost(player, ENGRAMS, prestige + 1, 0.0)
    level = _tier("Incandescent")["level"]
    for label, cost, units in ((f"prestige {prestige}", first, 1),
                               (f"prestiges {prestige + 1}+", later, FUTURE_PRESTIGES - 1)):
        out.append(Resource(
            name=RESOURCE.format(label), source=f"the fountain of energy, then the twelve engrams again "
                                                f"({'; '.join(cost.lines)}; xp ASSUMED below 99)",
            xp_fn=lambda lv, c=cost: prestige_xp(lv) + len(ENGRAMS) * engram_xp(lv) + c.side_xp(player, lv),
            units=units, hours_per_unit=cost.hours, train_hours=cost.strand_hours, skills={"Divination"},
            cadence="once", min_level=level))
    return out


@dataclass
class Buffs:
    unlocked: set[str]          # buffs whose echo has been handed in at least once
    slots: int                  # how many may be active at once
    active: set[str] | None     # selected now (exported), None when unknown

    def usable(self, buff: str) -> bool:
        return buff in self.unlocked

    def line(self, buff: str) -> str:
        if buff not in self.unlocked:
            engram = next(e[0] for e in ENGRAMS if e[5] == buff)
            return f"{buff} needs the {engram} handed in first (a Memorial to Guthix resource)"
        if self.active is None:
            return f"{buff} taken as selected at the fountain of energy (the selection isn't in the export)"
        if buff in self.active:
            return f"{buff} selected at the fountain of energy"
        return (f"{buff} not selected now: a slot of {self.slots} at the fountain (locked until the weekly reset, "
                f"or 1,000 strands)")


def buffs(player: PlayerState) -> Buffs:
    """The Memorial's buffs: unlocked once an echo is in (any prestige), slots by prestige, the current selection."""
    s = state(player)
    unlocked = {e[5] for e in ENGRAMS} if s.prestige else {e[5] for e in ENGRAMS if e[0] in s.handed_in}
    slots = SLOTS[min(s.prestige, len(SLOTS) - 1)] if unlocked else 0
    if unlocked and (divination.recovered_bots(player)[0] or 0) >= 1:
        slots = min(5, slots + 1)
    v = _vars(player)
    active = ({e[5] for e in ENGRAMS if v.get(ACTIVE_VAR.format(e[1]))}
              if any(ACTIVE_VAR.format(e[1]) in v for e in ENGRAMS) else None)
    return Buffs(unlocked, slots, active)
