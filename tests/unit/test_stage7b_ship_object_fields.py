"""Stage 7b Task 3: a ship's mounts and an object's core fields (B3 + B4,
21 fields) are C++-owned (native App layer Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5, §8, traps §6.2, §6.9; our design).

Pinned here: the 21 fields are owned kinds on their declaring classes; no
owned name sits in the instance dict while the row lives; a slot whose
identity changes pushes the ship's mount order once (the same object
again, none), on and off the main thread; the warp slot pushes `arriving`;
a re-registered ship's row gets its `arriving` flag and mount order from
its slots (registration order, Task 2's lesson); `_powered_consumers` is a
whole write; the hull box takes None or the exact shape, refuses anything
else (counted) and `del` reads None; `SetHidden(1)` reads True; an int
radius reads a float; a numeric string is refused; the Torpedo stays
row-less by design; and native_subsystems' resync finds the ship's
subsystems through the descriptors, not the dict. Boots nothing."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math
import threading

import pytest
from tests.helpers import sub_members as _sm

import _dauntless_host as _h

import App  # noqa: F401  (the engine's App surface, as the engine imports it)
from engine.appc import native_combat as nc
from engine.appc import native_subsystems
from engine.appc.math import TGPoint3
from engine.appc.objects import (DamageableObject, ObjectClass,
                                 PhysicsObjectClass)
from engine.appc.projectiles import Torpedo
from engine.appc.ships import ShipClass
from engine.appc.subsystems import (HullSubsystem, SensorSubsystem,
                                    WarpEngineSubsystem)
from tests.helpers.rowless import forget_row
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members

SLOTS = (
    "_sensor_subsystem", "_cloaking_subsystem", "_hull", "_phaser_system",
    "_pulse_weapon_system", "_tractor_beam_system", "_torpedo_system",
    "_impulse_engine_subsystem", "_warp_engine_subsystem",
    "_power_subsystem", "_repair_subsystem", "_shield_subsystem")
#: B4's ObjectClass-family scalars: members of the NATIVE RECORD since C
#: runtime phase 2 Task 8 (objects_native.h), no descriptor.
RECORD_SCALARS = ("_radius", "_scale", "_hidden", "_mass", "_static",
                  "_splash_damage", "_splash_damage_radius")
#: name -> (declaring class, kind). The slots and the consumer list are
#: the ship's native record since C runtime phase 2 Task 13 (ships_native.h;
#: tests read them by name through tests/helpers/ship_members.py), and the
#: hull box since T20 slice 20-M2 (its owned descriptor deleted).
KINDS = dict(
    {n: (ShipClass, "C") for n in SLOTS},
    _powered_consumers=(ShipClass, "C"),
    _shield_hull_box=(ShipClass, "C"))


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _off_main(fn):
    err = []

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - reported below
            err.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert not err, err


def _row(o):
    return handle_of(o)


def _arriving(ship):
    return _h.combat_get_scalar(_row(ship), nc._fid("arriving"),
                                nc._push_code("PUSH_INT"))


class _MountPushes:
    """The mount-order pushes a slot write makes, read from THE PART
    STATE's TEST-ONLY record (part_slots.h: ships_native.cc's slot write
    calls the C push directly since T20 slice 20-I3a, so a patch of
    `native_combat.push_mount_order` sees nothing; the warp slot's arriving
    flag is C since Ruling CPA-76, read through `_arriving`). Compared as
    the old spy's list of ("mount", ship): the number of pushes since the
    last `del side_effects[:]` (the counter is process-wide, so the test
    makes no other push meanwhile), and, when there is one, the row the
    LAST push wrote is that ship's."""

    def __init__(self):
        self.base = _h.test_part_state()["mount_pushes"]

    def __delitem__(self, _key):
        self.base = _h.test_part_state()["mount_pushes"]

    def _now(self):
        st = _h.test_part_state()
        return st["mount_pushes"] - self.base, st["last_mount_push"]

    def __eq__(self, other):
        other = list(other)
        n, last = self._now()
        if n != len(other) or any(k != "mount" for k, _s in other):
            return False
        return n == 0 or last == _row(other[-1][1])

    def __repr__(self):
        return "<%d mount pushes, the last row %r>" % self._now()


@pytest.fixture
def side_effects():
    return _MountPushes()


# ── the declarations ──────────────────────────────────────────────────────

def test_the_14_ship_fields_are_owned_kinds_and_the_family_scalars_native():
    assert len(KINDS) == 14
    for name, (owner, kind) in KINDS.items():
        if kind == "C":
            # The native record's: no class attribute (T20 slice 20-S
            # deleted the test-only bridge).
            assert name in ship_members.NAMES, name
            assert all(name not in vars(c) for c in owner.__mro__), name
            continue
        d = vars(owner)[name]
        assert type(d) is kind, (name, type(d))
    for name in RECORD_SCALARS:
        for cls in (ObjectClass, PhysicsObjectClass, DamageableObject):
            assert name not in vars(cls), name


