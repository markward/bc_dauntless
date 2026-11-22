"""Stage 7b Task 5: the torpedo's config (B7, 8 fields, its K3 TABLE row)
and MetaNebula's (B8, 4 fields, its Object row) are C++-owned (native App
layer Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5.1, §5.2, §5.4, §8; our design).

Pinned here: the 12 fields are owned kinds on their declaring classes; with
a table row the row is the only copy (no owned name in the torpedo's
dict), without one each is a plain dict attribute; a target the mirror
cannot name reads back as itself, and so does an offset that is no
TGPoint3 (§5.1; the target SDK-forced by GetTargetID, Preprocessors.py:707);
the row's values are handed back when the row is dropped (an attributed
mount key whose target lost its row included); a refused value raises,
is counted (`setter_refusals`, §5.2: every torpedo kind, the Stage 3c ones
too) and writes nothing; an off-main write is read back by its own thread
before the drain while the main thread reads the row (§5.4); MetaNebula's
spheres are a whole write and `GetNebulaSpheres` a list equal to the
spheres added; `_seed` is None until derived; one-argument `SetupDamage`
reads (0.0, 0.0). Boots nothing."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.math import TGPoint3
from engine.appc.nebula import DEFAULT_FBM_DIALS, MetaNebula
from engine.appc.nebula_density import seed_for
from engine.appc.projectiles import Torpedo
from tests.helpers.rowless import forget_row

#: B7: name -> (owned kind, the combat_torp_dump key).
TORP_FLOATS = {
    "_ttl": "ttl", "_guidance_lifetime": "guidance_lifetime",
    "_guidance_initial": "guidance_initial",
    "_max_angular_accel": "max_angular_accel", "_damage": "damage",
    "_damage_radius_factor": "damage_radius_factor"}
B7 = dict({n: nc.OwnedTorpFloat for n in TORP_FLOATS},
          _target_ship=nc.OwnedTorpRef, _target_offset=nc.OwnedTorpOffset)
#: B8: name -> owned kind.
B8 = {"_spheres": nc.OwnedSpheres, "_fbm": nc.OwnedVecTuple,
      "_seed": nc.OwnedVecTuple, "_damage": nc.OwnedOptTuple}


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    nc.torpedo_table_rebuild(projectiles._active)
    yield
    nc.drain()
    for t in list(projectiles._active):
        projectiles.expire(t)
    nc.reset()


def _fire() -> Torpedo:
    t = Torpedo()
    projectiles.register(t)
    assert "_k3_row" in t.__dict__
    return t


def _row(t):
    return _h.combat_torp_dump(t.__dict__["_k3_row"])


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


def _hex(*xs):
    return tuple(float(x).hex() for x in xs)


# ── B7: the torpedo ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(B7))
def test_each_b7_field_is_its_owned_kind(name):
    assert type(vars(Torpedo)[name]) is B7[name]
    assert name in nc._TORP_OWNED


def test_the_b7_fields_are_row_owned_with_a_row():
    t = _fire()
    t.SetLifetime(12.5)
    t.SetGuidanceLifetime(3.0)
    t.SetMaxAngularAccel(0.25)
    t.SetDamage(140)
    t.SetDamageRadiusFactor(0.2)
    target = App.ShipClass_Create("B7Target")
    t._target_ship = target
    t.SetTargetOffset(TGPoint3(1.5, -2.0, 0.375))
    for name in B7:
        assert name not in t.__dict__, name  # owned-guard: asserts the row owns it (absent from __dict__)
    d = _row(t)
    want = {"_ttl": 12.5, "_guidance_lifetime": 3.0,
            "_guidance_initial": 3.0, "_max_angular_accel": 0.25,
            "_damage": 140.0, "_damage_radius_factor": 0.2}
    for name, key in TORP_FLOATS.items():
        assert _hex(d[key]) == _hex(want[name]), name
        assert type(getattr(t, name)) is float
        assert _hex(getattr(t, name)) == _hex(want[name]), name
    assert d["target"] == handle_of(target)
    assert t._target_ship is target
    assert t.GetTargetID() == target.GetObjID()
    off = _sm.get(t, '_target_offset')
    assert isinstance(off, TGPoint3) and _hex(off.x, off.y, off.z) == \
        _hex(1.5, -2.0, 0.375)
    assert _sm.get(t, '_target_offset') is not off          # a fresh point per read
    off.x = 99.0                                # editing it changes nothing
    assert _hex(_sm.get(t, '_target_offset').x) == _hex(1.5)
    t.SetTargetOffset(None)
    assert _sm.get(t, '_target_offset') is None and _row(t)["target_offset"] is None
    t._target_ship = None
    assert t._target_ship is None and _row(t)["target"] == -1
    assert "_target_ship_keep" not in t.__dict__


def test_the_b7_fields_without_a_row_are_dict_attributes():
    t = Torpedo()                               # never registered: no row
    assert "_k3_row" not in t.__dict__
    t.SetLifetime(7)
    t._damage = 3                               # as given, row-less
    target = object()
    t._target_ship = target
    _sm.put(t, _target_offset="not a point")
    d = t.__dict__
    assert d["_ttl"] == 7.0 and d["_damage"] == 3  # owned-guard: a row-less value
    assert d["_target_ship"] is target  # owned-guard: a row-less value
    assert t._target_ship is target
    assert _sm.get(t, '_target_offset') == "not a point"
    assert "_target_ship_keep" not in d and "_target_offset_keep" not in d
    # Registration moves them into the new row (and out of the dict).
    projectiles.register(t)
    assert "_k3_row" in d
    for name in B7:
        assert name not in d, name  # owned-guard: asserts the row owns it (absent from __dict__)
    row = _row(t)
    assert _hex(row["ttl"]) == _hex(7.0) and _hex(row["damage"]) == _hex(3)
    assert row["target"] == nc.REF_UNREPRESENTABLE
    assert row["target_offset"] is None
    assert t._target_ship is target and _sm.get(t, '_target_offset') == "not a point"


def test_a_target_the_mirror_cannot_name_reads_back_as_itself():
    """SDK-forced (§5.1; GetTargetID, Preprocessors.py:707, needs the
    object back): what the target write was given is what a read gives,
    even when the mirror cannot name it (the row holds -2)."""
    t = _fire()
    stranger = object()
    t._target_ship = stranger
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    assert t._target_ship is stranger
    assert t.__dict__["_target_ship_keep"] is stranger


def test_a_target_whose_row_is_dropped_reads_back_as_itself():
    t = _fire()
    target = App.ShipClass_Create("B7Dropped")
    t._target_ship = target
    forget_row(target)
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    assert t._target_ship is target


def test_an_offset_that_is_no_point_is_kept():
    """A non-TGPoint3 offset is "no offset" to the row (K3 steers at the
    hull centre, as `_steer_point`'s isinstance test) and reads back as
    itself."""
    t = _fire()
    odd = (1.0, 2.0, 3.0)
    _sm.put(t, _target_offset=odd)
    assert _row(t)["target_offset"] is None
    assert _sm.get(t, '_target_offset') is odd
    _sm.put(t, _target_offset=TGPoint3(0.5, 0.0, 0.0))  # a point drops the keep
    assert "_target_offset_keep" not in t.__dict__
    assert _hex(*_row(t)["target_offset"]) == _hex(0.5, 0.0, 0.0)


def test_the_row_is_handed_back_when_it_is_dropped():
    t = _fire()
    target = App.ShipClass_Create("B7HandBack")
    t._target_ship = target
    t.SetTargetOffset(TGPoint3(0.0, 1.0, 0.0))
    t.SetLifetime(9.5)
    t.SetDamage(25.0)
    projectiles.expire(t)
    d = t.__dict__
    assert "_k3_row" not in d
    assert d["_target_ship"] is target  # owned-guard: a handed-back value
    assert "_target_ship_keep" not in d
    assert _hex(d["_ttl"], d["_damage"]) == _hex(9.5, 25.0)  # owned-guard: a handed-back value
    p = d["_target_offset"]  # owned-guard: a handed-back value
    assert _hex(p.x, p.y, p.z) == _hex(0.0, 1.0, 0.0)
    for name in ("_guidance_lifetime", "_guidance_initial",
                 "_max_angular_accel", "_damage_radius_factor"):
        assert name in d, name  # owned-guard: a handed-back value


def test_forget_rows_hands_back_an_unnamed_target_and_offset():
    t = _fire()
    stranger, odd = object(), "odd"
    t._target_ship = stranger
    _sm.put(t, _target_offset=odd)
    nc.forget_rows()
    _h.combat_clear()
    d = t.__dict__
    assert d["_target_ship"] is stranger  # owned-guard: a handed-back value
    assert d["_target_offset"] is odd  # owned-guard: a handed-back value
    assert "_target_ship_keep" not in d and "_target_offset_keep" not in d


def test_an_attributed_key_whose_target_lost_its_row_hands_back_its_target():
    """The key's attributed target is the torpedo's own `_target_ship`: with
    the target's row freed under the torpedo (as a drained free does; the
    row keeps its attribution) both read -2, and a hand-back must read the
    key before `_target_ship` gives its keep up."""
    from engine.appc.subsystems import ShipSubsystem
    t = _fire()
    target = App.ShipClass_Create("B7Attributed")
    sub = ShipSubsystem("B7Mount")
    t._target_ship = target
    t._mount_key = (target, 1.0, 2.0, 3.0, sub)
    assert _row(t)["mount_attributed"] == 1
    nc.hand_back_owned(target)
    _popped = handle_of(target)
    native_set_handle(target, -1)
    _h.combat_unregister(_popped)
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    assert _row(t)["mount_attributed"] == 1
    assert t._target_ship is target
    assert t._mount_key[0] is target
    projectiles.expire(t)
    assert t.__dict__["_mount_key"][0] is target  # owned-guard: a handed-back value
    assert t.__dict__["_target_ship"] is target  # owned-guard: a handed-back value


def test_an_attributed_key_read_off_main_names_the_rows_target():
    """The row attributed the key against ITS target: a target write queued
    off the main thread does not re-attribute the key that thread reads."""
    from engine.appc.subsystems import ShipSubsystem
    t = _fire()
    target = App.ShipClass_Create("B7RowTarget")
    other = App.ShipClass_Create("B7QueuedTarget")
    t._target_ship = target
    t._mount_key = (target, 1.0, 2.0, 3.0, ShipSubsystem("B7Mount2"))
    got = {}

    def work():
        t._target_ship = other
        got["target"] = t._target_ship
        got["key"] = t._mount_key
    _off_main(work)
    assert got["target"] is other
    assert got["key"][0] is target
    nc.drain()


@pytest.mark.parametrize("name, bad", [
    ("_ttl", "60"), ("_damage", None), ("_guidance_lifetime", 1 << 1100),
    ("_age", "old"), ("_last_seen_target_pos", 3), ("_velocity", None),
    ("_mount_key", "key")])
def test_a_refused_torpedo_value_raises_is_counted_and_writes_nothing(
        name, bad):
    """§5.2, every torpedo kind (the Stage 3c ones too)."""
    t = _fire()
    before_row = _row(t)
    n = nc.setter_refusals().get(name, 0)
    with pytest.raises(TypeError):
        setattr(t, name, bad)
    assert nc.setter_refusals().get(name, 0) == n + 1
    assert _row(t) == before_row
    assert name not in t.__dict__  # owned-guard: asserts nothing was written


def test_a_point_offset_the_row_cannot_hold_is_refused():
    t = _fire()
    p = TGPoint3(1.0, 2.0, 3.0)
    p.x = "x"                       # a slot with no check of its own
    n = nc.setter_refusals().get("_target_offset", 0)
    with pytest.raises(TypeError):
        _sm.put(t, _target_offset=p)
    assert nc.setter_refusals().get("_target_offset", 0) == n + 1
    assert _sm.get(t, '_target_offset') is None


def test_an_off_main_write_is_read_back_by_its_thread_before_the_drain():
    """§5.4 for the torpedo table: the writing thread reads its queued
    writes; the main thread reads the row until the drain."""
    t = _fire()
    target = App.ShipClass_Create("B7OffMain")
    seen = {}

    def work():
        t.SetLifetime(30.0)
        t._target_ship = target
        _sm.put(t, _target_offset=TGPoint3(0.0, 0.0, 2.0))
        t._age = 1.25
        seen["ttl"] = t._ttl
        seen["target"] = t._target_ship
        seen["off"] = _sm.get(t, '_target_offset')
        seen["age"] = t._age
    _off_main(work)
    assert _hex(seen["ttl"], seen["age"]) == _hex(30.0, 1.25)
    assert seen["target"] is target
    assert _hex(seen["off"].z) == _hex(2.0)
    # The main thread: the row, until the drain.
    assert _hex(t._ttl) == _hex(60.0) and t._target_ship is None
    assert _sm.get(t, '_target_offset') is None and _hex(t._age) == _hex(0.0)
    nc.drain()
    assert _hex(t._ttl, t._age) == _hex(30.0, 1.25)
    assert t._target_ship is target
    assert _hex(_sm.get(t, '_target_offset').z) == _hex(2.0)
    assert not nc._owned_pending


def test_the_off_main_read_hands_out_a_copy_of_a_queued_point():
    t = _fire()
    p = TGPoint3(0.0, 0.0, 2.0)
    got = {}

    def work():
        _sm.put(t, _target_offset=p)
        got["off"] = _sm.get(t, '_target_offset')
    _off_main(work)
    assert got["off"] is not p
    nc.drain()


def test_the_torpedo_ref_binding_reads_the_row():
    t = _fire()
    target = App.ShipClass_Create("B7Binding")
    fid = _h.combat_torp_field_names()["_target_ship"]
    h = t.__dict__["_k3_row"]
    assert _h.combat_torp_get_ref(h, fid) == -1
    t._target_ship = target
    assert _h.combat_torp_get_ref(h, fid) == handle_of(target)
    forget_row(target)                  # the wipe: a new torpedo row too
    h = t.__dict__["_k3_row"]
    assert _h.combat_torp_get_ref(h, fid) == nc.REF_UNREPRESENTABLE
    with pytest.raises(ValueError):
        _h.combat_torp_get_ref(h, _h.combat_torp_field_names()["_ttl"])
    projectiles.expire(t)
    with pytest.raises(ValueError):
        _h.combat_torp_get_ref(h, fid)


# ── B8: MetaNebula ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(B8))
def test_each_b8_field_is_its_owned_kind(name):
    assert type(vars(MetaNebula)[name]) is B8[name]


def test_no_b8_name_is_in_the_dict_while_the_row_lives():
    neb = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 0.6)
    neb.AddNebulaSphere(1, 2, 3, 4)
    neb.SetupDamage(5, 6)
    neb.GetSeed()
    assert handle_of(neb) is not None
    for name in B8:
        assert name not in neb.__dict__, name  # owned-guard: asserts the row owns it (absent from __dict__)


@pytest.mark.parametrize("rowless", [False, True])
def test_get_nebula_spheres_is_a_list_equal_to_the_spheres_added(rowless):
    neb = App.MetaNebula_Create()
    if rowless:
        forget_row(neb)
    assert neb.GetNebulaSpheres() == []
    neb.AddNebulaSphere(10, 20.5, -30, 400)
    neb.AddNebulaSphere(1.25, 2, 3, 50.5)
    got = neb.GetNebulaSpheres()
    assert type(got) is list
    assert got == [(10.0, 20.5, -30.0, 400.0), (1.25, 2.0, 3.0, 50.5)]
    assert [_hex(*s) for s in got] == [_hex(10, 20.5, -30, 400),
                                       _hex(1.25, 2, 3, 50.5)]
    got.append("x")                             # a fresh list each call
    assert len(neb.GetNebulaSpheres()) == 2
    if not rowless:
        assert [_hex(*s) for s in
                _h.combat_dump(handle_of(neb))["spheres"]] == \
            [_hex(*s) for s in neb.GetNebulaSpheres()]


def test_two_off_main_sphere_adds_keep_both():
    """AddNebulaSphere is a whole write built from a read: off the main
    thread the second add reads the first one's queued write (§5.4)."""
    neb = App.MetaNebula_Create()

    def work():
        neb.AddNebulaSphere(1, 0, 0, 5)
        neb.AddNebulaSphere(2, 0, 0, 5)
    _off_main(work)
    assert neb.GetNebulaSpheres() == []         # main: the row, until drain
    nc.drain()
    assert neb.GetNebulaSpheres() == [(1.0, 0.0, 0.0, 5.0),
                                      (2.0, 0.0, 0.0, 5.0)]


