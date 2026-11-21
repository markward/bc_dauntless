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
    "_power_wanted", "_power_received", "_efficiency", "_power_factor",
    "_current_shields", "_ramp_fraction", "_charge_accum",
    "_available_power", "_main_battery_power", "_backup_battery_power",
    "_main_conduit_current", "_backup_conduit_current",
    "_interval_elapsed", "_power_dispensed", "_power_wanted_total",
    "_breach_fired", "_cloak_state", "_transition_elapsed",
    "_backup_reserve", "_cannot_complete_notified",
    # Stage 3b: every weapon field K0, K1 and K2 write.
    "_charge_level", "_firing", "_depleted", "_beam_on_countdown", "_dwell",
    "_target", "_target_offset", "_fire_timer", "_fire_held",
    "_held_target", "_held_offset", "_target_list", "_force_update",
    "_group_fire_mode", "_last_weapon_idx", "_last_group_fired",
    "_cooldown_remaining", "_reload_timers", "_reload_advanced_at",
    "_num_ready", "_last_fire_time", "_last_system_fire_time", "_available",
    "_next_emitter_index", "_was_firing", "_engage_state",
    # Stage 3c: ship motion, the AI due and the articulation pose state
    # (ships.py, objects.py).
    "_current_speed", "_current_angular_velocity", "_velocity",
    "_drift_velocity", "_motion_vel", "_acceleration",
    "_target_angular_velocity_setpoint", "_target_angular_velocity_fraction",
    "_turn_goal_owns_setpoint", "_ai_next_walk_due",
    "_articulation_poses", "_articulation_transitions",
    # Stage 3c: the torpedo fields the row owns (projectiles.py; the
    # _OwnedTorp descriptors are not OwnedField, so listed apart).
    "_age", "_last_seen_target_pos", "_last_target_vel", "_mount_key",
    # Stage 3d: the condition scalars Python alone writes (subsystems.py,
    # ships.py).
    "_max_condition", "_disabled_percentage", "_repair_complexity",
    "_destroyed", "_invincible", "_critical", "_in_repair_queue",
    "_radiation_out", "_hurtable",
    # Stage 3d: the two fields the native damage chain writes.
    "_condition", "_threshold_state",
    # Stage 4b: the death family (objects.py DamageableObject).
    "_dead", "_dying", "_life_time",
    # Stage 4d Task 1: a ship's nebula-scaled sensor range (ships.py).
    "_nebula_sensor_saved", "_nebula_sensor_base",
    # Stage 4d Task 4: a drifter's scripted spin and its frame (objects.py).
    "_angular_velocity", "_angular_space",
    # Stage 4d Task 5: a warp engine's state, transition, slide and
    # placement (subsystems.py WarpEngineSubsystem).
    "_warp_state", "_transition_remaining", "_dewarp_drive", "_placement",
    # Stage 7b Task 2: a subsystem's geometry, beam visuals and structure
    # (B1 + B2; subsystems.py ShipSubsystem). `_radius` is ObjectClass's
    # too (owned since 7b Task 3); `_children` collides with UI widgets'
    # `_children`: those lines carry escapes.
    "_radius", "_parent_subsystem", "_parent_ship", "_property",
    "_children", "_position", "_direction", "_up", "_right",
    "_arc_width_lo", "_arc_width_hi", "_arc_height_lo", "_arc_height_hi",
    "_arc_set", "_length", "_length_texture_tile_per_unit",
    "_phaser_width", "_main_radius", "_core_scale", "_taper_radius",
    "_taper_ratio", "_taper_min_length", "_taper_max_length",
    "_perimeter_tile", "_texture_speed", "_num_sides",
    "_outer_shell_color", "_inner_core_color", "_max_damage",
    "_max_damage_distance", "_damage_radius_factor",
    # Stage 7b Task 3: a ship's mounts (B3; ships.py ShipClass) and an
    # object's core (B4; objects.py). `_radius` is listed above; `_hidden`,
    # `_scale`, `_mass` and `_static` collide with UI and character fields:
    # those lines carry escapes.
    "_sensor_subsystem", "_cloaking_subsystem", "_hull", "_phaser_system",
    "_pulse_weapon_system", "_tractor_beam_system", "_torpedo_system",
    "_impulse_engine_subsystem", "_warp_engine_subsystem",
    "_power_subsystem", "_powered_consumers", "_repair_subsystem",
    "_shield_subsystem", "_shield_hull_box",
    "_scale", "_hidden", "_mass", "_static", "_splash_damage",
    "_splash_damage_radius",
    # Stage 7b Task 4: the power, sensor, impulse, shield, repair and cloak
    # config (B5; subsystems.py) and the weapon config (B6;
    # weapon_subsystems.py). `_queue`, `_mode` and `_max_angular_accel`
    # collide (crew speech, cameras, the Torpedo's own): those lines carry
    # escapes.
    "POWER_MODE", "DRAWS_DIRECT_FROM_MAIN", "CLOAK_RESERVE_DRAIN_PER_SECOND",
    "_is_on", "_normal_power", "_power_percentage_wanted",
    "_base_sensor_range", "_probe_ids", "_known_objects", "_max_speed",
    "_max_accel", "_max_angular_velocity", "_max_angular_accel",
    "_max_shields", "_charge_per_second", "_queue", "_transition_duration",
    "_max_charge", "_min_firing_charge", "_normal_discharge_rate",
    "_power_setting", "_recharge_rate", "_firing_chain_mode", "_single_fire",
    "_unlimited", "_max_torpedoes", "_selected_slot", "_ammo_by_slot",
    "_power_level", "_mode", "_cooldown_time", "_watch_checks", "_max_ready",
    "_immediate_delay", "_skew_fire", "_reload_delay",
    # Stage 7b Task 5: the torpedo's config, owned by its table row (B7;
    # projectiles.py; `_max_angular_accel`, `_target_offset` and
    # `_damage_radius_factor` are listed above), and MetaNebula's (B8;
    # nebula.py). `_damage` is both a torpedo's and a nebula's; `_seed`
    # collides with particle and thunder seeds (attribute reads only).
    "_ttl", "_guidance_lifetime", "_guidance_initial", "_target_ship",
    "_damage", "_spheres", "_fbm", "_seed",
    # Stage 7d Task 5: an object's containing set (objects.py ObjectClass).
    # DebrisChunk's plain `_containing_set` (no ObjectClass) carries escapes.
    "_containing_set",
    # Stage 7c Task 2: a ship's control inputs (ships.py ShipClass).
    # `_target` is listed above (the weapons').
    "_alert_level", "_insystem_warp_transit", "_manual_target_offset",
    "_speed_setpoint", "_stationary", "_target_subsystem", "_turn_goal",
    "_use_target_offset",
    # Stage 7c Task 3: the AI tree (ai.py; ShipClass `_ai`), with Stage 5c's
    # owned node scalars, lists and memos, which were never listed (spec
    # §9 trap 2). `_ship`, `_status`, `_conditions`, `_name`-like
    # collisions (WarpSequence / STSubsystemMenu `_ship`, actions.py and
    # ConditionEventCreator `_conditions`, UI `_status`) carry escapes.
    "_ai", "_ship", "_interruptable", "_ais", "_skip_dormant",
    "_current_child", "_contained_ai", "_preprocessing_instance",
    "_preprocessing_method", "_evaluation_function", "_conditions",
    "_activated", "_activation_failed", "_status", "_has_focus",
    "_got_focus_called", "_next_update_time", "_is_active_in_tree",
    "_focused_preprocessors", "_active_nodes", "_current_index",
    "_loops_remaining", "_last_preprocess_status",
    "_preprocess_arity_cache", "_evalfn_cache",
    # Stage 9+10 Task A2: PlainAI's script instance, TGCondition's active
    # flag and ConditionScript's instance (ai.py). `_active` and
    # `_instance` collide with module globals and other classes' fields
    # (attribute or vars() reads only, none through __dict__).
    "_script_instance", "_active", "_instance",
    # Stage 9+10 Task B4: a root's ET_AI_DONE flag (ai.py OwnedPresentBool).
    "_done_event_fired",
})
_TORPEDO_OWNED = frozenset({
    "_age", "_velocity", "_last_seen_target_pos", "_last_target_vel",
    "_mount_key",
    # Stage 7b Task 5: the config (B7).
    "_ttl", "_guidance_lifetime", "_guidance_initial", "_max_angular_accel",
    "_target_ship", "_target_offset", "_damage", "_damage_radius_factor",
})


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
    nebulae (7b), the AI tree (7c) and the torpedoes' row-owned descriptors
    (3c, 7b)."""
    from engine.appc import (ai, native_combat, nebula, objects, projectiles,
                             ships, subsystems, weapon_subsystems)
    derived = set()
    for module in (subsystems, weapon_subsystems, ships, objects, nebula,
                   ai):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            derived.update(n for n, _f in native_combat._owned_fields_of(cls)
                           if n != "_value")
    torp = {n for n, v in vars(projectiles.Torpedo).items()
            if isinstance(v, native_combat._OwnedTorp)}
    assert torp == _TORPEDO_OWNED
    # ... and the engine's own list of them (native_combat._TORP_OWNED: the
    # fields the torpedo audit skips and a registration moves in).
    assert set(native_combat._TORP_OWNED) == _TORPEDO_OWNED
    derived |= torp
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


def test_the_scan_catches_each_shape():
    for snippet in ('o.__dict__["_main_battery_power"]',
                    'o.__dict__.get("_cloak_state")',
                    'o.__dict__.pop("_efficiency", 0)',
                    '"_breach_fired" in o.__dict__',
                    's.__dict__["_current_speed"]',
                    't.__dict__.get("_mount_key")',
                    '"_articulation_poses" in s.__dict__'):
        assert violations(snippet), snippet
    assert not violations('handle_of(o)')
    assert not violations(
        'o.__dict__["_cloak_state"]  # owned-guard: test')
