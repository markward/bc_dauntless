"""The SDK collision doors are C, and their off-main records TYPED (T20 slice
20-J, Ruling CPA-83; native/src/host/collision_doors.h, offmain_queue.h).

SetCollisionsOn and EnableCollisionsWith (DamageableObject's, collision_
state's set_collisions_on / set_collision_with) write the collision store
through C writers with C supersede counts. Off the main thread each QUEUES
FIRST a typed record of THE OFF-MAIN QUEUE ("SetCollisionsOn" /
"EnableCollisionsWith"), held weakly, applied by the main thread's drain
through the C writer, before it leaves the queue, in recorded order across
kinds. The deleted Python (collision_state's `_MAIN_WRITES` replays,
native_combat._main_or_queue / _run_queued) is the specification; the
supersede tests of tests/unit/test_collision_inputs_native.py stay its
contract.

THE APPLY OBSERVER (TEST ONLY, offmain_set_apply_observer(fn)): fn(label,
owner, landed) after each record the drain applied, landed False for one
its applier dropped as superseded; the stress and deferred-free tests watch
the typed records through it (no Python runs at their apply).
"""
from __future__ import annotations

import gc
import threading
import time

import pytest

import App
import _dauntless_host as _h

from engine.appc import collision_state, debris_chunk
from engine.appc import native_combat as nc
from tests.helpers import collision_diff as cd
from tests.helpers import main_thread

TIMER = 12
_KEEP = []


@pytest.fixture(autouse=True)
def _clean():
    App.g_kSetManager._sets.clear()
    debris_chunk.clear(False)
    nc.reset()
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    yield
    _h.offmain_set_apply_observer(None)
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    _h.combat_compute_take(TIMER)
    _h.offmain_queue_clear()
    App.g_kSetManager._sets.clear()
    nc.reset()
    del _KEEP[:]


def _pair():
    s = cd._v_set("Doors")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (30.0, 0.0, 0.0))
    _KEEP.extend([s, a, b])
    return a, b


def _state(obj):
    return _h.combat_coll_get(*collision_state.key_of(obj))


def _observe():
    seen = []
    _h.offmain_set_apply_observer(lambda label, owner, landed: seen.append(
        (label, owner)) if landed else seen.append(("DROPPED", label, owner)))
    return seen


def _offmain(monkeypatch, fn):
    """`fn()` as if on another thread (the doors queue for the drain)."""
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        return fn()


# ── The doors are C ──────────────────────────────────────────────────────────

def test_the_python_writers_are_the_c_doors():
    assert collision_state.set_collisions_on is _h.coll_set_collisions_on
    assert collision_state.set_collision_with is _h.coll_set_collision_with
    for name in ("_MAIN_WRITES", "_main_writes", "_count_main_write",
                 "_set_on", "_set_on_at_drain", "_write_on", "_set_with",
                 "_set_with_at_drain", "_write_with"):
        assert not hasattr(collision_state, name), name
    for name in ("_main_or_queue", "_run_queued"):
        assert not hasattr(nc, name), name


# ── Off the main thread: a typed record, queued first ───────────────────────

def test_an_off_main_set_on_is_a_typed_record_applied_at_the_drain(
        monkeypatch):
    a, _b = _pair()
    seen = _observe()
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    assert _h.offmain_pending() == [(a, "SetCollisionsOn")]
    assert _state(a)[4] is True                     # nothing written there
    assert seen == []
    nc.drain()
    assert _state(a)[4] is False
    assert seen == [("SetCollisionsOn", a)]
    assert _h.offmain_pending() == []


def test_an_off_main_pair_mask_is_a_typed_record_applied_at_the_drain(
        monkeypatch):
    a, b = _pair()
    seen = _observe()
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    assert _h.offmain_pending() == [(a, "EnableCollisionsWith")]
    assert _state(a)[5] == ()
    nc.drain()
    assert _state(a)[5] == (b.GetObjID(),)
    assert seen == [("EnableCollisionsWith", a)]


def test_the_door_checks_the_thread_before_configure(monkeypatch):
    """Off the main thread the door queues FIRST: before configure, as
    after (no read of the mirror is needed to record it). Both doors."""
    a, b = _pair()
    nc._unconfigure()
    _offmain(monkeypatch, lambda: collision_state.set_collisions_on(a, 0))
    _offmain(monkeypatch, lambda: collision_state.set_collision_with(
        a, b.GetObjID(), 0))
    assert _h.offmain_pending() == [(a, "SetCollisionsOn"),
                                   (a, "EnableCollisionsWith")]


