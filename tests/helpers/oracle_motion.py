"""THE FROZEN ORACLE of kernel M, the native ship-motion step (native App
layer Stage 3c, Task 6; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md section 4.6).

Verbatim copies, as they stood when Stage 3c deleted the motion switch, of
``engine.appc.ship_motion._step_ship_motion``, ``_step_after_warp`` and
``_integrate_rotation``, and of ``engine.appc.drift.step`` (here
``drift_step``). The reference row's applier (``native_motion.
_apply_writes_py``) has no copy: Stage 3c Task 5 deleted it with the
write-back, and the reference row writes through the owned descriptors.

A COPY, not a move (our design, spec section 4.6); since native App layer
Stage 3e Task 11 the only one: the engine's ``_step_ship_motion``,
``_step_after_warp``, ``_integrate_rotation`` and ``drift.step`` are
deleted. The motion LAW these call stays live and shared with the
player's helm (``ship_motion.step_vector_velocity``, ``law_step_vector``,
``_effective_motion``, ``_cap_keep``, ``_no_thrust``, ``_ramp_toward``,
``FALLBACK_MAX_ACCEL``; ``subsystems.impulse_fractions``). So do what the
row reads at AI time or from other stages: ``warp_flight.step``,
``warp_state.is_arriving``, ``ShipClass._steer_turn_goal``.

``install(mp)`` runs the whole motion stage here, in Python, in
``iter_non_rock_ships`` order, as the stage ran before kernel M
(``native_motion.step_all`` replaced; the tractor step and the publish run
as in the game), and the rock drift stage in ``iter_rocks`` order
(``native_motion.drift_rocks`` replaced).

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the motion differentials compare kernel M against.
⚠️ A change to kernel M's behaviour changes this oracle IN THE SAME COMMIT,
or the differential no longer proves anything.
"""
import App

from engine.appc import warp_flight, warp_state
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import PhysicsObjectClass
from engine.appc.ship_motion import (
    FALLBACK_MAX_ACCEL, _X_AXIS, _Y_AXIS, _Z_AXIS, _cap_keep,
    _effective_motion, _no_thrust, _ramp_toward, law_step_vector,
    step_vector_velocity,
)
from engine.appc.subsystems import impulse_fractions
from engine.core.ids import implements
from tests.helpers import state_probe


def _step_ship_motion(ship, dt: float) -> None:
    """Advance one ship's transform by one tick.

    When no setpoint has ever been written, the manually flown player ship
    (driven via `_PlayerControl`, which yields to this integrator whenever a
    helm AI is installed) is left strictly alone; every other setpoint-less
    ship drifts on its scripted velocity/angular velocity via
    `engine.appc.drift` (see module docstring). Otherwise: flies under the
    impulse subsystem's live (already damage- and power-derated) limits with
    a non-braking cap; with every pod out it drifts on inertia (frozen
    world-space velocity + residual angular momentum). Spec
    docs/superpowers/specs/2026-06-10-impulse-engine-degradation-design.md.
    """
    # An immobile ship (SetStatic / SetStationary) is a fixed anchor: never
    # integrate a translation or rotation, whatever setpoint the Stay AI (or
    # anything else) wrote. Placed first so even a degenerate warp/setpoint
    # state can't move a station.
    #
    # implements(), NOT getattr(...) is not None: IsImmobile is a ShipClass
    # method, and TGObject.__getattr__ hands back a truthy _Stub for it on any
    # other object — so the old gate returned for EVERY non-ship, i.e. it gave
    # the right answer for the wrong reason. tick_all_ship_motion feeds this
    # from iter_ships(), which is already ShipClass-filtered, so no non-ship
    # reaches it via that path; the gate still has to be honest for direct
    # callers (and for the day someone makes _Stub falsy).
    if implements(ship, "IsImmobile") and ship.IsImmobile():
        _no_thrust(ship)
        return

    # An active in-system warp flight overrides normal setpoint motion:
    # engine/appc/warp_flight.py flies it (routed, facing its path) -- except
    # while an AI flight holds for its articulated parts, when the ship flies
    # its impulse orders below (warp_flight.step returns False).
    if state_probe.read(ship, "_insystem_warp_transit", None) is not None:
        if warp_flight.step(ship, dt):
            _no_thrust(ship)
            return
    _step_after_warp(ship, dt)


