"""Ruling OVR-1 slice 1 (C runtime phase 2; Mark's option A, 2026-11-22):
native code ignores Python overrides. A patch, a subclass override or an
instance attribute of an App method changes Python callers only; the
native readers here read the C function (programme spec §3.2).

Covered here:
  * AUD-3: native_render_feed._glow_predicates_native no longer refuses a
    region subsystem whose class overrides (or whose base is patched in)
    IsDisabled / IsDestroyed / GetConditionPercentage / GetMaxCondition.
  * m1 (task-13-rereview): ai_teardown.tear_down's GetAI,
    native_subsystems._resync's four slot getters and
    native_combat._arriving_flag's GetWarpEngineSubsystem read the ship's
    C getters, never an override.
  * GetObjID: every native reader reads the one C function
    (object_ids.h obj_id: an App object's `_obj_id`, the SLOT getter's
    body), never an override.
(The planet rows and the R5 stage gates are pinned in their own files:
test_stage4c_k2_planet_rows.py and test_stage4d_*.py.)
"""
import pytest

import App
import _dauntless_host as _h
from engine.appc import native_combat as nc
from engine.appc import native_render_feed as nrf
from engine.appc import native_subsystems
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import SensorSubsystem, WarpEngineSubsystem
from engine.appc.weapon_subsystems import PhaserSystem

_C_GET_AI = ShipClass.__dict__["GetAI"]


# ── AUD-3: the glow controller's predicates gate ──────────────────────────

class _OddSensors(SensorSubsystem):
    def IsDisabled(self):
        return 1

    def GetConditionPercentage(self):
        return 0.0


class _OddPhasers(PhaserSystem):
    def IsDestroyed(self):
        return 1


@pytest.mark.parametrize("cls", [_OddSensors, _OddPhasers])
def test_a_region_subsystem_overriding_a_predicate_is_stepped_natively(cls):
    """The port reads the record: an override no longer sends the
    controller to the Python path. A Python caller still sees it."""
    sub = cls("S")
    assert nrf._glow_predicates_native(sub) is True
    assert sub.IsDisabled() == 1 or sub.IsDestroyed() == 1


@pytest.mark.parametrize("name", ["IsDisabled", "IsDestroyed",
                                  "GetConditionPercentage",
                                  "GetMaxCondition"])
def test_a_patch_of_a_predicate_is_not_looked_for(name, monkeypatch):
    from engine.appc.subsystems import ShipSubsystem
    monkeypatch.setattr(ShipSubsystem, name, lambda self: 7)
    sub = SensorSubsystem("S")
    assert nrf._glow_predicates_native(sub) is True
    assert getattr(sub, name)() == 7


# ── m1: the engine feeds of native state read the C getters ───────────────

def test_tear_down_releases_the_records_tree_whatever_get_ai_says():
    from engine.appc import ai_teardown
    from engine.appc.ai import PlainAI

    class _Liar(ShipClass):
        def GetAI(self):
            return None

    ship = _Liar()
    root = PlainAI(ship, "Root")
    ship.SetAI(root)
    assert ship.GetAI() is None and _C_GET_AI(ship) is root
    ai_teardown.tear_down(ship)
    assert _C_GET_AI(ship) is None


def test_the_resync_finds_the_slots_whatever_the_getters_say(monkeypatch):
    names = ("GetShieldSubsystem", "GetPowerSubsystem",
             "GetCloakingSubsystem", "GetRepairSubsystem")
    ship = App.ShipClass_Create()
    want = [ShipClass.__dict__[n](ship) for n in names]
    want = [s for s in want if s is not None]
    assert want
    for n in names:
        monkeypatch.setattr(ShipClass, n, lambda self: None)
    pushed = []
    monkeypatch.setattr(nc, "_push_all",
                        lambda o, h, owned=True: pushed.append(o))
    native_subsystems._resync([_h.handle_of(ship)])
    for sub in want:
        assert sub in pushed, type(sub).__name__
    assert ship.GetShieldSubsystem() is None


def test_the_arriving_flag_reads_the_warp_engine_slot():
    from engine.appc.subsystems import _DewarpDrive

    class _NoWarp(ShipClass):
        def GetWarpEngineSubsystem(self):
            return None

    ship = _NoWarp()
    warp = WarpEngineSubsystem("Warp")
    ship.SetWarpEngineSubsystem(warp)
    warp._dewarp_drive = _DewarpDrive(TGPoint3(0.0, 0.0, 0.0),
                                      TGPoint3(1.0, 0.0, 0.0),
                                      TGMatrix3().MakeIdentity())
    assert nc._arriving_flag(ship) == 1
    assert ship.GetWarpEngineSubsystem() is None


# ── GetObjID: the one C function ──────────────────────────────────────────

class _OtherId:
    """A GetObjID override answering an id no object has."""

    def GetObjID(self):
        return -12345


def test_add_timer_keys_the_timer_by_its_own_id():
    from engine.appc.timers import TGTimer
    timer = type("OddTimer", (_OtherId, TGTimer), {})()
    mgr = App.g_kTimerManager
    try:
        assert mgr.AddTimer(timer) == timer._obj_id
    finally:
        mgr.RemoveTimer(timer)
    assert timer.GetObjID() == -12345


def test_ids_register_keys_the_object_by_its_own_id():
    from engine.core import ids
    obj = type("OddShip", (_OtherId, ShipClass), {})()
    ids.register(obj)
    assert ids.get_object_by_id(obj._obj_id) is obj
    assert ids.registered(-12345) is None


def test_enable_collisions_with_names_the_peer_by_its_own_id(monkeypatch):
    from engine.appc import collision_state
    seen = []
    monkeypatch.setattr(collision_state, "set_collision_with",
                        lambda obj, peer_id, on: seen.append(peer_id))
    a = App.ShipClass_Create("A")
    b = type("OddShip", (_OtherId, ShipClass), {})()
    a.EnableCollisionsWith(b, 0)
    assert seen == [b._obj_id]


# ── F3 (OVR-1 fix round 1; Ruling OVR-16): a class-faking object ─────────

def _faked_planet():
    """A Mock(spec=Planet): `isinstance(m, Planet)` is True (its
    `__class__` says Planet), but it is no native object -- it has no
    record. Each App method answers a known value."""
    from unittest import mock
    from engine.appc.planet import Planet
    m = mock.Mock(spec=Planet)
    m.GetWorldLocation.return_value = TGPoint3(1.0, 2.0, 3.0)
    m.GetRadius.return_value = 5.0
    m.IsHidden.return_value = 1
    m.GetContainingSet.return_value = None
    return m


@pytest.mark.parametrize("getter, want", [
    ("k2_planet_location", (1.0, 2.0, 3.0)),
    ("k2_planet_world_radius", 5.0),
    ("k2_planet_hidden", True),
])
def test_a_class_faking_object_is_never_read_as_a_record(getter, want):
    """The planet rows' readers (getters_rosters.cc) read an ObjectClass's
    record through its C functions. An object that only CLAIMS the class
    (a `__class__` that says Planet, no native object behind it) must not
    reach those C reads (a record read from memory that is no record):
    the real type decides, so it takes the non-object path and its own
    methods answer."""
    m = _faked_planet()
    got = _h._test_getter_fast_path(m, getter)[0]
    assert got == want
    name = {"k2_planet_location": "GetWorldLocation",
            "k2_planet_world_radius": "GetRadius",
            "k2_planet_hidden": "IsHidden"}[getter]
    assert getattr(m, name).call_count == 1

