"""The weapon half of the native combat mirror, written through from Python
(native combat phase 1b, Task 1; engine/appc/native_combat.py).

K1 (the held-weapons fire decision) reads weapon systems, banks, tubes,
torpedo ammo and the firing chains from the C++ mirror, so every field it
reads must equal the Python on every write. Each test drives a field through
its PUBLIC API and reads the row back with combat_dump; floats compare by
float.hex(), never with a tolerance.
"""
from tests.helpers import sub_members as _sm
from tests.helpers import obj_members
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers.articulation_stage import step_articulation  # noqa: E402
from tests.helpers.launch_states import (  # noqa: E402
    LAUNCH_CACHED, LAUNCH_UNRESOLVED)
from tests.helpers import art_members



@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _ship(name, hardpoint, at=(0.0, 0.0, 0.0)):
    ship = App.ShipClass_Create(name)
    _load_hardpoint(ship, hardpoint)
    ship.SetTranslateXYZ(*at)
    return ship


@pytest.fixture
def arena():
    """A Galaxy (phasers, tubes, tractors), a Klingon Vorcha (pulse
    disruptors) and a Warbird, in one set, native combat on."""
    nc.configure({})
    assert nc._h.combat_live()
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "native_weapons_mirror")
    galaxy = _ship("Galaxy1", "galaxy")
    vorcha = _ship("Vorcha1", "vorcha", at=(0.0, 400.0, 0.0))
    warbird = _ship("Warbird1", "warbird", at=(0.0, 600.0, 0.0))
    for ship in (galaxy, vorcha, warbird):
        pSet.AddObjectToSet(ship, ship.GetName())
    try:
        yield galaxy, vorcha, warbird
    finally:
        App.g_kSetManager.DeleteSet("native_weapons_mirror")


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


def _py(value, none=-1):
    """What the mirror holds for a Python value."""
    if value is None:
        return none
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return value.hex()
    if isinstance(value, int):
        return value
    if isinstance(value, TGPoint3):
        return tuple(float(c).hex() for c in (value.x, value.y, value.z))
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            out += [k, _py(v)]
        return out
    if isinstance(value, (list, tuple)):
        return [_py(v) for v in value]
    h = handle_of(value)
    return -2 if h is None else h


def _native(value):
    if isinstance(value, float):
        return value.hex()
    if isinstance(value, tuple):
        return tuple(float(c).hex() for c in value)
    if isinstance(value, list):
        return [_native(v) for v in value]
    return value


def _assert_field(obj, field, none=-1):
    got = _native(_dump(obj)[field])
    # A subsystem's own members are its native record's (C runtime phase 2
    # Task 9), an ObjectClass's its record's (Task 8): obj_members reads both.
    want = _py(obj_members.get(obj, field), none)
    assert got == want, (
        f"{type(obj).__name__}.{field}: mirror {got!r} != python {want!r}")


SYSTEM_FIELDS = ("_fire_held", "_held_target", "_target_list", "_force_update",
                 "_last_weapon_idx", "_last_group_fired", "_firing_chain_mode",
                 "_group_fire_mode", "_single_fire", "_children", "_is_on")
TORPEDO_SYSTEM_FIELDS = ("_last_system_fire_time", "_selected_slot",
                         "_ammo_by_slot")
LEAF_FIELDS = ("_fire_timer", "_firing", "_target", "_position", "_direction",
               "_up", "_right", "_arc_width_lo", "_arc_width_hi",
               "_arc_height_lo", "_arc_height_hi", "_arc_set")
BANK_FIELDS = ("_charge_level", "_max_charge", "_min_firing_charge",
               "_depleted", "_normal_discharge_rate", "_power_setting")
PULSE_FIELDS = ("_cooldown_remaining", "_cooldown_time")
TUBE_FIELDS = ("_num_ready", "_max_ready", "_last_fire_time",
               "_immediate_delay", "_skew_fire")
AMMO_FIELDS = ("_unlimited", "_available")
SHIP_FIELDS = ("_velocity", "_phaser_system", "_pulse_weapon_system",
               "_tractor_beam_system", "_torpedo_system")
PROPERTY_FIELDS = ("_groups",)


