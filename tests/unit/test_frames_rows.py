"""The frames table on the Set row (native App layer Stage 11+12, Task A3;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §4.2
A3, ruling 9).

``native_combat.push_set_frame`` (the one door: ``SetClass.SetName``,
``region_hooks.mark_mapped``, a Set's registration and now
``resolve.reset_cache``) writes every set's frame onto its row:
``set_frame_sys`` (a process-interned id of the frame key's system, -1 for
the set's own one-set frame) and ``set_frame_anchor``. The native readers
(``_h.frame_of_set``, ``_h.frame_offset``) answer as ``frames.frame_of`` /
``frames.offset_between`` do. Python's ``frames.frame_of`` keeps its body;
these parity tests are what ties the row to it (R8 observes the Python),
over EVERY scene of ``tests/helpers/frames_table_scenes.CASES`` (Task 0
review M2). The viewed set is a scalar pushed once a frame
(``_h.frame_view_set``)."""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import itertools

import App
import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc
from engine.systems import frames, region_hooks, resolve
from tests.helpers import frames_table_scenes as scenes
from tests.helpers.mapped_regions import load_region
from tests.helpers.unresolved_frame import unresolve_frame

ZERO = (0.0, 0.0, 0.0)


def _hx(t):
    return None if t is None else tuple(float(c).hex() for c in t)


def _handle(s):
    h = nc._slot_of(s)
    assert type(h) is int and h >= 0, "premise: the set has a row"
    return h


def _steps(name):
    """Run CASES[name] step by step: yields (step name, world) after each
    step; the sets are torn down as the recorder tears them down."""
    w = scenes.World()
    try:
        for step_name, step in scenes.CASES[name](w):
            step()
            yield step_name, w
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_row_frame_equals_python_frame_of(name):
    """Every set of every step of the scene: the row's frame is
    frames.frame_of's -- the same sharing classes (two sets share a
    system id exactly when their frame keys are equal; an own frame is -1)
    and the same anchor, bit for bit."""
    seen = 0
    for step_name, w in _steps(name):
        sys_of_key = {}
        key_of_sys = {}
        for s in w.sets:
            f = frames.frame_of(s)
            sys_id, ax, ay, az = _h.frame_of_set(_handle(s))
            where = (name, step_name, w.labels.get(s))
            assert _hx((ax, ay, az)) == _hx(f.anchor_gu), where
            if f.key[0] == "set":
                assert sys_id == -1, where
                continue
            assert sys_id >= 0, where
            assert sys_of_key.setdefault(f.key, sys_id) == sys_id, where
            assert key_of_sys.setdefault(sys_id, f.key) == f.key, where
            seen += 1
    assert seen, "premise: the scene maps sets"


@pytest.mark.parametrize("name", sorted(scenes.CASES))
def test_offset_between_matches_python(name):
    """Every ordered pair of sets, every step: _h.frame_offset is
    frames.offset_between (None for different frames), bit for bit."""
    some = False
    for step_name, w in _steps(name):
        for a, b in itertools.product(w.sets, repeat=2):
            want = frames.offset_between(a, b)
            got = _h.frame_offset(_handle(a), _handle(b))
            assert _hx(got) == _hx(want), (
                name, step_name, w.labels.get(a), w.labels.get(b))
            some = some or (want is not None and a is not b)
    assert some, "premise: two sets share a frame"


def test_none_and_unnamed_handles():
    """-1 is None (no frame, no offset); a handle naming no live Set row is
    a ValueError, as a stale handle is everywhere in the mirror. (A set
    outside the set manager: test_frames_outside_manager.py.)"""
    s = App.SetClass_Create()
    App.g_kSetManager.AddSet(s, "Handles")
    h = _handle(s)
    assert _h.frame_offset(-1, -1) is None
    assert _h.frame_offset(-1, h) is None and _h.frame_offset(h, -1) is None
    assert _h.frame_offset(h, h) == ZERO
    with pytest.raises(ValueError):
        _h.frame_of_set(-1)
    with pytest.raises(ValueError):
        _h.frame_offset(h, -2)
    App.g_kSetManager.DeleteAllSets()


