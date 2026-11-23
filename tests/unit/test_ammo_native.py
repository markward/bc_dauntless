"""The torpedo ammo type is native (C runtime phase 2 Task 11c slice 3;
native/src/host/ammo_native.h, methods/weapon.def).

Pins: every TorpedoAmmoType App method is a C method over the ammo type's
record -- its Ammo row while it has one, else THE PARKED AMMO RECORD on its
native base -- and no descriptor or attribute holds a count; the record
moves whole between the two (park / unpark); an off-main record write is
refused, nothing written; a patch of a method reaches Python callers only.
"""
import threading
import types

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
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
