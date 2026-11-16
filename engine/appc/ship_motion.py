"""The motion stage's driver and the motion LAW kernel M and the helm share.

Kernel M (native_motion, motion_step.cc) flies every ship: the stage is
``tick_all_ship_motion`` (kernel M over the native roster, then the tractor
force, then the publish). The Python per-ship step (``_step_ship_motion``,
``_step_after_warp``, ``_integrate_rotation``) and the Python drift step
(``engine.appc.drift``) were deleted in native App layer Stage 3e Task 11
(Mark's ruling: no engine caller since Task 6, where a row-less ship
became a counted refusal, motion_refusals no_row: it holds still). Their
frozen copy, the reference the motion differentials compare kernel M
against, is tests/helpers/oracle_motion.py; a unit test steps one ship by
kernel M through tests/helpers/motion_stage.py. What stays here is the
motion LAW the player's helm shares (step_vector_velocity, law_step_vector,
_effective_motion, _cap_keep, _no_thrust) and the names the oracle imports
(_ramp_toward, the body axes). The description below is the law, which the
kernel ports bit for bit (docs/reference/engine/motion-law.md).

A ship's ``_speed_setpoint`` / ``_target_angular_velocity_setpoint`` ramp
``_current_speed`` / ``_current_angular_velocity`` toward them under the
impulse subsystem's LIVE limits — `GetMaxSpeed` / `GetMaxAccel` /
`GetMaxAngularVelocity` / `GetMaxAngularAccel` already carry BC's
damage-and-power derating (`impulse_output_fraction`), so the law does NOT
scale them again. Clamping is via the non-braking `_cap_keep`; ships with
no populated ImpulseEngineSubsystem fall back to FALLBACK_MAX_ACCEL snap
semantics. When every pod is out (`impulse_online_fraction` == 0) the ship
drifts on inertia: the world-space velocity is snapshotted into
`_drift_velocity` and position integrates by that frozen vector while
residual angular momentum still tumbles the hull (velocity decoupled from
facing, no thrust, no decay).

The per-tick rotation delta is pitch/yaw/roll matrices post-multiplied into
the world rotation -- the `_PlayerControl.apply` body-frame-delta
convention.

Ships whose setpoints are still None skip the ramp entirely, but are NOT
otherwise untouched: only the current player (driven by
`engine/host_loop.py:_PlayerControl` directly on the transform) is left
strictly alone. Every other setpoint-less ship -- a freshly-spawned prop
with zero velocity, or one the SDK moves only with a bare SetVelocity /
SetAngularVelocity and no AI (a launched probe, E1M2's falling station) --
drifts on that scripted velocity/angular velocity (kernel M's drift step,
the same step a rock takes in ``rocks.motion.tick_all``). Spin honours the
space it was set in: DIRECTION_MODEL_SPACE is a body-frame axis
(post-multiply, R.D), world space a world axis (pre-multiply, D.R). When a
helm AI is installed on the player (Orbit Planet, All Stop, ...), the AI
writes setpoints and the player flies the ramp like any other ship;
_PlayerControl.apply() yields for exactly that case (gated on
player.GetAI()) so the two integrators never fight over the transform.

Known gap, NOT covered by the drift branch above: a ship that already HAS
an AI installed (so its tree wrote a setpoint at some earlier point in the
mission, from ordinary combat maneuvering) takes the ramp path even after
its script later fires a bare SetVelocity/SetAngularVelocity -- the ramp
path overwrites `_velocity` from its own commanded speed every tick, so
the scripted velocity is still silently ignored. E8M2's disabled Matan
(`DisableMatan`), E7M2's JonKa, E8M1's Galor and E2M1's Karoon are all this
case: each already has an AI (`SetAI`) installed before its script sends it
spinning off with a bare SetVelocity/SetAngularVelocity.
"""
from dataclasses import dataclass

# Module scope, NOT a per-call `import`/`from ... import` inside the
# law: the helm reads these every tick, and none of them import anything
# from this module (nor from ships), so there is no cycle to break. Same
# fix as the one applied to subsystems._is_offline, which was costing
# 115,279 importlib lookups over 150 ticks at 100 ships.
import math