def _check_system(system):
    for f in SYSTEM_FIELDS:
        _assert_field(system, f)
    _assert_field(system, "_held_offset", none=None)
    # Owned since Stage 7b: the class declares it, the dict never holds it.
    if hasattr(type(system), "_ammo_by_slot"):
        for f in TORPEDO_SYSTEM_FIELDS:
            _assert_field(system, f)


def _check_leaf(leaf):
    for f in LEAF_FIELDS:
        _assert_field(leaf, f)
    _assert_field(leaf, "_target_offset", none=None)
    for f in BANK_FIELDS + PULSE_FIELDS + TUBE_FIELDS:
        if hasattr(type(leaf), f):      # owned fields: never in the dict
            _assert_field(leaf, f)


def _check_all(ship):
    for f in SHIP_FIELDS:
        _assert_field(ship, f)
    for system in (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
                   ship.GetTractorBeamSystem(), ship.GetTorpedoSystem()):
        if system is None:
            continue
        _check_system(system)
        for i in range(system.GetNumWeapons()):
            _check_leaf(system.GetWeapon(i))
        for ammo in _sm.get(system, '_ammo_by_slot', {}).values():
            for f in AMMO_FIELDS:
                # The ammo type's record (C runtime phase 2 Task 11c).
                assert _native(_h.combat_dump(_slot(ammo))[f]) == _py(
                    _h.ammo_member(ammo, f)), f
        prop = system.GetProperty()
        row = _h.combat_dump(_slot(prop))
        assert row["_groups"] == int(prop.GetGroups() or 0)
        want_chains = [list(g) for _, g in system.GetFiringChains()]
        assert row["_firing_chains"] == want_chains


# ── Registration: class flags ────────────────────────────────────────────────

def test_class_flags_name_each_weapon_kind(arena):
    galaxy, vorcha, _ = arena
    from engine.appc import weapon_subsystems as ws
    kinds = {
        ws.PhaserSystem: 1, ws.PulseWeaponSystem: 2, ws.TractorBeamSystem: 3,
        ws.TorpedoSystem: 4, ws.PhaserBank: 5, ws.PulseWeapon: 6,
        ws.TractorBeam: 7, ws.TorpedoTube: 8}
    seen = set()
    for ship in (galaxy, vorcha):
        for system in (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
                       ship.GetTractorBeamSystem(), ship.GetTorpedoSystem()):
            if system is None:
                continue
            members = [system] + [system.GetWeapon(i)
                                  for i in range(system.GetNumWeapons())]
            for obj in members:
                row = _dump(obj)
                assert row["weapon_kind"] == kinds[type(obj)], type(obj)
                # No self-managed flag: a tractor's walk is K1's own (fire
                # control native only, M4).
                assert "pump_self_managed" not in row
                seen.add(type(obj))
    assert seen == set(kinds)
    assert _dump(galaxy.GetSensorSubsystem())["weapon_kind"] == 0
    assert _dump(galaxy)["is_damageable"] == 1
    # A plain object has no real IsDead (its stub would record telemetry):
    # it is no DamageableObject.
    from engine.appc.objects import ObjectClass
    from engine.core.ids import implements
    plain = ObjectClass()
    assert _dump(plain)["is_damageable"] == int(implements(plain, "IsDead"))
    assert _dump(plain)["is_damageable"] == 0


# ── Write-through ────────────────────────────────────────────────────────────

