"""THE DRAIN is C (native/src/host/combat_drain.h; C runtime phase 2, T20
slice 20-F2 commit C3; Rulings T20-3 F-2, F-8, CPA-82).

native_combat.drain, defer_free, pending_frees, pending_pushes and
unregister_handle are aliases of the C entries (CC-1). The drain follows the
deleted Python statement for statement (CC-5): off the main thread nothing;
the transform store's, the set order's and the proximity retrigger's
off-main records, unconditionally; nothing pending: done; a kernel session
open: done (logged once at a tick boundary, with the four session values);
the TEST-ONLY hook "drain.applied"; the frees, batch by batch (a batch over
THE BOUND logged once as "pending_frees", before it is applied), each entry
its transform slot freed (errors swallowed), its part state forgotten and
its row unregistered (errors swallowed), a raise putting the batch's tail
back in front; then THE OFF-MAIN QUEUE in recorded order, a record's raise
reported once per site (combat_drain.cc queued_push_raised, C since T20
slice 20-Z).

Orders are pinned by THE ONCE TABLE's TEST-ONLY observer (dev_log.h; the
drain logs there directly since T20 slice 20-Z: tests/helpers/once_log.py),
THE LIVE FLAG (row_register.h) or a queued record's own writer, gated on the
drain's C call-site counter (TEST-ONLY test_drain_sites()).
"""
import gc
import sys
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc
from tests.helpers.oracle_k1_glue import _k1_clocks as _glue_clocks
from tests.helpers import driver_hooks, main_thread, once_log
from tests.helpers.live_flag import LIVE

_INDEX_MASK = 0xFFFFFFFF


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    gc.collect()
    nc.drain()
    yield
    _h.test_set_pending_frees_warn(None)
    _h.offmain_queue_clear()
    nc.drain()
    nc.reset()


class _Owner:
    pass


def _row_live(h):
    try:
        _h.combat_dump(h)
    except ValueError:
        return False
    return True


def _dead_object():
    """An ObjectClass dropped as garbage: its row and transform slot are
    recorded by its dealloc (no Python runs there, so no warning either).
    Its handle."""
    from engine.appc.objects import ObjectClass
    from engine.core import ids
    obj = ObjectClass()
    h = handle_of(obj)
    ids.unregister(obj.GetObjID())
    del obj
    gc.collect()
    return h


def _sites():
    return _h.test_drain_sites()


def _spy(monkeypatch, name, fn):
    """THE ONCE TABLE's log_once observed: fn(key, message) first, then the
    real body (the drain calls the C table directly)."""
    assert name == "_log_once", name
    once_log.observe(monkeypatch, fn)


# ── The aliases (CC-1) ──────────────────────────────────────────────────────

def test_the_drain_and_the_frees_are_c_entries():
    assert nc.drain is _h.combat_drain
    assert nc.defer_free is _h.combat_defer_free
    assert nc.pending_frees is _h.combat_pending_frees
    assert nc.pending_pushes is _h.offmain_pending
    assert nc.unregister_handle is _h.combat_unregister_handle
    for fn in (nc.drain, nc.defer_free, nc.pending_frees,
               nc.unregister_handle):
        assert getattr(fn, "__code__", None) is None, fn
    for name in ("_apply_free", "_apply_batch", "_free_entry",
                 "_discard_pending_rows", "_warn_pending_frees",
                 "PENDING_FREES_WARN", "_get_store"):
        assert not hasattr(nc, name), name
    for name in ("combat_take_frees", "combat_requeue_frees"):
        assert not hasattr(_h, name), name


# ── THE BOUND (F-8): a C constant with a TEST-ONLY seam ─────────────────────

