"""Personal best kill times as a limit on boss kill rates (the user, 2026-12-05: "The game records personal bests
for kill times for all bosses... a great reference on the upper limit of how fast a player can actually kill a
boss").

The game keeps one fastest time per instanced boss in BOSS_INSTANCE_SCORES_<BOSS> (fields packed into the
BOSS_INSTANCE_SCORES_<n> variables; the exporter lists each field since 0.5.0, lib/exported_vars.lua). An average
kill can't be quicker than the quickest one, so a rate from a guide or from the combat sim is held to
3600 / best time, and says so. A best time set in weaker gear than the player has now makes the limit too low;
nothing in the export says what a record was set in.

UNCHECKED, both to be read once on the beta against the instance interface's "fastest kill": that these fields
are those times, and their unit (taken as game ticks: the Fight Cave's and Fight Kiln's fields are two bits wider
than the bosses', which fits runs past 41 minutes in ticks). 0 = no kill recorded.
"""

from __future__ import annotations

from .models import PlayerState

PREFIX = "BOSS_INSTANCE_SCORES_"
UNIT_SECONDS = 0.6  # ASSUMED: the fields count game ticks

# The field's suffix for each boss page the planner rates (normal mode; hard-mode fields end _HARD). Not read:
# the Elite Dungeons' bosses (a share of a run, elite_dungeons.py), the Fight Cave and Kiln (a run), the heists.
FIELDS = {
    "General Graardor": "GRAARDOR", "K'ril Tsutsaroth": "KRIL", "Kree'arra": "KREEARRA",
    "Commander Zilyana": "ZILYANA", "Kalphite King": "KK", "Kalphite Queen": "KQ", "King Black Dragon": "KBD",
    "Queen Black Dragon": "QBD", "Corporeal Beast": "CORP_BEAST", "Giant mole": "MOLE", "Nex": "NEX",
    "Nex, Angel of Death": "NEX2", "Araxxi": "ARAXXI", "Araxxor": "ARAXXI", "Telos, the Warden": "TELOS",
    "Vorago": "VORAGO", "The Barrows: Rise of the Six": "ROTS", "Legiones": "LEGIONES", "Helwyr": "HELWYR",
    "Vindicta": "VINDICTA", "Vindicta & Gorvek": "VINDICTA", "Gorvek and Vindicta": "VINDICTA",
    "The Twin Furies": "TWINDEMONS", "Gregorovic": "SLISKE", "The Magister": "MENAPHOS_SLAYER_BOSS",
    "Solak, Guardian of the Grove": "SOLAK", "Raksha, the Shadow Colossus": "DINO_BOSS_SOLO",
    "Kerapac, the bound": "EGWD_BIK_BOSS", "TzKal-Zuk": "EGWD_JAS_BOSS", "Arch-Glacor": "EGWD_WEN_BOSS",
    "Croesus": "EGWD_FUL_BOSS", "Zamorak, Lord of Chaos": "EGWD_ZAMORAK_BOSS",
    "Hermod, the Spirit of War": "HERMOD_BOSS", "Rasial, the First Necromancer": "RASIAL_BOSS",
    "Zemouregal & Vorkath": "FORT_BOSS_ZEMO_VORKATH", "Vermyx, Brood Mother": "RAID_REBIRTH1_WYRM_BOSS",
    "Kezalam, the Wanderer": "RAID_REBIRTH1_BEAST_BOSS", "Nakatra, Devourer Eternal": "RAID_REBIRTH1_SLAYER_MASTER_BOSS",
    "Amascut, the Devourer": "AMASCUT_BOSS", "The Gate of Elidinis": "ELIDINIS_BOSS",
    "Beastmaster Durzag": "BEASTMASTER", "Yakamaru": "YAKAMARU",
}
for _n in ("Primus", "Secundus", "Tertius", "Quartus", "Quintus", "Sextus"):
    FIELDS[f"Legio {_n}"] = "LEGIONES"


def best_seconds(player: PlayerState, boss: str) -> float | None:
    """The player's fastest recorded kill of a boss in seconds; None with no record, or an export without it."""
    field = FIELDS.get(boss)
    value = (getattr(player, "vars", None) or {}).get(PREFIX + field) if field else None
    return value * UNIT_SECONDS if isinstance(value, int) and value > 0 else None


def held(player: PlayerState, boss: str, kills_per_hour: float) -> tuple[float, str | None]:
    """(kills an hour, note): a rate held to the player's best kill time, and what to say when that lowered it."""
    best = best_seconds(player, boss)
    if best is None or kills_per_hour <= 3600 / best:
        return kills_per_hour, None
    return 3600 / best, (f"held to your best kill, {best:,.0f} s ({3600 / best:,.1f} an hour; the model said "
                         f"{kills_per_hour:,.1f}; unit ASSUMED game ticks)")


def note(player: PlayerState) -> str | None:
    """A profile line: how many best times the export carries (so it is plain when the limit is in play)."""
    seen = sorted({f for b, f in FIELDS.items() if best_seconds(player, b) is not None})
    return f"boss best kill times read for {len(seen)} bosses: kill rates are held to them" if seen else None
