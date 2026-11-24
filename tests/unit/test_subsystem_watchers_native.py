"""A subsystem's watchers are native record state (C runtime phase 2 Task 10
fix round 1; native/src/host/subsystems_native.cc THE WATCHERS).

Pins: no watcher descriptor (CondWatcherField / ShieldWatchersField /
PowerWatcherField) or their Python adopt / push machinery is left, nor the
dead OwnedNotifiedSet; the generator's seven, the plant's two and the lazily
made condition watchers are made and adopted by C, their values and checks
the record's (the watcher keeps no `_value` copy); a write of an adopted
watcher off the main thread is refused first, nothing written; the parked
record carries the watcher state across a reset; a native delivery reads
the watcher from the subsystem's slot, never through an attribute.
"""
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import effect_queue as eq
from engine.appc import native_combat as nc
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.ships import ShipClass
from engine.appc.subsystems import (PowerSubsystem, ShieldSubsystem,
                                    ShipSubsystem)


def _row(sub):
    return _h.combat_dump(_h.handle_of(sub))


def test_the_python_watcher_machinery_is_gone():
    for name in ("CondWatcherField", "ShieldWatchersField",
                 "PowerWatcherField", "OwnedNotifiedSet", "push_cond_watch",
                 "push_shield_watch", "push_power_watch", "push_owned_watch",
                 "watcher_row_value", "cond_watch_row_value",
                 "set_watcher_row_value", "set_cond_watch_row_value",
                 "COND_WATCH_NONE", "_COND_WATCH_SLOTS"):
        assert not hasattr(nc, name), name
    for cls, names in ((ShipSubsystem, ("_condition_watcher",
                                        "_combined_watcher")),
                       (ShieldSubsystem, ("_shield_watchers",)),
                       (PowerSubsystem, ("_main_battery_watcher",
                                         "_backup_battery_watcher"))):
        for klass in cls.__mro__:
            for name in names:
                assert name not in vars(klass), (klass.__name__, name)


def test_the_generators_seven_are_adopted_and_the_record_owns_them():
    gen = ShieldSubsystem("Shields")
    ws = gen.__dict__["_shield_watchers"]
    assert len(ws) == 7 and all(type(w) is FloatRangeWatcher for w in ws)
    for i, w in enumerate(ws):
        assert w.__dict__["_watch_owner"] is gen
        assert w.__dict__["_watch_index"] == i
        assert "_value" not in w.__dict__
    row = _row(gen)
    assert row["shield_watch_ok"] == 1
    assert row["shield_watch_values"] == [0.0] * 7
    assert row["shield_watch_checks"] == [0.0] * 7
    ws[2]._update(0.25)
    assert _row(gen)["shield_watch_values"][2] == 0.25
    assert ws[2].GetWatchedVariable() == 0.25
    assert "_value" not in ws[2].__dict__
    cid = ws[2].AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, None)
    checks = _row(gen)["shield_watch_checks"]
    assert checks[:2] == [0.0, 0.0] and checks[2:5] == [1.0, 0.5, 2.0]
    ws[2].RemoveRangeCheck(cid)
    assert _row(gen)["shield_watch_checks"] == [0.0] * 7
    assert gen.GetShieldWatcher(2) is ws[2]


def test_a_generator_whose_list_is_not_seven_reads_ok_0():
    """A push over a `_shield_watchers` that is no list of seven writes
    shield_watch_ok 0 (the record's values kept), as any other unowned
    watcher does (checkpoint A sweep A6-1, 10f-M2)."""
    gen = ShieldSubsystem("Shields")
    ws = gen.__dict__["_shield_watchers"]
    ws[2]._update(0.25)
    assert _row(gen)["shield_watch_ok"] == 1
    for bad in (ws[:6], tuple(ws)):                       # six; no list
        gen.__dict__["_shield_watchers"] = ws
        cid = ws[2].AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, None)
        assert _row(gen)["shield_watch_ok"] == 1
        gen.__dict__["_shield_watchers"] = bad
        ws[2].RemoveRangeCheck(cid)
        row = _row(gen)
        assert row["shield_watch_ok"] == 0, type(bad)
        assert row["shield_watch_values"][2] == 0.25


