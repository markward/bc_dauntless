"""FROZEN ORACLE: the deleted Python weapon geometry (C runtime phase 2
Task 11 fix round 1).

weapon_subsystems._emitter_world_direction / _emitter_in_arc / _same_set /
_target_within_range_gu, copied verbatim from engine/appc/weapon_subsystems.py
at the commit that deleted them. The geometry is C now: one implementation in
native/src/combat/src/weapon_geometry.cc (emitter_world_direction,
emitter_in_arc, within_range) that the kernels' twins and the SDK methods' C
front-ends (weapons_native.cc: CalculateRoughDirection, PhaserBank.CanHit,
PhaserSystem._can_engage) both call; the engine names are bound to the
front-ends. This copy is the REFERENCE the differentials compare the C with
(tests/unit/test_native_weapon_geometry.py, tests/helpers/oracle_k2.py,
tests/helpers/posed_fight.py) and the scene filters some recorders use, so
those keep the arithmetic the vectors were recorded with. Never edit it to
match the C; the C changes to match this.
"""
from engine.appc.math import TGMatrix3, TGPoint3


def _emitter_world_direction(emitter, ship) -> TGPoint3:
    """The emitter's mount direction rotated into WORLD space.

    This is what BC's Weapon::CalculateRoughDirection returns.  Evidence:
    AI/Preprocessors.py:447-456 dots the result against a world-space target
    delta, and AI/PlainAI/IntelligentCircleObject.py:204,234 converts it
    world->model explicitly ("Change it to model space").

    DISTINCT from GetDirection(), which stays MODEL space — ConditionTorpsReady
    .py:128 dots that against a model-space restriction vector.  Do not conflate.

    Orphaned emitter (no owning ship): return the un-rotated body direction.

    Guards on hasattr, not isinstance(emitter, ShipSubsystem): _emitter_in_arc
    reuses this helper with duck-typed test doubles (see
    tests/unit/test_property_set_orientation.py::_FakeEmitter) that implement
    GetDirection() without subclassing ShipSubsystem.
    """
    local = emitter.GetDirection() if hasattr(emitter, "GetDirection") else None
    if not isinstance(local, TGPoint3):
        local = TGPoint3(0.0, 1.0, 0.0)     # BC model-forward default
    world = TGPoint3(local.x, local.y, local.z)
    if ship is not None and hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            world.MultMatrixLeft(rot)       # v_world = R . v_body (column-vector)
    return world