def test_the_peer_id_is_converted_at_the_call_on_any_thread(monkeypatch):
    """EnableCollisionsWith converts the peer to an int BEFORE its thread
    test (collision_doors.h: the record's supersede count is keyed by it):
    a non-int raises at the call, off the main thread too, and nothing is
    queued; an __index__ runs on the calling thread."""
    a, _b = _pair()
    ran = []

    class _Index:
        def __index__(self):
            ran.append(threading.get_ident())
            return 7
    for peer in ("x", 1.5):
        with pytest.raises(TypeError):
            _offmain(monkeypatch,
                     lambda: collision_state.set_collision_with(a, peer, 0))
    with pytest.raises(OverflowError):
        _offmain(monkeypatch,
                 lambda: collision_state.set_collision_with(a, 1 << 80, 0))
    assert _h.offmain_pending() == []
    _offmain(monkeypatch,
             lambda: collision_state.set_collision_with(a, _Index(), 0))
    assert ran == [threading.get_ident()]
    assert _h.offmain_pending() == [(a, "EnableCollisionsWith")]
    nc.drain()
    assert _state(a)[5] == (7,)


def test_an_object_no_weak_reference_can_hold_is_refused_off_main(
        monkeypatch):
    with pytest.raises(TypeError):
        _offmain(monkeypatch,
                 lambda: collision_state.set_collisions_on(object(), 0))
    assert _h.offmain_pending() == []


def test_a_none_object_is_never_queued_it_is_refused(monkeypatch):
    keyless = collision_state.refusals()["keyless"]
    _offmain(monkeypatch,
             lambda: collision_state.set_collisions_on(None, 0))
    assert _h.offmain_pending() == []
    assert collision_state.refusals()["keyless"] == keyless + 1


@pytest.mark.parametrize("off_main", [True, False])
def test_a_none_object_pair_mask_is_never_queued_it_is_refused(
        monkeypatch, off_main):
    keyless = collision_state.refusals()["keyless"]

    def call():
        collision_state.set_collision_with(None, 7, 0)
    if off_main:
        _offmain(monkeypatch, call)
    else:
        call()
    assert _h.offmain_pending() == []
    assert collision_state.refusals()["keyless"] == keyless + 1


def test_the_record_holds_its_owner_weakly(monkeypatch):
    from engine.appc.objects import ObjectClass
    from engine.core import ids
    seen = _observe()
    obj = ObjectClass()
    k = collision_state.key_of(obj)
    _offmain(monkeypatch, lambda: collision_state.set_collisions_on(obj, 0))
    ids.unregister(obj.GetObjID())
    del obj
    gc.collect()
    assert _h.offmain_pending() == [(None, "SetCollisionsOn")]
    nc.drain()
    assert seen == []                                # never applied
    assert _h.offmain_pending() == []
    assert _h.combat_coll_get(*k)[4] is True


def test_a_record_is_applied_before_it_leaves_the_queue(monkeypatch):
    a, b = _pair()
    sizes = []
    _h.offmain_set_apply_observer(
        lambda label, owner, landed: sizes.append(
            (label, _h.offmain_queue_size())))
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    nc.drain()
    assert sizes == [("SetCollisionsOn", 2), ("EnableCollisionsWith", 1)]


def test_records_apply_in_recorded_order_across_kinds(monkeypatch):
    a, b = _pair()
    order = []
    _h.offmain_set_apply_observer(
        lambda label, owner, landed: order.append(label))

    def call(owner, arg):
        order.append(arg)
    _offmain(monkeypatch, lambda: _h.offmain_defer_call(a, call, "c1",
                                                          "call"))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    _offmain(monkeypatch, lambda: _h.offmain_defer_call(a, call, "c2",
                                                          "call"))
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    nc.drain()
    assert order == ["c1", "call", "EnableCollisionsWith", "c2", "call",
                     "SetCollisionsOn"]


def test_two_queued_writes_land_in_call_order(monkeypatch):
    """A queued write that lands does not count: the second, queued before
    the first landed, is not superseded by it."""
    a, b = _pair()
    # Each key: an off value, then the default back. Were a landed queued
    # write counted, the second would be dropped and the off value stay.
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(1))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 1))
    nc.drain()
    st = _state(a)
    assert st[4] is True and st[5] == ()
    # And the other way round (the last value is the off one).
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(1))
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 1))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    nc.drain()
    st = _state(a)
    assert st[4] is False and st[5] == (b.GetObjID(),)


