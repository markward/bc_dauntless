"""The render roster (native App layer Stage 11+12 Task D1; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2 D1,
ruling 10; our design).

native/src/host/render_roster.{h,cc}: an ordered native table of the
session map's entries (the ship, its render instance, the Object row
handle written at the door, a path byte and a log-once mark per render
item), kept by the ``TrackedInstances`` owner's doors
(engine/core/tracked_instances.py), in the map's order: an overwrite keeps
its position, a pop then a re-insert moves it to the end. The native
render feed items iterate it (no Python pair list). A key with no live
Object row stays an entry (in order, so a later registration finds it) and
is counted (``render_roster_unrowed``); the feed items refuse it
(``native_render_feed.refusals()["no_row"]``).

``render_roster_entries()`` is ``[(handle, value)]`` in order, the handle
the entry's LIVE Object row (-1 for none or a freed one). Boots nothing.
"""
from tests.helpers import main_thread
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from tests.helpers import row_read  # noqa: E402
from engine.appc import native_render_feed as nrf
from engine.appc.ships import ShipClass
from engine.core import tracked_instances as ti
from tests.helpers import fake_instances
from tests.helpers.rowless import forget_row


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    nrf.reset_counts()
    _created[:] = []
    yield
    fake_instances.make({})
    for iid in _created:
        _h.destroy_instance(iid)
    _created[:] = []
    nrf.reset_counts()
    nc.drain()
    nc.reset()


_created: list = []


def _iid():
    iid = _h.create_instance(0)
    _created.append(iid)
    return iid


def _ship(name="Ship"):
    s = ShipClass()
    s.SetName(name)
    assert handle_of(s) is not None
    return s


def _want(m):
    """What the roster must hold for owner map `m`: its items in order,
    each key's live Object row (-1 for none)."""
    out = []
    for k, v in dict.items(m):
        h = nc._h.handle_of(k)
        out.append((-1 if h is None or not row_read.live(h) else h, v))
    return out


def _check(m):
    got = _h.render_roster_entries()
    assert got == _want(m)
    # The values are the map's own objects, not copies.
    assert all(g[1] is v for g, v in zip(got, dict.values(m)))


def test_roster_order_equals_owner_map():
    a, b, c, d, e = (_ship(n) for n in "abcde")
    ia, ib, ic, id_, ie, ib2 = (_iid() for _ in range(6))
    m = fake_instances.make()
    _check(m)
    m[a] = ia
    m[b] = ib
    m[c] = ic
    _check(m)
    m[b] = ib2                          # an overwrite keeps its position
    assert [k for k in m] == [a, b, c]
    _check(m)
    m.pop(a)                            # a pop, then a re-insert: the END
    m[a] = ia
    assert [k for k in m] == [b, c, a]
    _check(m)
    del m[c]
    _check(m)
    m.update({d: id_, b: ib})           # update: d appended, b in place
    _check(m)
    assert m.setdefault(e, ie) is ie    # setdefault of a missing key
    assert m.setdefault(e, ia) is ie    # of a present one: no change
    _check(m)
    m |= {c: ic}
    _check(m)
    key, _v = m.popitem()
    assert key is c
    _check(m)
    m.clear()
    _check(m)
    assert _h.render_roster_entries() == []


def test_a_new_owner_takes_the_roster_over():
    a, b = _ship("a"), _ship("b")
    ia, ib = _iid(), _iid()
    old = fake_instances.make({a: ia})
    new = fake_instances.make({b: ib})
    _check(new)
    old[a] = ib                         # no longer the owner: no entry
    del old[a]
    _check(new)
    assert ti.owner() is new


def test_unrowed_keys_counted():
    class _Plain:
        pass
    p = _Plain()
    s, t = _ship("s"), _ship("t")
    m = fake_instances.make({p: _iid(), s: _iid(), t: _iid()})
    _check(m)
    assert _h.render_roster_entries()[0][0] == -1
    assert _h.render_roster_unrowed() == 1
    forget_row(s)                       # row-less via forget_rows
    _check(m)                           # t's NEW row, s none: in place
    assert _h.render_roster_unrowed() == 2
    # The items refuse every row-less entry (counted no_row), as the deleted
    # per-item splits did.
    nrf.reset_counts()
    nrf.cloak(None)
    assert nrf.counts()["cloak"]["python_ships"] == 0
    assert nrf.refusals()["cloak"]["no_row"] == 2
    # A row-less key that registers later is found in place.
    del m[p]
    nc.register(s, "Object")
    _check(m)
    assert _h.render_roster_unrowed() == 0