def test_mark_mapped_repushes():
    """A set carrying a region's NAME is its own frame until the region
    hook marks it mapped; then it is the system's, at the region's
    anchor, sharing the frame of the system's other regions."""
    ona1 = load_region("Ona", "Ona1")
    try:
        loose = App.SetClass_Create()
        App.g_kSetManager.AddSet(loose, "Ona2")
        assert _h.frame_of_set(_handle(loose))[0] == -1
        assert _h.frame_offset(_handle(ona1), _handle(loose)) is None
        region_hooks.mark_mapped(loose)
        sys_id = _h.frame_of_set(_handle(loose))[0]
        assert sys_id >= 0 and sys_id == _h.frame_of_set(_handle(ona1))[0]
        assert _hx(_h.frame_of_set(_handle(loose))[1:]) == _hx(
            resolve.anchor_of("Ona2"))
        assert _hx(_h.frame_offset(_handle(ona1), _handle(loose))) == _hx(
            frames.offset_between(ona1, loose))
    finally:
        App.g_kSetManager.DeleteAllSets()


def test_set_rename_repushes_frame():
    """Review Focus 5: a mapped region renamed to a name in no map is its
    own frame at once (SetName is the door), and every frame_offset
    against its former siblings is None, both ways."""
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    ona3 = load_region("Ona", "Ona3")
    try:
        siblings = (ona1, ona3)
        for s in siblings:
            assert _h.frame_offset(_handle(s), _handle(ona2)) is not None
        ona2.SetName("NotARegion")
        assert _h.frame_of_set(_handle(ona2)) == (-1, 0.0, 0.0, 0.0)
        for s in siblings:
            assert _h.frame_offset(_handle(s), _handle(ona2)) is None
            assert _h.frame_offset(_handle(ona2), _handle(s)) is None
            assert frames.offset_between(s, ona2) is None
        assert _h.frame_offset(_handle(ona1), _handle(ona3)) is not None
    finally:
        App.g_kSetManager.DeleteAllSets()


def test_reset_cache_repushes(monkeypatch):
    """A frame input changed under the resolver (a new map index) reaches
    the row only through resolve.reset_cache, which re-pushes every live
    set's frame (ruling 9: the doors are the frame's only writers)."""
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    try:
        real = resolve.anchor_of
        before = _h.frame_of_set(_handle(ona2))
        moved = (1.5, -2.25, 4.0)
        monkeypatch.setattr(
            resolve, "anchor_of",
            lambda name: moved if name == "Ona2" else real(name))
        # Not re-resolved per read: the row keeps the pushed frame.
        assert _h.frame_of_set(_handle(ona2)) == before
        resolve.reset_cache()
        assert _h.frame_of_set(_handle(ona2)) == (before[0],) + moved
        assert _hx(_h.frame_offset(_handle(ona1), _handle(ona2))) == _hx(
            frames.offset_between(ona1, ona2))
    finally:
        App.g_kSetManager.DeleteAllSets()


def test_an_unresolvable_frame_is_no_answer(monkeypatch):
    """frame_of raising at the door (a broken map) leaves the row
    UNRESOLVED (-2): the readers refuse it (ValueError), as the per-frame
    tables refused a set they could not frame; the same set to itself is
    still zero (offset_between never resolves it)."""
    ona1 = load_region("Ona", "Ona1")
    try:
        undo = unresolve_frame(monkeypatch, ona1)
        assert _h.frame_of_set(_handle(ona1)) == (-2, 0.0, 0.0, 0.0)
        assert _h.frame_offset(_handle(ona1), _handle(ona1)) == ZERO
        other = App.SetClass_Create()
        with pytest.raises(ValueError):
            _h.frame_offset(_handle(ona1), _handle(other))
        undo()
        assert _h.frame_of_set(_handle(ona1))[0] >= 0
    finally:
        App.g_kSetManager.DeleteAllSets()


def _break_frame_of(monkeypatch, pSet, exc):
    real = frames.frame_of

    def broken(s):
        if s is pSet:
            raise exc
        return real(s)

    monkeypatch.setattr(frames, "frame_of", broken)


