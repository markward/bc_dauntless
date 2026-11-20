"""The proximity epoch's doors (native App layer Stage 8, Task 8c.2).

The proximity pass reuses its pair table until the epoch moves (or
``App.g_kSetManager`` is replaced). The epoch lives in C
(``_h.proximity_epoch()`` / ``_h.proximity_touch()``), and every write that
can change which sets or which check lists the pass walks is a touch (spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
proximity-design.md section 3.3; our design):

* (i) every ``_SetDict`` write, on any owner, and the ``SetManager._sets``
  setter;
* (ii) ``SetClass.GetProximityManager``'s lazy creation, and any other
  write of a set's ``_proximity_manager`` (one property, so a raw write
  cannot skip it);
* (iii) the check-list, radius, anchor and registration writes (already
  touches; planet.py / ai.py).

A manager swap is not a write; the pass compares the set dict its table was
built from with the current manager's.
"""
from __future__ import annotations

import _dauntless_host as _h
import pytest

import App
from engine.appc import planet, proximity_table
from engine.appc.ai import ProximityCheck_Create
from engine.appc.objects import ObjectClass
from engine.appc.sets import (SetClass_Create, SetManager,
                              register_current_manager)


def test_touch_bumps_the_epoch():
    was = _h.proximity_epoch()
    assert isinstance(was, int)
    assert _h.proximity_touch() is None
    assert _h.proximity_epoch() == was + 1


# -- the doors ----------------------------------------------------------------

def test_proximity_table_touch_moves_the_c_epoch_and_drops_the_table():
    planet.evaluate_proximity_checks()          # C builds and holds a table
    assert _h.proximity_table_rows() is not None
    was = _h.proximity_epoch()
    proximity_table.touch()
    assert _h.proximity_epoch() == was + 1
    assert _h.proximity_table_rows() is None
    assert proximity_table.epoch() == _h.proximity_epoch()


def _mgr_with_sets(n=2):
    m = SetManager()
    sets = []
    for i in range(n):
        s = SetClass_Create()
        m.AddSet(s, "N%d" % i)
        sets.append(s)
    return m, sets


def _ior(d, other):
    d |= other


#: name -> f(manager, a new set): one _SetDict write (door i).
_DICT_WRITES = {
    "__setitem__": lambda m, s: m._sets.__setitem__("X", s),
    "overwrite": lambda m, s: m._sets.__setitem__("N0", s),
    "__delitem__": lambda m, s: m._sets.__delitem__("N0"),
    "pop": lambda m, s: m._sets.pop("N0"),
    "pop_missing_default": lambda m, s: m._sets.pop("absent", None),
    "popitem": lambda m, s: m._sets.popitem(),
    "clear": lambda m, s: m._sets.clear(),
    "update": lambda m, s: m._sets.update({"X": s}),
    "setdefault": lambda m, s: m._sets.setdefault("X", s),
    "__ior__": lambda m, s: _ior(m._sets, {"X": s}),
    "AddSet": lambda m, s: m.AddSet(s, "X"),
    "RemoveSet": lambda m, s: m.RemoveSet("N0"),
    "DeleteSet": lambda m, s: m.DeleteSet("N0"),
    "setter": lambda m, s: setattr(m, "_sets", {"X": s}),
    "setter_same_dict": lambda m, s: setattr(m, "_sets", m._sets),
}


@pytest.mark.parametrize("current", [True, False], ids=["current", "other"])
@pytest.mark.parametrize("door", sorted(_DICT_WRITES))
def test_every_set_dict_write_moves_the_epoch(monkeypatch, door, current):
    """Door (i), on any owner: the current manager's dict or another's."""
    m, _sets = _mgr_with_sets()
    if current:
        monkeypatch.setattr(App, "g_kSetManager", m)
    s = SetClass_Create()
    was = _h.proximity_epoch()
    _DICT_WRITES[door](m, s)
    assert _h.proximity_epoch() > was


def test_a_new_set_manager_assigns_through_the_setter():
    was = _h.proximity_epoch()
    SetManager()
    assert _h.proximity_epoch() > was


def test_get_proximity_manager_touches_when_it_creates_only():
    """Door (ii): the lazy creation; the next call creates nothing."""
    s = SetClass_Create()
    was = _h.proximity_epoch()
    pm = s.GetProximityManager()
    assert _h.proximity_epoch() == was + 1
    assert s.GetProximityManager() is pm
    assert _h.proximity_epoch() == was + 1


def test_the_lazy_creation_survives_interpreter_teardown(monkeypatch):
    """8c.2 review L2: at interpreter teardown this module's globals are
    cleared (``_h`` reads None) while a ConditionInRange.__del__ can still
    reach RemoveAndDelete -> GetProximityManager's lazy creation (a door).
    The door must not raise there (it would be "Exception ignored" noise);
    no pass runs again, so there is nothing to touch."""
    s = SetClass_Create()
    monkeypatch.setattr(proximity_table, "_h", None)
    pm = s.GetProximityManager()
    assert pm is not None
    proximity_table.touch()


def test_a_raw_manager_write_on_a_set_is_a_door():
    """`pset._proximity_manager = other_pm` (no engine writer; tests) is the
    same property as the lazy creation, so it cannot skip the epoch. Writing
    the manager a set already has changes nothing and does not touch (the
    `_anchor` property's rule)."""
    s = SetClass_Create()
    pm = s.GetProximityManager()
    other = planet.ProximityManager(s)
    was = _h.proximity_epoch()
    s._proximity_manager = other
    assert _h.proximity_epoch() == was + 1
    assert s.GetProximityManager() is other
    assert s.__dict__["_proximity_manager"] is other
    s._proximity_manager = other
    assert _h.proximity_epoch() == was + 1
    s._proximity_manager = None
    assert _h.proximity_epoch() == was + 2
    assert s.GetProximityManager() is not pm
    assert _h.proximity_epoch() == was + 3