def test_the_bound_is_ten_thousand_and_defer_free_warns_past_it(monkeypatch):
    assert _h.PENDING_FREES_WARN == 10_000
    logged = []
    _spy(monkeypatch, "_log_once", lambda key, msg: logged.append((key, msg)))
    for _ in range(10_000):
        nc.defer_free()
    assert logged == []
    nc.defer_free()
    assert logged == [("pending_frees",
                       "10001 mirror frees pending, more than 10000: nothing "
                       "has drained them (no tick ran?)")]


def test_the_seam_moves_the_bound_and_none_restores_it(monkeypatch):
    logged = []
    _spy(monkeypatch, "_log_once", lambda key, msg: logged.append(key))
    _h.test_set_pending_frees_warn(3)
    for _ in range(3):
        nc.defer_free()
    assert logged == []
    nc.defer_free()
    assert logged == ["pending_frees"]
    nc.drain()
    _h.test_set_pending_frees_warn(None)
    del logged[:]
    for _ in range(5):
        nc.defer_free()
    assert logged == []


def test_the_seam_checks_the_thread_first(monkeypatch):
    main_thread.off_main(monkeypatch)
    with pytest.raises(RuntimeError,
                       match="^test_set_pending_frees_warn: off the main"):
        _h.test_set_pending_frees_warn(3)
    main_thread.restore()
    logged = []
    _spy(monkeypatch, "_log_once", lambda key, msg: logged.append(key))
    for _ in range(4):
        nc.defer_free()
    assert logged == []                 # the bound did not move


def test_a_warning_that_raises_an_exception_is_swallowed(monkeypatch):
    """The deleted _warn_pending_frees' `except Exception: pass`."""
    def boom(key, msg):
        raise ValueError("no log")
    once_log.observe(monkeypatch, boom)
    _h.test_set_pending_frees_warn(0)
    nc.defer_free()                     # no raise
    assert len(nc.pending_frees()) == 1


def test_defer_free_takes_a_row_and_a_transform_slot():
    from engine.appc.transform_store import get_store
    store = get_store()
    i, g = _h.transform_alloc()
    live = store.live_count()
    nc.defer_free(None, (i, g))
    nc.unregister_handle(None)
    assert nc.pending_frees() == [(None, (store, (i, g))), (None, None)]
    nc.drain()
    assert store.live_count() == live - 1
    assert nc.pending_frees() == []


# ── The thread, the off-main drains, the early outs (CC-5 1-4) ──────────────

def test_off_the_main_thread_the_drain_runs_nothing_not_even_its_off_main_drains(
        monkeypatch):
    """Step 1 comes first: off the main thread (the seam) the transform
    store's off-main record is not applied, no free, no record; the call is
    counted at its site and returns."""
    i, g = _h.transform_alloc()
    main_thread.off_main(monkeypatch)
    _h.transform_free(i, g)                         # queued off main
    main_thread.restore()
    assert _h.transform_offmain_pending() == 1
    h = _dead_object()
    seen = []
    _h.test_offmain_enqueue(_Owner(), lambda o, a: seen.append(a), 1, "x")
    owner = _Owner()
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 2, "y")
    before = _sites()["binding"]
    main_thread.off_main(monkeypatch)
    assert nc.drain() is None
    main_thread.restore()
    assert _sites()["binding"] == before + 1
    assert _h.transform_offmain_pending() == 1
    assert _row_live(h) and seen == []
    nc.drain()
    assert _h.transform_offmain_pending() == 0
    assert not _row_live(h) and seen == [2]


def test_a_real_other_thread_applies_and_counts_nothing():
    """On a real other thread the drain RETURNS (its own thread check, step
    1): no raise there either -- without the check its step 2's set order
    drain would refuse that thread with a RuntimeError (fix round 1, review
    Y m-1: the raise is captured, not left to the thread's excepthook)."""
    h = _dead_object()
    counts = _h.combat_row_free_counts()
    out = {}

    def run():
        try:
            out["value"] = nc.drain()
        except BaseException as e:  # noqa: BLE001 -- asserted below
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join()
    assert out == {"value": None}, out
    assert _row_live(h)
    after = _h.combat_row_free_counts()
    assert after["applied_main"] == counts["applied_main"]
    assert after["applied_off_main"] == counts["applied_off_main"]
    nc.drain()
    assert not _row_live(h)
    assert _h.combat_row_free_counts()["applied_main"] == \
        counts["applied_main"] + 1


