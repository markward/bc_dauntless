"""Drift and spin for rocks: the only motion a rock has.

Ships move through the motion stage's setpoint law, which a rock skips (it
has no AI and no engines). Missions give rocks motion with SetVelocity /
SetAngularVelocity (E1M2 CreateMovingAsteroids), which the shim only STORES,
so without this step a scripted rock never moves.

The integration is kernel M's drift step (native_motion.drift_rocks). The
Python drift step was deleted in native App layer Stage 3e Task 11 (no
engine caller); its answers are recorded in
tests/fixtures/motion_kernel_vectors.json.gz.
"""


def tick_all(dt: float) -> None:
    """Every rock's drift and spin for one tick: kernel M's drift step over
    the native rock roster (``native_motion.drift_rocks``; Stage 3c, Task
    8). A rock with no mirror row is a refusal (``motion_refusals
    ["no_row"]``: it holds still; Stage 3e Task 6), never Python."""
    from engine.appc import native_motion
    native_motion.drift_rocks(dt)
