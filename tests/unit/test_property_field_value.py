"""PowerSubsystem._prop_f's closure-free read of a PowerProperty value.

C runtime phase 2 Task 7: the five power values are BC bag names made C
methods (properties_native.h), so the read is the template's C getter --
no data-bag closure -- and `_field_value` (its Python twin) is gone."""
from engine.appc.properties import PowerProperty, TGModelProperty
from engine.appc.subsystems import PowerSubsystem


def _plant(prop):
    ps = PowerSubsystem("WarpCore")
    ps.SetProperty(prop)
    return ps


def test_the_power_values_are_c_methods_answering_the_bag_value():
    for name in ("MainBatteryLimit", "BackupBatteryLimit", "PowerOutput",
                 "MainConduitCapacity", "BackupConduitCapacity"):
        for verb in ("Get", "Set"):
            assert type(vars(PowerProperty)[verb + name]).__name__ \
                == "method_descriptor", verb + name
    assert not hasattr(TGModelProperty, "_field_value")
    prop = PowerProperty("WarpCore")
    prop.SetMainBatteryLimit(12345.678)
    assert prop.GetMainBatteryLimit() == 12345.678
    assert prop.GetBackupBatteryLimit() is None
    assert _plant(prop).GetMainBatteryLimit() == 12345.678


def test_the_plant_calls_the_getters_c_function_not_an_override():
    """C runtime phase 2 Task 9 (programme spec §3.2): the power plant's C
    GetMainBatteryLimit reads its property through the C method the
    property's class declares; a subclass override changes Python callers
    only."""
    class P(PowerProperty):
        def GetMainBatteryLimit(self):
            return 7.0

    prop = P("WarpCore")
    prop.SetMainBatteryLimit(1.0)
    assert prop.GetMainBatteryLimit() == 7.0
    assert _plant(prop).GetMainBatteryLimit() == 1.0


def test_prop_f_skips_the_generated_getter(monkeypatch):
    prop = PowerProperty("WarpCore")
    prop.SetMainBatteryLimit(500.0)
    prop.SetBackupBatteryLimit(250.0)
    plant = _plant(prop)
    orig = TGModelProperty.__getattr__

    def guarded(self, attr):
        if attr in ("GetMainBatteryLimit", "GetBackupBatteryLimit"):
            raise AssertionError("closure built for " + attr)
        return orig(self, attr)

    monkeypatch.setattr(TGModelProperty, "__getattr__", guarded)
    assert plant.GetMainBatteryLimit() == 500.0
    assert plant.GetBackupBatteryLimit() == 250.0
