"""THE FROZEN ORACLE of kernel M, the native ship-motion step (native App
layer Stage 3c, Task 6; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md section 4.6).

Verbatim copies, as they stood when Stage 3c deleted the motion switch, of
``engine.appc.ship_motion._step_ship_motion``, ``_step_after_warp`` and
``_integrate_rotation``, and of ``engine.appc.drift.step`` (here
``drift_step``). The reference row's applier (``native_motion.
_apply_writes_py``) has no copy: Stage 3c Task 5 deleted it with the
write-back, and the reference row writes the ship's native record through
its test-only raw write (tests/helpers/ship_members.py): every motion field
is a record member only since T20 slices 20-M1 and 20-M2 (their owned
descriptors deleted), a change of representation, not of logic.

A COPY, not a move (our design, spec section 4.6); since native App layer
Stage 3e Task 11 the only one: the engine's ``_step_ship_motion``,
``_step_after_warp``, ``_integrate_rotation`` and ``drift.step`` are
deleted. The motion LAW these call is frozen too, in
tests/helpers/ship_motion_oracle.py (``step_vector_velocity``,
``law_step_vector``, ``_effective_motion``, ``_cap_keep``, ``_no_thrust``,
``_ramp_toward``, ``FALLBACK_MAX_ACCEL``: C runtime phase 2 Task 14 moved
the engine's to C), and so is the stored turn goal's steer
(``steer_turn_goal`` below: ``ShipClass._steer_turn_goal`` and its
helpers, frozen by the same task). What the row reads at AI time or from
other stages stays live: the native flight
(``_dauntless_host.warp_flight_step``: travel_native.h),
``warp_state.is_arriving``. The fused pod walk ``impulse_fractions`` is
frozen too since the checkpoint A sweep (tests/helpers/impulse_oracle.py).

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

import _dauntless_host as _h

from engine.appc import warp_state
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import PhysicsObjectClass
from tests.helpers.ship_motion_oracle import (
    FALLBACK_MAX_ACCEL, _X_AXIS, _Y_AXIS, _Z_AXIS, _cap_keep,
    _effective_motion, _no_thrust, _ramp_toward, law_step_vector,
    step_vector_velocity,
)
from tests.helpers.impulse_oracle import impulse_fractions
from engine.core.ids import implements
from tests.helpers import state_probe
# The speed record, the angular setpoint and the goal's flag (T20 slice
# 20-M1), the body rate, the drift snapshot and the keyboard fraction
# (20-M2) are the ship's native record's members (their descriptors are
# deleted): the rows write them through the test-only raw write, with the
# descriptors' side effect (a setpoint write clears the flag).
from tests.helpers import ship_members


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

    # An active in-system warp flight overrides normal setpoint motion: the
    # native travel flies it (travel_native.h flight_step: the deleted
    # warp_flight.step; C runtime phase 2 Task 15 -- not kernel M's law, so
    # the oracle calls the same flight) -- except while an AI flight holds
    # for its articulated parts, when the ship flies its impulse orders
    # below (the step returns False).
    if state_probe.read(ship, "_insystem_warp_transit", None) is not None:
        if _h.warp_flight_step(ship, dt):
            _no_thrust(ship)
            return
    _step_after_warp(ship, dt)


def _step_after_warp(ship, dt: float) -> None:
    """The rest of `_step_ship_motion`, past its in-system warp check: what a
    row runs once the flight step returned False, and what every other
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
            ship_members.put(ship, _drift_velocity=drift_vec)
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
        ship_members.put(ship, _current_speed=drift_vec.Length())
        ship_members.put(ship, _drift_velocity=None)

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
    vx, vy, vz, _speed = step_vector_velocity(
        ship, world_dir, state_probe.read(ship, "_current_speed"),
        target_speed, accel, dt,
        snap=not em.has_linear)
    ship_members.put(ship, _current_speed=_speed)

    if vx or vy or vz:
        p = ship.GetTranslate()
        ship.SetTranslateXYZ(p.x + vx * dt, p.y + vy * dt, p.z + vz * dt)
    ship._publish_velocity(TGPoint3(vx, vy, vz))

    # -- Angular ramp toward (capped) target --
    # A stored turn goal (TurnToward* / TurnDirectionsToDirections) re-plans
    # every tick while it still owns the setpoint, as the original's does; its
    # rate is not capped at MaxAngularVelocity (steer_turn_goal below).
    # The goal owns the setpoint while _turn_goal_owns_setpoint holds (the
    # row bit that replaced `goal[1] is av`: owned points are fresh copies).
    goal = state_probe.read(ship, "_turn_goal")
    steering = (goal is not None and av is not None
                and state_probe.read(ship, "_turn_goal_owns_setpoint"))
    if steering:
        steer_turn_goal(ship, dt, em.max_ang_accel if em.has_angular else 0.0)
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
    ship_members.put(ship, _current_angular_velocity=TGPoint3(nx, ny, nz))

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


