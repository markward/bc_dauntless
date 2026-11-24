"""The torpedo is a native kind (C runtime phase 2 Task 11c slice 1;
native/src/host/torpedoes_native.h, methods/projectile.def; spec docs/
superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md §10,
Review Focus 4).

Pins: every Torpedo App method is a C method over the torpedo's record --
its K3 table row while it has one, else THE PARKED TORPEDO RECORD on its
native base -- and no descriptor or attribute holds a member; the record
moves whole between the two (park / unpark); the launch (SPAWN) writes the
record, never an attribute; registration and the set join are C, in
today's order; an off-main record write is refused, nothing written; a
patch of a Torpedo method reaches Python callers only.
"""
import threading
import types

import pytest

import App

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.math import TGPoint3
from engine.appc.projectiles import Torpedo


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    projectiles.reset()
    yield
    projectiles.reset()
    nc.reset()


@pytest.fixture
def live():
    """The mirror live, with a clean (rebuilt) torpedo table."""
    nc.configure({})
    nc.torpedo_table_rebuild(projectiles._active)
    yield
    nc.reset()


def _member(t, name):
    return _h.torpedo_member(t, name)


# ── The surface is C ────────────────────────────────────────────────────────

def test_every_table_method_is_a_c_method():
    names = {n for n, _id in _h.method_table("Torpedo")}
    assert {"SetDamage", "GetDamage", "SetTargetOffset", "GetTargetOffset",
            "SetDamageRadiusFactor", "GetDamageRadiusFactor",
            "SetGuidanceLifetime", "SetLifetime", "SetMaxAngularAccel",
            "SetNetType", "GetVelocityTG", "CreateTorpedoModel",
            "CreateDisruptorModel", "SetRadius", "GetTargetID",
            "_set_launch_offset"} <= names
    for name in names:
        assert not isinstance(Torpedo.__dict__[name], types.FunctionType), name


def test_no_python_method_body_or_descriptor_is_left():
    py = {n for n, v in vars(Torpedo).items()
          if isinstance(v, (types.FunctionType, property))
          and not getattr(v, "_dauntless_app_stub", False)}
    assert py <= {"__init__"}, sorted(py)
    for name in ("_age", "_velocity", "_ttl", "_guidance_lifetime",
                 "_guidance_initial", "_max_angular_accel", "_target_ship",
                 "_target_offset", "_last_seen_target_pos",
                 "_last_target_vel", "_mount_key", "_damage",
                 "_damage_radius_factor", "_source_ship", "_containing_set",
                 "_radius"):
        assert name not in vars(Torpedo), name
    for name in ("OwnedTorpFloat", "OwnedTorpPoint", "OwnedMountKey",
                 "OwnedTorpRef", "OwnedTorpOffset", "push_torpedo_field"):
        assert not hasattr(nc, name), name
    assert not hasattr(projectiles, "_TorpVelocity")


def test_register_and_the_set_join_are_c():
    assert projectiles.register is _h.torpedo_register
    for name in ("_join_source_set", "_post_set_transition"):
        assert not hasattr(projectiles, name), name


# ── The record: parked while row-less, the row's while it has one ─────────

def test_a_rowless_torpedo_answers_from_its_parked_record():
    t = Torpedo()
    assert _member(t, "_ttl") == 60.0
    assert _member(t, "_guidance_lifetime") == 4.0
    assert _member(t, "_max_angular_accel") == 0.125
    assert _member(t, "_target_ship") is None
    t.SetDamage(12)
    t.SetDamageRadiusFactor(0.5)
    t.SetLifetime(9)
    assert t.GetDamage() == 12.0 and type(t.GetDamage()) is float
    assert t.GetDamageRadiusFactor() == 0.5
    assert _member(t, "_ttl") == 9.0
    assert "_damage" not in t.__dict__ and "_ttl" not in t.__dict__  # owned-guard: none in the dict


