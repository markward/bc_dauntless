"""Guard: a field the C++ mirror owns has no copy in __dict__ (native App
layer Stage 3a; our design). Reading or writing `obj.__dict__["_x"]` (or
`.get` / `.pop` / an `in` test) on such a name bypasses the row and sees
a stale or missing value, silently. Only engine/appc/native_combat.py (the
descriptor itself) may touch it. Parses with `ast`, like
test_path_indirection.py. A line carrying `# owned-guard: <reason>` is exempt.

Blind spots (a hole is not a licence): aliases (`d = obj.__dict__;
d["_x"]`), `vars(obj)[...]`, non-literal keys, an `in` test only on the
first Compare operator, an adopted watcher's `_value` (not a listed name),
and it does not scan tools/.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import ast

import _dauntless_host as _h
import inspect
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_AUTHORITY = PROJECT_ROOT / "engine" / "appc" / "native_combat.py"
_ESCAPE = "# owned-guard:"
_EXEMPT_FILES = {
    # Tests the descriptor itself on a test-only class; marked per line too.
    PROJECT_ROOT / "tests" / "unit" / "test_native_owned_fields.py",
    PROJECT_ROOT / "tests" / "unit" / "test_owned_field_guard.py",
}

OWNED_NAMES = frozenset({
    # (C runtime phase 2 Task 9: every subsystem field owned by Stages 3a,
    # 3d and 7b -- power, shields, cloak, conditions, geometry, beam
    # visuals, structure, config -- is a member of the subsystem's native
    # record, subsystems_native.h, and no longer an owned field: no dict
    # copy can exist, tests/unit/test_subsystems_native.py pins it; Task 10
    # did the same for the repair queue, its notified set and
    # _in_repair_queue.)
    # Stage 3b: every weapon field K0, K1 and K2 write -- native weapon
    # record members since C runtime phase 2 Task 11 (subsystem_members.h
    # the weapon parts and kinds). (SetupProperties' `_charge_level` and
    # `_num_ready` left with Task 11c: written into the record from C; the
    # ammo's `_available` with Task 11c: the ammo type's native record;
    # `_target_offset` with the torpedo's record, Task 11c; the ship's
    # `_target` is its native record since Task 13.)
    # Stage 3c: ship motion, the AI due and the articulation pose state
    # (ships.py, objects.py).
    # (`_velocity` left with the torpedo's record, Task 11c: an object's is
    # its record's since Task 8.)
    # (`_current_speed`, `_target_angular_velocity_setpoint` and
    # `_turn_goal_owns_setpoint` left with T20 slice 20-M1: the ship's native
    # record's members, tests/helpers/ship_members.py NAMES; and
    # `_current_angular_velocity`, `_drift_velocity`, `_motion_vel`,
    # `_acceleration`, `_target_angular_velocity_fraction` and
    # `_ai_next_walk_due` with 20-M2.)
    # (the articulation pose state: the ship's native record's members
    # since C runtime phase 2 Task 16, articulation_native.h)
    # (Stage 3c's torpedo fields the row owned left with C runtime phase 2
    # Task 11c: the torpedo's native record, torpedoes_native.h.)
    # Stage 3d: the condition scalars Python alone writes (subsystems.py,
    # ships.py).
    # (Stage 3d's two fields the native damage chain writes: native record
    # members since Task 9.)
    # Stage 4b: the death family -- native record members since C runtime
    # phase 2 Task 8 (objects_native.h), no longer owned fields.
    # Stage 4d Task 1: a ship's nebula-scaled sensor range -- native record
    # members since C runtime phase 2 Task 16 (nebula_sensor.h).
    # Stage 4d Task 4: a drifter's scripted spin and its frame -- native
    # record members since Task 8.
    # (Stage 4d Task 5's warp engine state, transition, slide and placement:
    # its kind record's members since T20 slice 20-WE.)
    # Stage 7b Task 2: a subsystem's geometry, beam visuals and structure
    # (B1 + B2) are native record members since Task 9 (the weapons'
    # `_damage_radius_factor` too; its last owned copy, the torpedo's, left
    # with Task 11c).
    # Stage 7b Task 3: a ship's mounts (B3; ships.py ShipClass) and an
    # object's core (B4; objects.py). `_hidden`,
    # `_scale`, `_mass` and `_static` collide with UI and character fields:
    # those lines carry escapes. (The ship's slots, consumers, target, lock,
    # offsets, AI root and flags are its native record since C runtime
    # phase 2 Task 13 fix round 1: no descriptor owns them; `_shield_hull_box`
    # since T20 slice 20-M2.)
    # (B4's `_scale`, `_hidden`, `_mass`, `_static`, the splash: native
    # record members since Task 8.)
    # Stage 7b Task 4: the power, sensor, impulse, shield, repair and cloak
    # config (B5; subsystems.py) and the weapon config (B6;
    # weapon_subsystems.py). (`_max_angular_accel`'s last owned copy, the
    # torpedo's, left with Task 11c; the class defaults POWER_MODE,
    # DRAWS_DIRECT_FROM_MAIN and CLOAK_RESERVE_DRAIN_PER_SECOND with T20
    # slice 20-NC: plain class constants, each instance's value the
    # subsystem record's member, written at init.)
    # (Task 11: the weapon config's `_power_setting`, `_firing_chain_mode`,
    # `_single_fire`, `_selected_slot`, `_ammo_by_slot`, `_power_level`,
    # `_mode` and `_skew_fire` are native weapon record members, and the
    # pulse watcher's `_watch_checks` is the pulse record's, ruling T10-2.)
    # (SetupProperties' `_max_charge`, `_min_firing_charge`,
    # `_normal_discharge_rate`, `_recharge_rate`, `_cooldown_time`,
    # `_max_ready`, `_immediate_delay` and `_reload_delay` left with C
    # runtime phase 2 Task 11c: written into the weapon record from C; the
    # ammo's `_unlimited` and `_max_torpedoes` with Task 11c too: the ammo
    # type's native record, ammo_native.h.)
    # (Stage 7b Task 5's MetaNebula config, B8 -- `_damage`, `_spheres`,
    # `_fbm`, `_seed` -- left with T20 slice 20-NC: the nebula's Object
    # record's members, objects_native.h, no descriptor. The torpedo's, B7,
    # is its native record since C runtime phase 2 Task 11c.)
    # (Stage 7d Task 5's containing set: a native record member since
    # Task 8.)
    # Stage 7c Task 2: a ship's control inputs (ships.py ShipClass).
    # `_target` is listed above (the weapons').
    # (`_insystem_warp_transit` left with C runtime phase 2 Task 15: the
    # flight is native, travel_native.h, no descriptor.)
    # (`_speed_setpoint` and `_turn_goal` left with T20 slice 20-M1: the
    # ship's native record's members, tests/helpers/ship_members.py NAMES.)
    # Stage 7c Task 3: a ship's AI tree (ships.py ShipClass `_ai`). The AI
    # nodes' and conditions' own fields (Stage 5c, 7c, 9+10 A2/B4) left
    # this list with C runtime phase 2 Task 17: they are C members of the
    # native record now, never in __dict__, and the five Python-object
    # slots (`_script_instance`, `_preprocessing_instance`,
    # `_preprocessing_method`, `_evaluation_function`, a ConditionScript's
    # `_instance`) live in __dict__ BY DESIGN, written only by C
    # (tests/unit/test_ai_native_objects.py).
})
# (_TORPEDO_OWNED left with C runtime phase 2 Task 11c: a torpedo's members
# are its native record's, torpedoes_native.h, with no descriptor over
# them; test_torpedoes_native.py pins that none is in its dict.)


def _is_dict_attr(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "__dict__"


def _const_str(node):
    return node.value if (isinstance(node, ast.Constant)
                          and isinstance(node.value, str)) else None


def violations(source: str):
    """(line, name) for each __dict__ access naming an owned field."""
    lines = source.splitlines()
    tree = ast.parse(source)
    out = []
    for node in ast.walk(tree):
        hit = None
        if isinstance(node, ast.Subscript) and _is_dict_attr(node.value):
            hit = _const_str(node.slice)
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("get", "pop", "setdefault")
              and _is_dict_attr(node.func.value) and node.args):
            hit = _const_str(node.args[0])
        elif (isinstance(node, ast.Compare) and len(node.ops) == 1
              and isinstance(node.ops[0], (ast.In, ast.NotIn))
              and _is_dict_attr(node.comparators[0])):
            hit = _const_str(node.left)
        if hit in OWNED_NAMES and _ESCAPE not in lines[node.lineno - 1]:
            out.append((node.lineno, hit))
    return out


def test_owned_name_list_matches_the_code():
    """Every owned field of every class in the modules that declare them:
    the subsystems (3a), the weapons (3b), the ships and objects (3c), the
    nebulae (7b), a ship's AI tree (7c) and the torpedoes' row-owned
    descriptors (3c, 7b). The ai module is still scanned: it must declare
    no owned field (Task 17)."""
    from engine.appc import (ai, native_combat, nebula, objects, projectiles,
                             ships, subsystems, weapon_subsystems)
    derived = set()
    for module in (subsystems, weapon_subsystems, ships, objects, nebula,
                   ai):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            derived.update(n for n, _f in native_combat._owned_fields_of(cls)
                           if n != "_value")
    # The torpedo has no owned descriptor (Task 11c: its native record).
    assert not [n for n, v in vars(projectiles.Torpedo).items()
                if isinstance(v, _h.OwnedDescr)]
    assert derived == OWNED_NAMES


def test_no_dict_access_to_an_owned_field():
    bad = []
    for root in ("engine", "tests"):
        for path in (PROJECT_ROOT / root).rglob("*.py"):
            if path == _AUTHORITY or path in _EXEMPT_FILES:
                continue
            try:
                src = path.read_text(encoding="utf-8")
                found = violations(src)
            except (SyntaxError, UnicodeDecodeError):
                continue    # Python 1.5 probe sources and the like
            bad += [f"{path.relative_to(PROJECT_ROOT)}:{ln} {name}"
                    for ln, name in found]
    assert not bad, "owned field read through __dict__:\n" + "\n".join(bad)


def test_the_scan_catches_each_shape(monkeypatch):
    """The scan's shapes, on a synthetic owned name (T20 slice 20-NC took
    the nebula's names off the list; the scan is the subject here)."""
    import sys
    monkeypatch.setattr(sys.modules[__name__], "OWNED_NAMES",
                        OWNED_NAMES | {"_owned_example"})
    for snippet in ('o.__dict__["_owned_example"]',
                    'o.__dict__.get("_owned_example")',
                    'o.__dict__.pop("_owned_example", 0)',
                    '"_owned_example" in o.__dict__',
                    'n.__dict__.setdefault("_owned_example", 0)'):
        assert violations(snippet), snippet
    assert not violations('handle_of(o)')
    assert not violations('o.__dict__["_not_owned"]')
    assert not violations(
        'o.__dict__["_owned_example"]  # owned-guard: test')
