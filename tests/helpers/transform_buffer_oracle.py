# FROZEN test oracle (moved from engine/ in C runtime phase 1, spec 2026-11-21 R1): the reference the native interpolation buffer (interp_buffer.cc) is compared against; never imported by engine/.
"""The Python TransformBuffer + lerp_point / lerp_transform (render interpolation).

Per-instance previous/current transform snapshots; `sample` returns
`lerp(prev, cur, alpha)`. Pure: no renderer, no App, no global state.
"""

from engine.appc.math import TGMatrix3, TGPoint3
from engine.core.interpolate import nlerp_rotation


def lerp_point(a: TGPoint3, b: TGPoint3, alpha: float) -> TGPoint3:
    return TGPoint3(
        a.x + alpha * (b.x - a.x),
        a.y + alpha * (b.y - a.y),
        a.z + alpha * (b.z - a.z),
    )


def lerp_transform(
    prev_loc: TGPoint3, prev_rot: TGMatrix3,
    cur_loc: TGPoint3, cur_rot: TGMatrix3,
    alpha: float,
) -> tuple:
    """Return interpolated (loc, rot) for a render frame."""
    return lerp_point(prev_loc, cur_loc, alpha), nlerp_rotation(prev_rot, cur_rot, alpha)


class TransformBuffer:
    def __init__(self):
        self._prev = {}  # iid -> (loc, rot)
        self._cur = {}   # iid -> (loc, rot)

    def has(self, iid) -> bool:
        return iid in self._cur

    def roll(self) -> None:
        """Promote current snapshots to previous (start of a tick batch)."""
        self._prev = dict(self._cur)

    def set_current(self, iid, loc, rot) -> None:
        """Record the post-tick live transform. Seeds prev = cur for a
        previously unseen iid so the first rendered frame does not smear."""
        self._cur[iid] = (loc, rot)
        if iid not in self._prev:
            self._prev[iid] = (loc, rot)

    def snap(self, iid, loc, rot) -> None:
        """Set BOTH snapshots to (loc, rot): a discontinuity for this one
        instance (the player handed off into another region set's
        coordinates), which must not be interpolated across."""
        self._prev[iid] = (loc, rot)
        self._cur[iid] = (loc, rot)

    def set_previous(self, iid, loc, rot) -> None:
        """Re-seat prev for an iid already tracked (advance_ticks); an
        untracked iid is ignored, so this never starts tracking one."""
        if iid in self._cur:
            self._prev[iid] = (loc, rot)

    def reset_all(self) -> None:
        """Forget all snapshots (mission swap / scene discontinuity)."""
        self._prev.clear()
        self._cur.clear()

    def prune(self, live_iids) -> None:
        """Drop iids not present in live_iids (despawned instances)."""
        live = set(live_iids)
        for iid in [k for k in self._cur if k not in live]:
            self._cur.pop(iid, None)
            self._prev.pop(iid, None)

    def sample(self, iid, alpha):
        """Return interpolated (loc, rot) for iid, or None if unknown."""
        cur = self._cur.get(iid)
        if cur is None:
            return None
        prev = self._prev.get(iid, cur)
        return lerp_transform(prev[0], prev[1], cur[0], cur[1], alpha)
