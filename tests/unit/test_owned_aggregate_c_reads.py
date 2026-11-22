"""The C read of the owned AGGREGATE kinds (native App layer Stage 7b Task
6b, the controller's ruling; spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§10, §11.3; our design).

After 7b the aggregate kinds (a float list, an id list or set, a vector, a
ref list, the ammo slot map, the spheres, the hull box, the shield ramp, an
aim offset, an optional float tuple) read through a Python `__get__` over a
pybind11 binding: ≈ 1.1-1.3 µs a read on Debug. The ruling:

- their read bindings (`combat_get_floats`, `combat_get_ids`,
  `combat_ids_contains`, `combat_get_vec`, `combat_get_spheres`) are raw
  C-API functions, no pybind11 `m.def`;
- the kinds take `_dauntless_host.OwnedDescr`'s C read, which builds the
  container in C on the row path and hands every other case to the class's
  Python body, `_get_slow`;
- the C answer IS the slow body's, in value, type and member identity, in
  every state: row-less (never set, set), the row (never set, set, a C++
  write), a -2 member (the keep / side list), a stale handle, and off the
  main thread with a write queued (read-your-writes).

Tested on test-only classes made without __init__ holding existing row
field ids. Boots nothing."""
from _dauntless_host import NativeBase, handle_of  # noqa: E402 (the native base's handle)
import sys
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.subsystems import ShipSubsystem


class _Ship(NativeBase):
    """A test-only Object referent: an Object row needs only GetObjID."""

    def GetObjID(self):
        return 1


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _Sub(ShipSubsystem):
    """The row fields every subsystem has, and one kind's (the shields'
    ramp): a subsystem row is one kind (C runtime phase 2 Task 9 fix round
    1, dauntless/combat/subsystem_members.h), so each other kind's field
    is on its own stand-in below (KIND_SUBS). Since Task 11 a tube's
    `_reload_timers` and a torpedo system's `_ammo_by_slot` are those kinds'
    too: the float list is the shields' `_charge_per_second` and the slot
    map is on the torpedo-system stand-in (`_SubTorps`). The target list and
    the held offset are the weapon-system part, which any row may carry."""
    fl = nc.OwnedFloatList(key="_charge_per_second")
    ramp = nc.OwnedRampField(key="_ramp_fraction")
    kids = nc.OwnedRefList("Subsystem", key="_children")
    tl = nc.OwnedRefList("Object", key="_target_list")
    off = nc.OwnedOffset(key="_held_offset")
    col = nc.OwnedVecTuple(4, key="_outer_shell_color")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


class _SubRepair(ShipSubsystem):
    ns = nc.OwnedNotifiedSet(key="_cannot_complete_notified")

    def __init__(self) -> None:
        pass


class _SubSensors(ShipSubsystem):
    known = nc.OwnedIds(set, key="_known_objects")
    probes = nc.OwnedIds(list, key="_probe_ids")

    def __init__(self) -> None:
        pass


class _SubTorps(ShipSubsystem):
    ammo = nc.OwnedSlotMap(key="_ammo_by_slot")

    def __init__(self) -> None:
        pass


class _SubWarp(ShipSubsystem):
    trem = nc.OwnedOptFloat(key="_transition_remaining")

    def __init__(self) -> None:
        pass


class _Obj(_Ship):
    acc = nc.OwnedOptTuple(3, key="_acceleration")
    spheres = nc.OwnedSpheres()
    hull = nc.OwnedHullBox()
    fbm = nc.OwnedVecTuple(3, key="_fbm", optional=True)


class _Ammo(NativeBase):
    pass


SUB_NAMES = ("fl", "ramp", "kids", "tl", "off", "col")
#: The other kinds' stand-ins and their fields.
KIND_SUBS = ((_SubRepair, ("ns",)), (_SubSensors, ("known", "probes")),
             (_SubWarp, ("trem",)), (_SubTorps, ("ammo",)))
KIND_NAMES = tuple(n for _c, names in KIND_SUBS for n in names)
OBJ_NAMES = ("acc", "spheres", "hull", "fbm")
#: The kinds this ruling gives the C read.
C_AGGREGATES = (nc.OwnedFloatList, nc.OwnedRampField, nc.OwnedNotifiedSet,
                nc.OwnedRefList, nc.OwnedOffset, nc.OwnedVecTuple,
                nc.OwnedIds, nc.OwnedSlotMap, nc.OwnedOptTuple,
                nc.OwnedSpheres, nc.OwnedHullBox)
#: Field name -> the kind it must be ARMED as (not "never").
ARMED = ("fl", "ramp", "ns", "kids", "tl", "off", "col", "known", "probes",
         "ammo", "acc", "spheres", "hull", "fbm")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _sub(register=True, cls=None):
    o = (cls or _Sub)()
    if register:
        nc.register(o, "Subsystem")
    return o


