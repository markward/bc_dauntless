"""The state the K2 beam kernel reads, written through from Python (native
combat phase 2, Task 1; engine/appc/native_combat.py).

Each test drives a field through its PUBLIC API and reads the row back with
combat_dump; floats compare by float.hex(), never with a tolerance. The
switch-off case needs no test body of its own: the existing phaser tests run
with native off (Step 4 of the brief) are the proof.
"""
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
    """A Galaxy and a Bird of Prey in one set, native combat on."""
    nc.configure({})
    assert nc._enabled
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "native_k2_mirror")
    galaxy = _ship("Galaxy1", "galaxy")
    bop = _ship("BoP1", "birdofprey", at=(0.0, 300.0, 0.0))
    for ship in (galaxy, bop):
        pSet.AddObjectToSet(ship, ship.GetName())
    try:
        yield galaxy, bop
    finally:
        App.g_kSetManager.DeleteSet("native_k2_mirror")


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


def _hex(*xs):
    return tuple(float(x).hex() for x in xs)


def _vec(v):
    return None if v is None else _hex(*v)


def _first_bank(ship):
    return ship.GetPhaserSystem().GetWeapon(0)


def test_k2_fields_write_through(arena):
    galaxy, bop = arena
    # _target_subsystem: a ref to a Subsystem row, -1 for None, -2 for an
    # object the mirror cannot name.
    sensors = bop.GetSensorSubsystem()
    galaxy.SetTargetSubsystem(sensors)
    assert _dump(galaxy)["_target_subsystem"] == _slot(sensors)
    galaxy.SetTargetSubsystem(None)
    assert _dump(galaxy)["_target_subsystem"] == -1
    galaxy.SetTargetSubsystem(object())
    assert _dump(galaxy)["_target_subsystem"] == nc.REF_UNREPRESENTABLE
    galaxy.SetTargetSubsystem(sensors)

    # Manual aim offset: unset, set, cleared by UseTargetOffsetTG(0) and by
    # SetTarget (the old target's frame no longer applies).
    d = _dump(galaxy)
    assert d["_manual_target_offset"] is None and d["_use_target_offset"] == 0
    galaxy.set_manual_target_offset(TGPoint3(1.5, -2.25, 0.125))
    d = _dump(galaxy)
    assert _vec(d["_manual_target_offset"]) == _hex(1.5, -2.25, 0.125)
    assert d["_use_target_offset"] == 1
    galaxy.UseTargetOffsetTG(0)
    d = _dump(galaxy)
    assert d["_manual_target_offset"] is None and d["_use_target_offset"] == 0
    galaxy.set_manual_target_offset(TGPoint3(0.1, 0.2, 0.3))
    galaxy.SetTarget(bop)
    d = _dump(galaxy)
    assert d["_manual_target_offset"] is None and d["_use_target_offset"] == 0
    galaxy.set_manual_target_offset(TGPoint3(0.1, 0.2, 0.3))
    galaxy.UseTargetOffsetTG(1)
    assert _dump(galaxy)["_use_target_offset"] == 1

    # _shield_subsystem
    shields = galaxy.GetShields()
    assert _dump(galaxy)["_shield_subsystem"] == _slot(shields)
    galaxy.SetShieldSubsystem(None)
    assert _dump(galaxy)["_shield_subsystem"] == -1
    galaxy.SetShieldSubsystem(shields)
    assert _dump(galaxy)["_shield_subsystem"] == _slot(shields)

    # Hull box (owned since Stage 7b Task 3, spec 2026-11-18 §5.2, §8.4):
    # exactly ((3),(3)) is set and None unsets; anything else is refused,
    # counted, and the row keeps what it held.
    from engine import host_loop
    assert _dump(galaxy)["hull_box_set"] == 0
    host_loop._cache_shield_hull_box(galaxy, (0.5, -1.0, 0.25), (3.0, 7.0, 1.5))
    d = _dump(galaxy)
    c, hh = galaxy._shield_hull_box
    assert d["hull_box_set"] == 1
    assert _vec(d["_shield_hull_box_center"]) == _hex(*c)
    assert _vec(d["_shield_hull_box_half"]) == _hex(*hh)
    for bad in (((1.0, 2.0), (3.0, 4.0, 5.0)), (1.0, 2.0),
                ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0), (7.0, 8.0, 9.0)),
                ((1.0, "x", 3.0), (4.0, 5.0, 6.0))):
        n = nc.setter_refusals().get("_shield_hull_box", 0)
        with pytest.raises(TypeError):
            galaxy._shield_hull_box = bad
        assert nc.setter_refusals().get("_shield_hull_box", 0) == n + 1, bad
        assert _dump(galaxy)["hull_box_set"] == 1, bad
    galaxy._shield_hull_box = None
    assert _dump(galaxy)["hull_box_set"] == 0
    galaxy._shield_hull_box = ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))
    assert _dump(galaxy)["hull_box_set"] == 1

    # Class flags
    g = _dump(galaxy)
    assert g["is_ship_class"] == 1 and g["is_damageable"] == 1

    # Bank: _length (SetProperty), countdown (StartFiring, UpdateCharge),
    # dwell (accumulate / take).
    bank = _first_bank(galaxy)
    assert bank._length != 0.0
    assert _dump(bank)["_length"].hex() == bank._length.hex()
    system = galaxy.GetPhaserSystem()
    galaxy.SetAlertLevel(galaxy.RED_ALERT)
    system.TurnOn()
    for i in range(system.GetNumWeapons()):
        system.GetWeapon(i)._charge_level = system.GetWeapon(i)._max_charge
    galaxy.SetTarget(bop)
    system.StartFiring(bop)
    from engine import host_loop
    host_loop._advance_weapons([galaxy, bop], 1.0 / 60.0)
    lit = [system.GetWeapon(i) for i in range(system.GetNumWeapons())
           if system.GetWeapon(i)._firing]
    assert lit, "the pump lit no bank"
    bank = lit[0]
    assert _dump(bank)["_beam_on_countdown"].hex() == \
        bank._beam_on_countdown.hex() != (0.0).hex()
    bank.UpdateCharge(0.1)
    assert _dump(bank)["_beam_on_countdown"].hex() == \
        bank._beam_on_countdown.hex()
    from tests.helpers import beams
    assert beams.prime_lit_banks(system) >= 1
    assert _dump(bank)["_beam_on_countdown"].hex() == (0.0).hex()
    assert _dump(bank)["_dwell"].hex() == bank._dwell.hex() != (0.0).hex()
    bank.take_dwell()
    assert _dump(bank)["_dwell"].hex() == (0.0).hex()
    bank._beam_on_countdown = 0.0
    bank.accumulate_dwell(0.0166)
    assert _dump(bank)["_dwell"].hex() == bank._dwell.hex() != (0.0).hex()
    bank.StopFiring()
    assert _dump(bank)["_beam_on_countdown"].hex() == (0.0).hex()

    # Globals are Python's own values.
    from engine.appc import combat, weapon_subsystems
    got = _h.combat_dump_globals()
    assert float(got["BEAM_DWELL_FLUSH_S"]).hex() == \
        float(weapon_subsystems.BEAM_DWELL_FLUSH_S).hex()
    assert float(got["SHIELD_ELLIPSOID_AXIS_SCALE"]).hex() == \
        float(combat.SHIELD_ELLIPSOID_AXIS_SCALE).hex()
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