def test_a_main_write_supersedes_only_its_own_key(monkeypatch):
    """The flag's count and each pair's count are separate keys."""
    a, b = _pair()
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    a.EnableCollisionsWith(b, 1)          # supersedes the pair only
    nc.drain()
    st = _state(a)
    assert st[4] is False and st[5] == ()


def test_a_superseded_record_is_observed_as_not_landed(monkeypatch):
    """The apply observer sees a record its applier dropped (a later main
    write superseded it) with landed False, and nothing written."""
    a, b = _pair()
    seen = _observe()
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    a.SetCollisionsOn(1)
    a.EnableCollisionsWith(b, 1)
    nc.drain()
    assert seen == [("DROPPED", "SetCollisionsOn", a),
                    ("DROPPED", "EnableCollisionsWith", a)]
    st = _state(a)
    assert st[4] is True and st[5] == ()


def test_the_pair_mask_after_the_main_write_still_lands(monkeypatch):
    """The pair twin of test_collision_inputs_native::
    test_an_offmain_set_on_after_the_main_write_still_lands: the record
    queued AFTER a main write to the same pair carries that count and
    lands; one queued BEFORE a later main write is dropped. The state is
    observed, not the observer."""
    a, b = _pair()
    a.EnableCollisionsWith(b, 1)                  # the pair's count is 1
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    nc.drain()
    assert _state(a)[5] == (b.GetObjID(),)        # landed
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 1))
    a.EnableCollisionsWith(b, 0)                  # supersedes it
    nc.drain()
    assert _state(a)[5] == (b.GetObjID(),)        # dropped


class _Raising:
    def __bool__(self):
        raise ValueError("no truth")


@pytest.mark.parametrize("door", ["on", "with"])
def test_a_raising_value_counts_nothing(monkeypatch, door):
    """Every value is parsed before the first write (the supersede count
    included): a main-thread call whose value raises counts and writes
    nothing, so a write queued before it still lands."""
    a, b = _pair()
    if door == "on":
        _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
        with pytest.raises(ValueError):
            collision_state.set_collisions_on(a, _Raising())
        nc.drain()
        assert _state(a)[4] is False
    else:
        _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
        with pytest.raises(ValueError):
            collision_state.set_collision_with(a, b.GetObjID(), _Raising())
        nc.drain()
        assert _state(a)[5] == (b.GetObjID(),)


@pytest.mark.parametrize("door", ["on", "with"])
def test_a_chunk_released_by_the_parse_is_refused_not_written(door):
    """The key is read again after the value's parse: a chunk the parse
    released is refused (keyless), and its old key is not written."""
    from tests.helpers.chunk_parent import chunk_parent
    from tests.helpers.viewed_set import release_viewed_set
    parent = chunk_parent()
    try:
        c = debris_chunk.spawn(5, parent, 200, (1.0, 0.0, 0.0), 0.5,
                               parent_mass=120.0,
                               parent_occupied_cells=1000)
        k = collision_state.key_of(c)
        keyless = collision_state.refusals()["keyless"]

        class _Releases:
            def __bool__(self):
                debris_chunk.clear(False)
                return False
        if door == "on":
            collision_state.set_collisions_on(c, _Releases())
        else:
            collision_state.set_collision_with(c, 4242, _Releases())
        assert collision_state.key_of(c) is None
        assert collision_state.refusals()["keyless"] == keyless + 1
        # The release forgot the chunk's state; the refused write made none.
        assert _h.combat_coll_get(*k) == (False, 0.0, 0.0, 0.0, True, ())
    finally:
        debris_chunk.clear(False)
        release_viewed_set()


def test_a_raising_apply_is_reported_with_its_typed_site(monkeypatch):
    a, _b = _pair()
    from tests.helpers import once_log
    reported = []
    # The drain's report is C (combat_drain.cc queued_push_raised; T20 slice
    # 20-Z): its one line is keyed (site, label) in THE ONCE TABLE.
    once_log.observe(monkeypatch, lambda key, msg: reported.append(
        key + (msg.split(": ")[1].split("(")[0],)))

    class _Bad:
        def __bool__(self):
            raise ValueError("no truth")
    _offmain(monkeypatch,
             lambda: collision_state.set_collisions_on(a, _Bad()))
    nc.drain()
    assert reported == [("offmain_queue.coll_on", "SetCollisionsOn",
                         "ValueError")]
    assert _state(a)[4] is True
    assert _h.offmain_pending() == []


