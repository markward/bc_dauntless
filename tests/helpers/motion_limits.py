"""A ship's live motion limits, as the engine's motion law reads them (C
runtime phase 2 Task 14: ``_dauntless_host.motion_limits``, the deleted
``ship_motion._effective_motion``; native/src/host/ship_motion_native.h).

``effective_motion(ship)`` names the six values as the deleted Python's
``_EffectiveMotion`` did, so a test reads ``.max_speed`` etc.
"""
from collections import namedtuple

import _dauntless_host as _h

EffectiveMotion = namedtuple(
    "EffectiveMotion", ("has_linear", "max_speed", "max_accel", "has_angular",
                        "max_ang_vel", "max_ang_accel"))


def effective_motion(ship) -> EffectiveMotion:
    """The impulse engine's live limits (damage x the Engines slider); no
    real limits (False, 0.0, ...) for a ship with no authored ones."""
    return EffectiveMotion(*_h.motion_limits(ship))