def test_every_weapon_field_writes_through(arena):
    galaxy, vorcha, warbird = arena
    phasers = galaxy.GetPhaserSystem()
    torps = galaxy.GetTorpedoSystem()
    pulse = vorcha.GetPulseWeaponSystem()
    assert phasers and torps and pulse
    _check_all(galaxy)
    _check_all(vorcha)

    # TurnOn / TurnOff
    phasers.TurnOn()
    _assert_field(phasers, "_is_on")
    phasers.TurnOff()
    _assert_field(phasers, "_is_on")
    assert _dump(phasers)["_is_on"] == 0
    phasers.TurnOn()
    torps.TurnOn()
    pulse.TurnOn()
    assert _dump(pulse)["_is_on"] == 1

    # StartFiring arms the held state and runs update_weapons(0.0).
    phasers.StartFiring(vorcha)
    assert _sm.get(phasers, '_fire_held') is True
    _check_all(galaxy)
    assert _dump(phasers)["_held_target"] == _slot(vorcha)
    phasers.StopFiring()
    _check_all(galaxy)
    assert _dump(phasers)["_fire_held"] == 0
    assert _dump(phasers)["_target_list"] == []

    # Offsets, with and without.
    offset = TGPoint3(0.25, -0.5, 1.5)
    phasers.StartFiring(warbird, offset)
    assert _dump(phasers)["_held_offset"] is not None
    _check_all(galaxy)
    phasers.StopFiring()
    assert _dump(phasers)["_held_offset"] is None

    # Single fire and the chain mode.
    phasers.SetSingleFire(1)
    _assert_field(phasers, "_single_fire")
    torps.SetFiringChainMode(1)
    _assert_field(torps, "_firing_chain_mode")
    phasers.SetForceUpdate(1)
    _assert_field(phasers, "_force_update")
    phasers.SetGroupFireMode(2)
    _assert_field(phasers, "_group_fire_mode")

    # Banks: charge and power setting.
    bank = phasers.GetWeapon(0)
    bank.SetChargeLevel(1.25)
    _assert_field(bank, "_charge_level")
    bank.SetPowerSetting(2)
    _assert_field(bank, "_power_setting")
    bank.SetPowerSetting(0)
    assert _dump(bank)["_power_setting"] == 0

    # Pulse emitters: a shot starts the cooldown and spends charge.
    cannon = pulse.GetWeapon(0)
    cannon.SetChargeLevel(_sm.get(cannon, '_max_charge'))
    pulse.StartFiring(warbird)
    _check_all(vorcha)

    # Torpedo tubes: fire, reload, skew.
    torps.StartFiring(vorcha)
    _check_all(galaxy)
    tube = torps.GetWeapon(0)
    tube.ReloadTorpedo()
    _check_all(galaxy)
    tube.SetSkewFire(1)
    _assert_field(tube, "_skew_fire")
    torps.SetSkewFire(0)
    _assert_field(tube, "_skew_fire")
    tube.SetLastFireTime(12.5)
    _assert_field(tube, "_last_fire_time")
    torps.StopFiring()
    _check_all(galaxy)

    # Ammo: the type table, the selection, and each type's count.
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    ammo = torps.GetAmmoType(0)
    ammo.SetAvailable(3)
    _check_all(galaxy)
    ammo.AddAvailable(-1)
    _check_all(galaxy)
    extra = TorpedoAmmoType("Quantum", launch_speed=1.0, power_cost=30.0,
                            max_torpedoes=5)
    assert handle_of(extra) is not None
    torps.AddAmmoType(extra)
    _check_all(galaxy)
    assert _dump(torps)["_ammo_by_slot"] == [0, _slot(ammo), 1, _slot(extra)]
    torps.SetCurrentAmmoSlot(1)
    _assert_field(torps, "_selected_slot")
    assert _dump(torps)["_selected_slot"] == 1
    extra.SetMaxTorpedoes(2)
    _check_all(galaxy)
    torps.RemoveAmmoType(1)
    _check_all(galaxy)
    assert _dump(torps)["_selected_slot"] == -1
    assert _dump(torps)["_ammo_by_slot"] == [0, _slot(ammo)]

    # The ship's velocity is rebound on every SetVelocity.
    galaxy.SetVelocity(TGPoint3(1.5, -2.25, 0.125))
    _assert_field(galaxy, "_velocity")
    assert _dump(galaxy)["_velocity"] == (1.5, -2.25, 0.125)



def test_children_follow_add_child_subsystem(arena):
    galaxy, _, _ = arena
    from engine.appc.weapon_subsystems import PhaserBank
    phasers = galaxy.GetPhaserSystem()
    before = list(_sm.get(phasers, '_children'))
    extra = PhaserBank("Extra")
    phasers.AddChildSubsystem(extra)
    # Owned since Stage 7b Task 2: a read is a tuple.
    assert list(_sm.get(phasers, '_children')) == before + [extra]
    assert _dump(phasers)["_children"] == [_slot(c) for c in before] + [
        _slot(extra)]
    assert _dump(extra)["_parent_subsystem"] == _slot(phasers)


