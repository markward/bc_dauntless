import pytest

from engine.core import stub_telemetry
from engine.core.ids import TGObject
from engine import dev_mode


@pytest.fixture(autouse=True)
def _clean_telemetry():
    prev = stub_telemetry.ENABLED
    stub_telemetry.reset()
    yield
    stub_telemetry.set_enabled(prev)
    stub_telemetry.reset()


def test_end_to_end_report_names_hot_unimplemented_methods():
    stub_telemetry.set_enabled(True)
    obj = TGObject()
    # BC stubs record when called (Stage 4d R4); simulate repeated hot calls.
    for _ in range(3):
        obj.Print()
    obj.Destroy()
    report = stub_telemetry.dump_report()
    assert "TGObject.Print" in report
    assert "TGObject.Destroy" in report
    # hotter method ranks above the colder one
    assert report.index("TGObject.Print") < report.index("TGObject.Destroy")


def test_dev_mode_enable_is_noop_without_developer(monkeypatch):
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: False)
    stub_telemetry.set_enabled(False)
    dev_mode.enable_stub_telemetry()
    assert stub_telemetry.ENABLED is False


def test_dev_mode_enable_turns_telemetry_on_in_developer(monkeypatch):
    # env var UNSET -> --developer is the default: telemetry turns on.
    monkeypatch.delenv("DAUNTLESS_STUB_TELEMETRY", raising=False)
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    stub_telemetry.set_enabled(False)
    dev_mode.enable_stub_telemetry()
    assert stub_telemetry.ENABLED is True


def test_dev_mode_enable_honors_explicit_env_off(monkeypatch):
    # An explicit DAUNTLESS_STUB_TELEMETRY=0 force-disables even under
    # --developer (escape hatch for frame-timing / VFX profiling). The env
    # setting already took effect at import; enable_stub_telemetry must not
    # override it back on.
    monkeypatch.setenv("DAUNTLESS_STUB_TELEMETRY", "0")
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    stub_telemetry.set_enabled(False)  # what import saw for "0"
    dev_mode.enable_stub_telemetry()
    assert stub_telemetry.ENABLED is False


def test_dev_mode_enable_honors_explicit_env_on(monkeypatch):
    # An explicit truthy env value already turned telemetry on at import;
    # enable_stub_telemetry honors it and does not clobber the state.
    monkeypatch.setenv("DAUNTLESS_STUB_TELEMETRY", "1")
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    stub_telemetry.set_enabled(True)  # what import saw for "1"
    dev_mode.enable_stub_telemetry()
    assert stub_telemetry.ENABLED is True