@pytest.mark.parametrize("rowless", [False, True])
def test_the_seed_is_none_until_derived_from_the_first_centre(rowless):
    neb = App.MetaNebula_Create()
    if rowless:
        forget_row(neb)
    assert neb._seed is None
    neb.AddNebulaSphere(100, -50, 25, 10)
    neb.AddNebulaSphere(7, 7, 7, 1)
    assert neb._seed is None                    # still lazy
    seed = neb.GetSeed()
    assert seed == seed_for(100.0, -50.0, 25.0)
    assert _hex(*neb._seed) == _hex(*seed_for(100.0, -50.0, 25.0))
    assert neb.GetSeed() == seed                # written once
    if not rowless:
        assert _hex(*_h.combat_dump(handle_of(neb))["_seed"]) == \
            _hex(*seed)


def test_the_fbm_dials_read_float_tuples():
    neb = App.MetaNebula_Create()
    assert neb.GetFbmDials() == DEFAULT_FBM_DIALS
    neb.SetFbmDials(1, 2, 0.5)
    assert neb.GetFbmDials() == (1.0, 2.0, 0.5)
    assert all(type(x) is float for x in neb.GetFbmDials())


def test_one_argument_setup_damage_reads_zero_zero():
    neb = App.MetaNebula_Create()
    assert neb.GetDamage() == (0.0, 0.0)
    neb.SetupDamage(3, 4)
    assert neb.GetDamage() == (3.0, 4.0)
    assert all(type(x) is float for x in neb.GetDamage())
    neb.SetupDamage(1.0)                        # Multi6's one-argument form
    assert neb.GetDamage() == (0.0, 0.0)
    assert _h.combat_dump(handle_of(neb))["_damage"] == [0.0, 0.0]