def test_target_list_order_follows_append_and_prune(arena):
    galaxy, vorcha, warbird = arena
    phasers = galaxy.GetPhaserSystem()
    # The bare in-place append (update_weapons' prune would re-push it).
    phasers._add_target(vorcha)
    assert _dump(phasers)["_target_list"] == [_slot(vorcha)]
    _sm.put(phasers, _target_list=[])
    phasers.TurnOn()
    phasers.StartFiring(vorcha)
    phasers.StartFiring(warbird)        # no stop in between
    assert list(_sm.get(phasers, '_target_list')) == [vorcha, warbird]
    assert _dump(phasers)["_target_list"] == [_slot(vorcha), _slot(warbird)]
    # A duplicate does not append again.
    phasers.StartFiring(vorcha)
    assert _dump(phasers)["_target_list"] == [_slot(vorcha), _slot(warbird)]
    # Pruning (the walk's, native: fire control native only, M3) rebinds
    # the list without the dead.
    vorcha.SetDead(1)
    _h.combat_k1_session_system(phasers, 0.0)
    assert list(_sm.get(phasers, '_target_list')) == [warbird]
    assert _dump(phasers)["_target_list"] == [_slot(warbird)]
    phasers.StopFiring()
    assert _dump(phasers)["_target_list"] == []


def test_unregistered_target_is_unrepresentable(arena):
    galaxy, _, _ = arena
    phasers = galaxy.GetPhaserSystem()

    class Fake:
        pass
    fake = Fake()
    _sm.put(phasers, _held_target=fake)
    assert _dump(phasers)["_held_target"] == nc.REF_UNREPRESENTABLE
    _sm.put(phasers, _target_list=[fake])
    assert _dump(phasers)["_target_list"] == [nc.REF_UNREPRESENTABLE]
    _sm.put(phasers, _held_target=None)
    _sm.put(phasers, _target_list=[])


def test_firing_chains_and_groups_are_pushed(arena):
    galaxy, _, _ = arena
    torps = galaxy.GetTorpedoSystem()
    prop = torps.GetProperty()
    chains = [list(g) for _, g in prop.GetFiringChains()]
    assert chains, "the Galaxy authors firing chains"
    assert _h.combat_dump(_slot(prop))["_firing_chains"] == chains
    prop.SetFiringChainString("01;Dual;0123;Quad")
    assert _h.combat_dump(_slot(prop))["_firing_chains"] == [
        [0, 1], [0, 1, 2, 3]]
    # Groups live on the banks' and tubes' properties (WeaponProperty).
    bank_prop = galaxy.GetPhaserSystem().GetWeapon(0).GetProperty()
    assert _h.combat_dump(_slot(bank_prop))["_firing_chains"] == []
    assert _h.combat_dump(_slot(bank_prop))["_groups"] == int(
        bank_prop.GetGroups())
    bank_prop.SetGroups(5)
    assert _h.combat_dump(_slot(bank_prop))["_groups"] == 5


def test_pulse_module_params_pushed(arena):
    vorcha = arena[1]
    cannon = vorcha.GetPulseWeaponSystem().GetWeapon(0)
    prop = cannon.GetProperty()
    mod = importlib.import_module(prop.GetModuleName())
    row = _dump(cannon)
    assert row["module_ok"] == 1
    assert float(row["launch_speed"]).hex() == float(mod.GetLaunchSpeed()).hex()
    want_life = float(mod.GetLifetime()) if hasattr(mod, "GetLifetime") else 8.0
    assert float(row["lifetime"]).hex() == want_life.hex()
    # A module that does not resolve: the bank reads module_ok 0.
    prop.SetModuleName("Tactical.Projectiles.NoSuchBolt")
    cannon.SetProperty(prop)
    assert _dump(cannon)["module_ok"] == 0
    # The mission-swap cache reset refreshes banks already built.
    prop.SetModuleName(importlib.import_module(
        "Tactical.Projectiles.PulseDisruptor").__name__)
    from engine.appc.weapon_subsystems import _reset_projectile_module_cache
    _reset_projectile_module_cache()
    assert _dump(cannon)["module_ok"] == 0      # lazy: not re-resolved yet
    nc.refresh_stale_pulse_params()
    assert _dump(cannon)["module_ok"] == 1
    # Other emitters carry no module.
    galaxy_bank = arena[0].GetPhaserSystem().GetWeapon(0)
    assert _dump(galaxy_bank)["module_ok"] == 0