def test_class_flags_for_non_ship_objects(arena):
    galaxy, bop = arena
    # A bare ObjectClass is not a ShipClass and its GetShields is a stub.
    # A real non-ship App object (App.ObjectClass_Create is a stub whose
    # object carries no native base, so it cannot own a row: Task 5).
    from engine.appc.objects import ObjectClass
    obj = ObjectClass()
    if obj is None:
        pytest.skip("no ObjectClass_Create")
    nc.register(obj, "Object")
    d = _dump(obj)
    assert d["is_ship_class"] == 0 and d["is_damageable"] == 0


def test_set_max_shields_pushes_has_shields(arena):
    galaxy, bop = arena
    shields = galaxy.GetShields()
    assert shields.HasShields() == 1
    assert _dump(shields)["has_shields"] == 1
    for face in range(shields.NUM_SHIELDS):
        shields.SetMaxShields(face, 0)
    assert shields.HasShields() == 0
    assert _dump(shields)["has_shields"] == 0
    shields.SetMaxShields(2, 100.0)
    assert _dump(shields)["has_shields"] == 1
    shields.SetMaxShields(2, 0)
    assert _dump(shields)["has_shields"] == 0
    # A rebind of the whole list is a descriptor write.
    shields._max_shields = [5.0] * shields.NUM_SHIELDS
    assert _dump(shields)["has_shields"] == 1
    shields._max_shields = [0.0] * shields.NUM_SHIELDS
    assert _dump(shields)["has_shields"] == 0
    # A fresh generator is registered before __init__ gives it a list.
    from engine.appc.subsystems import ShieldSubsystem
    fresh = ShieldSubsystem("fresh")
    assert _dump(fresh)["has_shields"] == 0
    fresh.SetMaxShields(0, 3.0)
    assert _dump(fresh)["has_shields"] == 1
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


