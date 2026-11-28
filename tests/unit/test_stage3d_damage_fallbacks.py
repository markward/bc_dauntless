"""Native App layer Stage 3d Task 4 (spec 2026-11-14 §3.4, §4.4; our
design): a non-kernel damage call the native chain refuses is counted by
reason in native_combat.damage_python_calls(); a call made before
configure() raises (Stage 7a); SetMaxCondition has a native one-call path.
C runtime phase 2 Task 9 deleted the condition-setter fallbacks: a
condition write or SetMaxCondition has no Python body (a call made while
the reused context is installed takes a fresh one, counted nowhere); Task
12 deleted the hit's (combat._apply_hit), with its `class` and `by_design`
reasons."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from tests.helpers.hit_present_spy import stub_every_delivery, stub_hit_present  # noqa: E402
from engine.appc import combat
from engine.appc import effect_queue as eq
from engine.appc import native_combat as nc
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.math import TGPoint3
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import (HullSubsystem, SensorSubsystem,
                                    ShipSubsystem)
from tests.helpers.rowless import forget_row

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_apply_hit"),
    reason="native damage bindings not built")

# Stage 3e Task 6 moved `no_row` out: a row-less target is a refusal
# (damage_refusals()), not a Python body.
REASONS = {"unrepresentable": 0, "off_main": 0}


@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    eq.reset()
    yield
    nc.reset()
    eq.reset()


def _ship(name="Fallbacks"):
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensor)
    return ship, sensor


def _moved(key):
    want = dict(REASONS)
    want[key] = 1
    return want


def test_damage_python_calls_has_exactly_the_two_reasons():
    assert nc.damage_python_calls() == REASONS
    assert nc.damage_refusals() == {"no_row": 0}


def test_row_less_subsystem_condition_write_is_refused_and_counts():
    """Stage 3e Task 6: a condition write on a subsystem with no row does
    nothing (damage_refusals no_row), with no Python body."""
    _ship_, sensor = _ship()
    nc.configure({})
    forget_row(sensor)          # row-less via forget_rows (3e Task 6)
    assert handle_of(sensor) is None
    before = sensor.GetCondition()
    sensor.SetCondition(3.0)
    assert sensor.GetCondition() == before
    assert nc.damage_python_calls() == REASONS
    assert nc.damage_refusals() == {"no_row": 1}


def test_a_hit_on_a_non_ship_object_is_native(monkeypatch):
    """is_ship_class 0: the native hit takes it (C runtime phase 2 Task 12,
    THE SHIP RULES: it only reports itself), no reason counted."""
    rock = DamageableObject()
    nc.configure({})
    assert handle_of(rock) is not None
    hits0 = nc.damage_counts()["hits"]
    kinds = []
    with monkeypatch.context() as mp:
        stub_every_delivery(mp, lambda k, ops: kinds.append(eq.KIND_NAMES[k]))
        combat.apply_hit(rock, 10.0, TGPoint3(0.0, 1.0, 0.0), None,
                         bypass_shields=True)
        eq.boundary()
    assert kinds == ["HIT_PRESENT", "WEAPON_HIT"]
    assert nc.damage_counts()["hits"] == hits0 + 1
    assert nc.damage_python_calls() == REASONS


def test_a_hit_with_no_hit_point_raises_the_references_error():
    ship, sensor = _ship()
    nc.configure({})
    before = (ship.GetHull().GetCondition(), sensor.GetCondition())
    with pytest.raises(AttributeError):     # the reference's own error
        combat.apply_hit(ship, 10.0, None, None, bypass_shields=True)
    assert (ship.GetHull().GetCondition(), sensor.GetCondition()) == before
    assert nc.damage_python_calls() == REASONS


def test_a_call_while_the_context_is_in_use_takes_a_fresh_one():
    _ship_, sensor = _ship()
    nc.configure({})
    ctx = nc._dmg_context()
    prev = _h.combat_applier_install(ctx)
    try:
        sensor.SetCondition(30.0)
    finally:
        _h.combat_applier_install(prev)
    ctx[0].clear()
    assert sensor.GetCondition() == 30.0
    assert nc.damage_counts()["conditions"] == 1
    assert nc.damage_python_calls() == REASONS


def test_unconfigured_call_raises_with_no_python_body():
    """Stage 7a (spec §2.4): configure() runs before the first load, so a
    damage call before it raises; no Python body stands in."""
    nc._unconfigure()
    sensor = SensorSubsystem("Sensors")
    before = (sensor.GetCondition(), sensor.GetMaxCondition())
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        sensor.SetMaxCondition(50.0)
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        sensor.SetCondition(3.0)
    assert (sensor.GetCondition(), sensor.GetMaxCondition()) == before
    assert not nc._h.combat_live()
    assert nc.damage_python_calls() == REASONS


def test_damage_python_calls_reset_with_the_mission_counts():
    _ship_, sensor = _ship()
    nc.configure({})
    forget_row(sensor)          # row-less via forget_rows (3e Task 6)
    sensor.SetCondition(3.0)
    assert nc.damage_refusals()["no_row"] == 1
    nc.reset()
    assert nc.damage_python_calls() == REASONS
    assert nc.damage_refusals() == {"no_row": 0}


# ── Native SetMaxCondition (spec §3.4) ──────────────────────────────────────

def _row(sub, name):
    return _h.combat_dump(handle_of(sub))[name]


def _set_max_arm(monkeypatch):
    """A fresh sensor with both watchers handed out (a range check on the
    condition one), SetMaxCondition(500.0) after configure; returns the
    row's values (float.hex) and the delivered entries."""
    nc.reset()
    eq.reset()
    ship, sensor = _ship("SetMax")
    sensor.SetCondition(60.0)      # below max: a later raise of max moves
    nc.configure({})               # the percentage, not the condition
    w = sensor.GetConditionWatcher()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, None)
    sensor.GetCombinedPercentageWatcher()
    entries = []
    with monkeypatch.context() as mp:
        # Every delivery recorded, none run (native bodies included: the
        # drain's TEST-ONLY stub, C runtime phase 2 Task 10).
        stub_every_delivery(mp, lambda k, ops: entries.append(
            (eq.KIND_NAMES[k], tuple(
                o.hex() if isinstance(o, float) else
                (o.GetName() if hasattr(o, "GetName") else o)
                for o in ops))))
        sensor.SetMaxCondition(500.0)
        state = (_row(sensor, "_condition").hex(),
                 _row(sensor, "_max_condition").hex(),
                 sensor.GetCondition().hex(), sensor.GetMaxCondition().hex(),
                 _sm.get(sensor, '_threshold_state'),
                 sensor.GetConditionWatcher().GetWatchedVariable().hex(),
                 sensor.GetCombinedPercentageWatcher().GetWatchedVariable().hex())
        eq.boundary()
    return state, entries, nc.damage_python_calls()


