"""Native App layer Stage 5b, Task 1: the fire chain's effect differential
(spec docs/superpowers/specs/2026-11-16-native-app-stage5b-fire-design.md
§2.1; plan Task 1), as recorded vectors since C runtime phase 2 hygiene
Task 2 slice 2.1.

A run of the start-firing world (tests/helpers/fire_diff.py) leaves its
effects: rows, ``__dict__``s, owned fields, the fire events in delivery
order, the counters and both RNG streams. The frozen Python fire chain's
effects were recorded as cases of tests/fixtures/fire_effect_vectors.json.gz
while it still agreed with the C (tests/helpers/fire_vectors.py), and each
run here is held to its case: the scenario table for every weapon kind, and
32 seeded fire scenes of 40 steps each.

The differential ran 64 seeds; 32 are recorded, to keep the file under
1 MB (each scene's first and last full step state is about 14 KB
compressed). Seeds 0-31 hold every value of every scene axis the 64 held:
no field, a sphere or a disc, a nebula or none, one FireScript or two, each
of the four FireScript keyword sets, one to three weapon systems, a target
set or not (and every field x nebula x FireScripts combination)."""
import pytest

_h = pytest.importorskip("_dauntless_host")

from engine.appc import native_combat as nc
from tests.helpers import fire_diff, fire_vectors

#: kind -> (firer and target kinds, the firer's weapon-system getter).
_KINDS = {
    "phaser": (("Galaxy", "Vorcha"), "GetPhaserSystem"),
    "pulse": (("Vorcha", "Galaxy"), "GetPulseWeaponSystem"),
    "torpedo": (("Galaxy", "Vorcha"), "GetTorpedoSystem"),
    "tractor": (("Galaxy", "Vorcha"), "GetTractorBeamSystem"),
}


def _scenario(scenario, kind):
    """(build, act) of one scenario-table run: `kind`'s StartFiring at the
    target after `scenario`."""
    kinds, getter = _KINDS[kind]

    def build(mp):
        w = fire_diff.World(mp, kinds=kinds)
        if kind == "tractor":
            w.firer.GetTractorBeamSystem().TurnOn()     # off by default
        fire_diff.SCENARIOS[scenario](w, mp)
        return w

    def act(w, mp):
        system = getattr(w.firer, getter)()
        assert system is not None, (kind, getter)
        return system.StartFiring(w.target)
    return build, act


def scenario_case(scenario, kind):
    """The scenario-table run of `kind` after `scenario`, held to its case
    ``start_firing/<kind>/<scenario>`` (shared with tests/unit/
    test_start_firing_kinds_native.py); the engine run."""
    build, act = _scenario(scenario, kind)
    return fire_vectors.run_case(
        fire_vectors.FIRE_EFFECT, "start_firing/%s/%s" % (kind, scenario),
        build, act, reference=fire_vectors.oracle_run(build, act))


def _scenario_run(scenario, kind):
    build, act = _scenario(scenario, kind)
    return fire_diff.run("engine", build, act)


def _scene_run(seed):
    return fire_diff.run("engine", fire_diff.fire_scene(seed),
                         fire_diff.fire_scene_steps(40), seed=seed)


# ── The runs equal their recorded cases ─────────────────────────────────────

@pytest.mark.parametrize("scenario", sorted(fire_diff.SCENARIOS))
@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_oracle_runs_equal_the_live_python(scenario, kind):
    scenario_case(scenario, kind)


#: The seeded fire scenes (fixed seeds, 40 steps of 0.2 s each; see the
#: module docstring for why 32).
_SCENE_SEEDS = range(32)


@pytest.mark.parametrize("seed", _SCENE_SEEDS)
def test_seeded_fire_scene_oracle_equals_live(seed):
    build = fire_diff.fire_scene(seed)
    act = fire_diff.fire_scene_steps(40)
    fire_vectors.run_case(
        fire_vectors.FIRE_EFFECT, "fire_scene/%d" % seed, build, act,
        seed=seed, reference=fire_vectors.oracle_run(build, act, seed))


def test_the_recorded_fire_scenes_are_the_seeds_run():
    """No case outlives its seed: the file holds exactly the scenes run."""
    from tests.helpers import contract_vectors as cv
    names = {n for n in cv.load_cases(fire_vectors.FIRE_EFFECT)["cases"]
             if n.startswith("fire_scene/")}
    assert names == {"fire_scene/%d" % s for s in _SCENE_SEEDS}


def test_the_harness_is_deterministic():
    """Two engine runs of one scene are equal: no id, handle or address
    leaks into the effects."""
    a, b = _scene_run(3), _scene_run(3)
    assert a == b, fire_diff.first_difference(a, b)
    a = _scenario_run("nothing", "phaser")
    b = _scenario_run("nothing", "phaser")
    assert a == b, fire_diff.first_difference(a, b)
    assert a["outcome"] == ("ok", ("NoneType", None))


def test_only_fire_fallbacks_is_left_out_of_the_counters():
    """fire_fallbacks (B13: which path a native body took, never counted by
    the oracle's Python bodies) is no effect. Every other counter is
    compared. (The scalar push's counter, fast_pushes, went with the
    descriptors: T20 slice 20-G1.)"""
    counts = _scenario_run("nothing", "phaser")["effects"]["nc"]
    assert "fire_fallbacks" not in counts
    assert "fast_pushes" not in nc.counts()
    assert set(counts) == set(nc.counts()) - {"fire_fallbacks"}


def test_the_scenes_fire():
    """The comparison is about something: the phaser run latches and fires,
    the scene fires and picks subsystems."""
    run = _scenario_run("nothing", "phaser")
    assert any(e[0] == "ET_WEAPON_FIRED" for e in run["events"])
    picked = [s for s in range(8) if any(
        r["sync"] is not None for r in _scene_run(s)["trace"])]
    assert picked


@pytest.mark.parametrize("scenario", ["nebula_core", "nebula_band"])
def test_the_nebula_scenarios_conceal_and_latch(monkeypatch, scenario):
    """Anti-vacuity for the latch: the core sits above LOCK_BREAK_T, the
    band inside [LOCK_BREAK_T - HYSTERESIS, LOCK_BREAK_T), and a StartFiring
    run at either ends with the firer latched against the target, so
    effects["latch"] is compared with content."""
    from engine.appc import sensor_detection as sd
    w = fire_diff.World(monkeypatch)
    try:
        fire_diff.SCENARIOS[scenario](w, monkeypatch)
        conceal = sd.concealment_at(w.target)
        if scenario == "nebula_core":
            assert conceal >= sd.LOCK_BREAK_T
        else:
            assert sd.LOCK_BREAK_T - sd.HYSTERESIS <= conceal \
                < sd.LOCK_BREAK_T
    finally:
        w.close()
    for kind in sorted(_KINDS):
        run = _scenario_run(scenario, kind)
        (firer, target), _getter = _KINDS[kind]
        # The tractor's StartFiring has no detectability gate: only the
        # band scenario's own can_detect latched it.
        want = [] if (kind, scenario) == ("tractor", "nebula_core") \
            else [firer]
        assert run["effects"]["latch"][target] == want, kind


def test_some_seeded_scene_steps_hold_a_latch():
    latched = [s for s in range(8) if any(
        any(r["state"]["latch"].values())
        for r in _scene_run(s)["trace"])]
    assert latched
