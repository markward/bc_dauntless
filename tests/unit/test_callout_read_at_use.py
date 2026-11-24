"""Native callouts read their module attribute at USE (checkpoint A sweep
A5b, END-1b / R-t8-5).

native/src/host/callout.h is the one helper the native bodies use to reach
a Python module by name (`module.attr`, `module.fn(*args)`). It may skip
the import machinery on a sys.modules hit and keep the names interned, but
it must never hold an attribute's VALUE: a test (or a mod) that rebinds the
attribute after a first call expects the next call to see the new one, and
a module replaced in sys.modules is the one found.

Two bodies stand for every user: ShipSubsystem.GetObjType (a call_mod of
subsystem_types.ct_for_subsystem) and DamageableObject.IsDying (a mod_attr
of objects.DYING_THRESHOLD).
"""
import sys
import types

import pytest

import App
from engine.appc import objects
from engine.appc import subsystem_types
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import HullSubsystem
from tests.helpers import obj_members


@pytest.fixture(autouse=True)
def _isolate_app_state():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


def _hull():
    ship = ShipClass_Create("Test")
    hull = HullSubsystem("Hull")
    ship.SetHull(hull)
    return hull


def test_a_function_patched_after_first_use_is_the_one_called(monkeypatch):
    hull = _hull()
    first = hull.GetObjType()
    assert first == subsystem_types.ct_for_subsystem(hull)
    seen = []
    monkeypatch.setattr(subsystem_types, "ct_for_subsystem",
                        lambda s: seen.append(s) or 12345)
    assert hull.GetObjType() == 12345
    assert seen == [hull]
    monkeypatch.undo()
    assert hull.GetObjType() == first


def test_a_constant_patched_after_first_use_is_the_one_read(monkeypatch):
    s = ShipClass()
    obj_members.put(s, _life_time=7.0)
    monkeypatch.setattr(objects, "DYING_THRESHOLD", 5.0)
    assert s.IsDying() == 0
    monkeypatch.setattr(objects, "DYING_THRESHOLD", 10.0)
    assert s.IsDying() == 1
    monkeypatch.setattr(objects, "DYING_THRESHOLD", 5.0)
    assert s.IsDying() == 0


def test_a_module_replaced_in_sys_modules_is_the_one_found(monkeypatch):
    hull = _hull()
    hull.GetObjType()
    fake = types.ModuleType(subsystem_types.__name__)
    fake.ct_for_subsystem = lambda s: "fake"
    monkeypatch.setitem(sys.modules, subsystem_types.__name__, fake)
    assert hull.GetObjType() == "fake"


def test_a_none_entry_in_sys_modules_is_the_import_error(monkeypatch):
    """PyImport_ImportModule's outcome, kept: a module blocked by a None
    entry (the interpreter's shutdown state) raises ModuleNotFoundError,
    never an AttributeError on None."""
    hull = _hull()
    hull.GetObjType()
    monkeypatch.setitem(sys.modules, subsystem_types.__name__, None)
    with pytest.raises(ModuleNotFoundError, match="None in sys.modules"):
        hull.GetObjType()
