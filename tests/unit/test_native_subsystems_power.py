"""The native power piece (phase 6 A1, Task 4; subsystem_step.h THE POWER
PIECE): the power plant's tick with its consumer pump, native only since
Task 8 (there is no Python copy), its breach and battery-watcher crossings
queued and delivered after the stage's walks (Stage 3a, spec §2). The
goldens pin it bit for bit; these pin the pieces of the contract one at a
time.
"""
from tests.helpers import watcher_members
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random

import App
import _dauntless_host as _h
import pytest

from engine.appc import properties, warp_core_breach
from engine.appc import native_combat as nc
from engine.appc import native_subsystems
from engine.appc.ship_iter import iter_non_rock_ships
from engine.appc.subsystems import PSM_BACKUP_ONLY
from engine.core import loop as game_loop
from tests.helpers import bc_assets, headless_mission
from tests.helpers import event_posts  # noqa: E402
from tests.helpers import ship_members

SHIPS = 3               # the player and two combat ships
_PLANT = ("_available_power", "_main_battery_power", "_backup_battery_power",
          "_main_conduit_current", "_backup_conduit_current",
          "_interval_elapsed", "_power_dispensed", "_power_wanted_total",
          "_breach_fired")
_CONSUMER = ("_power_wanted", "_power_received", "_efficiency",
             "_power_factor")


@pytest.fixture(autouse=True)
def _clean():
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    nc.reset()
    yield
    nc.reset()


def _world(mp):
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", "2")
    App.g_kTimerManager._time = 0.0
    random.seed(0)
    headless_mission.clear_in_flight()
    headless_mission.load("engine.dev_missions.combat_stress")
    nc.configure({})
    ships = list(iter_non_rock_ships())
    assert len(ships) == SHIPS
    return ships


def _tick(n=1):
    for _ in range(n):
        App.g_kTimerManager._time += game_loop.TICK_DELTA
        game_loop._update_ship_subsystems()


def _hex(v):
    return float(v).hex() if isinstance(v, float) else v


def _state(ships):
    """Every field the power piece writes, floats by hex (attribute reads:
    the rows own them, Stage 3a)."""
    rows = []
    for ship in ships:
        plant = ship.GetPowerSubsystem()
        rows.append([_hex(getattr(plant, n)) for n in _PLANT]
                    + [_hex(plant._main_battery_watcher.GetWatchedVariable()),
                       _hex(plant._backup_battery_watcher.GetWatchedVariable())])
        for c in ship_members.get(ship, "_powered_consumers"):
            rows.append([type(c).__name__]
                        + [_hex(getattr(c, n)) for n in _CONSUMER]
                        + [_hex(_sm.get(c, '_backup_reserve', None))])
    return rows


def _no_skips():
    """Every piece ran: none was skipped (subsystem_step.h THE SKIPS)."""
    assert native_subsystems.skip_counts() == {}


def test_sdk_set_main_battery_power_reaches_the_native_step():
    """Review Focus 2: an SDK ``SetMainBatteryPower`` (DockWithStarbase,
    ShipScriptActions) is what the next native pump and recharge start
    from -- the setter pushes."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        native_subsystems.reset_counts()
        plant = ships[1].GetPowerSubsystem()
        _tick(20)
        # The SDK's own call (DockWithStarbase.py: pPower.Set...).
        plant.SetMainBatteryPower(123.0)
        _tick(1)
        after_one = _sm.get(plant, '_main_battery_power')
        row = nc._h.combat_dump(handle_of(plant))
        _tick(79)           # past the next interval
        counts = native_subsystems.counts()
    # The pump drew from the 123 the SDK set (not from the old battery).
    assert 0.0 <= after_one <= 123.0
    assert row["_main_battery_power"] == after_one
    assert counts["stages"] == 100
    _no_skips()


def test_template_set_power_output_pushes_to_every_ship_using_it():
    """Review Focus 2: a mission changing a SHARED PowerProperty template at
    runtime (one per ship class) changes every plant using it on the next
    interval: the setter pushes the template's one mirror row, which every
    plant's `_property` names."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        a, b = (s.GetPowerSubsystem() for s in ships[1:])
        prop = a.GetProperty()
        b.SetProperty(prop)             # the two now share a template
        for plant in (a, b):
            plant.SetMainBatteryPower(0.0)
            plant.SetBackupBatteryPower(0.0)
            _sm.put(plant, _interval_elapsed=0.0)
        native_subsystems.reset_counts()
        prop.SetPowerOutput(7.0)        # the template, once
        _tick(61)                       # one interval (61 x 1/60 >= 1.0)
        row = nc._h.combat_dump(handle_of(prop))
        elapsed = 0.0
        for _ in range(61):
            elapsed = elapsed + game_loop.TICK_DELTA
            if elapsed >= 1.0:
                break
        dispensed = [p.GetPowerDispensed() for p in (a, b)]
        batteries = [_sm.get(p, '_main_battery_power') + _sm.get(p, '_backup_battery_power')
                     for p in (a, b)]
    assert row["PowerOutput"] == 7.0 and row["power_props_ok"] == 1
    # Each plant recharged 7/s x its condition x the interval (full health
    # here) and nothing more: what it holds plus what it dispensed since.
    for held, out in zip(batteries, dispensed):
        assert 0.0 < held + out <= 7.0 * elapsed + 1e-9
    _no_skips()


