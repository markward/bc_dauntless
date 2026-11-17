"""GC freeze after every mission load, thaw on every teardown
(spec 2026-11-08-perf-tier1-design.md §2.5).

A gen-2 pass over the loaded heap is a 21-27 ms hitch every 30-80 s; a
collect + gc.freeze() after each load moves that heap out of the collector's
view. Every teardown must gc.unfreeze() FIRST, or the old mission's cyclic
garbage stays alive for good.

Every test that arms thaws and disarms in a finally: the suite itself must
never run frozen (docs/reference/architecture/test-suite-memory.md).
"""
from __future__ import annotations

import gc
import inspect
import types
import weakref

import pytest

from engine.core import gc_freeze


@pytest.fixture
def armed():
    gc_freeze.arm()
    try:
        yield
    finally:
        gc_freeze.thaw()
        gc_freeze.disarm()
        gc.unfreeze()


def _freeze_now():
    """A request is serviced at the SECOND service() after it: the first
    only marks it ready, so a whole frame's sweep and reconcile run first."""
    gc_freeze.request()
    assert gc_freeze.service() is False
    assert gc_freeze.service() is True
    assert gc.get_freeze_count() > 0


def test_disarmed_is_inert():
    try:
        assert gc_freeze.armed() is False
        gc_freeze.request()
        assert gc_freeze.service() is False
        assert gc_freeze.service() is False
        assert gc.get_freeze_count() == 0
    finally:
        gc_freeze.thaw()
        gc_freeze.disarm()
        gc.unfreeze()


def test_armed_request_service_freezes(armed):
    assert gc_freeze.armed() is True
    assert gc_freeze.service() is False          # nothing requested yet
    _freeze_now()
    assert gc_freeze.service() is False          # the request was consumed


def test_thaw_unfreezes_and_cancels_request(armed):
    _freeze_now()
    gc_freeze.request()
    assert gc_freeze.service() is False          # ready, one frame from due
    gc_freeze.thaw()
    assert gc.get_freeze_count() == 0
    assert gc_freeze.service() is False          # the pending request is gone
    assert gc_freeze.service() is False
    assert gc.get_freeze_count() == 0


def test_a_new_request_restarts_the_wait(armed):
    gc_freeze.request()
    assert gc_freeze.service() is False          # ready
    gc_freeze.request()                          # another load, this frame
    assert gc_freeze.service() is False          # ready again, not frozen
    assert gc.get_freeze_count() == 0
    assert gc_freeze.service() is True


def test_disarm_then_thaw_still_unfreezes():
    """The per-test reset runs disarm(); thaw(): a heap this module froze is
    thawed even after disarm, or a failing test would leave the run frozen."""
    gc_freeze.arm()
    try:
        _freeze_now()
        gc_freeze.disarm()
        gc_freeze.thaw()
        assert gc.get_freeze_count() == 0
    finally:
        gc_freeze.thaw()
        gc_freeze.disarm()
        gc.unfreeze()


# ── Teardown and load paths ─────────────────────────────────────────────────

def _stub_swap_controller(monkeypatch, *, load_raises=False, seen=None):
    """A stub HostController for _drain_pending_swap with every heavy
    dependency patched out. `seen` collects the freeze count at the first
    teardown step (pre-swap hooks), proving the thaw comes before it."""
    import engine.host_loop as hl
    monkeypatch.setattr(hl._native_combat, "clear_step", lambda: None)
    monkeypatch.setattr(hl._native_combat, "drain", lambda: None)
    monkeypatch.setattr(hl, "reset_mission_state", lambda *a, **k: None)
    monkeypatch.setattr(hl, "reset_sdk_globals", lambda *a, **k: None)
    monkeypatch.setattr(hl, "_warp_clear_turn", lambda: None)

    class _Loader:
        def load(self, name):
            if load_raises:
                raise RuntimeError("bad mission")
            return object()

    ctrl = types.SimpleNamespace(
        pending_swap="Some.Mission", session=None, renderer=None,
        panel_registry=None, loader=_Loader(), post_load_hook=None,
        pre_swap_hooks=[])
    if seen is not None:
        ctrl.pre_swap_hooks.append(
            lambda: seen.append(gc.get_freeze_count()))
    return hl, ctrl