# ── The stored turn goal's steer (frozen with C runtime phase 2 Task 14) ──
# Verbatim copies of ShipClass._steer_turn_goal, _turn_goal_vectors and
# _turn_rotation and of ships._frame_rotation / _to_body (as module
# functions over the ship), as they stood when Task 14 moved the turn math
# to C (kernel M's motion_law::steer_turn_goal; the SDK's TurnToward* call
# it too). The step below steers a stored goal with them.

def _frame_rotation(f0, u0, f1, u1):
    """World rotation vector (axis * angle) taking the orthonormal frame
    (f0, u0) onto (f1, u1); both pairs unit and perpendicular."""
    import math as _math
    r0, r1 = f0.Cross(u0), f1.Cross(u1)
    a0, a1 = (r0, f0, u0), (r1, f1, u1)
    # M = T C^T, with C, T the matrices whose columns are the frame axes.
    # Bit-exactness with kernel M (motion_step.cc) relies on Python 3.11's
    # sum() adding floats plainly left to right; 3.12+ sums floats with
    # compensated (Neumaier) summation, which can differ in the last bit --
    # the native motion differential (test_native_motion_differential.py)
    # would catch it.
    m = [[sum((a1[k].x, a1[k].y, a1[k].z)[i] * (a0[k].x, a0[k].y, a0[k].z)[j] for k in range(3))
          for j in range(3)] for i in range(3)]
    c = (m[0][0] + m[1][1] + m[2][2] - 1.0) * 0.5
    c = 1.0 if c > 1.0 else (-1.0 if c < -1.0 else c)
    angle = _math.acos(c)
    if angle < 1e-9:
        return 0.0, 0.0, 0.0
    x, y, z = m[2][1] - m[1][2], m[0][2] - m[2][0], m[1][0] - m[0][1]
    n = _math.sqrt(x * x + y * y + z * z)
    if n < 1e-6:
        # angle ~ pi: the axis from the symmetric part, signs from the largest.
        d = [max(0.0, (m[i][i] + 1.0) * 0.5) for i in range(3)]
        i = d.index(max(d))
        ax = [0.0, 0.0, 0.0]
        ax[i] = _math.sqrt(d[i])
        for j in range(3):
            if j != i:
                ax[j] = (m[i][j] + m[j][i]) * 0.25 / ax[i]
        x, y, z = ax
        n = _math.sqrt(x * x + y * y + z * z)
    k = angle / n
    return x * k, y * k, z * k


def _to_body(R, v):
    """Rᵀ·v: a world vector in the body frame (R's columns are the body axes)."""
    c0, c1, c2 = R.GetCol(0), R.GetCol(1), R.GetCol(2)
    return TGPoint3(c0.x * v.x + c0.y * v.y + c0.z * v.z,
                    c1.x * v.x + c1.y * v.y + c1.z * v.z,
                    c2.x * v.x + c2.y * v.y + c2.z * v.z)


def _turn_goal_vectors(ship, spec):
    """(primary_from, primary_to, secondary_from, secondary_to) in world
    space for a stored goal, as the ship stands now (None: no goal left)."""
    R = ship.GetWorldRotation()
    if spec[0] == "loc":
        p, loc = spec[1], ship.GetWorldLocation()
        d = TGPoint3(p.x - loc.x, p.y - loc.y, p.z - loc.z)
        if d.Length() < 1e-9:
            return None
        d.Unitize()
        return R.GetCol(1), d, None, None
    _, body_pf, pt, body_sf, st = spec
    pf = TGPoint3(body_pf.x, body_pf.y, body_pf.z); pf.MultMatrixLeft(R)
    sf = None
    if body_sf is not None:
        sf = TGPoint3(body_sf.x, body_sf.y, body_sf.z); sf.MultMatrixLeft(R)
    return pf, pt, sf, st


