"""The subsystem family's deliveries, repair queue, cascade, defensive cloak
and tractor events are C (C runtime phase 2 Task 10; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§5.1, §5.2, §10; native/src/host/subsystem_deliveries.h).

Pins: every subsystem-family effect kind (the stage, cloak and damage kinds
a subsystem reports, and the tractor's two events) is delivered by its
native body, so ``effect_queue._DELIVER``'s slot is never called; no Python
delivery body is left on the classes or in the modules; the repair queue's
methods are C, keep ``_in_repair_queue`` true exactly while a subsystem is
queued, and refuse an off-main call first with nothing written; the hull
cascade's fire is C and calls the ship's C DestroySystem (Task 12 slice
3; seen through the death bodies' test seam) for each subsystem once; a native caller never calls
a patched private (the deleted ``_cloak_begin_effects``); the defensive
cloak decides a ship whose cloak class overrides a cloak method (no stock
gate: the step reads the record; tests/unit/test_stage4d_defensive_cloak.py).
"""
import threading

import pytest

import App
import _dauntless_host as _h
from tests.helpers import sub_members as _sm

from engine import dev_mode
from engine.appc import (defensive_cloak, effect_queue as eq,
                         subsystem_cascade, subsystems)
from engine.appc.properties import RepairSubsystemProperty
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (CloakingSubsystem, PowerSubsystem,
                                    PoweredSubsystem, RepairSubsystem,
                                    ShipSubsystem)
from tests.helpers import event_posts

#: The kinds whose bodies Task 10 moved to C.
NATIVE_KINDS = (eq.TRACTOR_STARTED, eq.TRACTOR_STOPPED, eq.SHIELD_CROSS,
                eq.BATTERY_CROSS, eq.BREACH, eq.DECLOAK, eq.CLOAK_DONE,
                eq.REPAIR_CANNOT, eq.REPAIR_DONE, eq.CLOAK_BEGIN,
                eq.DECLOAK_BEGIN, eq.DEF_LOG, eq.COND_WATCH,
                eq.SUBSYS_EVENT, eq.REPAIR_ADD)


def _events(monkeypatch):
    fired = []
    event_posts.intercept(monkeypatch, lambda evt: fired.append(evt))
    return fired


def _types(fired):
    return [e.GetEventType() for e in fired]


@pytest.mark.parametrize("kind", NATIVE_KINDS,
                         ids=lambda k: eq.KIND_NAMES[k])
def test_the_kinds_slot_says_it_is_delivered_natively(kind):
    with pytest.raises(RuntimeError, match="delivered natively"):
        eq._DELIVER[kind]()


def test_the_python_delivery_bodies_are_gone():
    gone = {
        ShipSubsystem: ("_auto_enqueue_for_repair", "_deliver_threshold_event",
                        "_fire_threshold_event"),
        PoweredSubsystem: ("_fire",),
        PowerSubsystem: ("_trigger_breach",),
        RepairSubsystem: ("_worked", "_fire_repair_event", "_discard"),
        CloakingSubsystem: ("_cloak_begin_effects", "_decloak_begin_effects",
                            "_fire", "_cloak_dev_log", "_stop_weapons",
                            "_play_cloak_sfx"),
    }
    for cls, names in gone.items():
        for name in names:
            assert name not in vars(cls), "%s.%s" % (cls.__name__, name)
    for name in ("_RepairQueueField", "_mark_queued", "_notify_key",
                 "_STOCK_DEFENSIVE_CLOAK", "_STOCK_DEFENSIVE_HULL",
                 "_STOCK_DEFENSIVE_POWER"):
        assert not hasattr(subsystems, name), name
    assert not hasattr(defensive_cloak, "deliver_log")
    assert not hasattr(defensive_cloak, "_dev_log")
    assert not hasattr(subsystem_cascade, "_fire")
    assert not hasattr(subsystem_cascade, "_destroy_broken_systems")
    for name in ("_tractor_event",):
        assert not hasattr(eq, name), name
    # The repair queue's state is the record's, never a class attribute.
    for klass in RepairSubsystem.__mro__:
        for name in ("_queue", "_cannot_complete_notified",
                     "_in_repair_queue"):
            assert name not in vars(klass), "%s.%s" % (klass.__name__, name)


@pytest.mark.parametrize("name", ("AddToRepairList", "AddSubsystem",
                                  "IsBeingRepaired", "HandleIncreasePriority",
                                  "_repair_queue", "_clear_repair_queue"))
def test_the_repair_queue_methods_are_c(name):
    assert type(vars(RepairSubsystem)[name]).__name__ == "method_descriptor"


def test_the_priority_handler_is_c():
    assert type(subsystems.HandleRepairPriorityEvent).__name__ == \
        "builtin_function_or_method"