def test_the_off_main_drains_run_before_the_early_out(monkeypatch):
    """Step 2 before step 3: with nothing pending the transform store's
    off-main record is still applied."""
    i, g = _h.transform_alloc()
    main_thread.off_main(monkeypatch)
    _h.transform_free(i, g)
    main_thread.restore()
    assert nc.pending_frees() == [] and nc.pending_pushes() == []
    nc.drain()
    assert _h.transform_offmain_pending() == 0


def test_the_off_main_drains_run_while_a_session_is_open(monkeypatch):
    """Step 2 before step 4: a session open stops the frees, never the
    transform store's records."""
    h = _dead_object()
    i, g = _h.transform_alloc()
    main_thread.off_main(monkeypatch)
    _h.transform_free(i, g)
    main_thread.restore()
    _h.combat_k0_begin([], 0.0, 0.0)
    try:
        nc.drain()
        assert _h.transform_offmain_pending() == 0
        assert _row_live(h)
    finally:
        _h.combat_k0_abandon()
    nc.drain()
    assert not _row_live(h)


def test_a_boundary_drain_an_open_session_stops_logs_the_four_values(
        monkeypatch):
    # Every once-line is seen (the drain logs no other: no pending_frees,
    # no queued-push raise), except the step scan's own `scan_excluded`
    # keys, which are about the world the scan meets, not the drain (T20
    # slice 20-Xa; 20-G5a re-review N-2 widened back from boundary_session
    # only).
    logged = []

    def _record(key, msg):
        if not (isinstance(key, tuple) and key and key[0] == "scan_excluded"):
            logged.append((key, msg))
    _spy(monkeypatch, "_log_once", _record)
    applied = []
    driver_hooks.hook(monkeypatch, "drain.applied", lambda: applied.append(1))
    h = _dead_object()
    t, use_memo, drift = _glue_clocks()
    # K0 1, K1 depth 2, K2 0, K3 1, then K3 0: every value in the wrong
    # place is seen in one of the two lines.
    _h.combat_k1_begin_pump([], 1.0 / 60.0, t, use_memo, drift)
    _h.combat_k1_begin_pump([], 1.0 / 60.0, t, use_memo, drift)
    _h.combat_k0_begin([], 0.0, 0.0)
    nc.step_scan()
    _h.combat_k3_begin(1.0 / 60.0, (0.0, 0.0), False, {"n_active": 0})
    try:
        nc.drain()                          # mid-tick: no line
        assert logged == []
        nc.drain(boundary=True)
        # K3 then closed, K0 still open: K0 and K3 differ in one of the two
        # lines (fix round 1, review X m-1: three booleans cannot all
        # differ in one line).
        _h.combat_k3_abandon()
        nc.drain(boundary=True)
        line = ("a drain at the tick boundary was skipped: a kernel session "
                "is still open (K0 %d, K1 depth 2, K2 0, K3 %d); frees and "
                "queued pushes wait until it closes")
        assert logged == [("boundary_session", line % (1, 1)),
                          ("boundary_session", line % (1, 0))]
        assert _row_live(h) and applied == []
    finally:
        if _h.combat_k3_open():
            _h.combat_k3_abandon()
        nc.clear_step()
        _h.combat_k0_abandon()
        _h.combat_k1_abandon()
        _h.combat_k1_abandon()
    nc.drain(boundary=True)
    assert not _row_live(h) and applied == [1]