def _step_after_warp(ship, dt: float) -> None:
    """The rest of `_step_ship_motion`, past its in-system warp check: what a
    row runs once warp_flight.step returned False, and what every other
    mobile row runs."""
    # A warp-in arrival is flown by its warp engine's dewarp drive
    # (WarpEngineSubsystem.step_dewarp_drive): it holds its heading and
    # slides onto its placement whatever setpoint its AI writes meanwhile.
    if warp_state.is_arriving(ship):
        _no_thrust(ship)
        return

    sp = state_probe.read(ship, "_speed_setpoint", None)
    av = state_probe.read(ship, "_target_angular_velocity_setpoint", None)
    if sp is None and av is None:
        # No helm/AI setpoint has ever been written. The manually-flown
        # player is excluded -- it has no setpoints either under manual
        # control, but host_loop._PlayerControl drives and moves it
        # directly, so integrating here too would double-move it. Every
        # OTHER setpoint-less ship (a freshly-spawned prop, or one only
        # ever touched by the SDK's bare SetVelocity/SetAngularVelocity --
        # a launched probe, E1M2's falling station) drifts on whatever
        # velocity/angular velocity was scripted onto it, same as a rock
        # (engine.appc.drift, shared with engine.rocks.motion). A ship that
        # HAS an AI never reaches this branch once its tree has written a
        # setpoint -- see the module docstring's "known gap" paragraph.
        if ship is not App.Game_GetCurrentPlayer():
            drift_step(ship, dt)
            _no_thrust(ship)
        return

    # -- Commanded speed + world-space direction --
    if sp is None:
        commanded_speed = 0.0
        world_dir = TGPoint3(0.0, 1.0, 0.0)
    else:
        commanded_speed, direction, frame = sp
        if frame == PhysicsObjectClass.DIRECTION_MODEL_SPACE:
            world_dir = TGPoint3(direction.x, direction.y, direction.z)
            world_dir.MultMatrixLeft(ship.GetWorldRotation())
        else:
            world_dir = TGPoint3(direction.x, direction.y, direction.z)
        world_dir.Unitize()

    getter = getattr(ship, "GetImpulseEngineSubsystem", None)
    ies = getter() if getter is not None else None
    f, _imp_out_f = impulse_fractions(ies)

    # -- Total loss -> inertial drift --
    # Named drift_vec, NOT drift: this function also calls the
    # engine.appc.drift MODULE (imported at module scope above) in the
    # setpoint-less branch earlier, and a local `drift =` assignment
    # anywhere in the function makes Python treat every `drift` in it as
    # local, shadowing that import (UnboundLocalError on the earlier use).
    if f <= 0.0:
        drift_vec = state_probe.read(ship, "_drift_velocity", None)
        if drift_vec is None:
            speed = state_probe.read(ship, "_current_speed")
            drift_vec = TGPoint3(
                world_dir.x * speed,
                world_dir.y * speed,
                world_dir.z * speed,
            )
            ship._drift_velocity = drift_vec
        p = ship.GetTranslate()
        ship.SetTranslateXYZ(
            p.x + drift_vec.x * dt, p.y + drift_vec.y * dt, p.z + drift_vec.z * dt,
        )
        ship._publish_velocity(TGPoint3(drift_vec.x, drift_vec.y, drift_vec.z))
        _integrate_rotation(ship, dt)   # residual angular momentum, held
        _no_thrust(ship)
        return

    # -- Powered flight: clear any drift snapshot, re-seed speed --
    drift_vec = state_probe.read(ship, "_drift_velocity", None)
    if drift_vec is not None:
        ship._current_speed = drift_vec.Length()
        ship._drift_velocity = None

    em = _effective_motion(ship, ies=ies, imp_f=_imp_out_f)

    # -- Linear: BC's law on the velocity vector (course lags the nose) --
    if em.has_linear:
        target_speed = _cap_keep(commanded_speed,
                                 state_probe.read(ship, "_current_speed"),
                                 em.max_speed)
        accel = em.max_accel if em.max_accel > 0.0 else FALLBACK_MAX_ACCEL
    else:
        target_speed = commanded_speed
        accel = FALLBACK_MAX_ACCEL
    vx, vy, vz, ship._current_speed = step_vector_velocity(
        ship, world_dir, state_probe.read(ship, "_current_speed"),
        target_speed, accel, dt,
        snap=not em.has_linear)

    if vx or vy or vz:
        p = ship.GetTranslate()
        ship.SetTranslateXYZ(p.x + vx * dt, p.y + vy * dt, p.z + vz * dt)
    ship._publish_velocity(TGPoint3(vx, vy, vz))

    # -- Angular ramp toward (capped) target --
    # A stored turn goal (TurnToward* / TurnDirectionsToDirections) re-plans
    # every tick while it still owns the setpoint, as the original's does; its
    # rate is not capped at MaxAngularVelocity (ShipClass._steer_turn_goal).
    # The goal owns the setpoint while _turn_goal_owns_setpoint holds (the
    # row bit that replaced `goal[1] is av`: owned points are fresh copies).
    goal = state_probe.read(ship, "_turn_goal")
    steering = (goal is not None and av is not None
                and state_probe.read(ship, "_turn_goal_owns_setpoint"))
    if steering:
        ship._steer_turn_goal(dt, em.max_ang_accel if em.has_angular else 0.0)
        av = state_probe.read(ship, "_target_angular_velocity_setpoint")
    frac = state_probe.read(ship, "_target_angular_velocity_fraction")
    if frac is not None and em.has_angular:
        tx, ty, tz = (frac.x * em.max_ang_vel, frac.y * em.max_ang_vel, frac.z * em.max_ang_vel)
    elif av is None:
        tx = ty = tz = 0.0
    else:
        tx, ty, tz = av.x, av.y, av.z
    cav = state_probe.read(ship, "_current_angular_velocity")
    if em.has_angular:
        if not steering:
            tx = _cap_keep(tx, cav.x, em.max_ang_vel)
            ty = _cap_keep(ty, cav.y, em.max_ang_vel)
            tz = _cap_keep(tz, cav.z, em.max_ang_vel)
        aa = em.max_ang_accel if em.max_ang_accel > 0.0 else FALLBACK_MAX_ACCEL
        # BC eases into and out of a turn with the impulse law on the angular
        # velocity VECTOR: capped at MaxAngularAccel, then the gap decays with
        # tau = 1 s (measured: 50 / 90 / 99% of the rate at 1.15 / 2.75 /
        # 5.05 s, stop mirrored, every axis and power level; a diagonal turn's
        # TOTAL rate follows the same curve, 0.707 of it per axis --
        # stbc-oracle motion2 / motion_check / motion3).
        nx, ny, nz = law_step_vector((cav.x, cav.y, cav.z), (tx, ty, tz), aa, dt)
    else:
        ang_step = FALLBACK_MAX_ACCEL * dt
        nx = _ramp_toward(cav.x, tx, ang_step)
        ny = _ramp_toward(cav.y, ty, ang_step)
        nz = _ramp_toward(cav.z, tz, ang_step)
    # A whole value: the field is owned by the row (a read is a copy).
    ship._current_angular_velocity = TGPoint3(nx, ny, nz)

    _integrate_rotation(ship, dt)


