"""One Tau Ceti shuttle flies a whole round trip in free roam: out of the
Starbase 12 bay, through warp to the Dry Docks, twice round a dry dock, back
through warp and into the bay. Pins the service's legs together.

Measured 2026-10-26 (headless, 1 s steps): see the printed line; shuttle 1's
first cycle is 505 s. Holds (a bay taken, an orbit band full) can
stretch a cycle to ~1,600 s with ten shuttles queueing, so the bound is
1,800 s: the worst case plus margin.

Headless, ships report GetRadius() == 0 (the host seeds it at realise), so
the second test seeds the radii the game gives these models and flies the
warp flythrough the game flies. Without them the trip never meets BC's
Intercept treating Starbase 12 (radius 296 GU) as a "very large ship" in the
shuttle's way, which live sent the fly-out circling the station at in-system
warp speed (2026-10-26).
"""
import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host  # noqa: E402

from tests.helpers import headless_mission as hm  # noqa: E402
from tests.helpers import shuttle_steps  # noqa: E402
from tests.integration.test_home_stations_free_roam import (  # noqa: E402
    _warp_to_starbase_12)
from tests.integration.test_quickbattle_setup_e2e import world  # noqa: E402,F401

_BOUND_S = 1800
_ORDER = ["UNDOCKING", "DEPARTING", "WARPING_OUT", "TO_DOCK", "CIRCLING",
          "LEAVING_DOCKS", "WARPING_BACK", "APPROACHING", "ENTERING",
          "DOCKED"]
_HOLDS = {"WAITING"}
# Live radii (GU), as host_loop._seed_ship_radius computes them from the
# models' boxes: FedStarbase.nif and the Shuttle's NIF.
_LIVE_RADII = {"Starbase 12": 296.4}
_LIVE_SHUTTLE_RADIUS = 0.16
# The open-space legs, flown straight: a turn, a 400 GU/s jump and the last
# 150 GU at impulse (~45 s headless). Circling the station never ends.
# Seconds FLOWN: an APPROACHING shuttle holding at its point outside the bay
# while other shuttles enter (s.held) is a hold, not the leg; with ten
# shuttles it can last minutes.
_LEG_BOUND_S = {"DEPARTING": 120, "APPROACHING": 120}
# Both generators the trip draws from, seeded as tests/unit/
# test_shuttle_service.py seeds them: the service's own (the dry dock) and
# the gameplay one (the AI's draws). Unseeded, each process flew a
# different trip.
_SEED = 1701


def _seed_live_radii():
    import App
    for pSet in App.g_kSetManager.GetAllSets():
        for obj in pSet.GetClassObjectList(App.CT_SHIP):
            if obj.GetRadius() > 0.0:
                continue
            if obj.GetName() in _LIVE_RADII:
                obj.SetRadius(_LIVE_RADII[obj.GetName()])
            elif obj.GetName().startswith("SB12 Shuttle"):
                obj.SetRadius(_LIVE_SHUTTLE_RADIUS)


def _fly_round_trip(capsys, monkeypatch, live=False):
    import random
    import App
    from engine.systems import shuttle_service as ss
    from engine.systems import system_loader
    _dauntless_host.shuttle_set_rng(random.Random(_SEED))
    App.g_kSystemWrapper.SetRandomSeed(_SEED)
    player = _warp_to_starbase_12()
    system_loader.ensure_loaded(player)
    hm.tick(2.0)
    first = ss.roster()[0]
    assert first.name == "SB12 Shuttle 1"
    seen = [first.phase.name]   # phase changes, in order, as entered: a
    # headless warp can start and end in one tick. Every enter, the C legs'
    # and the binding's, through the step observer (T19b S7c).

    def _recording_enter(args, _orig):
        shuttle, phase = args
        if shuttle is first:
            seen.append(phase.name)
        _orig(*args)

    shuttle_steps.observe(monkeypatch, "enter", _recording_enter)
    docks = set()
    leg_s = {}         # seconds flown in each phase (sampled each second)
    held_s = 0         # seconds held outside the bay (APPROACHING, held)
    elapsed = 2
    while elapsed < _BOUND_S:
        if live:
            _seed_live_radii()
        hm.tick(1.0)
        elapsed += 1
        name = first.phase.name
        if first.phase is ss.Phase.APPROACHING and first.held:
            held_s += 1
        else:
            leg_s[name] = leg_s.get(name, 0) + 1
        if first.phase is ss.Phase.CIRCLING and first.dock_name:
            docks.add(first.dock_name)
        if name == "DOCKED" and len(seen) > 1:
            if seen[-1] != "DOCKED":    # _dock sets it without _enter
                seen.append(name)
            break
    else:
        pytest.fail("no round trip in %d s: %s %s" % (_BOUND_S, seen, leg_s))
    print("round trip: %d s, phases %s, docks %s, legs %s, held %d s" % (
        elapsed, seen, docks, leg_s, held_s))
    # Ordered subsequence: every leg in order; only holds may interleave.
    # (It starts launched, so a leading DOCKED may or may not be seen.)
    steps = [p for p in seen if p not in _HOLDS]
    if steps[0] == "DOCKED":
        steps = steps[1:]
    assert steps == _ORDER, seen
    assert len(docks) == 1 and docks <= {"Dry Dock", "Dry Dock2", "Dry Dock3"}
    assert _dauntless_host.shuttle_losses() == []
    # Docked again: out of the world, in no set at all.
    import App
    assert first.ship.GetContainingSet() is None
    assert not [pSet.GetName() for pSet in App.g_kSetManager.GetAllSets()
                if pSet.GetObject(first.name) is not None]
    assert "[shuttles]" not in capsys.readouterr().out
    return leg_s


