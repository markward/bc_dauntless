"""ShipClass.GetAngularVelocity / GetAngularVelocityTG are C (C runtime
phase 2, T20 slice 20-M2; Ruling AUD-7; native/src/host/
ship_motion_native.h, methods/ship.def).

The deleted engine/appc/ships.py bodies, statement for statement, over the
ship's native record: the motion law's body rate (kernel M's
`_current_angular_velocity`, body frame). A zero rate answers
PhysicsObjectClass's spin (its C function, called directly, never the
attribute); DIRECTION_MODEL_SPACE answers the rate itself; anything else the
rate through the world rotation (R . w, each row summed left to right).
`_python_tg` / `_python_av` below are those bodies, frozen, over the same
ship.

`_dauntless_host.motion_body_rate` is the engine's read of the same member
(collisions._resolve_body's contact-point velocity).
"""
import math

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import DamageableObject, PhysicsObjectClass
from engine.appc.ships import ShipClass
from tests.helpers import row_growth, ship_members
from tests.helpers.rowless import forget_row

MODEL = PhysicsObjectClass.DIRECTION_MODEL_SPACE
WORLD = PhysicsObjectClass.DIRECTION_WORLD_SPACE
_NAN = float("nan")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _ship(rate=None, turn=(0.7, TGPoint3(0.3, -0.5, 0.8)), spin=None):
    ship = App.ShipClass_Create("Spinner")
    if turn is not None:
        axis = turn[1]
        axis.Unitize()
        m = TGMatrix3()
        m.MakeRotation(turn[0], axis)
        ship.SetMatrixRotation(m)
    if spin is not None:
        ship.SetAngularVelocity(TGPoint3(*spin), WORLD)
    if rate is not None:
        ship_members.put(ship, _current_angular_velocity=TGPoint3(*rate))
    return ship


def _python_tg(ship):
    """The deleted ShipClass.GetAngularVelocityTG (c2e5bab67
    engine/appc/ships.py), `super()` as the base's own method."""
    cav = ship_members.get(ship, "_current_angular_velocity")
    if not (cav.x or cav.y or cav.z):
        return PhysicsObjectClass.GetAngularVelocityTG(ship)
    v = TGPoint3(cav.x, cav.y, cav.z)
    v.MultMatrixLeft(ship.GetWorldRotation())          # R . w_body
    return v


def _python_av(ship, space=None):
    """The deleted ShipClass.GetAngularVelocity."""
    cav = ship_members.get(ship, "_current_angular_velocity")
    if not (cav.x or cav.y or cav.z):
        return (PhysicsObjectClass.GetAngularVelocity(ship) if space is None
                else PhysicsObjectClass.GetAngularVelocity(ship, space))
    if space == getattr(App.PhysicsObjectClass, "DIRECTION_MODEL_SPACE", 1):
        return TGPoint3(cav.x, cav.y, cav.z)
    return _python_tg(ship)


def _bits(p):
    assert type(p) is TGPoint3, type(p)
    return (float(p.x).hex(), float(p.y).hex(), float(p.z).hex())


@pytest.mark.parametrize("name", ["GetAngularVelocity", "GetAngularVelocityTG"])
def test_the_two_getters_are_ship_class_method_table_entries(name):
    d = vars(ShipClass).get(name)
    assert type(d).__name__ == "method_descriptor", (name, type(d))
    owner, installed_as, _reads = _h.method_getter_target(d)
    assert (owner, installed_as) == (ShipClass, name)
    # The base's own entries stay (a non-ship physics object's).
    assert type(vars(PhysicsObjectClass)[name]).__name__ == "method_descriptor"


_RATES = [(0.25, -0.5, 1.5), (0.0, 0.0, 2.0), (1e-300, 0.0, 0.0),
          (_NAN, 0.0, 0.0), (-0.0, 3.0, 5e-324), (math.inf, -1.0, 0.125)]


@pytest.mark.parametrize("rate", _RATES)
def test_a_turning_ship_answers_its_body_rate_through_the_world_rotation(rate):
    """The TURNING case (a zero rate would pass on the base's spin alone):
    R . w_body, the Python body's bits; the base's spin is not the answer."""
    ship = _ship(rate=rate, spin=(9.0, 8.0, 7.0))
    want = _bits(_python_tg(ship))
    assert _bits(ship.GetAngularVelocityTG()) == want
    assert want != _bits(PhysicsObjectClass.GetAngularVelocityTG(ship))
    for args in ((), (None,), (WORLD,), (7,), ("model",)):
        assert _bits(ship.GetAngularVelocity(*args)) == \
            _bits(_python_av(ship, *args)) == want, args
    assert _bits(ship.GetAngularVelocity(space=WORLD)) == want
    # DIRECTION_MODEL_SPACE: the body rate itself, unrotated, a fresh point.
    body = ship.GetAngularVelocity(MODEL)
    assert _bits(body) == _bits(TGPoint3(*rate)) == _bits(_python_av(ship, MODEL))
    assert _bits(ship.GetAngularVelocity(space=MODEL)) == _bits(body)
    body.x = 123.0
    assert _bits(ship.GetAngularVelocity(MODEL)) == _bits(TGPoint3(*rate))