def test_the_session_check_reads_the_live_flag(monkeypatch):
    """`available() and (...)`: THE LIVE FLAG (row_register.h; T20 slice
    20-Z), read at the drain (not configured: no session can be open, the
    frees apply). The flag up, the same open session holds the free."""
    h = _dead_object()
    _h.combat_k0_begin([], 0.0, 0.0)
    try:
        nc.drain()
        assert _row_live(h)                 # live: the session holds it
        monkeypatch.setattr(LIVE, "live", False)
        nc.drain()
    finally:
        _h.combat_k0_abandon()
    assert not _row_live(h)


def test_nothing_pending_returns_before_the_session_check(monkeypatch):
    """Nothing pending: the drain returns before its session check (an open
    K0 session would otherwise be seen and, at a boundary, logged)."""
    applied, logged = [], []
    driver_hooks.hook(monkeypatch, "drain.applied", lambda: applied.append(1))
    once_log.observe(monkeypatch, lambda key, msg: logged.append(key))
    _h.combat_k0_begin([], 0.0, 0.0)
    try:
        nc.drain(boundary=True)
    finally:
        _h.combat_k0_abandon()
    assert logged == [] and applied == []


def test_the_applied_hook_runs_past_the_session_check_before_the_frees(
        monkeypatch):
    h = _dead_object()
    seen = []
    driver_hooks.hook(monkeypatch, "drain.applied",
                      lambda: seen.append((_row_live(h),
                                           len(nc.pending_frees()))))
    nc.drain()
    assert seen == [(True, 1)]
    assert not _row_live(h)


# ── The frees (CC-5 5) ──────────────────────────────────────────────────────

def test_a_batch_over_the_bound_is_logged_once_before_it_is_applied(
        monkeypatch):
    """The drain's own warning (no Python ran where the deallocs recorded
    them): the batch's size, before any of it is freed; a batch exactly AT
    the bound is no stall and logs nothing (fix round 1, review Y I-3)."""
    _h.test_set_pending_frees_warn(2)
    at_bound = [_dead_object() for _ in range(2)]
    before = _sites()["binding"]
    seen = []
    hs = []

    def log(key, msg):
        if _sites()["binding"] > before:
            seen.append((key, msg, [_row_live(h) for h in hs]))
    _spy(monkeypatch, "_log_once", log)
    nc.drain()
    assert seen == [] and not any(_row_live(h) for h in at_bound)
    hs.extend(_dead_object() for _ in range(3))
    nc.drain()
    assert seen == [("pending_frees",
                     "3 mirror frees pending, more than 2: nothing has "
                     "drained them (no tick ran?)", [True, True, True])]
    assert not any(_row_live(h) for h in hs)


def test_frees_apply_in_recorded_order_before_the_queue(monkeypatch):
    """Every free of the batch before the first queued record: its writer
    sees each row gone."""
    hs = [_dead_object() for _ in range(2)]
    seen = []
    owner = _Owner()
    _h.test_offmain_enqueue(owner,
                            lambda o, a: seen.append([_row_live(h) for h in hs]),
                            None, "after")
    nc.drain()
    assert seen == [[False, False]]


def test_each_free_forgets_the_part_state_then_unregisters(monkeypatch):
    """The entry's three steps: the part state's names forgotten with the
    row (part_forget, C), the row unregistered, the slot freed."""
    from engine.appc.transform_store import get_store
    store = get_store()
    from engine.appc.objects import ObjectClass
    from engine.core import ids
    obj = ObjectClass()
    h, xform = handle_of(obj), obj._xform
    _h.test_part_state(set_slot_names={h: ("part",)})
    live = store.live_count()
    ids.unregister(obj.GetObjID())
    del obj
    gc.collect()
    nc.drain()
    assert h not in _h.test_part_state()["slot_names"]
    assert not _row_live(h)
    assert store.live_count() == live - 1


