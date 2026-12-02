"""The collision step's inputs read natively, its walk released per segment
(native App layer Stage 11+12 Task C1; spec docs/superpowers/specs/
2026-11-20-native-app-stage11-12-design.md §6.2 C1, ruling 5).

* ``combat_coll_begin(dt, resolve_pairs, npc_shields_off, player)`` takes no
  roster, frames or constants from Python: the roster is the one
  ``combat_coll_roster()`` read and holds (the Collidables members, then
  the debris chunks in their live order), the frames are the Set rows'
  (Task A3), the constants the table ``native_collisions.push_constants``
  pushed at import (and that every setter re-pushes), never per frame.
* ``begin``'s snapshot and each segment of the pair walk, up to the next
  stop (``combat_coll_next()``'s step, which the C stop loop
  ``collisions_run`` takes since Task C4) run with the GIL released at
  ``ComputeSite::Collisions`` (compute timer 12, the ``collisions.compute``
  profiler row under ``sim.collisions``), so a stop's SDK events still run
  between segments, with the GIL held (ruling 5: never across a stop).
* Writes to what the released walk reads never land during it (ruling
  AB-2): the constants push is host-only and refuses off the main thread;
  ``SetCollisionsOn`` / ``EnableCollisionsWith`` from another thread are
  queued for the main thread's drain; the collision store's own writers
  refuse while a compute is released (the compute tripwire).

The contract replay is tests/unit/test_collision_vectors.py (R2). Nothing
here boots a mission.
"""
from tests.helpers import main_thread
import threading
import time

import pytest

import App
import _dauntless_host as _h

from engine.appc import collision_state, collisions, debris_chunk
from engine.appc import native_collisions
from engine.appc import native_combat as nc
from engine.core.game import _set_current_game
from engine.systems import frames
from tests.helpers import collision_diff as cd

DT = 1.0 / 60.0
SITE = 13            # compute_release.h ComputeSite::Collisions (probe index)
TIMER = 12           # its compute timer (compute_kernel)
IMPACT = 1           # collision_step.h CollRecordKind kCollImpact

_KEEP = []


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    debris_chunk.clear(False)
    nc.reset()
    native_collisions.reset_counts()
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    _h.combat_compute_take(TIMER)
    yield
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    _h.combat_coll_end()
    debris_chunk.clear(False)
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()
    _set_current_game(None)
    del _KEEP[:]


def _head_on():
    """Two ships closing head on, one contact this frame, and a bystander."""
    s = cd._v_set("C1")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.0, 0.0, 0.0), (-3.0, 0.0, 0.0))
    c = cd._v_ship(s, "Bystander", (40.0, 0.0, 0.0))
    _KEEP.extend([s, a, b, c])
    return a, b, c


def _spy(mp, *names):
    calls = dict.fromkeys(names, 0)
    for name in names:
        real = getattr(_h, name)

        def spy(*a, _real=real, _name=name, **k):
            calls[_name] += 1
            return _real(*a, **k)
        mp.setattr(_h, name, spy)
    return calls


# ── the inputs ─────────────────────────────────────────────────────────────

def test_coll_begin_reads_frames_from_rows():
    """Two mapped regions of one system, a ship in each, touching in the
    system frame: the roster read natively, then a begin handed no frames
    or constants pairs them across the sets, B's offset the rows'
    (frames.offset_between, what A3's table answers)."""
    from tests.helpers.mapped_regions import load_region
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    off = frames.offset_between(ona1, ona2)
    assert off is not None and any(off)
    a = cd._v_ship(ona1, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0), radius=3.0)
    b = cd._v_ship(ona2, "B", (-off[0] + 4.0, -off[1], -off[2]),
                   (-2.0, 0.0, 0.0), radius=3.0)
    _KEEP.extend([ona1, ona2, a, b])
    objects, refused = _h.combat_coll_roster()
    assert refused == []
    ia = next(i for i, o in enumerate(objects) if o is a)
    ib = next(i for i, o in enumerate(objects) if o is b)
    assert _h.combat_coll_begin(DT, True, False, nc.REF_NONE) == []
    stops = []
    while True:
        r = _h.combat_coll_next()
        if r is None:
            break
        stops.append(r)
    assert [(r["kind"], r["i"], r["k"]) for r in stops] == [(IMPACT, ia, ib)]
    assert stops[0]["b_offset"] == tuple(off)


