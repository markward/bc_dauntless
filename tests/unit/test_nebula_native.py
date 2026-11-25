"""MetaNebula's spheres, damage, fbm dials and seed are its native record's
(T20 slice 20-NC; native/src/host/objects_native.h, methods/object.def).

AddNebulaSphere / GetNebulaSpheres / SetupDamage / IsObjectInNebula (BC
surface) and GetDamage / SetFbmDials / GetFbmDials / GetSeed (EXTENSION)
are C functions over the nebula's Object record: its row's `spheres`,
`_damage`, `_fbm` (+ `fbm_set`) and `_seed` (+ `seed_set`), or the record
parked on its native base while it has none. MetaNebula.__init__'s four
writes are `object_init(self, "nebula")`. No descriptor or attribute holds
them; tests read and write them through tests/helpers/obj_members.py.
Every write checks the main thread first (RuntimeError, nothing written or
queued). IsObjectInNebula calls the argument's C GetWorldLocation, resolved
by its type (Ruling CPA-77): a Python override is ignored, the App-call
observer sees no call, and what is no ObjectClass raises RuntimeError. A
read copies the record before it allocates (CPA-66)."""
import gc
import sys
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import nebula as nebula_mod
from engine.appc.math import TGPoint3
from engine.appc.nebula import DEFAULT_FBM_DIALS, MetaNebula
from engine.appc.nebula_density import seed_for
from engine.appc.ships import ShipClass
from tests.helpers import obj_members
from tests.helpers.rowless import forget_row

NAMES = ("_spheres", "_fbm", "_seed", "_damage")
BC_METHODS = ("AddNebulaSphere", "GetNebulaSpheres", "SetupDamage",
              "IsObjectInNebula")
OURS = ("GetDamage", "SetFbmDials", "GetFbmDials", "GetSeed")
#: NC-4: the methods over plain attributes stay Python.
PLAIN = ("GetTintRGB", "GetVisibility", "GetSensorDensity",
         "GetInternalTexture", "GetExternalTexture")


def _hex(*xs):
    return tuple(float(x).hex() for x in xs)


def _neb():
    return App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 0.6)


def _row(obj):
    return _h.combat_dump(_h.handle_of(obj))


def _snap(obj):
    """The row's dump, comparable (a NaN field reads equal to itself)."""
    return {k: repr(v) for k, v in _row(obj).items()}


def _off_main(fn):
    errors = []

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - returned to the test
            errors.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return errors


# ── The surface ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", BC_METHODS + OURS)
def test_each_method_is_c(name):
    d = vars(MetaNebula)[name]
    assert type(d).__name__ == "method_descriptor", name
    assert name in dict(_h.method_table("MetaNebula"))


@pytest.mark.parametrize("name", PLAIN)
def test_the_plain_attribute_methods_stay_python(name):
    assert type(vars(MetaNebula)[name]).__name__ == "function"


@pytest.mark.parametrize("name", NAMES)
def test_no_member_is_a_descriptor_or_an_attribute(name):
    for klass in MetaNebula.__mro__:
        assert name not in vars(klass), (klass.__name__, name)
    neb = _neb()
    neb.AddNebulaSphere(1, 2, 3, 4)
    neb.SetupDamage(5, 6)
    neb.SetFbmDials(1, 2, 3)
    neb.GetSeed()
    assert name not in neb.__dict__
    assert not hasattr(neb, name)


# ── object_init(self, "nebula") ─────────────────────────────────────────────

def test_a_fresh_nebula_holds_the_init_defaults():
    neb = _neb()
    assert obj_members.get(neb, "_spheres") == ()
    assert obj_members.get(neb, "_fbm") == DEFAULT_FBM_DIALS
    assert obj_members.get(neb, "_seed") is None
    assert obj_members.get(neb, "_damage") == (0.0, 0.0)
    row = _row(neb)
    assert row["spheres"] == [] and row["_seed"] is None
    assert _hex(*row["_fbm"]) == _hex(*DEFAULT_FBM_DIALS)
    assert row["_damage"] == [0.0, 0.0]
    # The plain attributes stay the instance's.
    assert neb.GetTintRGB() == (0.5, 0.5, 0.5)
    assert neb.GetVisibility() == 100.0 and neb.GetSensorDensity() == 0.6