def _emitter_in_arc(emitter, ship, aim_world):
    """Returns True if `aim_world` (unit vector) lies inside the emitter's
    firing arc, rotated into world space via the ship's rotation.

    Emitters with explicit SetArcWidthAngles / SetArcHeightAngles use a
    yaw × pitch rectangular cone.  Bare emitters (no arc setters — i.e.
    torpedo tubes) fall back to a 90° dot-product check against the
    emitter's SetDirection.
    """
    if not hasattr(emitter, "GetDirection"):
        return True
    try:
        local_dir = emitter.GetDirection()
    except Exception:
        return True
    if not isinstance(local_dir, TGPoint3):
        return True
    world_dir = _emitter_world_direction(emitter, ship)

    # Emitter without explicit arc bounds (torpedo tubes) — fall back to
    # a 90° dot-product cone.  ShipSubsystem always exposes a typed
    # GetArcWidthAngles() returning wide defaults, so the trigger for the
    # arc check is the _arc_set flag set by SetProperty when an
    # EnergyWeaponProperty actually supplied bounds.  Bare test emitters
    # (no _arc_set attr at all) use the same typed-tuple probe as before.
    has_arc = getattr(emitter, "_has_arc", None)
    use_arc_check = (has_arc() if callable(has_arc)
                     else getattr(emitter, "_arc_set", None))
    if use_arc_check is None:
        arc_w = None
        if hasattr(emitter, "GetArcWidthAngles"):
            try:
                arc_w = emitter.GetArcWidthAngles()
            except Exception:
                arc_w = None
        use_arc_check = isinstance(arc_w, tuple) and len(arc_w) == 2
    if not use_arc_check:
        return (world_dir.x * aim_world.x
              + world_dir.y * aim_world.y
              + world_dir.z * aim_world.z) > 0.0
    arc_w = emitter.GetArcWidthAngles()

    # Up: rotate the stored body up axis directly into world space.
    up_local = emitter.GetUp() if hasattr(emitter, "GetUp") else TGPoint3(0.0, 0.0, 1.0)
    world_up = TGPoint3(up_local.x, up_local.y, up_local.z)
    if ship is not None and hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            world_up.MultMatrixLeft(rot)

    # Right = world_forward × world_up. Under the right-handed convention
    # (post 2026-06-18 un-mirror: AlignToVectors builds forward × up, det > 0,
    # and the renderer draws R with no reflection) this equals R·(forward×up)
    # = R·GetCol(0) = the TRUE starboard axis the player sees. Deriving it as a
    # cross of the rotated forward/up keeps gate and beam in one frame and is
    # handedness-correct without reading the stored _right. Matches
    # _strip_emit_position. See tests/unit/test_phaser_arc_handedness.py and
    # docs/superpowers/plans/2026-06-18-render-handedness-unmirror.md.
    world_right = TGPoint3(
        world_dir.y * world_up.z - world_dir.z * world_up.y,
        world_dir.z * world_up.x - world_dir.x * world_up.z,
        world_dir.x * world_up.y - world_dir.y * world_up.x,
    )

    # Project aim onto body frame.
    fwd_dot   = world_dir.x   * aim_world.x + world_dir.y   * aim_world.y + world_dir.z   * aim_world.z
    right_dot = world_right.x * aim_world.x + world_right.y * aim_world.y + world_right.z * aim_world.z
    up_dot    = world_up.x    * aim_world.x + world_up.y    * aim_world.y + world_up.z    * aim_world.z

    import math as _math
    yaw   = _math.atan2(right_dot, fwd_dot)
    pitch = _math.asin(max(-1.0, min(1.0, up_dot)))

    # Bounds are an unordered pair. Stock hardpoints author some larger-first
    # -- every Fed Starbase phaser, the Ambassador/Akira/Cardassian-station
    # belly phasers (cardstarbase.py: SetArcHeightAngles(1.745329, -0.087266))
    # -- and read literally that range is empty, so the bank never fires.
    # The getters keep the authored order; only the gate sorts.
    yaw_lo, yaw_hi = sorted(arc_w)
    arc_h = emitter.GetArcHeightAngles() if hasattr(emitter, "GetArcHeightAngles") else None
    if not (isinstance(arc_h, tuple) and len(arc_h) == 2):
        # Arc width set but height missing — allow any pitch.
        return yaw_lo <= yaw <= yaw_hi
    pitch_lo, pitch_hi = sorted(arc_h)
    return (yaw_lo <= yaw <= yaw_hi) and (pitch_lo <= pitch <= pitch_hi)


def _same_set(a, b) -> bool:
    """True iff `a` and `b` stand in the SAME set (identity). A setless
    object on either side shares a set with nothing. Interim weapon guard --
    see _target_within_range_gu."""
    from engine.systems import frames
    set_a = frames.containing_set(a)
    return set_a is not None and set_a is frames.containing_set(b)




def _target_within_range_gu(ship, target, max_range_gu: float) -> bool:
    """True iff `target` is within `max_range_gu` game units of `ship`.

    Shared fire-range gate for energy-weapon aggregators.  Legacy fixture
    support: if either object lacks GetWorldLocation, returns True so
    non-positional tests keep their previous behaviour.

    INTERIM GUARD (system-frames Plan 2, controller Ruling 5): a target whose
    containing set is not the SAME set as the firing ship's -- including a
    setless object on either side -- is out of range. The distance below is
    a raw set-local compare, meaningless across sets, and a cross-set beam is
    no longer drawn, so without this a bank could damage a ship in another
    set whose raw numbers happen to coincide. This is a stopgap until
    frame-aware weapon engagement lands (design spec §6 widening list); it
    makes a ship unable to phaser/tractor a target in a sibling region even
    when physically close. Same-set behaviour is unchanged.
    """
    if ship is None or target is None:
        return False
    if not hasattr(ship, "GetWorldLocation") or not hasattr(target, "GetWorldLocation"):
        return True
    if not _same_set(ship, target):
        return False
    sp = ship.GetWorldLocation()
    tp = target.GetWorldLocation()
    dx, dy, dz = tp.x - sp.x, tp.y - sp.y, tp.z - sp.z
    dist_sq = dx*dx + dy*dy + dz*dz
    return dist_sq <= max_range_gu * max_range_gu