@pytest.mark.parametrize("name, bad", [
    ("_spheres", [(1, 2, 3)]), ("_fbm", (1, 2)), ("_seed", "seed"),
    ("_damage", (1.0,))])
def test_a_refused_nebula_value_raises_and_is_counted(name, bad):
    neb = App.MetaNebula_Create()
    n = nc.setter_refusals().get(name, 0)
    with pytest.raises(TypeError):
        setattr(neb, name, bad)
    assert nc.setter_refusals().get(name, 0) == n + 1


def test_the_discharge_reads_a_none_damage_as_no_damage():
    """Task 5 review L1: `_damage = None` is accepted (OwnedOptTuple); the
    native tracker refuses that nebula (counted), and the host's hull
    discharge reads it as no damage instead of indexing None."""
    from engine import host_loop
    neb = App.MetaNebula_Create()
    neb.SetupDamage(3, 4)
    assert host_loop._nebula_clump_rate(neb) == 3.0
    neb._damage = None
    assert neb.GetDamage() is None
    assert host_loop._nebula_clump_rate(neb) == 0.0


def test_a_put_that_meets_a_stale_referent_leaves_the_torpedo_rowless():
    """Task 5 review L2: a new row whose `_target_ship` push meets a stale
    referent handle (a test bug: spec §8 item 6) is dropped before the
    `_StaleReferent` escapes, so no field reads the new row's defaults
    while the dict holds the real value: the torpedo stays row-less, every
    owned value in its dict (§5.1)."""
    target = App.ShipClass_Create("B7StaleReferent")
    t = Torpedo()                               # row-less: values in dict
    t.SetDamage(140.0)
    t.SetLifetime(9.0)
    t._target_ship = target
    _h.combat_unregister(handle_of(target))     # its handle: stale
    rows = _h.combat_torp_size()
    with pytest.raises(nc._StaleReferent):
        projectiles.register(t)
    assert "_k3_row" not in t.__dict__
    assert _h.combat_torp_size() == rows
    assert t.GetDamage() == 140.0 and t._ttl == 9.0
    assert t._target_ship is target
    for name in nc._TORP_OWNED:
        assert name in t.__dict__, name  # owned-guard: a row-less value
    projectiles._active.remove(t)
    native_set_handle(target, -1)


