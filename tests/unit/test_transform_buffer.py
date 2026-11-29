"""Unit tests for the render transform snapshot buffer: the host's native
buffer (engine/core/native_transform_buffer.py over interp_buffer.cc), each
instance's pose read from its sim source in the live transform store.

These tests pinned the frozen pure-Python TransformBuffer
(tests/helpers/transform_buffer_oracle.py, deleted by C runtime phase 2
hygiene slice 2.12); they are retargeted to the native buffer, every
assertion kept. `_Rig` names each instance by the label the Python tests
used (7, 8, 9): `set_current` puts the instance's sim source on the pose,
then tracks it (an unseen instance: prev = cur, no smear) or captures (the
frame-end publish: cur = the live pose)."""

import pytest

import _dauntless_host as _h

from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import ObjectClass
from engine.core.native_transform_buffer import NativeTransformBuffer

_ORIGIN = (0.0, 0.0, 0.0)


def _ident():
    m = TGMatrix3(); m.MakeIdentity(); return m


class _Rig:
    """A native buffer and, per label, a render instance whose sim source is
    an ObjectClass the test moves."""

    def __init__(self):
        self.buf = NativeTransformBuffer()
        self._inst = {}

    def _of(self, label):
        got = self._inst.get(label)
        if got is None:
            o = ObjectClass()
            iid = _h.create_instance(0)
            _h.set_instance_sim_source(iid, *o._xform, 1.0, _ORIGIN)
            got = self._inst[label] = (o, iid)
        return got

    def iid(self, label):
        return self._of(label)[1]

    def place(self, label, loc, rot=None):
        o, _iid = self._of(label)
        if rot is not None:
            o.SetMatrixRotation(rot)
        o.SetTranslateXYZ(loc.x, loc.y, loc.z)

    def set_current(self, label, loc, rot):
        """Record the post-tick live pose: an untracked instance starts
        tracking (prev = cur), a tracked one is captured."""
        self.place(label, loc, rot)
        iid = self.iid(label)
        if self.buf.has(iid):
            self.buf.capture()
        else:
            self.buf.track(iid, False)

    def has(self, label):
        return self.buf.has(self.iid(label))

    def sample(self, label, alpha):
        return self.buf.sample(self.iid(label), alpha)

    def close(self):
        for _o, iid in self._inst.values():
            self.buf.untrack(iid)
            _h.destroy_instance(iid)
        self._inst.clear()


@pytest.fixture
def rig():
    r = _Rig()
    try:
        yield r
    finally:
        _h.interp_handover_cancel()
        r.close()


def test_new_iid_seeds_prev_equal_to_cur_no_smear(rig):
    rig.set_current(7, TGPoint3(10.0, 0.0, 0.0), _ident())
    loc, _rot = rig.sample(7, 0.0)
    assert (loc.x, loc.y, loc.z) == (10.0, 0.0, 0.0)
    loc1, _ = rig.sample(7, 1.0)
    assert (loc1.x, loc1.y, loc1.z) == (10.0, 0.0, 0.0)  # prev == cur


def test_roll_then_set_current_interpolates_across_last_tick(rig):
    rig.set_current(7, TGPoint3(0.0, 0.0, 0.0), _ident())  # frame 0 seed
    rig.buf.roll()                          # frame 1: cur -> prev
    rig.set_current(7, TGPoint3(4.0, 0.0, 0.0), _ident())  # new cur
    loc, _ = rig.sample(7, 0.0)
    assert loc.x == 0.0          # alpha 0 -> prev
    loc, _ = rig.sample(7, 0.5)
    assert loc.x == 2.0          # midpoint
    loc, _ = rig.sample(7, 1.0)
    assert loc.x == 4.0          # alpha 1 -> cur


def test_zero_tick_frame_keeps_state(rig):
    rig.set_current(7, TGPoint3(0.0, 0.0, 0.0), _ident())
    rig.buf.roll()
    rig.set_current(7, TGPoint3(4.0, 0.0, 0.0), _ident())
    # A 0-tick frame: no roll, no set_current. Sampling still works and
    # alpha grows toward cur as the accumulator fills.
    loc, _ = rig.sample(7, 0.75)
    assert loc.x == 3.0


def test_reset_all_clears_stale_state(rig):
    rig.set_current(7, TGPoint3(0.0, 0.0, 0.0), _ident())
    rig.buf.roll()
    rig.set_current(7, TGPoint3(999.0, 0.0, 0.0), _ident())
    rig.buf.reset_all()
    # After a swap: re-seed; first sample renders at live, no smear.
    rig.set_current(7, TGPoint3(5.0, 0.0, 0.0), _ident())
    loc, _ = rig.sample(7, 0.0)
    assert loc.x == 5.0
    loc, _ = rig.sample(7, 1.0)
    assert loc.x == 5.0