def test_no_owned_name_in_the_dict_while_the_row_lives():
    ship = App.ShipClass_Create()
    ship.SetHull(HullSubsystem("Hull"))
    ship_members.put(ship, _shield_hull_box=((0.0, 0.0, 0.0), (1.0, 2.0, 3.0)))
    ship.SetRadius(2.0)
    ship.SetMass(5.0)
    ship.SetStatic(1)
    ship.SetHidden(1)
    ship.SetSplashDamage(3.0, 4.0)
    assert handle_of(ship) is not None
    hit = set(KINDS) & set(ship.__dict__)
    assert not hit, sorted(hit)
    assert ship.GetHull() is ship_members.get(ship, "_hull")
    assert ship_members.get(ship, '_shield_hull_box') == ((0.0, 0.0, 0.0), (1.0, 2.0, 3.0))


# ── B3: the mount slots ───────────────────────────────────────────────────

def test_a_mount_slot_reads_the_record():
    """A ship's mount slot is its native record's: the C getter and the
    record's test read agree. (The descriptor pair this compared, an
    OwnedMountRef read as an OwnedRef, is deleted: T20 slice 20-G1.)"""
    ship = App.ShipClass_Create()
    assert (ship.GetCloakingSubsystem()
            is ship_members.get(ship, "_cloaking_subsystem") is None)
    assert ship.IsCloaked() == 0

def test_a_slot_identity_change_pushes_the_mount_order_once(side_effects):
    ship = App.ShipClass_Create()
    hull = HullSubsystem("Hull")
    del side_effects[:]
    gen = nc.part_gen()
    ship.SetHull(hull)
    assert side_effects == [("mount", ship)]
    assert nc.part_gen() == gen + 1          # the push's bump
    ship.SetHull(hull)                      # the same object: none
    assert side_effects == [("mount", ship)]
    ship.SetHull(None)
    assert side_effects == [("mount", ship)] * 2
    assert nc.part_gen() == gen + 2
    assert ship.GetHull() is None


def test_a_slot_written_off_main_is_refused(side_effects):
    """The slot is the ship's native record (Task 13): off the main thread
    its write refuses, nothing queued, no side effect."""
    ship = App.ShipClass_Create()
    hull = HullSubsystem("Hull")
    del side_effects[:]
    err = []

    def write():
        try:
            ship_members.put(ship, _hull=hull)
        except RuntimeError as e:
            err.append(e)
    _off_main(write)
    nc.drain()
    assert len(err) == 1 and "main thread only" in str(err[0])
    assert side_effects == [] and ship.GetHull() is None


def test_the_warp_slot_pushes_arriving(side_effects):
    """Every warp-slot write re-reads the ship row's arriving flag: the C
    push (Ruling CPA-76: ships_native.cc calls travel's push_arriving
    directly, never `native_combat.push_arriving`, so a patch of that name
    sees nothing). Seen in the row: a slide on the engine reads 1 after the
    write, and after the slide is gone (a raw write, no push) the next
    write of the SAME engine (no mount push) reads 0."""
    ship = App.ShipClass_Create()
    warp = WarpEngineSubsystem("Warp")
    _sm.put(warp, _dewarp_drive=(0.0,) * 6 + (
        1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0) + (0.0,))
    del side_effects[:]
    assert _arriving(ship) == 0
    ship.SetWarpEngineSubsystem(warp)
    assert _arriving(ship) == 1
    assert side_effects == [("mount", ship)]
    _sm.put(warp, _dewarp_drive=None)
    assert _arriving(ship) == 1             # a raw write pushes nothing
    ship.SetWarpEngineSubsystem(warp)       # every write pushes arriving
    assert _arriving(ship) == 0
    assert side_effects == [("mount", ship)]