from engine.appc import tractor
from engine.appc.math import TGPoint3
from engine.appc.subsystems import impulse_output_fraction
from engine.core import frame_profiler as _prof

# Match _PlayerControl.FALLBACK_MAX_ACCEL in engine/host_loop.py:613.
# Used when a ship has no ImpulseEngineSubsystem with non-zero MaxSpeed
# (i.e. test ships built with ShipClass() directly, before SetupProperties).
FALLBACK_MAX_ACCEL = 1.0e9

# Reverse-engineered from original BC ground-truth measurements
# (Galaxy + Shuttle at impulse 9 from rest, 2026-06-03): the impulse
# ramp is dv/dt = min(MaxAccel, (target − v) / τ) with τ = 1 s,
# ship-independent. Below the crossover gap (= MaxAccel·τ) the step is
# the SDK MaxAccel; above, the closure rate dominates and the velocity
# gap to target decays exponentially with τ.
BC_IMPULSE_TAU = 1.0

# Body-frame axes — matches _PlayerControl convention. No engine reader
# since Stage 3e Task 11 deleted the Python step (kernel M builds its own);
# kept because the frozen oracle (tests/helpers/oracle_motion.py) imports
# them.
_X_AXIS = TGPoint3(1.0, 0.0, 0.0)
_Y_AXIS = TGPoint3(0.0, 1.0, 0.0)
_Z_AXIS = TGPoint3(0.0, 0.0, 1.0)

# Per-tick effective motion limits. has_linear / has_angular are False for
# fallback ships (no populated IES limits); the integrator then uses
# FALLBACK_MAX_ACCEL snap semantics for that axis group.
@dataclass(frozen=True)
class _EffectiveMotion:
    has_linear: bool
    max_speed: float
    max_accel: float
    has_angular: bool
    max_ang_vel: float
    max_ang_accel: float


def _effective_motion(ship, ies=None, imp_f=None) -> "_EffectiveMotion":
    """Resolve a ship's LIVE impulse limits.

    The four getters already carry BC's derating (damaged pods x power slider,
    see subsystems.impulse_output_fraction), so there is nothing to scale here.
    Whether a ship HAS real limits is decided on the AUTHORED values: a ship
    whose engines are shot out still has a populated Galaxy hardpoint and must
    keep flying under (zeroed) real limits, not fall through to the
    FALLBACK_MAX_ACCEL snap semantics meant for ships with no engines at all.
    """
    if ies is None:
        # Callers on the per-ship path already hold the subsystem and the
        # derating fraction; re-fetching both here is a second pod walk for an
        # answer they just computed.
        getter = getattr(ship, "GetImpulseEngineSubsystem", None)
        ies = getter() if getter is not None else None
    if ies is None:
        return _EffectiveMotion(False, 0.0, 0.0, False, 0.0, 0.0)
    has_lin = ies.GetAuthoredMaxSpeed() > 0.0
    has_ang = ies.GetAuthoredMaxAngularVelocity() > 0.0

    # The four derived getters are each `authored * impulse_output_fraction(self)`
    # with the SAME argument, so calling all four recomputed that fraction four
    # times per ship per tick -- and it is not cheap: it walks every child pod
    # querying IsDisabled / GetConditionPercentage / GetMaxCondition. cProfile
    # put it at 55% of the entire ship-motion cost (1.149 s of 2.083 s over 600
    # ticks at 17 ships), called 3.76x per ship per tick.
    #
    # Computing it once and multiplying the authored values is BIT-EXACT: same
    # operands, same single multiply, same order. Nothing between the four
    # calls could have changed it -- they were consecutive reads of one
    # subsystem's state.
    f = impulse_output_fraction(ies) if imp_f is None else imp_f
    return _EffectiveMotion(
        has_linear=has_lin,
        max_speed=ies.GetAuthoredMaxSpeed() * f if has_lin else 0.0,
        max_accel=ies.GetAuthoredMaxAccel() * f if has_lin else 0.0,
        has_angular=has_ang,
        max_ang_vel=ies.GetAuthoredMaxAngularVelocity() * f if has_ang else 0.0,
        max_ang_accel=ies.GetAuthoredMaxAngularAccel() * f if has_ang else 0.0,
    )


