"""The proximity pass is one C entry (native App layer Stage 8, Task 8c.3).

Spec docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
proximity-design.md sections 3.3 and 8 ("Pins for 'no Python of ours in a
quiet tick'"). ``planet.evaluate_proximity_checks`` IS ``_h.proximity_pass``
(so engine/core/loop.py's call line is unchanged). It reuses the pair table
it holds while the epoch is the build's and ``App.g_kSetManager``'s set dict
is the one it was built from; it asks the transform store which pairs could
fire, and only those reach Python, through the callables
``proximity_table.install_pass`` registers (``_run`` / ``_finish_old_way``,
unchanged in meaning). Since Stage 11+12 Task B3 the BUILD and the table are
C's too (read back with ``_h.proximity_table_rows()``). The pass pushes NO
native context around them (controller ruling, 8c.3): the old Python pass
was not a Stage 4 exit DRIVER, so the frames a reported row enters stay
"plain".

THE PIN. 300 quiet (check, watched object) pairs, the table built: a pass
makes no Python call of any kind -- ``sys.setprofile`` sees nothing between
the entry's ``c_call`` and its ``c_return``.
"""
from __future__ import annotations

import gc
import sys
import weakref

import _dauntless_host as _h
import pytest

import App
from engine.appc import planet, proximity_table
from engine.appc.ai import ProximityCheck_Create
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass
from engine.appc.sets import (SetClass_Create, SetManager,
                              register_current_manager)

N_CHECKS = 30
N_WATCHED = 10          # 30 x 10 = 300 pairs


class _Own(ObjectClass):
    """Answers GetWorldLocation itself: the store cannot test it (an
    `_ALWAYS` row)."""

    def __init__(self, xyz):
        super().__init__()
        self._own = list(xyz)

    def GetWorldLocation(self):
        return TGPoint3(*self._own)


@pytest.fixture
def manager(monkeypatch):
    old = App.g_kSetManager
    m = SetManager()
    monkeypatch.setattr(App, "g_kSetManager", m)
    register_current_manager(m)
    proximity_table.reset()
    yield m
    proximity_table.reset()
    proximity_table.install_pass()
    register_current_manager(old)


@pytest.fixture
def fires(monkeypatch):
    out = []
    monkeypatch.setattr(
        App.g_kEventManager, "AddEvent",
        lambda evt: out.append((evt.GetProximityCheck(), evt.GetObject()))
        if hasattr(evt, "GetProximityCheck") else None)
    return out


def _body(s, name, x, y=0.0, cls=ObjectClass):
    b = cls() if cls is ObjectClass else cls((x, y, 0.0))
    if cls is ObjectClass:
        b.SetTranslateXYZ(x, y, 0.0)
    s.AddObjectToSet(b, name)
    return b


def _check(s, anchor, watched, radius, tt=0):
    c = ProximityCheck_Create(900)
    c.SetRadius(radius)
    s.GetProximityManager().AddObject(c)
    anchor.AttachObject(c)
    for w in watched:
        c.AddObjectToCheckList(w, tt)
    return c


def _quiet_scene(m):
    """N_CHECKS anchors, each watching the same N_WATCHED far bodies with
    radius 10 and TT_INSIDE: nothing is ever inside."""
    s = SetClass_Create()
    m.AddSet(s, "Quiet")
    watched = [_body(s, "W%d" % i, 10000.0 + 100.0 * i) for i in range(N_WATCHED)]
    anchors = [_body(s, "A%d" % i, 0.0, 100.0 * i) for i in range(N_CHECKS)]
    checks = [_check(s, a, watched, 10.0) for a in anchors]
    return s, checks


# -- the C entry ----------------------------------------------------------------

def test_the_loop_call_is_the_c_entry():
    assert planet.evaluate_proximity_checks is _h.proximity_pass


def test_a_quiet_pass_makes_no_python_call(manager, fires):
    _quiet_scene(manager)
    planet.evaluate_proximity_checks()              # builds the table
    t = proximity_table.reusable_table()
    rows = _h.proximity_table_rows()
    assert t is not None and len(rows) == N_CHECKS * N_WATCHED
    assert {r[5] for r in rows} == {proximity_table._WANT_INSIDE}
    always = _h.proximity_always_rows()
    events = []

    def prof(frame, event, arg):
        events.append((event, getattr(arg, "__name__", None)
                       if event.startswith("c_") else frame.f_code.co_name))
    sys.setprofile(prof)
    try:
        for _ in range(3):
            planet.evaluate_proximity_checks()
    finally:
        sys.setprofile(None)
    inner = [e for e in events
             if e not in (("c_call", "proximity_pass"),
                          ("c_return", "proximity_pass"))]
    assert inner[-1:] == [("c_call", "setprofile")]
    assert inner[:-1] == []
    assert fires == []
    assert _h.proximity_always_rows() == always
    assert proximity_table.reusable_table() == t      # never rebuilt


