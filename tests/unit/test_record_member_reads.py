"""A native record's aggregate members, read on the PRODUCTION classes (C
runtime phase 2 Task 20 slice 20-G1; our design).

The descriptor machinery's own tests read each aggregate kind (a float list,
the shield ramp, a ref list, a ref, an id set and list, a colour, a point,
an aim offset, the ammo slot map, the nebula spheres, the hull box) on
test-only classes carrying a descriptor. Those classes go with the
machinery; what they showed about the engine's own members is pinned here,
per family, on the real classes:

- each kind's read shape and type, after a raw write;
- a returned value is FRESH: editing it in place writes nothing, and the
  next read is the record's;
- the five raw read bindings (`combat_get_floats`, `combat_get_ids`,
  `combat_ids_contains`, `combat_get_vec`, `combat_get_spheres`) are raw
  C-API functions, answer the row, and raise ValueError for a stale handle
  and for a field of another storage type;
- the part-slot walk (part_slots.h slot_subsystems) walks a subsystem's
  record `_children`.

Boots nothing."""
import pytest

import _dauntless_host as _h
from _dauntless_host import handle_of

import App
from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.nebula import MetaNebula
from engine.appc.subsystems import (SensorSubsystem, ShieldSubsystem,
                                    ShipSubsystem)
from engine.appc.weapon_subsystems import (PhaserBank, TorpedoAmmoType,
                                           TorpedoSystem, TorpedoTube)
from tests.helpers import obj_members as _om
from tests.helpers import ship_members as _shm
from tests.helpers import sub_members as _sm
from tests.helpers.rowless import forget_row


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _xyz(p):
    return (p.x, p.y, p.z)


# ── each kind's read, on the class that holds it ──────────────────────────

def test_a_float_list_reads_a_tuple_of_floats():
    sh = ShieldSubsystem("Shields")
    _sm.put(sh, _charge_per_second=[1, -0.0, 2.5, 0, 0, 0])
    got = _sm.get(sh, "_charge_per_second")
    assert type(got) is tuple
    assert [x.hex() for x in got] == [
        x.hex() for x in (1.0, -0.0, 2.5, 0.0, 0.0, 0.0)]
    assert all(type(x) is float for x in got)


def test_the_shield_ramp_reads_floats_and_nones():
    sh = ShieldSubsystem("Shields")
    assert _sm.get(sh, "_ramp_fraction") == (None,) * 6
    _sm.put(sh, _ramp_fraction=[0.5, None, 1, None, None, 0.0])
    got = _sm.get(sh, "_ramp_fraction")
    assert type(got) is tuple
    assert got == (0.5, None, 1.0, None, None, 0.0)
    assert [type(x) for x in got] == [float, type(None), float, type(None),
                                      type(None), float]


def test_a_ref_list_reads_a_tuple_of_the_same_objects():
    top, a, b = (ShipSubsystem(n) for n in ("Top", "A", "B"))
    _sm.put(top, _children=[a, b])
    got = _sm.get(top, "_children")
    assert type(got) is tuple and len(got) == 2
    assert got[0] is a and got[1] is b


def test_a_ref_reads_the_object_or_none():
    top, kid = ShipSubsystem("Top"), ShipSubsystem("Kid")
    assert _sm.get(kid, "_parent_subsystem") is None
    _sm.put(kid, _parent_subsystem=top)
    assert _sm.get(kid, "_parent_subsystem") is top
    _sm.put(kid, _parent_subsystem=None)
    assert _sm.get(kid, "_parent_subsystem") is None


def test_the_sensor_id_members_read_tuples_of_ints():
    se = SensorSubsystem("Sensors")
    _sm.put(se, _probe_ids=[4, 2, 4])
    got = _sm.get(se, "_probe_ids")
    assert got == (4, 2, 4) and type(got) is tuple
    assert all(type(x) is int for x in got)


def test_a_colour_reads_a_tuple_of_four_floats():
    bank = PhaserBank("Bank")
    _sm.put(bank, _outer_shell_color=(1, 0.5, 0.25, 1))
    got = _sm.get(bank, "_outer_shell_color")
    assert got == (1.0, 0.5, 0.25, 1.0) and type(got) is tuple
    assert all(type(x) is float for x in got)


def test_a_point_reads_a_tgpoint3():
    bank = PhaserBank("Bank")
    _sm.put(bank, _position=TGPoint3(1, 2, 3))
    got = _sm.get(bank, "_position")
    assert type(got) is TGPoint3 and _xyz(got) == (1.0, 2.0, 3.0)


