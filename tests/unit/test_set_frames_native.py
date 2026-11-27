"""THE SET FRAMES AND THE PROFILE TABLE are C (native/src/host/set_frames.h;
C runtime phase 2, T20 slice 20-I3b commit C4; Ruling T20-13 I3-3).

push_set_frame follows the deleted Python statement for statement (CC-5).
Its order is pinned here by BY-NAME spies on the real Python callouts it
makes (frames.frame_of, resolve.map_of, native_combat._log_once), each
gated on the C body's own entry
counter (TEST-ONLY test_set_frame_counts()["pushes"]): a spy sees the row
the C has written so far, so a statement moved past its neighbour is seen.
"""
import gc
import sys
import threading
import weakref

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc
from engine.systems import frames, region_hooks, resolve

ZERO = (0.0, 0.0, 0.0)


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _set(name=None):
    pSet = App.SetClass_Create()
    if name is not None:
        pSet.SetName(name)
    return pSet


def _mapped(name="Vesuvi4"):
    pSet = _set(name)
    region_hooks.mark_mapped(pSet)
    return pSet


def _drop_maps():
    """resolve's map index dropped WITHOUT reset_cache's re-push of every
    set (which would make the replace itself): the next push of a mapped
    set finds a new map object, so it is the replace."""
    resolve._index.cache_clear()


def _pushes():
    return _h.test_set_frame_counts()["pushes"]


def _row(pSet):
    return _h.combat_dump(handle_of(pSet))


def _spy(monkeypatch, module, name, seen, what):
    """A by-name spy on `module.name`, recording `what()` (the row as the C
    has written it so far) at each call made inside a push_set_frame body
    (the C entry counter moved since the spy was armed)."""
    real = getattr(module, name)
    armed = _pushes()

    def spy(*args):
        if _pushes() > armed:
            seen.append((name, what()))
        return real(*args)
    monkeypatch.setattr(module, name, spy)
    return spy


# ── THE PROFILE TABLE and THE SET LISTS (I3-3) ──────────────────────────────

def test_the_table_names_each_system_once_and_holds_its_profile_strongly():
    first, second = _mapped(), _mapped()
    got = _h.test_profiles(True)
    ph = _h.test_profiles()["Vesuvi"]
    assert ph >= 0 and _row(first)["profile"] == _row(second)["profile"] == ph
    prof, h = got["profiles"]["Vesuvi"]
    assert h == ph
    assert prof is resolve.map_of("Vesuvi").profile
    # Held strongly: the map index dropped (no re-push), the Profile lives
    # on in the table.
    ref = weakref.ref(prof)
    del prof, got
    _drop_maps()
    gc.collect()
    assert ref() is not None
    assert _h.test_profiles(True)["profiles"]["Vesuvi"][0] is ref()
    # One entry per set, by identity, however often it is pushed.
    nc.push_set_frame(first)
    nc.push_set_frame(first)
    sets = _h.test_profiles(True)["sets"]["Vesuvi"]
    assert sum(1 for s in sets if s is first) == 1


def test_a_collected_set_drops_out_of_its_list():
    from tests.helpers import obj_ids
    keep = _mapped()
    gone = _mapped()
    ref = weakref.ref(gone)
    assert any(s is gone for s in _h.test_profiles(True)["sets"]["Vesuvi"])
    del gone
    obj_ids.strong_clear()      # the global id registry holds every TGObject
    gc.collect()
    assert ref() is None
    assert _h.test_profiles(True)["sets"]["Vesuvi"] == [keep]