def test_reported_rows_run_through_the_installed_callables(manager, fires):
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a, b = _body(s, "A", 0.0), _body(s, "B", 5.0)
    c = _check(s, a, [b], 10.0)
    seen = []

    def run(check, obj, anchor):
        seen.append(("run", check is c, obj is b, anchor,
                     _h.native_context()))
        return proximity_table._run(check, obj, anchor)
    proximity_table.install_pass()
    _h.proximity_install(run, proximity_table._finish_old_way)
    try:
        planet.evaluate_proximity_checks()
    finally:
        proximity_table.install_pass()
    # No native context (controller ruling, 8c.3): the old Python pass was
    # not a Stage 4 exit DRIVER, so what a reported row runs stays "plain"
    # there; "delivery" is the timers' and TimeSlice's (8a / 8b).
    assert seen == [("run", True, True, None, None)]
    assert fires == [(c, b)]


def test_an_epoch_move_in_a_handler_finishes_through_the_installed_finish(
        manager, monkeypatch):
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a, b, d = _body(s, "A", 0.0), _body(s, "B", 5.0), _body(s, "D", 6.0)
    c1 = _check(s, a, [b], 10.0)
    c2 = _check(s, a, [d], 10.0)
    planet.evaluate_proximity_checks()          # builds; fires both
    got, finished = [], []

    def add_event(evt):
        if not hasattr(evt, "GetProximityCheck"):
            return
        got.append(evt.GetProximityCheck())
        if evt.GetProximityCheck() is c1:
            c1.SetRadius(11.0)                  # a door: the epoch moves
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)

    def finish(check, obj, anchor, rest, checks, ci, later_sets):
        finished.append((check is c1, obj is b, anchor, list(rest),
                         checks is s.GetProximityManager()._proximity_checks,
                         ci, list(later_sets), _h.native_context()))
        return proximity_table._finish_old_way(check, obj, anchor, rest,
                                               checks, ci, later_sets)
    _h.proximity_install(proximity_table._run, finish)
    try:
        planet.evaluate_proximity_checks()
    finally:
        proximity_table.install_pass()
    assert finished == [(True, True, None, [], True, 0, [], None)]
    assert got == [c1, c2]


def test_the_build_reads_the_managers_set_dict(manager):
    """Since B3 the build is C's: it walks App.g_kSetManager's sets in their
    dict order (each with its manager's check list) and the next pass
    reuses it."""
    s, checks = _quiet_scene(manager)
    other = SetClass_Create()
    manager.AddSet(other, "Other")
    builds = _h.proximity_builds()
    planet.evaluate_proximity_checks()
    planet.evaluate_proximity_checks()
    assert _h.proximity_builds() == builds + 1
    serial, levels = _h.proximity_table_levels()
    assert serial == proximity_table.reusable_table()
    assert [lv[0] for lv in levels] == [s, other]
    assert levels[0][1] is s.GetProximityManager()._proximity_checks
    assert [c for c, _a in levels[0][1]] == checks


def test_a_build_that_raises_holds_no_table(manager):
    """A read the build makes raises (here a radius `*` refuses): the pass
    raises it, no table is held, and the next pass after the fix builds."""
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a, b = _body(s, "A", 0.0), _body(s, "B", 5.0)
    c = _check(s, a, [b], 10.0)
    c.__dict__["_proximity_radius"] = "far"     # behind the door: no touch
    proximity_table.reset()
    with pytest.raises(TypeError):
        planet.evaluate_proximity_checks()
    assert _h.proximity_table_rows() is None
    c.SetRadius(10.0)
    planet.evaluate_proximity_checks()
    assert len(_h.proximity_table_rows()) == 1


def test_a_malformed_transform_slot_is_refused(manager):
    """An object whose `_xform` is not an (index, generation) pair: the
    build refuses it (ValueError), as the deleted Python's buffer check did
    at proximity_set_table."""
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a, b = _body(s, "A", 0.0), _body(s, "B", 5.0)
    _check(s, a, [b], 10.0)
    real = b.__dict__["_xform"]
    b.__dict__["_xform"] = tuple(real) + (0,)
    try:
        with pytest.raises(ValueError):
            planet.evaluate_proximity_checks()
    finally:
        b.__dict__["_xform"] = real


def test_a_manager_with_no_set_dict_is_a_type_error(monkeypatch):
    class _NotASetManager:
        _sets = {}
    monkeypatch.setattr(App, "g_kSetManager", _NotASetManager())
    with pytest.raises(TypeError):
        planet.evaluate_proximity_checks()


def test_a_handler_raise_propagates(manager, monkeypatch):
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a, b = _body(s, "A", 0.0), _body(s, "B", 5.0)
    _check(s, a, [b], 10.0)

    class _Boom(Exception):
        pass

    def add_event(evt):
        raise _Boom()
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)
    with pytest.raises(_Boom):
        planet.evaluate_proximity_checks()
    assert _h.native_context() is None


def test_always_rows_are_counted(manager, fires):
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a = _body(s, "A", 0.0)
    own = _body(s, "O", 1000.0, cls=_Own)
    far = _body(s, "F", 1000.0)
    _check(s, a, [own, far], 10.0)
    was = _h.proximity_always_rows()
    planet.evaluate_proximity_checks()
    planet.evaluate_proximity_checks()
    assert _h.proximity_always_rows() == was + 2
    assert fires == []


