"""Arm a native driver hook for a monkeypatch's scope (T20 slice 20-I1a).

The K2 and K0 drivers are C (native/src/host/kernel_drivers.h): they call
their kernel's bindings' C bodies, never `_dauntless_host.combat_k2_next`
and friends by name, so a test's `mp.setattr(_h, "combat_k2_next", spy)`
is no longer reached. `hook(mp, "k2.next", spy)` arms the driver's
TEST-ONLY hook point instead (`_h.test_set_driver_hook`): an interpose
point calls `spy` with the binding's own arguments in place of the
binding (the spy calls the real binding itself, as before), a notify point
calls it at that point. The hook is disarmed when `mp` undoes (the end of
its `monkeypatch.context()` block, or of the test); tests/conftest.py's
seam block disarms every point between tests anyway
(tests/helpers/in_flight.py TEST_SEAMS).
"""
import _dauntless_host as _h


class _Armed:
    """Holds one armed point: monkeypatch's undo writes `armed` back to
    False, which re-arms the fn armed before (None: disarmed), as undoing a
    patch restores the attribute it replaced."""

    def __init__(self, point, prev):
        object.__setattr__(self, "point", point)
        object.__setattr__(self, "prev", prev)
        object.__setattr__(self, "armed", False)

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "armed" and not value:
            _h.test_set_driver_hook(self.point, self.prev)


def hook(mp, point, fn):
    """Arm `point` with `fn` until `mp` undoes."""
    prev = _h.test_set_driver_hook(point, fn)
    mp.setattr(_Armed(point, prev), "armed", True)


def current(point):
    """The fn armed at `point`, or None: what a wrapper armed on top of it
    calls through (as a patch's wrapper called the attribute it found)."""
    prev = _h.test_set_driver_hook(point, None)
    _h.test_set_driver_hook(point, prev)
    return prev
