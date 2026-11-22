"""Deferred mirror frees and queued off-main pushes (kernels off the lock,
spec 2026-11-03 §2 goal 2, §4, ruling R2).

Before a kernel may compute with the GIL released, nothing may mutate the
mirror tables while it computes. So:

- every mirror-row and transform-slot free (a row token's dealloc, Stage
  7e; a replaced Profile row) is RECORDED, and applied only at a drain point: the start of
  a kernel session (when no other session is open), the tick boundary, and
  the GameLoop's own end-of-tick. A pending row stays valid and its handle
  is not reused until then;
- a mirror push made on a thread other than the main one is QUEUED and
  applied at the next drain. Main-thread pushes keep their direct path.
- Frees drain before pushes, each in recorded order. `nc.reset()` and a
  mission swap drain; `forget_rows()` (the test wipe, just before a
  combat_clear rebuilds the mirror) applies none of the pending row frees.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import sys
import threading
import types

import pytest
from tests.helpers import host_frame_source

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import obj_members  # noqa: E402

_INDEX_MASK = 0xFFFFFFFF


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    gc.collect()
    nc.drain()
    yield
    nc.reset()


def _live(h):
    try:
        _h.combat_dump(h)
    except ValueError:
        return False
    return True


def _object():
    from engine.appc.objects import ObjectClass
    return ObjectClass()


def _forget(obj):
    """Drop the id registry's strong reference: once the caller drops its
    own, gc.collect() frees the object and its row token (on this, the
    main, thread)."""
    from engine.core import ids
    ids.unregister(obj.GetObjID())


class _Spy:
    """Stands in for the bindings module and logs the mirror calls a drain
    makes, in order."""

    def __init__(self, log):
        self._log = log

    def __getattr__(self, name):
        fn = getattr(_h, name)
        if name == "combat_unregister":
            def unregister(h):
                self._log.append(("free", h))
                return fn(h)
            return unregister
        if name == "combat_push_scalar":
            def push(h, fid, code, value):
                self._log.append(("push", h, fid))
                return fn(h, fid, code, value)
            return push
        return fn


def _in_thread(fn):
    t = threading.Thread(target=fn)
    t.start()
    t.join()


# ── Review Focus 1: a pending row stays valid; its handle is not reused ──────

def test_a_finalized_row_stays_valid_until_the_drain():
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    assert _live(h)                         # recorded, not freed
    assert h in [e[0] for e in nc.pending_frees()]
    nc.drain()
    assert not _live(h)
    assert nc.pending_frees() == []


def test_a_pending_handle_is_not_reused_before_the_drain():
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    early = _object()
    assert handle_of(early) & _INDEX_MASK != h & _INDEX_MASK
    nc.drain()
    # The freed index is reused at once after the drain (the free list), so
    # the check above is not vacuous.
    late = _object()
    assert handle_of(late) & _INDEX_MASK == h & _INDEX_MASK
    assert handle_of(late) != h


def test_no_drain_while_a_kernel_session_is_open():
    nc.configure({})
    obj = _object()
    h = handle_of(obj)
    t, use_memo, drift = nc._k1_clocks()
    _h.combat_k1_begin_pump([], 1.0 / 60.0, t, use_memo, drift)
    try:
        assert _h.combat_k1_depth() == 1
        _forget(obj)
        del obj
        gc.collect()
        nc.drain()                          # a nested session's start
        assert _live(h)
    finally:
        _h.combat_k1_abandon()
    nc.drain()
    assert not _live(h)


# ── With their row: the launch module, the part caches, the transform slot ───

def test_the_launch_module_is_released_with_its_row():
    obj = _object()
    h = handle_of(obj)
    mod = types.ModuleType("_t_launch")
    _h.combat_set_launch_module(h, mod)
    held = sys.getrefcount(mod)
    _forget(obj)
    del obj
    gc.collect()
    assert sys.getrefcount(mod) == held
    nc.drain()
    assert sys.getrefcount(mod) == held - 1


def test_the_part_caches_are_forgotten_with_their_row():
    obj = _object()
    h = handle_of(obj)
    nc._slot_names[h] = "part"
    _forget(obj)
    del obj
    gc.collect()
    assert nc._slot_names.get(h) == "part"
    nc.drain()
    assert h not in nc._slot_names


def test_the_transform_slot_is_freed_with_its_row():
    from engine.appc.transform_store import StaleHandleError, get_store
    store = get_store()
    obj = _object()
    xform = obj._xform
    before = store.live_count()
    _forget(obj)
    del obj
    gc.collect()
    assert store.live_count() == before
    store.get_position(*xform)              # still valid
    nc.drain()
    assert store.live_count() == before - 1
    with pytest.raises(StaleHandleError):
        store.get_position(*xform)


# ── Off-main pushes are queued; main-thread pushes are direct (Focus 2) ─────

def test_an_off_main_push_lands_at_the_next_drain_in_order():
    """Retargeted at C runtime phase 2 Task 8 (and Task 13 fix round 1:
    `_stationary` is the ship's native record now) to two ShipClass owned
    motion scalars (the ObjectClass family's `_radius` / `_scale` are native
    record members now, written at once on any thread: objects_native.h)."""
    from engine.appc.ships import ShipClass_Create
    nc.configure({})
    obj = ShipClass_Create("Queued")
    h = handle_of(obj)

    def write():
        obj._current_speed = 3.5
        obj._turn_goal_owns_setpoint = True
    _in_thread(write)
    # Owned since Stage 7b Task 3: the write is queued with its value, and
    # the main thread reads the row until the drain (spec §5.4).
    assert obj._current_speed == 0.0
    assert "_current_speed" not in obj.__dict__    # owned-guard: the row owns it
    assert _h.combat_dump(h)["_current_speed"] == 0.0     # the mirror not yet
    assert [(o is obj, n) for o, n in nc.pending_pushes()] == [
        (True, "_current_speed"), (True, "_turn_goal_owns_setpoint")]
    log = []
    real = nc._h
    nc._h = _Spy(log)
    try:
        nc.drain()
    finally:
        nc._h = real
    assert [e[2] for e in log] == [nc._fid("_current_speed"),
                                   nc._fid("turn_goal_owns_setpoint")]
    row = _h.combat_dump(h)
    assert (row["_current_speed"], row["turn_goal_owns_setpoint"]) == (3.5, 1)
    assert nc.pending_pushes() == []


def test_a_queued_push_applies_the_current_value():
    """The MIRRORED rule: a main-thread write after a queued off-main one
    must not be undone by the drain, because a mirrored push re-reads what
    the object holds at the drain (`_main_or_queue`). Every mirrored
    descriptor field is owned by now, and a property template's typed
    values are written by its C setters at the call (C runtime phase 2 Task
    7: no push to queue), so this pins it on the one mirrored push left on
    a template: its slot-0 launch (push_slot0_launch, the SDK projectile
    resolve SetTorpedoScript(0, ...) calls out to; called off the main
    thread here, as a cache re-read made there would). The owned rule is
    the next test's. A template's own setters refuse off the main thread
    (Task 7 fix round 1: tests/unit/test_properties_native.py), so nothing
    of theirs queues."""
    from engine.appc.properties import TorpedoSystemProperty
    nc.configure({})
    prop = TorpedoSystemProperty("Torpedoes")
    h = handle_of(prop)
    prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    _in_thread(lambda: nc.push_slot0_launch(prop))
    assert [(o is prop, n) for o, n in nc.pending_pushes()] == [
        (True, "push_slot0_launch")]
    prop.SetTorpedoScript(0, "Tactical.Projectiles.KlingonTorpedo")  # direct
    direct = _h.combat_dump(h)["slot0_launch_speed"]
    nc.drain()
    assert _h.combat_dump(h)["slot0_launch_speed"] == direct
    assert nc.pending_pushes() == []
    # A typed value off the main thread is refused, nothing written or queued.
    errs = []

    def off_main():
        try:
            prop.SetMaxCondition(100.0)
        except RuntimeError as e:
            errs.append(e)
    _in_thread(off_main)
    assert len(errs) == 1 and nc.pending_pushes() == []
    assert _h.combat_dump(h)["MaxCondition_set"] == 0


def test_an_off_main_owned_write_beats_a_later_main_write():
    """The OWNED rule, as spec 2026-11-18 stage 7b §8 item 7 states it: an
    owned write made off the main thread is queued with its value, so a
    later main-thread write of the same field is overwritten by it at the
    drain (the older value wins: a lost update). Our design, not
    SDK-forced; no engine Python thread writes owned fields today, and the
    threading stage (stage T, 7b §11.5: "An off-main owned write beats a
    later main-thread write") owns changing it. Retargeted at C runtime
    phase 2 Task 8 to a ShipClass owned scalar (`_containing_set` is a
    native record member now, written at once on any thread)."""
    from engine.appc.ships import ShipClass_Create
    nc.configure({})
    obj = ShipClass_Create("Owned")
    h = handle_of(obj)
    _in_thread(lambda: setattr(obj, "_current_speed", 1.25))
    assert [(o is obj, n) for o, n in nc.pending_pushes()] == [
        (True, "_current_speed")]
    obj._current_speed = 2.5                        # direct: the row now
    assert _h.combat_dump(h)["_current_speed"] == 2.5
    nc.drain()                                      # the queued 1.25 lands
    assert _h.combat_dump(h)["_current_speed"] == 1.25
    assert nc.pending_pushes() == []


def test_an_off_main_condition_watch_write_is_refused():
    """C runtime phase 2 Task 10 fix round 1: a subsystem's watcher state is
    its record's, so an off-main AddRangeCheck is refused first (nothing
    written: the deleted push was queued for the drain)."""
    nc.configure({})
    from engine.appc.subsystems import SensorSubsystem
    sub = SensorSubsystem("Watched")
    h = handle_of(sub)
    w = sub.GetConditionWatcher()
    assert _h.combat_dump(h)["cond_watch_checks"] == 0
    errors = []

    def add():
        try:
            w.AddRangeCheck(0.5, w.FRW_BOTH, None)
        except RuntimeError as e:
            errors.append(str(e))
    _in_thread(add)
    assert len(errors) == 1 and "nothing was written" in errors[0]
    assert w.__dict__["_checks"] == {}
    nc.drain()
    assert _h.combat_dump(h)["cond_watch_checks"] == 0

def test_a_queued_push_for_a_collected_object_is_skipped():
    nc.configure({})
    obj = _object()
    _in_thread(lambda: _sm.put(obj, _radius=3.5))
    _forget(obj)
    del obj
    gc.collect()
    nc.drain()                                      # must not raise
    assert nc.pending_pushes() == []


def test_a_drain_off_the_main_thread_applies_nothing():
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    _in_thread(nc.drain)
    assert _live(h)
    nc.drain()
    assert not _live(h)


def test_a_main_thread_push_is_direct():
    nc.configure({})
    obj = _object()
    h = handle_of(obj)
    obj_members.put(obj, _radius=4.0)
    assert _h.combat_dump(h)["_radius"] == 4.0
    assert nc.pending_pushes() == []


def test_a_main_thread_del_push_is_direct():
    """An SDK __del__ (ConditionPulseReady's RemoveRangeCheck, LM §2.2)
    collected on the main thread pushes at once, as today."""
    nc.configure({})
    obj = _object()
    h = handle_of(obj)

    class _Pusher:
        def __del__(self):
            obj_members.put(obj, _radius=9.0)
    p = _Pusher()
    p.cycle = p
    del p
    gc.collect()
    assert _h.combat_dump(h)["_radius"] == 9.0
    assert nc.pending_pushes() == []


def test_frees_drain_before_pushes():
    from engine.appc.ships import ShipClass_Create
    nc.configure({})
    live = ShipClass_Create("Live")
    gone = _object()
    lh, gh = handle_of(live), handle_of(gone)
    _in_thread(lambda: setattr(live, "_current_speed", 1.5))   # recorded first
    _forget(gone)
    del gone
    gc.collect()
    log = []
    real = nc._h
    nc._h = _Spy(log)
    try:
        nc.drain()
    finally:
        nc._h = real
    assert [e[:2] for e in log] == [("free", gh), ("push", lh)]


# ── The drain points ────────────────────────────────────────────────────────

def test_a_kernel_session_start_drains():
    nc.configure({})
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    nc.k1_pump([], 1.0 / 60.0)
    assert not _live(h)


def test_the_host_tick_boundary_drains():
    from engine import host_loop
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    host_loop._combat_tick_boundary()
    assert not _live(h)


def test_the_game_loop_end_of_tick_drains():
    from engine.core.loop import GameLoop
    loop = GameLoop()
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    loop.tick()
    assert not _live(h)


# ── Review Focus 4: reset, rebuilt mirror, mission swap ──────────────────────

def test_reset_drains_the_pending_lists():
    nc.configure({})
    obj = _object()
    h = handle_of(obj)
    keep = _object()
    _in_thread(lambda: _sm.put(keep, _radius=2.0))
    _forget(obj)
    del obj
    gc.collect()
    nc.reset()
    assert not _live(h)
    assert nc.pending_frees() == [] and nc.pending_pushes() == []


def test_forget_rows_applies_no_stale_row_free_to_a_rebuilt_mirror():
    from engine.appc.transform_store import get_store
    store = get_store()
    nc.configure({})
    obj = _object()
    keep = _object()
    _in_thread(lambda: _sm.put(keep, _radius=2.0))
    _forget(obj)
    del obj
    gc.collect()
    before = store.live_count()
    log = []
    real = nc._h
    nc._h = _Spy(log)
    try:
        # The conftest order: forget first (an owned field's value is read
        # back from its live row), then the clear.
        nc.forget_rows()
    finally:
        nc._h = real
    _h.combat_clear()
    assert log == []                        # no row free, no push
    assert nc.pending_frees() == [] and nc.pending_pushes() == []
    assert store.live_count() == before - 1  # the transform slot is freed


def _dev_swap():
    from engine.host_loop import HostController, MissionSession

    class _StubLoader:
        def load(self, name):
            return MissionSession(mission_name=name)

    class _FakeRenderer:
        def destroy_instance(self, iid):
            pass

    h = HostController()
    h.renderer = _FakeRenderer()
    h.loader = _StubLoader()
    h.session = MissionSession(mission_name="prev")
    h.swap_mission("Next.Mission")
    h._drain_pending_swap()


def test_the_dev_mission_swap_drains():
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    _dev_swap()
    assert not _live(h)
    assert nc.pending_frees() == []


def test_the_dev_mission_swap_drains_what_its_resets_free(monkeypatch):
    """reset_mission_state drops the old mission's last references: the
    frees they record land in the swap too, not at the next tick boundary.
    The drain used to run before the resets, so whatever an earlier test
    left in mission state was freed after it and this file's swap test
    failed in suite order."""
    import engine.host_loop as hl
    held = [_object()]                 # mission state holding a mirror row
    h = handle_of(held[0])
    _forget(held[0])
    real = hl.reset_mission_state

    def reset(renderer):
        real(renderer)
        held.clear()                   # its last reference goes here
        gc.collect()

    monkeypatch.setattr(hl, "reset_mission_state", reset)
    _dev_swap()
    assert not _live(h)
    assert nc.pending_frees() == []


def test_a_mission_change_drains():
    from engine.core import mission_change
    from tests.helpers.mission_change_fixtures import (
        _forget_world, _install, _world)
    try:
        _world()
        _install("_t.Old", Terminate=lambda m: None)
        _install("_t.New", Initialize=lambda m: None)
        obj = _object()
        h = handle_of(obj)
        _forget(obj)
        del obj
        gc.collect()
        assert mission_change.change(mission="_t.New") is True
        assert not _live(h)
        assert nc.pending_frees() == []
    finally:
        _forget_world()


# ── Final review: a raising push, the audit, a pending probe, stalls ────────

def test_a_queued_push_that_raises_is_logged_once_and_the_drain_carries_on(
        capsys):
    """M2: before the queue, an off-main push that raised did so inside a
    __del__, where Python reports it and carries on. A drain does the same:
    the push is logged (once per site), the rest is applied."""
    from engine.appc.ships import ShipClass_Create
    nc.configure({})
    obj = ShipClass_Create("Boom")
    h = handle_of(obj)

    def boom(o, arg):
        raise RuntimeError("boom %d" % arg)
    nc._queue_push(obj, boom, 1, "boom")
    _in_thread(lambda: setattr(obj, "_current_speed", 3.5))
    nc._queue_push(obj, boom, 2, "boom")
    nc.drain()
    assert _h.combat_dump(h)["_current_speed"] == 3.5
    assert nc.pending_pushes() == []
    err = capsys.readouterr().err
    assert err.count("[native-combat]") == 1, err
    assert "boom" in err and "RuntimeError" in err
    nc._queue_push(obj, boom, 3, "boom")             # the same site again
    nc.drain()
    assert "[native-combat]" not in capsys.readouterr().err


def test_the_audit_runs_after_the_drain():
    """M3: DAUNTLESS_NATIVE_AUDIT audits the mirror once a GameLoop tick. An
    off-main push queued since the last drain is not a mirror bypass: the
    audit drains first, so it does not read as Python != mirror."""
    from engine.core.loop import GameLoop
    loop = GameLoop(owns_boundary=False)    # a host's: its boundary is later
    nc.configure({"DAUNTLESS_NATIVE_AUDIT": "1"})   # (GameLoop configures)
    assert nc.audit_enabled()
    obj = _object()
    _in_thread(lambda: _sm.put(obj, _radius=3.5))
    loop.tick()
    assert ("ObjectClass", "_radius") not in nc.audit_failures(), \
        nc.audit_failures()


def test_an_unregistered_object_id_is_not_found_by_the_mirror():
    """M5: Python's probe walk (SensorSubsystem.probes) skips an id that no
    longer resolves (ids.unregister); native can_detect's _live_probes finds
    its probes by obj_id in the mirror, where a collected object's row waits
    for the drain. So the row stops being findable at the unregister, and is
    findable again at ids.register: the two walks agree."""
    from engine.core import ids
    nc.configure({})
    obj = _object()
    h, oid = handle_of(obj), obj.GetObjID()
    assert _h.combat_find_by_obj_id(oid) == h
    ids.unregister(oid)
    assert ids.get_object_by_id(oid) is None
    assert _h.combat_find_by_obj_id(oid) == -1
    assert _live(h)
    ids.register(obj)
    assert _h.combat_find_by_obj_id(oid) == h
    # Off the main thread: queued like a push, applied at the drain.
    _in_thread(lambda: ids.unregister(oid))
    assert _h.combat_find_by_obj_id(oid) == h
    nc.drain()
    assert _h.combat_find_by_obj_id(oid) == -1
    del obj
    gc.collect()
    nc.drain()
    assert not _live(h)


def test_a_long_pending_free_list_is_logged_once(monkeypatch, capsys):
    """M9: nothing drains while no tick runs (a menu, a pre-boot screen):
    the frees pile up. Past the bound, one line on stderr."""
    monkeypatch.setattr(nc, "PENDING_FREES_WARN", 3)
    for _ in range(3):
        nc.defer_free()
    assert "[native-combat]" not in capsys.readouterr().err
    for _ in range(5):
        nc.defer_free()
    err = capsys.readouterr().err
    assert err.count("[native-combat]") == 1, err
    assert "pending" in err
    nc.drain()
    assert nc.pending_frees() == []


def test_a_drain_skipped_at_the_tick_boundary_by_an_open_session_is_logged(
        capsys):
    """M9: a K1 session leaked open (K1 nests, so the next begin does not
    throw) stops every drain. At a tick boundary no session should be open:
    a drain skipped there says so, once."""
    from engine import host_loop
    nc.configure({})
    obj = _object()
    h = handle_of(obj)
    t, use_memo, drift = nc._k1_clocks()
    _h.combat_k1_begin_pump([], 1.0 / 60.0, t, use_memo, drift)
    try:
        _forget(obj)
        del obj
        gc.collect()
        host_loop._combat_tick_boundary()
        host_loop._combat_tick_boundary()
        assert _live(h)
        err = capsys.readouterr().err
        assert err.count("[native-combat]") == 1, err
        assert "session" in err
        nc.drain()                          # mid-tick: an open session is
        assert "[native-combat]" not in capsys.readouterr().err   # normal
    finally:
        _h.combat_k1_abandon()
    host_loop._combat_tick_boundary()
    assert not _live(h)


def test_a_paused_frame_drains():
    """M9: a paused frame runs no tick, so no tick boundary drains. run()'s
    paused-frame branch (`if pause.sim_frozen:`) drains instead.
    STRUCTURAL, like tests/unit/test_spv_anchor_pose.py's: run() has no seam
    to execute one frame from a test."""
    import ast
    from engine import host_loop
    tree = ast.parse(host_frame_source.run_source())
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.If)
                and isinstance(node.test, ast.Attribute)
                and node.test.attr == "sim_frozen"):
            continue
        for stmt in node.body:
            for inner in ast.walk(stmt):
                if (isinstance(inner, ast.Call)
                        and isinstance(inner.func, ast.Attribute)
                        and inner.func.attr == "drain"
                        and isinstance(inner.func.value, ast.Name)
                        and inner.func.value.id == "_native_combat"):
                    found.append(inner)
    assert len(found) == 1, found