def test_a_battery_crossing_is_delivered_after_the_walk():
    """A ConditionPowerBelow-style range check on the main battery watcher:
    the walk commits the value and queues the crossing; delivery fires the
    SDK event with the value it crossed to, and the handler's write to the
    NEXT ship lands (for that ship's next stage: spec §2.3)."""
    fired = []
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        plant = ships[0].GetPowerSubsystem()
        watcher = plant.GetMainBatteryWatcher()
        et = App.Game_GetNextEventType()
        evt = App.TGFloatEvent_Create()
        evt.SetEventType(et)
        evt.SetSource(plant)
        watcher.AddRangeCheck(0.5, App.FloatRangeWatcher.FRW_BOTH, evt)
        mgr = App.g_kEventManager
        orig = mgr.AddEvent
        nxt = ships[1].GetPowerSubsystem()
        seen = []

        def add_event(e, _orig=orig):
            if e.GetEventType() == et:
                fired.append(e.GetFloat())
                # A handler's write to the NEXT ship's plant.
                nxt.SetMainBatteryPower(1000.0)
                seen.append(_sm.get(nxt, '_main_battery_power'))
            return _orig(e)
        event_posts.observe(mp, add_event, mgr)
        native_subsystems.reset_counts()
        _tick(5)
        plant.SetMainBatteryPower(plant.GetMainBatteryLimit() * 0.5001)
        _tick(60)
        counts = native_subsystems.counts()
    assert fired, "the scene never crossed"
    # Each crossing carried a battery fraction, through 0.5.
    assert all(0.0 <= v <= 1.0 for v in fired), fired
    assert seen and all(v == 1000.0 for v in seen)
    assert counts["entries"] >= len(fired)
    _no_skips()


def test_a_breach_runs_trigger_breach_once():
    """A destroyed plant: the native piece latches ``_breach_fired`` and the
    queued BREACH delivers ``_trigger_breach`` (C since Task 12 slice 3:
    death_native.h NOTE_BREACH), once, and the ship's breach is armed."""
    noted = []
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        _h.effect_drain_set_delivery_log(
            lambda kind, ops: noted.append(
                (ops[0].GetParentShip().GetName(), ops[0].GetName()))
            if kind == "BREACH" else None)
        plant = ships[2].GetPowerSubsystem()
        _tick(3)
        plant.SetCondition(0.0)
        _tick(5)
        _h.effect_drain_set_delivery_log()
        from engine.appc import effect_queue
        effect_queue.boundary()          # the crossings' death check
        armed = warp_core_breach.armed()
    assert noted == [(ships[2].GetName(), plant.GetName())]
    assert armed == [ships[2]]
    assert _sm.get(plant, '_breach_fired') is True
    _no_skips()