def test_a_raising_entry_puts_the_tail_back_in_front_and_propagates(
        monkeypatch):
    """The part state's forget refuses off the main thread: an entry made
    to raise there (the batch's warning, after the take, moves the main
    thread past the drain's own check) is consumed, the batch's later
    entries go back IN FRONT of what was recorded meanwhile, in order, and
    the raise propagates; the queue waits."""
    sets = [App.SetClass_Create() for _ in range(3)]
    hs = [handle_of(s) for s in sets]
    for h in hs:
        nc.defer_free(h)
    _h.test_set_pending_frees_warn(2)
    owner, seen = _Owner(), []
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 1, "q")
    before, moved = _sites()["binding"], []

    def move(key, msg):
        if _sites()["binding"] > before and not moved:
            moved.append(key)
            main_thread.set_ident(threading.get_ident() + 1)
            nc.defer_free()                 # recorded meanwhile: behind
    _spy(monkeypatch, "_log_once", move)
    applied = _h.combat_row_free_counts()["applied_main"]
    try:
        with pytest.raises(RuntimeError,
                           match="^part_forget: off the main thread"):
            nc.drain()
    finally:
        main_thread.restore()
    assert moved == ["pending_frees"]
    assert [e[0] for e in nc.pending_frees()] == [hs[1], hs[2], None]
    assert all(_row_live(h) for h in hs)
    assert seen == [] and len(nc.pending_pushes()) == 1
    # The consumed, raising entry is not counted applied (fix round 1,
    # review Y m-2); the three left are, at the next drain.
    assert _h.combat_row_free_counts()["applied_main"] == applied
    nc.drain()
    assert _h.combat_row_free_counts()["applied_main"] == applied + 3
    assert _row_live(hs[0])                 # consumed, never freed
    assert not _row_live(hs[1]) and not _row_live(hs[2])
    assert nc.pending_frees() == [] and seen == [1]


def test_a_raising_entry_has_freed_its_slot_first(monkeypatch):
    """Per entry the transform slot comes FIRST, then the part forget (fix
    round 1, review Y I-4): an Object entry whose forget raises has already
    had its slot freed -- here off the "main" thread, the free the store's
    door queues there (store_offmain.h), applied by the next drain -- so a
    consumed entry leaks no slot."""
    from engine.appc.transform_store import get_store
    store = get_store()
    hs = [_dead_object() for _ in range(3)]     # rows with transform slots
    held = store.live_count()                   # their slots still live
    _h.test_set_pending_frees_warn(2)
    before, moved = _sites()["binding"], []

    def move(key, msg):
        if _sites()["binding"] > before and not moved:
            moved.append(key)
            main_thread.set_ident(threading.get_ident() + 1)
    _spy(monkeypatch, "_log_once", move)
    try:
        with pytest.raises(RuntimeError,
                           match="^part_forget: off the main thread"):
            nc.drain()
    finally:
        main_thread.restore()
    assert moved == ["pending_frees"]
    # The consumed entry's slot free was made (queued off "main"), before
    # its forget raised; the two left wait in the list.
    assert _h.transform_offmain_pending() == 1
    assert [e[0] for e in nc.pending_frees()] == hs[1:]
    nc.drain()
    assert _h.transform_offmain_pending() == 0
    assert store.live_count() == held - 3


def test_an_unregister_that_raises_is_swallowed_and_the_drain_carries_on():
    """A row freed behind the free's back (combat_unregister raises there):
    swallowed, as the Python's `except Exception: pass`."""
    pSet = App.SetClass_Create()
    h = handle_of(pSet)
    nc.defer_free(h)
    nc.defer_free(h)                    # the second finds it freed
    owner, seen = _Owner(), []
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 1, "q")
    counts = _h.combat_row_free_counts()["applied_main"]
    nc.drain()
    assert not _row_live(h) and seen == [1]
    assert _h.combat_row_free_counts()["applied_main"] == counts + 2


# ── The queue (CC-5 6) ──────────────────────────────────────────────────────

