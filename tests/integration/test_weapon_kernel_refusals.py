"""Stage 3b, Task 1 (spec 2026-11-13-native-app-stage3b-weapons-design.md
section 6: measure before deleting): stock fights reach no weapon-kernel
hand-back to Python today.

Every golden scene (tests/helpers/golden_fight.py) and one stock-ship phaser
blocker scene run, then `assert_no_handbacks` reads `native_combat.counts()`:
K0 `k0_python_reasons`; K2 `k2_python_reasons`, `k2_ask_queries` (all eight
queries, `blocker` included), `k2_pulse_python` (the CONTACT records kept for
Python), `k2_asks`, `k2_python_ships`, `k2_python_step_reasons` except `off`;
K3 `k3_asks`, `k3_python_reasons`, `k3_python_steps`; K4 `k4_python_reasons`.

Later tasks rename these keys to `*_refusals`; they edit
`assert_no_handbacks` in the same commit.
"""
import gc
import random

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine import host_loop
from engine.appc import beam_blockers
from engine.appc import native_combat as nc
from engine.appc import object_lifetime, passive_state, ship_death
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import (
    HullSubsystem, PhaserBank, PhaserSystem, ShieldSubsystem)
from tests.helpers import bc_assets, golden_fight
from tests.helpers.beams import prime_lit_banks

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native combat bindings not built")

ON = {"DAUNTLESS_NATIVE_COMBAT": "1"}


def _nonzero(d):
    return {k: n for k, n in (d or {}).items() if n}


def assert_no_handbacks(c):
    """Every hand-back counter of `native_combat.counts()` `c` is zero."""
    found = {}
    for key in ("k0_python_reasons", "k2_python_reasons", "k2_ask_queries",
                "k3_asks", "k3_python_reasons", "k4_python_reasons"):
        assert key in c, ("counter missing", key, sorted(c))
        bad = _nonzero(c[key])
        if bad:
            found[key] = bad
    steps = _nonzero(c.get("k2_python_step_reasons"))
    steps.pop("off", None)
    if steps:
        found["k2_python_step_reasons"] = steps
    for key in ("k2_pulse_python", "k2_asks", "k2_python_ships",
                "k3_python_steps"):
        if c.get(key, 0):
            found[key] = c[key]
    assert not found, found


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    beam_blockers.end_step()
    nc.reset()
    passive_state.reset()


#: Scenes with no weapon kernel in them (subsystem stage / motion only).
_NO_WEAPON_KERNELS = {"motion_branches", "native_subsystems_scene"}
#: Scenes that spy on combat.apply_hit (see the test).
_SPIED_HITS = {"host_frames", "host_frames_tpf1", "k1_gameloop_ai",
               "k1_midwalk_handler", "k1_ops_tpf1", "k1_ops_tpf6",
               "sdk_dumb_fire"}


@pytest.mark.parametrize("name", sorted(golden_fight.SCENES))
def test_stock_scene_reaches_no_handback(name):
    golden_fight.run_scene(name, golden_fight.SCENES[name].arm)
    c = nc.counts()
    if name not in _NO_WEAPON_KERNELS:
        # The scene must have exercised the kernels, or zero means nothing.
        assert c.get("k0_steps", 0) > 0 or c.get("k2_records", 0) > 0 \
            or c.get("k3_runs", 0) > 0, (name, "no kernel ran")
    if name in _SPIED_HITS:
        # Measured 2026-11-13: these scenes record every hit through a spy
        # on combat.apply_hit, the hit's observation seam. The kernels then
        # obey the spy by keeping each damage pulse as a CONTACT record
        # (native_combat._kdmg_apply_hit_stock; reason `not_ok`, nothing
        # else). That is the test's doing, not a stock fight's: stock fights
        # (posed_fight, tractor_modes, the blocker scene below) keep none.
        reasons = _nonzero(c["k2_pulse_python_reasons"])
        assert set(reasons) <= {"not_ok"}, reasons
        c = dict(c, k2_pulse_python=0)
    assert_no_handbacks(c)


# -- A stock ship on a phaser's line: the blocker path runs ------------------

def _bank(name):
    b = PhaserBank(name)
    b._max_charge = 5.0
    b._charge_level = 5.0
    b._min_firing_charge = 3.0
    b._max_damage = 100.0
    b._max_damage_distance = 1000.0
    b._max_condition = 100.0
    b._condition = 100.0
    b._disabled_percentage = 0.25
    return b


def _ship(aset, name, at, shielded=False):
    ship = ShipClass_Create(name)
    ship.SetTranslateXYZ(*at)
    ship.SetRadius(5.0)
    ship._hull = HullSubsystem("Hull")
    ship._hull.SetMaxCondition(1000.0)
    ship._hull.SetCondition(1000.0)
    ss = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, 1000.0)
    ship.SetShieldSubsystem(ss)
    if shielded:
        ship._shield_hull_box = ((0.0, 0.0, 0.0), (4.0, 4.0, 4.0))
    aset.AddObjectToSet(ship, name)
    return ship


def test_stock_blocker_scene_reaches_no_handback():
    random.seed(0)
    App.g_kSystemWrapper.SetRandomSeed(0)
    ship_death.reset()
    object_lifetime.reset()
    passive_state.reset()
    nc.configure(ON)
    assert nc.enabled()
    aset = App.SetClass_Create()
    App.g_kSetManager.AddSet(aset, "refusals_blocker")
    try:
        shooter = _ship(aset, "Shooter", (0.0, 0.0, 0.0))
        blocker = _ship(aset, "Blocker", (0.0, 50.0, 0.0), shielded=True)
        target = _ship(aset, "Target", (0.0, 100.0, 0.0))
        ships = [shooter, blocker, target]
        sys_ = PhaserSystem("Phasers")
        sys_._max_condition = 100.0
        sys_._condition = 100.0
        sys_._disabled_percentage = 0.75
        sys_.TurnOn()
        sys_.AddChildSubsystem(_bank("Bank0"))
        shooter.SetPhaserSystem(sys_)
        shooter.SetTarget(target)
        sys_.StartFiring(target=target)
        assert prime_lit_banks(sys_) > 0
        for _ in range(45):
            host_loop._advance_combat(
                list(ships), dt=1.0 / 60.0, ship_instances=None,
                planet_instances={})
            host_loop._combat_tick_boundary()
        c = nc.counts()
        assert c["k2_records"] > 0, c
        assert c["k2_blocked"]["ship"] > 0, ("the blocker never blocked", c)
        assert c["k2_ask_queries"]["blocker"] == 0, c
        assert_no_handbacks(c)
    finally:
        App.g_kSetManager.DeleteSet("refusals_blocker")