def _stub_mission_change(monkeypatch, *, load_raises=False, seen=None):
    from engine.core import game as game_mod
    from engine.core import mission_change as mc

    class _Mission:
        _module_name = "Old.Mission"

    class _Episode:
        _module_name = "Old.Episode"

        def GetCurrentMission(self):
            return _Mission()

        def _load_mission_raw(self, name, evt):
            if load_raises:
                raise RuntimeError("bad mission")

    ep = _Episode()
    game = types.SimpleNamespace(GetCurrentEpisode=lambda: ep)
    monkeypatch.setattr(game_mod, "Game_GetCurrentGame", lambda: game)
    monkeypatch.setattr(
        mc, "_terminate",
        lambda obj: seen.append(gc.get_freeze_count())
        if seen is not None else None)
    monkeypatch.setattr(mc, "_clear_for_next_mission", lambda *a: None)
    monkeypatch.setattr(mc, "_on_changed", None)
    return mc


def _stub_qb_end(monkeypatch, seen):
    import App
    from engine.quickbattle import battle_end, late_arrivals, spawn
    monkeypatch.setattr(late_arrivals, "cancel_all", lambda: None)
    monkeypatch.setattr(battle_end, "reset", lambda: None)
    qb = types.SimpleNamespace(
        g_idTimer=App.NULL_ID,
        EndSimulation=lambda *a: seen.append(gc.get_freeze_count()))
    assert spawn.install_end_simulation_hook(qb) is True
    return qb


def test_every_teardown_path_thaws(armed, monkeypatch):
    seen: list = []

    _freeze_now()
    hl, ctrl = _stub_swap_controller(monkeypatch, seen=seen)
    hl.HostController._drain_pending_swap(ctrl)
    assert seen[-1] == 0, "dev swap tore down before thawing"
    assert gc.get_freeze_count() == 0

    _freeze_now()
    mc = _stub_mission_change(monkeypatch, seen=seen)
    assert mc.change(mission="New.Mission") is True
    assert seen[-1] == 0, "mission_change terminated before thawing"

    _freeze_now()
    qb = _stub_qb_end(monkeypatch, seen)
    qb.EndSimulation()
    assert seen[-1] == 0, "Quick Battle End ran before thawing"
    assert gc.get_freeze_count() == 0


def test_every_load_path_requests(armed, monkeypatch):
    # Dev swap: success requests, a failed load does not.
    hl, ctrl = _stub_swap_controller(monkeypatch)
    hl.HostController._drain_pending_swap(ctrl)
    assert gc_freeze._due is True
    gc_freeze.thaw()
    hl, ctrl = _stub_swap_controller(monkeypatch, load_raises=True)
    hl.HostController._drain_pending_swap(ctrl)
    assert gc_freeze._due is False

    # mission_change: success requests; refused and failed do not.
    mc = _stub_mission_change(monkeypatch)
    assert mc.change(mission="New.Mission") is True
    assert gc_freeze._due is True
    gc_freeze.thaw()
    assert mc.change(mission="Old.Mission") is False       # refused
    assert gc_freeze._due is False
    mc = _stub_mission_change(monkeypatch, load_raises=True)
    assert mc.change(mission="New.Mission") is False       # failed
    assert gc_freeze._due is False

    # Quick Battle start: the GenerateShips wrapper requests.
    from engine.quickbattle import spawn
    monkeypatch.setattr(spawn, "current_plan", lambda: None)
    monkeypatch.setattr(spawn, "_begin_battle", lambda qb, plan: None)
    qb = types.SimpleNamespace(GenerateShips=lambda: None)
    assert spawn.install_generate_ships_hook(qb) is True
    qb.GenerateShips()
    assert gc_freeze._due is True
    gc_freeze.thaw()

    # Quick Battle End: sim_restore requests once the rebuild is done.
    from engine.quickbattle import sim_restore
    sim_restore.reset()
    sim_restore._restore_after_end(types.SimpleNamespace())
    assert gc_freeze._due is True


