"""Drift and spin for rocks: the only motion a rock has.

Ships move through ship_motion's setpoint integrator, which a rock skips
(it has no AI and no engines). Missions give rocks motion with SetVelocity /
SetAngularVelocity (E1M2 CreateMovingAsteroids), which the shim only STORES,
so without this step a scripted rock never moves.

The integration is kernel M's drift step (native_motion.drift_rocks);
engine.appc.drift.step, shared with any other setpoint-less ship, is its
Python reference (reference only: no engine caller).
"""
from engine.appc import drift


def step(rock, dt: float) -> None:
    """One rock's drift and spin in Python (``engine.appc.drift.step``).
    REFERENCE ONLY; no engine caller (native kernel M is live:
    ``tick_all`` drifts every rock through it, and a rock with no mirror
    row is a refusal, ``motion_refusals["no_row"]``, never this step; Stage
    3e Task 6). Kept as the rock-level name of the Python reference step
    (tests/unit/test_rock_motion.py)."""
    drift.step(rock, dt)


def tick_all(dt: float) -> None:
    """Every rock's drift and spin for one tick: kernel M's drift step over
    the native rock roster (``native_motion.drift_rocks``; Stage 3c, Task
    8). A rock with no mirror row is a refusal (``motion_refusals
    ["no_row"]``: it holds still; Stage 3e Task 6), never Python."""
    from engine.appc import native_motion
    native_motion.drift_rocks(dt)
