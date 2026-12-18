"""TDD tests for EngPowerCtrl and EngPowerDisplay shims (Task 11)."""
from tests.helpers import obj_ids  # noqa: E402
import App
from engine.appc.subsystems import PoweredSubsystem


def test_bar_per_subsystem_and_refresh():
    ctrl = App.EngPowerCtrl_Create(200.0)
    assert App.EngPowerCtrl_GetPowerCtrl() is ctrl
    sensors = PoweredSubsystem("Sensor Array")
    sensors.SetNormalPowerPerSecond(100.0)
    bar = ctrl.GetBarForSubsystem(sensors)
    assert bar is not None
    assert ctrl.GetBarForSubsystem(sensors) is bar      # stable per subsystem
    assert ctrl.GetBarForSubsystem(None) is None
    sensors.SetPowerPercentageWanted(0.75)
    ctrl.Refresh()
    assert abs(bar.GetValue() - 0.75) < 1e-9


def test_display_create_calls_powerdisplay_init_safely():
    # No player exists in this test: Init must early-out without raising and
    # still register its ET_SET_PLAYER re-init handler.
    disp = App.EngPowerDisplay_Create(100.0, 200.0)
    assert App.EngPowerDisplay_GetPowerDisplay() is disp
    assert App.EngPowerDisplay_Cast(disp) is disp
    gauge = disp.CreateBatteryGauge(App.EngPowerDisplay.MAIN)
    assert gauge is not None


def test_eng_power_ctrl_cast():
    ctrl = App.EngPowerCtrl_Create(100.0)
    assert App.EngPowerCtrl_Cast(ctrl) is ctrl
    assert App.EngPowerCtrl_Cast(object()) is None


def test_eng_power_display_cast_rejects_non_display():
    disp = App.EngPowerDisplay_Create(50.0, 50.0)
    assert App.EngPowerDisplay_Cast(object()) is None
    assert App.EngPowerDisplay_Cast(disp) is disp


def test_display_constants():
    assert App.EngPowerDisplay.MAIN == 0
    assert App.EngPowerDisplay.BACKUP == 1
    assert App.EngPowerDisplay.WARP_CORE == 2


def test_display_get_conceptual_parent():
    disp = App.EngPowerDisplay_Create(80.0, 90.0)
    assert disp.GetConceptualParent() is None


def test_battery_gauge_kinds():
    disp = App.EngPowerDisplay_Create(80.0, 90.0)
    for kind in (App.EngPowerDisplay.MAIN,
                 App.EngPowerDisplay.BACKUP,
                 App.EngPowerDisplay.WARP_CORE):
        gauge = disp.CreateBatteryGauge(kind)
        assert gauge is not None


# ── Bars are dropped with the ship they belong to (Quick Battle leak) ────────
#
# The control kept a bar per subsystem it had ever been asked about, so every
# player-ship change (QuickBattle's RecreatePlayer) left the old ship's bars
# registered and its subsystems held. BC's EngPowerCtrl is C++ (Appc), so the
# SDK does not show how BC drops them: what follows is OUR design.

import gc
import weakref

from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShieldSubsystem, SensorSubsystem
from engine.core import ids


def _ship(name):
    ship = ShipClass()
    ship.SetName(name)
    sensors = SensorSubsystem("Sensor Array")
    shields = ShieldSubsystem("Shield Generator")
    for s in (sensors, shields):
        s.SetNormalPowerPerSecond(100.0)
    ship.SetSensorSubsystem(sensors)
    ship.SetShieldSubsystem(shields)
    return ship, (sensors, shields)


def _bar_ids(ctrl):
    return {bar.GetObjID() for _s, bar in ctrl._bars.values()}


def test_player_change_drops_the_old_ships_bars():
    ctrl = App.EngPowerCtrl_Create(200.0)
    old, old_systems = _ship("Old")
    App.Game_SetCurrentPlayer(old)
    old_bars = [ctrl.GetBarForSubsystem(s) for s in old_systems]
    assert all(obj_ids.is_strong(b.GetObjID()) for b in old_bars)

    new, new_systems = _ship("New")
    App.Game_SetCurrentPlayer(new)
    new_bars = [ctrl.GetBarForSubsystem(s) for s in new_systems]

    assert _bar_ids(ctrl) == {b.GetObjID() for b in new_bars}
    for b in old_bars:
        assert not obj_ids.is_strong(b.GetObjID())
    for b in new_bars:
        assert obj_ids.strong(b.GetObjID()) is b