def test_the_roster_appends_the_chunks_in_their_live_order():
    """combat_coll_roster: the Collidables members, row-less ones apart,
    then the live chunks oldest first -- what the deleted Python tail
    appended (debris_chunk.live())."""
    from tests.helpers.rowless import forget_row
    a, b, c = _head_on()
    s = a.GetContainingSet()
    c1 = cd._v_chunk(a, s, 1, (100.0, 0.0, 0.0), (0.0, 0.0, 0.0),
                     (0.0, 0.0, 0.0), 1)
    c2 = cd._v_chunk(a, s, 2, (200.0, 0.0, 0.0), (0.0, 0.0, 0.0),
                     (0.0, 0.0, 0.0), 2)
    forget_row(c)
    objects, refused = _h.combat_coll_roster()
    assert objects == [a, b, c1, c2]
    assert refused == [c]
    assert debris_chunk.live() == [c1, c2]


def test_begin_needs_a_roster_read():
    """begin consumes the roster combat_coll_roster held: a second begin
    without a read is an error, never a stale roster."""
    _head_on()
    _h.combat_coll_roster()
    _h.combat_coll_begin(DT, True, False, nc.REF_NONE)
    _h.combat_coll_end()
    with pytest.raises(RuntimeError, match="combat_coll_roster"):
        _h.combat_coll_begin(DT, True, False, nc.REF_NONE)


def test_constants_pushed_once_not_per_frame(monkeypatch):
    """The constants are pushed at import (the table holds the modules'
    values) and by a setter, never by the stage: no frame reads or pushes
    them."""
    assert _h.coll_constants() == native_collisions.constants()
    _head_on()
    calls = _spy(monkeypatch, "coll_push_constants")
    reads = []
    real = native_collisions.constants
    monkeypatch.setattr(native_collisions, "constants",
                        lambda: reads.append(1) or real())
    for _ in range(5):
        collisions.tick_collisions(DT)
    assert native_collisions.counts()["native_frames"] == 5
    assert native_collisions.counts()["impacts"] >= 1
    assert calls == {"coll_push_constants": 0}
    assert reads == []


def test_a_setter_repushes_the_table(monkeypatch):
    """A constant changed then pushed (what every setter does) is what the
    step reads; pushed back, the table is the module's again."""
    real = collisions.kGrindMinDamageRate
    monkeypatch.setattr(collisions, "kGrindMinDamageRate", real * 4.0)
    try:
        native_collisions.push_constants()
        assert _h.coll_constants()["kGrindMinDamageRate"] == real * 4.0
    finally:
        collisions.kGrindMinDamageRate = real
        native_collisions.push_constants()
    assert _h.coll_constants() == native_collisions.constants()


def test_the_constants_push_refuses_off_the_main_thread(monkeypatch):
    """coll_push_constants writes what the released walk reads and has no
    off-main caller (ruling AB-2): off the main thread it raises, and the
    table is unchanged."""
    before = _h.coll_constants()
    k = dict(before, COLLISION_RESTITUTION=0.9)
    main_thread.name_main(monkeypatch, -1)
    with pytest.raises(RuntimeError, match="off the main thread"):
        _h.coll_push_constants(k)
    monkeypatch.undo()
    assert _h.coll_constants() == before


# ── the release ────────────────────────────────────────────────────────────

def _segments(calls):
    """The walk's segments in a stage call: since Task C4 they are taken in
    C (collisions_run), one per stop and the tail per run. (A refused pair
    is no stop since T20 slice 20-J: the walk goes on inside its segment.)"""
    c = native_collisions.counts()
    return calls["collisions_run"] + c["impacts"] + c["grinds"]


def test_collisions_compute_released(monkeypatch):
    """With the probe armed, one stage call makes one released compute for
    begin and one per segment of the walk (each up to a stop, and the
    tail), all at the Collisions site and none elsewhere; the walk still
    stopped at the contact, with the GIL held for its events."""
    _head_on()
    calls = _spy(monkeypatch, "combat_coll_begin", "collisions_run")
    _h.combat_gil_probe_arm(True)
    try:
        collisions.tick_collisions(DT)
    finally:
        _h.combat_gil_probe_arm(False)
    got = _h.combat_gil_probe_take()
    n = calls["combat_coll_begin"] + _segments(calls)
    assert calls["combat_coll_begin"] == 1
    assert calls["collisions_run"] == 1
    assert native_collisions.counts()["impacts"] == 1
    assert n == 3                       # begin, the stop, then the tail
    assert got["calls"][SITE] == got["released"][SITE] == n, got
    assert sum(got["calls"]) == n, got
    assert got["released"] == got["calls"], got


