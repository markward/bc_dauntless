"""The native step drivers' own pins (native/src/host/step_drivers.h; T20
slice 20-I2b): the names native_combat keeps bound (CC-1), each door's
thread check before configure (CPA-53), THE STEP STATE's read before any
Python runs (CPA-66) and the statement orders of the bodies (CC-5), each
pinned by a by-name spy on the real Python callout gated on a C call-site
counter. The drivers' behaviour is pinned by the K3 / K4 dispatch,
refusal and differential tests and the step scan vectors."""
import gc
import sys
import threading

import pytest

try:
    import _dauntless_host as _h
except ImportError:                               # pragma: no cover
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_take_step_scan"),
    reason="needs the native host module with the step drivers")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import driver_hooks  # noqa: E402


@pytest.fixture
def two_ships():
    """Set "S" with two equipped ships (and its Target), the step clear."""
    from tests.helpers.sdk_ai_world import world
    ships, _target = world(n_ships=2)
    nc.clear_step()
    yield ships
    nc.clear_step()


def test_the_engine_names_are_the_native_step_drivers():
    """CC-1: the step drivers are C; native_combat keeps their names bound
    to them, so host_loop's `_native_combat.step_scan()` and a test's patch
    of the name both still work."""
    assert nc.tick_ships is _h.combat_tick_ships
    assert nc.step_scan is _h.combat_take_step_scan
    assert nc.clear_step is _h.combat_clear_step
    assert nc.run_k3 is _h.combat_k3_run
    assert nc.k4_update is _h.combat_k4_update
    assert nc.k4_clear_marks is _h.combat_k4_clear_marks
    for gone in ("_StepScan", "_step", "_tick_ships", "_current_scan",
                 "_SCAN_EXCLUDED_TEXT", "_K3Context", "_k3_walk",
                 "_k3_apply_hits", "_kernel_hits_landed", "_k3_proj",
                 "_k3_view_skips", "_K3_REFUSAL_TEXT", "_k3_log_refusals",
                 "k3_snapshot_stock", "_K4_PY_REFUSALS", "_k4_refusals_py",
                 "_K4_REFUSAL_TEXT", "_k4_de", "_K4_EXACT", "_k4_marked",
                 "k4_snapshot_stock", "_k4_weight", "_k4_player_frame",
                 "_k4_refused", "_k4_mark"):
        assert not hasattr(nc, gone), gone


def test_a_step_scan_is_a_plain_attribute_record(two_ships):
    """A StepScan (the deleted _StepScan): its five attributes, writable;
    never built from Python."""
    st = nc.step_scan()
    assert type(st) is _h.StepScan
    assert st.ok is True and st.k4_fresh is True
    assert st.serial == _h.combat_step_serial()
    assert isinstance(st.sets, list)
    assert st.ships is _h.test_step_state()["ships"]
    st.k4_fresh = False
    assert st.k4_fresh is False
    with pytest.raises(TypeError):
        _h.StepScan()


# The step drivers' doors (step_drivers.h): (door, call). Each refuses off
# the main thread FIRST, before even the configure check.
DOORS = [
    ("combat_tick_ships", lambda: _h.combat_tick_ships()),
    ("combat_take_step_scan", lambda: _h.combat_take_step_scan()),
    ("combat_clear_step", lambda: _h.combat_clear_step()),
    ("combat_step_drivers_reset", lambda: _h.combat_step_drivers_reset()),
    ("combat_k3_run", lambda: _h.combat_k3_run(1.0 / 60.0, [], None)),
    ("combat_k4_update", lambda: _h.combat_k4_update(None, [])),
    ("combat_k4_clear_marks", lambda: _h.combat_k4_clear_marks()),
    ("combat_k4_forget_marks", lambda: _h.combat_k4_forget_marks()),
]


