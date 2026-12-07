"""DAUNTLESS_FIXED_CLOCK_STEP makes host_loop._frame_clock deterministic.

The switch is read once, at the clock's first call (never at import), and
cached in host_loop._fixed_clock_step (None = not read yet); each test resets
that cache so it reads the environment it sets."""
from engine import host_loop


def _fresh_clock(monkeypatch):
    monkeypatch.setattr(host_loop, "_fixed_clock_step", None, raising=False)
    monkeypatch.setattr(host_loop, "_fixed_clock_calls", 0, raising=False)


def test_fixed_clock_env_drives_frame_clock(monkeypatch):
    _fresh_clock(monkeypatch)
    monkeypatch.setenv("DAUNTLESS_FIXED_CLOCK_STEP", "0.02")
    got = [host_loop._frame_clock() for _ in range(3)]
    assert got == [0.02, 0.04, 0.06]


def test_frame_clock_is_real_without_env(monkeypatch):
    _fresh_clock(monkeypatch)
    monkeypatch.delenv("DAUNTLESS_FIXED_CLOCK_STEP", raising=False)
    a = host_loop._frame_clock()
    b = host_loop._frame_clock()
    assert b >= a
    assert a > 1.0   # the monotonic clock, not n * step


def test_fixed_clock_env_is_read_once_at_the_first_call(monkeypatch):
    # A change after the first call is not seen: the step is cached.
    _fresh_clock(monkeypatch)
    monkeypatch.setenv("DAUNTLESS_FIXED_CLOCK_STEP", "0.02")
    first = host_loop._frame_clock()
    monkeypatch.setenv("DAUNTLESS_FIXED_CLOCK_STEP", "0.5")
    second = host_loop._frame_clock()
    assert (first, second) == (0.02, 0.04)


def test_real_clock_choice_is_cached_too(monkeypatch):
    # No switch at the first call: the real clock for good, even if the
    # environment gains one later.
    _fresh_clock(monkeypatch)
    monkeypatch.delenv("DAUNTLESS_FIXED_CLOCK_STEP", raising=False)
    host_loop._frame_clock()
    monkeypatch.setenv("DAUNTLESS_FIXED_CLOCK_STEP", "0.02")
    assert host_loop._frame_clock() > 1.0