def test_render_roster_recycled_row_is_a_new_entry():
    """Review Focus 4: an object whose row is freed and reused by a new
    object never hands the new object its roster entry, its paths or its
    native caches (handles carry a generation; the roster is keyed by the
    object)."""
    a = _ship("a")
    ia = _iid()
    m = fake_instances.make({a: ia})
    ha = handle_of(a)
    assert _h.render_roster_note_path(a, "ships", True) is False
    assert _h.render_roster_note_path(a, "ships", True) is False
    # (1) a's row freed while a stays in the map (forget_rows), then a new
    # object registered: a's entry is row-less, never the new row's.
    forget_row(a)
    b = _ship("b")
    hb = handle_of(b)
    assert hb != ha
    _check(m)
    assert _h.render_roster_entries() == [(-1, ia)]
    nrf.reset_counts()
    nrf.cloak(None)
    assert nrf.refusals()["cloak"]["no_row"] == 1
    # (2) a leaves the map and dies; b takes the freed slot and joins: a NEW
    # entry at the end, a first sighting for every item (no path carried).
    m.pop(a)
    del a
    gc.collect()
    ib = _iid()
    m[b] = ib
    _check(m)
    assert _h.render_roster_entries() == [(hb, ib)]
    assert _h.render_roster_note_path(b, "ships", False) is False    # first sight
    assert nrf.counts()["ships"]["path_changes"] == 0


def test_a_dropped_entry_forgets_its_paths_and_native_caches(monkeypatch):
    s = _ship("s")
    i = _iid()
    m = fake_instances.make({s: i})
    _h.render_roster_note_path(s, "cloak", True)
    _h.render_feed_glow_register(handle_of(s), i, [], False)
    assert _h.render_feed_glow_cached() == 1
    del m[s]
    assert _h.render_feed_glow_cached() == 0
    m[s] = i                            # back: a first sighting again
    assert _h.render_roster_note_path(s, "cloak", False) is False
    assert nrf.counts()["cloak"]["path_changes"] == 0


def _case_names():
    from tests.helpers import render_half_scenes as scenes
    return sorted(scenes.CASES)


@pytest.mark.parametrize("case", _case_names())
def test_roster_audit_after_scripted_frames(case):
    """The roster equals the owner map after every host_loop door: realize,
    the removal sweep, a set teardown, the session clear and a re-insert,
    over the render half's own frame driver, in EVERY R1 scene (P-17: the
    native reconcile walks the roster as the live owner's mirror)."""
    from tests.helpers import render_half_scenes as scenes
    seen = []
    real = scenes.drive_frame

    def drive(w, frame, beat):
        row = real(w, frame, beat)
        _check(w.session.ship_instances)
        seen.append(len(w.session.ship_instances))
        return row
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(scenes, "drive_frame", drive)
        scenes.run(mp, scenes.CASES[case])
    finally:
        mp.undo()
    assert seen, case
    if case == "lifecycle":
        assert max(seen) >= 4 and min(seen) <= 3, seen
    # run() ends with the session's teardown: the clear door.
    assert _h.render_roster_entries() == []


def test_the_doors_refuse_off_the_main_thread(monkeypatch):
    """AB-2: the roster is read by the native feeds; no real off-main
    writer of the session map exists, so its doors refuse off the main
    thread, before the map changes."""
    s = _ship("s")
    m = fake_instances.make()
    main_thread.name_main(monkeypatch, -1)
    with pytest.raises(RuntimeError, match="main thread"):
        m[s] = _iid()
    assert s not in m
    monkeypatch.undo()
    m[s] = _iid()
    _check(m)


@pytest.mark.parametrize("call", [
    lambda: _h.render_roster_force_python([]),
    lambda: _h.render_roster_note_path(object(), "ships", True),
    lambda: _h.render_roster_reset_counts(False),
    lambda: _h.render_feed_cloak(None, lambda *a: None),
    lambda: _h.hide_begin_frame(False),
], ids=["force_python", "note_path", "reset_counts", "feed_cloak",
        "hide_begin_frame"])
def test_every_roster_and_mask_door_refuses_off_the_main_thread(
        monkeypatch, call):
    """P-2 / P-14: the writers that mutate roster state or the hide mask
    (counts and paths, the force set, the cloak feed's mask writes) check
    the thread like the map's doors."""
    main_thread.name_main(monkeypatch, -1)
    with pytest.raises(RuntimeError, match="main thread"):
        call()


def test_a_refusal_logs_without_the_import_machinery(monkeypatch):
    """Final review W-7: a refused entry's log-once finds native_combat in
    sys.modules (sys_module.h), as the other per-frame walks' callouts do:
    no builtins.__import__ call per refused entry per item per frame. The
    log goes through THE ONCE TABLE, C (dev_log.h; T20 slice 20-Z), seen by
    its TEST-ONLY observer."""
    from tests.helpers import once_log
    import builtins

    class _Plain:
        pass
    m = fake_instances.make({_Plain(): _iid(), _Plain(): _iid()})
    _check(m)
    imports = []
    real_import = builtins.__import__

    def counting(name, *a, **k):
        imports.append(name)
        return real_import(name, *a, **k)

    logged = []
    once_log.observe(monkeypatch, lambda key, msg: logged.append(key))
    monkeypatch.setattr(builtins, "__import__", counting)
    try:
        nrf.cloak(None)
    finally:
        monkeypatch.setattr(builtins, "__import__", real_import)
    assert nrf.refusals()["cloak"]["no_row"] == 2
    assert logged == [("render-feed-refusal", "cloak", "no_row")] * 2
    assert "engine.appc.native_combat" not in imports, imports