def test_posed_parts_flag_follows_force_pose(arena):
    """has_posed_parts is 1 only while a part is OFF its NIF pose (Task 6b;
    tests/unit/test_native_posed_flag.py covers the rigged Bird of Prey)."""
    galaxy, _, _ = arena
    from engine.appc import articulated_part, articulation, part_pose
    hinge = part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0)
    assert _dump(galaxy)["has_posed_parts"] == 0
    articulation.force_part_pose(galaxy, "TestPart", part_pose.IDENTITY)
    assert "TestPart" in art_members.poses(galaxy)
    assert _dump(galaxy)["has_posed_parts"] == 0    # named, at identity
    articulation.force_part_pose(galaxy, "TestPart", hinge)
    assert _dump(galaxy)["has_posed_parts"] == 1
    articulation.force_pose(galaxy, None)           # no rig: drops the pose
    assert _dump(galaxy)["has_posed_parts"] == 0

    # A rig appearing (the leaf's snapshot) moves nothing by itself; the
    # flag rises when tick_ship swings its part off identity (no target:
    # cruise), and a rig going leaves the swung pose, which still counts.
    saved = articulated_part.snapshot()
    try:
        part = articulated_part.ArticulatedPartProperty("rigpart")
        part.SetStatePose("cruise", 0.0, 0.0, 0.1, 0.0, 0.0, 10.0)
        art_members.set_leaf(galaxy, "rigtest_leaf")
        articulated_part.restore({"rigtest_leaf": (part,)})
        assert _dump(galaxy)["has_posed_parts"] == 0
        step_articulation(galaxy, 1.0 / 60.0)
        assert _dump(galaxy)["has_posed_parts"] == 1
        articulated_part.restore({})
        step_articulation(galaxy, 1.0 / 60.0)
        assert _dump(galaxy)["has_posed_parts"] == 1
        articulation.force_pose(galaxy, None)
        assert _dump(galaxy)["has_posed_parts"] == 0
    finally:
        articulated_part.restore(saved)


# (T20 slice 20-Xb X-6: test_reclassify_repushes_the_flags is retired with
# native_combat.reclassify; the class facts' write itself is
# test_class_facts_native.py::test_the_write_follows_the_class_the_object_has_now.)


def test_weapon_fields_and_is_on_push(arena):
    """The fields weapon sleep used to watch (WakeField until Stage 3b)
    push as plain NativeFields: a charge, firing and ready-count write,
    and a consumer's _is_on."""
    galaxy, _, _ = arena
    bank = galaxy.GetPhaserSystem().GetWeapon(0)
    bank.SetChargeLevel(_sm.get(bank, '_max_charge') - 0.5)      # a _charge_level write
    _assert_field(bank, "_charge_level")
    _sm.put(bank, _firing=True)
    _assert_field(bank, "_firing")
    _sm.put(bank, _firing=False)

    tube = galaxy.GetTorpedoSystem().GetWeapon(0)
    _sm.put(tube, _num_ready=0)
    _assert_field(tube, "_num_ready")

    # A consumer's _is_on pushes.
    phasers = galaxy.GetPhaserSystem()
    phasers.TurnOn()
    phasers.TurnOff()
    _assert_field(phasers, "_is_on")


def test_combat_stress_holds_fire_natively(monkeypatch, tmp_path):
    """120 ticks of the busiest dev scene driven the host's way: the
    weapon records hold the fight's fire (its oracle was the deleted
    mirror audit, T20 slice 20-A; the records read instead)."""
    from tests.helpers import bc_assets, headless_mission
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "6")
    nc.reset()
    App.g_kTimerManager._time = 0.0
    import random
    random.seed(0)
    headless_mission.load("engine.dev_missions.combat_stress")
    from engine import host_loop
    from engine.appc.ship_iter import iter_ships
    from engine.core import loop as game_loop
    from engine.core import step_memo
    from engine.core.loop import TICK_DELTA
    host_loop._reset_sensor_state()
    step_memo.forget()
    nc.configure({})
    assert nc._h.combat_live()
    player = App.Game_GetCurrentPlayer()
    ships = list(iter_ships())
    assert len(ships) == 7
    rng = random.Random(20261031)
    for tick in range(120):
        if tick % 7 == 0:
            ship = rng.choice(ships)
            foes = [s for s in ships if s is not ship]
            for system in (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
                           ship.GetTorpedoSystem()):
                if system is not None:
                    system.StartFiring(rng.choice(foes))
        App.g_kTimerManager._time += TICK_DELTA
        game_loop._update_ship_subsystems()
        live = list(iter_ships())
        host_loop._advance_weapons(live, TICK_DELTA)
        host_loop._advance_combat(live, TICK_DELTA, player=player,
                                  push_render_data=False)
    assert any(_dump(s.GetPhaserSystem())["_fire_held"]
               for s in ships if s.GetPhaserSystem() is not None)


