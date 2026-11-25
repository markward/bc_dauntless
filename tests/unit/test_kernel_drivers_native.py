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
    assert nc.k0_weapons is _h.combat_k0_weapons
    assert nc.tractor_force_step is _h.combat_tractor_force
    for gone in ("run_k2", "_run_k2", "_K2PhaserContext", "_K2Walk",
                 "_k2_player_handle", "_k2_send_present_constants",
                 "_k2_present_constants", "_kdmg_ctx", "_K2_ROLES",
                 "k2_snapshot_stock", "run_k0", "_run_k0", "_k0_done",
                 "_K0_REFUSAL_TEXT", "_k0_log_refusals"):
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


def _tracked():
    from engine.core.tracked_instances import TrackedInstances
    return TrackedInstances()


def _noop():
    pass


# Every C writer kernel_drivers.cc adds, and the three drivers: (door, call).
# CPA-53 (T20 slice 20-I1a fix round 1, review X I-2): each refuses off the
# main thread FIRST, naming its door, before any write.
_DT = 1.0 / 60.0
OFF_MAIN = [
    ("combat_k2_phasers", lambda: _h.combat_k2_phasers([], _DT, None)),
    ("combat_k0_weapons", lambda: _h.combat_k0_weapons([], _DT)),
    ("combat_tractor_force", lambda: _h.combat_tractor_force([], _DT)),
    ("combat_iids_table", lambda: _h.combat_iids_table(_tracked())),
    ("combat_iids_stage", lambda: _h.combat_iids_stage(0, _tracked())),
    ("combat_iids_commit", lambda: _h.combat_iids_commit(0)),
    ("combat_iids_unsend", lambda: _h.combat_iids_unsend(0)),
    ("combat_iids_forget", lambda: _h.combat_iids_forget()),
    ("combat_k2_present_forget", lambda: _h.combat_k2_present_forget()),
    ("test_set_driver_hook", lambda: _h.test_set_driver_hook("k2.next", None)),
    ("test_k2_session_pin", lambda: _h.test_k2_session_pin(object())),
    ("test_iids_state", lambda: _h.test_iids_state(
        set={"cache_version": 9, "k2_sent": None, "k3_sent": None,
             "beam_sent": None})),
    ("test_k2_context", lambda: _h.test_k2_context([], _tracked(), None)),
]


@pytest.mark.parametrize("door, call", OFF_MAIN, ids=[d for d, _c in OFF_MAIN])
def test_every_writer_and_driver_refuses_off_the_main_thread_first(
        door, call, monkeypatch):
    """CPA-53: off the main thread each refuses with ITS door's RuntimeError
    before anything is written or run: THE IIDS CACHE and every sent key
    unchanged, the armed hook still armed, the drivers' first callout
    (native_combat.drain, by name) never reached, no session counted."""
    import threading
    armed = {"cache_version": 3, "k2_sent": 1, "k3_sent": None,
             "beam_sent": 4}
    _h.test_iids_state(set=armed)
    _h.test_set_driver_hook("k2.next", _noop)
    drained = []
    real_drain = nc.drain
    monkeypatch.setattr(nc, "drain", lambda *a, **k: (drained.append(1),
                                                      real_drain(*a, **k)))
    counts = nc.counts()
    before = (counts["k2_records"], counts["k0_records"]["DONE"])
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^%s: off the main thread" % door):
            call()
    finally:
        _h.test_set_main_ident(None)
    assert _h.test_iids_state() == armed
    assert _h.test_set_driver_hook("k2.next", None) is _noop
    assert drained == []
    counts = nc.counts()
    assert (counts["k2_records"], counts["k0_records"]["DONE"]) == before
    _h.combat_iids_forget()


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


def test_k0_reads_the_weapons_clock_once_by_name(monkeypatch):
    """THE K0 STEP (kernel_drivers.h): the clock every tube of the step
    reads is weapon_subsystems._game_time(), called ONCE a step and by name
    (WSM D5; not the K1 clocks' replica), so a patch of it is obeyed."""
    from engine.appc import weapon_subsystems as ws
    from tests.helpers import game_clock
    # The Utopia game time readable (K1's replica would read it and never
    # call the patch below).
    game_clock.pin(monkeypatch, 100.0)
    calls = []

    def clock():
        calls.append(1)
        return 7.0
    monkeypatch.setattr(ws, "_game_time", clock)
    nc.k0_weapons([], 1.0 / 60.0)
    assert calls == [1]
    assert not _h.combat_k0_open()