def test_a_record_raise_is_reported_and_the_drain_carries_on(monkeypatch,
                                                               capsys):
    """The report is C (combat_drain.cc queued_push_raised; T20 slice 20-Z):
    one line under (site, label) through THE ONCE TABLE, naming the error,
    then the next record applies."""
    reports = []
    once_log.observe(monkeypatch, lambda key, msg: reports.append((key, msg)))
    owner = _Owner()

    def boom(o, a):
        raise ValueError("boom")
    _h.test_offmain_enqueue(owner, boom, None, "boom")
    _h.test_offmain_enqueue(owner, lambda o, a: reports.append(a), 2, "ok")
    nc.drain()
    (key, msg), after = reports
    assert type(key) is tuple and len(key) == 2 and key[1] == "boom"
    assert msg == ("a queued push (%s, boom) raised at the drain: "
                   "ValueError('boom'); the drain carries on" % (key[0],))
    assert after == 2
    assert key in once_log.keys()
    assert "ValueError: boom" in capsys.readouterr().err


def test_a_record_raise_is_logged_once_per_site(monkeypatch, capsys):
    logged = []
    _spy(monkeypatch, "_log_once", lambda key, msg: logged.append(key))
    owner = _Owner()

    def boom(o, a):
        raise ValueError("boom")
    for _ in range(2):
        _h.test_offmain_enqueue(owner, boom, None, "boom")
        nc.drain()
    site = [k for k in logged if isinstance(k, tuple)]
    assert len(site) == 1 and site[0][1] == "boom"
    assert capsys.readouterr().err.count("ValueError: boom") == 1


def test_a_replay_that_records_a_free_leaves_it_for_the_next_drain():
    pSet = App.SetClass_Create()
    h = handle_of(pSet)
    owner = _Owner()
    _h.test_offmain_enqueue(owner, lambda o, a: nc.defer_free(h), None, "f")
    nc.drain()
    assert [e[0] for e in nc.pending_frees()] == [h] and _row_live(h)
    nc.drain()
    assert not _row_live(h)


def test_a_replay_that_records_a_record_leaves_it_for_the_next_drain():
    owner, seen = _Owner(), []

    def again(o, a):
        seen.append(a)
        _h.test_offmain_enqueue(o, lambda o2, a2: seen.append(a2), a + 1, "n")
    _h.test_offmain_enqueue(owner, again, 1, "first")
    nc.drain()
    assert seen == [1] and nc.pending_pushes() == [(owner, "n")]
    nc.drain()
    assert seen == [1, 2] and nc.pending_pushes() == []


def test_a_replay_that_re_enters_the_drain_applies_a_free_recorded_before_it():
    """A nested drain (a replay calls drain): it applies what is pending
    then -- a free the replay itself recorded -- and the outer one carries
    on. (The nested drain re-runs the running record, which has not left:
    offmain_queue.h; the replay re-enters once.)"""
    pSet = App.SetClass_Create()
    h = handle_of(pSet)
    owner, seen = _Owner(), []

    def nested(o, a):
        if seen:
            seen.append("again")
            return
        seen.append("outer")
        nc.defer_free(h)
        nc.drain()
        seen.append(_row_live(h))
    _h.test_offmain_enqueue(owner, nested, None, "nested")
    nc.drain()
    assert seen == ["outer", "again", False] and nc.pending_frees() == []
    assert nc.pending_pushes() == []


# ── The call sites (TEST-ONLY test_drain_sites) ─────────────────────────────

def test_each_driver_drains_at_its_own_site():
    dt = 1.0 / 60.0
    nc.defer_free()                         # the K1 entry drains when due
    s0 = _sites()
    nc._k1_entry([])
    s1 = _sites()
    assert s1["k1_entry"] == s0["k1_entry"] + 1
    assert nc.k2_phasers([], dt, None) is True
    s2 = _sites()
    assert s2["k2"] == s1["k2"] + 1
    nc.k0_weapons([], dt)
    s3 = _sites()
    assert s3["k0"] == s2["k0"] + 1
    assert nc.run_k3(dt, [], None) == []
    s4 = _sites()
    assert s4["k3"] == s3["k3"] + 1
    nc.drain()
    assert _sites()["binding"] == s4["binding"] + 1
    assert {k for k in s4} == {"binding", "k1_entry", "k2", "k0", "k3"}