def test_an_instance_power_mode_reaches_the_native_step():
    """POWER_MODE (and the other class constants the pump reads) is the
    subsystem record's member, written at init from the class's constant
    (T20 slice 20-NC); a test writes an instance's through the record's
    test-only raw write, and the native draw takes the instance's mode -- a backup-only consumer never
    touches the main battery or its conduit. Alone on its ship (the other
    consumers off or free), its draw shows as the backup's whole movement
    and none of the main's."""
    from engine.appc.properties import PowerProperty
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import PowerSubsystem, SensorSubsystem
    from tests.helpers.subsystem_stage import tick_subsystems
    nc.configure({})
    ship = ShipClass()
    ship.SetName("Backup Only")
    plant = PowerSubsystem("Warp Core")
    prop = PowerProperty("Warp Core")
    prop.SetPowerOutput(0.0)                # no recharge: pure draws
    prop.SetMainBatteryLimit(10000.0)
    prop.SetBackupBatteryLimit(10000.0)
    prop.SetMainConduitCapacity(1000.0)
    prop.SetBackupConduitCapacity(1000.0)
    plant.SetProperty(prop)
    plant.SetMainBatteryPower(5000.0)
    plant.SetBackupBatteryPower(5000.0)
    ship.SetPowerSubsystem(plant)
    sensors = SensorSubsystem("Sensors")
    sensors.SetNormalPowerPerSecond(60.0)
    sensors.TurnOn()
    ship.SetSensorSubsystem(sensors)
    _sm.put(sensors, POWER_MODE=PSM_BACKUP_ONLY)
    row = nc._h.combat_dump(handle_of(sensors))
    assert row["POWER_MODE"] == PSM_BACKUP_ONLY
    tick_subsystems([ship], game_loop.TICK_DELTA, ticks=60)   # budgets seeded
    main0, main_conduit0 = (_sm.get(plant, '_main_battery_power'),
                            _sm.get(plant, '_main_conduit_current'))
    backup0 = _sm.get(plant, '_backup_battery_power')
    for _ in range(70):
        tick_subsystems([ship], game_loop.TICK_DELTA)
        assert _sm.get(plant, '_main_battery_power') == main0
        assert _sm.get(plant, '_main_conduit_current') == main_conduit0
    assert _sm.get(plant, '_backup_battery_power') < backup0     # it drew from backup
    assert sensors.GetPowerPercentage() > 0.0
    _no_skips()


def test_native_pumps_and_a_battery_check_land_in_the_record():
    """What the native piece wrote back is the plant's record, and a check
    added to its battery watcher is counted there (their oracle was the
    deleted mirror audit, T20 slice 20-A; ruling T20-1 D6: the record read
    instead)."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        plant = ships[1].GetPowerSubsystem()
        sensors = ships[1].GetSensorSubsystem()
        battery0, conduit0, dispensed0, received0 = (
            _sm.get(plant, "_main_battery_power"),
            _sm.get(plant, "_main_conduit_current"),
            _sm.get(plant, "_power_dispensed"),
            _sm.get(sensors, "_power_received"))
        _tick(70)
        # the pump drew on the main battery through its conduit and handed
        # the draw to the consumers: each write is the record's, read
        # against its value before the ticks
        battery = _sm.get(plant, "_main_battery_power")
        dispensed = _sm.get(plant, "_power_dispensed")
        assert battery < battery0
        assert dispensed > dispensed0
        assert _sm.get(plant, "_main_conduit_current") > conduit0
        assert _sm.get(sensors, "_power_received") > received0
        watcher = plant.GetMainBatteryWatcher()
        watcher.AddRangeCheck(
            0.25, App.FloatRangeWatcher.FRW_BELOW, App.TGFloatEvent_Create())
        assert len(watcher_members.get(watcher)["checks"]) == 1
        _tick(5)
        assert watcher.GetWatchedVariable() == (
            plant.GetMainBatteryPower() / plant.GetMainBatteryLimit())


def test_the_power_setters_write_the_record_themselves():
    """C runtime phase 2 Task 7 retired the twin field lists (properties.
    _MIRRORED_FIELDS, native_combat.MIRRORED_PROPERTY_FIELDS) with the push:
    the template's C setter writes the record its plant reads."""
    assert not hasattr(properties, "_MIRRORED_FIELDS")
    assert not hasattr(nc, "MIRRORED_PROPERTY_FIELDS")
    prop = properties.PowerProperty("Plant")
    prop.SetPowerOutput(321.0)
    row = nc._h.combat_dump(handle_of(prop))
    assert (row["PowerOutput"], row["power_props_ok"]) == (321.0, 1)