@pytest.mark.parametrize("door, call", DOORS, ids=[d for d, _c in DOORS])
def test_a_step_door_checks_the_thread_before_configure(door, call):
    """CPA-53: off the main thread and unconfigured, it is the thread each
    door names (the pattern of test_a_feed_door_checks_the_thread_before_
    configure)."""
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^%s: off the main thread" % door):
            call()
    finally:
        _h.test_set_main_ident(None)


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_step_state_read_is_the_record_before_any_python_runs(two_ships):
    """CPA-66: test_step_state holds THE STEP STATE before it allocates; a
    collection's callback that clears the step meanwhile does not reach the
    answer, which is the state as the read began."""
    ships = nc.tick_ships()
    st = nc.step_scan()
    ran = []

    def clear_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            nc.clear_step()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(clear_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_step_state()
    finally:
        gc.disable()
        if clear_meanwhile in gc.callbacks:
            gc.callbacks.remove(clear_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert got["held"] is True
    assert got["ships"] is ships and got["step"] is st
    assert got["serial"] == st.serial
    now = _h.test_step_state()
    assert now["step"] is None and now["ships"] is None and not now["held"]


def test_the_scan_resolves_the_part_slots_before_it_is_held(two_ships,
                                                           monkeypatch):
    """CC-5 (step_scan's order): the held roster read is resolved
    (the C sweep, spied at its interpose point) BEFORE the new scan replaces the
    held one. The spy sees only the step scan's own call (gated on its C
    site counter)."""
    ships = nc.tick_ships()
    old = nc.step_scan()
    seen = []
    real = nc.resolve_stale_part_slots
    at = _h.test_part_resolve_sites()["step_scan"]

    def spy(arg):
        if _h.test_part_resolve_sites()["step_scan"] > at:
            seen.append((arg is ships, _h.test_step_state()["step"] is old))
        return real(arg)
    driver_hooks.hook(monkeypatch, "parts.resolve_stale", spy)
    st = nc.step_scan()
    assert seen == [(True, True)]
    assert _h.test_step_state()["step"] is st is not old
    assert st.ships is ships


def test_a_dropped_native_roster_is_read_again(two_ships):
    """step_scan reads the roster again when the native roster is not held,
    even with a Python read held (combat_step_reset, the in-flight reset,
    drops only the native one)."""
    first = nc.tick_ships()
    _h.combat_step_reset()
    assert not _h.combat_step_roster_held()
    st = nc.step_scan()
    assert st.ok and st.ships is not first
    assert st.ships is _h.test_step_state()["ships"]
    assert [id(s) for s in st.ships] == [id(s) for s in first]


def test_clear_step_resets_the_native_state_only_when_something_is_held(
        two_ships):
    """clear_step's `if`: nothing held -- no reset (the native serial
    unmoved); a scan held -- both dropped and the native state reset."""
    nc.clear_step()
    serial = _h.combat_step_serial()
    nc.clear_step()
    assert _h.combat_step_serial() == serial
    nc.step_scan()
    serial = _h.combat_step_serial()
    nc.clear_step()
    assert _h.combat_step_serial() != serial
    state = _h.test_step_state()
    assert state["step"] is None and state["ships"] is None
    assert not state["held"]


def test_reset_drops_the_step_and_the_read(two_ships):
    """native_combat.reset's statements (combat_step_drivers_reset): the
    held scan and the tick's read go."""
    nc.step_scan()
    _h.combat_step_drivers_reset()
    state = _h.test_step_state()
    assert state["step"] is None and state["ships"] is None
    nc.step_scan()
    nc.reset()
    state = _h.test_step_state()
    assert state["step"] is None and state["ships"] is None


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_driver_counts_read_is_the_record_before_any_python_runs(
        monkeypatch):
    """CPA-66: combat_step_driver_counts copies the drivers' counts before
    it allocates; a collection's callback that resets them meanwhile does
    not reach the answer."""
    from engine.systems import frames
    from tests.helpers.sdk_ai_world import world
    from engine.core.tracked_instances import TrackedInstances
    ships, _target = world(n_ships=2)
    # One counted skip: a K3 step whose context has a table (an instance)
    # and a scan set whose view offset raises.
    si = TrackedInstances()
    si[ships[0]] = 7

    def boom(_pset):
        raise ZeroDivisionError("probe")
    monkeypatch.setattr(frames, "view_offset", boom)
    try:
        nc.run_k3(1.0 / 60.0, [], si)
    finally:
        nc.clear_step()
    was = _h.combat_step_driver_counts()
    assert was["k3_view_offset_skips"] >= 1, was
    ran = []

    def reset_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.combat_step_drivers_reset()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(reset_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.combat_step_driver_counts()
    finally:
        gc.disable()
        if reset_meanwhile in gc.callbacks:
            gc.callbacks.remove(reset_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert got == was
    assert _h.combat_step_driver_counts()["k3_view_offset_skips"] == 0


def test_forget_rows_forgets_the_k4_marks():
    """native_combat.forget_rows: no row K4 marked is left, so its marks are
    forgotten (combat_k4_forget_marks: no row written)."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    _h.test_k4_mark([nc._h.handle_of(ship)])
    assert _h.test_k4_marked() == [nc._h.handle_of(ship)]
    nc.forget_rows()
    assert _h.test_k4_marked() == []
    nc.configure({})


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_k4_marks_read_is_the_record_before_any_python_runs():
    """CPA-66: test_k4_marked copies K4's marks before it allocates; a
    collection's callback that forgets them meanwhile does not reach the
    answer."""
    from engine.appc.ships import ShipClass
    ships = [ShipClass() for _ in range(3)]
    _h.test_k4_mark([nc._h.handle_of(s) for s in ships])
    was = _h.test_k4_marked()
    assert len(was) == 3
    ran = []

    def forget_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.combat_k4_forget_marks()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        # The list free list emptied (held), so the read's list is a fresh
        # GC allocation (a reused one counts nothing toward a collection).
        hold_lists = [[] for _ in range(200)]
        gc.callbacks.append(forget_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_k4_marked()
    finally:
        gc.disable()
        if forget_meanwhile in gc.callbacks:
            gc.callbacks.remove(forget_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints, hold_lists
    assert ran == ["start"]
    assert got == was
    assert _h.test_k4_marked() == []


def test_a_plain_mapping_leaves_k3s_key_unsent(two_ships):
    """THE K3 STEP: a plain mapping's table is built and sent every step and
    K3's key of THE IIDS CACHE reads UNSENT after (as K2's), so the next
    step with no map sends {} again; with no map the None key is sent and
    committed."""
    nc.run_k3(1.0 / 60.0, [], {two_ships[0]: 3})
    assert _h.test_iids_state()["k3_sent"] is None
    nc.run_k3(1.0 / 60.0, [], None)
    assert _h.test_iids_state()["k3_sent"] == -1


def test_the_scan_logs_its_exclusions_before_it_is_marked_taken(
        two_ships, monkeypatch):
    """CC-5 (step_scan's order, fix round 1): the exclusions' lines
    (THE ONCE TABLE, C: its TEST-ONLY observer) run while the held scan is not yet
    marked taken: `ok` False and `serial` -1, then set after. A ship listed
    twice (in its set under a second name) is the `duplicate` exclusion.
    The spy is gated on the step scan's C site counter."""
    ship = two_ships[0]
    ship.GetContainingSet().AddObjectToSet(ship, "ProbeDup")
    from tests.helpers import once_log
    seen = []
    at = _h.test_part_resolve_sites()["step_scan"]

    def log_once(key, message):
        if key == ("scan_excluded", "duplicate") and \
                _h.test_part_resolve_sites()["step_scan"] > at:
            st = _h.test_step_state()["step"]
            # `sets` too (T20 slice 20-Xa; 20-I2b re-review residual):
            # moving only its assignment above the lines passed before.
            seen.append((st.ok, st.serial, list(st.sets)))
    once_log.observe(monkeypatch, log_once)
    st = nc.step_scan()
    assert seen == [(False, -1, [])], seen
    assert st.ok is True and st.serial == _h.combat_step_serial()
    assert list(st.sets) != []