def test_the_k1_entry_drains_only_when_due():
    nc.drain()
    s0 = _sites()["k1_entry"]
    nc._k1_entry([])
    assert _sites()["k1_entry"] == s0
    _h.test_offmain_enqueue(_Owner(), lambda o, a: None, None, "due")
    nc._k1_entry([])
    assert _sites()["k1_entry"] == s0 + 1


# ── CPA-66: the reads copy first, called bare ───────────────────────────────

def _collect_meanwhile(read, meanwhile):
    ran = []

    def cb(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            meanwhile()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(cb)
        gc.set_threshold(1)
        gc.enable()
        got = read()
    finally:
        gc.disable()
        if cb in gc.callbacks:
            gc.callbacks.remove(cb)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == ["start"]
    return got


_PY311 = pytest.mark.skipif(sys.version_info >= (3, 12),
                            reason="3.12+ runs a collection at the eval "
                                   "breaker, never inside an allocation")


@_PY311
def test_a_pending_frees_read_is_the_record_before_any_python_runs():
    from engine.appc.transform_store import get_store
    i, g = _h.transform_alloc()
    for k in range(50):
        nc.defer_free(k + 1)
    nc.defer_free(None, (i, g))
    was = nc.pending_frees()
    got = _collect_meanwhile(_h.combat_pending_frees,
                             lambda: nc.defer_free(999))
    assert got == was
    assert got[-1] == (None, (get_store(), (i, g)))
    assert nc.pending_frees()[-1] == (999, None)
    _h.combat_discard_pending_rows()


@_PY311
def test_a_pending_pushes_read_is_the_record_before_any_python_runs():
    owners = [_Owner() for _ in range(50)]
    for k, o in enumerate(owners):
        _h.test_offmain_enqueue(o, lambda o2, a: None, None, "r%d" % k)
    was = nc.pending_pushes()
    extra = _Owner()
    got = _collect_meanwhile(
        _h.offmain_pending,
        lambda: _h.test_offmain_enqueue(extra, lambda o, a: None, None, "x"))
    assert got == was
    assert nc.pending_pushes()[-1] == (extra, "x")


@_PY311
def test_a_drain_sites_read_is_the_record_before_any_python_runs():
    was = _sites()
    got = _collect_meanwhile(_h.test_drain_sites, nc.drain)
    assert got == was
    assert _sites()["binding"] == was["binding"] + 1


# ── forget_rows' discard ────────────────────────────────────────────────────

def test_the_discard_clears_the_queue_and_frees_only_the_slots():
    from engine.appc.transform_store import get_store
    store = get_store()
    h = _dead_object()
    owner, seen = _Owner(), []
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 1, "q")
    live = store.live_count()
    applied = _h.combat_row_free_counts()["applied_main"]
    _h.combat_discard_pending_rows()
    assert nc.pending_frees() == [] and nc.pending_pushes() == []
    assert seen == [] and _row_live(h)
    assert store.live_count() == live - 1
    assert _h.combat_row_free_counts()["applied_main"] == applied
    _h.combat_unregister(h)


def test_the_discard_checks_the_thread_first(monkeypatch):
    nc.defer_free()
    _h.test_offmain_enqueue(_Owner(), lambda o, a: None, None, "q")
    main_thread.off_main(monkeypatch)
    with pytest.raises(RuntimeError,
                       match="^combat_discard_pending_rows: off the main"):
        _h.combat_discard_pending_rows()
    main_thread.restore()
    assert len(nc.pending_frees()) == 1 and len(nc.pending_pushes()) == 1