def test_set_max_condition_native(monkeypatch):
    """The native chain alone (its Python reference, ShipSubsystem.
    _condition_changed, is deleted since C runtime phase 2 Task 9): the
    condition below max stays, the percentage moves, the watcher crosses."""
    nat, nat_entries, nat_reasons = _set_max_arm(monkeypatch)
    assert nat[0] == nat[2] == (60.0).hex()
    assert nat[1] == nat[3] == (500.0).hex()
    assert nat[5] == (60.0 / 500.0).hex() == nat[6]
    assert any(k == "COND_WATCH" for k, _ops in nat_entries), nat_entries
    assert nat_reasons == REASONS


def test_set_max_condition_seeds_the_condition_when_at_max():
    _ship_, sensor = _ship()
    nc.configure({})
    sensor.SetMaxCondition(250.0)
    assert _row(sensor, "_condition") == 250.0
    assert _row(sensor, "_max_condition") == 250.0
    assert nc.damage_python_calls() == REASONS


def test_set_max_condition_native_answers_true():
    _ship_, sensor = _ship()
    nc.configure({})
    assert nc.set_max_condition(sensor, 300.0) is True
    assert sensor.GetMaxCondition() == 300.0


def test_set_max_condition_row_less_is_refused_and_counts():
    """Stage 3e Task 6: SetMaxCondition on a subsystem with no row does
    nothing (damage_refusals no_row), with no Python body."""
    _ship_, sensor = _ship()
    nc.configure({})
    forget_row(sensor)          # row-less via forget_rows (3e Task 6)
    before = sensor.GetMaxCondition()
    sensor.SetMaxCondition(40.0)
    assert sensor.GetMaxCondition() == before
    assert nc.damage_python_calls() == REASONS
    assert nc.damage_refusals() == {"no_row": 1}


# ── Off-main calls are deferred to the drain (final review I1; our design) ──
#
# A damage call made on a thread other than the main one never touches the
# mirror there (a released compute may be writing the same rows): the whole
# call is queued for the main thread's drain, counted `off_main`, and its
# Python body does not run on the thread. The drain replays it: the same
# row state and the same delivered entries as the call made on the main
# thread.

def _call_set_condition(ship, sensor):
    sensor.SetCondition(10.0)


def _call_set_max_condition(ship, sensor):
    sensor.SetMaxCondition(5.0)


def _call_damage_system(ship, sensor):
    ship.DamageSystem(sensor, 90.0)


def _call_apply_hit(ship, sensor):
    combat.apply_hit(ship, 40.0, TGPoint3(0.0, 1.0, 0.0), None,
                     bypass_shields=True)


OFF_MAIN_CALLS = {
    "set_condition": _call_set_condition,
    "set_max_condition": _call_set_max_condition,
    "damage_system": _call_damage_system,
    "apply_hit": _call_apply_hit,
}


#: The entry kinds each call delivers (the threshold change of the probe:
#: SetCondition(10) disables the sensor, SUBSYS_EVENT).
OFF_MAIN_KINDS = {
    "set_condition": {"COND_WATCH", "SUBSYS_EVENT", "REPAIR_ADD"},
    "set_max_condition": {"COND_WATCH"},
    "damage_system": {"COND_WATCH", "SUBSYS_EVENT", "REPAIR_ADD"},
    "apply_hit": {"REPAIR_ADD", "HIT_PRESENT", "WEAPON_HIT"},
}