def test_the_record_moves_into_the_row_and_back(live):
    t = Torpedo()
    t.SetDamage(7.5)
    t.SetGuidanceLifetime(3.0)
    t.SetTargetOffset(TGPoint3(1.0, 2.0, 3.0))
    projectiles._active.append(t)
    h = t.__dict__["_k3_row"]
    row = _h.combat_torp_dump(h)
    assert row["damage"] == 7.5
    assert row["guidance_lifetime"] == 3.0
    assert row["target_offset"] == (1.0, 2.0, 3.0)
    # The row is the only copy: a write is the row's at once.
    t.SetDamage(9.0)
    assert _h.combat_torp_dump(h)["damage"] == 9.0
    projectiles._active.remove(t)
    assert "_k3_row" not in t.__dict__
    # Parked again, every value kept.
    assert t.GetDamage() == 9.0
    o = t.GetTargetOffset()
    assert (o.x, o.y, o.z) == (1.0, 2.0, 3.0)
    assert _member(t, "_guidance_lifetime") == 3.0


def test_a_target_the_mirror_cannot_name_reads_back_as_itself(live):
    class _NoRow:
        pass
    target = _NoRow()
    t = Torpedo()
    _h.torpedo_set_members(t, _target_ship=target)
    projectiles._active.append(t)
    assert _member(t, "_target_ship") is target
    projectiles._active.remove(t)
    assert _member(t, "_target_ship") is target


def test_a_value_the_record_cannot_hold_is_refused_nothing_written():
    t = Torpedo()
    with pytest.raises(TypeError):
        _h.torpedo_set_members(t, _ttl="long")
    with pytest.raises(TypeError):
        _h.torpedo_set_members(t, _last_seen_target_pos=(1, 2, 3))
    assert _member(t, "_ttl") == 60.0
    assert _member(t, "_last_seen_target_pos") is None


def test_get_velocity_tg_is_a_fresh_copy():
    t = Torpedo()
    _h.torpedo_set_members(t, _velocity=TGPoint3(1.0, 0.0, 0.0))
    v = t.GetVelocityTG()
    v.x = 99.0
    assert t.GetVelocityTG().x == 1.0


class _Duck:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _DuckNoZ:
    x = y = 1.0


@pytest.mark.parametrize("live_row", [False, True], ids=["parked", "row"])
def test_set_velocity_lands_where_get_velocity_tg_reads(live_row, request):
    """A4 F2: Torpedo.SetVelocity (BC's PhysicsObjectClass surface; SDK
    MissionLib.FireTorpFromPlacement / FireTorpFromPoint) was a stub that
    wrote nothing. It writes the torpedo record, which GetVelocityTG and
    the K3 row read, and converts as a ship's SetVelocity does: a duck point
    and int / bool / numeric-string components are taken."""
    if live_row:
        request.getfixturevalue("live")
    t = Torpedo()
    if live_row:
        projectiles._active.append(t)
    t.SetVelocity(TGPoint3(1.0, -2.0, 3.5))
    v = t.GetVelocityTG()
    assert (v.x, v.y, v.z) == (1.0, -2.0, 3.5)
    if live_row:
        assert _h.combat_torp_dump(t.__dict__["_k3_row"])["vel"] == (1.0, -2.0, 3.5)
    t.SetVelocity(_Duck(1, True, "2.5"))
    v = t.GetVelocityTG()
    assert (v.x, v.y, v.z) == (1.0, 1.0, 2.5)
    assert all(type(c) is float for c in (v.x, v.y, v.z))
    if live_row:
        projectiles._active.remove(t)
        v = t.GetVelocityTG()
        assert (v.x, v.y, v.z) == (1.0, 1.0, 2.5)


@pytest.mark.parametrize("bad, exc", [
    ((1.0, 2.0, 3.0), AttributeError),
    (None, AttributeError),
    (5, AttributeError),
    (_DuckNoZ(), AttributeError),
    (_Duck(1.0, "x", 0.0), ValueError),
], ids=["tuple", "None", "int", "duck-no-z", "bad-component"])
def test_set_velocity_refuses_what_a_ship_refuses(bad, exc):
    t = Torpedo()
    t.SetVelocity(TGPoint3(4.0, 5.0, 6.0))
    with pytest.raises(exc):
        t.SetVelocity(bad)
    v = t.GetVelocityTG()
    assert (v.x, v.y, v.z) == (4.0, 5.0, 6.0)
    # The ship's SetVelocity refuses the same value with the same type.
    from engine.appc.ships import ShipClass_Create
    with pytest.raises(exc):
        ShipClass_Create("Galaxy").SetVelocity(bad)