def test_the_default_fbm_dials_are_read_by_name_at_each_init(monkeypatch):
    monkeypatch.setattr(nebula_mod, "DEFAULT_FBM_DIALS", (1, 0.25, 2))
    neb = _neb()
    assert neb.GetFbmDials() == (1.0, 0.25, 2.0)
    assert all(type(x) is float for x in neb.GetFbmDials())


def test_a_default_fbm_the_record_cannot_hold_is_refused(monkeypatch):
    monkeypatch.setattr(nebula_mod, "DEFAULT_FBM_DIALS", (1.0, 2.0))
    n = nc.setter_refusals().get("_fbm", 0)
    with pytest.raises(TypeError, match="_fbm cannot hold 'tuple'"):
        _neb()
    assert nc.setter_refusals().get("_fbm", 0) == n + 1


# ── AddNebulaSphere / GetNebulaSpheres ─────────────────────────────────────

class _F:
    def __init__(self, log, tag, v):
        self.log, self.tag, self.v = log, tag, v

    def __float__(self):
        self.log.append(self.tag)
        return self.v


def test_a_sphere_add_converts_in_argument_order():
    neb = _neb()
    log = []
    neb.AddNebulaSphere(_F(log, "x", 1.0), _F(log, "y", 2.0),
                        _F(log, "z", 3.0), _F(log, "r", 4.0))
    assert log == ["x", "y", "z", "r"]
    assert neb.GetNebulaSpheres() == [(1.0, 2.0, 3.0, 4.0)]


def test_a_sphere_add_whose_conversion_raises_writes_nothing():
    neb = _neb()
    neb.AddNebulaSphere(1, 2, 3, 4)
    with pytest.raises(ValueError):
        neb.AddNebulaSphere(5, 6, "seven", 8)
    with pytest.raises(TypeError):
        neb.AddNebulaSphere(5, 6, 7, None)
    assert neb.GetNebulaSpheres() == [(1.0, 2.0, 3.0, 4.0)]


def test_get_nebula_spheres_is_a_fresh_list_of_fresh_tuples():
    neb = _neb()
    neb.AddNebulaSphere(1, 2, 3, 4)
    a, b = neb.GetNebulaSpheres(), neb.GetNebulaSpheres()
    assert a == b and a is not b and a[0] is not b[0]
    assert type(a[0]) is tuple and all(type(x) is float for x in a[0])


def test_an_off_main_sphere_add_is_refused():
    """Behaviour change (Ruling T20-3 / AB-2): the thread check is first,
    so even a value float() refuses raises RuntimeError; nothing is written
    or queued (the deleted descriptor queued the write for the drain)."""
    neb = _neb()
    errs = _off_main(lambda: neb.AddNebulaSphere(1, 0, 0, 5))
    errs += _off_main(lambda: neb.AddNebulaSphere("bad", 0, 0, 5))
    assert [type(e) for e in errs] == [RuntimeError, RuntimeError]
    assert all("main thread" in str(e) for e in errs)
    assert neb.GetNebulaSpheres() == []
    assert nc.pending_pushes() == []
    nc.drain()
    assert neb.GetNebulaSpheres() == []


# ── SetupDamage / GetDamage ─────────────────────────────────────────────────

def test_setup_damage_forms():
    neb = _neb()
    neb.SetupDamage(3, 4)
    assert neb.GetDamage() == (3.0, 4.0)
    assert all(type(x) is float for x in neb.GetDamage())
    neb.SetupDamage(1.0)                        # Multi6's one-argument form
    assert neb.GetDamage() == (0.0, 0.0)
    neb.SetupDamage(3, 4)
    neb.SetupDamage("not read", None)           # `shields is None`: (0, 0)
    assert neb.GetDamage() == (0.0, 0.0)


