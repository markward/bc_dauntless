"""AB-2 for C runtime phase 2 Task 12's C state (checkpoint A sweep A10;
lookahead/prepass-slices-plan.md §2; Ruling CPA-17).

A write to that state from off the main thread (native_combat._MAIN_IDENT)
is refused, the thread check FIRST: RuntimeError naming the entry, before
any argument is converted or any record read, so nothing is written. The
entry works again once the main thread is back.

The F-5 paths stay queues (Ruling T20-3 F-5, CPA-17 OD-T1): DamageSystem,
SetCondition and SetMaxCondition are deferred to the main thread's drain as
before; DestroySystem and AddDamage are now deferred WHOLE (the condition
write, the destroyed flag, the hole and the hit together), in order.

Off the main thread is faked by moving `_MAIN_IDENT` (test_shuttle_offmain.py
`_off_main`): the C test reads it at each call."""
import contextlib
import threading

import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc


@contextlib.contextmanager
def _off_main(monkeypatch):
    """Inside: every thread is off the main one, this one included."""
    with monkeypatch.context() as mp:
        mp.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
        yield


def _refused(monkeypatch, name, args, readback):
    """`name(*args)` off the main thread: RuntimeError naming it, and
    `readback()` unchanged."""
    before = readback()
    with _off_main(monkeypatch):
        with pytest.raises(RuntimeError, match=name + ".*main thread"):
            getattr(_h, name)(*args)
    assert readback() == before, name


# ── breakup + severance (breakup_native.cc) ────────────────────────────────

BREAKUP_WRITERS = (
    "breakup_after_wear", "breakup_drain", "breakup_forget_instance",
    "breakup_on_severed_part", "severance_record_hit",
    "severance_destroy_subsystems_on_part", "severance_reset_ship",
    "severance_sever", "breakup_reset",
)


def _breakup_args(name, ship):
    from tests.unit.test_native_breakup import WING_HIT_MODEL
    return {
        "breakup_after_wear": (ship, None),
        "breakup_drain": (),
        "breakup_forget_instance": (11,),
        "breakup_on_severed_part": (object(), 77, (0.0, 0.0, 0.0)),
        "severance_record_hit": (ship, None, WING_HIT_MODEL, 30.0),
        "severance_destroy_subsystems_on_part": (ship, "left wing01"),
        "severance_reset_ship": (ship,),
        "severance_sever": (ship, None, "left wing01"),
        "breakup_reset": (),
    }[name]


@pytest.mark.parametrize("name", BREAKUP_WRITERS)
def test_breakup_and_severance_writers_refuse_off_main(monkeypatch, name):
    from engine.appc import hull_breakup, part_severance as ps
    from tests.unit.test_native_breakup import WING_HIT_MODEL, _Ship
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    ship = _Ship()
    try:
        ps.record_hit(ship, None, WING_HIT_MODEL, 210.0)   # a quarter announced

        def readback():
            return (_h.breakup_state(), ps.damage_on(ship, "left wing01"),
                    getattr(ship, "_parts_detached", None))
        assert readback()[0]["announced"]
        _refused(monkeypatch, name, _breakup_args(name, ship), readback)
        getattr(_h, name)(*_breakup_args(name, ship))     # main: it runs
    finally:
        ps.reset_ship(ship)
        hull_breakup.reset()


# ── the damage queues (damage_queues.cc) ───────────────────────────────────

DQ_WRITERS = (
    "dq_breach_arm", "dq_breach_advance", "dq_breach_detonate",
    "dq_breach_configure", "dq_vd_queue_body", "dq_vd_queue_world",
    "dq_vd_queue_scuff", "dq_vd_advance", "dq_vd_configure",
    "dq_set_plating", "dq_ib_queue", "dq_ib_advance", "dq_ib_configure",
    "dq_vd_clear_for", "dq_breach_reset", "dq_vd_reset", "dq_ib_reset",
)