# ── The repair queue ────────────────────────────────────────────────────────

def _bay(teams=2):
    bay = RepairSubsystem("Engineering")
    bay.SetMaxCondition(8000.0)
    prop = RepairSubsystemProperty("Engineering")
    prop.SetMaxRepairPoints(50.0)
    prop.SetNumRepairTeams(teams)
    bay.SetProperty(prop)
    return bay


def _damaged(name, condition=100.0):
    s = ShipSubsystem(name)
    s.SetMaxCondition(1000.0)
    s.SetCondition(condition)
    return s


def test_the_queued_flag_follows_membership():
    bay = _bay()
    a, b = _damaged("a"), _damaged("b")
    assert _sm.get(a, "_in_repair_queue") is False
    assert bay.AddToRepairList(a) == 1 and bay.AddToRepairList(b) == 1
    assert _sm.get(bay, "_queue") == (a, b)
    assert bay._repair_queue() == (a, b)
    assert _sm.get(a, "_in_repair_queue") is True
    bay.HandleIncreasePriority(a)          # active: demoted to the tail
    assert bay._repair_queue() == (b, a)
    assert _sm.get(a, "_in_repair_queue") is True
    bay._clear_repair_queue()
    assert bay._repair_queue() == ()
    assert _sm.get(a, "_in_repair_queue") is False
    assert _sm.get(b, "_in_repair_queue") is False


def test_repair_done_discards_and_unmarks(monkeypatch):
    fired = _events(monkeypatch)
    bay = _bay()
    a = _damaged("a")
    bay.AddToRepairList(a)
    eq.boundary()           # the damage kinds `a`'s writes queued
    fired.clear()
    eq.emit(eq.REPAIR_DONE, bay, a)
    eq.flush()
    assert bay._repair_queue() == ()
    assert _sm.get(a, "_in_repair_queue") is False
    assert _types(fired) == [App.ET_REPAIR_COMPLETED]
    assert fired[0].GetSource() is a and fired[0].GetObjPtr() is a


def test_an_off_main_add_is_refused_first_with_nothing_written():
    bay = _bay()
    a = _damaged("a")
    errors = []

    def off():
        for _ in range(2):
            try:
                bay.AddToRepairList(a)
            except RuntimeError as e:
                errors.append(str(e))
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 2, errors
    assert all("main thread only" in e and "nothing was written" in e
               for e in errors)
    assert bay._repair_queue() == ()
    assert _sm.get(a, "_in_repair_queue") is False


def test_the_priority_event_reaches_the_c_toggle():
    bay = _bay()
    subs = [_damaged("s%d" % i) for i in range(4)]
    for s in subs:
        bay.AddToRepairList(s)
    evt = App.TGObjPtrEvent_Create()
    evt.SetEventType(App.ET_REPAIR_INCREASE_PRIORITY)
    evt.SetDestination(bay)
    evt.SetObjPtr(subs[3])
    App.g_kEventManager.AddEvent(evt)
    assert bay._repair_queue()[0] is subs[3]


# ── Native callers never call a patched private ─────────────────────────────

def test_a_patched_private_is_not_what_start_cloaking_calls(monkeypatch):
    fired = _events(monkeypatch)
    ship = ShipClass()
    ship.SetName("Warbird")
    cloak = CloakingSubsystem("Cloak")
    ship.SetCloakingSubsystem(cloak)
    spy = []
    monkeypatch.setattr(CloakingSubsystem, "_cloak_begin_effects",
                        lambda self: spy.append(self), raising=False)
    cloak.StartCloaking()
    assert spy == []
    assert _types(fired) == [App.ET_CLOAK_BEGINNING]
    assert fired[0].GetSource() is ship and fired[0].GetDestination() is ship


def test_a_replaced_deliver_slot_is_not_called(monkeypatch):
    fired = _events(monkeypatch)
    ship = ShipClass()
    cloak = CloakingSubsystem("Cloak")
    ship.SetCloakingSubsystem(cloak)
    called = []
    table = list(eq._DELIVER)
    table[eq.CLOAK_DONE] = lambda *ops: called.append(ops)
    monkeypatch.setattr(eq, "_DELIVER", tuple(table))
    eq.emit(eq.CLOAK_DONE, cloak, True)
    eq.flush()
    assert called == []
    assert _types(fired) == [App.ET_CLOAK_COMPLETED]


def test_the_tractor_events_are_posted_natively(monkeypatch):
    from engine.appc.weapon_subsystems import TractorBeamSystem
    fired = _events(monkeypatch)
    ship = ShipClass()
    system = TractorBeamSystem("Tractors")
    eq.emit(eq.TRACTOR_STARTED, system, ship)
    eq.emit(eq.TRACTOR_STOPPED, system, ship)
    eq.flush()
    assert _types(fired) == [App.ET_TRACTOR_BEAM_STARTED_FIRING,
                             App.ET_TRACTOR_BEAM_STOPPED_FIRING]
    assert all(e.GetSource() is system and e.GetDestination() is ship
               for e in fired)