def test_a_setup_damage_whose_conversion_raises_writes_nothing():
    neb = _neb()
    neb.SetupDamage(3, 4)
    log = []
    with pytest.raises(ValueError):
        neb.SetupDamage(_F(log, "hull", 9.0), "x")
    assert log == ["hull"]                      # float(hull) first
    assert neb.GetDamage() == (3.0, 4.0)


def test_get_damage_reads_none_for_an_empty_record():
    neb = _neb()
    obj_members.put(neb, _damage=None)
    assert neb.GetDamage() is None
    assert _row(neb)["_damage"] == []


def test_an_off_main_setup_damage_is_refused():
    neb = _neb()
    errs = _off_main(lambda: neb.SetupDamage(3, 4))
    assert [type(e) for e in errs] == [RuntimeError]
    assert neb.GetDamage() == (0.0, 0.0)


# ── IsObjectInNebula ────────────────────────────────────────────────────────

def test_is_object_in_nebula_reads_the_spheres_in_order():
    neb = _neb()
    neb.AddNebulaSphere(0, 0, 0, 10)
    neb.AddNebulaSphere(100, 0, 0, 5)
    ship = App.ShipClass_Create("Probe")
    for where, want in (((0, 0, 0), 1), ((10, 0, 0), 1), ((10.5, 0, 0), 0),
                        ((104, 3, 0), 1), ((50, 50, 50), 0)):
        ship.SetTranslateXYZ(*where)
        got = neb.IsObjectInNebula(ship)
        assert type(got) is int and got == want, (where, got)


def test_is_object_in_nebula_on_an_inexact_boundary_is_pythons():
    """The point test is Python's expression, left to right, unfused:
    dx*dx + dy*dy + dz*dz <= rad*rad, at a radius whose square rounds."""
    import math
    neb = _neb()
    rad = 0.1
    neb.AddNebulaSphere(0.0, 0.0, 0.0, rad)
    ship = App.ShipClass_Create("Edge")
    for x in (rad, math.nextafter(rad, 1.0), math.nextafter(rad, 0.0)):
        for y in (0.0, 1e-9, 3e-17):
            ship.SetTranslateXYZ(x, y, 0.0)
            want = 1 if x * x + y * y + 0.0 * 0.0 <= rad * rad else 0
            assert neb.IsObjectInNebula(ship) == want, (x.hex(), y)


#: (x, y, z, radius) points whose test flips with the sum's order: Python's
#: dx*dx + dy*dy + dz*dz <= rad*rad gives the last value; dz first does not.
ORDER_POINTS = [
    ("-0x1.899be362638ccp-4", "-0x1.8314065402488p+0",
     "0x1.31fd9e88ebaa1p+1", "0x1.6a44ec121e8b9p+1", 1),
    ("-0x1.f57fc3166548ap-5", "0x1.b8290e060e202p-7",
     "0x1.ec5ee3f8c54fbp-4", "0x1.15a3532107e8ap-3", 0),
]


@pytest.mark.parametrize("x, y, z, rad, want", ORDER_POINTS)
def test_is_object_in_nebula_sums_left_to_right(x, y, z, rad, want):
    x, y, z, rad = (float.fromhex(v) for v in (x, y, z, rad))
    assert (x * x + y * y + z * z <= rad * rad) == bool(want)
    assert (z * z + y * y + x * x <= rad * rad) != bool(want)
    neb = _neb()
    neb.AddNebulaSphere(0.0, 0.0, 0.0, rad)
    ship = App.ShipClass_Create("At")
    ship.SetTranslateXYZ(x, y, z)
    p = ship.GetWorldLocation()
    assert (p.x, p.y, p.z) == (x, y, z)            # the store is exact
    assert neb.IsObjectInNebula(ship) == want


def test_is_object_in_nebula_ignores_a_python_override_of_an_app_object():
    neb = _neb()
    neb.AddNebulaSphere(0, 0, 0, 10)

    class Elsewhere(ShipClass):
        def GetWorldLocation(self):
            raise AssertionError("never called")
    ship = Elsewhere()
    ship.SetTranslateXYZ(1, 1, 1)
    assert neb.IsObjectInNebula(ship) == 1