def test_a_throw_in_the_released_walk_reacquires(monkeypatch):
    """The probe throws inside begin's released compute: RuntimeError
    reaches Python with the GIL held, no compute is open, the driver's
    take drained the timer, and the next frame runs."""
    _head_on()
    _h.combat_gil_probe_arm(True, throw_site=SITE)
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            collisions.tick_collisions(DT)
    finally:
        _h.combat_gil_probe_arm(False)
    got = _h.combat_gil_probe_take()
    assert got["thrown"] == 1, got
    assert _h.combat_gil_probe_check() == 1
    assert _h.combat_compute_depth() == 0
    assert _h.combat_compute_take(TIMER) == (0.0, 0)
    collisions.tick_collisions(DT)
    assert native_collisions.counts()["impacts"] == 1


# ── the profiler row (B1's recipe) ─────────────────────────────────────────

def _profiled(scope):
    from engine.core import frame_profiler as fp
    fp.set_enabled(True, native=False)
    try:
        fp.begin_frame()
        fp.mark("sim")
        with fp.scope(scope):
            collisions.tick_collisions(DT)
        fp.end_frame()
        return dict(fp.calls()), dict(fp.parents()), dict(fp._last_raw)
    finally:
        fp.set_enabled(False, native=False)
        fp.reset()


def test_the_driver_records_its_compute_row(monkeypatch):
    """Under the stage's scope (sim.collisions, host_loop's), one stage call
    reports collisions.compute once, its calls the segments (begin + each
    segment of the walk), parented to the stage; the timer is drained."""
    _head_on()
    calls = _spy(monkeypatch, "combat_coll_begin", "collisions_run")
    got, parents, raw = _profiled("sim.collisions")
    n = calls["combat_coll_begin"] + _segments(calls)
    assert n == 3
    assert got.get("collisions.compute") == n, got
    assert parents["collisions.compute"] == "sim.collisions", parents
    assert 0.0 <= raw["collisions.compute"] <= raw["sim.collisions"], raw
    assert _h.combat_compute_take(TIMER) == (0.0, 0)


def test_a_driver_under_another_scope_reports_apart():
    _head_on()
    got, parents, _raw = _profiled("elsewhere")
    assert got.get("collisions.compute@elsewhere") == 3, got
    assert parents["collisions.compute@elsewhere"] == "elsewhere"
    assert "collisions.compute" not in got


def test_the_driver_drains_its_timer_with_the_profiler_off():
    _head_on()
    collisions.tick_collisions(DT)
    assert _h.combat_compute_take(TIMER) == (0.0, 0)


# ── writes never land during the released walk (ruling AB-2) ──────────────

def _held(compute, during):
    """Run `compute()` here with its first released compute held by the
    probe while another thread runs `during()` (tests/unit/
    test_stage1112_offmain_writers.py's pattern)."""
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        try:
            out["value"] = during()
        except BaseException as e:      # noqa: BLE001 - reported to the test
            out["error"] = e
        _h.combat_gil_probe_step()

    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        compute()
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_compute_take(TIMER)
    assert not th.is_alive()
    assert out.get("depth", 0) >= 1, out
    return out


def _begin():
    _h.combat_coll_roster()
    _h.combat_coll_begin(DT, True, False, nc.REF_NONE)


def test_an_offmain_sdk_collision_write_is_queued_for_the_drain():
    """SetCollisionsOn / EnableCollisionsWith from another thread (a mod's;
    a real off-main caller) while the walk is released: nothing lands in
    the store until the main thread's drain, which lands both."""
    a, b, _c = _head_on()
    k = collision_state.key_of(a)

    def during():
        a.SetCollisionsOn(0)
        a.EnableCollisionsWith(b, 0)
        return _h.combat_coll_get(*k)

    out = _held(_begin, during)
    assert "error" not in out, out
    assert out["value"][4] is True and out["value"][5] == ()
    assert _h.combat_coll_get(*k)[4] is True
    nc.drain()
    st = _h.combat_coll_get(*k)
    assert st[4] is False and st[5] == (b.GetObjID(),)


@pytest.mark.parametrize("door", ["set_overlay", "add_overlay", "set_on",
                                  "set_disabled", "forget", "set_pieces",
                                  "clear"])
