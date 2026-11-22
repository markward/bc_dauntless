"""Every input the native motion kernel (kernel M, native motion phase 2)
reads, written through to the native combat mirror
(engine/appc/native_combat.py). The fields kernel M writes are OWNED by the
row since Stage 3c (Task 5), and so are `_angular_velocity` /
`_angular_space` since Stage 4d Task 4 (the native warp-state step writes
them): the row is the only copy, a Python read is the row's value, and a
writer writes a whole value (a read point is a copy); the kernel's other
inputs are pushed copies kept current by their descriptors.

Each test writes through the real setter (or the engine's own in-place
writer) and reads the row back with combat_dump. Floats compare by
float.hex(), never with a tolerance. The expected encodings are spelled out
here, independently of native_combat's own encoders.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import types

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
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem,
)
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import sub_members as _sm  # noqa: E402

DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    assert nc._enabled
    yield
    nc.reset()


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


def _hex(values):
    return tuple(float(v).hex() for v in values)


# ── The encodings, spelled out independently ─────────────────────────────────

def _point(value):
    """(dumped vector, state) for a point-or-none row value."""
    if value is None:
        return None, 0
    if isinstance(value, TGPoint3):
        return _hex((value.x, value.y, value.z)), 1
    return _hex((0.0, 0.0, 0.0, 0.0)), 2


def _setpoint(value):
    if value is None:
        return ()
    try:
        speed, d, frame = value
        return _hex((float(speed), float(d.x), float(d.y), float(d.z),
                     float(frame)))
    except (TypeError, ValueError, AttributeError):
        return _hex((0.0,) * 6)


POINTS = ("_current_angular_velocity", "_drift_velocity",
          "_target_angular_velocity_setpoint", "_angular_velocity")


def _ship_expect(ship):
    """{dump key: expected} for every motion input of `ship`'s row."""
    out = {}
    for name in POINTS:
        # `_angular_velocity` is the native record's (C runtime phase 2
        # Task 8): read through it; the rest are ShipClass descriptors.
        v = (obj_members.get(ship, name) if name == "_angular_velocity"
             else getattr(ship, name, None))
        vec, state = _point(v)
        out[name] = vec
        out[name + "_state"] = state
    out["_current_speed"] = float(ship._current_speed).hex()
    # Owned since Stage 7c Task 2: through the descriptors.
    out["_speed_setpoint"] = _setpoint(ship._speed_setpoint)
    # Owned (Stage 4d Task 4): the exact int, the row's 1 while absent.
    sp = _h.object_angular_space(ship)
    out["_angular_space"] = 1 if sp is None else int(sp)
    # Owned (Stage 7b Task 3 / 7c Task 2): read through the descriptors.
    out["_static"] = 1 if obj_members.get(ship, "_static") else 0
    out["_stationary"] = int(ship._stationary)     # an int since 7c
    out["_insystem_warp_transit"] = (
        0 if _h.warp_flight_of(ship) is None else 1)
    ies = ship._impulse_engine_subsystem
    out["_impulse_engine_subsystem"] = -1 if ies is None else _slot(ies)
    return out


def _ship_got(ship):
    row = _dump(ship)
    out = {}
    for name in POINTS:
        v = row[name]
        out[name] = None if v is None else _hex(v)
        out[name + "_state"] = row[name + "_state"]
    out["_current_speed"] = float(row["_current_speed"]).hex()
    out["_speed_setpoint"] = _hex(row["_speed_setpoint"])
    for name in ("_angular_space", "_static", "_stationary",
                 "_insystem_warp_transit", "_impulse_engine_subsystem"):
        out[name] = row[name]
    return out


IES_FLOATS = ("_power_percentage_wanted", "_max_speed", "_max_accel",
              "_max_angular_velocity", "_max_angular_accel")


def _ies_expect(ies):
    # The subsystem's native record (C runtime phase 2 Task 9; owned by the
    # row since Stage 7b Task 4).
    return {n: float(_sm.get(ies, n)).hex() for n in IES_FLOATS}


def _ies_got(ies):
    row = _dump(ies)
    return {n: float(row[n]).hex() for n in IES_FLOATS}


def _check(ship):
    assert _ship_got(ship) == _ship_expect(ship)
    ies = ship.GetImpulseEngineSubsystem()
    if ies is not None:
        assert _ies_got(ies) == _ies_expect(ies)


# ── Every write pushes ───────────────────────────────────────────────────────

