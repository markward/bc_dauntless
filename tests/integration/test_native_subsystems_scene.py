"""The native subsystem stage over a busy combat scene (phase 6 A1). This
was Task 2's differential against the Python stage; Task 8 deleted the
Python stage (ruling R2), so no second implementation is left to compare
with: the scene now holds the native stage to what it must still do.

combat_stress at 16 ships gets the seeded op stream below, and the stage:

* skips nothing (subsystem_step.h THE SKIPS; ruling R8-1: every skip count
  is 0 at the end);
* ran every shield, power, cloak, repair and articulation piece natively
  (articulation: each rigged ship stepped every stage, no Python tick_ship
  for a ship with a row; Stage 3c Task 12) and queued the SDK events --
  the cloak's completions and forced decloaks, the bay's cannot-complete
  and completions, the watchers' crossings -- delivered after the stage's
  walks (Stage 3a, spec §2);
* leaves the mirror agreeing with every Python object (the audit).

* does all of that over the per-tick log of every field it writes and
  every event it posts (tests/helpers/subsystems_scene.py's ``run``). Nothing
  is recorded: the A/B tool compares this scene's rows across commits.

Review Focus 1 is pinned by a handler on shield watchers: a range check on
each face of the first few ships, crossed by the shield regen, writes to
the NEXT ship in the walk (its shields off or on, a sensor slider, its main
battery) when it is delivered, inside the stage but after its walks, so the
write lands for that ship's next stage (spec §2.3). The same handler is on
those ships' battery watchers (Task 4), crossed by a drain or a recharge
through half charge.

Deterministic by construction: no GameLoop tick (AI draws on the unseeded module ``random``), the clock and
``random`` reset before each load, the ops from their own seeded Random.
"""
import App
import pytest

from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.core import loop as game_loop
from engine.core.loop import TICK_DELTA
from tests.helpers import bc_assets
from tests.helpers.subsystems_scene import SHIPS, TICKS, _World, run

@pytest.fixture(autouse=True)
def _clean():
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    nc.reset()
    yield
    nc.reset()


def test_combat_scene_runs_every_piece_natively():
    log, handled, counts, events, skips, rigged, audit = run()
    assert counts["stages"] == TICKS, counts
    assert len(log) == TICKS
    assert skips == {}, skips
    assert audit == [], audit
    # Every shield, power, cloak, repair and articulation piece ran
    # natively (articulation: each rigged ship every stage, no Python
    # tick_ship), and their SDK events were queued and delivered inside the
    # stage, after its walks (the handler's writes among them).
    ships = int(SHIPS) + 1
    assert rigged < ships, "the scene needs rigless ships too"
    assert counts["articulation"] == rigged * TICKS, (counts, rigged)
    assert "articulation_python_ticks" not in counts, counts   # 3e Task 6
    assert counts["entries"] > 0, counts
    for kind in ("CLOAK_DONE", "DECLOAK", "REPAIR_CANNOT",
                 "REPAIR_DONE", "SHIELD_CROSS", "BATTERY_CROSS"):
        assert events.get(kind, 0) > 0, (kind, events)
    # The scene is what it claims: the handler wrote in the stage, and the
    # stage had work of every kind to do.
    assert handled["in_stage"] > 0, handled
    rows = [r for snap, _ in log for r in snap]
    assert any(r[0] == "repair" and r[2] for r in rows), "no repair queued"
    assert any(r[0] == "repair" and r[3] for r in rows), \
        "no repair could not be completed"
    assert {r[2] for r in rows if r[0] == "cloak"} == {0, 1, 2, 3}
    evs = [e for _, es in log for e in es]
    assert any(e[1] and e[2] == "watcher" for e in evs)
    assert any(e[1] and e[2] == "battery" for e in evs), \
        "no battery crossing in the stage"
    assert any(e[1] and e[2] == "handler" for e in evs)
    assert any(e[1] and e[2] not in ("handler", "watcher")
               for e in evs), "no stage-posted event besides ours"


def test_scene_audit_is_clean(monkeypatch):
    """The scene under the audit: no skip, and every mirrored field the
    Python objects still hold agrees with its row (the fields the stage
    writes are owned by the rows, Stage 3a, so they leave the audit)."""
    monkeypatch.setenv("DAUNTLESS_NATIVE_AUDIT", "1")
    _log, _handled, _counts, _events, skips, _rigged, audit = run()
    assert skips == {}, skips
    assert audit == [], audit


def test_a_ship_whose_shields_start_at_zero_gets_float_ramps():
    """A face never ramped holds None in Python; its first ramp must land as
    a float even when it is 0.0 (the native stage must not skip it as
    identical to the mirror's encoded 0.0)."""
    with pytest.MonkeyPatch.context() as mp:
        world = _World(mp)
        try:
            gens = []
            for ship in world.ships:
                gen = ship.GetShields()
                if gen is None:
                    continue
                gen._current_shields = [0.0] * 6
                gen._ramp_fraction = [None] * 6
                gens.append(gen)
            assert gens
            for _ in range(60):
                world.tick += 1
                App.g_kTimerManager._time += TICK_DELTA
                game_loop._update_ship_subsystems()
                effect_queue.boundary()
                nc.drain(boundary=True)
            for gen in gens:
                assert all(isinstance(r, float) for r in gen._ramp_fraction), \
                    gen._ramp_fraction
            nc._failures.clear()
            nc.audit_mirror()
            assert list(nc._failures) == [], nc._failures
        finally:
            world.close()
