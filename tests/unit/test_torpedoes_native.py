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


# ── Threads ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("call", [
    lambda t: t.SetDamage(3.0),
    lambda t: t.SetTargetOffset(TGPoint3(1.0, 1.0, 1.0)),
    lambda t: t.SetGuidanceLifetime(1.0),
    lambda t: _h.torpedo_set_members(t, _age=1.0),
], ids=["SetDamage", "SetTargetOffset", "SetGuidanceLifetime", "raw"])
def test_an_off_main_torpedo_write_is_refused_first(call):
    t = Torpedo()
    before = {n: _member(t, n) for n in ("_damage", "_guidance_lifetime",
                                         "_age")}
    errors = []

    def run():
        try:
            call(t)
        except RuntimeError as e:
            errors.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert errors and "main thread" in str(errors[0])
    assert {n: _member(t, n) for n in before} == before
    assert t.GetTargetOffset() is None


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
    try:
        _h.effect_deliver_now(effect_queue.SPAWN, *ops)
    except Exception as e:      # noqa: BLE001 -- past the writes
        failure = e
    else:
        failure = None
    assert made, ("Create never ran", failure)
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
        assert errors and "main thread" in str(errors[0])
        assert "Torpedo.expire" in str(errors[0])   # expire's own check
        assert t in projectiles._active
        assert t.GetContainingSet() is pset
        assert projectiles.get_by_id(tid) is t
        projectiles.expire(t)                   # the main thread still can
        assert t not in projectiles._active
    finally:
        App.g_kSetManager.DeleteSet("ExpireOffMain")
