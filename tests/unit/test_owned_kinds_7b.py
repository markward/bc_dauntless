"""The owned kinds Stage 7b converts its config fields to (native App layer
Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§4, §5; our design), each on a test-only registered class holding existing
field ids. No engine field is converted here (Tasks 2-5 do that).

Per kind: a refused value raises TypeError, counts once in
`setter_refusals()` and writes nothing; the read shape; forget_rows' hand
back and a re-registration round trip; an off-main write queued with its
value and side effect; the class default's class read, instance write and
`del`; `contains` and `_lookup`; and the invariant that no owned field's
own name is a key of the object's `__dict__` while its row lives (OwnedRef
-2 and the side lists included). Also: OwnedRef's `lazy=`, the `_children`
generation hook and the three read bindings (`_row_state` left with the
AI descriptors, C runtime phase 2 Task 17: a node pickles its members). Boots nothing."""
from tests.helpers import sub_members as _sm
from _dauntless_host import NativeBase, handle_of  # noqa: E402 (the native base's handle)
from tests.helpers.art_ship import RowlessObject  # noqa: E402
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import ai
from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.subsystems import ShipSubsystem
from tests.helpers.rowless import forget_row
from tests.helpers import obj_members  # noqa: E402


class _Ship(RowlessObject):
    """A test-only Object referent: a REAL ObjectClass the test registers
    itself (tests/helpers/art_ship.py RowlessObject: an Object row's
    registration asks the object's native record for its leaf)."""


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _Ammo(NativeBase):
    """A test-only Ammo row (no script: its launch reads unresolved)."""


class _Sub(ShipSubsystem):
    colour = nc.OwnedVecTuple(4, key="_inner_core_color")
    known = nc.OwnedIds(set, key="_known_objects")
    probes = nc.OwnedIds(list, key="_probe_ids")
    MODE = nc.OwnedClassDefault(int, 2, key="POWER_MODE")
    # A float class default on a field every subsystem row has: the stand-in
    # is a sensors row (known, probes), and a row is one kind (C runtime
    # phase 2 Task 9 fix round 1), so the cloak's reserve drain is not it.
    DRAIN = nc.OwnedClassDefault(float, 0.5, key="_repair_complexity")
    kids = nc.OwnedRefList("Subsystem", key="_children")
    prop = nc.OwnedRef("Property", key="_property")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


class _SubTorps(ShipSubsystem):
    """The slot map is a torpedo system's (C runtime phase 2 Task 11), and a
    row is one kind: its own stand-in, not the sensors one."""
    ammo = nc.OwnedSlotMap(key="_ammo_by_slot")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


class _SubRef(ShipSubsystem):
    """An OwnedRef over a field still held by one (the warp engine's
    `_placement`): a weapon's `_target` is a C member since C runtime phase
    2 Task 11, its referent kept in the C keep `_target_keep`, not in a
    descriptor's."""
    t = nc.OwnedRef("Object", key="_placement")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


class _SubLow(_Sub):
    MODE = nc.OwnedClassDefault(int, 7, key="POWER_MODE")


class _Obj(RowlessObject):
    box = nc.OwnedHullBox()
    spheres = nc.OwnedSpheres()
    fbm = nc.OwnedVecTuple(3, key="_fbm")
    seed = nc.OwnedVecTuple(3, key="_seed", optional=True)
    sensors = nc.OwnedMountRef(key="_sensor_subsystem")
    hull = nc.OwnedMountRef(key="_hull", arriving=True)


_MAIN = threading.main_thread().ident


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.fixture
def side_effects(monkeypatch):
    calls = []
    monkeypatch.setattr(nc, "push_mount_order",
                        lambda ship: calls.append(("mount", ship)))
    monkeypatch.setattr(nc, "push_arriving",
                        lambda ship: calls.append(("arriving", ship)))
    return calls


def _row(o):
    return handle_of(o)


def _sub(cls=_Sub):
    o = cls()
    nc.register(o, "Subsystem")
    return o


def _obj():
    o = _Obj()
    nc.register(o, "Object")
    return o


def _ship():
    s = _Ship()
    nc.register(s, "Object")
    return s


def _ammo_row():
    a = _Ammo()
    nc.register(a, "Ammo")
    return a


def _owned_names(o):
    return {n for n, _f in nc._owned_fields_of(type(o))}


def _no_owned_name_in_dict(o):
    assert handle_of(o) is not None
    assert not (_owned_names(o) & set(o.__dict__)), sorted(
        _owned_names(o) & set(o.__dict__))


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