def test_a_store_write_refuses_during_the_released_walk(door):
    """The collision store's own writers (engine calls, main thread) refuse
    while a compute is released (the compute tripwire): a write from
    another thread then raises and changes nothing. That thread is named
    the main thread for the write, so the tripwire is what refuses: off the
    main thread each writer refuses first, before the tripwire (the hygiene
    phase's slice 1.2; tests/unit/test_kernel_drivers_native.py OFF_MAIN)."""
    a, _b, _c = _head_on()
    kind, key = collision_state.key_of(a)
    writes = {
        "set_overlay": lambda: _h.combat_coll_set_overlay(
            kind, key, True, 1.0, 2.0, 3.0),
        "add_overlay": lambda: _h.combat_coll_add_overlay(
            kind, key, 1.0, 2.0, 3.0),
        "set_on": lambda: _h.combat_coll_set_on(kind, key, False),
        "set_disabled": lambda: _h.combat_coll_set_disabled(kind, key, [7]),
        "forget": lambda: _h.combat_coll_forget(kind, key),
        "set_pieces": lambda: _h.combat_coll_set_pieces(
            key, [(0.0, 0.0, 0.0, 1.0, -1)], True),
        "clear": lambda: _h.combat_coll_clear(),
    }
    before = (_h.combat_coll_get(kind, key), _h.combat_test_coll_pieces(key))

    def as_main():
        main_thread.set_ident(threading.get_ident())
        try:
            return writes[door]()
        finally:
            main_thread.set_ident(None)
    out = _held(_begin, as_main)
    assert isinstance(out.get("error"), RuntimeError), out
    assert "released compute" in str(out["error"]), out
    assert (_h.combat_coll_get(kind, key),
            _h.combat_test_coll_pieces(key)) == before


# ── a queued off-main write never lands over a newer main write (C-m2) ────
# The invariant of the deleted native_combat._main_or_queue, kept by the C
# doors (collision_doors.h; T20 slice 20-J, Ruling CPA-83): the drain never
# writes an older value over a newer main-thread write. SetCollisionsOn /
# EnableCollisionsWith carry their state in their arguments, so each typed
# record carries the key's supersede count and is dropped when a later
# main-thread write to the same key superseded it (Track C fix round 1,
# ruling C-2).

def _offmain(monkeypatch, fn):
    """`fn()` as if on another thread (its doors queue for the drain)."""
    main_thread.name_main(monkeypatch, -1)
    try:
        fn()
    finally:
        main_thread.restore()


def test_an_offmain_set_on_superseded_by_a_main_write_never_lands(
        monkeypatch):
    a, _b, _c = _head_on()
    k = collision_state.key_of(a)
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    assert _h.combat_coll_get(*k)[4] is True        # queued, not written
    a.SetCollisionsOn(1)                            # the newer main write
    nc.drain()
    assert _h.combat_coll_get(*k)[4] is True


def test_an_offmain_set_on_after_the_main_write_still_lands(monkeypatch):
    """Only a write the main thread superseded is dropped: one queued after
    the main write is the newer value and lands."""
    a, _b, _c = _head_on()
    k = collision_state.key_of(a)
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    a.SetCollisionsOn(1)
    _offmain(monkeypatch, lambda: a.SetCollisionsOn(0))
    nc.drain()
    assert _h.combat_coll_get(*k)[4] is False


def test_an_offmain_pair_mask_superseded_by_a_main_write_never_lands(
        monkeypatch):
    a, b, c = _head_on()
    k = collision_state.key_of(a)
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(b, 0))
    _offmain(monkeypatch, lambda: a.EnableCollisionsWith(c, 0))
    a.EnableCollisionsWith(b, 1)        # supersedes the (a, b) write only
    nc.drain()
    assert _h.combat_coll_get(*k)[5] == (c.GetObjID(),)


# ── the released walk never inserts into the store (final review W-1) ────
# A find on the store (CanCollide on a mod thread: combat_coll_get) may run
# while the walk is released (ruling AB-2), so the walk must never insert
# (an unordered_map insert may rehash under the find). combat_coll_begin
# pre-creates every roster entry's state while the GIL is held; a default
# state reads exactly like an absent one.

def _walk():
    stops = []
    while True:
        r = _h.combat_coll_next()
        if r is None:
            return stops
        stops.append(r)


def test_the_released_walk_never_inserts_a_first_contact_state():
    """Two ships with no stored state meet for the first time: the walk's
    knockback writes their overlays, yet the store's tables hold as many
    states after the released segments as when begin handed over."""
    a, b, _c = _head_on()
    ka, kb = collision_state.key_of(a), collision_state.key_of(b)
    default = (False, 0.0, 0.0, 0.0, True, ())
    assert _h.combat_coll_get(*ka) == _h.combat_coll_get(*kb) == default
    _h.combat_coll_roster()
    assert _h.combat_coll_begin(DT, True, False, nc.REF_NONE) == []
    after_begin = _h.combat_test_coll_state_counts()
    stops = _walk()
    assert [r["kind"] for r in stops] == [IMPACT]
    assert _h.combat_coll_get(*ka)[0] is True       # the knockback landed
    assert _h.combat_coll_get(*kb)[0] is True
    assert _h.combat_test_coll_state_counts() == after_begin