# ── Threads ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("call", [
    lambda t: t.SetDamage(3.0),
    lambda t: t.SetTargetOffset(TGPoint3(1.0, 1.0, 1.0)),
    lambda t: t.SetGuidanceLifetime(1.0),
    lambda t: _h.torpedo_set_members(t, _age=1.0),
    lambda t: t.SetVelocity(TGPoint3(1.0, 1.0, 1.0)),
    lambda t: t.SetVelocity(None),
], ids=["SetDamage", "SetTargetOffset", "SetGuidanceLifetime", "raw",
        "SetVelocity", "SetVelocity-bad-value"])
def test_an_off_main_torpedo_write_is_refused_first(call, request):
    t = Torpedo()
    before = {n: _member(t, n) for n in ("_damage", "_guidance_lifetime",
                                         "_age")}
    before_v = t.GetVelocityTG()
    errors = []

    def run():
        try:
            call(t)
        except RuntimeError as e:
            errors.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    # The entry's own thread refusal: its name leads the message.
    entry = {"raw": "torpedo_set_members",
             "SetVelocity-bad-value": "SetVelocity"}.get(
                 request.node.callspec.id, request.node.callspec.id)
    assert str(errors[0]).startswith("Torpedo.%s:" % entry), errors[0]
    assert {n: _member(t, n) for n in before} == before
    assert t.GetTargetOffset() is None
    v = t.GetVelocityTG()
    assert (v.x, v.y, v.z) == (before_v.x, before_v.y, before_v.z)


# ── Native callers ignore a patch ─────────────────────────────────────────

def test_a_patched_torpedo_method_reaches_python_callers_only(monkeypatch):
    t = Torpedo()
    monkeypatch.setattr(Torpedo, "GetDamage", lambda self: -1.0)
    t.SetDamage(4.0)
    assert t.GetDamage() == -1.0
    assert _member(t, "_damage") == 4.0


def test_spawn_writes_the_record_never_an_attribute(monkeypatch):
    """The C SPAWN body's fire-time writes are the record's: a Torpedo
    subclass whose launch-offset method and source/target attributes are
    traps sees none of them."""
    hits = []

    class Trap(Torpedo):
        def _set_launch_offset(self, off):
            hits.append("offset")

        def __setattr__(self, name, value):
            if name in ("_source_ship", "_target_ship", "_velocity",
                        "_damage_radius_factor", "_damage"):
                hits.append(name)
            super().__setattr__(name, value)
    monkeypatch.setattr(projectiles, "Torpedo", Trap)
    made = []

    class Mod:
        @staticmethod
        def Create(torp):
            made.append(torp)
            torp.SetDamage(2.0)

        @staticmethod
        def GetLaunchSound():
            return ""
    ship = Torpedo()   # any ObjectClass with no set: the launch joins none
    from engine.appc import effect_queue
    ops = (None, 0, ship, None, Mod, ship, 1.0, 2.0, 3.0, True, 4.0, 5.0,
           6.0, True, 0.5, 0.5, 0.5, 0.25, 1.0, 0.0)
    monkeypatch.setattr("engine.appc.weapon_subsystems.TorpedoTube",
                        object, raising=False)
    # The launch completes: an error past the writes is a failure, never
    # swallowed (checkpoint A sweep A4, m3).
    _h.effect_deliver_now(effect_queue.SPAWN, *ops)
    assert made, "Create never ran"
    torp = made[0]
    assert hits == [], hits
    assert _member(torp, "_source_ship") is ship
    assert _member(torp, "_target_ship") is ship
    assert _member(torp, "_damage_radius_factor") == 0.25
    v = _member(torp, "_velocity")
    assert (v.x, v.y, v.z) == (4.0, 5.0, 6.0)
    o = torp.GetTargetOffset()
    assert (o.x, o.y, o.z) == (0.5, 0.5, 0.5)


def test_an_off_main_expire_is_refused_first():
    """projectiles.expire (the C torpedo_expire) writes the registry, the
    set and the ids: off the main thread it is refused FIRST (RuntimeError,
    the header's main-thread rule; ruling T11-R1 b), nothing written -- the
    torpedo still in flight, in its set, its id still resolving."""
    nc.configure({})
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "ExpireOffMain")
    try:
        t = Torpedo()
        projectiles.register(t, pset)
        tid = t.GetObjID()
        errors = []

        def run():
            try:
                projectiles.expire(t)
            except RuntimeError as e:
                errors.append(e)
        th = threading.Thread(target=run)
        th.start()
        th.join()
        assert len(errors) == 1 and type(errors[0]) is RuntimeError
        # expire's own check: its entry name leads the message.
        assert str(errors[0]).startswith("Torpedo.expire"), errors[0]
        assert t in projectiles._active
        assert t.GetContainingSet() is pset
        assert projectiles.get_by_id(tid) is t
        projectiles.expire(t)                   # the main thread still can
        assert t not in projectiles._active
    finally:
        App.g_kSetManager.DeleteSet("ExpireOffMain")