def _refused(o, name, bad):
    """Writing `bad` raises TypeError, counts once and changes nothing."""
    before = nc.setter_refusals().get(name, 0)
    try:
        was = ("ok", getattr(o, name))
    except AttributeError:
        was = ("absent",)
    with pytest.raises(TypeError):
        setattr(o, name, bad)
    assert nc.setter_refusals().get(name, 0) == before + 1, name
    try:
        now = ("ok", getattr(o, name))
    except AttributeError:
        now = ("absent",)
    assert now == was, (name, bad, was, now)


# ── The refusal counter (spec §5.2) ───────────────────────────────────────

def test_setter_refusals_counts_by_field_and_reset_clears():
    o = _sub()
    assert nc.setter_refusals() == {}
    _refused(o, "MODE", "x")
    _refused(o, "MODE", 1.5)
    assert nc.setter_refusals() == {"MODE": 2}
    copy = nc.setter_refusals()
    copy["MODE"] = 99
    assert nc.setter_refusals() == {"MODE": 2}      # a fresh dict
    nc.reset()
    assert nc.setter_refusals() == {}


def test_existing_validating_kinds_count_their_refusals():
    """The kinds before 7b raise through `_cannot_hold` too."""

    class Old(ShipSubsystem):
        s = nc.OwnedScalar(float, key="_max_damage")
        p = nc.OwnedPoint(key="_target_offset")
        tup = nc.OwnedOptTuple(2, key="_max_shields")

        def __init__(self) -> None:
            pass
    o = Old()
    nc.register(o, "Subsystem")
    o.s = 1.0
    o.p = TGPoint3(1.0, 2.0, 3.0)
    for name, bad in (("s", "1.0"), ("p", (1.0, 2.0, 3.0)), ("p", None),
                      ("tup", (1.0,))):
        _refused(o, name, bad)
    assert nc.setter_refusals() == {"s": 1, "p": 2, "tup": 1}


def test_memo_and_root_list_refusals_are_counted():
    """Review M1: the AI memo and root-list writes raise through
    `_cannot_hold`'s rule too. They are C members since C runtime phase 2
    Task 17 (no attribute: written through tests/helpers/ai_fields), and
    their refusal is counted the same way and writes nothing."""
    from engine.appc.ai import ConditionalAI, PlainAI
    from tests.helpers import ai_fields
    root, cond = PlainAI(), ConditionalAI()
    for o, name, bad in ((root, "_active_nodes", [_Plain()]),   # no record
                         (cond, "_evalfn_cache", "not a 3-tuple")):
        before = nc.setter_refusals().get(name, 0)
        with pytest.raises(AttributeError):
            ai_fields.get(o, name)              # unset
        with pytest.raises(TypeError):
            ai_fields.put(o, name, bad)
        assert nc.setter_refusals().get(name, 0) == before + 1, name
        with pytest.raises(AttributeError):
            ai_fields.get(o, name)              # still unset
    assert nc.setter_refusals() == {"_active_nodes": 1, "_evalfn_cache": 1}


class _Mirrored(ShipSubsystem):
    m = nc.NativeField(float, key="_length")

    def __init__(self) -> None:
        pass


@pytest.mark.parametrize("name, bad", [
    ("m", "not a number")])     # NativeRefList's ("rl", 5): deleted in 7c
def test_a_push_of_an_unchecked_value_raises_but_is_no_setter_refusal(
        name, bad):
    """Review M1: a registration's push of a value that reached the dict
    without its setter raises the same TypeError, but no setter refused
    it, so setter_refusals() stays empty."""
    o = _Mirrored()
    o.__dict__[name] = bad
    with pytest.raises(TypeError, match="cannot hold"):
        nc.register(o, "Subsystem")
    assert nc.setter_refusals() == {}
    # The setter's refusal of the same value IS counted.
    r = _Mirrored()
    with pytest.raises(TypeError):
        setattr(r, name, bad)
    assert nc.setter_refusals() == {name: 1}


# ── OwnedVecTuple ─────────────────────────────────────────────────────────

def test_vec_tuple_reads_a_float_tuple():
    o = _sub()
    with pytest.raises(AttributeError):
        o.colour                            # non-optional, never set
    o.colour = (1, 0.5, 0.25, 1)
    assert o.colour == (1.0, 0.5, 0.25, 1.0)
    assert type(o.colour) is tuple and all(type(c) is float for c in o.colour)
    assert _h.combat_get_vec(_row(o), nc._fid("_inner_core_color")) \
        == (1.0, 0.5, 0.25, 1.0)
    o.colour = [0.0, 0.0, 0.0, 0.0]
    assert o.colour == (0.0, 0.0, 0.0, 0.0)
    _no_owned_name_in_dict(o)


def test_vec_tuple_refusals():
    o = _sub()
    o.colour = (1.0, 1.0, 1.0, 1.0)
    for bad in ((1.0, 1.0, 1.0), [], None, "abcd", (1.0, "1", 1.0, 1.0),
                (1.0, 1.0, 1.0, 1.0, 1.0), 5):
        _refused(o, "colour", bad)


