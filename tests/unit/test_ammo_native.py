"""The torpedo ammo type is native (C runtime phase 2 Task 11c slice 3;
native/src/host/ammo_native.h, methods/weapon.def).

Pins: every TorpedoAmmoType App method is a C method over the ammo type's
record -- its Ammo row while it has one, else THE PARKED AMMO RECORD on its
native base -- and no descriptor or attribute holds a count; the record
moves whole between the two (park / unpark); an off-main record write is
refused, nothing written; a patch of a method reaches Python callers only.
"""
import builtins
import threading
import types

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from tests.helpers.launch_states import LAUNCH_CACHED, LAUNCH_UNRESOLVED
from tests.helpers.rowless import forget_row

TorpedoAmmoType = ws.TorpedoAmmoType


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _member(a, name):
    return _h.ammo_member(a, name)


# ── The surface is C ────────────────────────────────────────────────────────

def test_every_table_method_is_a_c_method():
    names = {n for n, _id in _h.method_table("TorpedoAmmoType")}
    assert {"GetAmmoName", "GetMaxTorpedoes", "SetMaxTorpedoes",
            "GetTorpedoScript", "SetTorpedoScript", "GetAvailable",
            "SetAvailable", "AddAvailable", "GetLaunchSpeed",
            "GetPowerCost"} <= names
    for name in names:
        assert not isinstance(TorpedoAmmoType.__dict__[name],
                              types.FunctionType), name


def test_no_python_method_body_or_descriptor_is_left():
    py = {n for n, v in vars(TorpedoAmmoType).items()
          if isinstance(v, types.FunctionType)
          and not getattr(v, "_dauntless_app_stub", False)}
    assert py <= {"__init__", "__repr__"}, sorted(py)
    for name in ("_unlimited", "_available", "_max_torpedoes"):
        assert name not in vars(TorpedoAmmoType), name


# ── The record ────────────────────────────────────────────────────────────

def test_the_counts_are_the_rows_and_park_with_it():
    a = TorpedoAmmoType("Photon", max_torpedoes=4)
    assert _h.handle_of(a) is not None
    assert (a.GetMaxTorpedoes(), a.GetAvailable()) == (4, 4)
    assert _member(a, "_unlimited") is False
    a.AddAvailable(-1)
    assert _h.combat_dump(_h.handle_of(a))["_available"] == 3
    forget_row(a)
    assert _h.handle_of(a) is None
    assert (a.GetMaxTorpedoes(), a.GetAvailable()) == (4, 3)  # parked
    a.SetAvailable(1)
    nc.register(a, "Ammo")
    assert _h.combat_dump(_h.handle_of(a))["_available"] == 1  # unparked
    assert a.GetAvailable() == 1
    for name in ("_unlimited", "_available", "_max_torpedoes"):
        assert name not in a.__dict__, name  # owned-guard: none in the dict


def test_a_rowless_type_answers_from_its_parked_record():
    a = TorpedoAmmoType("Quantum")
    forget_row(a)
    assert _h.handle_of(a) is None
    assert _member(a, "_unlimited") is True
    a.AddAvailable(5)                # unlimited: a no-op
    assert a.GetAvailable() == 0
    a.SetMaxTorpedoes(2)
    assert _member(a, "_unlimited") is False and a.GetMaxTorpedoes() == 2
    a.AddAvailable(5)
    assert a.GetAvailable() == 2


def test_an_off_main_count_write_is_refused_first():
    a = TorpedoAmmoType("Photon", max_torpedoes=4)
    errors = []

    def run():
        for call in (lambda: a.SetAvailable(1), lambda: a.AddAvailable(-1),
                     lambda: a.SetMaxTorpedoes(1),
                     lambda: _h.ammo_set_members(a, _available=0)):
            try:
                call()
            except RuntimeError as e:
                errors.append(str(e))
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert len(errors) == 4 and all("main thread" in e for e in errors)
    assert (a.GetMaxTorpedoes(), a.GetAvailable()) == (4, 4)


def test_a_patched_ammo_method_reaches_python_callers_only(monkeypatch):
    """The C fire gate reads the record's finite flag, never a patched or
    instance attribute."""
    a = TorpedoAmmoType("Photon", max_torpedoes=0)
    monkeypatch.setattr(TorpedoAmmoType, "GetAvailable", lambda self: 99)
    assert a.GetAvailable() == 99
    assert _member(a, "_available") == 0


