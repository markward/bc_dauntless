"""When a mirror row is freed, by kind (Stage 7e Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7e-row-tokens-design.md
§2.3, §5).

Pinned BEFORE Stage 7e replaces each row's ``weakref.finalize`` with a
native token, so the replacement must free on exactly the same events:

- a row lives exactly as long as its object (SDK-visible: C++-owned fields
  live only in the row); its free is RECORDED when the object dies and
  APPLIED at the next drain (main thread, no kernel session open);
- an object that dies by refcount records at once, one in a cycle at the
  collection that finds it, one frozen by gc_freeze only after the thaw;
- the death and the collection may happen on any thread: the record is
  made there, the free is applied only at the main thread's drain;
- forget_rows() (the test wipe before a combat_clear) leaves an object
  row-less: its later death frees no row of the rebuilt mirror (its
  transform slot is still freed); an AI node's or condition's record is
  not the mirror's (C runtime phase 2 Task 17) and outlives the wipe;
- a constructor whose registration raises leaks no row and no slot.

Kinds: Object (the row and its transform slot together), Subsystem,
AiNode, Condition. The other kinds (Property, Set, Ammo) take the
Subsystem path (``register`` makes their row token, Stage 7e).
"""
from _dauntless_host import NativeBase, handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import gc
import sys
import threading

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import row_read  # noqa: E402

KINDS = ("Object", "Subsystem", "AiNode", "Condition")
# The kinds the mirror's wipe and the Python register() path still own;
# an AI node or condition is its own record, made by its C __init__.
MIRROR_KINDS = ("Object", "Subsystem")


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    gc.collect()
    nc.drain()
    yield
    nc.reset()