def test_vec3_optional_and_not():
    o = _obj()
    assert o.seed is None
    with pytest.raises(AttributeError):
        o.fbm
    o.fbm = (1, 2, 3)
    o.seed = (0.5, 0.25, 0.125)
    assert o.fbm == (1.0, 2.0, 3.0)
    assert o.seed == (0.5, 0.25, 0.125)
    o.seed = None
    assert o.seed is None
    _refused(o, "fbm", None)
    _refused(o, "seed", (1.0, 2.0))
    r = _Obj()                              # row-less
    assert r.seed is None
    r.fbm = (1, 2, 3)
    assert r.fbm == (1.0, 2.0, 3.0)


def test_vec_tuple_hand_back_round_trip():
    o, other = _sub(), _sub()
    o.colour = (0.1, 0.2, 0.3, 0.4)
    forget_row(o)
    assert handle_of(o) is None
    assert o.__dict__["colour"] == (0.1, 0.2, 0.3, 0.4)  # owned-guard: test
    nc.register(o, "Subsystem")
    assert o.colour == (0.1, 0.2, 0.3, 0.4)
    _no_owned_name_in_dict(o)
    assert other.MODE == 2


# ── OwnedIds ──────────────────────────────────────────────────────────────

def test_ids_read_shapes_and_contains():
    o = _sub()
    o.known = {5, 3, 9}
    o.probes = [4, 2, 4]
    assert o.known == frozenset({3, 5, 9}) and type(o.known) is frozenset
    assert o.probes == (4, 2, 4) and type(o.probes) is tuple
    fid = nc._fid("_known_objects")
    assert _h.combat_ids_contains(_row(o), fid, 5) is True
    assert _h.combat_ids_contains(_row(o), fid, 6) is False
    f = _Sub.__dict__["known"]
    assert f.contains(o, 9) and not f.contains(o, 10)
    assert f.contains(o, 9.0)               # `in`'s answer, as the set's
    assert not f.contains(o, None)
    _no_owned_name_in_dict(o)
    r = _Sub()                              # row-less
    r.known = [1, 2]
    assert r.known == frozenset({1, 2})
    assert f.contains(r, 2) and not f.contains(r, 3)


def test_ids_refusals():
    o = _sub()
    o.known = {1}
    for bad in (None, 5, ["a"], [1.5], [2 ** 70], ("1",)):
        _refused(o, "known", bad)
    assert o.known == frozenset({1})


def test_ids_hand_back_round_trip():
    o = _sub()
    o.known = {7, 8}
    o.probes = [1, 3]
    forget_row(o)
    assert o.known == frozenset({7, 8}) and o.probes == (1, 3)
    nc.register(o, "Subsystem")
    assert o.known == frozenset({7, 8}) and o.probes == (1, 3)
    _no_owned_name_in_dict(o)


def test_ids_off_main_write_is_queued_with_its_value():
    o = _sub()
    o.known = {1}

    def write():
        o.known = {2, 3}
    _off_main(write)
    assert o.known == frozenset({1})        # nothing written off main
    nc.drain()
    assert o.known == frozenset({2, 3})


# ── OwnedClassDefault ─────────────────────────────────────────────────────

def test_class_default_class_read_instance_write_and_del():
    assert _Sub.MODE == 2 and _SubLow.MODE == 7 and _Sub.DRAIN == 0.5
    o, low = _sub(), _sub(_SubLow)
    fid = nc._fid("POWER_MODE")
    code = nc._push_code("PUSH_INT")
    # Registration pushed the class's default.
    assert _h.combat_get_scalar(_row(o), fid, code) == 2
    assert _h.combat_get_scalar(_row(low), fid, code) == 7
    assert o.MODE == 2 and low.MODE == 7
    o.MODE = 4
    assert o.MODE == 4 and _Sub.MODE == 2
    assert _h.combat_get_scalar(_row(o), fid, code) == 4
    del o.MODE
    assert o.MODE == 2
    assert _h.combat_get_scalar(_row(o), fid, code) == 2
    o.DRAIN = 1.25
    assert o.DRAIN == 1.25
    _no_owned_name_in_dict(o)


def test_class_default_rowless_and_round_trip():
    r = _Sub()
    assert r.MODE == 2
    r.MODE = 3
    assert r.MODE == 3
    del r.MODE
    assert r.MODE == 2
    with pytest.raises(AttributeError):
        del r.MODE
    o = _sub()
    o.MODE = 5
    forget_row(o)
    assert o.MODE == 5
    nc.register(o, "Subsystem")
    assert o.MODE == 5
    _no_owned_name_in_dict(o)