def _off_main_arm(monkeypatch, call, on_thread):
    """One arm: a fresh ship (sensor max 100, both watchers handed out, a
    range check on the condition one), `call` on the main thread or on a
    thread then the drain; the rows (float.hex), threshold states and the
    delivered entries, plus what the rows held before the drain."""
    import threading
    nc.reset()
    eq.reset()
    ship, sensor = _ship("OffMain")
    nc.configure({})
    w = sensor.GetConditionWatcher()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, None)
    sensor.GetCombinedPercentageWatcher()
    hull = ship.GetHull()

    def rows():
        return (_row(sensor, "_condition").hex(),
                _row(sensor, "_max_condition").hex(),
                _row(hull, "_condition").hex(),
                _sm.get(sensor, '_threshold_state'), _sm.get(hull, '_threshold_state'),
                sensor.IsDisabled(),
                sensor.GetConditionWatcher().GetWatchedVariable().hex(),
                sensor.GetCombinedPercentageWatcher().GetWatchedVariable().hex())
    entries = []
    with monkeypatch.context() as mp:
        # Every delivery recorded, none run (native bodies included: the
        # drain's TEST-ONLY stub, C runtime phase 2 Task 10).
        stub_every_delivery(mp, lambda k, ops: entries.append(
            (eq.KIND_NAMES[k], tuple(
                o.hex() if isinstance(o, float) else
                (o.GetName() if hasattr(o, "GetName") else o)
                for o in ops))))
        before = rows()
        if on_thread:
            err = []

            def run():
                try:
                    call(ship, sensor)
                except BaseException as e:      # surfaced on the main thread
                    err.append(e)
            t = threading.Thread(target=run)
            t.start()
            t.join()
            assert not err, err
            held = rows()
            nc.drain()
        else:
            call(ship, sensor)
            held = None
        state = rows()
        eq.boundary()
    return before, held, state, entries, nc.damage_python_calls()


@pytest.mark.parametrize("name", sorted(OFF_MAIN_CALLS))
def test_off_main_damage_call_is_deferred_to_the_drain(monkeypatch, name):
    call = OFF_MAIN_CALLS[name]
    _b, _h0, ref, ref_entries, ref_reasons = _off_main_arm(
        monkeypatch, call, on_thread=False)
    before, held, state, entries, reasons = _off_main_arm(
        monkeypatch, call, on_thread=True)
    assert ref_reasons == REASONS
    assert ref != before, "the call changes the rows"
    assert held == before, "nothing reached the mirror on the thread"
    assert state == ref
    assert entries == ref_entries
    assert {k for k, _ops in ref_entries} >= OFF_MAIN_KINDS[name], ref_entries
    assert reasons == _moved("off_main")


def test_an_off_main_hit_forgets_the_step_memo_only_on_the_main_thread(
        monkeypatch):
    """combat.apply_hit off the main thread defers the hit whole and forgets
    nothing there (the hygiene phase's Ruling H-4): the step memo's forget
    hooks (the native memo's clear among them, a writer of state K1 and K2
    read with the GIL released) run only at the drain's replay, on the
    main thread, on the way in and on the way out."""
    import threading
    from engine.core import step_memo
    main = threading.main_thread().ident
    calls = []

    def spy():
        calls.append("main" if threading.get_ident() == main else "off")
    step_memo.on_forget(spy)
    try:
        before, held, _state, _e, _r = _off_main_arm(
            monkeypatch, OFF_MAIN_CALLS["apply_hit"], on_thread=True)
    finally:
        step_memo._forget_hooks.remove(spy)
    assert held == before
    assert calls == ["main", "main"]


# ── A fresh context answering "in use" (T20 slice 20-Xb X-8, R-t9-3) ────────

@pytest.mark.parametrize("entry", ["set_condition", "damage_system",
                                   "set_max_condition"])
def test_a_fresh_context_reported_in_use_is_an_internal_error(monkeypatch,
                                                                entry):
    """The fast damage entry answering None twice (the reused context in
    use, then the FRESH one too: only a stand-in binding can do it) raises
    RuntimeError naming the entry, before the answer reaches _dmg_refused
    (it used to: `_dmg_python[None]`, a KeyError); nothing is counted."""
    nc.configure({})
    ship, sensor = _ship()
    calls = []
    binding = "combat_dmg_" + entry

    def in_use(*a):
        calls.append(a)
        return None
    monkeypatch.setattr(nc._h, binding, in_use)
    before = (dict(nc.damage_python_calls()), dict(nc.damage_refusals()))
    with pytest.raises(RuntimeError,
                       match=r"native_combat\.%s: the fresh damage context "
                             r"reported in use" % entry):
        if entry == "set_condition":
            nc.set_condition(sensor, 10.0, None, ship)
        elif entry == "damage_system":
            nc.damage_system(ship, sensor, 5.0)
        else:
            nc.set_max_condition(sensor, 50.0)
    assert len(calls) == 2
    assert (nc.damage_python_calls(), nc.damage_refusals()) == before