def test_each_motion_input_is_pushed_on_write():
    ship = App.ShipClass_Create("Mover")
    _check(ship)
    ies = ImpulseEngineSubsystem("Impulse")
    ship.SetImpulseEngineSubsystem(ies)
    assert _dump(ship)["_impulse_engine_subsystem"] == _slot(ies)
    _check(ship)
    writes = (
        lambda: ship.SetSpeed(3.5, TGPoint3(0.25, 1.0, -0.5), 1),
        lambda: ship.SetTargetAngularVelocityDirect(TGPoint3(0.1, -0.2, 0.3)),
        lambda: setattr(ship, "_current_speed", 2.25),
        lambda: setattr(ship, "_drift_velocity", TGPoint3(1.0, 2.0, 3.0)),
        lambda: setattr(ship, "_drift_velocity", None),
        lambda: ship.SetAngularVelocity(TGPoint3(0.01, 0.02, 0.03), 0),
        lambda: ship.SetAngularVelocity(TGPoint3(0.04, 0.05, 0.06), 1),
        lambda: ship.SetStatic(1),
        lambda: ship.SetStatic(0),
        lambda: ship.SetStationary(1),
        lambda: ship.SetStationary(0),
        lambda: ies.SetPowerPercentageWanted(0.75),
        lambda: ies.SetMaxSpeed(6.3),
        lambda: ies.SetMaxAccel(1.7),
        lambda: ies.SetMaxAngularVelocity(0.31),
        lambda: ies.SetMaxAngularAccel(0.11),
        lambda: _h.warp_start_flight(ship, _h.warp_make_heading_flight(
            (0.0, 1.0, 0.0), 0.0, {})),
        lambda: _h.warp_end_in_system_warp(ship, "stopped"),
        lambda: ship.CompleteStop(),
        lambda: ship.SetImpulseEngineSubsystem(None),
    )
    for i, write in enumerate(writes):
        write()
        assert _ship_got(ship) == _ship_expect(ship), "after write %d" % i
        assert _ies_got(ies) == _ies_expect(ies), "after write %d" % i
    assert _dump(ship)["_impulse_engine_subsystem"] == -1


def test_point_or_none_states():
    """The owned points (Stage 3c) take a TGPoint3, or None where optional;
    anything else raises TypeError at the setter and changes nothing (no
    state 2 from Python, no drop). `_angular_velocity` too, owned since
    Stage 4d Task 4 (before it a pushed input mirroring a non-TGPoint3 as
    state 2)."""
    ship = App.ShipClass_Create("Points")
    assert "_drift_velocity" not in ship.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    assert ship._drift_velocity is None
    assert _dump(ship)["_drift_velocity"] is None
    assert _dump(ship)["_drift_velocity_state"] == 0
    ship._drift_velocity = TGPoint3(1.5, -2.5, 3.5)
    assert _hex(_dump(ship)["_drift_velocity"]) == _hex((1.5, -2.5, 3.5))
    assert _dump(ship)["_drift_velocity_state"] == 1
    with pytest.raises(TypeError):
        ship._drift_velocity = (1.0, 2.0, 3.0)      # not a TGPoint3
    assert _dump(ship)["_drift_velocity_state"] == 1
    ship._drift_velocity = None
    assert _dump(ship)["_drift_velocity"] is None
    assert _dump(ship)["_drift_velocity_state"] == 0
    assert handle_of(ship) is not None
    for name in POINTS:
        if name == "_angular_velocity":
            continue    # the native record's (Task 8): no descriptor to test
        setattr(ship, name, TGPoint3(0.5, 0.0, 0.0))
        with pytest.raises(TypeError):
            setattr(ship, name, (0.0, 0.0, 0.0))
        assert _dump(ship)[name + "_state"] == 1
        assert _hex(_dump(ship)[name]) == _hex((0.5, 0.0, 0.0))
        setattr(ship, name, TGPoint3(0.0, 0.0, 0.0))
        assert _dump(ship)[name + "_state"] == 1
    assert handle_of(ship) is not None
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