def test_class_default_refusal_and_off_main_del():
    o = _sub()
    _refused(o, "MODE", "2")
    o.MODE = 6

    def remove():
        del o.MODE
    _off_main(remove)
    assert o.MODE == 6
    nc.drain()
    assert o.MODE == 2


# ── OwnedSlotMap ──────────────────────────────────────────────────────────

def test_slot_map_reads_a_fresh_dict_and_lookup():
    o = _sub(_SubTorps)
    a, b, plain = _ammo_row(), _ammo_row(), _Plain()
    o.ammo = {0: a, 1: None, 2: plain, 3: b}
    got = o.ammo
    assert got == {0: a, 1: None, 2: plain, 3: b}
    assert got is not o.ammo                # a fresh copy per read
    assert list(got) == [0, 1, 2, 3]        # dict order kept
    ids = _h.combat_get_ids(_row(o), nc._fid("_ammo_by_slot"))
    assert ids == (0, _row(a), 1, -1, 2, -2, 3, _row(b))
    f = _SubTorps.__dict__["ammo"]
    assert f._lookup(o, 0) is a and f._lookup(o, 2) is plain
    assert f._lookup(o, 1) is None and f._lookup(o, 9) is None
    got[5] = a                              # editing the copy changes nothing
    assert 5 not in o.ammo
    _no_owned_name_in_dict(o)
    r = _SubTorps()
    r.ammo = {1: a}
    assert r.ammo == {1: a} and f._lookup(r, 1) is a and f._lookup(r, 0) is None


def test_slot_map_refusals_and_round_trip():
    o = _sub(_SubTorps)
    a = _ammo_row()
    o.ammo = {0: a}
    for bad in (None, [a], {"0": a}, {2 ** 70: a}, {1.0: a}):
        _refused(o, "ammo", bad)
    plain = _Plain()
    o.ammo = {0: a, 4: plain}
    forget_row(o)
    assert o.ammo == {0: a, 4: plain}
    nc.register(o, "Subsystem")
    assert o.ammo == {0: a, 4: plain}
    _no_owned_name_in_dict(o)


# ── OwnedHullBox ──────────────────────────────────────────────────────────

def test_hull_box_reads_none_or_the_float_shape():
    o = _obj()
    assert o.box is None
    assert hasattr(o, "box")
    o.box = ((1, 2, 3), [0.5, 0.5, 0.5])
    assert o.box == ((1.0, 2.0, 3.0), (0.5, 0.5, 0.5))
    assert all(type(x) is float for v in o.box for x in v)
    row = _h.combat_dump(_row(o))
    assert row["hull_box_set"] == 1
    del o.box
    assert o.box is None
    assert _h.combat_dump(_row(o))["hull_box_set"] == 0
    o.box = ((1, 2, 3), (4, 5, 6))
    o.box = None
    assert o.box is None
    _no_owned_name_in_dict(o)
    r = _Obj()
    assert r.box is None
    r.box = ((1, 1, 1), (2, 2, 2))
    assert r.box == ((1.0, 1.0, 1.0), (2.0, 2.0, 2.0))


def test_hull_box_refusals_and_round_trip():
    o = _obj()
    o.box = ((1, 2, 3), (4, 5, 6))
    for bad in ((1, 2, 3), ((1, 2), (3, 4)), ((1, 2, 3), (4, 5, "6")),
                ((1, 2, 3), (4, 5, 6), (7, 8, 9)), "box", 0):
        _refused(o, "box", bad)
    forget_row(o)
    assert o.box == ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))
    nc.register(o, "Object")
    assert o.box == ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))
    _no_owned_name_in_dict(o)


# ── OwnedSpheres ──────────────────────────────────────────────────────────

def test_spheres_read_a_tuple_of_4_tuples():
    o = _obj()
    o.spheres = []
    assert o.spheres == ()
    o.spheres = [(1, 2, 3, 4), [5.0, 6.0, 7.0, 8.0]]
    assert o.spheres == ((1.0, 2.0, 3.0, 4.0), (5.0, 6.0, 7.0, 8.0))
    assert _h.combat_get_spheres(_row(o)) == o.spheres
    for bad in (None, [(1, 2, 3)], [(1, 2, 3, "4")], 5):
        _refused(o, "spheres", bad)
    forget_row(o)
    assert o.spheres == ((1.0, 2.0, 3.0, 4.0), (5.0, 6.0, 7.0, 8.0))
    nc.register(o, "Object")
    assert len(o.spheres) == 2
    _no_owned_name_in_dict(o)


# ── OwnedMountRef ─────────────────────────────────────────────────────────

