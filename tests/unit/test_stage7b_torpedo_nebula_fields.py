"""Stage 7b Task 5: the torpedo's config (B7, 8 fields, its K3 TABLE row)
and MetaNebula's (B8, 4 fields, its Object row) are C++-owned (native App
layer Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5.1, §5.2, §5.4, §8; our design).

Pinned here: with a table row the row is the only copy (no member name in
the torpedo's dict), without one the PARKED RECORD answers (C runtime
phase 2 Task 11c, native/src/host/torpedoes_native.h: the B7 descriptors
are deleted, the torpedo's members are its native record's); a target the
mirror cannot name reads back as itself, and so does an offset that is no
TGPoint3 (§5.1; the target SDK-forced by GetTargetID, Preprocessors.py:707);
the row's values are parked when the row is dropped (an attributed mount
key whose target lost its row included); a refused value raises and writes
nothing (off the main thread every write is refused:
tests/unit/test_torpedoes_native.py); MetaNebula's `GetNebulaSpheres` is a
list equal to the spheres added; its seed is None until derived;
one-argument `SetupDamage` reads (0.0, 0.0). The B8 descriptors are deleted
(T20 slice 20-NC): MetaNebula's four are its Object record's members, its
methods C (tests/unit/test_nebula_native.py), read and written here through
tests/helpers/obj_members.py. Boots nothing."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.math import TGPoint3
from engine.appc.nebula import DEFAULT_FBM_DIALS
from engine.appc.nebula_density import seed_for
from engine.appc.projectiles import Torpedo
from tests.helpers import obj_members
from tests.helpers.rowless import forget_row

#: B7: name -> the combat_torp_dump key.
TORP_FLOATS = {
    "_ttl": "ttl", "_guidance_lifetime": "guidance_lifetime",
    "_guidance_initial": "guidance_initial",
    "_max_angular_accel": "max_angular_accel", "_damage": "damage",
    "_damage_radius_factor": "damage_radius_factor"}
B7 = tuple(TORP_FLOATS) + ("_target_ship", "_target_offset")
#: B8: MetaNebula's four record members (their descriptors went with T20
#: slice 20-NC).
B8 = ("_spheres", "_fbm", "_seed", "_damage")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    _h.torpedo_table_rebuild(projectiles._active)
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

# (test_each_b7_field_is_its_owned_kind retired, Task 11c: no descriptor
# holds a torpedo member -- test_torpedoes_native.py::
# test_no_python_method_body_or_descriptor_is_left.)


def test_the_b7_fields_are_row_owned_with_a_row():
    t = _fire()
    t.SetLifetime(12.5)
    t.SetGuidanceLifetime(3.0)
    t.SetMaxAngularAccel(0.25)
    t.SetDamage(140)
    t.SetDamageRadiusFactor(0.2)
    target = App.ShipClass_Create("B7Target")
    _sm.put(t, _target_ship=target)
    t.SetTargetOffset(TGPoint3(1.5, -2.0, 0.375))
    for name in B7:
        assert name not in t.__dict__, name  # owned-guard: asserts the row owns it (absent from __dict__)
    d = _row(t)
    want = {"_ttl": 12.5, "_guidance_lifetime": 3.0,
            "_guidance_initial": 3.0, "_max_angular_accel": 0.25,
            "_damage": 140.0, "_damage_radius_factor": 0.2}
    for name, key in TORP_FLOATS.items():
        assert _hex(d[key]) == _hex(want[name]), name
        assert type(_sm.get(t, name)) is float
        assert _hex(_sm.get(t, name)) == _hex(want[name]), name
    assert d["target"] == handle_of(target)
    assert _sm.get(t, '_target_ship') is target
    assert t.GetTargetID() == target.GetObjID()
    off = _sm.get(t, '_target_offset')
    assert isinstance(off, TGPoint3) and _hex(off.x, off.y, off.z) == \
        _hex(1.5, -2.0, 0.375)
    assert _sm.get(t, '_target_offset') is not off          # a fresh point per read
    off.x = 99.0                                # editing it changes nothing
    assert _hex(_sm.get(t, '_target_offset').x) == _hex(1.5)
    t.SetTargetOffset(None)
    assert _sm.get(t, '_target_offset') is None and _row(t)["target_offset"] is None
    _sm.put(t, _target_ship=None)
    assert _sm.get(t, '_target_ship') is None and _row(t)["target"] == -1
    assert "_target_ship_keep" not in t.__dict__


def test_the_b7_fields_without_a_row_are_the_parked_records():
    t = Torpedo()                               # never registered: no row
    assert "_k3_row" not in t.__dict__
    t.SetLifetime(7)
    _sm.put(t, _damage=3)                       # a double, as the row holds it
    target = object()
    _sm.put(t, _target_ship=target)
    _sm.put(t, _target_offset="not a point")
    d = t.__dict__
    assert _sm.get(t, "_ttl") == 7.0
    assert _sm.get(t, "_damage") == 3.0 and type(_sm.get(t, "_damage")) is float
    for name in B7:
        assert name not in d, name  # owned-guard: the parked record holds it
    assert _sm.get(t, '_target_ship') is target
    assert _sm.get(t, '_target_offset') == "not a point"
    # The referents are kept (the parked record names none: -2).
    assert d["_target_ship_keep"] is target and d["_target_offset_keep"] == "not a point"
    # Registration moves them into the new row.
    projectiles.register(t)
    assert "_k3_row" in d
    for name in B7:
        assert name not in d, name  # owned-guard: asserts the row owns it (absent from __dict__)
    row = _row(t)
    assert _hex(row["ttl"]) == _hex(7.0) and _hex(row["damage"]) == _hex(3)
    assert row["target"] == nc.REF_UNREPRESENTABLE
    assert row["target_offset"] is None
    assert _sm.get(t, '_target_ship') is target and _sm.get(t, '_target_offset') == "not a point"


def test_a_target_the_mirror_cannot_name_reads_back_as_itself():
    """SDK-forced (§5.1; GetTargetID, Preprocessors.py:707, needs the
    object back): what the target write was given is what a read gives,
    even when the mirror cannot name it (the row holds -2)."""
    t = _fire()
    stranger = object()
    _sm.put(t, _target_ship=stranger)
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    assert _sm.get(t, '_target_ship') is stranger
    assert t.__dict__["_target_ship_keep"] is stranger


def test_a_target_whose_row_is_dropped_reads_back_as_itself():
    t = _fire()
    target = App.ShipClass_Create("B7Dropped")
    _sm.put(t, _target_ship=target)
    forget_row(target)
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    assert _sm.get(t, '_target_ship') is target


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
    _sm.put(t, _target_ship=target)
    t.SetTargetOffset(TGPoint3(0.0, 1.0, 0.0))
    t.SetLifetime(9.5)
    t.SetDamage(25.0)
    t.SetGuidanceLifetime(2.5)
    t.SetMaxAngularAccel(0.5)
    t.SetDamageRadiusFactor(0.75)
    projectiles.expire(t)
    d = t.__dict__
    assert "_k3_row" not in d
    assert _sm.get(t, "_target_ship") is target   # the parked record
    assert _hex(_sm.get(t, "_ttl"), _sm.get(t, "_damage")) == _hex(9.5, 25.0)
    p = _sm.get(t, "_target_offset")
    assert _hex(p.x, p.y, p.z) == _hex(0.0, 1.0, 0.0)
    assert _hex(_sm.get(t, "_guidance_lifetime"), _sm.get(t, "_guidance_initial"),
                _sm.get(t, "_max_angular_accel"),
                _sm.get(t, "_damage_radius_factor")) == _hex(2.5, 2.5, 0.5, 0.75)
    for name in B7:
        assert name not in d, name  # owned-guard: the parked record holds it


def test_forget_rows_hands_back_an_unnamed_target_and_offset():
    t = _fire()
    stranger, odd = object(), "odd"
    _sm.put(t, _target_ship=stranger)
    _sm.put(t, _target_offset=odd)
    nc.forget_rows()
    _h.combat_clear()
    assert "_k3_row" not in t.__dict__
    assert _sm.get(t, "_target_ship") is stranger   # the parked record
    assert _sm.get(t, "_target_offset") is odd


def test_an_attributed_key_whose_target_lost_its_row_hands_back_its_target():
    """The key's attributed target is the torpedo's own `_target_ship`: with
    the target's row freed under the torpedo (as a drained free does; the
    row keeps its attribution) both read -2, and a hand-back must read the
    key before `_target_ship` gives its keep up."""
    from engine.appc.subsystems import ShipSubsystem
    t = _fire()
    target = App.ShipClass_Create("B7Attributed")
    sub = ShipSubsystem("B7Mount")
    _sm.put(t, _target_ship=target)
    _sm.put(t, _mount_key=(target, 1.0, 2.0, 3.0, sub))
    assert _row(t)["mount_attributed"] == 1
    _popped = handle_of(target)
    native_set_handle(target, -1)
    _h.combat_unregister(_popped)
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    assert _row(t)["mount_attributed"] == 1
    assert _sm.get(t, '_target_ship') is target
    assert _sm.get(t, '_mount_key')[0] is target
    projectiles.expire(t)
    assert "_k3_row" not in t.__dict__
    assert _sm.get(t, "_mount_key")[0] is target    # the parked record
    assert _sm.get(t, "_target_ship") is target


# (test_an_attributed_key_read_off_main_names_the_rows_target retired, Task
# 11c: an off-main torpedo write is refused, nothing queued --
# test_torpedoes_native.py::test_an_off_main_torpedo_write_is_refused_first.)


@pytest.mark.parametrize("name, bad", [
    ("_ttl", "60"), ("_damage", None), ("_guidance_lifetime", 1 << 1100),
    ("_age", "old"), ("_last_seen_target_pos", 3), ("_velocity", None),
    ("_mount_key", "key")])
def test_a_refused_torpedo_value_raises_and_writes_nothing(name, bad):
    """§5.2, every torpedo member (the record's raw write checks first; the
    deleted descriptors' `setter_refusals` count went with them)."""
    t = _fire()
    before_row = _row(t)
    with pytest.raises(TypeError):
        _sm.put(t, **{name: bad})
    assert _row(t) == before_row
    assert name not in t.__dict__  # owned-guard: asserts nothing was written


def test_a_point_offset_the_row_cannot_hold_is_refused():
    t = _fire()
    p = TGPoint3(1.0, 2.0, 3.0)
    p.x = "x"                       # a slot with no check of its own
    with pytest.raises(TypeError):
        _sm.put(t, _target_offset=p)
    assert _sm.get(t, '_target_offset') is None


# (test_an_off_main_write_is_read_back_by_its_thread_before_the_drain and
# test_the_off_main_read_hands_out_a_copy_of_a_queued_point retired, Task
# 11c: an off-main torpedo write is refused, nothing queued --
# test_torpedoes_native.py::test_an_off_main_torpedo_write_is_refused_first.)


def test_the_torpedo_ref_binding_reads_the_row():
    """The torpedo row's `_target_ship`, read through the test-only table
    dump (T20 slice 20-G5b: the field-id read combat_torp_get_ref, and its
    refusal of a field that is no ref, went with the generic path)."""
    t = _fire()
    target = App.ShipClass_Create("B7Binding")
    h = t.__dict__["_k3_row"]
    assert _h.combat_torp_dump(h)["target"] == -1
    _sm.put(t, _target_ship=target)
    assert _h.combat_torp_dump(h)["target"] == handle_of(target)
    forget_row(target)                  # the wipe: a new torpedo row too
    h = t.__dict__["_k3_row"]
    assert _h.combat_torp_dump(h)["target"] == nc.REF_UNREPRESENTABLE
    projectiles.expire(t)
    with pytest.raises(ValueError):
        _h.combat_torp_dump(h)


# ── B8: MetaNebula ───────────────────────────────────────────────────────────

# (test_each_b8_field_is_its_owned_kind retired, T20 slice 20-NC: no
# descriptor holds a B8 member -- test_nebula_native.py::
# test_no_member_is_a_descriptor_or_an_attribute.)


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


def test_an_off_main_sphere_add_is_refused():
    """T20 slice 20-NC (Ruling T20-3 / AB-2): AddNebulaSphere is a C write
    of the record, THE MAIN-THREAD RULE first: off the main thread the
    first add raises RuntimeError, nothing is written and nothing queued
    (the deleted descriptor queued it; the second add read the first's
    queued write). No engine thread adds spheres."""
    neb = App.MetaNebula_Create()
    errs = []

    def work():
        try:
            neb.AddNebulaSphere(1, 0, 0, 5)
        except RuntimeError as e:
            errs.append(e)
            return
        neb.AddNebulaSphere(2, 0, 0, 5)
    _off_main(work)
    assert len(errs) == 1 and "main thread" in str(errs[0])
    assert neb.GetNebulaSpheres() == []
    assert _h.offmain_pending() == []
    nc.drain()
    assert neb.GetNebulaSpheres() == []


@pytest.mark.parametrize("rowless", [False, True])
def test_the_seed_is_none_until_derived_from_the_first_centre(rowless):
    neb = App.MetaNebula_Create()
    if rowless:
        forget_row(neb)
    assert obj_members.get(neb, "_seed") is None
    neb.AddNebulaSphere(100, -50, 25, 10)
    neb.AddNebulaSphere(7, 7, 7, 1)
    assert obj_members.get(neb, "_seed") is None    # still lazy
    seed = neb.GetSeed()
    assert seed == seed_for(100.0, -50.0, 25.0)
    assert _hex(*obj_members.get(neb, "_seed")) == \
        _hex(*seed_for(100.0, -50.0, 25.0))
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
    """The record's test-only raw write validates as the deleted
    descriptors did (T20 slice 20-NC), counted under the name."""
    neb = App.MetaNebula_Create()
    n = _h.setter_refusals().get(name, 0)
    with pytest.raises(TypeError):
        obj_members.put(neb, **{name: bad})
    assert _h.setter_refusals().get(name, 0) == n + 1
    assert name not in neb.__dict__


def test_the_discharge_reads_a_none_damage_as_no_damage():
    """Task 5 review L1: `_damage = None` is accepted (the record's empty
    damage since T20 slice 20-NC); the native tracker refuses that nebula
    (counted), and the host's hull discharge reads it as no damage instead
    of indexing None."""
    from engine import host_loop
    neb = App.MetaNebula_Create()
    neb.SetupDamage(3, 4)
    assert host_loop._nebula_clump_rate(neb) == 3.0
    obj_members.put(neb, _damage=None)
    assert neb.GetDamage() is None
    assert host_loop._nebula_clump_rate(neb) == 0.0


def test_a_put_that_meets_a_stale_referent_leaves_the_torpedo_rowless():
    """Task 5 review L2: a new row whose `_target_ship` push meets a stale
    referent handle (a test bug: spec §8 item 6) is dropped before the
    `TorpedoStaleReferent` escapes, nothing moved: the torpedo stays
    row-less, every value in its parked record (§5.1; Task 11c)."""
    target = App.ShipClass_Create("B7StaleReferent")
    t = Torpedo()                               # row-less: the parked record
    t.SetDamage(140.0)
    t.SetLifetime(9.0)
    _sm.put(t, _target_ship=target)
    _h.combat_unregister(handle_of(target))     # its handle: stale
    rows = _h.combat_torp_size()
    with pytest.raises(_h.TorpedoStaleReferent):
        projectiles.register(t)
    assert "_k3_row" not in t.__dict__
    assert _h.combat_torp_size() == rows
    assert t.GetDamage() == 140.0 and _sm.get(t, '_ttl') == 9.0
    assert _sm.get(t, '_target_ship') is target
    for name in B7:
        assert name not in t.__dict__, name  # owned-guard: the parked record holds it
    projectiles._active.remove(t)
    native_set_handle(target, -1)


def test_a_stale_referent_put_raises_once_not_at_every_rebuild():
    """Task 5 re-review N-b: the torpedo L2 leaves row-less is not put again
    by every table rebuild (K3's and the render feed's,
    `torpedo_table_current`), so `TorpedoStaleReferent` is raised once, as
    before L2. It stays row-less, every value in its dict, until the table
    is cleared (forget_rows, reset): then a rebuild tries again, and a
    target that is no longer stale gives it a row."""
    target = App.ShipClass_Create("B7StaleOnce")
    t = Torpedo()
    t.SetDamage(140.0)
    _sm.put(t, _target_ship=target)
    _h.combat_unregister(handle_of(target))     # its handle: stale
    with pytest.raises(_h.TorpedoStaleReferent):
        projectiles.register(t)
    for _ in range(3):
        _h.torpedo_table_rebuild(projectiles._active)
        _h.torpedo_table_current()
    assert "_k3_row" not in t.__dict__
    assert t.GetDamage() == 140.0 and _sm.get(t, '_target_ship') is target
    native_set_handle(target, -1)       # no row: the target is -2 now
    nc.torpedo_table_clear()
    _h.torpedo_table_rebuild(projectiles._active)
    assert "_k3_row" in t.__dict__
    assert _sm.get(t, '_target_ship') is target and t.GetDamage() == 140.0


# (test_the_off_main_read_skips_a_queued_write_the_drain_refuses retired,
# Task 11c: an off-main torpedo write is refused, nothing queued --
# test_torpedoes_native.py::test_an_off_main_torpedo_write_is_refused_first.)
