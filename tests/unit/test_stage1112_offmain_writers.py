"""Writes to data a released compute reads, made OFF the main thread
(native App layer Stage 11+12, Track A+B fix round 1, ruling AB-2; our
design): such a write never lands during a compute.

* The set-manager membership (the Set rows' ``set_in_manager``, written by
  ``set_index_set_order`` at every ``SetManager._sets`` write since Task
  A3): a mod thread's ``AddSet`` / ``RemoveSet`` is a real off-main caller,
  so its MIRROR write is queued for the main thread's
  ``native_combat.drain()`` (the order itself, which no compute reads, is
  swapped at once, as before A3). A released kernel M bumps the mirror's
  epoch; the thread's write would have raced it.
* ``proximity_retrigger`` (``ProximityCheck.SetTriggerType(obj, tt)``, a
  Python call a mod thread can make): off the main thread it never patches
  the held table's want bytes, which a released report may be reading; the
  drain drops the table, and the next pass rebuilds it from the check
  lists (the patch's own meaning: it is a rebuild made cheap).
* ``combat_step_scan`` / ``combat_step_reset`` / ``combat_step_roster``
  write the step state released K3/K4 read; host-only bindings the engine
  calls on the main thread, so off it they RAISE.
* B1's state writers (final review W-5: the defensive-cloak controller
  state, the nebula tracker, the radiation outages, a warp engine's step,
  ``chunks_clear``): host-only too, so off the main thread they RAISE.

The held compute is the GIL probe's (``combat_gil_probe_arm(holds=1)``):
the compute waits, GIL released, until the other thread steps. Nothing here
boots a mission.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import threading
import time

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.sets import SetClass_Create
from tests.helpers import event_posts  # noqa: E402

PROX_SITE = 14       # host_bindings.cc ComputeSite::ProxReport (probe index)
PROX_TIMER = 13      # its compute timer
MOTION_TIMER = 5

_KEEP = []


def _member(s):
    return _h.combat_dump(nc._h.handle_of(s))["set_in_manager"]


def _held(compute, during, timer):
    """Run `compute()` on this thread with its first released compute held
    by the probe while another thread runs `during()`; returns what
    `during` returned (or raised) and the compute depth it saw."""
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        try:
            out["value"] = during()
        except BaseException as e:      # noqa: BLE001 - reported to the test
            out["error"] = e
        _h.combat_gil_probe_step()

    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        compute()
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_compute_take(timer)
    assert not th.is_alive()
    assert out.get("depth", 0) >= 1, out
    assert "error" not in out, out
    return out.get("value")


def _on_thread(fn):
    """fn() on another thread: {"value": ...} or {"error": exc}."""
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:      # noqa: BLE001 - reported to the test
            out["error"] = e

    th = threading.Thread(target=run)
    th.start()
    th.join(10.0)
    assert not th.is_alive()
    return out


# ── the set-manager membership ─────────────────────────────────────────────

def test_offmain_set_order_never_writes_the_mirror_during_a_compute():
    """A mod thread adds one set and removes another while a released
    kernel M is held: the order is swapped at once (as before A3), but no
    Set row and no mirror epoch moves until the drain, which lands both
    memberships."""
    from tests.helpers.sdk_ai_world import world
    ships, _target = world(n_ships=2)
    joining = SetClass_Create()
    leaving = SetClass_Create()
    App.g_kSetManager.AddSet(leaving, "OffMainLeaving")
    _KEEP.extend([joining, leaving])
    assert (_member(joining), _member(leaving)) == (0, 1)

    def during():
        e0 = _h.combat_epoch()
        App.g_kSetManager.AddSet(joining, "OffMainJoining")
        App.g_kSetManager.RemoveSet("OffMainLeaving")
        order = _h.set_index_set_order_now()
        return {"epoch": (e0, _h.combat_epoch()),
                "rows": (_member(joining), _member(leaving)),
                "order": (any(s is joining for s in order),
                          any(s is leaving for s in order))}

    try:
        got = _held(lambda: _h.combat_motion_step_rows(
            [handle_of(s) for s in ships], -1, 1.0 / 60.0, 0, False),
            during, MOTION_TIMER)
        # The thread wrote no mirror state; its order is in place.
        assert got["epoch"][0] == got["epoch"][1], got
        assert got["rows"] == (0, 1), got
        assert got["order"] == (True, False), got
        # Still unapplied after the compute: queued for the drain.
        assert (_member(joining), _member(leaving)) == (0, 1)
        nc.drain()
        assert (_member(joining), _member(leaving)) == (1, 0)
    finally:
        App.g_kSetManager.RemoveSet("OffMainJoining")
        App.g_kSetManager.RemoveSet("OffMainLeaving")


def test_main_thread_set_order_is_applied_at_once():
    """The main thread's door is unchanged: the rows follow at once."""
    s = SetClass_Create()
    _KEEP.append(s)
    App.g_kSetManager.AddSet(s, "MainDoor")
    try:
        assert _member(s) == 1
    finally:
        App.g_kSetManager.RemoveSet("MainDoor")
    assert _member(s) == 0


def test_a_main_push_after_an_offmain_one_settles_every_row():
    """A set removed off the main thread, then a main-thread push before
    any drain: every row reads the final membership at once (the main
    push applies the deferred membership whole)."""
    a, b = SetClass_Create(), SetClass_Create()
    _KEEP.extend([a, b])
    App.g_kSetManager.AddSet(a, "SettleA")
    try:
        out = _on_thread(lambda: App.g_kSetManager.RemoveSet("SettleA"))
        assert "error" not in out, out
        assert _member(a) == 1                   # deferred
        App.g_kSetManager.AddSet(b, "SettleB")   # main thread
        assert (_member(a), _member(b)) == (0, 1)
    finally:
        App.g_kSetManager.RemoveSet("SettleA")
        App.g_kSetManager.RemoveSet("SettleB")