def test_mount_ref_pushes_the_mount_order_on_an_identity_change(
        side_effects):
    o = _obj()
    a, b = _sub(), _sub()
    o.sensors = a
    assert side_effects == [("mount", o)]
    o.sensors = a                           # the same object: none
    assert side_effects == [("mount", o)]
    o.sensors = b
    o.sensors = None
    assert side_effects == [("mount", o)] * 3
    assert o.sensors is None
    plain = _Plain()
    o.sensors = plain                       # -2: kept, read back as itself
    assert o.sensors is plain
    o.sensors = plain
    assert len(side_effects) == 4
    _no_owned_name_in_dict(o)


def test_warp_slot_pushes_arriving_on_every_write(side_effects):
    o, a = _obj(), _sub()
    o.hull = a
    o.hull = a
    assert side_effects == [("mount", o), ("arriving", o), ("arriving", o)]


def test_mount_ref_off_main_carries_its_side_effects(side_effects):
    o, a = _obj(), _sub()

    def write():
        o.hull = a
    _off_main(write)
    assert side_effects == [] and o.hull is None
    nc.drain()
    assert o.hull is a
    assert side_effects == [("mount", o), ("arriving", o)]


def test_mount_ref_registration_pushes_no_side_effect(side_effects):
    a = _sub()
    o = _Obj()
    o.sensors = a                           # row-less: a plain store
    nc.register(o, "Object")
    assert o.sensors is a
    assert side_effects == []
    _no_owned_name_in_dict(o)


def test_mount_ref_hand_back_round_trip(side_effects):
    o, a = _obj(), _sub()
    o.sensors = a
    forget_row(o)
    assert o.sensors is a and "sensors_keep" not in o.__dict__
    nc.register(o, "Object")
    assert o.sensors is a
    _no_owned_name_in_dict(o)


# ── Off-main writes of the value kinds: queued with their value ───────────

@pytest.mark.parametrize("name, value, want", [
    ("fbm", (1, 2, 3), (1.0, 2.0, 3.0)),
    ("box", ((1, 2, 3), (4, 5, 6)), ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))),
    ("spheres", [(1, 2, 3, 4)], ((1.0, 2.0, 3.0, 4.0),)),
])
def test_value_kinds_off_main_are_queued(name, value, want):
    o = _obj()
    before = getattr(o, name, "absent")

    def write():
        setattr(o, name, value)
    _off_main(write)
    assert getattr(o, name, "absent") == before
    nc.drain()
    assert getattr(o, name) == want


def test_slot_map_off_main_is_queued():
    o, a = _sub(_SubTorps), _ammo_row()

    def write():
        o.ammo = {3: a}
    _off_main(write)
    assert o.ammo == {}
    nc.drain()
    assert o.ammo == {3: a}


# ── OwnedRef: the -2 keep and lazy= ───────────────────────────────────────

def test_owned_ref_keeps_an_unnameable_referent_in_the_keep():
    o, plain = _sub(_SubRef), _Plain()
    o.t = plain
    assert o.t is plain
    assert o.__dict__["t_keep"] is plain
    _no_owned_name_in_dict(o)
    s = _ship()
    o.t = s
    assert o.t is s and o.__dict__["t_keep"] is s
    o.t = plain
    forget_row(o)                           # the keep is handed back
    assert o.t is plain and "t_keep" not in o.__dict__
    nc.register(o, "Subsystem")
    assert o.t is plain
    assert _h.combat_get_ref(_row(o), nc._fid("_placement")) == -2
    _no_owned_name_in_dict(o)


def test_owned_ref_names_a_property_referent_by_its_record():
    """A template is a native object with its record from construction (C
    runtime phase 2 Task 7): no lazy registration at the holder's push."""
    from engine.appc.properties import TGModelProperty
    o = _sub()
    prop = TGModelProperty("a template: its record from construction")
    assert handle_of(prop) is not None
    o.prop = prop
    assert handle_of(prop) is not None
    assert _h.combat_get_ref(_row(o), nc._fid("_property")) \
        == handle_of(prop)
    assert o.prop is prop


# ── part_key=: a write bumps the part-map generation (spec §6.2) ─────────

class _SubPart(ShipSubsystem):
    pos = nc.OwnedPoint(key="_position", part_key=True)
    pprop = nc.OwnedRef("Property", key="_property", part_key=True)
    plain_pos = nc.OwnedPoint(key="_direction")
    plain_ref = nc.OwnedRef("Object", key="_target")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


def _part_value(name):
    from engine.appc.properties import TGModelProperty
    if name in ("pos", "plain_pos"):
        return TGPoint3(1.0, 2.0, 3.0)
    return TGModelProperty("a template") if name == "pprop" else _ship()