def test_a_broken_map_is_logged_once_at_the_door(monkeypatch, capsys):
    """Track A+B fix round 1, ruling AB-3: the door keeps the unresolved
    outcome (-2) but logs frame_of's exception, its type and text, once."""
    ona1 = load_region("Ona", "Ona1")
    try:
        _break_frame_of(monkeypatch, ona1,
                        LookupError("AB-3 probe: no such region index"))
        capsys.readouterr()
        nc.push_set_frame(ona1)
        nc.push_set_frame(ona1)
        assert _h.frame_of_set(_handle(ona1))[0] == nc.FRAME_UNRESOLVED
        lines = [ln for ln in capsys.readouterr().err.splitlines()
                 if "AB-3 probe" in ln]
        assert len(lines) == 1, lines
        assert "LookupError" in lines[0], lines
        assert "AB-3 probe: no such region index" in lines[0], lines
    finally:
        App.g_kSetManager.DeleteAllSets()


def test_collisions_count_a_set_they_drop_for_its_frame(monkeypatch):
    """Ruling AB-3: a set in the set manager whose row frame is unresolved
    is left out of the collision step's frames table (never interacts
    across sets, as before) and COUNTED, once per step, readable from
    Python (native_collisions.frame_skips)."""
    from engine.appc import native_collisions
    from engine.appc.collisions import tick_collisions
    ona1 = load_region("Ona", "Ona1")
    try:
        native_collisions.reset_counts()
        tick_collisions(1.0 / 60.0)
        assert native_collisions.frame_skips() == 0
        unresolve_frame(monkeypatch, ona1)
        tick_collisions(1.0 / 60.0)
        assert native_collisions.frame_skips() == 1
        tick_collisions(1.0 / 60.0)
        assert native_collisions.frame_skips() == 2
        native_collisions.reset_counts()
        assert native_collisions.frame_skips() == 0
    finally:
        App.g_kSetManager.DeleteAllSets()


def test_view_handle_tracks_push():
    """The viewed-set scalar: the pushed set's handle, -1 for None, for a
    row-less object, and once the set's row is gone."""
    s = App.SetClass_Create()
    _h.frame_view_set(s)
    assert _h.frame_view_handle() == _handle(s)
    _h.frame_view_set(None)
    assert _h.frame_view_handle() == -1
    _h.frame_view_set(object())
    assert _h.frame_view_handle() == -1
    _h.frame_view_set(s)
    _popped = handle_of(s)
    native_set_handle(s, -1)
    _h.combat_unregister(_popped)     # ... and no row
    assert _h.frame_view_handle() == -1
    _h.frame_view_set(None)


def test_host_loop_pushes_the_viewed_set(monkeypatch):
    """host_loop's once-a-frame push is frames.viewing_set()."""
    from engine import host_loop
    s = App.SetClass_Create()
    monkeypatch.setattr(frames, "viewing_set", lambda: s)
    host_loop._push_frame_view()
    assert _h.frame_view_handle() == _handle(s)
    monkeypatch.setattr(frames, "viewing_set", lambda: None)
    host_loop._push_frame_view()
    assert _h.frame_view_handle() == -1


def test_the_audit_checks_the_row_frame():
    """DAUNTLESS_NATIVE_AUDIT's mirror audit compares the row frame with
    frames.frame_of: clean as pushed; a row written behind the door is a
    failure, by field."""
    ona1 = load_region("Ona", "Ona1")
    try:
        del nc.audit_failures()[:]
        nc.audit_mirror()
        assert nc.audit_failures() == [], nc.audit_failures()
        sys_id, ax, ay, az = _h.frame_of_set(_handle(ona1))
        _h.combat_set_system_frame(_handle(ona1), sys_id + 1, (ax, ay, az))
        nc.audit_mirror()
        assert ("SetClass", "set_frame_sys") in nc.audit_failures()
        _h.combat_set_system_frame(_handle(ona1), sys_id, (ax, ay, az + 1.0))
        del nc.audit_failures()[:]
        nc.audit_mirror()
        assert nc.audit_failures() == [("SetClass", "set_frame_anchor")]
    finally:
        del nc.audit_failures()[:]
        App.g_kSetManager.DeleteAllSets()