def test_the_defensive_trace_line_is_native(monkeypatch, capsys):
    # The --developer flag itself (the C read, dev_log.h; Ruling OVR-1
    # slice 4f): what dev_mode.is_enabled reads too.
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    # Option A: a patch of dev_mode.is_enabled is not consulted.
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: False)
    ship = ShipClass()
    ship.SetName("Warbird 2")
    eq.emit(eq.DEF_LOG, ship, defensive_cloak.LOG_REPAIRED, 0.75)
    eq.emit(eq.DEF_LOG, ship, defensive_cloak.LOG_HIDE, 0.3)
    eq.flush()
    out = capsys.readouterr().out.splitlines()
    assert out == ["[cloak] Warbird 2 -> re-engaging (repaired 75%)",
                   "[cloak] Warbird 2 -> defensive hide (hull 30%)"]


# ── The hull cascade ────────────────────────────────────────────────────────

def test_the_cascade_destroys_every_subsystem_once_through_the_ship():
    from engine.appc.subsystems import HullSubsystem
    ship = ShipClass_Create("Cascade")
    ship.SetHull(HullSubsystem("Hull"))
    seen = []
    # The fire's destroy, seen through the death bodies' seam (its
    # DestroySystem is the C method since Task 12 slice 3; the real run is
    # tests/unit/test_native_death_check.py).
    _h._test_death_spy(lambda kind, s, sub: seen.append(sub))
    try:
        subsystem_cascade.schedule(ship)
        subsystem_cascade.advance(subsystem_cascade.CASCADE_DELAY + 0.1)
    finally:
        _h._test_death_spy(None)
    assert seen[0] is ship.GetHull()
    assert seen[1] is ship.GetPowerSubsystem()
    assert len(seen) == len({id(s) for s in seen})
    assert ship.GetSensorSubsystem() in seen
    assert subsystem_cascade.entries() == []


def test_the_cascade_honours_destroy_broken_systems_off():
    ship = ShipClass_Create("Derelict")
    ship.SetDestroyBrokenSystems(0)
    subsystem_cascade.schedule(ship)
    assert subsystem_cascade.entries() == []


# ── The parked bay: no stale handle survives a reset ────────────────────────

def test_a_parked_bay_keeps_no_handle_and_rederives_its_queue():
    """Parking (a reset that frees the rows) turns the queue's handles into
    kept members and the notified set into queue positions; registering the
    rows again re-derives both, with the NEW handles, so no stale handle
    survives the reset (Task 10; subsystem_members.h SubsystemRepair)."""
    from engine.appc import native_combat
    bay = _bay()
    a, b = _damaged("a"), _damaged("b")
    bay.AddToRepairList(a)
    bay.AddToRepairList(b)
    _sm.put(bay, _cannot_complete_notified={_h.handle_of(b)})
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    # Parked: the members still read, through the keep; no handle is held.
    assert _h.handle_of(bay) is None
    assert bay._repair_queue() == (a, b)
    assert _sm.get(bay, "_cannot_complete_notified") == frozenset()
    assert _sm.get(a, "_in_repair_queue") is True
    native_combat.register(a, "Subsystem")
    native_combat.register(b, "Subsystem")
    native_combat.register(bay, "Subsystem")
    new = (_h.handle_of(a), _h.handle_of(b))
    assert None not in new
    row = _h.combat_dump(_h.handle_of(bay))
    assert row["_queue"] == list(new)
    assert sorted(row["_cannot_complete_notified"]) == [new[1]]
    assert bay._repair_queue() == (a, b)
    assert bay.IsBeingRepaired(a) == 1


def test_a_cloak_event_marks_the_contact_list_dirty_first(monkeypatch):
    """Every cloak event (here CLOAK_DONE's) marks the player's contact list
    dirty before its post (the deleted CloakingSubsystem._fire)."""
    from engine.appc import contact_refresh
    order = []
    monkeypatch.setattr(contact_refresh, "mark_dirty",
                        lambda why: order.append(("dirty", why)))
    event_posts.intercept(
        monkeypatch, lambda evt: order.append(("post", evt.GetEventType())))
    ship = ShipClass()
    cloak = CloakingSubsystem("Cloak")
    ship.SetCloakingSubsystem(cloak)
    eq.emit(eq.CLOAK_DONE, cloak, False)
    eq.flush(boundary=False)
    assert order == [("dirty", "cloak"), ("post", App.ET_DECLOAK_COMPLETED)]