def test_the_rotation_is_r_times_w_not_its_transpose():
    """A quarter turn about +Z takes a body rate about +X onto world +Y
    (v_world = R . v_body, CLAUDE.md's rotation convention)."""
    ship = _ship(rate=(2.0, 0.0, 0.0), turn=(math.pi / 2, TGPoint3(0, 0, 1)))
    got = ship.GetAngularVelocityTG()
    assert got.y == pytest.approx(2.0) and abs(got.x) < 1e-12 and got.z == 0.0


@pytest.mark.parametrize("rate", [(0.0, 0.0, 0.0), (-0.0, 0.0, -0.0)])
def test_a_ship_at_rest_answers_the_bases_spin(rate):
    """Not turning under its own controller: a drifter or a rock spins by
    SetAngularVelocity (kernel M's drift step), PhysicsObjectClass's field."""
    ship = _ship(rate=rate, spin=(0.5, -0.25, 3.0))
    spin = _bits(TGPoint3(0.5, -0.25, 3.0))
    assert _bits(ship.GetAngularVelocityTG()) == spin == _bits(_python_tg(ship))
    for args in ((), (None,), (MODEL,), (WORLD,)):
        assert _bits(ship.GetAngularVelocity(*args)) == spin == \
            _bits(_python_av(ship, *args))
    assert _bits(ship.GetAngularVelocity(space=MODEL)) == spin


def test_the_base_is_its_c_function_never_a_patched_attribute(monkeypatch):
    """Native code calls C directly: a patch of PhysicsObjectClass's getter
    reaches Python callers of it, not the ship's fall back."""
    ship = _ship(rate=(0.0, 0.0, 0.0), spin=(1.0, 2.0, 3.0))
    calls = []
    for name in ("GetAngularVelocity", "GetAngularVelocityTG"):
        monkeypatch.setattr(PhysicsObjectClass, name,
                            lambda self, *a: calls.append(1) or TGPoint3(9, 9, 9))
    spin = _bits(TGPoint3(1.0, 2.0, 3.0))
    assert _bits(ship.GetAngularVelocityTG()) == spin
    assert _bits(ship.GetAngularVelocity()) == spin
    assert _bits(ship.GetAngularVelocity(MODEL)) == spin
    assert calls == []


def test_the_model_space_constant_is_read_by_name_at_the_call(monkeypatch):
    """`space == getattr(App.PhysicsObjectClass, "DIRECTION_MODEL_SPACE",
    1)`: the class and the constant are read at each call (a rebinding is
    seen), with 1 for a missing constant."""
    ship = _ship(rate=(0.25, -0.5, 1.5))
    body, world = _bits(TGPoint3(0.25, -0.5, 1.5)), _bits(_python_tg(ship))
    assert body != world
    assert _bits(ship.GetAngularVelocity(MODEL)) == body
    monkeypatch.setattr(App.PhysicsObjectClass, "DIRECTION_MODEL_SPACE", 5)
    assert _bits(ship.GetAngularVelocity(5)) == body
    assert _bits(ship.GetAngularVelocity(0)) == world
    monkeypatch.delattr(App.PhysicsObjectClass, "DIRECTION_MODEL_SPACE")
    assert _bits(ship.GetAngularVelocity(1)) == body
    assert _bits(ship.GetAngularVelocity(0)) == world
    monkeypatch.undo()

    class Other:
        DIRECTION_MODEL_SPACE = "model"
    monkeypatch.setattr(App, "PhysicsObjectClass", Other)
    assert _bits(ship.GetAngularVelocity("model")) == body
    assert _bits(ship.GetAngularVelocity(0)) == world


def test_the_comparison_is_the_spaces_own_and_the_rate_is_read_after_it():
    """`space == <constant>` runs `space`'s __eq__ (Python): one that grows
    the Object table (the row moves) and changes the live body rate. The
    world answer is GetAngularVelocityTG's, which reads the record again;
    the model answer is the rate read before the comparison (the body's
    `cav`)."""
    ship = _ship(rate=(0.25, -0.5, 1.5))
    mover = row_growth.Mover(0, _h.handle_of(ship), DamageableObject)

    class Space:
        def __init__(self, equal):
            self.equal = equal

        def __eq__(self, other):
            mover._move()
            ship_members.put(
                ship, _current_angular_velocity=TGPoint3(4.0, 5.0, 6.0))
            return self.equal

    got = ship.GetAngularVelocity(Space(False))
    assert mover.moved
    assert _bits(got) == _bits(_python_tg(ship))        # the NEW rate, rotated
    assert _bits(_python_tg(ship)) != _bits(TGPoint3(4.0, 5.0, 6.0))
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.25, -0.5, 1.5))
    got = ship.GetAngularVelocity(Space(True))
    assert _bits(got) == _bits(TGPoint3(0.25, -0.5, 1.5))    # read before


