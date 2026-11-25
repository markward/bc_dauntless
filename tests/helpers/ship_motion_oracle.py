"""THE FROZEN ORACLE of the motion LAW (C runtime phase 2 Task 14; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§5.5, the ``ship_motion.py`` row: "moves to tests/helpers/ as the frozen
kernel M reference").

Verbatim copies, as they stood when Task 14 moved the law to C, of
``engine/appc/ship_motion.py``'s motion law (``step_vector_velocity``,
``law_step_vector``, ``_effective_motion``, ``_cap_keep``, ``_no_thrust``,
``_ramp_toward``, ``FALLBACK_MAX_ACCEL``, ``BC_IMPULSE_TAU`` and the body
axes). The engine's law is kernel M's (native/src/combat motion_step.h
``motion_law``), which the motion stage, the SDK's ShipClass motion API
(native/src/host/ship_motion_native.h) and the player's helm
(``_dauntless_host.helm_fly``) all call; the stage's driver
(``tick_all_ship_motion``, ``tick_tractors``) moved to
``engine.appc.native_motion``. tests/helpers/oracle_motion.py, the frozen
per-ship step, imports the law from here.

FROZEN (our design): nothing here is maintained alongside the engine.
⚠️ A change to kernel M's law changes this oracle IN THE SAME COMMIT, or the
motion differential no longer proves anything.

The law, as the engine's docstring described it:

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

(T20 slice 20-M2: the law's vector and its acceleration are the ship's
native record's members, their owned descriptors deleted; the law reads and
writes them through the record's test-only raw read and write,
tests/helpers/ship_members.py. A change of representation, not of logic.)
"""
from tests.helpers import ship_members
from dataclasses import dataclass

# Module scope, NOT a per-call `import`/`from ... import` inside the
# law: the helm reads these every tick, and none of them import anything
# from this module (nor from ships), so there is no cycle to break. Same
# fix as the one applied to subsystems._is_offline, which was costing
# 115,279 importlib lookups over 150 ticks at 100 ships.
import math

from engine.appc.math import TGPoint3
from tests.helpers.impulse_oracle import impulse_output_fraction

# The frozen law's value. The C law's is motion_step.h kFallbackMaxAccel,
# held equal to this one by tests/unit/test_native_motion_kernel.py.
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
    see impulse_oracle.impulse_output_fraction), so there is nothing to scale here.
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
    mv = ship_members.get(ship, '_motion_vel')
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
    ship_members.put(ship, _motion_vel=(vel[0], vel[1], vel[2], speed))
    if dt <= 0.0:
        ship_members.put(ship, _acceleration=(0.0, 0.0, 0.0))
    else:
        ship_members.put(ship, _acceleration=((vel[0] - sx) / dt, (vel[1] - sy) / dt, (vel[2] - sz) / dt))
    return vel[0], vel[1], vel[2], speed


def _no_thrust(ship) -> None:
    """A row the motion law did not fly (immobile, a warp flight that
    owned the tick, a warp-in arrival, a setpoint-less drifter, engines-out
    inertial drift): no commanded acceleration, for
    PhysicsObjectClass.GetAccelerationTG. Not the setpoint-less manually
    flown player: its helm (host_loop._PlayerControl) owns it."""
    ship_members.put(ship, _acceleration=(0.0, 0.0, 0.0))


def _ramp_toward(current: float, target: float, step: float) -> float:
    """Linear ramp: move `current` toward `target` by at most `step` (the
    frozen oracle's no-limits angular ramp)."""
    delta = target - current
    if abs(delta) <= step:
        return target
    return current + (step if delta > 0 else -step)