def test_is_object_in_nebula_refuses_what_is_no_object_class():
    """Ruling CPA-77: GetWorldLocation is resolved by the argument's type
    (the deleted Python's plain attribute call, CPA-66(1)); what is no
    ObjectClass has no C entry and raises RuntimeError, its attribute never
    asked."""
    neb = _neb()
    neb.AddNebulaSphere(0, 0, 0, 5)
    calls = []

    class Double:
        def GetWorldLocation(self):
            calls.append(1)
            return TGPoint3(3.0, 4.0, 0.0)
    for bad in (Double(), None, object(), TGPoint3(0.0, 0.0, 0.0)):
        with pytest.raises(RuntimeError, match="no ObjectClass"):
            neb.IsObjectInNebula(bad)
    assert calls == []
    ship = App.ShipClass_Create("Edge")
    ship.SetTranslateXYZ(3.0, 4.0, 0.0)
    assert neb.IsObjectInNebula(ship) == 1        # 3-4-5: on the boundary


def test_is_object_in_nebula_makes_no_observed_app_call():
    """CPA-77 / CPA-66(1): the C GetWorldLocation is called directly, so the
    TEST-ONLY App-call observer (which sees call_native only) records
    nothing: an observed AI walk through ConditionInNebula records what the
    deleted Python's walk recorded."""
    neb = _neb()
    neb.AddNebulaSphere(0, 0, 0, 5)
    ship = App.ShipClass_Create("Watched")
    seen = []

    def observer(obj, name, args, body):
        seen.append(name)
        return body(obj, *args)
    _h.method_table_set_call_observer(observer)
    try:
        got = neb.IsObjectInNebula(ship)
    finally:
        _h.method_table_set_call_observer(None)
    assert got == 1 and seen == []


# ── The fbm dials and the seed ──────────────────────────────────────────────

def test_set_fbm_dials_converts_and_get_reads_float_tuples():
    neb = _neb()
    neb.SetFbmDials(1, 2, 0.5)
    assert neb.GetFbmDials() == (1.0, 2.0, 0.5)
    assert all(type(x) is float for x in neb.GetFbmDials())
    assert _hex(*_row(neb)["_fbm"]) == _hex(1, 2, 0.5)
    with pytest.raises(ValueError):
        neb.SetFbmDials(1, "two", 3)
    assert neb.GetFbmDials() == (1.0, 2.0, 0.5)
    errs = _off_main(lambda: neb.SetFbmDials(4, 5, 6))
    assert [type(e) for e in errs] == [RuntimeError]
    assert neb.GetFbmDials() == (1.0, 2.0, 0.5)


def test_the_seed_is_derived_once_from_the_first_centre_and_cached():
    neb = _neb()
    assert obj_members.get(neb, "_seed") is None
    neb.AddNebulaSphere(100, -50, 25, 10)
    neb.AddNebulaSphere(7, 7, 7, 1)
    assert obj_members.get(neb, "_seed") is None        # still lazy
    seed = neb.GetSeed()
    assert _hex(*seed) == _hex(*seed_for(100.0, -50.0, 25.0))
    assert _hex(*obj_members.get(neb, "_seed")) == _hex(*seed)
    assert _hex(*_row(neb)["_seed"]) == _hex(*seed)


def test_a_seed_read_before_any_sphere_is_cached_and_wins():
    early = _neb()
    s0 = early.GetSeed()
    assert _hex(*s0) == _hex(*seed_for(0.0, 0.0, 0.0))
    early.AddNebulaSphere(500, 600, 700, 10)
    assert early.GetSeed() == s0


def test_an_off_main_seed_read_answers_a_cached_seed_and_refuses_a_derivation():
    neb = _neb()
    neb.AddNebulaSphere(1, 2, 3, 4)
    got = []
    errs = _off_main(lambda: got.append(neb.GetSeed()))
    assert [type(e) for e in errs] == [RuntimeError] and got == []
    assert obj_members.get(neb, "_seed") is None        # nothing written
    seed = neb.GetSeed()                                # main: derived
    errs = _off_main(lambda: got.append(neb.GetSeed()))
    assert errs == [] and got == [seed]