def test_a_shuttle_completes_a_round_trip(world, capsys, monkeypatch):
    _fly_round_trip(capsys, monkeypatch)


def test_a_round_trip_with_live_radii_flies_its_open_legs_straight(
        world, capsys, monkeypatch):
    from engine.appc import warp
    warp.configure_warp_vfx(enabled=lambda: True,
                            vantage_of=lambda key: (10.0, 20.0, 0.0))
    try:
        leg_s = _fly_round_trip(capsys, monkeypatch, live=True)
    finally:
        warp.configure_warp_vfx()
    for leg, bound in _LEG_BOUND_S.items():
        assert leg_s[leg] <= bound, (leg, leg_s)


def test_a_round_trip_after_a_campaign_mission_warped_in_the_same_process(
        capsys, monkeypatch, tmp_path):
    """Both scenarios in one test, the per-test reset between them exactly
    as pytest runs it (checkpoint A sweep R1, Ruling CPA-20 (2)). E6M3
    imports AI.PlainAI.Warp, whose ET_AI_EXITED_WARP is taken at import and
    kept for the process; the reset once put the event-type counter back to
    1200, so Quick Battle's ET_PRELOAD_DONE was the same number, every
    shuttle warp exit reached its StartSimulation2 and a battle parked the
    recreated player in the Starbase 12 bay mouth for the rest of the trip.
    """
    import App
    import tests.conftest as conftest
    from engine.systems import shuttle_service as ss
    hm.load("Maelstrom.Episode6.E6M3.E6M3")
    import AI.PlainAI.Warp as W
    held = (W.ET_TOW_INCREMENT, W.ET_AI_EXITED_WARP)

    conftest._reset_leakable_engine_globals_body()

    from tests.host.test_quickbattle_boot import _fresh_quickbattle_loader
    from engine.quickbattle import presets, spawn
    from engine.ui.quick_battle_setup_panel import QuickBattleSetupPanel
    _hl, controller = _fresh_quickbattle_loader(monkeypatch)
    controller.loader.load_quickbattle()
    panel = QuickBattleSetupPanel(
        on_start=lambda: controller.loader.start_quickbattle(),
        presets=presets.load_presets(tmp_path / "p.json"))
    panel.open()
    panel.render_payload()
    try:
        import QuickBattle.QuickBattle as QB
        assert QB.ET_PRELOAD_DONE not in held
        assert App.g_kSetManager.GetSet("QuickBattleRegion") is not None
        _fly_round_trip(capsys, monkeypatch)
        assert not ss._battle_running()
    finally:
        spawn.set_provider(None)


def test_a_mission_swap_with_shuttles_out_logs_no_reset_failure(
        world, caplog, monkeypatch):
    """The game's swap (HostController._drain_pending_swap) takes every
    shuttle out while the ships still have their native rows, so it logs
    no "taking SB12 Shuttle N out on reset failed ... no native record"
    (checkpoint A sweep R1, Ruling CPA-20 (3)). Its shuttle reset runs after
    DeleteAllSets, which releases the shuttles without freeing their rows
    (a row-less ship comes only from a test's forget_rows); taking them out
    after it, in no set, posts no ET_EXITED_SET to the old mission's
    handlers. Measured: this passed before the per-test reset's fix too."""
    import logging
    import random
    import App
    from engine.systems import shuttle_service as ss
    from engine.systems import system_loader
    hl, controller, _panel, _QB = world
    _dauntless_host.shuttle_set_rng(random.Random(_SEED))
    App.g_kSystemWrapper.SetRandomSeed(_SEED)
    player = _warp_to_starbase_12()
    system_loader.ensure_loaded(player)
    hm.tick(90.0)
    out = [s.name for s in ss.roster()
           if s.ship is not None and s.ship.GetContainingSet() is not None]
    assert out, [(s.name, s.phase.name) for s in ss.roster()]

    class _StubLoader:
        def load(self, name):
            return None

    controller.loader = _StubLoader()
    controller.pending_swap = "SomeMission"
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        controller._drain_pending_swap()
    failed = [r.getMessage() for r in caplog.records
              if "on reset failed" in r.getMessage()]
    assert failed == [], (out, failed)
    assert ss.roster() == []


def test_the_per_test_reset_with_shuttles_out_logs_no_reset_failure(
        world, caplog, monkeypatch):
    """The per-test reset (tests/conftest.py) takes every shuttle out before
    it frees the native rows (native_combat.forget_rows / combat_clear),
    as the game's swap does before its rows go (checkpoint A sweep R1,
    Ruling CPA-20 (3)). It once ran shuttle_service.reset() after them, so
    each shuttle still out logged "taking SB12 Shuttle N out on reset failed
    ... no native record" at every such test's teardown."""
    import logging
    import random
    import App
    import tests.conftest as conftest
    from engine.systems import shuttle_service as ss
    from engine.systems import system_loader
    _dauntless_host.shuttle_set_rng(random.Random(_SEED))
    App.g_kSystemWrapper.SetRandomSeed(_SEED)
    player = _warp_to_starbase_12()
    system_loader.ensure_loaded(player)
    hm.tick(90.0)
    out = [s.name for s in ss.roster()
           if s.ship is not None and s.ship.GetContainingSet() is not None]
    assert out, [(s.name, s.phase.name) for s in ss.roster()]
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        conftest._reset_leakable_engine_globals_body()
    failed = [r.getMessage() for r in caplog.records
              if "on reset failed" in r.getMessage()]
    assert failed == [], (out, failed)
    assert ss.roster() == []
