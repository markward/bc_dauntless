"""The deleted native_combat._globals and its row lists, FROZEN (T20 slice
20-I3b commit C5: THE GLOBALS TABLE is C, native/src/host/mirror_globals.h).
Verbatim from native_combat.py at c6d357701, with the deleted player reads
(_current_player, _player_handle) it called. Test-only: never imported by
engine/. tests/unit/test_mirror_globals_native.py compares the C table's
push, key for key and value for value, with it."""
import _dauntless_host as _h

_SENSOR_DIALS = ("sensorless_range_gu", "cloak_bubble_cap_gu",
                 "overboost_threshold", "min_blocker_radius_gu",
                 # sensor_media's identity thresholds (Stage 5b B9: the
                 # native subsystems_hidden reads them).
                 "field_unknown_threshold", "nebula_unknown_threshold")
_CONSTANTS = ("CONCEAL_K", "LOCK_BREAK_T", "HYSTERESIS",
              "PROFILE_CONCEALMENT_CAP", "CLOAK_RANGE_FACTOR",
              "CLOAK_DETECTION_BASE_GU")


# engine/appc/tractor.py's force constants, pushed by their own names.
_TRACTOR_CONSTANTS = (
    "TRACTOR_REFERENCE_MASS", "TRACTOR_REFERENCE_SPEED_GUPS",
    "TRACTOR_MAX_SPEED_GUPS", "TRACTOR_FALLBACK_MASS",
    "TRACTOR_TOW_DRAG_FRACTION", "TRACTOR_DOCK_GENTLE_FRACTION",
    "TRACTOR_STANDOFF_MARGIN_GU")


# Native Global key -> weapon_subsystems module constant (K1 geometry).
_WEAPON_CONSTANTS = (
    ("TORPEDO_CONE_HALF_ANGLE", "_TORPEDO_CONE_HALF_ANGLE"),
    ("PULSE_RANGE_GATE_SECONDS", "_PULSE_RANGE_GATE_SECONDS"),
    ("PHASER_MAX_RANGE_GU", "PHASER_MAX_RANGE_GU"),   # K1's pump range gate
)


def _current_player():
    from engine.core import game
    g = game._current_game
    return None if g is None else getattr(g, "_player", None)


def _player_handle() -> int:
    from engine.appc import native_combat as nc
    p = _current_player()
    if p is None:
        return -1
    h = _h.handle_of(p) if hasattr(p, "__dict__") else None
    if type(h) is not int or (h >> nc._KIND_SHIFT) != nc._kind("Object"):
        return -1
    return h


def _globals() -> dict:
    """Every global can_detect reads, by Python name, from the Python's own
    values: the constants too, so no number is re-typed in C++."""
    import engine.dev_mode as dev_mode
    from engine import dev_nebula_dials
    from engine.appc import sensor_detection as sd
    from engine.appc import sensor_dials
    from engine.appc import sensor_occlusion as occ
    g = {name: sensor_dials.get(name) for name in _SENSOR_DIALS}
    g["conceal_cap"] = float(dev_nebula_dials.conceal_cap())
    g["dev_mode"] = 1 if dev_mode.is_enabled() else 0
    g["occ_enabled"] = 1 if occ.enabled() else 0
    g["enhanced_sensor_contest"] = 1 if sd.ENHANCED_SENSOR_CONTEST else 0
    for name in _CONSTANTS:
        g[name] = float(getattr(sd, name))
    from engine.appc import weapon_subsystems as ws
    for key, attr in _WEAPON_CONSTANTS:
        g[key] = float(getattr(ws, attr))
    for i, scale in enumerate(ws.PULSE_COST_SCALE_BY_POWER_SETTING):
        g["PULSE_COST_SCALE_%d" % i] = float(scale)
    # A cannon's native launch (launch deferral, Task 3): GetDamageScale.
    for i, scale in enumerate(ws.PULSE_DAMAGE_SCALE_BY_POWER_SETTING):
        g["PULSE_DAMAGE_SCALE_%d" % i] = float(scale)
    # K2: the dwell flush threshold and the shield ellipsoid scale.
    from engine.appc import combat
    g["BEAM_DWELL_FLUSH_S"] = float(ws.BEAM_DWELL_FLUSH_S)
    g["SHIELD_ELLIPSOID_AXIS_SCALE"] = float(combat.SHIELD_ELLIPSOID_AXIS_SCALE)
    # K3: the guidance lead term.
    from engine.appc import projectiles
    g["LEAD_ACCEL_K"] = float(projectiles._LEAD_ACCEL_K)
    # K1's 0.33 s timer gate: a class constant of WeaponSystem.
    g["FIRE_TIMER_THRESHOLD"] = float(ws.FIRE_TIMER_THRESHOLD)
    # K1's beam edge: the lit bank's beam-on countdown (combat fire events).
    g["BEAM_ON_DELAY_S"] = float(ws.BEAM_ON_DELAY_S)
    # K0: the phaser drain by power level, read at use (a module constant a
    # test may patch). Three entries, 0.0 past the table's end, and its
    # length: the kernel answers only the indices Python's table would.
    table = ws.PHASER_DISCHARGE_BY_POWER_LEVEL
    for i in range(3):
        g["PHASER_DISCHARGE_%d" % i] = (float(table[i]) if i < len(table)
                                        else 0.0)
    g["PHASER_DISCHARGE_LEN"] = len(table)
    # Tractors native (fire control native only, R7): the force constants
    # and K1's engage range, each read from its one Python home.
    from engine.appc import tractor
    for name in _TRACTOR_CONSTANTS:
        g[name] = float(getattr(tractor, name))
    g["TRACTOR_EPS"] = float(tractor._EPS)
    g["TRACTOR_MAX_RANGE_GU"] = float(ws.TRACTOR_MAX_RANGE_GU)
    # The native shield piece's 0.5 s cadence (phase 6 A1, Task 3).
    from engine.appc import subsystems
    g["SHIELD_CHARGE_PERIOD_S"] = float(subsystems.SHIELD_CHARGE_PERIOD_S)
    # The native power piece's 1.0 s interval (phase 6 A1, Task 4).
    g["POWER_INTERVAL"] = float(subsystems.PowerSubsystem.POWER_INTERVAL)
    # The native cloak piece's starvation threshold (phase 6 A1, Task 5).
    g["MIN_RESERVE_TO_HOLD_CLOAK"] = float(
        subsystems.CloakingSubsystem.MIN_RESERVE_TO_HOLD_CLOAK)
    # Articulation's state inputs (Stage 3c Task 11): the player, the dev
    # override and the alert levels state_for compares against.
    g["player_handle"] = _player_handle()
    g["art_dev_override"] = _h.art_dev_override_code()
    from engine.appc.ships import ShipClass
    g["RED_ALERT"] = int(ShipClass.RED_ALERT)
    g["YELLOW_ALERT"] = int(ShipClass.YELLOW_ALERT)
    return g
