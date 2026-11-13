"""Each frozen kernel oracle (tests/helpers/oracle_k0..k4.py) equals the
engine copy it froze (native App layer Stage 3b, Task 5; spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md §5).

One scene per kernel, loaded twice with native combat off, so the engine's
Python copies run K0, K2, K3 and K4 (and the Python damage path). In the
second load one kernel's engine copy is replaced by its oracle, at the name
the engine calls:

* K0: ``passive_weapons.step_every_weapon`` (weapon sleep off in both
  loads: the oracle freezes the plain every-weapon walk), in the K0
  differential's fight (tests/integration/test_native_k0_differential.py:
  the K1 fight with short reload delays and K0's inputs, which records
  every slot);
* K2: ``host_loop._phaser_step_ship``, in the K1 fight
  (tests/helpers/k1_fight.py);
* K3: ``projectiles.update_all``, in the K3 differential's torpedo fight
  (tests/integration/test_native_k3_differential.py: the K1 fight lands no
  torpedo);
* K4: ``damage_eligibility.select_eligible``, in the torpedo fight, whose
  cut falls inside an exact tie that only the ``id()`` tie-break decides.

Every tick's record, the event log, the queued effects and the hits
presented must be identical, and the oracle must have run and done work.

Deleted in Task 6 with the engine copies and the switch (our design): from
then on the differentials, which compare the kernels against these oracles,
are the check.
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine import host_loop
from engine.appc import damage_eligibility
from engine.appc import native_combat as nc
from engine.appc import passive_state, passive_weapons, projectiles
from tests.helpers import bc_assets
from tests.helpers import k1_fight as k1d
from tests.helpers import oracle_k0, oracle_k2, oracle_k3, oracle_k4
from tests.helpers.k3_fight import compare as k3_compare

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k0_next"),
    reason="native combat bindings not built")


@pytest.fixture(autouse=True)
def _needs_assets_and_hermetic_mods(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    yield
    nc.reset()


def _counted(step, tally):
    def counted(*args, **kwargs):
        tally["calls"] += 1
        out = step(*args, **kwargs)
        if isinstance(out, list):
            tally["hits"] += len(out)
        return out
    return counted


# ── K0 and K2: the K0 and K1 fights ─────────────────────────────────────────

K1_SITES = {
    "k0": (passive_weapons, "step_every_weapon", oracle_k0.step_every_weapon),
    "k2": (host_loop, "_phaser_step_ship", oracle_k2._phaser_step_ship),
}


def _k1_arm(monkeypatch, kernel, use_oracle):
    """One load of the K1 fight (K0: the K0 differential's) with native
    combat off; `kernel`'s step is the engine copy, or its oracle. Returns
    (scene, tally): the step's calls."""
    from tests.integration import test_native_k0_differential as k0d
    module, name, oracle = K1_SITES[kernel]
    with monkeypatch.context() as mp:
        if kernel == "k0":
            scene = k0d._K0Scene(mp, k1d.OFF)
        else:
            scene = k1d._Scene(mp, k1d.OFF)
        mp.setattr(passive_state, "_enabled", False)
        tally = {"calls": 0, "hits": 0}
        step = oracle if use_oracle else getattr(module, name)
        mp.setattr(module, name, _counted(step, tally))
        if kernel == "k0":
            scene.run(1, k0d.OPS, k0d.MID_OPS)
        else:
            scene.run(1, k1d.OPS)
        scene.audit = []        # the mirror audit is the native arm's
        return scene, tally


def _phaser_hits(scene):
    return sum(1 for row in scene.calls
               if row[0] == "hit_present" and "phaser" in repr(row[7]))


@pytest.mark.parametrize("kernel", sorted(K1_SITES))
def test_oracle_equals_the_engine_copy_in_the_k1_fight(monkeypatch, kernel):
    from tests.integration import test_native_k0_differential as k0d
    engine, e_tally = _k1_arm(monkeypatch, kernel, use_oracle=False)
    oracle, o_tally = _k1_arm(monkeypatch, kernel, use_oracle=True)
    if kernel == "k0":
        k0d._compare(engine, oracle)
        # Tubes reloaded inside the run (the oracle's own update_reload).
        assert any(e[0] == "reload" for e in oracle.k0_events)
    else:
        k1d._compare(engine, oracle)
        assert _phaser_hits(oracle) > 0
    assert e_tally == o_tally, (e_tally, o_tally)
    assert o_tally["calls"] > 0, o_tally


# ── K3 and K4: the torpedo fight ─────────────────────────────────────────────

K3_SITES = {
    "k3": (projectiles, "update_all", oracle_k3.update_all),
    "k4": (damage_eligibility, "select_eligible", oracle_k4.select_eligible),
}


def _k3_arm(monkeypatch, kernel, use_oracle):
    """One load of the torpedo fight with native combat off; `kernel`'s
    step is the engine copy, or its oracle (in place before the scene's
    recorder wraps update_all). K4's is not wrapped: the scene raises its
    max_count through its `__kwdefaults__`."""
    from tests.integration import test_native_k3_differential as k3d
    centre = k3d._pow_sqrt_split()
    if centre is None:
        pytest.skip("no pow/sqrt last-place split on this libm")
    module, name, oracle = K3_SITES[kernel]
    tally = {"calls": 0, "hits": 0}
    with monkeypatch.context() as mp:
        step = oracle if use_oracle else getattr(module, name)
        if kernel == "k3":
            step = _counted(step, tally)
        mp.setattr(module, name, step)
        scene = k3d._Scene(mp, k3d.OFF, (centre, (0.4, 0.6, 0.3)))
        try:
            scene.run(1)
            if kernel == "k4":
                assert damage_eligibility.select_eligible is step
        finally:
            scene.close()
            projectiles._active.clear()
        return scene, tally


@pytest.mark.parametrize("kernel", sorted(K3_SITES))
def test_oracle_equals_the_engine_copy_in_the_torpedo_fight(monkeypatch,
                                                            kernel):
    engine, e_tally = _k3_arm(monkeypatch, kernel, use_oracle=False)
    oracle, o_tally = _k3_arm(monkeypatch, kernel, use_oracle=True)
    k3_compare(engine.rec, oracle.rec)
    assert e_tally == o_tally, (e_tally, o_tally)
    if kernel == "k3":
        assert o_tally["hits"] > 0, o_tally
    else:
        # The cut fell inside an exact tie: only the id() tie-break decided.
        assert oracle.rec.k4["tie_at_cut"] > 0, oracle.rec.k4


def test_oracles_import_no_engine_step_body():
    """The oracles import nothing from the step bodies they replace: no
    module-level name of an oracle is an engine copy."""
    from engine.appc.weapon_subsystems import TorpedoTube
    replaced = {id(passive_weapons.step_every_weapon),
                id(passive_weapons.advance),
                id(passive_weapons._groups),
                id(TorpedoTube.UpdateReload),
                id(host_loop._phaser_step_ship),
                id(host_loop._phaser_step_bank),
                id(host_loop._phaser_contact),
                id(host_loop._phaser_aim_point),
                id(host_loop._phaser_level),
                id(host_loop._phaser_damage_for_tick),
                id(projectiles.update_all), id(projectiles._broadphase),
                id(projectiles._guide), id(projectiles._steer_point),
                id(projectiles._target_visible),
                id(damage_eligibility.select_eligible)}
    for oracle in (oracle_k0, oracle_k2, oracle_k3, oracle_k4):
        for name, value in vars(oracle).items():
            assert id(value) not in replaced, (oracle.__name__, name)