def test_an_off_main_script_write_is_refused_first():
    """SetTorpedoScript writes the type's slot and pushes its launch: off the
    main thread it is refused FIRST (RuntimeError; ruling T11-R1 b), the
    script unchanged and nothing pushed."""
    a = TorpedoAmmoType("Photon", max_torpedoes=4)
    a.SetTorpedoScript("Tactical.Projectiles.PhotonTorpedo")
    errors = []

    def run():
        try:
            a.SetTorpedoScript("Tactical.Projectiles.QuantumTorpedo")
        except RuntimeError as e:
            errors.append(str(e))
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert errors and "main thread" in errors[0]
    assert a.GetTorpedoScript() == "Tactical.Projectiles.PhotonTorpedo"


@pytest.mark.parametrize("method", ["SetMaxTorpedoes", "SetAvailable",
                                    "AddAvailable"])
def test_an_off_main_bad_value_is_refused_before_its_conversion(method):
    """THE MAIN-THREAD RULE first (fix round 2; T11-R3 extended): off the
    main thread a count writer refuses before it converts its value
    (RuntimeError, not the value's TypeError), nothing written; on the main
    thread the bad value still raises its own TypeError."""
    a = TorpedoAmmoType("Photon", max_torpedoes=4)
    errors = []

    def run():
        try:
            getattr(a, method)(None)        # int(None): a TypeError
        except Exception as e:
            errors.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert method in str(errors[0]) and "main thread" in str(errors[0])
    assert (a.GetMaxTorpedoes(), a.GetAvailable()) == (4, 4)
    with pytest.raises(TypeError):
        getattr(a, method)(None)
    assert (a.GetMaxTorpedoes(), a.GetAvailable()) == (4, 4)


def test_an_off_main_add_on_an_unlimited_type_is_refused():
    """AddAvailable's thread check comes before its unlimited no-op too."""
    a = TorpedoAmmoType("Photon")
    assert a._is_unlimited() is True
    errors = []

    def run():
        try:
            a.AddAvailable(1)
        except RuntimeError as e:
            errors.append(str(e))
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert errors and "main thread" in errors[0]
    a.AddAvailable(1)                    # on main: the no-op
    assert a._is_unlimited() is True


def test_set_torpedo_script_runs_no_import(monkeypatch):
    """SetTorpedoScript pushes the type's launch through THE LAUNCH CACHE's
    C push (launch_cache.h push_ammo; T20 slice 20-I2a: no longer
    native_combat.push_ammo_launch by name), so no builtins.__import__ of
    native_combat runs per call (fix round 2, T11-R3 extended). The push
    still runs: the new script is resolved (one SDK resolve callout, by
    name), cached, and the row reads it cached at its launch speed."""
    import importlib
    script = "Tactical.Projectiles.QuantumTorpedo"
    a = TorpedoAmmoType("Photon", max_torpedoes=4)
    h = _h.handle_of(a)
    assert _h.combat_dump(h)["ammo_launch_state"] == LAUNCH_UNRESOLVED
    resolves = _h.test_launch_cache()["resolves"]
    seen = []
    real_import = builtins.__import__

    def spy(name, *args, **kw):
        seen.append(name)
        return real_import(name, *args, **kw)
    monkeypatch.setattr(builtins, "__import__", spy)
    a.SetTorpedoScript(script)
    monkeypatch.setattr(builtins, "__import__", real_import)
    assert "engine.appc.native_combat" not in seen
    assert _h.test_launch_cache()["resolves"] == resolves + 1
    assert script in _h.test_launch_cache()["tube"]
    row = _h.combat_dump(h)
    assert row["ammo_launch_state"] == LAUNCH_CACHED
    speed = float(importlib.import_module(script).GetLaunchSpeed())
    assert float(row["ammo_launch_speed"]).hex() == speed.hex()
    assert a.GetTorpedoScript() == script


def test_a_member_write_lands_in_the_row_its_conversion_registered():
    """ammo_set_members: int(v) gives the type a row (its parked record is
    deleted); the write goes to the row, the record fetched only after the
    conversion (checkpoint A sweep A9a item 2)."""
    a = TorpedoAmmoType("Photon", max_torpedoes=4)
    forget_row(a)

    class Count:
        def __int__(self):
            nc.register(a, "Ammo")
            return 2

        __index__ = __int__

    _h.ammo_set_members(a, _available=Count())
    assert _h.combat_dump(_h.handle_of(a))["_available"] == 2
