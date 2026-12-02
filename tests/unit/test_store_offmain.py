"""The transform store's off-main rule (native App layer Stage 11+12 Task
A2, spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§4.2 A2, ruling 6; our design).

A thread other than the main thread never touches the store:
its ``transform_set_position`` / ``_set_rotation`` queue a native record,
its ``transform_free`` is deferred, both applied in order on the main
thread by ``native_combat.drain()``; its ``transform_alloc`` raises. No
read-your-writes overlay: the writer reads the old pose until the drain.
A released compute (kernel M reads and writes the store) therefore never
sees another thread's write.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import threading
import time

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3

_ROT_A = (0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
_ROT_B = (1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 1.0, 0.0)
_IDENT = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def _on_thread(fn):
    """fn() on another thread: {"value": ...} or {"error": exc}."""
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:      # noqa: BLE001 - reported to the test
            out["error"] = e

    th = threading.Thread(target=run)
    th.start()
    th.join(10.0)
    assert not th.is_alive()
    return out


def _slot(pos=(1.0, 2.0, 3.0)):
    xi, xg = _h.transform_alloc()
    _h.transform_set_position(xi, xg, *pos)
    return xi, xg


def test_offmain_set_position_is_queued_then_drained():
    xi, xg = _slot()
    out = _on_thread(lambda: _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0))
    assert "error" not in out, out
    # Not applied on the thread, and no overlay: main reads the old value.
    assert tuple(_h.transform_get_position(xi, xg)) == (1.0, 2.0, 3.0)
    assert _h.transform_offmain_pending() == 1
    nc.drain()
    assert _h.transform_offmain_pending() == 0
    assert tuple(_h.transform_get_position(xi, xg)) == (4.0, 5.0, 6.0)
    _h.transform_free(xi, xg)


def test_offmain_writes_apply_in_order():
    a = _slot((0.0, 0.0, 0.0))
    b = _slot((0.0, 0.0, 0.0))
    _h.transform_set_rotation(*a, _IDENT)
    _h.transform_set_rotation(*b, _IDENT)

    def writes():
        _h.transform_set_position(*a, 1.0, 1.0, 1.0)
        _h.transform_set_rotation(*b, _ROT_A)
        _h.transform_set_position(*b, 7.0, 7.0, 7.0)
        _h.transform_set_rotation(*a, _ROT_A)
        _h.transform_set_position(*a, 2.0, 2.0, 2.0)
        _h.transform_set_rotation(*b, _ROT_B)

    out = _on_thread(writes)
    assert "error" not in out, out
    assert _h.transform_offmain_pending() == 6
    assert tuple(_h.transform_get_position(*a)) == (0.0, 0.0, 0.0)
    assert tuple(_h.transform_get_rotation(*b)) == _IDENT
    nc.drain()
    # Each slot ends at its LAST queued write: the records ran in order.
    assert tuple(_h.transform_get_position(*a)) == (2.0, 2.0, 2.0)
    assert tuple(_h.transform_get_rotation(*a)) == _ROT_A
    assert tuple(_h.transform_get_position(*b)) == (7.0, 7.0, 7.0)
    assert tuple(_h.transform_get_rotation(*b)) == _ROT_B
    # A write queued after a free of its slot meets a stale handle at the
    # drain: skipped, and the records after it still apply.
    c = _slot((3.0, 3.0, 3.0))

    def free_then_write():
        _h.transform_free(*c)
        _h.transform_set_position(*c, 9.0, 9.0, 9.0)
        _h.transform_set_position(*a, 5.0, 5.0, 5.0)

    out = _on_thread(free_then_write)
    assert "error" not in out, out
    nc.drain()
    assert _h.transform_offmain_pending() == 0
    assert tuple(_h.transform_get_position(*a)) == (5.0, 5.0, 5.0)
    with pytest.raises(RuntimeError):
        _h.transform_get_position(*c)
    _h.transform_free(*a)
    _h.transform_free(*b)


def test_offmain_free_is_deferred():
    xi, xg = _slot()
    live = _h.transform_live_count()
    out = _on_thread(lambda: _h.transform_free(xi, xg))
    assert "error" not in out, out
    # Still live until the drain: main reads it as before.
    assert _h.transform_live_count() == live
    assert tuple(_h.transform_get_position(xi, xg)) == (1.0, 2.0, 3.0)
    assert _h.transform_offmain_pending() == 1
    nc.drain()
    assert _h.transform_live_count() == live - 1
    with pytest.raises(RuntimeError):
        _h.transform_get_position(xi, xg)


def test_clear_applies_queued_frees_and_drops_writes():
    """Track A+B fix round 1, A-m4: the clear (the mission swap's and the
    per-test reset) drops the queued WRITES but applies the queued FREES:
    a slot freed off the main thread is returned, never leaked."""
    xi, xg = _slot()
    yi, yg = _slot()
    live = _h.transform_live_count()

    def writes():
        _h.transform_free(xi, xg)
        _h.transform_set_position(yi, yg, 4.0, 5.0, 6.0)

    out = _on_thread(writes)
    assert "error" not in out, out
    assert _h.transform_offmain_pending() == 2
    try:
        _h.transform_offmain_clear()
        assert _h.transform_offmain_pending() == 0
        assert _h.transform_live_count() == live - 1      # x freed
        with pytest.raises(RuntimeError):
            _h.transform_get_position(xi, xg)
        assert tuple(_h.transform_get_position(yi, yg)) == (1.0, 2.0, 3.0)
    finally:
        _h.transform_free(yi, yg)


def test_offmain_alloc_raises():
    live = _h.transform_live_count()
    out = _on_thread(_h.transform_alloc)
    err = out.get("error")
    assert isinstance(err, RuntimeError), out
    assert str(err) == ("transform_alloc: off the main thread; "
                        "nothing was written")
    assert _h.transform_live_count() == live
    assert _h.transform_offmain_pending() == 0


def test_held_compute_never_sees_a_thread_write():
    """Kernel M (the motion compute, which reads and writes the store) is
    held by the GIL probe with the GIL released; meanwhile another thread
    moves the ship. The write is queued, so the compute integrates from the
    pre-write pose (the twin, stepped in the same call with no thread
    write, moves by the same amount); the drain then applies the write.
    A two-ship scene (tests/helpers/sdk_ai_world.world), no launch."""
    from tests.helpers.sdk_ai_world import world
    ships, _target = world(n_ships=2)
    ours, twin = ships
    for s in ships:
        s.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), 0)   # model frame
    p0 = ours.GetWorldLocation()
    t0 = twin.GetWorldLocation()
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        try:
            ours.SetTranslateXYZ(5000.0, 6000.0, 7000.0)
            out["wrote"] = True
        except BaseException as e:      # noqa: BLE001 - reported to the test
            out["error"] = e
        _h.combat_gil_probe_step()

    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        _h.combat_motion_step_rows(
            [handle_of(ours), handle_of(twin)], -1,
            1.0 / 60.0, 0, False)
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_compute_take(5)
    assert out.get("depth", 0) >= 1, out
    assert out.get("wrote") is True, out
    p1 = ours.GetWorldLocation()
    t1 = twin.GetWorldLocation()
    # The compute read the pre-write pose: the same step as the twin's.
    for a0, a1, b0, b1 in ((p0.x, p1.x, t0.x, t1.x), (p0.y, p1.y, t0.y, t1.y),
                           (p0.z, p1.z, t0.z, t1.z)):
        assert abs((a1 - a0) - (b1 - b0)) < 1e-9, (p0, p1, t0, t1)
    assert abs(p1.x - p0.x) < 1.0 and abs(p1.y - p0.y) < 1.0
    assert _h.transform_offmain_pending() == 1
    nc.drain()
    p2 = ours.GetWorldLocation()
    assert (p2.x, p2.y, p2.z) == (5000.0, 6000.0, 7000.0)


# ── never an older value over a newer main write (final review W-3) ────────
# The deleted native_combat._main_or_queue's rule and the collision doors'
# C-2 (collision_doors.h; T20 slice 20-J): a
# queued absolute write lands at the drain only if no main-thread door write
# to that slot's position (or rotation) came after it was queued. A queued
# write that lands does not count, so queued writes still land in order; a
# kernel's write is no door write (the held-compute test above).

def test_a_main_position_write_after_the_queue_survives_the_drain():
    xi, xg = _slot()
    out = _on_thread(lambda: _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0))
    assert "error" not in out, out
    _h.transform_set_position(xi, xg, 7.0, 8.0, 9.0)     # the newer write
    nc.drain()
    assert _h.transform_offmain_pending() == 0
    assert tuple(_h.transform_get_position(xi, xg)) == (7.0, 8.0, 9.0)
    _h.transform_free(xi, xg)


def test_a_main_rotation_write_after_the_queue_survives_the_drain():
    xi, xg = _slot()
    _h.transform_set_rotation(xi, xg, _IDENT)
    out = _on_thread(lambda: _h.transform_set_rotation(xi, xg, _ROT_A))
    assert "error" not in out, out
    _h.transform_set_rotation(xi, xg, _ROT_B)            # the newer write
    nc.drain()
    assert tuple(_h.transform_get_rotation(xi, xg)) == _ROT_B
    _h.transform_free(xi, xg)


def test_a_superseded_slot_field_leaves_the_other_field_landing():
    """The rule is per slot AND per field: a main position write drops the
    queued position, never the queued rotation."""
    xi, xg = _slot()
    _h.transform_set_rotation(xi, xg, _IDENT)

    def writes():
        _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0)
        _h.transform_set_rotation(xi, xg, _ROT_A)

    out = _on_thread(writes)
    assert "error" not in out, out
    _h.transform_set_position(xi, xg, 7.0, 8.0, 9.0)
    nc.drain()
    assert tuple(_h.transform_get_position(xi, xg)) == (7.0, 8.0, 9.0)
    assert tuple(_h.transform_get_rotation(xi, xg)) == _ROT_A
    _h.transform_free(xi, xg)


def test_a_queued_write_after_the_main_write_still_lands():
    """Only a write the main thread superseded is dropped: one queued
    after the main write is the newer value, and two queued writes with no
    main write between land in order."""
    xi, xg = _slot()
    _h.transform_set_position(xi, xg, 7.0, 8.0, 9.0)

    def writes():
        _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0)
        _h.transform_set_position(xi, xg, 1.5, 2.5, 3.5)

    out = _on_thread(writes)
    assert "error" not in out, out
    nc.drain()
    assert tuple(_h.transform_get_position(xi, xg)) == (1.5, 2.5, 3.5)
    _h.transform_free(xi, xg)
