"""A character's net worth: what its own inventories hold at Grand Exchange prices.

Every exported inventory the character owns counts (bank, money pouch, backpack, worn, the var-backed containers,
the metal bank...), each item at its GE price, an untradeable one through its best processing chain to something
with a price (`prices.Prices.value`, the same values `radv gp` uses). Coins count at face value. Left out:
reward currencies (points, not items), group storage (the group's, shown apart) and inventories that copy another
(`models.NOT_HELD`). An item with neither a price nor a chain is listed as unpriced, not guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import NOT_HELD, PlayerState
from .prices import Prices, Value

NOT_OWN = frozenset({"CURRENCIES", "PREMIUM_CURRENCY_INV", "GROUP_STORAGE"})
FACE_VALUE = {"Coins": 1.0}


@dataclass
class Line:
    inventory: str
    item: str
    count: int
    each: Value

    @property
    def gp(self) -> float:
        return self.count * self.each.gp


@dataclass
class Worth:
    lines: list[Line] = field(default_factory=list)
    unpriced: dict[str, int] = field(default_factory=dict)  # item -> count
    group_storage: float = 0.0

    @property
    def total(self) -> float:
        return sum(line.gp for line in self.lines)

    def by_inventory(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for line in self.lines:
            out[line.inventory] = out.get(line.inventory, 0.0) + line.gp
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def top(self, n: int) -> list[tuple[str, int, float, Value]]:
        """The n most valuable items across inventories: (item, count, gp, value each)."""
        merged: dict[str, tuple[int, Value]] = {}
        for line in self.lines:
            count, _ = merged.get(line.item, (0, line.each))
            merged[line.item] = (count + line.count, line.each)
        rows = [(item, count, count * v.gp, v) for item, (count, v) in merged.items()]
        return sorted(rows, key=lambda r: -r[2])[:n]


def _value(prices: Prices, item: str) -> Value | None:
    if item in FACE_VALUE:
        return Value(FACE_VALUE[item], "face value")
    return prices.value(item)


def net_worth(p: PlayerState, prices: Prices) -> Worth:
    w = Worth()
    for inv, items in p.inventories.items():
        if inv in NOT_HELD or inv in NOT_OWN and inv != "GROUP_STORAGE":
            continue
        for item, count in items.items():
            if count <= 0:
                continue
            v = _value(prices, item)
            if v is None:
                if inv != "GROUP_STORAGE":
                    w.unpriced[item] = w.unpriced.get(item, 0) + count
            elif inv == "GROUP_STORAGE":
                w.group_storage += count * v.gp
            else:
                w.lines.append(Line(inv, item, count, v))
    return w