# ── The record is fetched again after a conversion (A9a item 2) ─────────────

class _Hooked(float):
    """A float whose conversion / compare first runs `hook()` once."""

    def __new__(cls, value, hook):
        self = float.__new__(cls, value)
        self.hook = hook
        return self

    def _run(self):
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()

    def __float__(self):
        self._run()
        return float.__float__(self)

    def __eq__(self, other):
        self._run()
        return float.__eq__(self, other)

    __hash__ = float.__hash__


@pytest.mark.parametrize("write", [
    lambda t, v: t.SetDamage(v),
    lambda t, v: _h.torpedo_set_members(t, _damage=v),
], ids=["SetDamage", "set_members"])
def test_a_float_write_lands_in_the_row_its_conversion_registered(live, write):
    """float(v) / v's compare registers the torpedo: its parked record is
    deleted and a row made. The write goes to the row (the record is
    fetched again after the conversion), never the freed parked record."""
    t = Torpedo()
    write(t, _Hooked(9.0, lambda: projectiles._active.append(t)))
    assert _h.combat_torp_dump(t.__dict__["_k3_row"])["damage"] == 9.0


@pytest.mark.parametrize("write", [
    lambda t, v: t.SetDamage(v),
    lambda t, v: _h.torpedo_set_members(t, _damage=v),
], ids=["SetDamage", "set_members"])
def test_a_float_write_lands_in_the_record_its_conversion_parked(live, write):
    """The other way: the conversion takes the row back; the write lands in
    the parked record (it raised ValueError for the stale row)."""
    t = Torpedo()
    projectiles._active.append(t)
    write(t, _Hooked(9.0, lambda: projectiles._active.remove(t)))
    assert "_k3_row" not in t.__dict__
    assert t.GetDamage() == 9.0


def test_guidance_lifetime_lands_in_the_row_its_conversion_registered(live):
    t = Torpedo()
    t.SetGuidanceLifetime(_Hooked(7.25, lambda: projectiles._active.append(t)))
    row = _h.combat_torp_dump(t.__dict__["_k3_row"])
    assert (row["guidance_lifetime"], row["guidance_initial"]) == (7.25, 7.25)


def test_a_point_write_lands_in_the_row_its_component_registered(live):
    t = Torpedo()
    p = TGPoint3(1.0, 2.0, 3.0)
    p.z = _Hooked(3.0, lambda: projectiles._active.append(t))
    _h.torpedo_set_members(t, _target_offset=p)
    row = _h.combat_torp_dump(t.__dict__["_k3_row"])
    assert row["target_offset"] == (1.0, 2.0, 3.0)


def test_a_mount_key_list_emptied_by_its_number_check_is_still_written(live):
    """The key's items are read from a private copy: a number check that
    empties the caller's list changes nothing written."""
    t = Torpedo()
    key = [None, 1.0, 2.0, 3.0, None]
    key[2] = _Hooked(2.0, key.clear)
    _h.torpedo_set_members(t, _mount_key=key)
    assert key == []
    assert _member(t, "_mount_key") == (None, 1.0, 2.0, 3.0, None)


# ── The mount keep is the private tuple (A9a fix round 1, I1) ───────────────

class _HostileKey(list):
    """A mount key whose item read runs `hook()` (and counts the reads)."""

    hook = None
    reads = 0

    def __getitem__(self, i):
        type(self).reads += 1
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        return list.__getitem__(self, i)


class _NoRowTarget:
    """A mount target the mirror cannot name (it is read from the keep)."""


@pytest.fixture
def hostile_key():
    _HostileKey.reads = 0
    yield _HostileKey
    _HostileKey.reads = 0