def _turn_rotation(ship, primary_from, primary_to, secondary_from, secondary_to):
    """World axis-angle vector from the 'from' frame to the 'to' frame:
    (av_x, av_y, av_z, primary_angle, roll_angle).

      1. Primary alignment: axis = pf x pt, angle = acos(pf . pt); collinear
         and opposite turns about the ship's own up.
      2. Secondary constraint (skipped when either secondary vector is
         missing or zero): the signed roll between sf and st projected off
         primary_to, added as roll * primary_to.
    """
    import math as _math

    # Normalised copies — avoid mutating caller vecs.
    pf = TGPoint3(primary_from.x, primary_from.y, primary_from.z); pf.Unitize()
    pt = TGPoint3(primary_to.x, primary_to.y, primary_to.z); pt.Unitize()

    # 1. Primary alignment.
    cos_a = pf.Dot(pt)
    if cos_a > 1.0: cos_a = 1.0
    elif cos_a < -1.0: cos_a = -1.0
    primary_angle = _math.acos(cos_a)

    axis = pf.Cross(pt)
    axis_len = axis.Length()
    if axis_len < 1e-9:
        # Collinear: either aligned (angle 0, return zero AV) or
        # opposite (angle π, need a perpendicular axis).
        if primary_angle < 1e-6:
            axis = TGPoint3(0.0, 0.0, 0.0)
        else:
            # Turn about the ship's own up axis: the original yaws an about-face
            # (stbc-oracle turnto, Galaxy turnloc180_0: w = (0, 0, +0.37) world,
            # up stays up). Up projected off pf, so any 'from' axis works; the
            # world axes only if that degenerates too.
            cu = ship.GetWorldRotation().GetCol(2)
            k = cu.Dot(pf)
            candidate = TGPoint3(cu.x - pf.x * k, cu.y - pf.y * k, cu.z - pf.z * k)
            if candidate.Length() < 1e-6:
                candidate = pf.Cross(TGPoint3(0.0, 0.0, 1.0))
            if candidate.Length() < 1e-6:
                candidate = pf.Cross(TGPoint3(1.0, 0.0, 0.0))
            candidate.Unitize()
            axis = candidate
    else:
        axis.Scale(1.0 / axis_len)  # unit primary rotation axis

    # Angular velocity contribution from primary: magnitude = angle.
    av_x = axis.x * primary_angle
    av_y = axis.y * primary_angle
    av_z = axis.z * primary_angle

    # 2. Secondary constraint.
    # SDK callers (AI/PlainAI/Defensive.py:125, AI/PlainAI/TorpedoRun.py:207)
    # invoke the 2-arg form — no secondary alignment.  Treat that as the
    # zero-magnitude case the algorithm already handles.
    if secondary_from is None or secondary_to is None:
        sf_len = 0.0
        st_len = 0.0
    else:
        sf_len = (secondary_from.x ** 2 + secondary_from.y ** 2 + secondary_from.z ** 2) ** 0.5
        st_len = (secondary_to.x ** 2 + secondary_to.y ** 2 + secondary_to.z ** 2) ** 0.5
    roll_angle = 0.0
    if sf_len > 1e-9 and st_len > 1e-9:
        # Project sf and st onto the plane perpendicular to pt.
        sf = TGPoint3(secondary_from.x, secondary_from.y, secondary_from.z)
        st = TGPoint3(secondary_to.x, secondary_to.y, secondary_to.z)
        sf_proj = TGPoint3(
            sf.x - pt.x * sf.Dot(pt),
            sf.y - pt.y * sf.Dot(pt),
            sf.z - pt.z * sf.Dot(pt),
        )
        st_proj = TGPoint3(
            st.x - pt.x * st.Dot(pt),
            st.y - pt.y * st.Dot(pt),
            st.z - pt.z * st.Dot(pt),
        )
        # Either projection collapses to the zero vector when its source is
        # collinear with primary_to — a secondary vector parallel to the
        # target primary direction carries no roll information at all. That
        # is not an exotic case: any commanded turn of ~90° puts the ship's
        # current up (anti)parallel to the commanded forward, so
        # TurnTowardOrientation and TurnTowardDifference both reach it, and
        # ManeuverLoop hits it on every single loop maneuver.
        #
        # Unitize() leaves a zero vector unchanged (math.py:98-108), so the
        # dot product below would be 0.0 and acos(0) would inject a spurious
        # π/2 roll about primary_to. The sign check cannot catch it either
        # (a zero cross product dots to 0.0, which is not < 0). Live symptom:
        # a loop maneuver commanded as pure pitch got a first setpoint of
        # (-0.280, 0.000, -0.280) — pitch AND yaw — and swung out of its own
        # turn plane; the phantom roll also doubled the returned ETA, which
        # halved the caller's update cadence on top of that.
        #
        # The lengths are Unitize()'s return value (pre-normalisation), so
        # this costs no extra maths. Degenerate ⇒ leave roll_angle at 0.0.
        sf_proj_len = sf_proj.Unitize()
        st_proj_len = st_proj.Unitize()
        if sf_proj_len > 1e-9 and st_proj_len > 1e-9:
            cos_roll = sf_proj.Dot(st_proj)
            if cos_roll > 1.0: cos_roll = 1.0
            elif cos_roll < -1.0: cos_roll = -1.0
            roll_angle = _math.acos(cos_roll)
            # Sign: positive if (sf_proj × st_proj) is along +pt.
            sign_axis = sf_proj.Cross(st_proj)
            if sign_axis.Dot(pt) < 0.0:
                roll_angle = -roll_angle
            # The turn still to go is the single rotation taking the current
            # (forward, up) frame onto the goal frame: never more than pi.
            # Adding the nose turn and the roll as two vectors (the old
            # form) overstates it up to 2x, and with a planned turn that
            # means a slower, wandering path.
            k0 = sf.Dot(pf)
            u0 = TGPoint3(sf.x - pf.x * k0, sf.y - pf.y * k0, sf.z - pf.z * k0)
            if u0.Unitize() > 1e-9:
                av_x, av_y, av_z = _frame_rotation(pf, u0, pt, st_proj)
            else:
                av_x += pt.x * roll_angle
                av_y += pt.y * roll_angle
                av_z += pt.z * roll_angle

    return av_x, av_y, av_z, primary_angle, roll_angle