# ── On the main thread ───────────────────────────────────────────────────────

def test_a_keyless_object_is_refused_on_the_main_thread():
    class _Keyless:
        pass
    before = collision_state.refusals()["keyless"]
    collision_state.set_collisions_on(_Keyless(), 0)
    collision_state.set_collision_with(_Keyless(), 7, 0)
    assert collision_state.refusals()["keyless"] == before + 2


def test_the_door_refuses_during_a_released_compute_and_writes_nothing(
        monkeypatch):
    """THE COMPUTE TRIPWIRE: a thread named main calls the door while a
    released compute is held: RuntimeError, nothing written -- and nothing
    counted (the tripwire precedes the count): a write queued before still
    lands at the drain."""
    a, b = _pair()
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        main_thread.set_ident(threading.get_ident())
        try:
            for name, call in (
                    ("SetCollisionsOn", lambda: a.SetCollisionsOn(0)),
                    ("EnableCollisionsWith",
                     lambda: a.EnableCollisionsWith(b, 0))):
                try:
                    call()
                    out[name] = None
                except RuntimeError as e:
                    out[name] = str(e)
        finally:
            main_thread.set_ident(None)
        _h.combat_gil_probe_step()

    _h.combat_coll_roster()
    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        _h.combat_coll_begin(1.0 / 60.0, True, False, nc.REF_NONE)
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_coll_end()
    assert out.get("depth", 0) >= 1, out
    for door in ("SetCollisionsOn", "EnableCollisionsWith"):
        msg = out.get(door) or ""
        assert door in msg and "released compute" in msg, (door, out)
    st = _state(a)
    assert st[4] is True and st[5] == ()
    # Nothing counted either: the writes queued before still land.
    nc.drain()
    st = _state(a)
    assert st[4] is False and st[5] == (b.GetObjID(),)


# ── The apply observer's door ────────────────────────────────────────────────

def test_the_observer_door_refuses_off_the_main_thread_first(monkeypatch):
    def armed(label, owner, landed):
        return None
    _h.offmain_set_apply_observer(armed)
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match="^offmain_set_apply_observer: "
                                               "off the main thread"):
            _h.offmain_set_apply_observer(None)
    assert _h.offmain_set_apply_observer(None) is armed


def test_the_observer_door_checks_the_thread_before_configure(monkeypatch):
    """Armed first (a write the refused call would replace must show)."""
    def armed(label, owner, landed):
        return None
    _h.offmain_set_apply_observer(armed)
    nc._unconfigure()
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match="^offmain_set_apply_observer: "
                                               "off the main thread"):
            _h.offmain_set_apply_observer(None)
    assert _h.offmain_set_apply_observer(None) is armed


def test_the_keyless_refusal_is_c_and_says_its_line_once(monkeypatch):
    """THE KEYLESS REFUSAL is C (collision_doors.h; T20 slice 20-Z2 B2: the
    deleted collision_state._refuse, no longer called by name from the C
    doors): counted (refusals()["keyless"] reads the C count), said once
    under ("collision_state", "keyless") with the deleted body's text and
    the object's type name, and the engine's own store writers reach the
    same C (add_overlay's refusal counts there too)."""
    from tests.helpers import once_log

    class _Keyless:
        pass
    assert not hasattr(collision_state, "_refusals")
    once_log.forget()
    seen = []
    once_log.observe(monkeypatch, lambda k, m: seen.append((k, m)))
    before = collision_state.refusals()["keyless"]
    collision_state.set_collisions_on(_Keyless(), 0)
    collision_state.add_overlay(_Keyless(), 0.0, 0.0, 0.0)
    assert collision_state.refusals() == {"keyless": before + 2}
    assert nc._h.coll_keyless_refusals() == before + 2
    assert seen[0] == (("collision_state", "keyless"),
                       "collision state: a SetCollisionsOn write on a "
                       "_Keyless, which has neither a mirror row nor a chunk "
                       "key -- refused, nothing changes (refusals keyless)")
    assert ("collision_state", "keyless") in once_log.keys()
    collision_state.clear()
    assert collision_state.refusals() == {"keyless": 0}
