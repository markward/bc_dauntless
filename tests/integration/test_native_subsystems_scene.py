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

Deterministic by construction: no GameLoop tick (AI draws on the unseeded
module ``random``), the clock and ``random`` reset before each load, the ops
from their own seeded Random.

KNOWN, PRE-EXISTING (recorded in the Stage 3e final fix wave): the scene's
SHIELD_CROSS entry counts and its shield rows depend on what the process
ran before it (measured on Stage 3e HEAD 35e3ff2b8, before the roster went
native: a shield crossing's count moves with the test order), so
``_stage_trace``'s digest leaves the entry counts out. A test-isolation
smell older than Stage 3e, not caused by it; not chased here.
"""
from tests.helpers import sub_members as _sm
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
                _sm.put(gen, _current_shields=[0.0] * 6)
                _sm.put(gen, _ramp_fraction=[None] * 6)
                gens.append(gen)
            assert gens
            for _ in range(60):
                world.tick += 1
                App.g_kTimerManager._time += TICK_DELTA
                game_loop._update_ship_subsystems()
                effect_queue.boundary()
                nc.drain(boundary=True)
            for gen in gens:
                assert all(isinstance(r, float) for r in _sm.get(gen, '_ramp_fraction')), \
                    _sm.get(gen, '_ramp_fraction')
            nc._failures.clear()
            nc.audit_mirror()
            assert list(nc._failures) == [], nc._failures
        finally:
            world.close()


# ── The stage's roster: today's order (native App layer Stage 3e Task 8) ────

def _python_roster():
    """The roster the stage walked before Stage 3e Task 8, per set: a copy
    of the deleted ``ship_iter.iter_non_rock_ship_sets`` (the sets in
    ``g_kSetManager._sets`` order, each set's ``_objects`` in slot order with
    multiplicity, its ships that are not rocks; sets with none passed)."""
    from engine.appc.ships import ShipClass
    from engine.rocks.rock import RockClass
    out = []
    for _name, pSet in list(App.g_kSetManager._sets.items()):
        ships = [o for o in list(getattr(pSet, "_objects", {}).values())
                 if isinstance(o, ShipClass) and not isinstance(o, RockClass)]
        if ships:
            out.append(ships)
    return out


# sha256 of _stage_trace's JSON, recorded on HEAD 35e3ff2b8 (the stage's
# roster built in Python by ship_iter.iter_non_rock_ship_sets, handles read
# from the handle), by this very trace code, before the roster went native.
_HEAD_STAGE = {
    "native_subsystems_scene":
        "257ad5b1abac16eef6edac94b5a15a7e0f06221db65aa22995953be6404f1a87",
    "k1_gameloop_ai":
        "fa5b471c5d5fc4f3d7ea87b94c11bcc2354d2fc7174c4e14cc8d80fb8ebfcad4",
}


def _stage_trace(scene, monkeypatch):
    """Every subsystem stage of one stock scene: each per-set walk (its
    ships, by name and first-seen number, in the order it ran them; the
    ships whose pose moved or whose flag flipped; how many it articulated;
    its skips), each after-walk render push, in order.
    Not digested: the entry counts and the scene's golden rows, which
    depend on what the process ran before (measured on HEAD: a shield
    crossing's count moves with the test order; the walks and pushes do
    not). Returns (digest, stages, stages whose walks were not the Python
    roster's sets, the trace's JSON)."""
    import hashlib
    import json

    from engine.appc import native_subsystems, pose_sink
    from tests.helpers import golden_fight, subsystems_scene
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    seen = {}
    trace = []
    walks = []
    disorder = []

    def canon(o):
        return "%s#%d" % (o.GetName(), seen.setdefault(id(o), len(seen)))

    def name_of(h):
        o = nc.row_object(h) if h >= 0 else None
        return "row-less" if o is None else canon(o)

    real_run = nc._h.combat_subsys_run

    def run_spy(*args, **kw):
        out = real_run(*args, **kw)
        handles = args[0] if args[0] is not None else list(out.ships)
        walk = [name_of(h) for h in handles]
        walks.append(walk)
        trace.append(["walk", walk,
                      [name_of(h) for h in out.pose_changed],
                      [name_of(h) for h in out.flag_flipped],
                      out.art_stepped, len(nc._h.combat_subsys_skips(out))])
        return out
    monkeypatch.setattr(nc._h, "combat_subsys_run", run_spy)
    real_notify = pose_sink.notify

    def notify_spy(ship):
        trace.append(["notify", canon(ship)])
        return real_notify(ship)
    monkeypatch.setattr(pose_sink, "notify", notify_spy)
    real_step = native_subsystems.step_all
    stages = [0]

    def step_spy(dt):
        want = [[canon(s) for s in ships] for ships in _python_roster()]
        at = len(walks)
        stages[0] += 1
        trace.append(["stage"])
        try:
            return real_step(dt)
        finally:
            if walks[at:] != want:
                disorder.append((stages[0], want, walks[at:]))
    monkeypatch.setattr(native_subsystems, "step_all", step_spy)
    if scene == "native_subsystems_scene":
        subsystems_scene.run()
    else:
        golden_fight.run_scene(scene, golden_fight.SCENES[scene].arm)
    blob = json.dumps(trace)
    return (hashlib.sha256(blob.encode()).hexdigest(), stages[0], disorder,
            blob)


@pytest.mark.parametrize("scene", sorted(_HEAD_STAGE))
def test_stage_roster_order_equals_head_on_stock_scenes(scene, monkeypatch,
                                                         tmp_path):
    """The subsystem stage walks the native roster (Stage 3e Task 8, spec
    2026-11-14-native-app-stage3e-close §5.5): each stage's per-set walks
    are the Python roster's sets, ship for ship and in order, and the
    trace of every walk and after-walk push is the one recorded on HEAD
    before the change."""
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    try:
        digest, stages, disorder, blob = _stage_trace(scene, monkeypatch)
    finally:
        if nc._h.combat_k3_open():
            nc._h.combat_k3_abandon()
        if nc._h.combat_k2_open():
            nc._h.combat_k2_abandon()
    print("stage trace", scene, stages, digest)
    assert stages > 100, stages
    assert disorder == [], disorder[:3]
    if digest != _HEAD_STAGE[scene]:
        import json
        # Only the digest was recorded on HEAD: keep this run's trace to
        # read (each entry is a walk, an after-walk push or a stage mark).
        path = tmp_path / ("stage_trace_%s.json" % scene)
        path.write_text(blob)
        raise AssertionError(
            "stage trace digest %s is not HEAD's %s; this run's trace "
            "(%d entries) is in %s" % (digest, _HEAD_STAGE[scene],
                                       len(json.loads(blob)), path))