def test_absent_optional_fields_read_like_plain_attributes():
    """`_angular_space` is ABSENT until first written, and its reader uses
    getattr's default: the descriptor must not answer such a read itself.
    `del` returns the row to the absent value. `_drift_velocity`, owned
    since Stage 3c, reads None until written (its readers' default), and
    has no `del`."""
    from engine.appc.objects import PhysicsObjectClass
    ship = App.ShipClass_Create("Absent")
    assert "_angular_space" not in ship.__dict__  # owned-guard: absent, never written
    assert getattr(ship, "_angular_space", 7) == 7
    assert not obj_members.has(ship, "_angular_space")
    assert ship._drift_velocity is None
    ship._drift_velocity = TGPoint3(1.0, 2.0, 3.0)
    ship.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.1),
                            PhysicsObjectClass.DIRECTION_MODEL_SPACE)
    assert _dump(ship)["_drift_velocity_state"] == 1
    assert _dump(ship)["_angular_space"] == 0
    obj_members.put(ship, _angular_space=None)
    assert _dump(ship)["_angular_space"] == \
        PhysicsObjectClass.DIRECTION_WORLD_SPACE
    with pytest.raises(AttributeError):
        del ship._drift_velocity
    assert _dump(ship)["_drift_velocity_state"] == 1
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


def test_speed_setpoint_none_tuple_and_garbage():
    """Since Stage 7c Task 2 garbage is refused at the setter (TypeError,
    counted) and the row keeps its value: no row holds the old [0]*6."""
    ship = App.ShipClass_Create("Setpoint")
    assert _dump(ship)["_speed_setpoint"] == []
    ship.SetSpeed(-1.25, TGPoint3(0.0, 1.0, 0.0), 0)
    assert _hex(_dump(ship)["_speed_setpoint"]) == _hex(
        (-1.25, 0.0, 1.0, 0.0, 0.0))
    for garbage in ("garbage", (1.0, 2.0), (1.0, (0.0, 1.0, 0.0), 0),
                    (1.0, TGPoint3(0.0, 1.0, 0.0), "model"), 7):
        with pytest.raises(TypeError):
            ship._speed_setpoint = garbage
        assert _hex(_dump(ship)["_speed_setpoint"]) == _hex(
            (-1.25, 0.0, 1.0, 0.0, 0.0)), garbage
        assert handle_of(ship) is not None
    ship._speed_setpoint = None
    assert _dump(ship)["_speed_setpoint"] == []
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


def test_angular_space_defaults_to_world_and_rock_setdefault_agrees():
    from engine.appc.objects import PhysicsObjectClass
    from engine.rocks.rock import RockClass, maybe_become_rock
    world = PhysicsObjectClass.DIRECTION_WORLD_SPACE
    ship = App.ShipClass_Create("Spaceless")
    assert "_angular_space" not in ship.__dict__  # owned-guard: absent, never written
    assert _dump(ship)["_angular_space"] == world
    ship.SetGenus(App.GENUS_ASTEROID)
    assert maybe_become_rock(ship)
    assert isinstance(ship, RockClass)
    # Through the descriptor (owned since Stage 4d Task 4): present, WORLD,
    # no dict copy.
    assert "_angular_space" not in ship.__dict__  # owned-guard: the row owns it
    assert obj_members.get(ship, "_angular_space") == world
    assert _dump(ship)["_angular_space"] == world
    assert _dump(ship)["_angular_space_set"] == 1
    ship.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.1),
                            PhysicsObjectClass.DIRECTION_MODEL_SPACE)
    assert _dump(ship)["_angular_space"] == \
        PhysicsObjectClass.DIRECTION_MODEL_SPACE
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


# ── Angular velocity writers write whole values ─────────────────────────────

def _cav_matches(ship, want):
    cav = ship._current_angular_velocity
    assert _hex((cav.x, cav.y, cav.z)) == _hex(want)
    row = _dump(ship)
    assert row["_current_angular_velocity_state"] == 1
    assert _hex(row["_current_angular_velocity"]) == _hex(want)
    assert "_current_angular_velocity" not in ship.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    assert float(row["_current_speed"]).hex() == \
        float(ship._current_speed).hex()


def test_angular_velocity_writers_write_whole_values():
    """`_current_angular_velocity` is owned by the row (Stage 3c) and read
    as a fresh copy, so the helm writes a whole TGPoint3 (an in-place edit
    of a copy would be lost) and kernel M's step writes the row; the row
    holds it."""
    from engine import host_loop
    from tests.helpers.motion_stage import step_motion
    ship = App.ShipClass_Create("Whole")
    first = ship._current_angular_velocity
    assert first is not ship._current_angular_velocity  # a fresh copy

    # The helm's flight (the C law, helm_fly) holding pitch up, yaw right
    # and roll left: the body rate it writes is (pitch, -roll, -yaw).
    _speed, p, y, r, _drift = host_loop._native_host.helm_fly(
        ship, DT, 0, 0.0, 0.0, 0.0, 0.0, None, 2 | 8 | 16)
    assert (p, y, r) != (0.0, 0.0, 0.0)
    _cav_matches(ship, (p, -r, -y))

    control = types.SimpleNamespace(
        _current_speed=1.5, _current_pitch_rate=-0.05,
        _current_yaw_rate=0.07, _current_roll_rate=0.11)
    host_loop._PlayerControl._sync_ship_integrator_from_control(control, ship)
    _cav_matches(ship, (-0.05, -0.11, -0.07))

    ship.SetTargetAngularVelocityDirect(TGPoint3(0.4, 0.5, -0.6))
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), 0)
    cav = ship._current_angular_velocity
    before = (cav.x, cav.y, cav.z)
    step_motion(ship, DT)
    cav = ship._current_angular_velocity
    assert (cav.x, cav.y, cav.z) != before                      # it ramped
    _cav_matches(ship, (cav.x, cav.y, cav.z))
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