@pytest.fixture
def no_auto_gc():
    """Only the test's own collections run, so a free that is recorded
    without one was a refcount free. Restores the state found."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()


def _make(kind):
    if kind == "Object":
        from engine.appc.objects import ObjectClass
        return ObjectClass()
    if kind == "Subsystem":
        from engine.appc.subsystems import SensorSubsystem
        return SensorSubsystem("Freed")
    if kind == "AiNode":
        from engine.appc.ai import PlainAI
        return PlainAI()
    from engine.appc.ai import TGCondition
    return TGCondition()


def _forget_id(obj):
    """Drop the id registry's entry (strong for ObjectClass and a subsystem,
    weak for a condition; an AI node has no id), so the caller's reference
    is the last one."""
    from engine.core import ids
    get = getattr(obj, "GetObjID", None)
    if get is not None:
        ids.unregister(get())


def _row(obj):
    """(row handle, transform slot or None)."""
    return handle_of(obj), obj.__dict__.get("_xform")


def _store():
    from engine.appc.transform_store import get_store
    return get_store()


def _slot_live(xform):
    from engine.appc.transform_store import StaleHandleError
    try:
        _store().get_position(*xform)
    except StaleHandleError:
        return False
    return True


def _pending(h):
    return h in [e[0] for e in _h.combat_pending_frees()]


def _assert_recorded_not_applied(h, xform):
    assert _pending(h)
    assert row_read.live(h)
    if xform is not None:
        assert _slot_live(xform)


def _assert_freed(h, xform):
    assert not row_read.live(h)
    assert not _pending(h)
    if xform is not None:
        assert not _slot_live(xform)


def _applied():
    """THE DRAIN's applied frees so far, by the thread that applied them
    (combat_row_free_counts: "applied_main", "applied_off_main"). The drain
    and its frees are C since T20 slice 20-F2 (combat_drain.h): no Python
    binding call of theirs is left for a spy on native_combat._h to see."""
    c = _h.combat_row_free_counts()
    return c["applied_main"], c["applied_off_main"]


def _in_thread(fn):
    t = threading.Thread(target=fn)
    t.start()
    t.join()


# ── Refcount death, cycle death ─────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_a_refcount_death_records_at_once_and_frees_at_the_drain(
        kind, no_auto_gc):
    obj = _make(kind)
    h, xform = _row(obj)
    _forget_id(obj)
    assert not _pending(h)
    del obj                                 # no collection runs
    _assert_recorded_not_applied(h, xform)
    nc.drain()
    _assert_freed(h, xform)


@pytest.mark.parametrize("kind", KINDS)
def test_a_cycle_death_records_at_the_collection(kind, no_auto_gc):
    obj = _make(kind)
    obj._free_events_cycle = obj
    h, xform = _row(obj)
    _forget_id(obj)
    del obj
    assert not _pending(h)                  # cyclic: no refcount death
    nc.drain()
    assert row_read.live(h)
    gc.collect()
    _assert_recorded_not_applied(h, xform)
    nc.drain()
    _assert_freed(h, xform)


def test_a_live_object_keeps_its_row():
    """Dropping the id registry's entry alone frees nothing: the row lives
    while anything holds the object."""
    obj = _make("Object")
    h, xform = _row(obj)
    _forget_id(obj)
    gc.collect()
    nc.drain()
    assert row_read.live(h) and _slot_live(xform)
    assert not _pending(h)


# ── Frozen by gc_freeze: a held cycle frees only after the thaw ─────────────

@pytest.fixture
def frozen():
    """gc_freeze's load freeze, then the suite's state back: thawed,
    disarmed, unfrozen (the suite never runs frozen)."""
    from engine.core import gc_freeze
    gc_freeze.arm()
    try:
        gc_freeze.request()
        assert gc_freeze.service() is False
        yield gc_freeze
    finally:
        gc_freeze.thaw()
        gc_freeze.disarm()
        gc.unfreeze()


def _freeze(gc_freeze):
    assert gc_freeze.service() is True
    assert gc.get_freeze_count() > 0


@pytest.mark.parametrize("kind", KINDS)
def test_a_frozen_cycle_frees_only_after_the_thaw(kind, frozen, no_auto_gc):
    obj = _make(kind)
    obj._free_events_cycle = obj
    h, xform = _row(obj)
    _forget_id(obj)
    _freeze(frozen)
    del obj
    gc.collect()
    nc.drain()
    assert row_read.live(h) and not _pending(h)
    frozen.thaw()
    nc.drain()
    assert row_read.live(h)                      # the thaw alone collects nothing
    gc.collect()
    _assert_recorded_not_applied(h, xform)
    nc.drain()
    _assert_freed(h, xform)


@pytest.mark.parametrize("kind", KINDS)
def test_a_frozen_object_still_frees_by_refcount(kind, frozen, no_auto_gc):
    obj = _make(kind)
    h, xform = _row(obj)
    _forget_id(obj)
    _freeze(frozen)
    del obj
    _assert_recorded_not_applied(h, xform)
    nc.drain()
    _assert_freed(h, xform)


# ── Another thread: recorded there, applied at the main thread's drain ─────

@pytest.mark.parametrize("kind", KINDS)
def test_a_collection_on_another_thread_records_and_the_main_drain_frees(
        kind, no_auto_gc):
    obj = _make(kind)
    obj._free_events_cycle = obj
    h, xform = _row(obj)
    _forget_id(obj)
    del obj
    main, off = _applied()
    _in_thread(gc.collect)
    _assert_recorded_not_applied(h, xform)
    _in_thread(nc.drain)                    # a drain off the main thread
    _assert_recorded_not_applied(h, xform)
    assert _applied() == (main, off)
    nc.drain()
    _assert_freed(h, xform)
    assert _applied() == (main + 1, off)    # one free, the main thread's


@pytest.mark.parametrize("kind", KINDS)
def test_a_refcount_death_on_another_thread_records_there(kind, no_auto_gc):
    held = [_make(kind)]
    h, xform = _row(held[0])
    _forget_id(held[0])
    main, off = _applied()
    _in_thread(held.clear)                  # the last reference goes there
    _assert_recorded_not_applied(h, xform)
    assert _applied() == (main, off)
    nc.drain()
    _assert_freed(h, xform)
    assert _applied() == (main + 1, off)    # one free, the main thread's


def test_an_allocation_triggered_collection_on_another_thread_records(
        no_auto_gc):
    """The collector runs inside whatever allocation crosses the threshold;
    here, one on a worker thread."""
    obj = _make("Object")
    obj._free_events_cycle = obj
    h, xform = _row(obj)
    _forget_id(obj)
    del obj
    old = gc.get_threshold()

    def allocate():
        gc.set_threshold(1, 1, 1)
        gc.enable()
        try:
            for _ in range(2000):
                [[]]
                if _pending(h):
                    return
        finally:
            gc.disable()
            gc.set_threshold(*old)
    _in_thread(allocate)
    _assert_recorded_not_applied(h, xform)
    nc.drain()
    _assert_freed(h, xform)


# ── forget_rows: a row-less object frees nothing of the rebuilt mirror ───────

@pytest.mark.parametrize("kind", MIRROR_KINDS)
def test_after_forget_rows_a_death_frees_no_row_of_the_rebuilt_mirror(kind):
    old = _make(kind)
    old_h, xform = _row(old)
    _forget_id(old)
    nc.forget_rows()                        # the conftest order
    _h.combat_clear()
    assert handle_of(old) is None
    nc.configure({})
    later = [_make(kind) for _ in range(4)]     # reuse the cleared indices
    handles = [_row(o)[0] for o in later]
    assert any(h & 0xFFFFFFFF == old_h & 0xFFFFFFFF for h in handles)
    # (Every later handle still live is the pin: an unregister of one
    # would free it. The spy on native_combat._h that also logged the
    # drain's unregisters sees none since T20 slice 20-F2: THE DRAIN is C.)
    del old
    gc.collect()
    nc.drain()
    assert all(row_read.live(h) for h in handles)
    if xform is not None:
        assert not _slot_live(xform)        # the store was not cleared


@pytest.mark.parametrize("kind", ("AiNode", "Condition"))
def test_a_record_outlives_the_wipe_and_frees_at_its_death(kind):
    """Task 17: forget_rows() + combat_clear() leave an AI node's or
    condition's record (its C __init__ made it; the mirror never owned
    it); its death then frees exactly that record at the drain."""
    obj = _make(kind)
    h = handle_of(obj)
    _forget_id(obj)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    assert handle_of(obj) == h and row_read.live(h)
    del obj
    gc.collect()
    nc.drain()
    _assert_freed(h, None)


# ── A registration that raises: no leaked row, no leaked slot ───────────────

def test_a_registration_refused_before_the_row_leaks_no_slot(monkeypatch):
    """A registration refused before any row is made (here: off the main
    thread, Stage 3e §2.5) leaks no transform slot. (Until T20 slice 20-G1
    the refusal used was a class hiding a mirrored field behind a property;
    that check went with the descriptors, decision G1-5.)"""
    from engine.appc.nebula import MetaNebula
    from engine.appc.objects import ObjectClass
    store = _store()
    # An Object row made and freed: its index is the next one the mirror
    # hands out, so a row the refused registration took would be seen.
    probe = ObjectClass()
    index = handle_of(probe) & 0xFFFFFFFF
    _forget_id(probe)
    del probe
    gc.collect()
    nc.drain()
    before = store.live_count()
    # Registration (C) sees another thread: THE main-thread test is
    # told no thread is the main one for exactly the constructor's
    # register call. The C init before it runs as on the main thread,
    # so the object gets as far as its transform slot. Simulated: a real
    # off-main construction refuses earlier, before the slot.
    from tests.helpers import main_thread
    real = nc.register

    def register(obj, kind):
        main_thread.set_ident(-1)
        try:
            return real(obj, kind)
        finally:
            main_thread.restore()
    monkeypatch.setattr(nc, "register", register)
    with pytest.raises(RuntimeError,
                       match=r"native_combat\.register\(MetaNebula, 'Object'\) "
                             r"off the main thread"):
        MetaNebula()
    monkeypatch.undo()
    # No row was made: the next Object row still gets the probe's
    # index, before any drain could hand a taken one back.
    after = ObjectClass()
    assert handle_of(after) & 0xFFFFFFFF == index
    _forget_id(after)
    h_after = handle_of(after)
    del after
    gc.collect()
    # Exactly one ROW free is pending, h_after's (the refused registration
    # recorded only its transform slot), and the drain applies exactly the
    # pending entries, on the main thread (THE DRAIN is C since T20 slice
    # 20-F2: a spy on native_combat._h logged the one unregister before;
    # fix round 1, review Y m-5).
    pending = _h.combat_pending_frees()
    assert [e[0] for e in pending if e[0] is not None] == [h_after]
    main, off = _applied()
    nc.drain()
    assert _applied() == (main + len(pending), off)
    assert not row_read.live(h_after)
    assert store.live_count() == before


def _raising_push(made):
    """THE PUSH is C (row_register.h; T20 slice 20-Z): its TEST-ONLY
    observer records the row, then its fault point "register.push" raises
    (the deleted native_combat._push_all was patched to raise here)."""
    def push_all(obj, h):
        made.append((h, obj.__dict__.get("_xform")))
    _h.register_set_push_observer(push_all)
    _h.cxx_set_fault("register.push", "push refused")


@pytest.mark.parametrize("kind", MIRROR_KINDS)
def test_a_registration_raising_after_the_row_frees_it(kind, monkeypatch):
    """The row is made, then its first push raises: the half-built object
    is dropped, and its row (and an Object's slot) with it. (An AI node or
    condition makes no push: its C __init__ fills its record, Task 17;
    test_a_c_init_raising_after_the_record_frees_it is its case.)"""
    store = _store()
    gc.collect()
    nc.drain()
    before = store.live_count()
    made = []
    _raising_push(made)
    try:
        _make(kind)
    except RuntimeError:
        pass
    else:
        pytest.fail("the push did not raise")
    finally:
        _h.register_set_push_observer(None)
        _h.cxx_set_fault(None)
    monkeypatch.undo()
    assert len(made) == 1
    h, xform = made[0]
    half = nc.row_object(h)
    if half is not None:                    # a TGObject: the id registry
        _forget_id(half)                    # held it
    del half
    gc.collect()
    nc.drain()
    _assert_freed(h, xform)
    assert store.live_count() == before
    assert sys.exc_info() == (None, None, None)


def test_a_c_init_raising_after_the_record_frees_it():
    """Task 17 (was Stage 9+10 Task A3's row init): the C __init__ makes
    the record, then the ship ref names a freed Object row and raises (the
    binding's ValueError): the half-built node is dropped, and its record
    with it."""
    from engine.appc.ai import PlainAI
    from engine.appc.objects import ObjectClass
    gone = ObjectClass()
    dead = handle_of(gone)
    _forget_id(gone)
    del gone
    gc.collect()
    nc.drain()
    assert not row_read.live(dead)

    class Stale(NativeBase):
        pass
    ship = Stale()
    native_set_handle(ship, dead)
    node = PlainAI.__new__(PlainAI)
    with pytest.raises(ValueError, match="stale"):
        node.__init__(ship)
    h = handle_of(node)
    assert h is not None and row_read.live(h)    # made before the raise
    del node
    gc.collect()
    nc.drain()
    _assert_freed(h, None)