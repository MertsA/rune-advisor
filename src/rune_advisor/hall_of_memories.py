"""The Hall of Memories' five named memory-storage bots (https://runescape.wiki/w/Hall_of_Memories,
https://runescape.wiki/w/Template:Memory_storage_bots, the five bots' pages; read 2026-12-09).

The Archivist hands them out in order, each charged by 250 splashes on one memory type and handed back for a lump of
Divination xp (10,000 for Aagi up to 50,000 for Cres) and a permanent effect. As the planner sees it each bot still
to recover is an xp resource from its memory type's level: its price is the 250 splashes, which are Hall training
the level plan pays at its own rate (Resource.train_hours), and the hand-in. The bot's xp is taken as boosted by
xp modifiers, as the wiki says of the backup bots' 10,000 (ASSUMED for the named five: their pages don't say).
Backup bots after the five are a training row (divination.backup_bot_rate).

The effects are unlocks, listed with each bot: Aagi one more Memorial to Guthix buff, Seren 5 more memory strands a
batch (anywhere: memorial_to_guthix counts it once recovered), Juna more chronicle fragments, Sword of Edicts
faded memories at 2% of a jar (divination counts it), Cres 1 more energy a memory converted to energy (not
modelled). Where the player stands: divination.recovered_bots (the Data Recovery achievement's tests read
DIVCHAMBER_RECOVERY_PROGRESS at 2..6).
"""

from __future__ import annotations

from .mechanics import divination
from .mechanics.profile import outfit_bonus
from .models import PlayerState
from .resources import Resource

# (bot, memory type, xp, effect), in the Archivist's order
BOTS = [
    ("Aagi", "Lustrous", 10_000, "one more Memorial to Guthix buff active at a time"),
    ("Seren", "Brilliant", 20_000, "5 more memory strands a batch, everywhere"),
    ("Juna", "Radiant", 30_000, "a higher chance of chronicle fragments"),
    ("Sword of Edicts", "Luminous", 40_000, "faded memories fill 2% of a jar"),
    ("Cres", "Incandescent", 50_000, "1 more divine energy a memory converted to energy"),
]
BOT_MEMORIES = 250
RESOURCE = "Hall of Memories: {} memory-storage bot"


def resources(player: PlayerState) -> list[Resource]:
    """Each named bot not yet recovered, a Divination xp resource from its memory type's level."""
    if not player.members:
        return []
    done, known = divination.recovered_bots(player)
    note = "" if done is not None else "; none taken as recovered: Data Recovery isn't in the export (ASSUMED)"
    memories = {m["memory"]: m for m in divination.data().get("hall_of_memories", {}).get("memories", [])}
    out = []
    for bot, memory, xp, effect in BOTS[done or 0:]:
        m = memories.get(memory)
        if m is None:
            continue
        train = BOT_MEMORIES * divination.hall_splash_seconds(m, "afk") / 3600
        out.append(Resource(
            name=RESOURCE.format(bot),
            source=(f"the Archivist: {BOT_MEMORIES} {memory.lower()} memories (~{train * 60:.0f} min of Hall "
                    f"training), {divination.BOT_SECONDS:g} s to hand in (ASSUMED); unlocks {effect}; xp taken as "
                    f"boosted by the Divination outfit (ASSUMED){note}"),
            xp_fn=lambda lv, x=xp: x * (1 + outfit_bonus(player, "Divination")[0]), units=1,
            hours_per_unit=train + divination.BOT_SECONDS / 3600, train_hours=train, skills={"Divination"},
            cadence="once", min_level=m["level"]))
    return out