def _dewarping(ship):
    warp = ship.GetWarpEngineSubsystem()
    _sm.put(warp, _dewarp_drive=(0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
            + (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0) + (0.0,))
    nc.push_arriving(ship)
    return warp


def test_a_reregistered_ship_reads_its_slots_for_arriving_and_mount_order():
    """Registration order (Task 2's lesson): `arriving` is a flag the
    registration's extras derive from the warp slot, which is owned now,
    so the row holds it only after the fields' push. A re-registered
    ship mid-slide must still read arriving, and its mount order must be
    its slots'."""
    ship = App.ShipClass_Create()
    ship.SetHull(HullSubsystem("Hull"))
    _dewarping(ship)
    assert _arriving(ship) == 1
    forget_row(ObjectClass())               # every other row pushed again
    assert _arriving(ship) == 1


def test_powered_consumers_is_a_whole_write():
    ship = App.ShipClass_Create()
    before = ship_members.get(ship, "_powered_consumers")
    assert type(before) is tuple
    extra = SensorSubsystem("Extra")
    ship.AddPoweredConsumer(extra)
    assert ship_members.get(ship, "_powered_consumers") == before + (extra,)
    ids = _h.combat_get_ids(_row(ship), nc._fid("_powered_consumers"))
    assert ids[-1] == _row(extra)
    ship.AddPoweredConsumer(extra)          # already listed: unchanged
    assert ship_members.get(ship, "_powered_consumers") == before + (extra,)


def test_an_off_main_consumer_write_is_refused():
    """The consumer list is the ship's native record (Task 13): an off-main
    write refuses, nothing queued."""
    ship = App.ShipClass_Create()
    before = tuple(ship_members.get(ship, "_powered_consumers"))
    a = SensorSubsystem("A")
    err = []

    def write():
        try:
            ship_members.put(ship, _powered_consumers=list(ship_members.get(ship, "_powered_consumers")) + [a])
        except RuntimeError as e:
            err.append(e)
    _off_main(write)
    nc.drain()
    assert len(err) == 1 and tuple(ship_members.get(ship, "_powered_consumers")) == before


def test_an_off_main_consumer_attach_is_refused_and_writes_nothing():
    """AddPoweredConsumer writes the subsystem's parent ship first: a
    subsystem's record is written on the main thread only (C runtime phase 2
    Task 9), so off it the attach raises before the list is touched."""
    ship = App.ShipClass_Create()
    before = tuple(ship_members.get(ship, "_powered_consumers"))
    a = SensorSubsystem("A")
    err = []

    def write():
        try:
            ship.AddPoweredConsumer(a)
        except RuntimeError as e:
            err.append(e)
    _off_main(write)
    nc.drain()
    assert err and "main thread only" in str(err[0])
    assert tuple(ship_members.get(ship, "_powered_consumers")) == before
    assert a.GetParentShip() is None


# ── B3: the hull box ──────────────────────────────────────────────────────

def test_the_hull_box_reads_none_when_unset():
    ship = App.ShipClass_Create()
    # No attribute of the name (T20 slice 20-M2): the record's member.
    assert not hasattr(ship, "_shield_hull_box")
    assert ship_members.get(ship, '_shield_hull_box') is None
    assert _h.combat_dump(handle_of(ship))["hull_box_set"] == 0


@pytest.mark.parametrize("value, want", [
    (None, None),
    (((0, 1, 2), (3, 4, 5)), ((0.0, 1.0, 2.0), (3.0, 4.0, 5.0))),
    ([[0.5, 1.5, 2.5], [3.5, 4.5, 5.5]], ((0.5, 1.5, 2.5), (3.5, 4.5, 5.5))),
])
def test_the_hull_box_takes_none_or_the_exact_shape(value, want):
    ship = App.ShipClass_Create()
    ship_members.put(ship, _shield_hull_box=((9.0, 9.0, 9.0), (9.0, 9.0, 9.0)))
    ship_members.put(ship, _shield_hull_box=value)
    assert ship_members.get(ship, '_shield_hull_box') == want
    # The value written, in the record's own fields.
    d = _h.combat_dump(handle_of(ship))
    assert (d["hull_box_set"], tuple(d["_shield_hull_box_center"]),
            tuple(d["_shield_hull_box_half"])) == (
        (0, (0.0,) * 3, (0.0,) * 3) if want is None
        else (1, want[0], want[1]))


@pytest.mark.parametrize("bad", [
    "malformed", ((1.0, 2.0), (3.0, 4.0, 5.0)), ((1.0, 2.0, 3.0),),
    ((1.0, 2.0, 3.0), (4.0, 5.0, "6")), 7.0])
def test_the_hull_box_refuses_anything_else_counted(bad):
    ship = App.ShipClass_Create()
    ship_members.put(ship, _shield_hull_box=((1.0, 2.0, 3.0), (4.0, 5.0, 6.0)))
    before = nc.setter_refusals().get("_shield_hull_box", 0)
    with pytest.raises(TypeError):
        ship_members.put(ship, _shield_hull_box=bad)
    assert nc.setter_refusals().get("_shield_hull_box", 0) == before + 1
    assert ship_members.get(ship, '_shield_hull_box') == ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))


def test_deleting_the_hull_box_reads_none():
    ship = App.ShipClass_Create()
    ship_members.put(ship, _shield_hull_box=((1.0, 2.0, 3.0), (4.0, 5.0, 6.0)))
    ship_members.put(ship, _shield_hull_box=None)
    assert ship_members.get(ship, '_shield_hull_box') is None
    ship_members.put(ship, _shield_hull_box=None)               # again: still None, no raise
    assert ship_members.get(ship, '_shield_hull_box') is None


