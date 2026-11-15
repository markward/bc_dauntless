"""The native subsystem stage's driver (phase 6 A1; engine/appc/
native_subsystems.py): the shield, power, cloak and repair pieces are
native only (Task 8) and walk each set in one call (Stage 3a), articulation
is each ship's last piece (native, Stage 3c Task 12) with its render push
in Python after the walk, a ship with no row keeps the Python tick_ship
(until Stage 3e), and a piece the mirror cannot run is skipped, counted and
logged once (subsystem_step.h THE SKIPS; rulings R8-1, R8-2).
"""
import random

import App
import pytest

from engine.appc import articulation, pose_sink
from engine.appc import native_combat as nc
from engine.appc import native_subsystems
from engine.core import loop as game_loop
from engine.appc import articulated_part
from tests.helpers import bc_assets, headless_mission
from tests.helpers.rig_all_ships import rig_all_ships
from tests.helpers.rowless import forget_row

TICKS = 40      # past the first shield charge (tick 30 or 31)


@pytest.fixture(autouse=True)
def _clean():
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    nc.reset()
    yield
    nc.reset()
    articulated_part.reset()


def _world(mp, audit=False):
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", "2")
    App.g_kTimerManager._time = 0.0
    random.seed(0)
    headless_mission.clear_in_flight()
    headless_mission.load("engine.dev_missions.combat_stress")
    env = {}
    if audit:
        env["DAUNTLESS_NATIVE_AUDIT"] = "1"
    nc.configure(env)
    # Every ship rigged: its native ARTICULATION piece steps it every tick,
    # and its parts swing (the after-walk render push runs) for the first
    # two seconds.
    rig_all_ships()


def _spy(mp, calls):
    """Every Python call of the stage: articulation.tick_ship, logged
    (ship name, dt) and then run."""
    orig_tick = articulation.tick_ship

    def tick_ship(ship, dt, _orig=orig_tick):
        calls.append(("articulation", ship.GetName(), dt))
        return _orig(ship, dt)
    mp.setattr(articulation, "tick_ship", tick_ship)


def test_nothing_comes_back_to_python():
    """Every shield, power, cloak, repair and articulation piece is native:
    each rigged ship is articulated natively every stage, no Python
    tick_ship runs, and nothing is skipped or refused."""
    from engine.appc.ship_iter import iter_non_rock_ships
    calls = []
    with pytest.MonkeyPatch.context() as mp:
        _world(mp)
        names = [s.GetName() for s in iter_non_rock_ships()]
        _spy(mp, calls)
        native_subsystems.reset_counts()
        for _ in range(TICKS):
            App.g_kTimerManager._time += game_loop.TICK_DELTA
            game_loop._update_ship_subsystems()
        counts = native_subsystems.counts()
    assert len(names) == 3, names
    assert counts["stages"] == TICKS, counts
    assert counts["articulation"] == 3 * TICKS, counts
    assert "articulation_python_ticks" not in counts, counts
    assert counts["sessions"] == TICKS, counts
    assert calls == []
    assert native_subsystems.skip_counts() == {}
    assert native_subsystems.articulation_refusals() == {
        "rig": 0, "state": 0, "math": 0, "no_row": 0}


def _after_walk_hook(mp, fn):
    """Run `fn(ship)` in the driver's after-walk Python (the render push of
    a ship whose parts moved: pose_sink), the place tick_ship's side effects
    ran before Stage 3c Task 12."""
    mp.setattr(pose_sink, "_sink", fn)   # restored with the patch


def test_a_ship_that_loses_a_subsystem_after_the_walk(monkeypatch):
    """Python after the walk (Stage 3a; the articulation render push since
    Stage 3c Task 12): a detach it makes lands for the next stage -- the
    walk reads the ship's ref then (the detach pushed it). Here the first
    ship's render push detaches the next ship's cloak and bay while the
    cloak is mid-transition and the bay has work: both moved in that tick's
    walk, neither moves the next tick, and nothing is skipped (a None ref
    is no call)."""
    from engine.appc.ship_iter import iter_non_rock_ships
    with pytest.MonkeyPatch.context() as mp:
        _world(mp)
        ships = list(iter_non_rock_ships())
        victim = next(s for s in ships[1:]
                      if s.GetCloakingSubsystem() is not None)
        cloak = victim.GetCloakingSubsystem()
        bay = victim.GetRepairSubsystem()
        sub = victim.GetSensorSubsystem()
        sub.SetCondition(sub.GetMaxCondition() * 0.5)
        bay._queue.append(sub)
        cloak.StartCloaking()
        game_loop._update_ship_subsystems()
        before = (cloak._transition_elapsed, sub._condition)

        def detach(ship):
            if ship is ships[0]:
                victim._cloaking_subsystem = None
                victim._repair_subsystem = None
        _after_walk_hook(mp, detach)
        game_loop._update_ship_subsystems()
        during = (cloak._transition_elapsed, sub._condition)
        game_loop._update_ship_subsystems()
        after = (cloak._transition_elapsed, sub._condition)
    assert before[0] > 0.0          # the cloak was moving
    assert during[0] > before[0]    # the walk ran before the detach
    assert during[1] > before[1]
    assert after == during          # neither piece ran since
    assert native_subsystems.skip_counts() == {}