def test_swapped_out_ship_is_collected(armed):
    fired = []

    class _Ship:
        pass

    ship = _Ship()
    ship.self_ref = ship                      # a reference cycle
    weakref.finalize(ship, fired.append, True)
    _freeze_now()
    del ship
    gc.collect()
    assert fired == [], "a frozen cycle must not be collected"
    gc_freeze.thaw()
    gc.collect()
    assert fired == [True]


def test_doomed_battle_is_not_frozen_before_its_sweep(armed, monkeypatch):
    """Quick Battle End runs mid-frame (CEF pump inside r.frame(), or a timer
    in the sim ticks): BC flags the battle SetDeleteMe and sim_restore
    requests while the ships are still in their set. The NEXT frame's
    session_sync sweep takes them out of the set, but session.ship_instances
    still holds them until that frame's sim.reconcile. A freeze in between
    would keep the battle's cycles alive to the next teardown."""
    import App
    import engine.host_loop as hl
    from engine.appc.objects import ObjectClass
    from engine.appc.sets import SetClass

    class _Ship(ObjectClass):
        pass

    fired = []
    ship = _Ship()
    ship.self_ref = ship                          # a reference cycle
    weakref.finalize(ship, fired.append, True)
    # A real set and SetDeleteMe: the sweep reads the flag from the set
    # index, which the set door and SetDeleteMe keep (Stage 4c Task 6). The
    # real delete broadcast runs: its forget_deleted drops the id registry's
    # strong entry for the object, as in production.
    pset = SetClass()
    pset.AddObjectToSet(ship, "Enemy 1")
    ship_instances = {ship: 7}                    # session.ship_instances
    monkeypatch.setitem(App.g_kSetManager._sets, "QBDoomed", pset)
    del ship

    # Mid-frame End: flag, then sim_restore's request.
    pset._objects["Enemy 1"].SetDeleteMe(1)
    gc_freeze.request()

    def reconcile():                              # _reconcile_runtime_instances
        live = {id(o) for s in App.g_kSetManager._sets.values()
                for o in getattr(s, "_objects", {}).values()}
        for s_ in [k for k in ship_instances if id(k) not in live]:
            ship_instances.pop(s_)

    for _ in range(3):                            # next frames, host order
        hl._process_object_deletions()            # sim.session_sync: sweep
        gc_freeze.service()                       # ... then service
        reconcile()                               # sim.reconcile, later
    assert gc.get_freeze_count() > 0, "the battle load was never frozen"
    gc.collect()
    assert fired == [True], "the swept battle ship was frozen alive"


def test_service_sits_after_the_sweep_in_session_sync():
    import engine.host_loop as hl
    src = inspect.getsource(hl._run_frame_sim)
    sync = src.index('frame_profiler.scope("sim.session_sync")')
    sweep = src.index("_process_object_deletions()", sync)
    svc = src.index("gc_freeze.service()", sync)
    assert sweep < svc < src.index("frame_profiler.scope(", sync + 1)
    assert src.count("gc_freeze.service()") == 1
    assert "gc_freeze.service()" not in inspect.getsource(hl.run)


def test_run_arms_only_outside_pytest():
    import engine.host_loop as hl
    src = inspect.getsource(hl.run)
    assert '"pytest" not in sys.modules' in src
    guard = src.index('"pytest" not in sys.modules')
    assert "gc_freeze.arm()" in src[guard:guard + 200]
    assert "gc_freeze.request()" in src
    # run()'s outer finally opens by unhooking mission_change.
    tail = src[src.index("_mission_change.configure(on_changed=None)") - 300:]
    assert "gc_freeze.thaw()" in tail
    # ... and disarms, so the gc.callbacks hook does not outlive run().
    assert tail.index("gc_freeze.thaw()") < tail.index("gc_freeze.disarm()")
    assert gc_freeze.armed() is False


# ── Refreeze after an automatic full pass (spec 2026-11-17 stage6b §3) ─────
#
# A gen-2 pass the collector runs on its own walks every object made since
# the last freeze. The engagement-time AI trees stay live, so each pass
# collects nothing and walks more than the last (4 -> 26 ms measured). The
# next service() after such a pass refreezes that just-swept heap with only
# a young-generation sweep. A test's own gc.collect() stands in for the
# automatic pass: the callback cannot tell them apart, by design.