# ── T20 slice 20-Xb (X-1a): weapon_subsystems._resolve_aim_world /
# _resolve_bank_aim_world, copied verbatim at the commit that deleted them
# (the production answer: _dauntless_host.weapon_bank_aim_world, weapons_native.cc
# geom::bank_aim_world; the kernels' twins weapon_geometry.cc).

def _resolve_aim_world(ship, target):
    """Unit vector in world space from ship → target, or ship-forward if no target."""
    if (ship is not None and target is not None
            and hasattr(target, "GetWorldLocation")
            and hasattr(ship, "GetWorldLocation")):
        ship_pos   = ship.GetWorldLocation()
        target_pos = target.GetWorldLocation()
        dx = target_pos.x - ship_pos.x
        dy = target_pos.y - ship_pos.y
        dz = target_pos.z - ship_pos.z
        length = (dx * dx + dy * dy + dz * dz) ** 0.5
        if length > 1e-6:
            return TGPoint3(dx / length, dy / length, dz / length)
    # Fallback: ship's body +Y axis rotated into world.
    fwd = TGPoint3(0.0, 1.0, 0.0)
    if ship is not None and hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            fwd.MultMatrixLeft(rot)
    length = (fwd.x * fwd.x + fwd.y * fwd.y + fwd.z * fwd.z) ** 0.5
    if length > 1e-6:
        return TGPoint3(fwd.x / length, fwd.y / length, fwd.z / length)
    return TGPoint3(0.0, 1.0, 0.0)


def _resolve_bank_aim_world(bank, target):
    """Unit vector from a bank's mount Position (world) → target.

    The firing arc originates at the bank's mount point on the ship's
    hull, NOT at the ship's centre of mass and NOT at the strip emit
    point.  Galaxy DorsalPhaser1's Position = (0, 1.27, 0.5) sits a
    full GU forward of ship centre; at close range the two aims
    disagree by tens of degrees, causing arcs to gate inconsistently
    between the fire-time check and the per-tick re-check.  See
    research doc § "Bug F".

    Falls back to ship-pos based aim when the bank has no parent ship
    (legacy fixtures, unit tests).
    """
    if bank is None or target is None or not hasattr(target, "GetWorldLocation"):
        return _resolve_aim_world(None, target)
    if not hasattr(bank, "_emitter_world_position"):
        ship = bank._climb_to_ship() if hasattr(bank, "_climb_to_ship") else None
        return _resolve_aim_world(ship, target)
    origin = _emitter_world_position(bank)
    target_pos = target.GetWorldLocation()
    dx = target_pos.x - origin.x
    dy = target_pos.y - origin.y
    dz = target_pos.z - origin.z
    length = (dx * dx + dy * dy + dz * dz) ** 0.5
    if length > 1e-6:
        return TGPoint3(dx / length, dy / length, dz / length)
    # Degenerate: bank Position coincides with target — fall back to
    # ship-forward so the arc gate has a sensible direction to test.
    ship = bank._climb_to_ship() if hasattr(bank, "_climb_to_ship") else None
    return _resolve_aim_world(ship, None)


# The copy's ONE non-verbatim binding (CC-2; T20 slice 20-Xb fix round 1,
# Ruling T20-36 item 2, review X I-2): the verbatim body called
# `bank._emitter_world_position()`, the engine method whose body was
# `subsystem_world_position(self)`. That engine method now reaches THE MOUNT
# in C (the code under test), so the oracle takes its mount from the frozen
# Python mount instead: what the method's body called when this was copied.
def _emitter_world_position(bank):
    from tests.helpers import oracle_subsystem_mount as osm
    return osm.subsystem_world_position(bank)