# ── No class flags (Stage 3c) ────────────────────────────────────────────────

class _ModShip(ShipClass):
    def SetVelocity(self, v) -> None:
        super().SetVelocity(v)


class _ModImpulse(ImpulseEngineSubsystem):
    def IsOn(self) -> int:
        return super().IsOn()


class _ModPod(ShipSubsystem):
    def GetConditionPercentage(self) -> float:
        return super().GetConditionPercentage()


def test_no_motion_class_flags():
    """The motion class flags (motion_stock, motion_ies_stock,
    motion_pod_stock) are gone with kernel M's override gates (the Appc
    contract, native App layer Stage 3c spec section 4.3): no row holds
    one, stock or mod class."""
    gone = {"motion_stock", "motion_ies_stock", "motion_pod_stock"}
    for obj in (App.ShipClass_Create("Stock"), _ModShip(),
                ImpulseEngineSubsystem("Impulse"), _ModImpulse("Impulse"),
                ShipSubsystem("Pod"), _ModPod("Pod")):
        assert not gone & set(_dump(obj)), type(obj).__name__
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()


# ── The net: a headless fight audits clean ───────────────────────────────────

def test_audit_clean_after_a_headless_fight(monkeypatch, tmp_path):
    """120 GameLoop ticks of combat_stress (8 ships) under
    DAUNTLESS_NATIVE_AUDIT=1, which audits the mirror at the end of every
    tick: a motion input written without a push shows up here."""
    from tests.helpers import bc_assets, headless_mission
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    monkeypatch.setenv("DAUNTLESS_NATIVE_AUDIT", "1")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "8")
    nc.reset()
    App.g_kTimerManager._time = 0.0
    import random
    random.seed(0)
    headless_mission.load("engine.dev_missions.combat_stress")
    from engine import host_loop
    from engine.appc.ship_iter import iter_ships
    from engine.core import step_memo
    from engine.core.loop import GameLoop
    host_loop._reset_sensor_state()
    step_memo.forget()
    loop = GameLoop()
    assert nc.audit_enabled()
    ships = list(iter_ships())
    assert len(ships) >= 8
    speeds = {id(s): s._current_speed for s in ships}
    for _ in range(120):
        loop.tick()
    assert nc.audit_failures() == [], nc.audit_failures()
    # The fight moved ships: the audit saw motion inputs change.
    assert any(s._current_speed != speeds[id(s)] for s in ships)


def test_velocity_state_beside_the_vec3():
    """`_velocity` keeps its VEC3 encoding (the other kernels read the
    vector) and `_velocity_state` beside it for kernel M. Owned since Stage
    3c: Python writes only a TGPoint3 (state 1); anything else raises
    TypeError at the setter and keeps the row as it was."""
    ship = App.ShipClass_Create("Vel")
    assert _dump(ship)["_velocity_state"] == 1
    ship.SetVelocity(TGPoint3(1.5, -2.5, 3.5))
    row = _dump(ship)
    assert (_hex(row["_velocity"]), row["_velocity_state"]) == (
        _hex((1.5, -2.5, 3.5)), 1)
    # The App setter refuses what is no point (its attribute reads): the
    # record (C runtime phase 2 Task 8) keeps what it held.
    for bad in ((4.0, 5.0, 6.0), None):
        with pytest.raises(AttributeError):
            ship.SetVelocity(bad)
    row = _dump(ship)
    assert handle_of(ship) is not None
    assert (_hex(row["_velocity"]), row["_velocity_state"]) == (
        _hex((1.5, -2.5, 3.5)), 1)
    v = obj_members.get(ship, "_velocity")
    assert (v.x, v.y, v.z) == (1.5, -2.5, 3.5)
    assert "_velocity" not in ship.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