def test_forget_rows_empties_both_tables():
    _mapped()
    assert _h.test_profiles()
    nc.forget_rows()
    assert _h.test_profiles(True) == {"profiles": {}, "sets": {}}
    _h.combat_clear()
    nc._unconfigure()


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_profiles_read_is_the_record_before_any_python_runs():
    """CPA-66: test_profiles copies the tables before it allocates; a
    collection's callback that empties them meanwhile does not reach the
    answer, which is the tables as the read began."""
    _mapped()
    was = _h.test_profiles(True)
    assert was["profiles"]
    ran = []

    def clear_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.set_frames_forget()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(clear_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_profiles(True)
    finally:
        gc.disable()
        if clear_meanwhile in gc.callbacks:
            gc.callbacks.remove(clear_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == ["start"]
    assert got["profiles"].keys() == was["profiles"].keys()
    assert got["profiles"]["Vesuvi"][1] == was["profiles"]["Vesuvi"][1]
    assert _h.test_profiles(True) == {"profiles": {}, "sets": {}}


# ── push_set_frame's order (CC-5) ───────────────────────────────────────────

def test_the_row_frame_is_written_between_the_two_frame_of_calls(monkeypatch):
    """_push_row_frame (frame_of, the system id, the bodies, the row write,
    the membership) runs BEFORE _resolve_frame's own frame_of: the first
    frame_of sees the row as it was, the second the system's id written."""
    pSet = _mapped()
    h = handle_of(pSet)
    want = _h.frame_of_set(h)
    assert want[0] >= 0
    _h.test_set_row_put(pSet, frame=(nc.FRAME_UNRESOLVED, ZERO))
    assert _h.frame_of_set(h)[0] == nc.FRAME_UNRESOLVED
    seen = []
    _spy(monkeypatch, frames, "frame_of", seen, lambda: _h.frame_of_set(h)[0])
    nc.push_set_frame(pSet)
    assert seen == [("frame_of", nc.FRAME_UNRESOLVED), ("frame_of", want[0])]


def test_the_bodies_are_pushed_inside_the_row_frame_before_the_resolve(
        monkeypatch):
    """_push_system_bodies' map_of runs after frame_of and BEFORE the row
    write; _resolve_frame's map_of runs after both, the bodies pushed."""
    pSet = _mapped()
    h = handle_of(pSet)
    sys_id = _h.frame_of_set(h)[0]
    _h.warp_set_system_bodies(sys_id, [])
    _h.test_set_row_put(pSet, frame=(nc.FRAME_UNRESOLVED, ZERO))
    assert _h.frame_of_set(h)[0] == nc.FRAME_UNRESOLVED
    seen = []
    bodies = len(resolve.map_of("Vesuvi").bodies)
    assert bodies > 0
    _spy(monkeypatch, resolve, "map_of", seen,
         lambda: (_h.frame_of_set(h)[0], len(_h.test_warp_system_bodies(
             sys_id))))
    nc.push_set_frame(pSet)
    assert seen == [("map_of", (nc.FRAME_UNRESOLVED, 0)),
                    ("map_of", (sys_id, bodies))]


def test_the_membership_is_pushed_after_the_row_write_before_the_resolve(
        monkeypatch):
    pSet = _mapped()
    App.g_kSetManager.AddSet(pSet, "set_frames_member")
    try:
        h = handle_of(pSet)
        assert _row(pSet)["set_in_manager"] == 1
        _h.test_set_row_put(pSet, set_in_manager=0)
        assert _row(pSet)["set_in_manager"] == 0
        seen = []
        _spy(monkeypatch, frames, "frame_of", seen,
             lambda: _row(pSet)["set_in_manager"])
        nc.push_set_frame(pSet)
        assert seen == [("frame_of", 0), ("frame_of", 1)]
    finally:
        App.g_kSetManager.DeleteSet("set_frames_member")


def test_a_set_with_no_row_makes_no_callout(monkeypatch):
    """The early out: no row, no frame_of, no map_of, nothing written."""
    pSet = _set("Vesuvi4")
    nc.forget_rows()
    _h.combat_clear()
    try:
        assert handle_of(pSet) is None
        seen = []
        _spy(monkeypatch, frames, "frame_of", seen, lambda: None)
        _spy(monkeypatch, resolve, "map_of", seen, lambda: None)
        before = _pushes()
        nc.push_set_frame(pSet)
        assert _pushes() == before + 1
        assert seen == []
    finally:
        nc._unconfigure()


def test_an_own_frame_set_asks_no_map(monkeypatch):
    """A set outside every mapped system (its own frame): FRAME_OWN, the
    resolve's map_of never asked (its key is not "system"), profile -1."""
    pSet = _set("set_frames_own")
    seen = []
    _spy(monkeypatch, resolve, "map_of", seen, lambda: None)
    _spy(monkeypatch, frames, "frame_of", seen, lambda: None)
    nc.push_set_frame(pSet)
    assert [s[0] for s in seen] == ["frame_of", "frame_of"]
    assert _h.frame_of_set(handle_of(pSet))[0] == nc.FRAME_OWN
    assert _row(pSet)["profile"] == -1


class _Counting:
    """A stand-in frame / map whose attribute reads are counted."""

    def __init__(self, real, log, tag):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_log", log)
        object.__setattr__(self, "_tag", tag)

    def __getattr__(self, name):
        self._log.append((self._tag, name))
        return getattr(self._real, name)


def test_each_frame_and_map_attribute_is_read_as_often_as_the_python_read_it(
        monkeypatch):
    """f.key three times in each helper (key[0], key[1] for the system id /
    map_of, key[1] again for the bodies / the return), f.anchor_gu once
    each; m.bodies once in each, m.profile twice (the check, the return)."""
    pSet = _mapped()
    log = []
    real_frame, real_map = frames.frame_of, resolve.map_of
    monkeypatch.setattr(frames, "frame_of",
                        lambda s: _Counting(real_frame(s), log, "f"))
    monkeypatch.setattr(resolve, "map_of",
                        lambda name: _Counting(real_map(name), log, "m"))
    nc.push_set_frame(pSet)
    assert log == [
        # _push_row_frame
        ("f", "key"), ("f", "key"), ("f", "anchor_gu"), ("f", "key"),
        ("m", "bodies"),
        # _resolve_frame
        ("f", "key"), ("f", "key"), ("m", "bodies"), ("m", "profile"),
        ("f", "anchor_gu"), ("f", "key"), ("m", "profile")]
    assert _row(pSet)["profile"] == _h.test_profiles()["Vesuvi"]


def test_a_raising_frame_of_unresolves_the_row_and_logs_once(monkeypatch):
    pSet = _mapped()
    h = handle_of(pSet)
    logged = []
    real_log = nc._log_once
    monkeypatch.setattr(nc, "_log_once",
                        lambda key, msg: (logged.append(key),
                                          real_log(key, msg)))
    monkeypatch.setattr(nc, "_logged_once", set())

    def boom(s):
        raise KeyError("no frame")
    monkeypatch.setattr(frames, "frame_of", boom)
    nc.push_set_frame(pSet)
    nc.push_set_frame(pSet)
    key = ("frame_of_raised", "KeyError", "'no frame'")
    assert logged == [key, key]
    assert key in nc._logged_once
    assert _h.frame_of_set(h)[0] == nc.FRAME_UNRESOLVED
    assert _row(pSet)["profile"] == nc.REF_UNREPRESENTABLE


def test_a_body_that_raises_while_building_unresolves_the_row(monkeypatch):
    """The bodies' map_of is inside the row frame's try: its raise is the
    frame's UNRESOLVED (logged), and the resolve's own map_of raise its
    UNRESOLVABLE."""
    pSet = _mapped()
    h = handle_of(pSet)
    monkeypatch.setattr(nc, "_logged_once", set())

    def boom(name):
        raise ValueError("no map")
    monkeypatch.setattr(resolve, "map_of", boom)
    nc.push_set_frame(pSet)
    assert _h.frame_of_set(h)[0] == nc.FRAME_UNRESOLVED
    assert ("frame_of_raised", "ValueError", "no map") in nc._logged_once
    assert _row(pSet)["profile"] == nc.REF_UNREPRESENTABLE


def _freeing(h):
    """Whether row `h`'s free is recorded (THE DRAIN's pending-free list,
    combat_drain.h)."""
    return h in [e[0] for e in nc.pending_frees()]


def test_a_replace_re_pushes_each_other_set_finding_the_new_row(monkeypatch):
    """A new map object replaces the Profile row: the old row's free is
    recorded (THE DRAIN's defer_free, C -- T20 slice 20-F2; until then
    native_combat.unregister_handle by name) BEFORE the re-push, and each
    other set's re-push (a recursion through push_set_frame) finds the new
    row already registered. Each frame_of call records the table's row and
    whether the old row's free is recorded yet."""
    first, second, third = _mapped(), _mapped(), _mapped()
    old = _h.test_profiles()["Vesuvi"]
    _drop_maps()
    seen = []
    _spy(monkeypatch, frames, "frame_of", seen,
         lambda: (_h.test_profiles().get("Vesuvi"), _freeing(old)))
    replaces = _h.test_set_frame_counts()["replaces"]
    nc.push_set_frame(second)
    new = _h.test_profiles()["Vesuvi"]
    assert new >= 0 and new != old
    assert _h.test_set_frame_counts()["replaces"] == replaces + 1
    # The outer push's two frame_of calls see the old row, its free not yet
    # recorded; each re-push (three sets: the second among them) sees the
    # new row and the old row's free recorded.
    assert seen[:2] == [("frame_of", (old, False))] * 2
    assert seen[2:] == [("frame_of", (new, True))] * 6
    assert [_row(s)["profile"] for s in (first, second, third)] == [new] * 3


def test_the_replace_holds_no_table_across_its_re_push(monkeypatch):
    """CPA-66: the re-push runs Python (frame_of); a re-push that empties
    the tables meanwhile leaves the outer push consistent (the set added
    to a list made afresh)."""
    first, second = _mapped(), _mapped()
    _drop_maps()
    real = frames.frame_of
    cleared = []
    armed = _pushes()

    def spy(s):
        if _pushes() > armed + 1 and not cleared:   # inside a re-push
            cleared.append(1)
            _h.set_frames_forget()
        return real(s)
    monkeypatch.setattr(frames, "frame_of", spy)
    nc.push_set_frame(second)
    assert cleared == [1]
    got = _h.test_profiles(True)
    assert any(s is second for s in got["sets"]["Vesuvi"])


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_collection_during_the_replace_leaves_the_tables_whole():
    """CPA-66, the gc-callback form: collections inside the replace and its
    re-pushes (threshold 1) empty the tables once; the push completes and
    the tables read back whole."""
    first, second = _mapped(), _mapped()
    _drop_maps()
    ran = []

    def clear_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.set_frames_forget()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(2000)]
        gc.callbacks.append(clear_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        nc.push_set_frame(second)
    finally:
        gc.disable()
        if clear_meanwhile in gc.callbacks:
            gc.callbacks.remove(clear_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == ["start"]
    got = _h.test_profiles(True)
    for system, sets in got["sets"].items():
        assert all(s is not None for s in sets)
    nc.push_set_frame(first)
    assert _row(first)["profile"] == _h.test_profiles()["Vesuvi"] >= 0


def test_the_replace_re_push_is_the_main_threads_only(monkeypatch):
    """The replace runs only on the main thread, by a CHECK made before the
    old entry leaves (CPA-53; fix round 1, review X m-3): a push that loses
    the main thread before its replace refuses it (RuntimeError) with
    nothing written -- the old entry still in the table, no free recorded
    (THE DRAIN's pending-free list unchanged), no row object made, no
    other set pushed. (A Profile row has no object, so the row-object count
    cannot see one; the old entry kept and no unregister are what pin the
    replace's order. T20 slice 20-Xa: the clause that read a Profile-kind
    count no binding has, so never ran, is gone; 20-I3b re-review N-3.)"""
    first, second = _mapped(), _mapped()
    _drop_maps()
    old = _h.test_profiles(True)["profiles"]["Vesuvi"]
    assert not _freeing(old[1])
    rows = len(_h.combat_row_objects())
    real = frames.frame_of
    calls = []
    armed = _pushes()

    def spy(s):
        if _pushes() > armed:
            calls.append(1)
            if len(calls) == 2:     # the resolve's: the replace comes next
                _h.test_set_main_ident(threading.get_ident() + 1)
        return real(s)
    monkeypatch.setattr(frames, "frame_of", spy)
    try:
        with pytest.raises(RuntimeError,
                           match="^push_set_frame: off the main thread"):
            nc.push_set_frame(second)
    finally:
        _h.test_set_main_ident(None)
    assert _pushes() == armed + 1
    assert len(calls) == 2
    got = _h.test_profiles(True)["profiles"]["Vesuvi"]
    assert got[1] == old[1] and got[0] is old[0]
    assert not _freeing(old[1])
    assert len(_h.combat_row_objects()) == rows


def test_the_stale_profile_retry_checks_the_thread_before_the_entry_leaves(
        monkeypatch):
    """The other replace (the row freed under it): the retry's main-thread
    CHECK comes before its pop and its new row (CPA-53; fix round 1, review
    X m-3): refused, the old entry stays in the table."""
    first, second = _mapped(), _mapped()
    old = _h.test_profiles()["Vesuvi"]
    nc.unregister_handle(old)
    nc.drain()
    real = frames.frame_of
    calls = []
    armed = _pushes()

    def spy(s):
        if _pushes() > armed:
            calls.append(1)
            if len(calls) == 2:     # the resolve's: the write and retry next
                _h.test_set_main_ident(threading.get_ident() + 1)
        return real(s)
    monkeypatch.setattr(frames, "frame_of", spy)
    try:
        with pytest.raises(RuntimeError,
                           match="^push_set_frame: off the main thread"):
            nc.push_set_frame(second)
    finally:
        _h.test_set_main_ident(None)
    assert _h.test_profiles() == {"Vesuvi": old}


def test_the_stale_profile_retry_frees_and_replaces(monkeypatch):
    """The other replace (its row freed under it): the retry pops the
    entry and registers a new row, re-pushing the system's sets."""
    first, second = _mapped(), _mapped()
    old = _h.test_profiles()["Vesuvi"]
    nc.unregister_handle(old)
    nc.drain()
    replaces = _h.test_set_frame_counts()["replaces"]
    nc.push_set_frame(second)
    new = _h.test_profiles()["Vesuvi"]
    assert new != old and new >= 0
    assert _h.test_set_frame_counts()["replaces"] == replaces + 1
    assert [_row(s)["profile"] for s in (first, second)] == [new, new]


def test_the_field_belt_reads_the_profile_at_its_push():
    """combat_field_push_belt(system, sources): the system's Profile row
    from THE PROFILE TABLE at the push (REF_NONE for none)."""
    belt = []
    _h.combat_field_push_belt("Vesuvi", belt)
    assert _h.combat_field_dump()["belt_profile"] == nc.REF_NONE
    _mapped()
    _h.combat_field_push_belt("Vesuvi", belt)
    assert _h.combat_field_dump()["belt_profile"] == \
        _h.test_profiles()["Vesuvi"]
    _h.combat_field_clear()


# ── THE MAIN-THREAD RULE ────────────────────────────────────────────────────

def test_repush_checks_the_thread_before_its_early_out(monkeypatch):
    """The thread is the FIRST check: before repush_set_frames' own early
    out (native_combat.available(), by name: False here), and before the
    configure check of anything (unconfigured)."""
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", None)
    assert nc.available() is False
    # The early out's by-name callout is never reached off the main thread
    # (fix round 1, review Y I-3).
    asked = []
    real_available = nc.available
    monkeypatch.setattr(nc, "available",
                        lambda: (asked.append(1), real_available())[1])
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        for door, call in (("repush_set_frames", _h.set_frames_repush),
                           ("set_frames_forget", _h.set_frames_forget)):
            with pytest.raises(RuntimeError,
                               match="^%s: off the main thread" % door):
                call()
    finally:
        _h.test_set_main_ident(None)
    assert asked == []
    _h.set_frames_repush()          # the main thread: it asks, once
    assert asked == [1]


def test_repush_pushes_every_live_set_row(monkeypatch):
    a, b = _mapped(), _set("set_frames_other")
    before = _h.test_set_frame_counts()
    nc.repush_set_frames()
    after = _h.test_set_frame_counts()
    assert after["repushes"] == before["repushes"] + 1
    sets = sum(1 for h, o in _h.combat_row_objects()
               if (h >> nc._KIND_SHIFT) == nc._kind("Set"))
    assert after["pushes"] - before["pushes"] == sets >= 2


def test_frames_and_resolve_are_bound_as_the_import_statement_binds_them(
        monkeypatch):
    """`from engine.systems import frames, resolve` binds the package's
    attribute: a stand-in put in sys.modules under the submodule's name is
    never read (the deleted Python's `_frames()` and its imports)."""
    import types
    pSet = _mapped()

    def never(*_a):
        pytest.fail("sys.modules' entry was read")
    decoy = types.SimpleNamespace(frame_of=never, map_of=never)
    monkeypatch.setitem(sys.modules, "engine.systems.frames", decoy)
    monkeypatch.setitem(sys.modules, "engine.systems.resolve", decoy)
    nc.push_set_frame(pSet)
    assert _row(pSet)["profile"] == _h.test_profiles()["Vesuvi"] >= 0


def test_a_body_position_that_is_no_3_vector_unresolves_the_row_frame(
        monkeypatch):
    """The bodies' conversion fails inside the row frame's try (fix round 1,
    review X I-1): a body position of 2 floats is the frame's UNRESOLVED,
    logged once as the deleted Python logged the binding's ValueError, and
    the push carries on -- the membership and the resolve run, nothing
    raises."""
    import types
    pSet = _mapped()
    App.g_kSetManager.AddSet(pSet, "Vesuvi4")      # the name kept: mapped
    try:
        h = handle_of(pSet)
        _h.test_set_row_put(pSet, set_in_manager=0)
        assert _row(pSet)["set_in_manager"] == 0
        real = resolve.map_of("Vesuvi")
        odd = types.SimpleNamespace(name="Odd", position_gu=(1.0, 2.0),
                                    radius_gu=1.0, orbits=None)
        bad = types.SimpleNamespace(bodies=[odd] + list(real.bodies),
                                    profile=real.profile)
        monkeypatch.setattr(resolve, "map_of", lambda name: bad)
        monkeypatch.setattr(nc, "_logged_once", set())
        logged = []
        real_log = nc._log_once
        monkeypatch.setattr(nc, "_log_once", lambda key, msg: (
            logged.append(key), real_log(key, msg)))
        nc.push_set_frame(pSet)
        assert logged == [("frame_of_raised", "ValueError",
                           "expected a 3-vector")]
        assert _h.frame_of_set(h)[0] == nc.FRAME_UNRESOLVED
        assert _row(pSet)["set_in_manager"] == 1          # carried on
        # The resolve: the star (the 2-float body first, its orbits None)
        # unpacks 2 values -> UNRESOLVABLE (-2), as the Python's try did.
        assert _row(pSet)["profile"] == nc.REF_UNREPRESENTABLE
    finally:
        App.g_kSetManager.DeleteSet("Vesuvi4")


def test_the_membership_is_not_pushed_when_the_row_write_raises(monkeypatch):
    """The row write comes BEFORE the membership (fix round 1, review Y
    M-1): an anchor of 2 floats is refused by the row write (TypeError, as
    the binding's conversion refused it), and the membership is not pushed."""
    pSet = _mapped()
    App.g_kSetManager.AddSet(pSet, "Vesuvi4")      # the name kept: mapped
    try:
        h = handle_of(pSet)
        _h.test_set_row_put(pSet, set_in_manager=0)
        assert _row(pSet)["set_in_manager"] == 0
        real = frames.frame_of

        class _Short:
            def __init__(self, f):
                self.key, self.anchor_gu = f.key, tuple(f.anchor_gu)[:2]
        monkeypatch.setattr(frames, "frame_of", lambda s: _Short(real(s)))
        with pytest.raises(TypeError):
            nc.push_set_frame(pSet)
        assert _row(pSet)["set_in_manager"] == 0
    finally:
        App.g_kSetManager.DeleteSet("Vesuvi4")


def test_a_set_added_during_a_re_push_is_not_re_pushed_by_that_replace(
        monkeypatch):
    """CPA-66 (fix round 1, review Y I-2): the replace re-pushes the copy
    of the system's list taken before its first re-push; a set the
    re-push's Python adds to the list meanwhile is not re-pushed by it."""
    first, second = _mapped(), _mapped()
    _drop_maps()
    real = frames.frame_of
    late = []
    late_pushes = []
    started = []
    armed = _pushes()

    def spy(s):
        if _pushes() > armed + 1 and not started:   # inside a re-push
            started.append(1)
            before = _pushes()
            late.append(_mapped())                  # pushed: joins the list
            late_pushes.append(_pushes() - before)
        return real(s)
    monkeypatch.setattr(frames, "frame_of", spy)
    nc.push_set_frame(second)
    assert len(late) == 1
    assert any(s is late[0]
               for s in _h.test_profiles(True)["sets"]["Vesuvi"])
    # The outer push, then the two copied re-pushes (first, second): 3.
    assert _pushes() - armed - late_pushes[0] == 3


def test_a_profile_entry_made_during_the_rows_read_is_overwritten(
        monkeypatch):
    """`_profiles[system] = (prof, ph)` OVERWROTE an entry (fix round 1,
    review X m-4): a push of another set of the system run inside the new
    Profile's rows read registers its own entry; the outer push's
    registration then replaces it in place, and every set of the system
    names the outer row."""
    import types
    first, second, third = _mapped(), _mapped(), _mapped()
    real = resolve.map_of("Vesuvi")

    class _Profile:
        fired = False

        @property
        def rows(self):
            if not _Profile.fired:
                _Profile.fired = True
                nc.push_set_frame(third)            # the inner push
            return real.profile.rows

        @property
        def full_concealment(self):
            return real.profile.full_concealment
    wrapped = types.SimpleNamespace(bodies=real.bodies, profile=_Profile())
    monkeypatch.setattr(resolve, "map_of", lambda name: wrapped)
    nc.push_set_frame(second)
    outer = _row(second)["profile"]
    assert outer >= 0 and _Profile.fired
    assert _h.test_profiles() == {"Vesuvi": outer}
    _h.combat_field_push_belt("Vesuvi", [])
    assert _h.combat_field_dump()["belt_profile"] == outer
    _h.combat_field_clear()
    assert [_row(s)["profile"] for s in (first, second, third)] == [outer] * 3


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_system_bodies_read_is_the_record_before_any_python_runs():
    """CPA-66 (fix round 1, review X m-6): test_warp_system_bodies copies
    the table entry before it allocates; a collection's callback that
    rewrites it meanwhile does not reach the answer (the read called
    bare)."""
    was = [("A", (1.0, 2.0, 3.0), 4.0), ("B", (5.0, 6.0, 7.0), 8.0)]
    _h.warp_set_system_bodies(987654, was)
    ran = []

    def rewrite_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.warp_set_system_bodies(987654, [])

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        # The tuple and list free lists emptied (held, not freed): the
        # read's tuples and list are then fresh allocations, which is where
        # a collection runs (a free-list reuse never triggers one).
        hold_t = [tuple([i, i, i]) for i in range(3000)]
        hold_l = [[i] for i in range(200)]
        gc.callbacks.append(rewrite_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_warp_system_bodies(987654)
    finally:
        gc.disable()
        if rewrite_meanwhile in gc.callbacks:
            gc.callbacks.remove(rewrite_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_t, hold_l
    assert ran == ["start"]
    assert got == was
    assert _h.test_warp_system_bodies(987654) == []


def test_a_push_that_does_not_raise_logs_nothing(monkeypatch):
    """20-I3b review X m-5 (T20 slice 20-Xb fix round 1, Ruling T20-36):
    the by-name `_log_once` callout runs only on the raising path: a mapped
    set's push that resolves logs no line."""
    pSet = _mapped()
    logged = []
    real_log = nc._log_once
    monkeypatch.setattr(nc, "_log_once",
                        lambda key, msg: (logged.append(key),
                                          real_log(key, msg)))
    nc.push_set_frame(pSet)
    assert logged == []
    assert _h.frame_of_set(handle_of(pSet))[0] != nc.FRAME_UNRESOLVED


def test_the_membership_is_pushed_after_a_raising_frame_of(monkeypatch):
    """20-I3b review X m-5: frame_of itself raising unresolves the row frame
    and the push carries on to the membership push (set_index's
    member_push, C), as the deleted Python's try let it."""
    pSet = _mapped()
    App.g_kSetManager.AddSet(pSet, "Vesuvi4")      # the name kept: mapped
    try:
        _h.test_set_row_put(pSet, set_in_manager=0)
        assert _row(pSet)["set_in_manager"] == 0
        monkeypatch.setattr(nc, "_logged_once", set())

        def boom(s):
            raise KeyError("no frame")
        monkeypatch.setattr(frames, "frame_of", boom)
        nc.push_set_frame(pSet)
        assert _h.frame_of_set(handle_of(pSet))[0] == nc.FRAME_UNRESOLVED
        assert _row(pSet)["set_in_manager"] == 1          # carried on
    finally:
        App.g_kSetManager.DeleteSet("Vesuvi4")
