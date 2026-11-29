"""The native render lerp as TG values (C runtime phase 2 hygiene slice
2.14: the one wrapper of the host's TEST-ONLY ``_test_only_interp_lerp``,
``dauntless::lerp_pose``, which the deleted Python ``lerp_transform`` /
``lerp_point`` were the twin of). A TEST helper; our design."""
import _dauntless_host as _h

from engine.appc.math import TGMatrix3, TGPoint3


def lerp_transform(prev_loc, prev_rot, cur_loc, cur_rot, alpha):
    """The native lerp of two poses, as (TGPoint3, TGMatrix3)."""
    pos, rot9 = _h._test_only_interp_lerp(
        [prev_loc.x, prev_loc.y, prev_loc.z], list(prev_rot.as_tuple()),
        [cur_loc.x, cur_loc.y, cur_loc.z], list(cur_rot.as_tuple()), alpha)
    rot = TGMatrix3()
    rot.set_from_tuple(rot9)
    return TGPoint3(*pos), rot


def lerp_point(a, b, alpha):
    """The native lerp's position of two points (identity rotations)."""
    return lerp_transform(a, TGMatrix3(), b, TGMatrix3(), alpha)[0]