def _cap_keep(commanded: float, current: float, cap: float) -> float:
    """Limit |commanded| to max(cap, |current|), preserving commanded's sign.

    Caps future acceleration without force-braking a value already above the
    cap (spec 2026-06-10-impulse-engine-degradation-design.md §3 'caps limit
    future acceleration; they do not force-brake').
    """
    limit = cap if cap > abs(current) else abs(current)
    if commanded > limit:
        return limit
    if commanded < -limit:
        return -limit
    return commanded


def law_step_vector(cur, target, accel: float, dt: float):
    """One step of BC's motion law on a 3-vector: move ``cur`` toward
    ``target`` by min(accel, |gap| / tau) * dt along the gap. accel >=
    FALLBACK_MAX_ACCEL means no authored limit: snap. Tuples in, tuple out."""
    ex, ey, ez = target[0] - cur[0], target[1] - cur[1], target[2] - cur[2]
    e = math.sqrt(ex * ex + ey * ey + ez * ez)
    step = accel * dt if accel >= FALLBACK_MAX_ACCEL else min(accel, e / BC_IMPULSE_TAU) * dt
    if e <= step or e == 0.0:
        return (target[0], target[1], target[2])
    k = step / e
    return (cur[0] + ex * k, cur[1] + ey * k, cur[2] + ez * k)


def step_vector_velocity(ship, forward, current_speed: float, target_speed: float,
                         accel: float, dt: float, snap: bool = False):
    """BC's impulse law applied to the velocity VECTOR, not just its length.

    dv/dt = (target - v) / tau, its magnitude capped at the acceleration, with
    target = forward x target_speed. The same law as the scalar ramp along a
    straight line (so straight-line acceleration is unchanged), but in a turn
    the course lags the nose and the speed bleeds -- measured on stbc.exe
    (stbc-oracle reference, Movement): turning at half impulse the slide
    settles at atan(w x tau) = 15.6-15.9 deg; at full impulse the cap binds,
    so the speed settles at MaxAccel / w = 1.5 / 0.28 = 5.36 (85%) with the
    course 32 deg off the nose.

    The vector lives on the ship, ``_motion_vel = (vx, vy, vz, speed)``
    (owned by its mirror row, which kernel M writes too), so the AI
    integrator and the player's helm share it across hand-offs. Returns (vx, vy, vz, speed): speed is the
    vector's length, negative when it points behind the nose, or exactly
    ``target_speed`` once the vector lands on its target.

    The re-seed contract: the vector is trusted only while
    ``current_speed`` is bit-identical to ``_motion_vel[3]``, the speed this
    function last returned; any writer that sets ``_current_speed`` directly
    (warp exit, drift re-seed, tests) makes them differ and the vector is
    re-seeded along the nose; a writer that must keep the vector (none
    today) must write both. Code that moves the ship without the law and
    without writing ``_current_speed`` (a warp flight's end, a set-to-set
    arrival, the helm's warp burst and dash) drops the vector instead,
    ``ship._motion_vel = None`` (docs/reference/engine/motion-law.md).
    The SDK's hard set, ``ShipClass.SetVelocity``, replaces the vector with
    the written one and ``[3] = _current_speed``, so the next step starts
    from it; the engine's own publishes write ``_velocity`` only
    (``_publish_velocity``).

    It also records the ship's acceleration, the law's own output
    (Mark 2026-11-06): ``_acceleration = (v - v0) / dt``, where v0 is the
    vector it stepped FROM (after any re-seed), so a direct velocity write
    gives no spike; ``(0, 0, 0)`` when ``dt <= 0``. The player's helm runs
    this outside the motion stage, so the manually flown player reports
    its helm's acceleration too.

    ``snap``: a ship with no authored linear limits takes the whole gap in
    one step (``accel * dt``, accel = FALLBACK_MAX_ACCEL), as the scalar
    ramp did; a ship whose live accel is 0 still closes at gap / tau."""
    mv = ship._motion_vel
    if mv is None or current_speed != mv[3]:
        vel = (forward.x * current_speed, forward.y * current_speed, forward.z * current_speed)
    else:
        vel = (mv[0], mv[1], mv[2])
    sx, sy, sz = vel
    tx, ty, tz = forward.x * target_speed, forward.y * target_speed, forward.z * target_speed
    ex, ey, ez = tx - vel[0], ty - vel[1], tz - vel[2]
    e = math.sqrt(ex * ex + ey * ey + ez * ez)
    step = accel * dt if snap else min(accel, e / BC_IMPULSE_TAU) * dt
    if e <= step or e == 0.0:
        vel = (tx, ty, tz)
        speed = target_speed
    else:
        k = step / e
        vel = (vel[0] + ex * k, vel[1] + ey * k, vel[2] + ez * k)
        speed = math.sqrt(vel[0] * vel[0] + vel[1] * vel[1] + vel[2] * vel[2])
        if vel[0] * forward.x + vel[1] * forward.y + vel[2] * forward.z < 0.0:
            speed = -speed
    ship._motion_vel = (vel[0], vel[1], vel[2], speed)
    if dt <= 0.0:
        ship._acceleration = (0.0, 0.0, 0.0)
    else:
        ship._acceleration = ((vel[0] - sx) / dt, (vel[1] - sy) / dt, (vel[2] - sz) / dt)
    return vel[0], vel[1], vel[2], speed


