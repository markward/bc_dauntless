"""Every native table native App layer Stage 11+12 adds that holds objects
or iids is emptied by BOTH resets: ``engine.host_loop.reset_mission_state``
(the mission swap, and the per-test reset) and every entry of
``tests/helpers/in_flight.py`` ``IN_FLIGHT_RESETS`` (the per-test reset and
the headless harness's ``clear_in_flight``). One test per table (spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md, the
Global Constraint); later tasks add theirs.
"""
import importlib
import threading

import _dauntless_host as _h


def _in_flight_resets():
    from tests.helpers.in_flight import IN_FLIGHT_RESETS
    for module, name in IN_FLIGHT_RESETS:
        getattr(importlib.import_module(module), name)()


def _queue_offmain_write(xi, xg):
    th = threading.Thread(
        target=lambda: _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0))
    th.start()
    th.join(10.0)
    assert not th.is_alive()
    assert _h.transform_offmain_pending() == 1


def test_store_offmain_queue_cleared_by_reset():
    """Task A2: the transform store's off-main queue (store_offmain.h)."""
    from engine import host_loop
    xi, xg = _h.transform_alloc()
    try:
        _queue_offmain_write(xi, xg)
        host_loop.reset_mission_state(None)
        assert _h.transform_offmain_pending() == 0
        _queue_offmain_write(xi, xg)
        _in_flight_resets()
        assert _h.transform_offmain_pending() == 0
        # Cleared, never applied.
        assert tuple(_h.transform_get_position(xi, xg)) == (0.0, 0.0, 0.0)
    finally:
        _h.transform_free(xi, xg)