def test_a_touch_releases_the_held_table(manager):
    """A door drops the table C holds at once (8c.2's lifetime): the sets
    it held die with the door, not at the next pass."""
    s = SetClass_Create()
    manager.AddSet(s, "Gone")
    a, b = _body(s, "A", 0.0), _body(s, "B", 500.0)
    _check(s, a, [b], 10.0)
    planet.evaluate_proximity_checks()
    assert proximity_table.reusable_table() is not None
    ref = weakref.ref(s)
    manager.DeleteSet("Gone")
    del s, a, b
    assert proximity_table.reusable_table() is None
    gc.collect()
    assert ref() is None


def test_a_check_door_releases_both_holds_of_the_table(manager):
    """A check door (touch(): here RemoveObjectFromCheckList) drops the
    table C holds, so an object only the old table still lists dies at the
    door. (Until Stage 11+12 B3 proximity_table held the table too,
    retrigger's `_table`; there is one hold now, C's.) No trace row shows
    this (the differential's worlds keep their bodies to the end), so it is
    pinned here."""
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a = _body(s, "A", 0.0)

    class _Loose:
        """Not a TGObject (no id registry holds it) and in no set: only
        c's check list and the table list it (an `_ALWAYS` row)."""

        def GetWorldLocation(self):
            return TGPoint3(500.0, 0.0, 0.0)
    loose = _Loose()
    c = _check(s, a, [loose], 10.0)
    planet.evaluate_proximity_checks()
    rows = _h.proximity_table_rows()
    assert proximity_table.reusable_table() is not None
    assert any(r[1] is loose for r in rows)
    del rows
    ref = weakref.ref(loose)
    c.RemoveObjectFromCheckList(loose)      # a door: touch()
    del loose
    gc.collect()
    assert proximity_table.reusable_table() is None
    assert _h.proximity_table_rows() is None
    assert ref() is None


def test_a_pass_run_from_inside_a_handler_is_safe(manager, monkeypatch):
    """Re-entrancy: a handler that runs a whole pass (nothing in the engine
    does; the loop must still hold its own references). The inner pass runs
    every row; the outer one then goes on from k + 1, as the Python loop
    did (level-triggered: both rows fire again)."""
    s = SetClass_Create()
    manager.AddSet(s, "S")
    a, b, d = _body(s, "A", 0.0), _body(s, "B", 5.0), _body(s, "D", 6.0)
    c1 = _check(s, a, [b], 10.0)
    c2 = _check(s, a, [d], 10.0)
    planet.evaluate_proximity_checks()
    got = []

    def add_event(evt):
        if not hasattr(evt, "GetProximityCheck"):
            return
        got.append(evt.GetProximityCheck())
        if len(got) == 1:
            planet.evaluate_proximity_checks()
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)
    planet.evaluate_proximity_checks()
    assert got == [c1, c1, c2, c2]
    assert _h.native_context() is None


# -- interpreter exit (8c.3 review L1) -------------------------------------------

_EXIT_SCRIPT = r'''
import gc
import os

import _dauntless_host as _h
import App
from engine.appc import planet, proximity_table
from engine.appc.ai import ProximityCheck_Create
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass
from engine.appc.sets import SetClass_Create


class Watched(ObjectClass):
    """Far away, and answers GetWorldLocation itself (an _ALWAYS row)."""

    def GetWorldLocation(self):
        return TGPoint3(1000.0, 0.0, 0.0)

    def __del__(self, _write=os.write):
        _write(1, b"WATCHED_DEL\n")


s = SetClass_Create()
App.g_kSetManager.AddSet(s, "S")
anchor = ObjectClass()
s.AddObjectToSet(anchor, "A")
c = ProximityCheck_Create(900)
c.SetRadius(10.0)
s.GetProximityManager().AddObject(c)
anchor.AttachObject(c)
w = Watched()
c.AddObjectToCheckList(w, 0)
planet.evaluate_proximity_checks()
assert proximity_table.reusable_table() is not None
rows = _h.proximity_table_rows()
assert any(r[1] is w for r in rows)
# Behind every door (no touch): the table is now the only holder of w.
c.__dict__["_check_objects"][:] = []
del w, rows
gc.collect()
os.write(1, b"BUILT\n")
'''


def test_the_held_table_is_released_at_interpreter_exit():
    """8c.3 review L1: C holds the last table in a static. At interpreter
    exit it is released while the interpreter is still alive (an atexit
    hook), so what only the table holds dies there, `__del__` included, as
    the 8c.2 module global `_table` did at module teardown."""
    import os
    import subprocess
    import textwrap
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root), str(root / "build" / "python")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(_EXIT_SCRIPT)],
                       cwd=root, env=env, capture_output=True, text=True,
                       timeout=300)
    assert r.returncode == 0, r.stderr[-4000:]
    lines = r.stdout.split()
    assert "BUILT" in lines, (r.stdout, r.stderr[-4000:])
    assert lines[lines.index("BUILT") + 1:] == ["WATCHED_DEL"], (
        r.stdout, r.stderr[-4000:])
