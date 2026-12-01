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

The drain and the frees are C since T20 slice 20-F2 (native/src/host/
combat_drain.h): its own pins are tests/unit/test_combat_drain_native.py.
"""
from tests.helpers import watcher_members
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import math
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


def _queued_ship(name):
    """A ship with a row: the object the queue tests write for. The write
    is a production one that is QUEUED off the main thread and replayed at
    the drain: SetCollisionsOn (a real off-main caller's, Ruling T20-3 F-5;
    a typed C record since T20 slice 20-J, collision_doors.h). (The carrier was an owned descriptor's write until
    T20 slice 20-G1, then `push_mount_order` until 20-F1 made every push
    with no real off-main caller refuse there.)"""
    import App
    ship = App.ShipClass_Create(name)
    assert handle_of(ship) is not None
    return ship


def _queue_collisions_off(ship):
    from engine.appc import collision_state
    _in_thread(lambda: collision_state.set_collisions_on(ship, 0))


def _forget(obj):
    """Drop the id registry's strong reference: once the caller drops its
    own, gc.collect() frees the object and its row token (on this, the
    main, thread)."""
    from engine.core import ids
    ids.unregister(obj.GetObjID())


def _observe(log, watch=None):
    """Log each queued collision write the drain applies, in order: the
    door's records are typed and C (collision_doors.h; T20 slice 20-J), so
    they are seen through THE OFF-MAIN QUEUE's TEST-ONLY apply observer --
    ("push", the owner's row handle) per record that LANDED (a superseded
    record dropped by its applier is not logged), or with `watch` a row
    handle whose
    liveness each applied record also records (the frees are THE DRAIN's C,
    T20 slice 20-F2: no Python binding call of theirs is left to log).
    Cleared per test (TEST_SEAMS)."""
    def on_apply(label, owner, landed):
        if label != "SetCollisionsOn" or not landed:
            return
        h = handle_of(owner)
        log.append(("push", h) if watch is None
                   else ("push", h, _live(watch)))
    _h.offmain_set_apply_observer(on_apply)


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
    assert h in [e[0] for e in _h.combat_pending_frees()]
    nc.drain()
    assert not _live(h)
    assert _h.combat_pending_frees() == []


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
    # The K1 entry's clocks (its drain has nothing to do yet).
    t, use_memo, drift = _h.combat_k1_session_entry([])
    obj = _object()
    h = handle_of(obj)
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
    """A row's launch module is released when its row is FREED (the drain),
    not when the object goes. Re-anchored by T20 slice 20-G5b on the launch
    cache's own push (an ammo type's resolved projectile module: the row's
    owned reference), the deleted TEST-ONLY combat_set_launch_module gone."""
    from engine.appc import weapon_subsystems as ws
    script = "Tactical.Projectiles.PhotonTorpedo"
    ammo = ws.TorpedoAmmoType("Launch", launch_speed=1.0, power_cost=1.0,
                              max_torpedoes=5, script=script)
    assert handle_of(ammo) is not None
    nc.push_ammo_launch(ammo)
    mod = ws._projectile_modules[script]
    held = sys.getrefcount(mod)
    del ammo
    gc.collect()
    assert sys.getrefcount(mod) == held      # the free waits for the drain
    nc.drain()
    assert sys.getrefcount(mod) == held - 1


def test_the_part_caches_are_forgotten_with_their_row():
    obj = _object()
    h = handle_of(obj)
    # THE SLOT NAMES are C (part_slots.h; T20 slice 20-I3a): armed through
    # the TEST-ONLY setter, read back through the state read.
    _h.test_part_state(set_slot_names={h: ("part",)})
    _forget(obj)
    del obj
    gc.collect()
    assert _h.test_part_state()["slot_names"].get(h) == ("part",)
    nc.drain()
    assert h not in _h.test_part_state()["slot_names"]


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
    """A queued write made off the main thread writes nothing there: it is
    recorded, and the next drain replays it on the main thread, in recorded
    order."""
    from engine.appc import collision_state
    nc.configure({})
    a, b = _queued_ship("Queued A"), _queued_ship("Queued B")
    c = _queued_ship("Direct C")
    ha, hb, hc = handle_of(a), handle_of(b), handle_of(c)
    log = []
    _observe(log)
    _queue_collisions_off(b)
    _queue_collisions_off(a)
    assert log == []                                # not yet
    assert _h.offmain_pending() == [
        (b, "SetCollisionsOn"), (a, "SetCollisionsOn")]
    assert collision_state.collisions_on(a)         # nothing written there
    collision_state.set_collisions_on(c, 0)         # main thread: direct
    assert not collision_state.collisions_on(c)     # landed at once ...
    assert log == [] and len(_h.offmain_pending()) == 2   # ... unqueued
    nc.drain()
    assert log == [("push", hb), ("push", ha)]
    assert hc not in [e[1] for e in log]
    assert _h.offmain_pending() == []
    assert not collision_state.collisions_on(a)
    assert not collision_state.collisions_on(b)


def test_an_off_main_push_with_no_real_caller_is_refused():
    """T20 slice 20-F1 (Ruling T20-3 F-5): a mirror push with no real
    off-main caller is REFUSED there -- RuntimeError, nothing written or
    queued -- so the main thread's value stands. (Until 20-F1 it was queued
    and re-read at the drain; pinned on a template's slot-0 launch, the
    launch cache's push_slot0 since T20 slice 20-I2a, launch_cache.h.) A
    template's own setters refuse off the main thread too (Task 7 fix
    round 1: tests/unit/test_properties_native.py)."""
    from engine.appc.properties import TorpedoSystemProperty
    nc.configure({})
    prop = TorpedoSystemProperty("Torpedoes")
    h = handle_of(prop)
    prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    before = _h.combat_dump(h)["slot0_launch_speed"]
    errs = []

    def push():
        try:
            _h.launch_push_slot0(prop)
        except RuntimeError as e:
            errs.append(str(e))
    _in_thread(push)
    assert len(errs) == 1 and "launch_push_slot0" in errs[0]
    assert "off the main thread" in errs[0]
    assert _h.offmain_pending() == []
    assert _h.combat_dump(h)["slot0_launch_speed"] == before
    prop.SetTorpedoScript(0, "Tactical.Projectiles.KlingonTorpedo")  # direct
    direct = _h.combat_dump(h)["slot0_launch_speed"]
    nc.drain()
    assert _h.combat_dump(h)["slot0_launch_speed"] == direct
    # A typed value off the main thread is refused, nothing written or queued.
    errs = []

    def off_main():
        try:
            prop.SetMaxCondition(100.0)
        except RuntimeError as e:
            errs.append(e)
    _in_thread(off_main)
    assert len(errs) == 1 and _h.offmain_pending() == []
    assert _h.combat_dump(h)["MaxCondition_set"] == 0


# (test_an_off_main_owned_write_beats_a_later_main_write left with T20
# slice 20-G1: it pinned the OWNED rule -- an owned descriptor's off-main
# write was queued WITH ITS VALUE, so it overwrote a later main-thread write
# at the drain. No descriptor is left and no member write queues: every C
# member writer checks the main thread first and refuses off it, the next
# test's case and tests/unit/test_ship_members.py's, test_warp_engine_
# members.py's, test_nebula_native.py's and test_watcher_native.py's.)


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
    assert watcher_members.get(w)["checks"] == {}
    nc.drain()
    assert _h.combat_dump(h)["cond_watch_checks"] == 0

def test_a_queued_push_for_a_collected_object_is_skipped(monkeypatch):
    from engine.appc import collision_state
    nc.configure({})
    obj = _object()
    # The record's apply, observed (the apply observer, after an applied
    # record): the drain must not APPLY it for a collected owner -- "wrote
    # nothing" alone would also hold for an apply with None (a keyless
    # refusal).
    ran = []
    _h.offmain_set_apply_observer(lambda label, o, landed: ran.append(o))
    keyless = collision_state.refusals()
    _queue_collisions_off(obj)                      # a real queued record
    assert _h.offmain_pending() == [(obj, "SetCollisionsOn")]
    _forget(obj)
    del obj
    gc.collect()
    assert _h.offmain_pending() == [(None, "SetCollisionsOn")]
    nc.drain()                                      # must not raise
    assert ran == []                                # skipped: never run
    assert collision_state.refusals() == keyless
    assert _h.offmain_pending() == []


def test_a_drain_off_the_main_thread_applies_nothing():
    obj = _object()
    h = handle_of(obj)
    _forget(obj)
    del obj
    gc.collect()
    applied = _h.combat_row_free_counts()
    _in_thread(nc.drain)
    assert _live(h)
    assert _h.combat_row_free_counts()["applied_off_main"] == \
        applied["applied_off_main"]
    nc.drain()
    assert not _live(h)
    assert _h.combat_row_free_counts()["applied_main"] == \
        applied["applied_main"] + 1


def test_a_main_thread_push_is_direct():
    nc.configure({})
    obj = _object()
    h = handle_of(obj)
    obj_members.put(obj, _radius=4.0)
    assert _h.combat_dump(h)["_radius"] == 4.0
    assert _h.offmain_pending() == []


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
    assert _h.offmain_pending() == []


def test_frees_drain_before_pushes():
    """The push recorded FIRST is replayed after the free recorded after it:
    when its replay runs, the freed row is already gone (THE DRAIN's step 5
    before step 6, combat_drain.h)."""
    nc.configure({})
    live = _queued_ship("Live")
    gone = _object()
    lh, gh = handle_of(live), handle_of(gone)
    _queue_collisions_off(live)                      # recorded first
    _forget(gone)
    del gone
    gc.collect()
    log = []
    _observe(log, watch=gh)
    nc.drain()
    assert log == [("push", lh, False)]
    assert not _live(gh)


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
    keep = _queued_ship("Keep")
    _queue_collisions_off(keep)                     # a real queued record
    assert _h.offmain_pending() == [(keep, "SetCollisionsOn")]
    _forget(obj)
    del obj
    gc.collect()
    nc.reset()
    assert not _live(h)
    assert _h.combat_pending_frees() == [] and _h.offmain_pending() == []


def test_forget_rows_applies_no_stale_row_free_to_a_rebuilt_mirror():
    """forget_rows (combat_discard_pending_rows, C): the queued record is
    dropped unreplayed, no row free is applied (the drain's applied count
    does not move), and the transform slot is freed."""
    from engine.appc.transform_store import get_store
    store = get_store()
    nc.configure({})
    obj = _object()
    keep = _queued_ship("Keep")
    _queue_collisions_off(keep)                     # a real queued record
    _forget(obj)
    del obj
    gc.collect()
    assert _h.offmain_pending() == [(keep, "SetCollisionsOn")]
    assert len(_h.combat_pending_frees()) == 1
    before = store.live_count()
    applied = _h.combat_row_free_counts()["applied_main"]
    log = []
    _observe(log)
    # The conftest order: forget first (an owned field's value is read
    # back from its live row), then the clear.
    nc.forget_rows()
    _h.combat_clear()
    nc.drain()
    assert log == []                        # no push replayed
    assert _h.combat_row_free_counts()["applied_main"] == applied  # no free
    assert _h.combat_pending_frees() == [] and _h.offmain_pending() == []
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
    assert _h.combat_pending_frees() == []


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
    assert _h.combat_pending_frees() == []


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
        assert _h.combat_pending_frees() == []
    finally:
        _forget_world()


# ── Final review: a raising push, the audit, a pending probe, stalls ────────

def test_a_queued_push_that_raises_is_logged_once_and_the_drain_carries_on(
        capsys):
    """M2: before the queue, an off-main push that raised did so inside a
    __del__, where Python reports it and carries on. A drain does the same:
    the push is logged (once per site), the rest is applied."""
    nc.configure({})
    obj = _queued_ship("Boom")
    applied = []

    def boom(o, arg):
        raise RuntimeError("boom %d" % arg)
    _h.offmain_defer_call(obj, boom, 1, "boom")
    _h.offmain_defer_call(obj, lambda o, arg: applied.append((o, arg)), 3, "ok")
    _h.offmain_defer_call(obj, boom, 2, "boom")
    nc.drain()
    assert applied == [(obj, 3)]            # the push between them landed
    assert _h.offmain_pending() == []
    err = capsys.readouterr().err
    assert err.count("[native-combat]") == 1, err
    assert "boom" in err and "RuntimeError" in err
    _h.offmain_defer_call(obj, boom, 3, "boom")             # the same site again
    nc.drain()
    assert "[native-combat]" not in capsys.readouterr().err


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
    # THE BOUND is C (combat_drain.h; T20 slice 20-F2, F-8): its TEST-ONLY
    # seam, cleared between tests (tests/helpers/in_flight.py TEST_SEAMS).
    _h.test_set_pending_frees_warn(3)
    for _ in range(3):
        nc.defer_free()
    assert "[native-combat]" not in capsys.readouterr().err
    for _ in range(5):
        nc.defer_free()
    err = capsys.readouterr().err
    assert err.count("[native-combat]") == 1, err
    assert "pending" in err
    nc.drain()
    assert _h.combat_pending_frees() == []


def test_a_drain_skipped_at_the_tick_boundary_by_an_open_session_is_logged(
        capsys):
    """M9: a K1 session leaked open (K1 nests, so the next begin does not
    throw) stops every drain. At a tick boundary no session should be open:
    a drain skipped there says so, once."""
    from engine import host_loop
    nc.configure({})
    # The K1 entry's clocks (its drain has nothing to do yet).
    t, use_memo, drift = _h.combat_k1_session_entry([])
    obj = _object()
    h = handle_of(obj)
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