def _integrate_rotation(ship, dt: float) -> None:
    """Apply ship._current_angular_velocity to the world rotation for one
    tick. Column-vector matrices, body-frame delta POST-multiplies (R . D);
    pitch (X) -> yaw (Z) -> roll (Y) Euler order. See CLAUDE.md -> 'Rotation
    matrix convention'."""
    cav = state_probe.read(ship, "_current_angular_velocity")
    if cav.x or cav.y or cav.z:
        R = ship.GetWorldRotation()
        R_pitch = TGMatrix3(); R_pitch.MakeRotation(cav.x * dt, _X_AXIS)
        R_yaw   = TGMatrix3(); R_yaw.MakeRotation(cav.z * dt, _Z_AXIS)
        R_roll  = TGMatrix3(); R_roll.MakeRotation(cav.y * dt, _Y_AXIS)
        delta = R_pitch.MultMatrix(R_yaw).MultMatrix(R_roll)
        R = R.MultMatrix(delta)
        ship.SetMatrixRotation(R)


def drift_step(obj, dt: float) -> None:
    # Only a PhysicsObjectClass (ships, rocks) actually carries `_velocity` /
    # `_angular_velocity` (set in PhysicsObjectClass.__init__) -- a defensive
    # direct call on something else (e.g. a Waypoint, via
    # ship_motion._step_ship_motion's own defensive-call test) must no-op,
    # not raise.
    if not isinstance(obj, PhysicsObjectClass):
        return
    # implements(), NOT a bare call: IsImmobile is a ShipClass method, and
    # TGObject.__getattr__ hands back a truthy _Stub for it on any other
    # object, so a bare obj.IsImmobile() call stubs/misreads a non-ship that
    # reaches here -- same gotcha ship_motion._step_ship_motion already
    # guards against for its own immobility check.
    if implements(obj, "IsImmobile") and obj.IsImmobile():
        return
    v = state_probe.read(obj, "_velocity")
    if v.x or v.y or v.z:
        p = obj.GetTranslate()
        obj.SetTranslateXYZ(p.x + v.x * dt, p.y + v.y * dt, p.z + v.z * dt)
    w = state_probe.read(obj, "_angular_velocity")
    if w.x or w.y or w.z:
        rate = (w.x * w.x + w.y * w.y + w.z * w.z) ** 0.5
        axis = TGPoint3(w.x / rate, w.y / rate, w.z / rate)
        D = TGMatrix3()
        D.MakeRotation(rate * dt, axis)
        R = obj.GetWorldRotation()
        if state_probe.read(obj, "_angular_space",
                            PhysicsObjectClass.DIRECTION_WORLD_SPACE) \
                == PhysicsObjectClass.DIRECTION_MODEL_SPACE:
            R = R.MultMatrix(D)
        else:
            R = D.MultMatrix(R)
        obj.SetMatrixRotation(R)