def test_prune_drops_absent_iids(rig):
    rig.set_current(7, TGPoint3(0.0, 0.0, 0.0), _ident())
    rig.set_current(8, TGPoint3(0.0, 0.0, 0.0), _ident())
    rig.buf.prune({rig.iid(7)})
    assert rig.has(7)
    assert not rig.has(8)
    # The native snapshot is dropped too, not just the tracked set (has()
    # only reads the set).
    assert rig.sample(8, 0.5) is None
    assert _h.interp_sample(rig.iid(8), 0.5) is None


def test_sample_unknown_iid_returns_none(rig):
    assert rig.sample(99, 0.5) is None


# --- multi-tick frames (motion-trace finding 2026-10-17) ---------------------
# A render frame slower than one tick runs 2+ ticks. prev must be the pose
# before the LAST tick, so lerp(prev, cur, alpha) spans exactly one tick like
# alpha does. Rolled once before the batch, prev sat 2 ticks back: the drawn
# ship lagged on every 2-tick frame and leapt on the next (E1M1 undock at
# ~20 ms frames: steps of 0.02 then 0.10 GU against an even 0.05).

from engine.core.transform_buffer import advance_ticks


class _Ship:
    """Instance 7's sim source, one GU further along x per tick."""

    def __init__(self, rig):
        self.rig = rig
        self.x = 0.0

    def tick(self):
        self.x += 1.0
        self.rig.place(7, TGPoint3(self.x, 0.0, 0.0))

    def poses(self):
        raise AssertionError("the native buffer re-seats from the live "
                             "store: live_poses is never walked")


def _frame(rig, ship, n):
    advance_ticks(rig.buf, n, ship.tick, ship.poses)
    if n:
        rig.set_current(7, TGPoint3(ship.x, 0.0, 0.0), _ident())


def test_two_tick_frame_interpolates_across_the_last_tick_only(rig):
    ship = _Ship(rig)
    _frame(rig, ship, 1)                  # seed: x = 1
    _frame(rig, ship, 2)                  # x 1 -> 3
    assert rig.sample(7, 0.0)[0].x == 2.0     # pose before the last tick
    assert rig.sample(7, 0.5)[0].x == 2.5


def test_one_tick_frame_is_unchanged(rig):
    ship = _Ship(rig)
    _frame(rig, ship, 1)
    _frame(rig, ship, 1)                  # x 1 -> 2
    assert rig.sample(7, 0.0)[0].x == 1.0
    assert rig.sample(7, 1.0)[0].x == 2.0


def test_zero_tick_frame_runs_nothing_and_keeps_the_snapshots(rig):
    ship = _Ship(rig)
    _frame(rig, ship, 1)
    _frame(rig, ship, 1)
    _frame(rig, ship, 0)
    assert ship.x == 2.0
    assert rig.sample(7, 0.5)[0].x == 1.5


def test_drawn_motion_is_even_across_mixed_tick_frames(rig):
    """The undock pattern: 2,1,1,1 ticks per frame at a steady 20 ms. Sampled
    at the accumulator's alpha, the drawn x advances by a constant 1.2 ticks
    per frame."""
    from engine.core.timestep import step_accumulator
    tick_dt, frame_dt = 1.0 / 60.0, 0.020
    ship = _Ship(rig)
    acc, drawn = 0.0, []
    for _ in range(40):
        acc, n = step_accumulator(acc, frame_dt, tick_dt, 0.25)
        _frame(rig, ship, n)
        if ship.x:
            drawn.append(rig.sample(7, acc / tick_dt)[0].x)
    steps = [b - a for a, b in zip(drawn[5:], drawn[6:])]
    assert max(steps) - min(steps) < 1e-9, steps


def test_untracked_live_poses_are_ignored(rig):
    """A live pose for an instance the buffer is not tracking (the
    manually-flown player) must not start tracking it: the multi-tick
    re-seat reads only tracked instances."""
    rig.place(9, TGPoint3(1.0, 0.0, 0.0))
    advance_ticks(rig.buf, 2, lambda: None, None)
    assert not rig.has(9)
    assert _h.interp_sample(rig.iid(9), 0.5) is None


# --- a native buffer re-seats itself from the live store ---------------------

class _ReseatBuf:
    """Records the calls advance_ticks makes on a buffer that re-seats from
    the live store itself (NativeTransformBuffer): no live_poses() walk."""

    def __init__(self, log):
        self._log = log

    def roll(self):
        self._log.append("roll")

    def reseat_from_live(self):
        self._log.append("reseat")

    def set_previous(self, *_a):
        raise AssertionError("a reseating buffer must not be fed live poses")


def test_advance_ticks_reseats_from_live_once_on_multi_tick_frames():
    log = []

    def live_poses():
        raise AssertionError("live_poses must not be walked")
    advance_ticks(_ReseatBuf(log), 3, lambda: log.append("tick"), live_poses)
    assert log == ["roll", "tick", "tick", "reseat", "tick"]


def test_advance_ticks_never_reseats_a_one_tick_frame():
    log = []
    advance_ticks(_ReseatBuf(log), 1, lambda: log.append("tick"), None)
    assert log == ["roll", "tick"]