def test_an_unset_rate_raises_attribute_error_and_an_odd_one_type_error():
    ship = _ship()
    h = _h.handle_of(ship)
    _h.combat_set_fv(h, nc._fid("_current_angular_velocity"), [])
    for call in (ship.GetAngularVelocityTG, ship.GetAngularVelocity,
                 lambda: ship.GetAngularVelocity(MODEL)):
        with pytest.raises(AttributeError) as e:
            call()
        assert str(e.value) == "_current_angular_velocity"
    assert _h.motion_body_rate(ship) is None
    _h.combat_set_fv(h, nc._fid("_current_angular_velocity"),
                     [0.0, 0.0, 0.0, 0.0])
    for call in (ship.GetAngularVelocityTG, ship.GetAngularVelocity,
                 lambda: _h.motion_body_rate(ship)):
        with pytest.raises(TypeError, match="unrepresentable"):
            call()


@pytest.mark.parametrize("args,kwargs", [((1, 2), {}), ((), {"bad": 1}),
                                         ((1,), {"space": 1})])
def test_get_angular_velocity_rejects_bad_arguments(args, kwargs):
    ship = _ship(rate=(0.25, -0.5, 1.5))
    with pytest.raises(TypeError, match="GetAngularVelocity"):
        ship.GetAngularVelocity(*args, **kwargs)
    with pytest.raises(TypeError):
        ship.GetAngularVelocityTG(1)


def test_a_ship_with_no_row_answers_from_its_parked_record():
    """Ruling T13-2: the row taken back, the parked record answers, turning
    and at rest; the row made again answers the same."""
    ship = _ship(rate=(0.25, -0.5, 1.5), spin=(1.0, 2.0, 3.0))
    want = (_bits(ship.GetAngularVelocityTG()),
            _bits(ship.GetAngularVelocity(MODEL)))
    forget_row(ship)
    assert _h.handle_of(ship) is None
    assert (_bits(ship.GetAngularVelocityTG()),
            _bits(ship.GetAngularVelocity(MODEL))) == want
    assert _h.motion_body_rate(ship) == (0.25, -0.5, 1.5)
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.0, 0.0, 0.0))
    assert _bits(ship.GetAngularVelocityTG()) == _bits(TGPoint3(1.0, 2.0, 3.0))
    nc.register(ship, "Object")
    assert _bits(ship.GetAngularVelocity()) == _bits(TGPoint3(1.0, 2.0, 3.0))


# ── motion_body_rate: the engine's read (collisions._resolve_body) ──────────

def test_motion_body_rate_is_the_records_body_rate():
    ship = _ship(rate=(0.25, -0.5, 1.5))
    assert _h.motion_body_rate(ship) == (0.25, -0.5, 1.5)
    assert _h.motion_body_rate(_ship()) == (0.0, 0.0, 0.0)

    class Duck:
        _current_angular_velocity = TGPoint3(1.0, 1.0, 1.0)

    with pytest.raises(RuntimeError, match="no native record"):
        _h.motion_body_rate(Duck())


def test_a_spinning_ships_collision_body_carries_its_world_rate():
    """collisions._resolve_body's contact-point velocity needs omega in
    WORLD space: the body rate through the ship's rotation; zero at rest."""
    from engine.appc import collisions
    ship = _ship(rate=(0.25, -0.5, 1.5))
    ship.SetMass(100.0)
    ship.SetRadius(2.0)
    body = collisions._resolve_body(ship)
    assert _bits(body.angular) == _bits(_python_tg(ship))
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.0, 0.0, 0.0))
    assert _bits(collisions._resolve_body(ship).angular) == _bits(TGPoint3(0, 0, 0))


# ── GetAccelerationTG's native read declines what has no such member ────────

def test_the_native_acceleration_read_declines_what_is_no_physics_object():
    """fire::read_acceleration answers a PhysicsObjectClass's record member
    (zeros for a non-ship) and declines anything else, whose own
    GetAccelerationTG then answers: a test double, whatever attribute it
    carries."""
    class Duck:
        _acceleration = (1.0, 2.0, 3.0)

    assert _h.combat_ai_fire_read_acceleration(Duck()) is None
    assert _h.combat_ai_fire_read_acceleration(PhysicsObjectClass()) == (
        0.0, 0.0, 0.0)
    ship = _ship()
    ship_members.put(ship, _acceleration=(1.0, 2.0, 3.0))
    assert _h.combat_ai_fire_read_acceleration(ship) == (1.0, 2.0, 3.0)
    forget_row(ship)
    assert _h.combat_ai_fire_read_acceleration(ship) == (1.0, 2.0, 3.0)
    out = ship.GetAccelerationTG()
    assert (out.x, out.y, out.z) == (1.0, 2.0, 3.0)