def _dq_args(name, ship, sub):
    from engine.appc import internal_blast as ib
    from engine.appc import plating_dials as pd
    from engine.appc import visible_damage as vd
    from engine.appc import warp_core_breach as wcb
    from engine.appc.objects import DamageableObject
    return {
        "dq_breach_arm": (DamageableObject(),),
        "dq_breach_advance": (0.0,),
        "dq_breach_detonate": (DamageableObject(),),
        # The modules' own values (pushed at import): on main, unchanged.
        "dq_breach_configure": (
            wcb.BREACH_RADIUS_GU, list(wcb.CORE_RECORDS),
            wcb.CORE_RADIUS_SHIP_FRACTION, wcb.CORE_RADIUS_MIN_GU,
            wcb.CORE_RADIUS_MAX_GU, wcb.CORE_WEAR, wcb._INTERNAL),
        "dq_vd_queue_body": (ship, 1.0, 0.0, 0.0, 0.5, 300.0),
        "dq_vd_queue_world": (ship, 1.0, 0.0, 0.0, 0.5, 300.0),
        "dq_vd_queue_scuff": (ship, 1.0, 0.0, 0.0, 0.5, 1.0,
                              [1.0, 0.0, 0.0], 0.0),
        "dq_vd_advance": (0.0,),
        "dq_vd_configure": (
            vd.MAX_PENDING_AGE, vd.CARVE_BUDGET_MS, vd.NORMAL_PROBE_MARGIN_GU,
            vd.MIN_HOLE_RADIUS_GU, vd.ADD_DAMAGE_HOLE_SCALE_MIN,
            vd.ADD_DAMAGE_HOLE_SCALE_MAX, vd.ADD_DAMAGE_ROOM_FRACTION,
            vd.ADD_DAMAGE_BLOW_THROUGH_STRENGTH),
        "dq_set_plating": (pd._dials["breach_wear"],
                           pd._dials["deck_break_wear"] + 1.0),
        "dq_ib_queue": (ship, sub, 0.7),
        "dq_ib_advance": (0.0,),
        "dq_ib_configure": (
            ib.RADIUS_SCALE, ib.STRENGTH, ib.MAX_EXITS, ib.HOLE_K,
            ib.HOLE_MIN, ib.ADD_DAMAGE_MAX_HOLE_GU, ib.MAX_PENDING,
            ib.MAX_PENDING_AGE),
        "dq_vd_clear_for": (ship,),
        "dq_breach_reset": (),
        "dq_vd_reset": (),
        "dq_ib_reset": (),
    }[name]


@pytest.mark.parametrize("name", DQ_WRITERS)
def test_the_damage_queue_doors_refuse_off_main(monkeypatch, name):
    from engine.appc import plating_dials as pd
    from engine.appc.objects import DamageableObject
    ship, sub = DamageableObject(), DamageableObject()
    try:
        _h.dq_breach_arm(ship)
        _h.dq_vd_queue_body(ship, 1.0, 0.0, 0.0, 0.5, 300.0)
        _h.dq_ib_queue(ship, sub, 0.7)

        def readback():
            return (_h.dq_breach_rows(), _h.dq_vd_rows(), _h.dq_ib_rows(),
                    _h.dq_plating())
        _refused(monkeypatch, name, _dq_args(name, ship, sub), readback)
        getattr(_h, name)(*_dq_args(name, ship, sub))   # main: it runs
    finally:
        _h.dq_breach_reset()
        _h.dq_vd_reset()
        _h.dq_ib_reset()
        pd._mirror()


# ── the queues stay queues (F-5; CPA-17 OD-T1) ─────────────────────────────

def _real_ship():
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import HullSubsystem, SensorSubsystem
    ship = ShipClass_Create("OffMainQueue")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensor)
    return ship, sensor


QUEUED = {
    "DamageSystem": (lambda ship, sensor: ship.DamageSystem(sensor, 30.0),
                     lambda ship, sensor: sensor.GetCondition() == 70.0),
    "SetCondition": (lambda ship, sensor: sensor.SetCondition(40.0),
                     lambda ship, sensor: sensor.GetCondition() == 40.0),
    "SetMaxCondition": (lambda ship, sensor: sensor.SetMaxCondition(50.0),
                        lambda ship, sensor: sensor.GetMaxCondition() == 50.0),
}


@pytest.mark.parametrize("name", sorted(QUEUED))
def test_damage_system_destroy_system_and_conditions_still_queue_off_main(
        monkeypatch, name):
    """No refusal: the whole call is queued (counted `off_main`), the
    subsystem untouched until the drain, then applied there."""
    call, applied = QUEUED[name]
    nc.reset()
    ship, sensor = _real_ship()
    nc.configure({})
    before = (sensor.GetCondition(), sensor.GetMaxCondition(),
              sensor.IsDestroyed())
    off0 = nc.damage_python_calls()["off_main"]
    with _off_main(monkeypatch):
        call(ship, sensor)
    assert nc.damage_python_calls()["off_main"] == off0 + 1
    assert (sensor.GetCondition(), sensor.GetMaxCondition(),
            sensor.IsDestroyed()) == before
    nc.drain()
    assert applied(ship, sensor), name
    nc.reset()