def _no_thrust(ship) -> None:
    """A row the motion law did not fly (immobile, a warp flight that
    owned the tick, a warp-in arrival, a setpoint-less drifter, engines-out
    inertial drift): no commanded acceleration, for
    PhysicsObjectClass.GetAccelerationTG. Not the setpoint-less manually
    flown player: its helm (host_loop._PlayerControl) owns it."""
    ship._acceleration = (0.0, 0.0, 0.0)


def tick_all_ship_motion(dt: float) -> None:
    """Advance every live ship's motion by `dt` seconds.

    Kernel M flies the stage (native_motion.step_all); there is no switch
    (native App layer Stage 3c). Rocks are excluded from the motion rows --
    a rock's motion is never AI-driven (rock-class spec §1) -- but the
    tractor step's roster includes them. A row-less ship is a counted
    refusal (native App layer Stage 3e Task 6): it holds still. The frozen
    Python step for the differentials is tests/helpers/oracle_motion.py.

    Then the tractor force (tick_tractors), then the publish.
    """
    native_motion.step_all(dt)
    # After every row, before the publish: the tractor force is the stage's
    # other pose writer (Mark 2026-11-04), so the published poses hold it.
    tick_tractors(dt)
    # Last: the tick's poses, for later phases.
    with _prof.scope("motion.publish"):
        native_motion.publish_stage()


def tick_tractors(dt: float) -> None:
    """The tractor force step for one tick (``tractor.advance_tractors``:
    the native step, tractor_force.h), over the whole native ship roster,
    rocks included, in ``iter_ships()`` order (read in C++: native App layer
    Stage 3c, Task 7) -- the roster the host's combat step passed when the
    force ran there (``cb.tractors``, after K2). It runs here, in the
    motion stage, so motion is the only ship-pose writer (Mark 2026-11-04):
    a beam the K1 tractor walk grips in a tick's combat step first pulls in
    the next tick's motion stage, and a headless GameLoop moves tractored
    ships too. In the host that is the NEXT FRAME: a frame runs all its
    GameLoop ticks before its combat steps (perf-cadences-and-latency.md).
    No-op for ships without a firing tractor."""
    with _prof.scope("motion.tractors"):
        tractor.advance_tractors(None, dt)


def _ramp_toward(current: float, target: float, step: float) -> float:
    """Linear ramp: move `current` toward `target` by at most `step`. No
    engine reader since Stage 3e Task 11 (the helm has its own copy,
    host_loop._PlayerControl._ramp_toward); kept because the frozen oracle
    (tests/helpers/oracle_motion.py) imports it."""
    delta = target - current
    if abs(delta) <= step:
        return target
    return current + (step if delta > 0 else -step)


# At the bottom, not with the imports above: native_motion imports this
# module (_no_thrust), so the cycle resolves whichever
# module is imported first.
from engine.appc import native_motion  # noqa: E402
