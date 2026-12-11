"""Achievements advanced by doing an activity: kill counts and item drops.

Many achievements are tallies of one activity ("Cleanse the Gate of Elidinis. (X/25)") or need one
drop ("After the Flood": find Elidinis' memoir). Instead of a flat guess per tally unit, these are
costed from how fast the player can do the activity:
  * an item requirement (the test's description names a dropped item): expected kills to get it;
  * a kill count (the wiki description names a drop source or monster): one kill per unit.
Kill rates come from the guide methods the player can use (`drop_sources`, `actions_per_hour`),
else from the gear-based estimate for regular monsters (drops.estimated_kills_per_hour).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..cost import row_skills, typical_rate
from ..drops import drop_chance, estimated_kills_per_hour, kills_per_hour, level_needs, sources_of, tables

if TYPE_CHECKING:
    from .base import Context

MIN_SOURCE_NAME = 6
# Single-word names shorter than this ("Shadow", "Guard") are too generic to match in prose.
MIN_SINGLE_WORD_NAME = 8
MAX_NAME_WORDS = 6
_WORD = re.compile(r"[\w'\-.]+")
# A drop rarer than this per kill doesn't make killing the source a way to an achievement's item: shared
# tables reach down to 1/2,796,203 (the mega-rare rows the gem drop table carries onto Vyrewatch, which
# had them "advancing" Bury All through Hardened dragon bones, 2026-11-20).
MIN_ACHIEVEMENT_DROP_CHANCE = 1 / 10_000
_KILL_VERBS = re.compile(r"\b(kill|defeat|slay|cleanse|catch|pickpocket|loot|destroy|complete \d+ (?:runs|kills))", re.I)


@dataclass
class Rate:
    source: str
    per_hour: float  # kills/actions per hour
    how: str  # the method, or "estimated"
    # xp the activity trains while doing it: {skill: xp per hour} (the guide method's skills, or the
    # combat skill of an estimated kill rate). Earned on the way, so it lowers what the activity costs.
    xp_per_hour: dict[str, float] = field(default_factory=dict)
    needs: dict[str, int] = field(default_factory=dict)  # levels the source still wants (drops.level_needs): costed


# Monsters only one weapon or a mechanic kills, at the pace their page states for its method (the generic estimate
# assumes the player's best style and gear): monster -> (kills an hour, combat skill, how). Chompy birds: an ogre bow
# or ogre composite bow with ogre or brutal arrows, ogre bellows and swamp toads; "around 350-450 chompy bird kills
# per hour" (the Chompy Massacre page), the middle taken. The arrows used up aren't costed.
STATED_KILL_RATES = {
    "Chompy bird": (400.0, "Ranged", "the Chompy Massacre page's method (350-450 an hour; an ogre bow, bellowed "
                                     "toads)"),
}


class Activities:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self._guide: dict[str, Rate] | None = None
        self._names: dict[str, list[str]] | None = None
        self._by_source: dict[str, list[tuple[str, int]]] | None = None
        self._known: tuple[tuple, dict, dict] | None = None  # (player state, rates by source, hours by item)

    def _memo(self) -> tuple[dict, dict]:
        """Rates and item hours worked out for the player as they stand: dropped when xp or holdings change."""
        p = self.ctx.player
        state = (id(p), sum(s.xp for s in p.skills.values()), p.holdings_state, self.ctx.combat_style)
        if self._known is None or self._known[0] != state:
            self._known = (state, {}, {})
        return self._known[1], self._known[2]

    def _guide_rates(self) -> dict[str, Rate]:
        if self._guide is None:
            rates: dict[str, Rate] = {}
            p = self.ctx.player
            for skill in sorted({s for rows in self.ctx.cost.wiki_rows.values() for r in rows for s in row_skills(r)}):
                for row in self.ctx.cost.available_methods(skill, p.level(skill)):
                    kph = kills_per_hour(row, skill, typical_rate(row))
                    xp = {skill: typical_rate(row), **{s: float(v) for s, v in (row.get("side_xp") or {}).items()}}
                    for src in row.get("drop_sources") or []:
                        if kph and (src not in rates or kph > rates[src].per_hour):
                            rates[src] = Rate(src, kph, row["method"], xp)
            self._guide = rates
        return self._guide

    def rate(self, source: str) -> Rate | None:
        if r := self._guide_rates().get(source):
            return r
        rates, _ = self._memo()
        if source not in rates:
            rates[source] = self._estimated(source)
        return rates[source]

    def _estimated(self, source: str) -> Rate | None:
        if (stated := STATED_KILL_RATES.get(source)) is not None:
            per_hour, skill, how = stated
            xp = (tables()["monsters"].get(source) or {}).get("xp") or 0.0
            return Rate(source, per_hour, how, {skill: xp * per_hour} if xp else {},
                        needs=level_needs(self.ctx.player, source))
        if est := estimated_kills_per_hour(self.ctx.player, source, self.ctx.combat_style, levels=False):
            return Rate(source, est[0], "estimated kill rate", {est[1]: est[2]},
                        needs=level_needs(self.ctx.player, source))
        return None

    def item_hours(self, item: str) -> tuple[float, Rate] | None:
        """Expected hours to get one `item` as a drop, at the best source the player can do."""
        _, hours = self._memo()
        if item not in hours:
            hours[item] = self._item_hours(item)
        return hours[item]

    def _item_hours(self, item: str) -> tuple[float, Rate] | None:
        best = None
        for src, chance, qty in sources_of(item):
            if not isinstance(chance, (int, float)) or not chance or not (r := self.rate(src)):
                continue
            hours = 1 / (r.per_hour * min(1.0, chance * qty))
            # A source the player can fight now wins over one that wants a level first.
            if best is None or (bool(r.needs), hours) < (bool(best[1].needs), best[0]):
                best = (hours, r)
        return best

    def _name_index(self) -> dict[str, list[str]]:
        """Lower-case base name (no "(...)" suffix, no leading "The") -> source/monster names."""
        if self._names is None:
            index: dict[str, list[str]] = {}
            for n in set(tables()["sources"]) | set(tables()["monsters"]):
                base = re.sub(r"\s*\(.*\)$", "", n).removeprefix("The ").lower()
                if len(base) >= MIN_SOURCE_NAME and (" " in base or len(base) >= MIN_SINGLE_WORD_NAME):
                    index.setdefault(base, []).append(n)
            self._names = index
        return self._names

    def named_sources(self, text: str, need_verb: bool = True) -> set[str]:
        """Every source/monster named in an achievement description about killing, cleansing,
        catching... (matched as whole word sequences, singular or plural). `need_verb=False` matches any
        text (a training method's name: "Pickpocketing Vyrewatch tither")."""
        if need_verb and not _KILL_VERBS.search(text):
            return set()
        index = self._name_index()
        words = [w.strip(".-'") for w in _WORD.findall(text.lower())]
        found = set()
        for i in range(len(words)):
            for j in range(i + 1, min(len(words), i + MAX_NAME_WORDS) + 1):
                phrase = " ".join(words[i:j])
                for cand in (phrase, phrase.removesuffix("s"), phrase.removesuffix("es")):
                    found.update(index.get(cand, []))
        return found

    def source_in(self, text: str) -> Rate | None:
        """The fastest doable source/monster named in an achievement description about killing."""
        rates = [r for n in self.named_sources(text) if (r := self.rate(n))]
        return max(rates, key=lambda r: r.per_hour, default=None)

    def achievements_at(self, source: str) -> list[tuple[str, int]]:
        """Unfinished achievements (name, RuneScore) that killing/looting `source` advances: kill counts
        that name it, or item requirements it drops at MIN_ACHIEVEMENT_DROP_CHANCE or better. An item the
        player already holds needs no drop (bury the banked bones)."""
        if self._by_source is None:
            index: dict[str, list[tuple[str, int]]] = {}
            held = {n.lower() for n, q in self.ctx.player.holdings.items() if q > 0}
            for a in self.ctx.player.achievements.values():
                if a.completed or a.runescore <= 0:
                    continue
                srcs = set()
                if any((t.get("totalValue") or 0) > 1 for t in a.requirements):
                    srcs |= self.named_sources(self.ctx.achievement_descriptions.get(a.name, ""))
                for t in a.requirements:
                    item = t.get("description")
                    if t.get("complete") or not item or item.lower() in held:
                        continue
                    srcs |= {src for src, chance, _ in sources_of(item)
                             if (drop_chance(chance)[0] or 0) >= MIN_ACHIEVEMENT_DROP_CHANCE}
                for src in srcs:
                    index.setdefault(src, []).append((a.name, a.runescore))
            self._by_source = index
        return self._by_source.get(source, [])