def step_all(dt: float) -> None:
    """The motion stage's rows, all of them Python's: every non-rock ship,
    in ``iter_non_rock_ships`` order (the stage before kernel M)."""
    from engine.appc.ship_iter import iter_non_rock_ships
    for ship in iter_non_rock_ships():
        _step_ship_motion(ship, dt)


def drift_rocks(dt: float) -> None:
    """The rock drift stage, all of it Python's: every rock, in
    ``iter_rocks`` order, through ``drift_step`` (``rocks.motion.tick_all``
    before kernel M)."""
    from engine.appc.ship_iter import iter_rocks
    for rock in iter_rocks():
        drift_step(rock, dt)


def install(mp) -> None:
    """Run this oracle where the engine runs kernel M (`mp` a pytest
    monkeypatch): ``native_motion.step_all`` runs ``step_all`` above, so
    ``ship_motion.tick_all_ship_motion`` flies every row in Python and then
    runs the tractor step and the publish as the game does; and
    ``native_motion.drift_rocks`` runs ``drift_rocks`` above, so the rock
    drift stage (``rocks.motion.tick_all``) is Python's too. Kernel M is not
    called (``native_motion.counts()["native_calls"]`` stays 0)."""
    from engine.appc import native_motion
    mp.setattr(native_motion, "step_all", step_all)
    mp.setattr(native_motion, "drift_rocks", drift_rocks)