# ── Row-less: the parked record ─────────────────────────────────────────────

def test_a_rowless_nebula_keeps_its_members_and_its_new_row_takes_them():
    neb = _neb()
    neb.AddNebulaSphere(10, 20.5, -30, 400)
    neb.SetupDamage(3, 4)
    neb.SetFbmDials(0.5, 0.25, 0.125)
    seed = neb.GetSeed()
    forget_row(neb)
    assert _h.handle_of(neb) is None
    assert neb.GetNebulaSpheres() == [(10.0, 20.5, -30.0, 400.0)]
    assert neb.GetDamage() == (3.0, 4.0)
    assert neb.GetFbmDials() == (0.5, 0.25, 0.125)
    assert neb.GetSeed() == seed
    neb.AddNebulaSphere(1, 2, 3, 4)                 # into the parked record
    nc.register(neb, "Object")
    row = _row(neb)
    assert [_hex(*s) for s in row["spheres"]] == [
        _hex(10, 20.5, -30, 400), _hex(1, 2, 3, 4)]
    assert row["_damage"] == [3.0, 4.0]
    assert _hex(*row["_fbm"]) == _hex(0.5, 0.25, 0.125)
    assert _hex(*row["_seed"]) == _hex(*seed)


def test_a_nebula_made_before_configure_takes_its_record_to_its_row():
    nc._unconfigure()
    try:
        neb = _neb()
        assert _h.handle_of(neb) is None
        neb.AddNebulaSphere(1, 2, 3, 4)
        neb.SetupDamage(5, 6)
    finally:
        nc.configure({})
    row = _row(neb)
    assert [_hex(*s) for s in row["spheres"]] == [_hex(1, 2, 3, 4)]
    assert row["_damage"] == [5.0, 6.0]
    assert _hex(*row["_fbm"]) == _hex(*DEFAULT_FBM_DIALS)


# ── The test-only raw write (obj_members) ───────────────────────────────────

def test_the_raw_write_round_trips_each_member():
    neb = _neb()
    obj_members.put(neb, _spheres=[(1, 2, 3, 4), [5.5, 6, 7, 8]])
    assert obj_members.get(neb, "_spheres") == ((1.0, 2.0, 3.0, 4.0),
                                                (5.5, 6.0, 7.0, 8.0))
    obj_members.put(neb, _fbm=[1, 2, 3], _seed=(4, 5, 6), _damage=[7, 8])
    assert obj_members.get(neb, "_fbm") == (1.0, 2.0, 3.0)
    assert obj_members.get(neb, "_seed") == (4.0, 5.0, 6.0)
    assert obj_members.get(neb, "_damage") == (7.0, 8.0)
    assert neb.GetSeed() == (4.0, 5.0, 6.0)        # a written seed wins
    obj_members.put(neb, _seed=None)
    assert obj_members.get(neb, "_seed") is None
    assert _row(neb)["_seed"] is None


@pytest.mark.parametrize("name, bad, why", [
    ("_spheres", [(1, 2, 3)], "a sphere needs 4 numbers"),
    ("_spheres", "spheres", "needs a list of spheres"),
    ("_fbm", (1, 2), "_fbm needs 3 numbers"),
    ("_fbm", None, "_fbm is not optional"),
    ("_seed", "seed", "_seed needs 3 numbers"),
    ("_seed", (1, "2", 3), "not a number: 'str'"),
    ("_damage", (1.0,), "_damage needs None or 2 numbers"),
    ("_damage", (1.0, 1 << 1100), "too large")])
def test_a_refused_raw_write_raises_is_counted_and_writes_nothing(
        name, bad, why):
    neb = _neb()
    neb.AddNebulaSphere(1, 2, 3, 4)
    before = _snap(neb)
    n = nc.setter_refusals().get(name, 0)
    with pytest.raises(TypeError) as e:
        obj_members.put(neb, **{name: bad})
    assert str(e.value).startswith("%s cannot hold '%s': "
                                   % (name, type(bad).__name__))
    assert why in str(e.value)
    assert nc.setter_refusals().get(name, 0) == n + 1
    assert _snap(neb) == before