# ── Review fix round 1 ───────────────────────────────────────────────────────

def test_posed_flag_does_not_cache_a_rigless_leaf_for_a_scriptless_ship():
    """A fresh ship has _articulation_leaf = None (not yet resolved) and no
    script: computing the flag must not call leaf_for, which would cache ""
    for good."""
    nc.configure({})
    ship = App.ShipClass_Create("Scriptless")
    assert art_members.leaf(ship) is None
    assert _h.part_posed_flag(ship) == 0
    _h.part_push_posed(ship)
    assert art_members.leaf(ship) is None


def test_pulse_cache_reset_is_lazy_and_a_fresh_resolve_sees_the_module(
        arena, monkeypatch):
    vorcha = arena[1]
    cannon = vorcha.GetPulseWeaponSystem().GetWeapon(0)
    mod = importlib.import_module(cannon.GetProperty().GetModuleName())
    real = float(mod.GetLaunchSpeed())
    assert _pulse_record(cannon) == _hexed(_fresh_pulse(cannon))
    # The module changes under a warm cache: a fresh resolve sees it, the
    # record keeps the cached value.
    monkeypatch.setattr(mod, "GetLaunchSpeed", lambda: real + 1.0)
    assert _pulse_record(cannon) != _hexed(_fresh_pulse(cannon))
    # A reset only clears and marks stale: nothing is re-resolved mid-teardown.
    from engine.appc import weapon_subsystems as ws
    ws._reset_projectile_module_cache()
    # The params cache is THE LAUNCH CACHE's (launch_cache.h; T20 slice
    # 20-I2a): emptied by the reset.
    assert _h.test_launch_cache()["pulse_params"] == {}
    assert float(_dump(cannon)["launch_speed"]).hex() == real.hex()
    nc.refresh_stale_pulse_params()
    assert float(_dump(cannon)["launch_speed"]).hex() == (real + 1.0).hex()
    assert _pulse_record(cannon) == _hexed(_fresh_pulse(cannon))


def test_dropped_ammo_row_reads_unrepresentable_in_the_slot_table(arena):
    """An ammo type with no row (row-less via forget_rows (3e Task 6))
    keeps its slot as -2."""
    galaxy = arena[0]
    torps = galaxy.GetTorpedoSystem()
    ammo = torps.GetAmmoType(0)
    assert _dump(torps)["_ammo_by_slot"] == [0, _slot(ammo)]
    forget_row(ammo)
    assert handle_of(ammo) is None
    assert _dump(torps)["_ammo_by_slot"] == [0, nc.REF_UNREPRESENTABLE]


# ── The launch caches against a fresh resolve (T20 slice 20-A) ──────────────
# What the deleted mirror audit still checked that was real: each record's
# launch cache equals what Python's projectile resolve answers NOW (never
# the cache the push read, which a stale row would agree with), and inside
# THE P6 WINDOW (a cache reset between K1 sessions) the row keeps the
# launch it had until the next K1 entry.

def _fresh_pulse(cannon):
    from engine.appc import weapon_subsystems as ws
    return ws._resolve_pulse_module(_h.test_pulse_module_script(cannon))[1]


def _pulse_record(cannon):
    row = _dump(cannon)
    return (row["module_ok"], float(row["launch_speed"]).hex(),
            float(row["lifetime"]).hex())


def _hexed(params):
    ok, speed, life = params
    return (ok, float(speed).hex(), float(life).hex())


def _fresh_tube(script):
    from engine.appc import weapon_subsystems as ws
    if not script:
        return (LAUNCH_UNRESOLVED, 0.0)
    # tube_launch_params is C (launch_cache.h; T20 slice 20-I2a, Ruling
    # T20-9 I2-2): its TEST-ONLY binding, over a fresh resolve.
    return _h.test_tube_launch_params(ws._resolve_projectile_module(script))