#: Door (iii), already touches before 8c.2 (planet.py / ai.py).
_CHECK_WRITES = {
    "AddObject": lambda s, c, b: s.GetProximityManager().AddObject(c),
    "AddProximityCheck": lambda s, c, b:
        s.GetProximityManager().AddProximityCheck(c, b),
    "SetRadius": lambda s, c, b: c.SetRadius(12.0),
    "AddObjectToCheckList": lambda s, c, b: c.AddObjectToCheckList(b, 0),
    "anchor": lambda s, c, b: b.AttachObject(c),
    "RemoveAndDelete": lambda s, c, b: c.RemoveAndDelete(),
}


@pytest.mark.parametrize("door", sorted(_CHECK_WRITES))
def test_every_check_write_moves_the_epoch(door):
    s = SetClass_Create()
    s.GetProximityManager()
    b = ObjectClass()
    s.AddObjectToSet(b, "b")
    c = ProximityCheck_Create(900)
    was = _h.proximity_epoch()
    _CHECK_WRITES[door](s, c, b)
    assert _h.proximity_epoch() > was


# -- the pass: rebuilt on a door or a swap, and never because of its own build


class _Counted:
    """The builds since the fixture (C's count, Stage 11+12 B3: the build is
    C's), the manager asks (every SetClass.GetProximityManager call: the
    build's levels walk asks each set once) and the fires."""

    def __init__(self, monkeypatch):
        self.fires, self.asks = [], 0
        self._builds0 = _h.proximity_builds()
        from engine.appc.sets import SetClass
        real_get = SetClass.GetProximityManager

        def get_pm(pset):
            self.asks += 1
            return real_get(pset)
        monkeypatch.setattr(SetClass, "GetProximityManager", get_pm)
        monkeypatch.setattr(App.g_kEventManager, "AddEvent",
                            lambda evt: self.fires.append(
                                (evt.GetProximityCheck(), evt.GetObject()))
                            if hasattr(evt, "GetProximityCheck") else None)

    @property
    def builds(self):
        return _h.proximity_builds() - self._builds0


@pytest.fixture
def scene(monkeypatch):
    """M (current) with S0 (a check: B0 anchors, B1 100 away, radius 150,
    fires every pass) and S1 (no manager yet)."""
    old = App.g_kSetManager
    m = SetManager()
    monkeypatch.setattr(App, "g_kSetManager", m)
    register_current_manager(m)
    s0, s1 = SetClass_Create(), SetClass_Create()
    m.AddSet(s0, "S0")
    m.AddSet(s1, "S1")
    b0, b1 = ObjectClass(), ObjectClass()
    b1.SetTranslateXYZ(100.0, 0.0, 0.0)
    s0.AddObjectToSet(b0, "B0")
    s0.AddObjectToSet(b1, "B1")
    c = ProximityCheck_Create(900)
    c.SetRadius(150.0)
    s0.GetProximityManager().AddObject(c)
    b0.AttachObject(c)
    c.AddObjectToCheckList(b1, 0)
    proximity_table.reset()
    counted = _Counted(monkeypatch)
    yield m, (s0, s1), (b0, b1), c, counted
    proximity_table.reset()
    register_current_manager(old)   # before monkeypatch puts it back


def test_a_build_that_creates_managers_leaves_its_table_fresh(scene):
    """The build creates S1's manager (a door) and only then reads the
    epoch, so its own creation does not make the next pass rebuild."""
    _m, (_s0, s1), _b, _c, n = scene
    assert s1.__dict__.get("_proximity_manager") is None
    for _ in range(3):
        planet.evaluate_proximity_checks()
    assert s1.__dict__.get("_proximity_manager") is not None
    assert n.builds == 1
    assert len(n.fires) == 3


def test_a_quiet_pass_reads_no_levels(scene):
    """With the epoch the pass no longer keys its table per tick: after the
    build (which asks each of the two sets for its manager once), a pass
    walks no set and asks no manager."""
    *_rest, n = scene
    planet.evaluate_proximity_checks()
    assert (n.builds, n.asks) == (1, 2)
    planet.evaluate_proximity_checks()
    planet.evaluate_proximity_checks()
    assert (n.builds, n.asks) == (1, 2)


def test_a_door_between_passes_rebuilds_once(scene):
    m, *_rest, n = scene
    planet.evaluate_proximity_checks()
    m._sets["S2"] = SetClass_Create()
    planet.evaluate_proximity_checks()
    planet.evaluate_proximity_checks()
    assert n.builds == 2


def test_a_manager_swap_rebuilds_from_the_new_managers_dict(scene, monkeypatch):
    """Not a write: the pass compares the set dict its table was built from
    with App.g_kSetManager's, so even a swap to a manager holding the same
    sets in the same order (nothing the frozen key could see) rebuilds."""
    m, (s0, s1), (b0, b1), c, n = scene
    other = SetManager()
    other.AddSet(s0, "S0")
    other.AddSet(s1, "S1")
    empty = SetManager()
    planet.evaluate_proximity_checks()
    assert n.builds == 1
    assert proximity_table.reusable_table() is not None
    monkeypatch.setattr(App, "g_kSetManager", other)
    assert proximity_table.reusable_table() is None
    planet.evaluate_proximity_checks()
    assert n.builds == 2
    planet.evaluate_proximity_checks()
    assert n.builds == 2
    monkeypatch.setattr(App, "g_kSetManager", empty)
    n.fires.clear()
    planet.evaluate_proximity_checks()
    assert n.builds == 3 and n.fires == []
