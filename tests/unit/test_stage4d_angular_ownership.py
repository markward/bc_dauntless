"""Stage 4d Task 4: ``PhysicsObjectClass._angular_velocity`` and
``_angular_space`` are C++-owned (spec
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
import pytest

import App

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.objects import PhysicsObjectClass
from tests.helpers.rowless import forget_row

MODEL = PhysicsObjectClass.DIRECTION_MODEL_SPACE
WORLD = PhysicsObjectClass.DIRECTION_WORLD_SPACE
_FIELDS = ("_angular_velocity", "_angular_space")


def _ship(name="Ang"):
    return App.ShipClass_Create(name)


def _slot(o):
    return o.__dict__["_nslot"]


def _dump(o):
    return _h.combat_dump(_slot(o))


def _xyz(p):
    return (p.x, p.y, p.z)


# ── the descriptors ─────────────────────────────────────────────────────────

def test_the_two_fields_are_owned():
    av = vars(PhysicsObjectClass)["_angular_velocity"]
    assert type(av) is nc.OwnedPoint and av._optional is True
    sp = vars(PhysicsObjectClass)["_angular_space"]
    assert isinstance(sp, nc.OwnedScalar) and sp._type is int
    assert {n for n, _f in nc._owned_fields_of(PhysicsObjectClass)} >= \
        set(_FIELDS)


# ── configured: the row is the only copy ────────────────────────────────────

def test_configured_the_row_holds_them_and_the_dict_does_not():
    assert nc._enabled
    s = _ship()
    for f in _FIELDS:
        assert f not in vars(s), f
    row = _dump(s)
    assert row["_angular_velocity_state"] == 1
    assert _xyz(s._angular_velocity) == (0.0, 0.0, 0.0)
    assert s._angular_velocity is not s._angular_velocity   # fresh copies
    # Never written: absent, as a plain attribute; the row holds WORLD.
    assert not hasattr(s, "_angular_space")
    assert getattr(s, "_angular_space", 7) == 7
    assert (row["_angular_space"], row["_angular_space_set"]) == (1, 0)


def test_a_write_reaches_the_row_and_reads_back_from_it():
    s = _ship()
    s.SetAngularVelocity(TGPoint3(0.25, -0.5, 2.0), MODEL)
    row = _dump(s)
    assert row["_angular_velocity_state"] == 1
    assert tuple(row["_angular_velocity"]) == (0.25, -0.5, 2.0)
    assert (row["_angular_space"], row["_angular_space_set"]) == (0, 1)
    assert _xyz(s._angular_velocity) == (0.25, -0.5, 2.0)
    assert type(s._angular_space) is int and s._angular_space == MODEL
    assert _xyz(s.GetAngularVelocity()) == (0.25, -0.5, 2.0)
    for f in _FIELDS:
        assert f not in vars(s), f
    s._angular_space = 5            # any int: held exactly
    assert s._angular_space == 5 and _dump(s)["_angular_space"] == 5
    s._angular_velocity = None
    assert s._angular_velocity is None
    assert _dump(s)["_angular_velocity_state"] == 0


def test_del_returns_the_space_to_absent():
    s = _ship()
    s._angular_space = MODEL
    del s._angular_space
    assert not hasattr(s, "_angular_space")
    row = _dump(s)
    assert (row["_angular_space"], row["_angular_space_set"]) == (WORLD, 0)
    with pytest.raises(AttributeError):
        del s._angular_space


def test_values_the_row_cannot_hold_raise_and_change_nothing():
    s = _ship()
    s.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.5), MODEL)
    before = repr(_dump(s))         # repr: a NaN field equals itself
    for bad in (0.5, "0", None, 2 ** 70):
        with pytest.raises(TypeError):
            s._angular_space = bad
    for bad in ((0.0, 0.0, 1.0), "x", 3):
        with pytest.raises(TypeError):
            s._angular_velocity = bad
    assert repr(_dump(s)) == before
    assert s._angular_space == MODEL


# ── the C++ side sees a write the same tick, and Python sees C++'s ──────────

def test_a_native_write_is_what_python_reads():
    s = _ship()
    h = _slot(s)
    _h.combat_set_fv(h, nc._fid("_angular_velocity"), [1.5, 0.0, -0.25])
    assert _xyz(s._angular_velocity) == (1.5, 0.0, -0.25)
    _h.combat_set_fv(h, nc._fid("_angular_velocity"), [])
    assert s._angular_velocity is None
    # A native write of the space is a write: it is present from then on.
    _h.combat_set_i(h, nc._fid("_angular_space"), 0)
    assert _dump(s)["_angular_space_set"] == 1
    assert s._angular_space == MODEL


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
        assert ship._angular_space == space
        _differential([ship], ticks=3, dt=0.7,
                      python=oracle_motion._step_ship_motion)


# ── hand-back, pre-configure, go-live ───────────────────────────────────────

def test_forget_rows_hands_the_row_values_back_exactly():
    a, b, c = _ship("A"), _ship("B"), _ship("C")
    a.SetAngularVelocity(TGPoint3(0.5, -1.0, 0.125), MODEL)
    b._angular_velocity = None
    b._angular_space = 5
    forget_row(a, b, c)
    da, db, dc = vars(a), vars(b), vars(c)
    av = da["_angular_velocity"]  # owned-guard: handed back
    assert type(av) is TGPoint3 and _xyz(av) == (0.5, -1.0, 0.125)
    assert type(da["_angular_space"]) is int  # owned-guard: handed back
    assert da["_angular_space"] == MODEL  # owned-guard: handed back
    assert db["_angular_velocity"] is None  # owned-guard: handed back
    assert db["_angular_space"] == 5  # owned-guard: handed back
    assert _xyz(dc["_angular_velocity"]) == (0.0, 0.0, 0.0)  # owned-guard: handed back
    assert "_angular_space" not in dc  # owned-guard: absent stays absent
    assert not hasattr(c, "_angular_space")
    # Row-less: plain attributes, validated the same.
    with pytest.raises(TypeError):
        a._angular_space = 0.5
    a._angular_space = WORLD
    assert da["_angular_space"] == WORLD  # owned-guard: row-less
    with pytest.raises(TypeError):
        c._angular_velocity = (0.0, 0.0, 1.0)
    assert _xyz(c._angular_velocity) == (0.0, 0.0, 0.0)


@pytest.mark.parametrize("before", ["preconfigure", "mirror_off"])
def test_going_live_pushes_values_written_while_off(before, monkeypatch):
    """Written while the mirror is off: the dict holds them; going live
    (native_combat._go_live -> resync) pushes them into the row, which then
    owns them; an absent space stays absent."""
    if before == "preconfigure":
        monkeypatch.setattr(nc, "_enabled", False)
    a, b = _ship("A"), _ship("B")
    if before == "mirror_off":
        monkeypatch.setattr(nc, "_enabled", False)
    a.SetAngularVelocity(TGPoint3(0.0, 0.75, 0.0), MODEL)
    b._angular_velocity = None
    assert "_angular_space" in vars(a)  # owned-guard: written while off
    assert "_angular_velocity" in vars(b)  # owned-guard: written while off
    nc._go_live()
    assert nc._enabled is True
    for s in (a, b):
        for f in _FIELDS:
            assert f not in vars(s), (s, f)
    ra, rb = _dump(a), _dump(b)
    assert tuple(ra["_angular_velocity"]) == (0.0, 0.75, 0.0)
    assert (ra["_angular_space"], ra["_angular_space_set"]) == (MODEL, 1)
    assert rb["_angular_velocity_state"] == 0
    assert (rb["_angular_space"], rb["_angular_space_set"]) == (WORLD, 0)
    assert a._angular_space == MODEL and not hasattr(b, "_angular_space")
    assert b._angular_velocity is None


# ── rocks ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("preset", [None, MODEL])
def test_becoming_a_rock_defaults_the_space_through_the_descriptor(preset):
    """RockClass._become_rock's default (WORLD when never set) goes through
    the descriptor: a value set before stays, and no dict copy appears."""
    from engine.rocks.rock import RockClass, maybe_become_rock
    ship = _ship("Rocky")
    if preset is not None:
        ship.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.1), preset)
    ship.SetGenus(App.GENUS_ASTEROID)
    assert maybe_become_rock(ship)
    assert isinstance(ship, RockClass)
    assert "_angular_space" not in vars(ship)
    want = WORLD if preset is None else preset
    assert ship._angular_space == want
    assert (_dump(ship)["_angular_space"],
            _dump(ship)["_angular_space_set"]) == (want, 1)