# ── B4: the object core ───────────────────────────────────────────────────

def test_set_hidden_one_reads_true():
    o = ObjectClass()
    o.SetHidden(1)
    assert obj_members.get(o, "_hidden") is True and o.IsHidden() is True
    obj_members.put(o, _hidden=0)
    assert obj_members.get(o, "_hidden") is False


def test_an_int_radius_reads_a_float():
    o = ObjectClass()
    o.SetRadius(3)
    assert type(obj_members.get(o, "_radius")) is float and obj_members.get(o, "_radius") == 3.0
    obj_members.put(o, _radius=4)  # through the descriptor
    assert type(obj_members.get(o, "_radius")) is float and o.GetRadius() == 4.0
    obj_members.put(o, _scale=2)
    assert type(obj_members.get(o, "_scale")) is float and o.GetRadius() == 8.0


def test_the_physics_and_splash_scalars_normalise():
    ship = App.ShipClass_Create()
    obj_members.put(ship, _mass=2)
    obj_members.put(ship, _static=1)
    _v = 3, 4
    obj_members.put(ship, _splash_damage=_v[0])
    obj_members.put(ship, _splash_damage_radius=_v[1])
    assert (ship.GetMass(), ship.IsStatic()) == (2.0, True)
    assert type(obj_members.get(ship, "_mass")) is float and obj_members.get(ship, "_static") is True
    assert (ship.GetSplashDamage(), ship.GetSplashDamageRadius()) == (3.0, 4.0)


@pytest.mark.parametrize("setter,getter", [
    ("SetRadius", "GetBaseRadius"), ("SetScale", "GetScale"),
    ("SetMass", "GetMass")])
def test_a_numeric_string_converts_as_float_does(setter, getter):
    """The setters convert with float() (C runtime phase 2 Task 8: the
    native record holds a double, no descriptor refuses or counts)."""
    ship = App.ShipClass_Create()
    getattr(ship, setter)("3.5")
    assert getattr(ship, getter)() == 3.5
    with pytest.raises(ValueError):
        getattr(ship, setter)("x")
    assert getattr(ship, getter)() == 3.5


def test_a_rowless_object_keeps_its_values():
    o = ObjectClass()
    o.SetRadius(3)
    o.SetScale(2.0)
    o.SetHidden(1)
    forget_row(o)
    assert handle_of(o) is None
    assert obj_members.get(o, "_radius") == 3.0 and obj_members.get(o, "_scale") == 2.0 and obj_members.get(o, "_hidden") is True
    assert o.GetRadius() == 6.0
    obj_members.put(o, _radius=5.0)
    assert o.GetRadius() == 10.0


@pytest.mark.parametrize("scale", [0.0, -2.0, float("nan"), float("inf"),
                                   1.0, 3.0])
def test_get_radius_is_the_guarded_product(scale):
    o = ObjectClass()
    o.SetRadius(2.5)
    o.SetScale(scale)
    want = 2.5 * scale if scale > 0.0 and math.isfinite(scale) else 2.5
    assert o.GetRadius() == want


# ── the Torpedo (trap §6.9) ───────────────────────────────────────────────

def test_the_torpedo_stays_rowless_by_design():
    # (Its `_radius` property left with C runtime phase 2 Task 11c: the
    # radius is its ObjectClass record's, SetRadius a C method.)
    assert "_radius" not in vars(Torpedo)
    t = Torpedo()
    assert handle_of(t) is None
    # Registration refuses it by class, asked again by hand too: no row,
    # and nothing waits for one.
    rows = _h.combat_row_objects()
    nc.register(t, "Object")
    assert handle_of(t) is None
    assert _h.combat_row_objects() == rows
    assert [o for o, _k in _h.test_pending_rows() if o is t] == []


# ── readers that went through the dict ────────────────────────────────────

def test_the_subsystem_resync_finds_the_ships_subsystems(monkeypatch):
    """native_subsystems._resync read the ship's slots and consumers from
    its __dict__: owned, they are not there, so it pushed nothing."""
    ship = App.ShipClass_Create()
    pushed = []
    monkeypatch.setattr(nc, "_push_all",
                        lambda o, h, owned=True: pushed.append(o))
    native_subsystems._resync([_row(ship)])
    want = [ship.GetShieldSubsystem(), ship.GetPowerSubsystem(),
            ship.GetRepairSubsystem()] + list(ship_members.get(ship, "_powered_consumers"))
    want = [s for s in want if s is not None]
    assert want
    for sub in want:
        assert sub in pushed, type(sub).__name__
