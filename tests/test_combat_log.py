"""The fight recorder (private/scripts/combat_log.py): decoding the game's combat vars and checking a recording
against the rotation simulator. Skipped in a checkout without the private overlay."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import pytest

from rune_advisor.mechanics import rotation

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "private" / "scripts" / "combat_log.py"
pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="private/scripts is not in this checkout")

RAW = {"Death's Swiftness": "RANGED_DEATHS_SWIFTNESS", "Snap Shot": "RANGED_SNAP_SHOT", "Piercing Shot": "RANGED_PIERCING_SHOT",
       "Rapid Fire": "RANGED_RAPID_FIRE"}
BAR = ["Death's Swiftness", "Rapid Fire", "Snap Shot", "Piercing Shot", "Ranged (ability)"]


@pytest.fixture(scope="module")
def log():
    spec = importlib.util.spec_from_file_location("combat_log", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _recording(bar: list[str], ticks: int = 600, start: int = 5000) -> dict:
    """A run as the bridge would deliver it, made from the simulator's own trace: each cast as its cooldown's
    START var changing, the adrenaline bar as a watched var in tenths of a percent, plus noise."""
    table = {a["name"]: a for a in rotation.abilities() if a["style"] == "ranged" and a["equipment"] == "any"}
    trace: list = []
    rotation.simulate(tuple(table[n] for n in bar), math.inf, gap=0, max_ticks=ticks, trace=trace)
    events, n = [], 0
    for t, key, before, after in trace:
        name = key.split("@")[0]
        n += 1
        events.append({"kind": "watch", "n": n, "tick": start + t, "name": "MYSTERY_BAR", "old": round(before * 10),
                       "new": round(after * 10)})
        if name in RAW:  # the plain attack has no cooldown var of its own: only the global cooldown shows it
            n += 1
            events.append({"kind": "watch", "n": n, "tick": start + t, "name": f"COMBATV2_COOLDOWN_{RAW[name]}_START",
                           "old": 0, "new": 100_000 + t})
            n += 1
            events.append({"kind": "var", "n": n, "tick": start + t, "name": f"COMBATV2_COOLDOWN_{RAW[name]}_START",
                           "old": 0, "new": 100_000 + t})  # the same change seen by the var stream too
        n += 1
        events.append({"kind": "watch", "n": n, "tick": start + t, "name": "COMBATV2_GLOBAL_COOLDOWN_START",
                       "old": 0, "new": 100_000 + t})
    events.append({"kind": "xp", "n": n + 1, "tick": start + 3, "skill": "RANGED", "gained": 40})
    events.append({"kind": "var", "n": n + 2, "tick": start + ticks - 1, "name": "UNRELATED_FLAG", "old": 0, "new": 1})
    return {"label": "fake", "bar": bar, "events": events}


def test_watch_list_covers_a_style_and_fits_the_plugins_limit(log):
    names = ["COMBATV2_COOLDOWN_RANGED_SNAP_SHOT_START", "COMBATV2_COOLDOWN_RANGED_SNAP_SHOT_END",
             "COMBATV2_COOLDOWN_MAGIC_SUNSHINE_START", "COMBATV2_GLOBAL_COOLDOWN_START", "COMBATV2_ADRENALINE_HISTORY",
             "COMBATV2_BUFF_NECROMANCY_NECROSIS_STACKS", "COMBATV2_REVOLUTION_NO_ULTIMATES", "COMBATV2_TARGET_SIDE_PANEL_X",
             "SLAYER_TARGET"]
    ranged = log.watch_names(names, "ranged")
    assert "COMBATV2_COOLDOWN_RANGED_SNAP_SHOT_START" in ranged and "COMBATV2_COOLDOWN_MAGIC_SUNSHINE_START" not in ranged
    assert {"COMBATV2_GLOBAL_COOLDOWN_START", "COMBATV2_ADRENALINE_HISTORY", "COMBATV2_REVOLUTION_NO_ULTIMATES"} <= set(ranged)
    assert "SLAYER_TARGET" not in ranged and "COMBATV2_TARGET_SIDE_PANEL_X" not in ranged
    assert "COMBATV2_COOLDOWN_MAGIC_SUNSHINE_START" in log.watch_names(names)
    real = log.all_var_names()
    if real:  # the dev plugin's id dump, when this checkout has one
        assert 100 < len(log.watch_names(real)) <= log.MAX_WATCH


def test_casts_are_read_from_cooldown_starts_once_each(log):
    run = _recording(BAR)
    seen = log.casts(run["events"])
    names = [c["ability"] for c in seen]
    assert names[0] in ("Rapid Fire", "Piercing Shot") and set(names) <= set(RAW) | {"Plain attack"}
    # The plain attack is a global cooldown no ability's cooldown starts with, named from the run's bar.
    assert "Plain attack" in names and "Ranged (ability)" in [c["ability"] for c in log.fight_casts(run)]
    # Each cast came through the watch and the var stream: counted once.
    assert len([c for c in seen if c["raw"] != "PLAIN"]) == sum(1 for e in run["events"] if e["kind"] == "watch" and "_COOLDOWN_RANGED_" in e["name"])
    assert log.ability_name("MAGIC_CHOKE") == "Asphyxiate" and log.ability_name("ATTACK_SEVER") == "Attack Sever (raw)"


def test_the_adrenaline_bar_is_found_among_the_changed_vars(log):
    run = _recording(BAR)
    (name, info), *_ = log.adrenaline_candidates(run["events"])
    assert name == "MYSTERY_BAR" and info["scale"] == 10 and info["drops"] > 0
    text = log.report(run, "MYSTERY_BAR", 10)
    assert "Snap Shot" in text and "change -25.0%" in text and "global cooldown starts" in text


def test_check_sets_the_recording_beside_the_simulator(log):
    run = _recording(BAR)
    same = log.check(run)
    assert "casts are in the same order" in same and "Ranged (ability)" in same
    assert "Snap Shot" in same and "game" in same and "sim" in same
    # A bar whose spenders the game "really" held back: the check names the first cast that differs.
    held = _recording(["Death's Swiftness", "Piercing Shot", "Ranged (ability)"])
    held["bar"] = BAR
    assert "first difference at cast" in log.check(held)
    with pytest.raises(SystemExit):
        log.check({"label": "x", "bar": ["Not An Ability"], "events": []})
