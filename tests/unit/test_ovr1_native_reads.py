"""Ruling OVR-1 slice 1 (C runtime phase 2; Mark's option A, 2026-11-22):
native code ignores Python overrides. A patch, a subclass override or an
instance attribute of an App method changes Python callers only; the
native readers here read the C function (programme spec §3.2).

Covered here:
  * AUD-3: native_render_feed._glow_predicates_native no longer refuses a
    region subsystem whose class overrides (or whose base is patched in)
    IsDisabled / IsDestroyed / GetConditionPercentage / GetMaxCondition.
  * m1 (task-13-rereview): ai_teardown.tear_down's GetAI and the arriving
    flag's GetWarpEngineSubsystem read the ship's C getters, never an
    override (native_subsystems._resync, whose four slot getters this also
    covered, is deleted: T20 slice 20-Xb X-5, note below).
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


def _native_glow(sub):
    """`sub` as the one glow region of a ship, stepped by the native glow
    controller (render_feed_glow_update): the ops it applied, less the
    instance id. Asserts the ship was stepped natively (registered, not
    handed back to its Python update)."""
    import types
    from tests.helpers import fake_instances
    ship = ShipClass()
    ship.SetName("Glow")
    if isinstance(sub, PhaserSystem):
        ship.SetPhaserSystem(sub)
    else:
        ship.SetSensorSubsystem(sub)
    iid = _h.create_instance(0)
    owner = fake_instances.make({ship: iid})
    ctrl = types.SimpleNamespace(
        _native_reg=None,
        _regions=[{"sub": sub, "idx": 0, "boost": False, "warp": False}])
    log = []
    nrf._op_log = log
    try:
        handed_back = nrf.glow({iid: ctrl}, None, 0.0, None, None)
    finally:
        nrf._op_log = None
        _h.render_feed_glow_forget(iid)
        del owner
        _h.destroy_instance(iid)
    assert handed_back == [] and ctrl._native_reg is True
    assert log and all(op[1] == iid for op in log), log
    return [(op[0],) + tuple(op[2:]) for op in log]


def _sensors(cls=SensorSubsystem):
    sub = cls("S")
    sub.SetMaxCondition(100.0)
    sub.SetDisabledPercentage(0.5)
    return sub


def test_the_native_glow_state_follows_a_really_disabled_subsystem():
    """The control for the pins below: the native glow state is not one
    constant. A subsystem whose RECORD is disabled dims its region."""
    healthy = _native_glow(_sensors())
    broken = _sensors()
    broken.SetCondition(10.0)
    assert broken.IsDisabled() == 1
    assert _native_glow(broken) != healthy


@pytest.mark.parametrize("cls,stock", [(_OddSensors, SensorSubsystem),
                                       (_OddPhasers, PhaserSystem)])
def test_a_region_subsystem_overriding_a_predicate_is_stepped_natively(
        cls, stock):
    """The port reads the record: an override no longer sends the
    controller to the Python path, and the native glow state is the one the
    record gives (the stock class's, healthy), not the override's. A Python
    caller still sees the override."""
    make = _sensors if stock is SensorSubsystem else (lambda c: c("S"))
    sub = make(cls)
    assert nrf._glow_predicates_native(sub) is True
    assert sub.IsDisabled() == 1 or sub.IsDestroyed() == 1
    assert _native_glow(sub) == _native_glow(make(stock))


#: Each predicate patched to an answer that, IF the native glow state read
#: it, would take the region out of "healthy": disabled, destroyed, no
#: condition left, a condition that is a vanishing fraction of its maximum.
#: (A value that still reads healthy could not fail the last assert.)
_FLIPPING = {"IsDisabled": 1, "IsDestroyed": 1,
             "GetConditionPercentage": 0.0, "GetMaxCondition": 1e9}


@pytest.mark.parametrize("name", sorted(_FLIPPING))
def test_a_patch_of_a_predicate_is_not_looked_for(name, monkeypatch):
    from engine.appc.subsystems import ShipSubsystem
    unpatched = _native_glow(_sensors())
    value = _FLIPPING[name]
    monkeypatch.setattr(ShipSubsystem, name, lambda self: value)
    sub = _sensors()
    assert nrf._glow_predicates_native(sub) is True
    assert getattr(sub, name)() == value
    # The native glow state is the record's, patch or no patch.
    assert _native_glow(sub) == unpatched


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


# (T20 slice 20-Xb X-5: the test of native_subsystems._resync's reads is
# retired with it; its cover is test_subsystem_stage_events.py::
# test_a_raise_out_of_the_walk_leaves_every_row_its_record.)

def test_the_arriving_flag_reads_the_warp_engine_slot():
    """The arriving flag (C since T20 slice 20-WE, travel_native.h
    arriving_flag) reads the ship's warp SLOT, never an override of
    GetWarpEngineSubsystem: pushed, the ship row's flag is 1."""
    from tests.helpers import sub_members

    class _NoWarp(ShipClass):
        def GetWarpEngineSubsystem(self):
            return None

    ship = _NoWarp()
    warp = WarpEngineSubsystem("Warp")
    ship.SetWarpEngineSubsystem(warp)
    sub_members.put(warp, _dewarp_drive=(0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                    + tuple(TGMatrix3().MakeIdentity().as_tuple()) + (0.0,))
    _h.warp_push_arriving(ship)
    assert _h.combat_dump(_h.handle_of(ship))["arriving"] == 1
    assert _h.warp_arriving_flag(ship) == 1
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


def test_enable_collisions_with_names_the_peer_by_its_own_id():
    # (Observed in the store since T20 slice 20-J: the door is C,
    # collision_doors.h, and calls no Python a spy could replace.)
    from engine.appc import collision_state
    a = App.ShipClass_Create("A")
    b = type("OddShip", (_OtherId, ShipClass), {})()
    assert b.GetObjID() != b._obj_id
    a.EnableCollisionsWith(b, 0)
    assert collision_state.disabled_ids(a) == frozenset((b._obj_id,))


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



def test_an_aggregate_deeper_than_the_port_reads_keeps_its_glow_on_python():
    """20-G5a review Y m-6 (T20 slice 20-Xb): the glow predicate's WEAPON
    branch. An aggregate (weapon kinds 1-7: a system) whose tree of child
    systems is deeper than 32 cannot be stepped by the port: False, the
    region's glow stays on Python; a shallow tree, and a leaf, can (True)."""
    from engine.appc import weapon_subsystems as ws
    nc.configure({})

    def chain(depth):
        root = node = ws.PhaserSystem("Phasers 0")
        for i in range(1, depth + 1):
            child = ws.PhaserSystem("Phasers %d" % i)
            node.AddChildSubsystem(child)
            node = child
        return root
    assert _h.weapon_kind_of_class(ws.PhaserSystem) in range(1, 8)
    assert nrf._glow_predicates_native(chain(3)) is True
    assert nrf._glow_predicates_native(chain(40)) is False
    assert nrf._glow_predicates_native(ws.PhaserBank("Bank")) is True