def test_an_aim_offset_reads_none_or_a_point():
    ts = TorpedoSystem("Torpedoes")
    assert _sm.get(ts, "_held_offset") is None
    _sm.put(ts, _held_offset=TGPoint3(0.5, -1.0, 2.0))
    got = _sm.get(ts, "_held_offset")
    assert type(got) is TGPoint3 and _xyz(got) == (0.5, -1.0, 2.0)
    _sm.put(ts, _held_offset=None)
    assert _sm.get(ts, "_held_offset") is None


def test_the_ammo_slot_map_reads_a_dict_of_the_same_ammo():
    ts = TorpedoSystem("Torpedoes")
    a, b = TorpedoAmmoType("A"), TorpedoAmmoType("B")
    _sm.put(ts, _ammo_by_slot={0: a, 2: b})
    got = _sm.get(ts, "_ammo_by_slot")
    assert type(got) is dict and list(got) == [0, 2]
    assert got[0] is a and got[2] is b


def test_the_nebula_spheres_read_a_tuple_of_four_tuples():
    neb = MetaNebula()
    _om.put(neb, _spheres=[(1, 2, 3, 4), [5.0, 6.0, 7.0, 8.0]])
    got = _om.get(neb, "_spheres")
    assert got == ((1.0, 2.0, 3.0, 4.0), (5.0, 6.0, 7.0, 8.0))
    assert type(got) is tuple and all(type(s) is tuple for s in got)


def test_the_hull_box_reads_none_or_two_float_triples():
    ship = App.ShipClass_Create("Boxed")
    assert _shm.get(ship, "_shield_hull_box") is None
    _shm.put(ship, _shield_hull_box=((1, 2, 3), (4, 5, 6)))
    got = _shm.get(ship, "_shield_hull_box")
    assert got == ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))
    assert all(type(x) is float for part in got for x in part)


# ── a returned value is fresh: an in-place edit writes nothing ────────────

def test_an_edited_point_read_writes_nothing():
    bank = PhaserBank("Bank")
    _sm.put(bank, _position=TGPoint3(1, 2, 3))
    got = _sm.get(bank, "_position")
    got.x = 99.0
    again = _sm.get(bank, "_position")
    assert again is not got and _xyz(again) == (1.0, 2.0, 3.0)
    api = bank.GetPosition()
    api.y = 77.0
    assert _xyz(bank.GetPosition()) == (1.0, 2.0, 3.0)


def test_an_edited_offset_read_writes_nothing():
    ts = TorpedoSystem("Torpedoes")
    _sm.put(ts, _held_offset=TGPoint3(0.5, -1.0, 2.0))
    got = _sm.get(ts, "_held_offset")
    got.z = 9.0
    assert _xyz(_sm.get(ts, "_held_offset")) == (0.5, -1.0, 2.0)


def test_an_edited_slot_map_read_writes_nothing():
    ts = TorpedoSystem("Torpedoes")
    a = TorpedoAmmoType("A")
    _sm.put(ts, _ammo_by_slot={0: a})
    got = _sm.get(ts, "_ammo_by_slot")
    got[5] = a
    del got[0]
    again = _sm.get(ts, "_ammo_by_slot")
    assert list(again) == [0] and again[0] is a


def test_a_written_list_is_copied_not_kept():
    """The record holds the values, never the caller's list: editing the
    list after the write changes nothing."""
    sh = ShieldSubsystem("Shields")
    faces = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    _sm.put(sh, _charge_per_second=faces)
    faces[0] = 99.0
    assert _sm.get(sh, "_charge_per_second")[0] == 1.0
    top, a, b = (ShipSubsystem(n) for n in ("Top", "A", "B"))
    kids = [a]
    _sm.put(top, _children=kids)
    kids.append(b)
    assert _sm.get(top, "_children") == (a,)
    neb = MetaNebula()
    spheres = [[1.0, 2.0, 3.0, 4.0]]
    _om.put(neb, _spheres=spheres)
    spheres[0][0] = 99.0
    spheres.append([0.0, 0.0, 0.0, 1.0])
    assert _om.get(neb, "_spheres") == ((1.0, 2.0, 3.0, 4.0),)


# ── a parked record keeps its aggregates (the row forgotten) ──────────────

