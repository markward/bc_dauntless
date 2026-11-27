"""Stage 4d Task 4: ``PhysicsObjectClass._angular_velocity`` and
``_angular_space`` are C++-owned (C runtime phase 2 Task 8: members of the
object's NATIVE RECORD, native/src/host/objects_native.h, no descriptor;
the descriptor-validation and hand-back tests are retired with the
descriptors) (spec
docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md §2.4).

Before: a pushed NativeField(POINT_OR_NONE) and a pushed NativeOptionalField
(AngularSpaceField), Python's dict the copy, the row a one-way mirror.
After (our design, the prerequisite of the native warp-state step, which
writes both with no write-back):

* ``_angular_velocity`` is an ``OwnedPoint(optional=True)``: the row's
  point-or-none vector is the only copy; a read is a fresh TGPoint3 (or
  None); a write takes a TGPoint3 or None (anything else raises TypeError
  at the setter, the Stage 3c OwnedPoint rule).
* ``_angular_space`` is an owned int (``AngularSpaceField``, an
  OwnedScalar(int)) that keeps today's ABSENT state: never written (or
  ``del``-ed) it reads AttributeError, as a plain attribute, and the row
  holds 1 (DIRECTION_WORLD_SPACE, its reader's getattr default) with its
  presence flag ``_angular_space_set`` 0. A write, Python's or a native
  ``set_i``, sets the flag. The row holds the exact int, so kernel M reads
  MODEL for 0 and WORLD for any other int (Python's ``== 0``).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.objects import PhysicsObjectClass
from tests.helpers.rowless import forget_row
from tests.helpers import obj_members  # noqa: E402

MODEL = PhysicsObjectClass.DIRECTION_MODEL_SPACE
WORLD = PhysicsObjectClass.DIRECTION_WORLD_SPACE
_FIELDS = ("_angular_velocity", "_angular_space")


def _ship(name="Ang"):
    return App.ShipClass_Create(name)


def _slot(o):
    return handle_of(o)


def _dump(o):
    return _h.combat_dump(_slot(o))


def _xyz(p):
    return (p.x, p.y, p.z)


# ── the descriptors ─────────────────────────────────────────────────────────

def test_the_two_fields_are_record_members():
    for f in _FIELDS:
        assert f not in vars(PhysicsObjectClass), f


# ── configured: the row is the only copy ────────────────────────────────────

def test_configured_the_row_holds_them_and_the_dict_does_not():
    assert nc._h.combat_live()
    s = _ship()
    for f in _FIELDS:
        assert f not in vars(s), f
    row = _dump(s)
    assert row["_angular_velocity_state"] == 1
    assert _xyz(obj_members.get(s, "_angular_velocity")) == (0.0, 0.0, 0.0)
    assert obj_members.get(s, "_angular_velocity") is not obj_members.get(s, "_angular_velocity")   # fresh copies
    # Never written: absent, as a plain attribute; the row holds WORLD.
    assert not obj_members.has(s, "_angular_space")
    assert getattr(s, "_angular_space", 7) == 7
    assert (row["_angular_space"], row["_angular_space_set"]) == (1, 0)


def test_a_write_reaches_the_row_and_reads_back_from_it():
    s = _ship()
    s.SetAngularVelocity(TGPoint3(0.25, -0.5, 2.0), MODEL)
    row = _dump(s)
    assert row["_angular_velocity_state"] == 1
    assert tuple(row["_angular_velocity"]) == (0.25, -0.5, 2.0)
    assert (row["_angular_space"], row["_angular_space_set"]) == (0, 1)
    assert _xyz(obj_members.get(s, "_angular_velocity")) == (0.25, -0.5, 2.0)
    assert type(obj_members.get(s, "_angular_space")) is int and obj_members.get(s, "_angular_space") == MODEL
    assert _xyz(s.GetAngularVelocity()) == (0.25, -0.5, 2.0)
    for f in _FIELDS:
        assert f not in vars(s), f
    obj_members.put(s, _angular_space=5)  # any int: held exactly
    assert obj_members.get(s, "_angular_space") == 5 and _dump(s)["_angular_space"] == 5
    obj_members.put(s, _angular_velocity=None)
    assert obj_members.get(s, "_angular_velocity") is None
    assert _dump(s)["_angular_velocity_state"] == 0


def test_del_returns_the_space_to_absent():
    s = _ship()
    obj_members.put(s, _angular_space=MODEL)
    obj_members.put(s, _angular_space=None)
    assert not obj_members.has(s, "_angular_space")
    row = _dump(s)
    assert (row["_angular_space"], row["_angular_space_set"]) == (WORLD, 0)


# ── the C++ side sees a write the same tick, and Python sees C++'s ──────────

def test_a_native_write_is_what_python_reads():
    """The record's raw write (the family put: its native row, T20 slice
    20-G5b; the generic row writer is gone) is what the reads see."""
    s = _ship()
    obj_members.put(s, _angular_velocity=TGPoint3(1.5, 0.0, -0.25))
    assert _dump(s)["_angular_velocity"] == (1.5, 0.0, -0.25)
    assert _xyz(obj_members.get(s, "_angular_velocity")) == (1.5, 0.0, -0.25)
    obj_members.put(s, _angular_velocity=None)
    assert _dump(s)["_angular_velocity"] is None
    assert obj_members.get(s, "_angular_velocity") is None
    # A write of the space is a write: it is present from then on.
    obj_members.put(s, _angular_space=0)
    assert _dump(s)["_angular_space_set"] == 1
    assert obj_members.get(s, "_angular_space") == MODEL


def test_kernel_m_reads_the_exact_int_as_pythons_test():
    """A setpointless drifter spinning with `_angular_space` 5 (Python's
    `5 == MODEL_SPACE` is False: world) turns exactly as one set with
    WORLD; one with 0 as MODEL (kernel M's drift, native)."""
    from tests.helpers import oracle_motion
    from tests.unit.test_native_motion_kernel import (
        _differential, _rotate)
    for space in (MODEL, WORLD, 5, -3):
        ship = App.ShipClass_Create("Spin%d" % space)
        _rotate(ship, 1.3, (0.6, -0.2, 0.77))
        ship.SetVelocity(TGPoint3(0.4, -0.3, 0.2))
        ship.SetAngularVelocity(TGPoint3(1.1, -0.6, 0.45), space)
        assert obj_members.get(ship, "_angular_space") == space
        _differential([ship], ticks=3, dt=0.7,
                      python=oracle_motion._step_ship_motion)


# ── hand-back, pre-configure, go-live ───────────────────────────────────────

def test_configure_pushes_values_written_before_it():
    """Written before the first configure() (no rows yet, Stage 7a D1):
    the parked record holds them; configure() gives the ships their rows and
    the record moves in; an absent space stays absent."""
    nc._unconfigure()
    # Bare ships: ShipClass_Create's slot setters refuse a ship with no
    # native record (C runtime phase 2 Task 13, ruling T14-1).
    a, b = App.ShipClass(), App.ShipClass()
    a.SetAngularVelocity(TGPoint3(0.0, 0.75, 0.0), MODEL)
    obj_members.put(b, _angular_velocity=None)
    assert _h.object_members(a)["row"] is False  # no row yet: parked
    assert _h.object_members(b)["row"] is False
    nc.configure({})
    assert nc._h.combat_live() is True
    for s in (a, b):
        for f in _FIELDS:
            assert f not in vars(s), (s, f)
    ra, rb = _dump(a), _dump(b)
    assert tuple(ra["_angular_velocity"]) == (0.0, 0.75, 0.0)
    assert (ra["_angular_space"], ra["_angular_space_set"]) == (MODEL, 1)
    assert rb["_angular_velocity_state"] == 0
    assert (rb["_angular_space"], rb["_angular_space_set"]) == (WORLD, 0)
    assert obj_members.get(a, "_angular_space") == MODEL and not obj_members.has(b, "_angular_space")
    assert obj_members.get(b, "_angular_velocity") is None


# ── rocks ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("preset", [None, MODEL])
def test_becoming_a_rock_defaults_the_space_through_the_descriptor(preset):
    """BECOME's default (WORLD when never set; rocks_native.h) goes through
    the record: a value set before stays, and no dict copy appears."""
    from engine.rocks.rock import is_rock, maybe_become_rock
    ship = _ship("Rocky")
    if preset is not None:
        ship.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.1), preset)
    ship.SetGenus(App.GENUS_ASTEROID)
    assert maybe_become_rock(ship)
    assert is_rock(ship)
    assert "_angular_space" not in vars(ship)
    want = WORLD if preset is None else preset
    assert obj_members.get(ship, "_angular_space") == want
    assert (_dump(ship)["_angular_space"],
            _dump(ship)["_angular_space_set"]) == (want, 1)