def _k1_entry(ships):
    """One K1 session over `ships` (a K1 entry: it re-reads a stale launch
    cache first, the launch cache's refresh, launch_cache.h)."""
    from engine.appc import effect_queue as eq
    from engine.core import step_memo
    with eq.scope(), step_memo.combat_step():
        nc.k1_pump(list(ships), 1.0 / 60.0)


def test_pulse_record_equals_a_fresh_resolve_and_follows_the_module(
        arena, monkeypatch):
    from engine.appc import weapon_subsystems as ws
    vorcha = arena[1]
    cannons = [vorcha.GetPulseWeaponSystem().GetWeapon(i) for i in
               range(vorcha.GetPulseWeaponSystem().GetNumChildSubsystems())]
    assert cannons
    for cannon in cannons:
        assert _pulse_record(cannon) == _hexed(_fresh_pulse(cannon))
        assert _pulse_record(cannon)[0] == 1
    mod = importlib.import_module(cannons[0].GetProperty().GetModuleName())
    real = float(mod.GetLaunchSpeed())
    monkeypatch.setattr(mod, "GetLaunchSpeed", lambda: real + 1.0)
    # The module changed under a warm cache: the record is stale, a fresh
    # resolve is not.
    assert _pulse_record(cannons[0]) != _hexed(_fresh_pulse(cannons[0]))
    ws._reset_projectile_module_cache()         # the stale bump
    nc.refresh_stale_pulse_params()
    for cannon in cannons:
        assert _pulse_record(cannon) == _hexed(_fresh_pulse(cannon))
        assert _pulse_record(cannon)[1] == (real + 1.0).hex()


def _tube_records(galaxy):
    torps = galaxy.GetTorpedoSystem()
    prop = torps.GetProperty()
    ammo = torps.GetAmmoType(0)
    p, a = _dump(prop), _dump(ammo)
    return (prop, ammo,
            (p["slot0_launch_state"], float(p["slot0_launch_speed"]).hex()),
            (a["ammo_launch_state"], float(a["ammo_launch_speed"]).hex()))


def _hexed_tube(launch):
    return (launch[0], float(launch[1]).hex())


def test_tube_launch_records_equal_a_fresh_resolve_and_keep_the_p6_window(
        arena, monkeypatch):
    from engine.appc import weapon_subsystems as ws
    galaxy = arena[0]
    prop, ammo, slot0, launch = _tube_records(galaxy)
    slot0_script = _h.property_torpedo_script(prop, 0)
    ammo_script = ammo.GetTorpedoScript()
    # One script for both records, so the one module edited below reaches
    # both.
    assert slot0_script and slot0_script == ammo_script
    assert slot0 == _hexed_tube(_fresh_tube(slot0_script))
    assert launch == _hexed_tube(_fresh_tube(ammo_script))
    assert slot0[0] == launch[0] == LAUNCH_CACHED
    old = (slot0, launch)
    mod = importlib.import_module(ammo_script)
    real = float(mod.GetLaunchSpeed())
    monkeypatch.setattr(mod, "GetLaunchSpeed", lambda: real + 1.0)
    # THE P6 WINDOW: the cache reset between sessions leaves every row with
    # the launch it had, the module's new speed unread, through every
    # step that is not a K1 entry (each read follows one: the subsystem
    # stage, then K0's charging).
    from engine import host_loop
    from engine.core import loop as game_loop
    from engine.core.loop import TICK_DELTA
    ws._reset_projectile_module_cache()
    for step in (game_loop._update_ship_subsystems,
                 lambda: host_loop._advance_weapons(list(arena), TICK_DELTA)):
        App.g_kTimerManager._time += TICK_DELTA
        step()
        assert _tube_records(galaxy)[2:] == old
    # The next K1 entry re-reads it: each record equals a fresh resolve.
    _k1_entry([galaxy])
    _prop, _ammo, slot0, launch = _tube_records(galaxy)
    assert launch == _hexed_tube(_fresh_tube(ammo_script))
    assert slot0 == _hexed_tube(_fresh_tube(slot0_script))
    assert launch[1] == slot0[1] == (real + 1.0).hex()
