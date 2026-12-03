"""DAUNTLESS_FIXED_CLOCK_STEP makes host_loop._frame_clock deterministic."""
from engine import host_loop


def test_fixed_clock_env_drives_frame_clock(monkeypatch):
    monkeypatch.setenv("DAUNTLESS_FIXED_CLOCK_STEP", "0.02")
    monkeypatch.setattr(host_loop, "_fixed_clock_calls", 0, raising=False)
    got = [host_loop._frame_clock() for _ in range(3)]
    assert got == [0.02, 0.04, 0.06]


def test_frame_clock_is_real_without_env(monkeypatch):
    monkeypatch.delenv("DAUNTLESS_FIXED_CLOCK_STEP", raising=False)
    a = host_loop._frame_clock()
    b = host_loop._frame_clock()
    assert b >= a
