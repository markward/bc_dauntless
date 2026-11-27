"""Stage 3b, Task 1 (spec 2026-11-13-native-app-stage3b-weapons-design.md
section 6: measure before deleting): stock fights reach no weapon-kernel
hand-back to Python today.

Every golden scene (tests/helpers/golden_fight.py) and one stock-ship phaser
blocker scene run, then `assert_no_handbacks` reads `native_combat.counts()`:
K0 `k0_refusals`; K2 `k2_refusals` (Task 3: every reason, the old ASK
queries, `blocker` included, and the pulse's); K3 `k3_refusals` and K4
`k4_refusals` (Task 4), and the step scan's `scan_excluded` (a ship left
out of a step).
"""
from tests.helpers import sub_members as _sm
import gc
import random

import pytest

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine import host_loop
from tests.helpers import beam_blockers_oracle as beam_blockers
from engine.appc import native_combat as nc
from engine.appc import object_lifetime, ship_death
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import (
    HullSubsystem, PhaserBank, PhaserSystem, ShieldSubsystem)
from tests.helpers import bc_assets, golden_fight
from tests.helpers.beams import prime_lit_banks

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native combat bindings not built")



def _nonzero(d):
    return {k: n for k, n in (d or {}).items() if n}


def assert_no_handbacks(c):
    """Every hand-back counter of `native_combat.counts()` `c` is zero."""
    found = {}
    for key in ("k0_refusals", "k2_refusals", "k3_refusals", "k4_refusals",
                "scan_excluded"):
        assert key in c, ("counter missing", key, sorted(c))
        bad = _nonzero(c[key])
        if bad:
            found[key] = bad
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


#: Scenes with no weapon kernel in them (subsystem stage / motion only).
_NO_WEAPON_KERNELS = {"motion_branches", "native_subsystems_scene"}


@pytest.mark.parametrize("name", sorted(golden_fight.SCENES))
def test_stock_scene_reaches_no_handback(name):
    golden_fight.run_scene(name, golden_fight.SCENES[name].arm)
    c = nc.counts()
    if name not in _NO_WEAPON_KERNELS:
        # The scene must have exercised the kernels, or zero means nothing.
        assert c.get("k0_steps", 0) > 0 or c.get("k2_records", 0) > 0 \
            or c.get("k3_runs", 0) > 0, (name, "no kernel ran")
    # Task 3 deleted the gate that obeyed a spy on combat.apply_hit (spec
    # §4.2): the seven scenes that spied it once kept their pulses as
    # CONTACT records (`not_ok`); every scene now reports none.
    assert_no_handbacks(c)


# -- A stock ship on a phaser's line: the blocker path runs ------------------

def _bank(name):
    b = PhaserBank(name)
    _sm.put(b, _max_charge=5.0)
    _sm.put(b, _charge_level=5.0)
    _sm.put(b, _min_firing_charge=3.0)
    _sm.put(b, _max_damage=100.0)
    _sm.put(b, _max_damage_distance=1000.0)
    _sm.put(b, _max_condition=100.0)
    _sm.put(b, _condition=100.0)
    _sm.put(b, _disabled_percentage=0.25)
    return b


def _ship(aset, name, at, shielded=False):
    ship = ShipClass_Create(name)
    ship.SetTranslateXYZ(*at)
    ship.SetRadius(5.0)
    ship_members.put(ship, _hull=HullSubsystem("Hull"))
    ship.GetHull().SetMaxCondition(1000.0)
    ship.GetHull().SetCondition(1000.0)
    ss = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, 1000.0)
    ship.SetShieldSubsystem(ss)
    if shielded:
        ship_members.put(ship, _shield_hull_box=((0.0, 0.0, 0.0), (4.0, 4.0, 4.0)))
    aset.AddObjectToSet(ship, name)
    return ship


def test_stock_blocker_scene_reaches_no_handback():
    """Since Stage 11+12 Task B2 the step scan reads the Ships roster (every
    ShipClass member of every managed set), not the list _advance_combat is
    handed, so the scene is built so that the roster IS that list: the set
    manager holds only this scene's set while it runs (an earlier test's
    sets -- a golden scene's QuickBattleRegion, its ships row-less after
    nc.reset() -- are set aside and put back), and the roster is checked to
    be exactly the three ships."""
    random.seed(0)
    App.g_kSystemWrapper.SetRandomSeed(0)
    ship_death.reset()
    object_lifetime.reset()
    nc.configure({})
    assert nc._h.combat_live()
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    aset = App.SetClass_Create()
    App.g_kSetManager.AddSet(aset, "refusals_blocker")
    try:
        shooter = _ship(aset, "Shooter", (0.0, 0.0, 0.0))
        blocker = _ship(aset, "Blocker", (0.0, 50.0, 0.0), shielded=True)
        target = _ship(aset, "Target", (0.0, 100.0, 0.0))
        ships = [shooter, blocker, target]
        assert [id(s) for s in host_loop._all_ships_for_tick()] \
            == [id(s) for s in ships]
        sys_ = PhaserSystem("Phasers")
        _sm.put(sys_, _max_condition=100.0)
        _sm.put(sys_, _condition=100.0)
        _sm.put(sys_, _disabled_percentage=0.75)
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
        assert c["k2_refusals"]["blocker"] == 0, c
        assert_no_handbacks(c)
    finally:
        App.g_kSetManager.DeleteSet("refusals_blocker")
        App.g_kSetManager._sets.update(others)