@pytest.fixture
def no_auto_gc():
    """No automatic pass may land mid-test: only the test's own collects
    run (they still reach gc.callbacks). Restores the state found."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()


@pytest.fixture
def gen2_starts():
    """Generations of every collection that STARTS while it is installed."""
    seen: list = []

    def spy(phase, info):
        if phase == "start":
            seen.append(info["generation"])

    gc.callbacks.append(spy)
    try:
        yield seen
    finally:
        gc.callbacks.remove(spy)


def _automatic_full_pass():
    gc.collect()
    assert gc.get_count()[2] == 0


def test_refreeze_after_an_automatic_full_pass_with_growth(
        armed, no_auto_gc, gen2_starts):
    _freeze_now()
    base = gc.get_freeze_count()
    keep = [[i] for i in range(5000)]         # engagement-time growth
    gc_freeze.note_growth()
    _automatic_full_pass()
    del gen2_starts[:]
    assert gc_freeze.service() is True
    assert 2 not in gen2_starts, "the refreeze ran a full pass itself"
    assert gc.get_freeze_count() >= base + len(keep)
    assert gc_freeze.service() is False       # the pass was consumed


def test_no_refreeze_without_growth(armed, no_auto_gc):
    _freeze_now()
    base = gc.get_freeze_count()
    _automatic_full_pass()
    assert gc_freeze.service() is False
    assert gc.get_freeze_count() == base


def test_no_refreeze_without_a_full_pass(armed, no_auto_gc):
    _freeze_now()
    gc_freeze.note_growth()
    assert gc_freeze.service() is False
    gc.collect(1)                             # a young pass only
    assert gc_freeze.service() is False


def test_a_young_pass_after_the_full_pass_blocks_the_refreeze(
        armed, no_auto_gc):
    """Objects promoted into gen 2 since the full pass are unswept: wait
    for the next full pass."""
    _freeze_now()
    base = gc.get_freeze_count()
    gc_freeze.note_growth()
    _automatic_full_pass()
    gc.collect(1)
    assert gc.get_count()[2] > 0
    assert gc_freeze.service() is False
    assert gc.get_freeze_count() == base


def test_no_refreeze_after_thaw(armed, no_auto_gc):
    _freeze_now()
    gc_freeze.note_growth()
    _automatic_full_pass()
    gc_freeze.thaw()
    assert gc_freeze._full_pass is False
    assert gc_freeze._growth is False
    assert gc_freeze._refreezes == 0
    assert gc_freeze.service() is False
    assert gc.get_freeze_count() == 0


def test_no_refreeze_without_a_load_freeze_in_force(armed, no_auto_gc):
    """A dev swap whose load fails thaws and never requests: the heap is
    armed but not frozen. A pass after an AI build must not freeze the
    torn-down mission's leftovers."""
    gc_freeze.thaw()                          # the swap's thaw, no request
    gc_freeze.note_growth()
    _automatic_full_pass()
    assert gc_freeze.service() is False
    assert gc.get_freeze_count() == 0


def test_no_refreeze_while_a_load_request_is_pending(armed, no_auto_gc):
    _freeze_now()
    base = gc.get_freeze_count()
    gc_freeze.note_growth()
    _automatic_full_pass()
    gc_freeze.request()
    assert gc_freeze.service() is False       # ready: the load path wins
    assert gc.get_freeze_count() == base
    assert gc_freeze.service() is True        # the load freeze itself


def test_the_load_freeze_own_collect_is_not_a_pass(armed, no_auto_gc):
    gc_freeze.request()
    assert gc_freeze.service() is False
    gc_freeze.note_growth()                   # a build before the freeze
    assert gc_freeze.service() is True        # load freeze: collect()
    assert gc_freeze._full_pass is False
    assert gc_freeze._growth is False
    gc_freeze.note_growth()
    assert gc_freeze.service() is False


def test_refreezes_are_capped_per_load(armed, no_auto_gc):
    _freeze_now()
    for _ in range(gc_freeze.REFREEZE_CAP):
        gc_freeze.note_growth()
        _automatic_full_pass()
        assert gc_freeze.service() is True
    gc_freeze.note_growth()
    _automatic_full_pass()
    assert gc_freeze.service() is False
    _freeze_now()                             # the next load resets the cap
    gc_freeze.note_growth()
    _automatic_full_pass()
    assert gc_freeze.service() is True


