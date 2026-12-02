"""Frame predicates the tests measure with (moved out of
engine/systems/frames.py in hygiene Task 5, unchanged: no engine code asked
them).

`system_distance` is the Python reference of K4's E3 distance
(native/src/combat/src/k4_eligibility.cc: dist3 of a ship and the player
expressed in one set's frame, math.inf across frames).
"""
import math

from engine.systems import frames


def same_frame(a, b) -> bool:
    return frames.offset_between(frames.containing_set(a),
                                 frames.containing_set(b)) is not None


def system_distance(a, b) -> float:
    pb = frames.local_in(frames.containing_set(a), b)
    if pb is None:
        return math.inf
    return math.dist(frames._xyz(a), pb)