def test_an_off_main_raw_write_is_refused_first():
    neb = _neb()
    errs = _off_main(lambda: obj_members.put(neb, _fbm="bad"))
    assert [type(e) for e in errs] == [RuntimeError]


# ── The generic writes of the four fields: the family's guard ──────────────

@pytest.mark.parametrize("write", ["spheres", "_fbm", "_seed", "_damage",
                                   "_damage_at"])
def test_an_off_main_generic_write_of_a_nebula_field_is_refused(write):
    neb = _neb()
    h = _h.handle_of(neb)
    f = _h.combat_field_names()

    def go():
        if write == "spheres":
            _h.combat_set_spheres(h, [(1.0, 2.0, 3.0, 4.0)])
        elif write == "_damage":
            _h.combat_set_floats(h, f["_damage"], [1.0, 2.0])
        elif write == "_damage_at":         # Ruling CPA-78
            _h.combat_push_float_at(h, f["_damage"], 0, 9.0)
        else:
            _h.combat_set_fv(h, f[write], [1.0, 2.0, 3.0])
    errs = _off_main(go)
    assert [type(e) for e in errs] == [RuntimeError], errs
    assert "main thread" in str(errs[0])
    assert _row(neb)["spheres"] == []
    assert _row(neb)["_damage"] == [0.0, 0.0]


# ── CPA-66: a read copies the record before it allocates ───────────────────
# (T20 slice 20-NC fix round 1, X-I1.) On 3.11 an allocation that no free
# list serves runs a collection, whose callbacks and finalizers are Python;
# one that writes the member meanwhile (or makes objects, growing the row
# table) must not reach the answer, which is the record as the read began.

GC_CASES = [
    ("GetNebulaSpheres", "_spheres", ((1.0, 2.0, 3.0, 4.0), (5.0, 6.0, 7.0, 8.0)),
     ((9.0, 9.0, 9.0, 9.0), (8.0, 8.0, 8.0, 8.0)),
     lambda n: n.GetNebulaSpheres(), 4),
    ("GetFbmDials", "_fbm", (1.0, 2.0, 3.0), (9.0, 8.0, 7.0),
     lambda n: n.GetFbmDials(), 3),
    ("GetSeed", "_seed", (1.0, 2.0, 3.0), (9.0, 8.0, 7.0),
     lambda n: n.GetSeed(), 3),
    ("GetDamage", "_damage", (1.0, 2.0), (9.0, 8.0),
     lambda n: n.GetDamage(), 2),
    ("object_members", "_spheres", ((1.0, 2.0, 3.0, 4.0), (5.0, 6.0, 7.0, 8.0)),
     ((9.0, 9.0, 9.0, 9.0), (8.0, 8.0, 8.0, 8.0)),
     lambda n: _h.object_members(n)["_spheres"], 4),
    ("object_members_damage", "_damage", (1.0, 2.0), (9.0, 8.0),
     lambda n: _h.object_members(n)["_damage"], 2),
]


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
@pytest.mark.parametrize("_id, name, was, now, read, size", GC_CASES,
                         ids=[c[0] for c in GC_CASES])
def test_a_read_is_the_record_before_any_python_runs(_id, name, was, now,
                                                     read, size):
    neb = _neb()
    obj_members.put(neb, **{name: was})
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            obj_members.put(neb, **{name: now})

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        # Every free-list tuple of this size (and every free list) taken:
        # the read's first allocation is a fresh GC allocation, which
        # collects (threshold 1, enabled).
        hold = [tuple([float(i)] * size) for i in range(5000)]
        hold_lists = [[i] for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = read(neb)
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
    del hold, hold_lists
    assert ran == ["start"]
    assert tuple(got) == was
    assert tuple(obj_members.get(neb, name)) == now
