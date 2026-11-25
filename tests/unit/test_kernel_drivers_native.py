"""The native kernel drivers' own seams (native/src/host/kernel_drivers.h;
T20 slice 20-I1a): THE DRIVER HOOKS' setter, THE IIDS CACHE's state read,
and the driver name native_combat keeps bound (CC-1). The drivers'
behaviour is pinned by the K2 dispatch, refusal and differential tests and
the vectors; this file holds what is the seam's own."""
import gc
import sys

import pytest

try:
    import _dauntless_host as _h
except ImportError:                               # pragma: no cover
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_phasers"),
    reason="needs the native host module with the kernel drivers")

from engine.appc import native_combat as nc  # noqa: E402


def test_the_engine_names_are_the_native_drivers():
    """CC-1: the driver bodies are C; native_combat keeps the names bound
    to them, so host_loop's `_native_combat.k2_phasers(...)` and an oracle's
    install over the name both still work."""
    assert nc.k2_phasers is _h.combat_k2_phasers
    for gone in ("run_k2", "_run_k2", "_K2PhaserContext", "_K2Walk",
                 "_k2_player_handle", "_k2_send_present_constants",
                 "_k2_present_constants", "_kdmg_ctx", "_K2_ROLES",
                 "k2_snapshot_stock"):
        assert not hasattr(nc, gone), gone


def test_a_hook_setter_returns_the_fn_it_replaced_and_none_disarms_all():
    def a():
        pass

    def b():
        pass
    assert _h.test_set_driver_hook("k2.next", a) is None
    assert _h.test_set_driver_hook("k2.next", b) is a
    assert _h.test_set_driver_hook("k2.drain", a) is None
    _h.test_set_driver_hook(None)
    assert _h.test_set_driver_hook("k2.next", None) is None
    assert _h.test_set_driver_hook("k2.drain", None) is None
    with pytest.raises(ValueError, match="no point named"):
        _h.test_set_driver_hook("k2.nope", a)


def test_the_hook_setter_refuses_off_the_main_thread():
    """CPA-53: every C-state write checks the main thread first."""
    import threading
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="off the main thread"):
            _h.test_set_driver_hook("k2.next", None)
        with pytest.raises(RuntimeError, match="off the main thread"):
            _h.combat_iids_forget()
    finally:
        _h.test_set_main_ident(None)


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_read_is_the_record_before_any_python_runs():
    """CPA-66: test_iids_state copies THE IIDS CACHE's state before it
    allocates; a collection's callback that writes the state meanwhile
    does not reach the answer, which is the state as the read began."""
    was = {"cache_version": 3, "k2_sent": 1, "k3_sent": 2, "beam_sent": 4}
    now = {"cache_version": 9, "k2_sent": None, "k3_sent": None,
           "beam_sent": None}
    _h.test_iids_state(set=was)
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.test_iids_state(set=now)

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_iids_state()
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert got == was
    assert _h.test_iids_state() == now
    _h.combat_iids_forget()