def steer_turn_goal(ship, dt: float, max_aa: float):
    """Write the angular setpoint for one tick of the stored turn goal.

    The original plans a cubic: from the angle theta still to turn and the
    rate w already along it, the time to go tau solves
    A tau^2 + 2 w tau = 6 theta (A = live MaxAngularAccel), and the ship
    accelerates at 6 theta / tau^2 - 4 w / tau. From rest that is +A falling
    linearly to -A over tau = sqrt(6 theta / A): a Galaxy (A = 0.12) turns
    45 / 90 / 180 deg in 6.3 / 8.9 / 12.5 s, peaking at A tau / 4 =
    0.19 / 0.27 / 0.37 rad/s -- past its 0.28 MaxAngularVelocity, which this
    does not cap (stbc-oracle turnto, Galaxy turnloc*: within 1% on every
    run; the jerk 2A/tau scales as 1/sqrt(theta)).

    The setpoint is w + a * BC_IMPULSE_TAU, from which ship_motion's law
    steps exactly a * dt. max_aa is the live MaxAngularAccel, passed in by
    the caller that already has it (ship_motion's _effective_motion).
    Returns (primary_angle, roll_angle).
    """
    import math as _math
    goal = state_probe.read(ship, "_turn_goal")
    vecs = _turn_goal_vectors(ship, goal[0]) if goal is not None else None
    if vecs is None:
        return 0.0, 0.0
    av_x, av_y, av_z, primary_angle, roll_angle = _turn_rotation(ship, *vecs)
    R = ship.GetWorldRotation()
    # A copy: a row-less ship's read is its own stored point.
    cav = state_probe.read(ship, "_current_angular_velocity")
    w = TGPoint3(cav.x, cav.y, cav.z)
    w.MultMatrixLeft(R)                                  # world
    theta = (av_x * av_x + av_y * av_y + av_z * av_z) ** 0.5
    if not max_aa or max_aa <= 0.0:
        # No authored accel (props, test rigs): turn at the remaining angle per second.
        ax, ay, az = av_x - w.x, av_y - w.y, av_z - w.z
    else:
        ux, uy, uz = (av_x / theta, av_y / theta, av_z / theta) if theta > 1e-9 else (0.0, 0.0, 0.0)
        w_along = w.x * ux + w.y * uy + w.z * uz
        tau = (_math.sqrt(max(0.0, w_along * w_along + 6.0 * max_aa * theta)) - w_along) / max_aa
        if theta < 1e-6 or tau <= dt:
            ax, ay, az = -w.x / dt, -w.y / dt, -w.z / dt          # land: shed what is left
        else:
            k = 6.0 * theta / (tau * tau)
            ax = k * ux - 4.0 * w.x / tau
            ay = k * uy - 4.0 * w.y / tau
            az = k * uz - 4.0 * w.z / tau
        a = (ax * ax + ay * ay + az * az) ** 0.5
        if a > max_aa:
            ax, ay, az = ax * max_aa / a, ay * max_aa / a, az * max_aa / a
    from tests.helpers.ship_motion_oracle import BC_IMPULSE_TAU
    target = _to_body(R, TGPoint3(w.x + ax * BC_IMPULSE_TAU, w.y + ay * BC_IMPULSE_TAU,
                                  w.z + az * BC_IMPULSE_TAU))
    # Written directly, not through SetTargetAngularVelocityDirect: the goal
    # owns this setpoint, and any other angular command replaces it (the
    # step re-steers only while _turn_goal_owns_setpoint holds: the
    # setpoint write clears it, so it is set after).
    ship_members.put(ship, _target_angular_velocity_setpoint=target)
    ship_members.put(ship, _target_angular_velocity_fraction=None)
    ship_members.put(ship, _turn_goal_owns_setpoint=True)
    return primary_angle, roll_angle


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