def test_a_parked_mount_key_read_runs_no_item_read_of_the_callers_list(live, hostile_key):
    """The keep is the private tuple write_member built, never the caller's
    list: a parked read (every referent comes from the keep) runs none of
    its `__getitem__`, so nothing can register the torpedo (and free the
    parked record) under the read."""
    t = Torpedo()
    target = _NoRowTarget()
    key = hostile_key([target, 1.0, 2.0, 3.0, None])
    key.hook = lambda: projectiles._active.append(t)
    _h.torpedo_set_members(t, _mount_key=key)
    assert type(t.__dict__["_mount_key_keep"]) is tuple
    got = _member(t, "_mount_key")
    assert hostile_key.reads == 0
    assert "_k3_row" not in t.__dict__
    assert got == (target, 1.0, 2.0, 3.0, None) and got[0] is target


def test_a_rows_mount_key_read_runs_no_item_read_that_could_move_the_row(live, hostile_key):
    """The same for a table row whose mount target the mirror cannot name:
    an item read that grew the torpedo table would move the row under it."""
    t = Torpedo()
    projectiles._active.append(t)
    target = _NoRowTarget()
    others = []
    key = hostile_key([target, 4.0, 5.0, 6.0, None])

    def _grow():
        for _ in range(4096):
            o = Torpedo()
            others.append(o)
            projectiles._active.append(o)
    key.hook = _grow
    _h.torpedo_set_members(t, _mount_key=key)
    got = _member(t, "_mount_key")
    assert hostile_key.reads == 0 and others == []
    assert got == (target, 4.0, 5.0, 6.0, None) and got[0] is target


def test_parking_a_row_runs_no_item_read_of_the_mount_key(live, hostile_key):
    """park reads the mount key before it copies the row: no item read of
    the caller's list runs there either."""
    t = Torpedo()
    projectiles._active.append(t)
    target = _NoRowTarget()
    others = []
    key = hostile_key([target, 7.0, 8.0, 9.0, None])

    def _grow():
        for _ in range(4096):
            o = Torpedo()
            others.append(o)
            projectiles._active.append(o)
    key.hook = _grow
    _h.torpedo_set_members(t, _mount_key=key)
    projectiles._active.remove(t)
    assert hostile_key.reads == 0 and others == []
    assert "_k3_row" not in t.__dict__
    got = _member(t, "_mount_key")
    assert got == (target, 7.0, 8.0, 9.0, None) and got[0] is target


def test_a_poked_mount_keep_that_is_no_tuple_is_read_as_no_referent(live, hostile_key):
    """Only C writes the keep, and only a tuple. Something else poked into
    the dict is never asked for an item (no Python under the record)."""
    t = Torpedo()
    target = _NoRowTarget()
    _h.torpedo_set_members(t, _mount_key=(target, 1.0, 2.0, 3.0, None))
    key = hostile_key([target, 1.0, 2.0, 3.0, None])
    key.hook = lambda: projectiles._active.append(t)
    t.__dict__["_mount_key_keep"] = key
    got = _member(t, "_mount_key")
    assert hostile_key.reads == 0
    assert got == (None, 1.0, 2.0, 3.0, None)


# ── A point is a TGPoint3 by its REAL type (checkpoint A sweep A9c, F3) ─────

class _ClaimsPoint:
    """No TGPoint3: only its `__class__` says so."""

    x, y, z = 7.0, 8.0, 9.0
    __class__ = property(lambda self: TGPoint3)


def test_a_torpedo_point_member_asks_the_values_real_type():
    fake = _ClaimsPoint()
    assert isinstance(fake, TGPoint3)                # the claim
    t = Torpedo()
    with pytest.raises(TypeError):
        _h.torpedo_set_members(t, _velocity=fake)
    with pytest.raises(TypeError):
        _h.torpedo_set_members(t, _last_seen_target_pos=fake)
    # SetTargetOffset: a copy of a TGPoint3, else None.
    t.SetTargetOffset(TGPoint3(1.0, 2.0, 3.0))
    t.SetTargetOffset(fake)
    assert t.GetTargetOffset() is None
    # An offset member that is no TGPoint3 is kept and read back as itself,
    # never copied as a vector.
    _h.torpedo_set_members(t, _target_offset=fake)
    assert _member(t, "_target_offset") is fake
    # The control: a real point is copied.
    _h.torpedo_set_members(t, _velocity=TGPoint3(7.0, 8.0, 9.0))
    v = _member(t, "_velocity")
    assert (v.x, v.y, v.z) == (7.0, 8.0, 9.0)