def _kinds(register=True):
    """One registered stand-in per other kind: [(obj, names)]."""
    return [(_sub(register, cls), names) for cls, names in KIND_SUBS]


def _cls_of(name):
    for cls, names in KIND_SUBS:
        if name in names:
            return cls
    return _Sub if name in SUB_NAMES else _Obj


def _obj(register=True):
    o = _Obj()
    if register:
        nc.register(o, "Object")
    return o


def _row(o):
    return handle_of(o)


def _outcome(fn):
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001 - the outcome is the point
        return ("raise", type(e))


def _same_value(x, y) -> bool:
    if type(x) is not type(y):
        return False
    if isinstance(x, TGPoint3):
        return (x.x, x.y, x.z) == (y.x, y.y, y.z)
    if isinstance(x, tuple):
        return len(x) == len(y) and all(_same_value(a, b)
                                        for a, b in zip(x, y))
    if isinstance(x, dict):
        return (list(x) == list(y)
                and all(_same_value(x[k], y[k]) for k in x))
    if isinstance(x, float):
        return x.hex() == y.hex() if x == x else y != y
    if isinstance(x, (int, frozenset, set, list, type(None))):
        return x == y
    return x is y


def _same(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "raise":
        return a[1] is b[1]
    return _same_value(a[1], b[1])


def _check(o, names):
    cls = type(o)
    for name in names:
        descr = cls.__dict__[name]
        c = _outcome(lambda: getattr(o, name))
        slow = _outcome(lambda: descr._get_slow(o, cls))
        assert _same(c, slow), (name, c, slow)


def _slow_calls(fn, names, cls):
    """How many Python read-body frames (`_get_slow`, `_read`, `_read_view`,
    `_members`, `_read_dict`) fn() ran for the fields `names` of `cls`."""
    codes = set()
    for n in names:
        t = type(cls.__dict__[n])
        for attr in ("_get_slow", "_read", "_read_view", "_members",
                     "_read_dict"):
            f = getattr(t, attr, None)
            if f is not None and hasattr(f, "__code__"):
                codes.add(f.__code__)
    seen = []

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code in codes:
            seen.append(frame.f_code.co_name)

    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


def _fill(o, s, kid, kinds=()):
    o.fl = [1.0, -0.0, 2.5]
    o.ramp = [0.5, None, 1.0]
    o.kids = [kid]
    o.tl = [s]
    o.off = TGPoint3(1.0, 2.0, 3.0)
    o.col = (1.0, 0.5, 0.25, 1.0)
    for k, _names in kinds:
        if isinstance(k, _SubRepair):
            k.ns = {7 if handle_of(kid) is None else handle_of(kid)}  # 7: row-less, any key
        elif isinstance(k, _SubSensors):
            k.known = {3, 1, 2}
            k.probes = [5, 4]
        elif isinstance(k, _SubTorps):
            k.ammo = {0: None, 2: None}
        else:
            k.trem = 2.0


def _check_kinds(kinds):
    for k, names in kinds:
        _check(k, names)


def _fill_obj(b):
    b.acc = (1.0, 2.0, 3.0)
    b.spheres = [(0.0, 1.0, 2.0, 3.0), (4, 5, 6, 7)]
    b.hull = ((0.0, 1.0, 2.0), (3.0, 4.0, 5.0))
    b.fbm = (0.25, 0.5, 0.75)


# ── The bindings are raw C-API ────────────────────────────────────────────

def test_the_read_bindings_are_raw_c_api():
    """A pybind11 function carries its record capsule as `__self__`; a raw
    PyCFunction made with no self has None (combat_row_object's way)."""
    for name in ("combat_get_floats", "combat_get_ids", "combat_ids_contains",
                 "combat_get_vec", "combat_get_spheres"):
        assert getattr(_h, name).__self__ is None, name


def test_the_raw_bindings_answer_as_before():
    o, s, kid = _sub(), _Ship(), _sub()
    nc.register(s, "Object")
    kinds = _kinds()
    _fill(o, s, kid, kinds)
    h = _row(o)
    hk = _row(kinds[1][0])                  # the sensors stand-in
    assert _h.combat_get_floats(h, nc._fid("_charge_per_second")) == (
        1.0, -0.0, 2.5)
    assert _h.combat_get_ids(hk, nc._fid("_probe_ids")) == (5, 4)
    assert _h.combat_ids_contains(hk, nc._fid("_known_objects"), 2) is True
    assert _h.combat_ids_contains(hk, nc._fid("_known_objects"), 9) is False
    assert _h.combat_get_vec(h, nc._fid("_outer_shell_color")) == (
        1.0, 0.5, 0.25, 1.0)
    assert _h.combat_get_vec(h, nc._fid("_inner_core_color")) is None
    b = _obj()
    _fill_obj(b)
    assert _h.combat_get_spheres(_row(b)) == ((0.0, 1.0, 2.0, 3.0),
                                              (4.0, 5.0, 6.0, 7.0))
    for fn, args in ((_h.combat_get_floats, (hk, nc._fid("_probe_ids"))),
                     (_h.combat_get_ids, (h, nc._fid("_charge_per_second"))),
                     (_h.combat_get_vec, (h, nc._fid("_charge_per_second")))):
        with pytest.raises(ValueError):
            fn(*args)       # a field of another storage type
    with pytest.raises(ValueError):
        _h.combat_get_spheres(h)    # not an Object row
    with pytest.raises(TypeError):
        _h.combat_get_ids("not a handle", 1)


# ── Which kinds take the C read ───────────────────────────────────────────

def test_the_aggregate_kinds_take_the_c_read():
    for cls in C_AGGREGATES:
        assert _h._descr_get_is_c(cls), cls.__name__


def test_each_field_is_armed():
    o, b = _sub(), _obj()
    for name in SUB_NAMES:
        _outcome(lambda: getattr(o, name))
    for name in OBJ_NAMES:
        _outcome(lambda: getattr(b, name))
    for k, names in _kinds():
        for name in names:
            _outcome(lambda: getattr(k, name))
    for name in ARMED:
        assert _cls_of(name).__dict__[name]._c_kind > 0, name
    assert _SubWarp.__dict__["trem"]._c_kind == -1   # its own _read: never


# ── The C answer is the slow body's, in every state ───────────────────────

def test_rowless_never_set_and_set():
    o, b = _sub(register=False), _obj(register=False)
    kinds = _kinds(register=False)
    _check(o, SUB_NAMES)
    _check(b, OBJ_NAMES)
    _check_kinds(kinds)
    s, kid = _Ship(), _sub(register=False)
    _fill(o, s, kid, kinds)
    _fill_obj(b)
    _check(o, SUB_NAMES)
    _check(b, OBJ_NAMES)
    _check_kinds(kinds)


def test_row_never_set():
    o, b = _sub(), _obj()
    kinds = _kinds()
    _check(o, SUB_NAMES)
    _check(b, OBJ_NAMES)
    _check_kinds(kinds)
    assert o.fl == () and o.kids == () and kinds[3][0].ammo == {}
    sensors = kinds[1][0]
    assert sensors.known == frozenset() and sensors.probes == ()
    assert b.acc is None and b.hull is None and b.fbm is None


def test_row_values_and_member_identity():
    o, s, kid, b = _sub(), _Ship(), _sub(), _obj()
    nc.register(s, "Object")
    kinds = _kinds()
    _fill(o, s, kid, kinds)
    _fill_obj(b)
    _check(o, SUB_NAMES)
    _check(b, OBJ_NAMES)
    _check_kinds(kinds)
    assert o.kids[0] is kid and o.tl[0] is s
    assert o.ramp == (0.5, None, 1.0)
    assert o.off is not o.off               # a fresh point per read
    assert b.spheres == ((0.0, 1.0, 2.0, 3.0), (4.0, 5.0, 6.0, 7.0))
    assert b.hull == ((0.0, 1.0, 2.0), (3.0, 4.0, 5.0))


def test_row_path_runs_no_python():
    o, s, kid, b = _sub(), _Ship(), _sub(), _obj()
    nc.register(s, "Object")
    kinds = _kinds()
    _fill(o, s, kid, kinds)
    _fill_obj(b)
    for k, names in kinds:
        armed = [n for n in ARMED if n in names]
        for n in armed:
            getattr(k, n)
        assert _slow_calls(lambda: [getattr(k, n) for n in armed],
                           armed, type(k)) == []
    sub_armed = [n for n in ARMED if n in SUB_NAMES]
    obj_armed = [n for n in ARMED if n in OBJ_NAMES]
    for n in sub_armed:
        getattr(o, n)
    for n in obj_armed:
        getattr(b, n)
    assert _slow_calls(lambda: [getattr(o, n) for n in sub_armed],
                       sub_armed, _Sub) == []
    assert _slow_calls(lambda: [getattr(b, n) for n in obj_armed],
                       obj_armed, _Obj) == []


def test_a_cpp_write_is_what_the_c_read_reads():
    o, s, kid = _sub(), _Ship(), _sub()
    nc.register(s, "Object")
    kinds = _kinds()
    _fill(o, s, kid, kinds)
    _check_kinds(kinds)
    h = _row(o)
    _h.combat_set_ids(h, nc._fid("_target_list"), [])   # a kernel's clear
    assert "tl_keep" in o.__dict__
    assert o.tl == ()                       # the slow body tidies the keep
    assert "tl_keep" not in o.__dict__
    _check(o, SUB_NAMES)                    # then the C read answers
    _h.combat_set_floats(h, nc._fid("_charge_per_second"), [9.0])
    assert o.fl == (9.0,)
    _check(o, SUB_NAMES)


def test_unnamed_members_are_the_slow_body_s():
    o, plain, kid = _sub(), _Plain(), _sub()
    t = _sub(cls=_SubTorps)
    o.kids = [kid, plain]                   # -2: the side list
    ammo, gone = _Ammo(), _Ammo()
    t.ammo = {0: ammo, 1: None, 2: gone}    # unregistered ammo: -2
    _check(o, SUB_NAMES)
    _check(t, ("ammo",))
    assert o.kids == (kid, plain)
    assert t.ammo == {0: ammo, 1: None, 2: gone}
    assert _slow_calls(lambda: o.kids, ("kids",), _Sub) != []
    assert _slow_calls(lambda: t.ammo, ("ammo",), _SubTorps) != []


def test_named_ammo_is_the_c_read_s():
    o, ammo = _sub(cls=_SubTorps), _Ammo()
    nc.register(ammo, "Ammo")
    o.ammo = {0: ammo, 3: None}
    _check(o, ("ammo",))
    assert o.ammo == {0: ammo, 3: None} and o.ammo[0] is ammo
    getattr(o, "ammo")
    assert _slow_calls(lambda: o.ammo, ("ammo",), _SubTorps) == []


def test_a_freed_member_is_left_out_as_the_slow_body_does():
    o, kid = _sub(), _sub()
    o.kids = [kid]
    _h.combat_unregister(_row(kid))         # its row freed behind its back
    _check(o, SUB_NAMES)
    assert o.kids == ()


def test_stale_handle_is_the_slow_body_s():
    o, s, kid, b = _sub(), _Ship(), _sub(), _obj()
    nc.register(s, "Object")
    kinds = _kinds()
    _fill(o, s, kid, kinds)
    _fill_obj(b)
    _h.combat_unregister(_row(o))           # a test bug, on purpose
    _h.combat_unregister(_row(b))
    for k, _names in kinds:
        _h.combat_unregister(_row(k))
    _check(o, SUB_NAMES)
    _check(b, OBJ_NAMES)
    _check_kinds(kinds)


def test_off_main_with_a_write_queued_is_the_slow_body_s():
    """Read-your-writes (spec §5.4): with an owned write queued, a read off
    the main thread overlays it (the slow body's), never the row's."""
    o, s, kid = _sub(), _Ship(), _sub()
    nc.register(s, "Object")
    kinds = _kinds()
    _fill(o, s, kid, kinds)
    sensors = kinds[1][0]
    got, err = {}, []

    def work():
        try:
            o.fl = [7.0]
            sensors.known = {9}
            got["c"] = {n: _outcome(lambda: getattr(o, n))
                        for n in SUB_NAMES}
            got["slow"] = {n: _outcome(
                lambda: _Sub.__dict__[n]._get_slow(o, _Sub))
                for n in SUB_NAMES}
            got["kc"] = _outcome(lambda: sensors.known)
            got["kslow"] = _outcome(lambda: _SubSensors.__dict__[
                "known"]._get_slow(sensors, _SubSensors))
        except BaseException as e:  # noqa: BLE001 - reported below
            err.append(e)
    th = threading.Thread(target=work)
    th.start()
    th.join()
    assert not err, err
    for n in SUB_NAMES:
        assert _same(got["c"][n], got["slow"][n]), n
    assert _same(got["kc"], got["kslow"])
    assert o.fl == (1.0, -0.0, 2.5)        # main: the row until the drain
    nc.drain()
    assert o.fl == (7.0,) and sensors.known == frozenset({9})


def test_non_str_key_is_the_slow_body_s():
    o = _sub()
    o.fl = [1.0]
    o.__dict__[1] = "a non-str key"
    try:
        _check(o, SUB_NAMES)
        assert _slow_calls(lambda: o.fl, ("fl",), _Sub) != []
    finally:
        del o.__dict__[1]


def test_opt_view_reads_through_the_c_read():
    """OwnedOptView keeps its own `__get__` and calls the parent's, now the
    C read: the view is built over the same tuple."""
    assert not _h._descr_get_is_c(nc.OwnedOptView)
    assert issubclass(nc.OwnedOptView, nc.OwnedOptTuple)