def test_an_overridden_has_shields_does_not_move_the_row():
    """Stage 3e spec §2.3 (the Appc contract): the row derives has_shields
    from _max_shields at every push, resync included; a subclass's own
    HasShields is not obeyed and never drops the row (before it, an answer
    int() rejected dropped the row at build)."""
    from engine.appc.subsystems import ShieldSubsystem

    class OddShields(ShieldSubsystem):
        def HasShields(self):
            return "yes"

    odd = OddShields("odd")
    odd.SetMaxShields(0, 3.0)
    good = ShieldSubsystem("good")
    good.SetMaxShields(0, 3.0)
    nc.configure({})
    assert nc._enabled
    assert _dump(odd)["has_shields"] == 1
    assert _dump(good)["has_shields"] == 1
    odd.SetMaxShields(0, 0.0)
    assert _dump(odd)["has_shields"] == 0
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


def test_tracked_instances_version_bumps():
    from engine.core.tracked_instances import TrackedInstances
    t = TrackedInstances()
    assert isinstance(t, dict) and isinstance(t.version, int)
    seen = [t.version]

    def moved():
        v = t.version
        ok = v > seen[-1]
        seen.append(v)
        return ok

    t["a"] = 1
    assert moved()
    t["a"] = 2                       # overwrite counts: the iid changed
    assert moved()
    del t["a"]
    assert moved()
    t["b"] = 3
    moved()
    assert t.pop("b") == 3
    assert moved()
    assert t.pop("zz", None) is None   # a miss changes nothing, but must not raise
    t.update({"c": 1}, d=2)
    assert moved()
    assert t.setdefault("e", 5) == 5
    assert moved()
    t.setdefault("e", 6)             # present: no mutation
    t["f"] = 1
    moved()
    t.popitem()
    assert moved()
    t |= {"g": 1}
    assert moved()
    t.clear()
    assert moved()
    # An ordinary dict in every other way.
    t["x"] = 9
    assert dict(t) == {"x": 9} and t.get("x") == 9 and "x" in t and len(t) == 1
    assert list(t.items()) == [("x", 9)] and t == {"x": 9}


def test_tracked_instances_survive_pickle_and_copy():
    """Unpickling (and copy / deepcopy, the same reduce path) fills the
    dict through __setitem__ BEFORE the instance __dict__ (and so
    `version`) is restored: the copy must come back an int version that
    still moves on the next mutation."""
    import copy
    import pickle
    from engine.core.tracked_instances import TrackedInstances
    t = TrackedInstances({"a": 1, "b": 2})
    t["c"] = 3
    for clone in (pickle.loads(pickle.dumps(t)), copy.copy(t),
                  copy.deepcopy(t)):
        assert type(clone) is TrackedInstances
        assert dict(clone) == {"a": 1, "b": 2, "c": 3}
        assert isinstance(clone.version, int)
        v = clone.version
        clone["d"] = 4
        assert clone.version > v


def test_session_ship_instances_is_tracked():
    from engine import host_loop
    from engine.core.tracked_instances import TrackedInstances
    s = host_loop.MissionSession(mission_name="x")
    assert isinstance(s.ship_instances, TrackedInstances)
    assert isinstance(s.ship_instances, dict)