def test_a_stale_referent_put_raises_once_not_at_every_rebuild():
    """Task 5 re-review N-b: the torpedo L2 leaves row-less is not put
    again by every table rebuild (K3's and the render feed's,
    `_k3_table_current`), so `_StaleReferent` is raised once, as before
    L2. It stays row-less, every value in its dict, until the table is
    cleared (forget_rows, reset): then a rebuild tries again, and a target
    that is no longer stale gives it a row."""
    target = App.ShipClass_Create("B7StaleOnce")
    t = Torpedo()
    t.SetDamage(140.0)
    t._target_ship = target
    _h.combat_unregister(handle_of(target))     # its handle: stale
    with pytest.raises(nc._StaleReferent):
        projectiles.register(t)
    for _ in range(3):
        nc.torpedo_table_rebuild(projectiles._active)
        nc._k3_table_current()
    assert "_k3_row" not in t.__dict__
    assert t.GetDamage() == 140.0 and t._target_ship is target
    native_set_handle(target, -1)       # no row: the target is -2 now
    nc.torpedo_table_clear()
    nc.torpedo_table_rebuild(projectiles._active)
    assert "_k3_row" in t.__dict__
    assert t._target_ship is target and t.GetDamage() == 140.0


def test_the_off_main_read_skips_a_queued_write_the_drain_refuses():
    """Task 5 review N1: an off-main target write whose referent's handle
    is stale (a test bug, §8 item 6) is refused at the drain
    (_StaleReferent, logged), so the writing thread does not read it back
    either: it reads the row's target, as `_queued_view` skips a queued
    write the drain would refuse."""
    t = _fire()
    target = App.ShipClass_Create("B7RowTargetN1")
    stale = App.ShipClass_Create("B7StaleTargetN1")
    t._target_ship = target
    _h.combat_unregister(handle_of(stale))      # its handle: stale

    def work():
        t._target_ship = stale
        return t._target_ship
    got = {}
    _off_main(lambda: got.setdefault("t", work()))
    assert got["t"] is target
    nc.drain()                                  # refused there, logged
    assert t._target_ship is target
    native_set_handle(stale, -1)
