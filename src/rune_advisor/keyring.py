"""The steel key ring: which keys are on it.

The ring (a One Small Favour reward, on the tool belt since 2018) holds 11 keys, and a key on it opens its door
without being taken off (the wiki's Steel key ring page). The game keeps one bit per key in FAVOUR_KEYRING, and the
achievement "Are You The Keymaster?" tests every one of them, so the export already carries the ring as that
achievement's tests: complete = all 11 keys on the ring, else each test (named by the key) says whether its key is.
No variable of our own is needed (bits 7 and 10 of the variable are tested by nothing; the enchanted key could once
go on the ring and no longer can).
"""

from __future__ import annotations

from .models import PlayerState

ACHIEVEMENT = "Are You The Keymaster?"

# The ring's keys in its own order, as the achievement's tests name them, with the door each opens (the wiki).
KEYS = {
    "Brass key": "the Edgeville Dungeon back door (house west of the Cooks' Guild)",
    "Shiny key": "the Temple of Ikov back door (McGrubor's Wood shed)",
    "Metal key": "the Desert Mining Camp's main gate",
    "Wrought iron key": "the door to the special mining area in the Desert Mining Camp cave",
    "Dusty key": "the Taverley Dungeon gate to the blue dragons",
    "Battered key": "the Elemental Workshop (Seers' Village)",
    "Maze key": "Melzar's Maze front door",
    "Crystal-mine key": "the Haunted Mine's locked doors",
    "Ancestral key": "the River Elid cave north of Nardah",
    "Shortcut key": "the two Meiyerditch shortcut doors",
    "New key": "the Mourner tunnels' west basement door (dark beasts, the Temple of Light)",
}


def on_ring(player: PlayerState) -> frozenset[str] | None:
    """The keys on the ring, or None when the export says nothing (no achievement data)."""
    a = (getattr(player, "achievements", None) or {}).get(ACHIEVEMENT)
    if a is None:
        return None
    if a.completed:
        return frozenset(KEYS)
    tests = [r for r in (a.requirements or []) if r.get("description") in KEYS]
    if not tests:
        return None
    return frozenset(r["description"] for r in tests if r.get("complete"))