@pytest.mark.parametrize("name", ["pos", "pprop"])
def test_a_part_key_write_bumps_the_part_generation(name):
    o = _sub(_SubPart)
    value = _part_value(name)
    g = nc.part_gen()
    setattr(o, name, value)
    assert nc.part_gen() == g + 1
    assert getattr(o, name) == value if name == "pos" else \
        getattr(o, name) is value
    setattr(o, name, value)                 # the same value: bumps again
    assert nc.part_gen() == g + 2
    _no_owned_name_in_dict(o)


@pytest.mark.parametrize("name", ["pos", "pprop"])
def test_a_part_key_write_off_main_bumps_at_the_drain(name):
    """The bump is in the queued item, after the row holds the value: a
    slot resolved between the write and the drain reads the old value at
    the old generation, never the old value at a new one."""
    o = _sub(_SubPart)
    value = _part_value(name)
    g = nc.part_gen()

    def write():
        setattr(o, name, value)
    _off_main(write)
    assert nc.part_gen() == g
    nc.drain()
    assert nc.part_gen() == g + 1
    assert getattr(o, name) == value if name == "pos" else \
        getattr(o, name) is value


@pytest.mark.parametrize("name", ["pos", "pprop"])
def test_a_part_key_write_rowless_bumps_at_once_and_registration_none(name):
    o = _SubPart()
    value = _part_value(name)
    g = nc.part_gen()

    def write():
        setattr(o, name, value)
    _off_main(write)                        # row-less: a plain store
    assert nc.part_gen() == g + 1
    nc.drain()
    assert nc.part_gen() == g + 1
    nc.register(o, "Subsystem")             # registration's push: none
    assert nc.part_gen() == g + 1
    _no_owned_name_in_dict(o)


def test_a_refused_part_key_write_bumps_nothing():
    o = _sub(_SubPart)
    g = nc.part_gen()
    _refused(o, "pos", (1.0, 2.0, 3.0))     # not a TGPoint3
    assert nc.part_gen() == g


@pytest.mark.parametrize("name", ["plain_pos", "plain_ref"])
def test_no_part_key_no_bump(name):
    o = _sub(_SubPart)
    g = nc.part_gen()
    setattr(o, name, _part_value(name))
    assert nc.part_gen() == g


def test_part_key_kinds_keep_the_c_read():
    for name, kind in (("pos", nc._C_POINT), ("pprop", nc._C_REF)):
        d = _SubPart.__dict__[name]
        assert _h._descr_get_is_c(type(d)), name
        assert d._c_shape()[0] == kind, name


# ── native_combat's own readers of a 7b name read the descriptor ─────────

class _SubKids(ShipSubsystem):
    _children = nc.OwnedRefList("Subsystem")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


def test_slot_subsystems_reads_owned_children():
    """`_slot_subsystems` walks each subsystem's `_children`: an owned list
    is not in the instance dict while the row lives (the guard does not
    scan native_combat.py, its authority)."""
    top, kid = _sub(_SubKids), _sub(_SubKids)
    _sm.put(kid, _children=[])
    _sm.put(top, _children=[kid])

    class _Ship:
        def GetSubsystems(self):
            return [top]
    assert nc._slot_subsystems(_Ship()) == [top, kid]


# ── OwnedRefList: the _children generation ────────────────────────────────

def test_children_writes_bump_the_children_generation():
    o, a, b = _sub(), _sub(), _sub()
    g = nc._children_gen
    o.kids = [a]
    assert nc._children_gen == g + 1
    assert o.kids == (a,)

    def write():
        o.kids = [a, b]
    _off_main(write)
    assert nc._children_gen == g + 1 and o.kids == (a,)
    nc.drain()
    assert nc._children_gen == g + 2 and o.kids == (a, b)


# ── The read bindings ─────────────────────────────────────────────────────

def test_read_bindings_raise_value_error_for_a_stale_handle():
    o = _sub()
    o.known = {1}
    h = _row(o)
    _h.combat_unregister(h)
    with pytest.raises(ValueError):
        _h.combat_get_vec(h, nc._fid("_inner_core_color"))
    with pytest.raises(ValueError):
        _h.combat_ids_contains(h, nc._fid("_known_objects"), 1)
    with pytest.raises(ValueError):
        _h.combat_get_spheres(h)


# ── Read-your-writes off the main thread (spec §5.4, controller L1) ──────
# An off-main read of an owned field sees that object's latest QUEUED write
# of that field, composed over the row (whole writes, set_at, del), so a
# whole write built from a read never loses an earlier queued one. The
# main thread reads the row, as before, until the drain.

class _SubRyw(ShipSubsystem):
    timers = nc.OwnedFloatList(key="_reload_timers", resizable=True)
    MODE = nc.OwnedClassDefault(int, 2, key="POWER_MODE")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


def _on_thread(fn):
    out = []

    def run():
        try:
            out.append(("ok", fn()))
        except BaseException as e:  # noqa: BLE001 - reported to the caller
            out.append(("err", e))
    th = threading.Thread(target=run)
    th.start()
    th.join()
    kind, v = out[0]
    if kind == "err":
        raise v
    return v


