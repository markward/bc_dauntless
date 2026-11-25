"""A ShipClass's row-backed state for a test (C runtime phase 2 T20 slice
20-S, Rulings AUD-5, T13-1; native/src/host/ships_native.h).

The ship's twelve subsystem slots, its powered-consumer list, its target,
target subsystem, target-offset flag and manual offset, its hurtable /
invincible / stationary flags, its alert level and its AI root are its
native record's (C runtime phase 2 Task 13), and so are its speed record,
SetSpeed's command, the angular setpoint, the stored turn goal and the
goal's ownership of the setpoint (T20 slice 20-M1, whose five owned
descriptors are deleted: a write carries the descriptor's side effect, a
setpoint or goal write clears `_turn_goal_owns_setpoint`, and a value the
record cannot hold raises TypeError), and its body rate, drift snapshot,
keyboard turn fraction, velocity vector and commanded acceleration (20-M2:
a point reads a fresh TGPoint3, an unset body rate reads AttributeError as
the deleted attribute did), its cached shield hull box and its AI due stamp
(20-M2). Until T20 a test reached them
through 22 class attributes of these names (ships._ShipField, a test-only
bridge); they are deleted, and a write to an old name would make a plain
instance attribute nothing reads. ``put`` is the bridge's raw write
(``_dauntless_host.ship_set_members``: no attach, no event, refused off the
main thread), ``get`` its raw read (``ship_members``), each by the deleted
attribute's name. A test that asserts behaviour calls the App methods
(GetHull, SetTarget, ...); production code never uses these.

``put`` writes a ShipClass's record and nothing else: what is no ShipClass
raises TypeError, and a name the record does not answer raises
AttributeError (an attribute of a member's name on a test double would read
as a record write and be none; T20 slice 20-M2 fix round 1). A test double
sets its own attributes. ``get`` reads any other object's attribute (a
weapon's ``_target``), as tests/helpers/sub_members.py does.
"""

#: The deleted attributes: the bridge's, in its order, then T20 slices
#: 20-M1's and 20-M2's motion descriptors' (tests/unit/test_p2_exit.py
#: clause 7 reads them; tests/unit/test_owned_field_guard_cxx.py lists their
#: C++ literals).
NAMES = (
    "_sensor_subsystem", "_impulse_engine_subsystem", "_warp_engine_subsystem",
    "_torpedo_system", "_phaser_system", "_pulse_weapon_system",
    "_tractor_beam_system", "_shield_subsystem", "_power_subsystem",
    "_repair_subsystem", "_cloaking_subsystem", "_hull", "_powered_consumers",
    "_target", "_target_subsystem", "_use_target_offset",
    "_manual_target_offset", "_hurtable", "_invincible", "_stationary",
    "_alert_level", "_ai",
    # T20 slice 20-M1: the speed record, SetSpeed's command, the angular
    # setpoint, the stored turn goal and its ownership of the setpoint (the
    # deleted owned descriptors'; native/src/host/ship_motion_native.h).
    "_current_speed", "_speed_setpoint", "_target_angular_velocity_setpoint",
    "_turn_goal", "_turn_goal_owns_setpoint",
    # T20 slice 20-M2: the body rate (a TGPoint3; never None), the inertial
    # drift snapshot and the keyboard turn fraction (a TGPoint3 or None),
    # the motion law's velocity vector `(vx, vy, vz, speed)` and its
    # commanded acceleration `(ax, ay, az)` (a tuple of floats or None).
    "_current_angular_velocity", "_drift_velocity",
    "_target_angular_velocity_fraction", "_motion_vel", "_acceleration",
    # ... and its last two owned descriptors': the cached shield hull box
    # (None, or ((cx, cy, cz), (hx, hy, hz)); a write of anything else is
    # refused, counted in setter_refusals) and the AI roster's due stamp (a
    # float; NaN = no stamp).
    "_shield_hull_box", "_ai_next_walk_due")

_NAMES = frozenset(NAMES)


def names() -> frozenset:
    """Every name the record answers."""
    return _NAMES


def is_ship_member(obj, name) -> bool:
    """Whether `name` is `obj`'s record member: a ShipClass's of NAMES."""
    if name not in _NAMES:
        return False
    from engine.appc.ships import ShipClass
    return isinstance(obj, ShipClass)


def put(obj, **members) -> None:
    """Raw writes of the ShipClass `obj`'s record members (``_hull=h``,
    ``_ai=None``, ...), in order: no attach, no event. A motion member's
    write keeps its deleted descriptor's side effect (a setpoint or goal
    write clears ``_turn_goal_owns_setpoint``) and its refusals (TypeError,
    nothing written). What is no ShipClass raises TypeError, nothing
    written; a name the record does not answer raises AttributeError."""
    from engine.appc.ships import ShipClass
    if not isinstance(obj, ShipClass):
        raise TypeError("ship_members.put: %s is no ShipClass (it writes a "
                        "ship's record only; a double sets its own "
                        "attributes)" % type(obj).__name__)
    # (Imported at use: a pytest plugin module imports this one before
    # conftest makes the host extension importable.)
    import _dauntless_host as _h
    for k, v in members.items():
        _h.ship_set_members(obj, **{k: v})


def get(obj, name, *default):
    """`obj`'s record member `name` as the deleted attribute read it;
    ``getattr(obj, name[, default])`` for anything else."""
    if is_ship_member(obj, name):
        import _dauntless_host as _h
        return _h.ship_members(obj, name)
    return getattr(obj, name, *default)