def test_audit_clean_on_combat_stress(monkeypatch, tmp_path):
    """120 ticks of the busiest dev scene, K2 fields included."""
    from tests.helpers import bc_assets, headless_mission
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    monkeypatch.delenv("DAUNTLESS_NATIVE_AUDIT", raising=False)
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
    assert nc._enabled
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
        nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()
    assert any(_dump(b)["_dwell"] != 0.0 or _dump(b)["_beam_on_countdown"] != 0.0
               for s in ships if s.GetPhaserSystem() is not None
               for b in (s.GetPhaserSystem().GetWeapon(i)
                         for i in range(s.GetPhaserSystem().GetNumWeapons())))


_VISUALS_F = ("_length_texture_tile_per_unit", "_phaser_width", "_main_radius",
              "_core_scale", "_taper_radius", "_taper_ratio",
              "_taper_min_length", "_taper_max_length", "_perimeter_tile",
              "_texture_speed")


def test_bank_visuals_reach_the_mirror_after_set_property(arena):
    galaxy, _bop = arena
    bank = _first_bank(galaxy)
    d = _dump(bank)
    for name in _VISUALS_F:
        assert d[name].hex() == float(getattr(bank, name)).hex(), name
    assert bank._phaser_width != 0.0 and bank._main_radius != 0.0
    assert d["_num_sides"] == bank._num_sides
    for name in ("_outer_shell_color", "_inner_core_color"):
        assert getattr(bank, name) != (1.0, 1.0, 1.0, 1.0), name
        assert _hex(*d[name]) == _hex(*getattr(bank, name)), name


def test_a_value_written_after_set_property_reaches_the_mirror(arena):
    galaxy, _bop = arena
    bank = _first_bank(galaxy)
    bank._phaser_width = 0.7
    bank._outer_shell_color = (0.1, 0.2, 0.3, 0.4)
    assert _dump(bank)["_phaser_width"].hex() == (0.7).hex()
    assert _hex(*_dump(bank)["_outer_shell_color"]) == _hex(0.1, 0.2, 0.3, 0.4)


def test_num_sides_takes_an_integral_float_and_refuses_a_fraction(arena):
    """`_num_sides` is an owned int (Stage 7b): an integral float is stored
    as its int, a fraction refused and counted (before 7b the mirror
    truncated it). SetProperty's copy int()s first, so it never refuses."""
    galaxy, _bop = arena
    bank = _first_bank(galaxy)
    bank._num_sides = 7.0
    assert _dump(bank)["_num_sides"] == bank.GetNumSides() == 7
    before = nc.setter_refusals().get("_num_sides", 0)
    with pytest.raises(TypeError):
        bank._num_sides = 6.7
    assert nc.setter_refusals().get("_num_sides", 0) == before + 1
    assert _dump(bank)["_num_sides"] == bank.GetNumSides() == 7


@pytest.mark.parametrize("bad", [None, (1.0, 2.0, 3.0), (1.0, 2.0, 3.0, "x"),
                                 (1, 2, 3, 4, 5), "abcd"])
def test_a_non_tuple_colour_is_refused_and_counted(arena, bad):
    """The two colours are owned (Stage 7b, spec §5.2): a value that is not
    four numbers is refused and counted, and the row keeps its colour
    (before 7b it read as unset)."""
    galaxy, _bop = arena
    bank = _first_bank(galaxy)
    for name in ("_outer_shell_color", "_inner_core_color"):
        was = _dump(bank)[name]
        before = nc.setter_refusals().get(name, 0)
        with pytest.raises(TypeError):
            setattr(bank, name, bad)
        assert nc.setter_refusals().get(name, 0) == before + 1
        assert _hex(*_dump(bank)[name]) == _hex(*was)
    assert _dump(bank)["_length"].hex() == bank._length.hex()
    bank._outer_shell_color = (0.5, 0.5, 0.5, 1.0)
    assert _hex(*_dump(bank)["_outer_shell_color"]) == _hex(0.5, 0.5, 0.5, 1.0)


def test_hidden_is_mirrored(arena):
    galaxy, _bop = arena
    galaxy.SetHidden(1)
    assert _dump(galaxy)["_hidden"] == 1
    galaxy.SetHidden(0)
    assert _dump(galaxy)["_hidden"] == 0