def test_a_cycle_made_after_a_refreeze_still_collects(armed, no_auto_gc):
    _freeze_now()
    gc_freeze.note_growth()
    _automatic_full_pass()
    assert gc_freeze.service() is True
    fired = []

    class _Late:
        pass

    late = _Late()
    late.self_ref = late                      # a reference cycle
    weakref.finalize(late, fired.append, True)
    del late
    gc.collect()
    assert fired == [True]


def test_a_cycle_alive_at_a_refreeze_waits_for_thaw(armed, no_auto_gc):
    """The documented, bounded deferral: the same as a load-time object."""
    _freeze_now()
    fired = []

    class _Born:
        pass

    born = _Born()
    born.self_ref = born
    weakref.finalize(born, fired.append, True)
    gc_freeze.note_growth()
    _automatic_full_pass()
    assert gc_freeze.service() is True
    del born
    gc.collect()
    assert fired == []
    gc_freeze.thaw()
    gc.collect()
    assert fired == [True]


def test_arm_and_disarm_own_the_gc_callback():
    before = list(gc.callbacks)
    gc_freeze.arm()
    try:
        gc_freeze.arm()                       # idempotent
        assert len(gc.callbacks) == len(before) + 1
        _freeze_now()
        gc_freeze.thaw()                      # a teardown keeps the hook
        assert len(gc.callbacks) == len(before) + 1
        gc_freeze.disarm()
        assert gc.callbacks == before
        gc_freeze.disarm()                    # idempotent
        assert gc.callbacks == before
        gc_freeze.arm()
        gc_freeze.disarm()                    # the per-test reset's order
        gc_freeze.thaw()
        assert gc.callbacks == before
        assert gc.get_freeze_count() == 0
    finally:
        gc_freeze.thaw()
        gc_freeze.disarm()
        gc.unfreeze()
    assert gc.callbacks == before


def test_the_callback_only_flags_a_full_pass(armed, no_auto_gc,
                                            gen2_starts):
    """Never freeze or collect inside the collector (3.14.0-3.14.4's
    incremental GC; collector internals): the hook only sets a flag."""
    _freeze_now()
    base = gc.get_freeze_count()
    gc_freeze.note_growth()
    del gen2_starts[:]
    info = {"generation": 2, "collected": 0, "uncollectable": 0}
    gc_freeze._on_gc("start", info)
    assert gc_freeze._full_pass is False
    gc_freeze._on_gc("stop", dict(info, generation=1))
    assert gc_freeze._full_pass is False
    gc_freeze._on_gc("stop", info)
    assert gc_freeze._full_pass is True
    assert 2 not in gen2_starts
    assert gc.get_freeze_count() == base


def test_refreeze_counters(armed, no_auto_gc):
    """A Release capture must show whether refreezes fire: passes seen,
    refreezes run and skips by reason, per load (thaw resets them)."""
    gc_freeze.note_growth()
    _automatic_full_pass()
    gc_freeze.service()                       # not frozen yet: unfrozen
    _freeze_now()
    _automatic_full_pass()
    gc_freeze.service()                       # no-growth
    gc_freeze.note_growth()
    _automatic_full_pass()
    gc.collect(1)
    gc_freeze.service()                       # gen1
    for _ in range(gc_freeze.REFREEZE_CAP):
        gc_freeze.note_growth()
        _automatic_full_pass()
        assert gc_freeze.service() is True
    gc_freeze.note_growth()
    _automatic_full_pass()
    gc_freeze.service()                       # cap
    gc_freeze.service()                       # no pass: counts nothing
    assert gc_freeze.counts() == {
        "passes": 4 + gc_freeze.REFREEZE_CAP,
        "refrozen": gc_freeze.REFREEZE_CAP,
        "skips": {"gen1": 1, "cap": 1, "no_growth": 1, "unfrozen": 1}}
    gc_freeze.thaw()
    assert gc_freeze.counts() == {
        "passes": 0, "refrozen": 0,
        "skips": {"gen1": 0, "cap": 0, "no_growth": 0, "unfrozen": 0}}