def test_a_dropped_row_skips_its_pieces(capsys):
    """Ruling R8-2: a ship with no row while it lives on (row-less via
    forget_rows (3e Task 6): since Stage 3e only a test can make one) has
    no Python stage to go to: its shield, power, cloak and repair pieces
    are SKIPPED, counted and logged once; its articulation is a refusal
    (Stage 3e Task 6, articulation_refusals no_row): no Python tick_ship.
    Ship 0's render push (after the walk) forgets ship 0's own row and a
    later ship's: nothing is skipped that tick (the walk was over), and
    both are NO_ROW the next (no Python runs inside a walk, so no row is
    ever lost mid-walk)."""
    from engine.appc.ship_iter import iter_non_rock_ships
    calls = []
    with pytest.MonkeyPatch.context() as mp:
        _world(mp)
        ships = list(iter_non_rock_ships())
        assert all(isinstance(s.__dict__.get("_nslot"), int) for s in ships)
        _spy(mp, calls)
        dropped = []

        def drop(ship):
            if ship is ships[0] and not dropped:
                for s in (ships[0], ships[2]):
                    # After the walk: its queued entries are skipped as
                    # gone (not what this pins).
                    forget_row(s, pending_ok=True)
                    dropped.append(s.__dict__.get("_nslot"))
        _after_walk_hook(mp, drop)
        native_subsystems.reset_counts()
        for _ in range(2):
            game_loop._update_ship_subsystems()
        skips = native_subsystems.skip_counts()
        counts = native_subsystems.counts()
    assert dropped == [None, None]      # the rows are gone
    four = ("SHIELD", "POWER", "CLOAK", "REPAIR")
    # Ships 0 and 2 on tick 1 (NO_ROW). A piece the ship lacks entirely (no
    # cloak) is still one skip: the ship's row is what the walk could not
    # read.
    assert skips == dict([((p, "NO_ROW"), 2) for p in four]), skips
    # Articulation ran natively for every row on both ticks; the two
    # row-less ships on tick 2 were refused, with no Python tick_ship.
    assert counts["articulation"] == len(ships) + 1, counts
    assert native_subsystems.articulation_refusals()["no_row"] == 2
    assert calls == [], calls
    err = capsys.readouterr().err
    assert err.count("skip NO_ROW)") == len(four), err
    # Logged ONCE per (piece, reason), however often it recurs -- and the
    # line says the freeze lasts: a ship without its row is never run again.
    assert err.count("SHIELD skipped") == 1, err
    for line in err.splitlines():
        if "skip NO_ROW" in line:
            assert "persists" in line, line


def test_a_skip_is_an_audit_failure():
    """Under DAUNTLESS_NATIVE_AUDIT=1 every skip is an audit failure (ruling
    R8-1): a generator with no row (forget_rows) reads unrepresentable from
    its
    ship (a REF skip) and from the plant's consumer list (the whole plant
    is a CONSUMER skip), and the stage never calls a Python copy for
    either."""
    from engine.appc.ship_iter import iter_non_rock_ships
    with pytest.MonkeyPatch.context() as mp:
        _world(mp, audit=True)
        ship = list(iter_non_rock_ships())[1]
        gen = ship.GetShields()
        # The world's queued entries are skipped as gone (not pinned here).
        forget_row(gen, pending_ok=True)
        nc._failures.clear()
        native_subsystems.reset_counts()
        game_loop._update_ship_subsystems()
        failures = list(nc._failures)
        skips = native_subsystems.skip_counts()
    assert skips == {("SHIELD", "REF"): 1, ("POWER", "CONSUMER"): 1}, skips
    assert ("subsystem stage", "skip SHIELD REF") in failures, failures
    assert ("subsystem stage", "skip POWER CONSUMER") in failures, failures


def test_the_entry_kinds_are_the_queues_stage_kinds():
    """Every entry kind the walk queues is one of the effect queue's stage
    kinds, by the same name, and each is delivered (effect_queue._DELIVER);
    there is no mid-walk event handler left (Stage 3a)."""
    from engine.appc import effect_queue
    effects = native_subsystems._EFFECTS
    stage = {effect_queue.KIND_NAMES[k] for k in effect_queue.STAGE_KINDS}
    assert set(effects) == stage == {
        "SHIELD_CROSS", "BATTERY_CROSS", "BREACH", "DECLOAK", "CLOAK_DONE",
        "REPAIR_CANNOT", "REPAIR_DONE"}
    for k in effect_queue.STAGE_KINDS:
        name = effect_queue.KIND_NAMES[k]
        assert effect_queue._DELIVER[k].__name__ == "_" + name.lower(), name
    assert not hasattr(native_subsystems, "_EVENT_HANDLERS")


@pytest.mark.parametrize("target", [
    "engine.appc.ship_iter.iter_ships",
    "engine.appc.ship_iter.iter_non_rock_ships",
    "engine.appc.ship_iter.iter_set_objects"])
def test_a_patched_roster_raises(monkeypatch, target):
    """Ruling R8-5 (A4): the driver walks the sets itself, so a roster a
    caller patched (a test feeding the stage its own ships) would be
    ignored -- the stage raises instead of silently running none of them.
    tests/helpers/subsystem_stage.py is how a test ticks its own ships."""
    nc.configure({})
    native_subsystems.reset_counts()
    monkeypatch.setattr(target, lambda *a, **k: iter(()))
    with pytest.raises(RuntimeError, match="roster .* is patched"):
        game_loop._update_ship_subsystems()
    assert native_subsystems.counts()["stages"] == 0
    monkeypatch.undo()
    game_loop._update_ship_subsystems()         # stock again: runs
    assert native_subsystems.counts()["stages"] == 1