def test_a_row_less_record_reads_the_same_aggregates():
    sh = ShieldSubsystem("Shields")
    _sm.put(sh, _charge_per_second=[1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
            _ramp_fraction=[0.5, None, None, None, None, None])
    top, kid = ShipSubsystem("Top"), ShipSubsystem("Kid")
    _sm.put(top, _children=[kid])
    for o in (sh, top):
        forget_row(o)
        assert handle_of(o) is None
    assert _sm.get(sh, "_charge_per_second") == (1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
    assert _sm.get(sh, "_ramp_fraction") == (0.5,) + (None,) * 5
    assert _sm.get(top, "_children") == (kid,)


# ── the raw read bindings ─────────────────────────────────────────────────

_RAW = ("combat_get_floats", "combat_get_ids", "combat_ids_contains",
        "combat_get_vec", "combat_get_spheres")


def test_the_read_bindings_are_raw_c_api():
    """A pybind11 function carries its record capsule as `__self__`; a raw
    PyCFunction made with no self has None (combat_row_object's way)."""
    for name in _RAW:
        assert getattr(_h, name).__self__ is None, name


def _filled():
    sh = ShieldSubsystem("Shields")
    _sm.put(sh, _charge_per_second=[1.0, -0.0, 2.5, 0.0, 0.0, 0.0])
    bank = PhaserBank("Bank")
    _sm.put(bank, _outer_shell_color=(1.0, 0.5, 0.25, 1.0))
    se = SensorSubsystem("Sensors")
    _sm.put(se, _probe_ids=[5, 4])
    neb = MetaNebula()
    _om.put(neb, _spheres=[(0.0, 1.0, 2.0, 3.0), (4.0, 5.0, 6.0, 7.0)])
    return sh, bank, se, neb


def test_the_raw_bindings_answer_the_row():
    sh, bank, se, neb = _filled()
    assert _h.combat_get_floats(
        handle_of(sh), nc._fid("_charge_per_second")) == (
            1.0, -0.0, 2.5, 0.0, 0.0, 0.0)
    assert _h.combat_get_ids(handle_of(se), nc._fid("_probe_ids")) == (5, 4)
    assert _h.combat_get_vec(
        handle_of(bank), nc._fid("_outer_shell_color")) == (
            1.0, 0.5, 0.25, 1.0)
    assert _h.combat_get_spheres(handle_of(neb)) == (
        (0.0, 1.0, 2.0, 3.0), (4.0, 5.0, 6.0, 7.0))
    fid = nc._fid("_known_objects")
    assert _h.combat_ids_contains(handle_of(se), fid, 12345) is False


def test_a_raw_binding_refuses_a_field_of_another_storage_type():
    sh, bank, se, neb = _filled()
    h, hs = handle_of(sh), handle_of(se)
    for fn, args in ((_h.combat_get_floats, (hs, nc._fid("_probe_ids"))),
                     (_h.combat_get_ids, (h, nc._fid("_charge_per_second"))),
                     (_h.combat_get_vec, (h, nc._fid("_charge_per_second")))):
        with pytest.raises(ValueError):
            fn(*args)
    with pytest.raises(ValueError):
        _h.combat_get_spheres(h)    # not an Object row
    with pytest.raises(TypeError):
        _h.combat_get_ids("not a handle", 1)


def test_a_raw_binding_raises_value_error_for_a_stale_handle():
    sh, bank, se, neb = _filled()
    stale = {}
    for name, o in (("sh", sh), ("bank", bank), ("se", se), ("neb", neb)):
        stale[name] = handle_of(o)
        forget_row(o)
    with pytest.raises(ValueError):
        _h.combat_get_floats(stale["sh"], nc._fid("_charge_per_second"))
    with pytest.raises(ValueError):
        _h.combat_get_ids(stale["se"], nc._fid("_probe_ids"))
    with pytest.raises(ValueError):
        _h.combat_ids_contains(stale["se"], nc._fid("_known_objects"), 1)
    with pytest.raises(ValueError):
        _h.combat_get_vec(stale["bank"], nc._fid("_outer_shell_color"))
    with pytest.raises(ValueError):
        _h.combat_get_spheres(stale["neb"])


# ── the part-slot walk reads the record's children ────────────────────────

def test_slot_subsystems_walks_the_record_children():
    """The part-slot walk (part_slots.h) walks each subsystem's `_children`, the record's
    (no instance attribute holds them)."""
    top, kid = ShipSubsystem("Top"), ShipSubsystem("Kid")
    _sm.put(kid, _children=[])
    _sm.put(top, _children=[kid])
    assert "_children" not in top.__dict__

    class _Ship:
        def GetSubsystems(self):
            return [top]
    assert _h.test_slot_subsystems(_Ship()) == [top, kid]