def test_the_plants_two_are_adopted_and_the_record_owns_them():
    plant = PowerSubsystem("Warp Core")
    main = plant.GetMainBatteryWatcher()
    backup = plant.GetBackupBatteryWatcher()
    assert main is plant.__dict__["_main_battery_watcher"]
    assert (main.__dict__["_watch_index"], backup.__dict__["_watch_index"]) \
        == (0, 1)
    backup._update(0.75)
    assert _row(plant)["power_watch_values"] == [0.0, 0.75]
    assert "_value" not in backup.__dict__
    main.AddRangeCheck(0.25, FloatRangeWatcher.FRW_ABOVE, None)
    assert _row(plant)["power_watch_checks"] == [1.0, 0.25, 1.0, 0.0]


def test_a_condition_watcher_is_made_adopted_and_record_owned():
    sub = ShipSubsystem("Sensors")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(100.0)
    assert _row(sub)["cond_watch_checks"] == -2
    w = sub.GetConditionWatcher()
    assert sub.GetConditionWatcher() is w
    assert w.__dict__["_cond_owner"] is sub
    assert _row(sub)["cond_watch_checks"] == 0
    assert _row(sub)["cond_watch_value"] == 1.0
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, None)
    assert _row(sub)["cond_watch_checks"] == 1
    sub.SetCondition(25.0)          # the native chain commits the value
    assert w.GetWatchedVariable() == 0.25 == _row(sub)["cond_watch_value"]
    assert "_value" not in w.__dict__
    c = sub.GetCombinedPercentageWatcher()
    assert c is not w and _row(sub)["comb_watch_checks"] == 0


@pytest.mark.parametrize("write", ["add", "remove", "update", "value"])
def test_an_off_main_write_of_an_adopted_watcher_is_refused_first(write):
    gen = ShieldSubsystem("Shields")
    w = gen.__dict__["_shield_watchers"][1]
    cid = w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, None)
    before = (_row(gen), dict(w.__dict__["_checks"]))
    calls = {"add": lambda: w.AddRangeCheck(0.3, 1, None),
             "remove": lambda: w.RemoveRangeCheck(cid),
             "update": lambda: w._update(0.9),
             "value": lambda: setattr(w, "_value", 0.9)}
    errors = []

    def off():
        try:
            calls[write]()
        except RuntimeError as e:
            errors.append(str(e))
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and "nothing was written" in errors[0], errors
    assert (_row(gen), dict(w.__dict__["_checks"])) == before
    assert "_value" not in w.__dict__


def test_the_parked_record_carries_the_watcher_state():
    gen = ShieldSubsystem("Shields")
    sub = ShipSubsystem("Sensors")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(40.0)
    cw = sub.GetConditionWatcher()
    cw.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, None)
    ws = gen.__dict__["_shield_watchers"]
    ws[4]._update(0.5)
    ws[4].AddRangeCheck(0.25, FloatRangeWatcher.FRW_BELOW, None)
    want = _row(gen)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure()
    # Parked: the watchers still read their values, from the record.
    assert ws[4].GetWatchedVariable() == 0.5
    assert cw.GetWatchedVariable() == 0.4
    nc.register(gen, "Subsystem")
    nc.register(sub, "Subsystem")
    got = _row(gen)
    for key in ("shield_watch_ok", "shield_watch_values",
                "shield_watch_checks"):
        assert got[key] == want[key], key
    assert (_row(sub)["cond_watch_checks"],
            _row(sub)["cond_watch_value"]) == (1, 0.4)


def test_a_delivery_reads_the_watcher_slot_not_an_attribute(monkeypatch):
    """SHIELD_CROSS's C body reads the generator's `_shield_watchers` from
    its slot: a class attribute shadowing the name is not what it reads."""
    gen = ShieldSubsystem("Shields")
    ship = ShipClass()
    ship.SetShieldSubsystem(gen)
    w = gen.__dict__["_shield_watchers"][3]
    seen = []
    monkeypatch.setattr(FloatRangeWatcher, "_fire_crossed",
                        lambda self, old, new: seen.append(self))
    decoy = [FloatRangeWatcher() for _ in range(7)]
    monkeypatch.setattr(ShieldSubsystem, "_shield_watchers",
                        property(lambda self: decoy), raising=False)
    eq.emit(eq.SHIELD_CROSS, gen, 3, 0.6, 0.4)
    eq.flush(boundary=False)
    assert seen == [w]