# ── proximity_retrigger ─────────────────────────────────────────────────────

@pytest.fixture
def prox(monkeypatch):
    """Set P: A anchors a check (radius 10) watching B (5 away: inside,
    its want "inside", so the report names B's row). The pass's reports are
    logged through its test-only observer."""
    from engine.appc import planet, proximity_table
    from engine.appc.ai import ProximityCheck_Create
    from engine.appc.objects import ObjectClass
    event_posts.intercept(monkeypatch, lambda evt: None)
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "OffMainProx")
    a, b = ObjectClass(), ObjectClass()
    b.SetTranslateXYZ(5.0, 0.0, 0.0)
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(b, "B")
    chk = ProximityCheck_Create(900)
    chk.SetRadius(10.0)
    s.GetProximityManager().AddObject(chk)
    a.AttachObject(chk)
    chk.AddObjectToCheckList(b, 0)
    _KEEP.extend([s, a, b, chk])
    reports = []
    proximity_table.install_pass(
        observe=lambda start, rows: reports.append((start, rows)))
    planet.evaluate_proximity_checks()          # builds the table
    del reports[:]
    _h.combat_compute_take(PROX_TIMER)
    try:
        yield chk, b, reports
    finally:
        proximity_table.install_pass()
        proximity_table.reset()
        _h.combat_compute_take(PROX_TIMER)
        App.g_kSetManager.DeleteSet("OffMainProx")


def _wants():
    return [r[5] for r in _h.proximity_table_rows()]


def test_offmain_retrigger_never_patches_a_report_in_flight(prox):
    """A mod thread re-arms B to "outside" while the pass's report is held:
    the report reads the table's want as built ("inside": B's row is
    reported), the held table is not patched, and the drain drops it; the
    next pass rebuilds it with the re-armed want."""
    from engine.appc import planet, proximity_table
    chk, b, reports = prox
    assert _wants() == [proximity_table._WANT_INSIDE]
    _held(planet.evaluate_proximity_checks,
          lambda: chk.SetTriggerType(b, 1), PROX_TIMER)
    assert reports[0] == (0, (0,)), reports
    assert _wants() == [proximity_table._WANT_INSIDE]
    assert proximity_table.reusable_table() is not None
    nc.drain()
    assert proximity_table.reusable_table() is None
    del reports[:]
    planet.evaluate_proximity_checks()
    assert _wants() == [proximity_table._WANT_OUTSIDE]
    assert reports == [(0, ())], reports


def test_main_thread_retrigger_still_patches_in_place(prox):
    from engine.appc import proximity_table
    chk, b, _reports = prox
    held = proximity_table.reusable_table()
    chk.SetTriggerType(b, 1)
    assert _wants() == [proximity_table._WANT_OUTSIDE]
    assert proximity_table.reusable_table() == held


# ── the step scan's writers: refused off the main thread ────────────────────

@pytest.mark.parametrize("name, call", [
    ("combat_step_scan",
     lambda: _h.combat_step_scan(nc._kind("Object"), nc._KIND_SHIFT)),
    ("combat_step_reset", lambda: _h.combat_step_reset()),
    ("combat_step_roster", lambda: _h.combat_step_roster()),
])
def test_step_scan_writers_raise_off_the_main_thread(name, call):
    from tests.helpers.sdk_ai_world import world
    world(n_ships=2)
    nc.tick_ships()
    nc.step_scan()
    serial = _h.combat_step_serial()
    held = _h.combat_step_roster_held()
    try:
        out = _on_thread(call)
        err = out.get("error")
        assert isinstance(err, RuntimeError), out
        assert name in str(err) and "off the main thread" in str(err), err
        # Nothing written.
        assert _h.combat_step_serial() == serial
        assert _h.combat_step_roster_held() == held
    finally:
        nc.clear_step()


# ── B1's state writers: refused off the main thread (final review W-5) ─────
# Doors that write what a released B1 compute reads (the defensive-cloak
# controller state, the nebula tracker, the radiation outages and
# accumulators, a warp engine's slide / transition, the debris chunk
# table): host-only, every engine caller on the main thread, so off it they
# RAISE (store_offmain::require_main; ruling AB-2).

@pytest.mark.parametrize("name, call", [
    ("combat_defensive_cloak_set",
     lambda h: _h.combat_defensive_cloak_set(h, 1, 5.0, None)),
    ("combat_defensive_cloak_reset",
     lambda h: _h.combat_defensive_cloak_reset()),
    ("combat_nebula_reset", lambda h: _h.combat_nebula_reset()),
    ("combat_radiation_outage_start",
     lambda h: _h.combat_radiation_outage_start(-1, h, 1.0)),
    ("combat_radiation_reset", lambda h: _h.combat_radiation_reset()),
    ("combat_radiation_forget", lambda h: _h.combat_radiation_forget()),
    ("combat_warp_sub_step", lambda h: _h.combat_warp_sub_step(-1, 0.0, 0)),
    ("chunks_clear", lambda h: _h.chunks_clear(False)),
])
def test_b1_state_writers_raise_off_the_main_thread(name, call):
    from tests.helpers.sdk_ai_world import world
    ships, _target = world(n_ships=1)
    h = handle_of(ships[0])
    before = _h.combat_defensive_cloak_state(h)
    out = _on_thread(lambda: call(h))
    err = out.get("error")
    assert isinstance(err, RuntimeError), out
    assert name in str(err) and "off the main thread" in str(err), err
    assert _h.combat_defensive_cloak_state(h) == before