# The vehicles are owned descriptors on test stand-ins: for a scalar, a
# Subsystem-row stand-in's over the energy weapon's charge fields (C runtime
# phase 2 Task 11c: the weapon's own kept SetupProperties descriptors, the
# last scalar vehicles, are its native record's now), and, for a reference,
# a point and a reference list, an Object-row stand-in's (C runtime phase 2
# Task 9: a subsystem's own -- `_radius`, `_parent_ship`, `_direction`,
# `_children` -- are its native record's; Task 11: so are a weapon's
# `_held_target`, `_target_offset`, `_target_list`. An off-main write to a
# record is refused, so those are no vehicles for a queued write).

class _EnergyRyw(ShipSubsystem):
    charge = nc.OwnedScalar(float, key="_charge_level")
    maxc = nc.OwnedScalar(float, key="_max_charge")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


def _bank():
    return _sub(_EnergyRyw)


class _ObjRyw(RowlessObject):
    tsub = nc.OwnedRef("Subsystem", key="_target_subsystem")
    off = nc.OwnedOffset(key="_manual_target_offset")
    cons = nc.OwnedRefList("Subsystem", key="_powered_consumers")


def _ryw():
    o = _ObjRyw()
    nc.register(o, "Object")
    return o


def test_an_off_main_scalar_read_sees_its_queued_write():
    o = _bank()
    o.charge = 1.5

    def write_then_read():
        o.charge = 2.5
        return o.charge
    assert _on_thread(write_then_read) == 2.5
    assert o.charge == 1.5                 # the main thread: the row
    assert _on_thread(lambda: o.charge) == 2.5
    nc.drain()
    assert o.charge == 2.5
    assert _on_thread(lambda: o.charge) == 2.5


def test_an_off_main_ref_read_sees_its_queued_write():
    o = _ryw()
    sub = _sub()

    def write_then_read():
        o.tsub = sub
        return o.tsub
    assert _on_thread(write_then_read) is sub
    assert o.tsub is None
    nc.drain()
    assert o.tsub is sub


def test_an_off_main_point_read_sees_its_queued_write():
    o = _ryw()

    def write_then_read():
        o.off = TGPoint3(0.0, 0.0, 1.0)
        d = o.off
        return (d.x, d.y, d.z)
    assert _on_thread(write_then_read) == (0.0, 0.0, 1.0)
    assert o.off is None
    nc.drain()
    assert o.off.z == 1.0


def test_off_main_set_at_and_del_compose_over_the_row():
    o = _sub(_SubRyw)
    o.timers = [1.0, 2.0, 3.0]
    o.MODE = 5

    def edits():
        nc.OwnedFloatList.set_at(type(o).__dict__["timers"], o, 1, 20.0)
        first = tuple(o.timers)
        o.timers = list(o.timers) + [4.0]   # a whole write built from it
        del o.MODE
        return first, tuple(o.timers), o.MODE
    first, after, mode = _on_thread(edits)
    assert first == (1.0, 20.0, 3.0)
    assert tuple(after) == (1.0, 20.0, 3.0, 4.0)
    assert mode == 2                         # the class default again
    assert tuple(o.timers) == (1.0, 2.0, 3.0) and o.MODE == 5
    nc.drain()
    assert tuple(o.timers) == (1.0, 20.0, 3.0, 4.0) and o.MODE == 2


def test_an_off_main_read_with_nothing_queued_for_it_reads_the_row():
    a, b = _bank(), _bank()
    a.charge, b.charge = 1.0, 2.0
    _on_thread(lambda: setattr(a, "charge", 9.0))
    assert _on_thread(lambda: b.charge) == 2.0     # another object
    assert _on_thread(lambda: a.maxc) == 0.0       # another field
    nc.drain()


def test_the_pending_flag_follows_the_queue():
    """The C get and the Python bodies test one flag before anything else:
    clear (every main-thread read's state but between an off-main owned
    write and the drain), the read is exactly the old one."""
    o = _bank()
    nc.drain()
    assert not nc._owned_pending and not _h.owned_pending()
    _on_thread(lambda: setattr(o, "charge", 3.0))
    assert nc._owned_pending and _h.owned_pending()
    nc.drain()
    assert not nc._owned_pending and not _h.owned_pending()


# ── Read-your-writes across a drain (the Task 2 re-review's R1-R3) ───────

