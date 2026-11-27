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
    with pytest.raises(ModuleNotFoundError):
        hull.GetObjType()


# ── NoneEntry::kKeep: the older sys_module.h rule (callout.h) ───────────────
# The weapons and torpedoes helpers and sys_module.h return a None entry as
# the module, so the attribute read raises AttributeError (not the import's
# ModuleNotFoundError). Current behaviour, pinned per family; the control in
# each is the same call answering before the entry is poisoned.

def test_a_none_entry_is_an_attribute_error_for_a_weapons_caller(monkeypatch):
    """weapons_native.cc mattr: PulseWeapon.GetDamageScale reads
    weapon_subsystems.PULSE_DAMAGE_SCALE_BY_POWER_SETTING."""
    from engine.appc import weapon_subsystems as ws
    cannon = ws.PulseWeapon("Cannon")
    assert cannon.GetDamageScale() == \
        ws.PULSE_DAMAGE_SCALE_BY_POWER_SETTING[cannon.GetPowerSetting()]
    monkeypatch.setitem(sys.modules, ws.__name__, None)
    with pytest.raises(AttributeError) as e:
        cannon.GetDamageScale()
    assert not isinstance(e.value, ImportError)


def test_a_none_entry_is_an_attribute_error_for_a_torpedoes_caller(
        monkeypatch):
    """torpedoes_native.cc mcall: a torpedo given a radius bumps
    proximity_cache."""
    from engine.appc import proximity_cache
    from engine.appc.projectiles import Torpedo
    t = Torpedo()
    bumps = []
    real = proximity_cache.bump
    monkeypatch.setattr(proximity_cache, "bump",
                        lambda: bumps.append(1) or real())
    t.SetRadius(0.5)
    t.SetRadius(0.0)
    assert bumps == [1, 1]                  # the control: the call is made
    try:
        with monkeypatch.context() as mp:
            mp.setitem(sys.modules, proximity_cache.__name__, None)
            with pytest.raises(AttributeError):
                t.SetRadius(0.5)
    finally:
        t.SetRadius(0.0)                    # out of the sized set again
    assert len(bumps) == 3


def test_a_none_entry_is_an_attribute_error_for_a_sys_module_caller(
        monkeypatch):
    """sys_module.h: the chunks' tick reads debris_chunk.kMaxLiveChunks."""
    import _dauntless_host as _h
    from engine.appc import debris_chunk
    _h.chunks_tick(1.0 / 60.0)              # the control: it answers
    monkeypatch.setitem(sys.modules, debris_chunk.__name__, None)
    with pytest.raises(AttributeError):
        _h.chunks_tick(1.0 / 60.0)