def test_player_change_frees_the_old_subsystem():
    ctrl = App.EngPowerCtrl_Create(200.0)
    old, (old_sensors, _sh) = _ship("Old")
    App.Game_SetCurrentPlayer(old)
    ctrl.GetBarForSubsystem(old_sensors)
    gone = weakref.ref(old_sensors)
    from engine.appc.objects import release_ids
    release_ids(old)                   # what deleting the old ship does
    del old, old_sensors, _sh

    new, (new_sensors, _) = _ship("New")
    App.Game_SetCurrentPlayer(new)
    ctrl.Refresh()                     # the lazy drop runs on Refresh too
    gc.collect()
    assert gone() is None


def test_refresh_never_touches_a_dropped_subsystem():
    ctrl = App.EngPowerCtrl_Create(200.0)
    old, (old_sensors, _) = _ship("Old")
    App.Game_SetCurrentPlayer(old)
    ctrl.GetBarForSubsystem(old_sensors)

    def boom():
        raise AssertionError("Refresh read a dropped subsystem")
    old_sensors.GetPowerPercentageWanted = boom

    new, (new_sensors, _) = _ship("New")
    App.Game_SetCurrentPlayer(new)
    bar = ctrl.GetBarForSubsystem(new_sensors)
    new_sensors.SetPowerPercentageWanted(0.5)
    ctrl.Refresh()
    assert abs(bar.GetValue() - 0.5) < 1e-9


def test_current_ships_bars_are_stable_across_calls_and_refresh():
    ctrl = App.EngPowerCtrl_Create(200.0)
    ship, systems = _ship("Player")
    App.Game_SetCurrentPlayer(ship)
    bars = [ctrl.GetBarForSubsystem(s) for s in systems]
    ctrl.Refresh()
    assert [ctrl.GetBarForSubsystem(s) for s in systems] == bars
    # Re-setting the same player keeps them too.
    App.Game_SetCurrentPlayer(ship)
    ctrl.Refresh()
    assert [ctrl.GetBarForSubsystem(s) for s in systems] == bars
    for b in bars:
        assert obj_ids.strong(b.GetObjID()) is b


def test_replacing_the_control_unregisters_the_old_controls_bars():
    """PowerDisplay.Init (every ET_SET_PLAYER) calls EngPowerCtrl_Create
    again: the control it replaces must not leave its bars registered, nor
    keep its subsystems if something (the focus tab order) still holds it."""
    first = App.EngPowerCtrl_Create(200.0)
    ship, systems = _ship("Player")
    App.Game_SetCurrentPlayer(ship)
    old_bars = [first.GetBarForSubsystem(s) for s in systems]

    second = App.EngPowerCtrl_Create(200.0)
    assert App.EngPowerCtrl_GetPowerCtrl() is second
    assert first._bars == {}
    for b in old_bars:
        assert not obj_ids.is_strong(b.GetObjID())
    new_bars = [second.GetBarForSubsystem(s) for s in systems]
    assert all(obj_ids.strong(b.GetObjID()) is b for b in new_bars)


def test_mission_reset_unregisters_the_controls_bars():
    from engine.appc.tg_ui.eng_power import _reset_eng_power_singletons
    ctrl = App.EngPowerCtrl_Create(200.0)
    ship, systems = _ship("Player")
    App.Game_SetCurrentPlayer(ship)
    bars = [ctrl.GetBarForSubsystem(s) for s in systems]
    _reset_eng_power_singletons()
    assert App.EngPowerCtrl_GetPowerCtrl() is None
    for b in bars:
        assert not obj_ids.is_strong(b.GetObjID())


def test_bars_made_before_a_ship_becomes_the_player_are_kept():
    """A player change drops only OTHER ships' bars: bars already made for
    the ship that has just become the player stay the same objects."""
    ctrl = App.EngPowerCtrl_Create(200.0)
    ship, systems = _ship("Player")
    bars = [ctrl.GetBarForSubsystem(s) for s in systems]    # no player yet
    App.Game_SetCurrentPlayer(ship)
    ctrl.Refresh()
    assert [ctrl.GetBarForSubsystem(s) for s in systems] == bars
    for b in bars:
        assert obj_ids.strong(b.GetObjID()) is b