def test_a_worker_read_during_the_drain_sees_the_in_flight_entry(monkeypatch):
    """R1: the drain applies an entry before it leaves the queue, so a
    worker read overlapping it sees the entry (in the queue or the row):
    the second child is never built without the first."""
    parent = _ryw()
    a, b = _sub(), _sub()
    real = nc._push_owned_queued
    seen = []

    def add(t):
        parent.cons = list(parent.cons) + [t]

    def wrapper(obj, arg):
        if not seen and obj is parent:
            def worker():
                add(b)
                return tuple(parent.cons)
            seen.append(_on_thread(worker))   # mid-entry, before its write
        return real(obj, arg)
    monkeypatch.setattr(nc, "_push_owned_queued", wrapper)
    _on_thread(lambda: add(a))
    nc.drain()
    nc.drain()
    assert seen == [(a, b)]
    assert tuple(parent.cons) == (a, b)


def test_a_write_queued_while_the_flag_clears_keeps_it_set(monkeypatch):
    """R2: the clearer re-checks the queue after clearing, so a worker
    write appended in between keeps both flags set."""
    o = _bank()
    o.charge = 1.0
    real = nc._clear_owned_pending
    fired = []

    def wrapper():
        if not fired:
            fired.append(1)
            _on_thread(lambda: setattr(o, "charge", 7.0))
        return real()
    monkeypatch.setattr(nc, "_clear_owned_pending", wrapper)
    _on_thread(lambda: setattr(o, "charge", 3.0))
    nc.drain()
    assert nc._owned_pending and _h.owned_pending()
    assert len(nc._pending_pushes) == 1
    assert _on_thread(lambda: o.charge) == 7.0
    nc.drain()
    assert o.charge == 7.0
    assert not nc._owned_pending and not _h.owned_pending()


def test_the_overlay_never_hands_out_or_edits_a_queued_value():
    """R3: an off-main read returns a copy; a queued set_at replayed over a
    queued whole write edits the shadow's copy, never the caller's list."""
    s = _sub(_SubRyw)
    s.timers = [1.0, 2.0, 3.0]
    caller = [1.0, 2.0, 3.0]

    def work():
        s.timers = caller
        nc.OwnedFloatList.set_at(type(s).__dict__["timers"], s, 0, 9.0)
        v = s.timers
        return v is caller, list(v), list(caller)
    alias, read, after = _on_thread(work)
    assert not alias and read == [9.0, 2.0, 3.0]
    assert after == [1.0, 2.0, 3.0]
    nc.drain()
    assert tuple(s.timers) == (9.0, 2.0, 3.0) and caller == [1.0, 2.0, 3.0]


def test_an_off_main_point_read_is_a_copy():
    """R3: editing the point an off-main read returned changes nothing."""
    o = _ryw()
    p = TGPoint3(0.0, 0.0, 1.0)

    def work():
        o.off = p
        got = o.off
        got.x = 5.0
        return got is p, o.off.x
    alias, x = _on_thread(work)
    assert not alias and x == 0.0 and p.x == 0.0


def test_an_empty_drain_clears_a_stuck_flag():
    """R5: a flag left set with nothing queued is cleared by the next
    drain, even one with nothing to apply."""
    nc.drain()
    nc._set_owned_pending(True)
    assert not nc._pending_pushes
    nc.drain()
    assert not nc._owned_pending and not _h.owned_pending()


# ── 7b final review fixes ─────────────────────────────────────────────────

def test_class_default_hand_back_keeps_the_class_default_a_class_read():
    """N6: forget_rows hands back only an actual instance override; a row
    holding the class default is not copied into __dict__."""
    o = _sub()
    forget_row(o)
    assert "MODE" not in o.__dict__ and o.MODE == 2
    p = _sub()
    p.MODE = 5
    forget_row(p)
    assert p.__dict__["MODE"] == 5


def test_the_two_pending_flags_are_set_by_one_call():
    """N1: one binding call writes C's flag and the module global."""
    g = {}
    _h.owned_set_pending(True, _MAIN, g)
    assert g["_owned_pending"] is True and _h.owned_pending()
    _h.owned_set_pending(False, _MAIN, g)
    assert g["_owned_pending"] is False and not _h.owned_pending()
    nc._set_owned_pending(True)
    assert nc._owned_pending is True and _h.owned_pending()
    nc._set_owned_pending(False)
    assert nc._owned_pending is False and not _h.owned_pending()


def test_a_refused_c_arm_degrades_to_the_python_read():
    """N5: a ValueError from `_c_arm` arms the descriptor never and counts,
    where it used to make every read raise."""
    calls = []

    class Fake:
        _name = "fake_field"

        def _c_arm(self, *a):
            calls.append(a)
            if len(calls) == 1:
                raise ValueError("bad field id")

    before = nc.owned_arm_failures()["arm_refused"]
    nc._arm_checked(Fake(), 1, 99, 0)
    assert nc.owned_arm_failures()["arm_refused"] == before + 1
    assert calls[-1] == (nc._C_NEVER, 0, 0)
