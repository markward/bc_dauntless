"""The torpedo REGISTRY is C (C runtime phase 2 Task 11 fix round 1;
native/src/host/torpedoes_native.h THE REGISTRY).

Pins: `projectiles._active` is the C list type, whose mutators keep the
incoming-torpedo scan and the K3 torpedo table in step (an append or a
removal one row each, every other mutation both tables dirty); the scan's
groups go the moment it goes dirty; the registry's functions are C, with
Python name bindings only; the EXTENSION readers engine code uses instead
of the by-name test reads (`Torpedo._get_source_ship`,
`TorpedoAmmoType._is_unlimited`).
"""
import builtins
import threading
import types

import pytest

import App

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.math import TGPoint3
from engine.appc.projectiles import Torpedo
from tests.helpers import sub_members as _sm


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


def _probe():
    return _h.torpedo_registry_probe()


def _set(name):
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, name)
    return pset


def _torp(pset, src):
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    t.SetTranslateXYZ(0.0, 100.0, 0.0)
    _sm.put(t, _velocity=TGPoint3(0.0, -5.0, 0.0))
    projectiles.register(t, pset)
    return t


@pytest.fixture
def scene(live):
    pset = _set("RegistrySet")
    src = App.ShipClass_Create("RegistrySrc")
    pset.AddObjectToSet(src, "RegistrySrc")
    try:
        yield pset, src
    finally:
        App.g_kSetManager.DeleteSet("RegistrySet")


# ── The registry is C ───────────────────────────────────────────────────────

def test_the_list_type_and_the_registry_functions_are_c():
    assert projectiles._ActiveList is _h.TorpedoActiveList
    assert type(projectiles._active) is _h.TorpedoActiveList
    assert isinstance(projectiles._active, list)
    for name in ("register", "expire", "forget", "reset", "get_by_id",
                 "incoming_ids", "sized_torpedo_in", "_scan_reset",
                 "_scan_mark_dirty", "_scan_rebuild"):
        assert isinstance(getattr(projectiles, name),
                          types.BuiltinFunctionType), name
    for name in ("torpedo_table_mark_dirty", "torpedo_table_clear",
                 "torpedo_table_rebuild", "_k3_table_current"):
        assert isinstance(getattr(nc, name), types.BuiltinFunctionType), name
    assert issubclass(nc._StaleReferent, ValueError)
    # No Python copy of the moved bookkeeping is left.
    for name in ("_scan_gen", "_scan_dirty", "_groups", "_sized",
                 "_scan_put", "_scan_follow", "_scan_regroup", "_scan_add",
                 "_scan_drop", "_radius_set", "_list_reshaped"):
        assert not hasattr(projectiles, name), name
    for name in ("_k3_rows", "_k3_refused", "_k3_dirty", "_torp_put",
                 "_torp_hand_back", "torpedo_row_add", "torpedo_row_drop",
                 "_torp_push_visual"):
        assert not hasattr(nc, name), name


# ── The mutators keep both tables in step ──────────────────────────────────

def test_an_append_and_a_removal_keep_both_tables_clean(scene):
    pset, src = scene
    projectiles._scan_rebuild()
    nc._k3_table_current()
    a = _torp(pset, src)
    b = _torp(pset, src)
    p = _probe()
    assert not p["scan_dirty"] and not p["k3_dirty"]
    assert list(p["k3_rows"].values()) == [a, b]
    assert list(_h.combat_torp_handles()) == [
        a.__dict__["_k3_row"], b.__dict__["_k3_row"]]
    assert p["groups"] == {id(pset): (pset, 2)}
    projectiles._active.remove(a)
    p = _probe()
    assert not p["scan_dirty"] and not p["k3_dirty"]
    assert list(p["k3_rows"].values()) == [b]
    assert "_k3_row" not in a.__dict__
    assert p["groups"] == {id(pset): (pset, 1)}


@pytest.mark.parametrize("op", ["sort", "reverse", "insert", "setitem",
                                "delitem", "clear"])
def test_a_reshaping_mutation_marks_both_tables_dirty(scene, op):
    """The rows cannot follow a reorder one at a time: both tables go dirty
    (the scan's groups with it), the K3 rows are KEPT, and the next read
    rebuilds them in list order."""
    pset, src = scene
    projectiles._scan_rebuild()
    a, b = _torp(pset, src), _torp(pset, src)
    nc._k3_table_current()
    rows = _probe()["k3_rows"]
    active = projectiles._active
    if op == "sort":
        active.sort(key=lambda t: -t._id)
    elif op == "reverse":
        active.reverse()
    elif op == "insert":
        c = Torpedo()
        _sm.put(c, _source_ship=src)
        active.insert(0, c)
    elif op == "setitem":
        active[0:2] = [b, a]
    elif op == "delitem":
        del active[0]
    else:
        active.clear()
    p = _probe()
    assert p["scan_dirty"] and p["k3_dirty"]
    assert p["groups"] == {}
    assert p["k3_rows"].keys() >= {h for h, t in rows.items()
                                   if t in active}
    nc._k3_table_current()
    assert not _probe()["k3_dirty"]
    assert list(_h.combat_torp_handles()) == [
        t.__dict__["_k3_row"] for t in active]


def test_a_plain_list_in_its_place_is_rebuilt_at_every_read(scene,
                                                            monkeypatch):
    pset, src = scene
    a = _torp(pset, src)
    monkeypatch.setattr(projectiles, "_active", [a])
    nc._k3_table_current()
    assert list(_probe()["k3_rows"].values()) == [a]
    projectiles.incoming_ids(src, 1.0, 0, False)
    assert _probe()["scan_dirty"] is False      # rebuilt for the query


def test_forget_get_by_id_and_reset(scene):
    pset, src = scene
    a, b = _torp(pset, src), _torp(pset, src)
    assert projectiles.get_by_id(b.GetObjID()) is b
    assert projectiles.get_by_id(None) is None
    projectiles.forget(a)
    projectiles.forget(a)                       # a second call: nothing
    assert list(projectiles._active) == [b]
    projectiles.reset()
    assert list(projectiles._active) == []
    assert _probe()["k3_rows"] == {}
    assert projectiles.get_by_id(b.GetObjID()) is None


def test_a_sized_torpedo_is_seen_in_its_set_only(scene):
    pset, src = scene
    other = _set("RegistryOther")
    try:
        t = _torp(pset, src)
        assert projectiles.sized_torpedo_in(pset) is False
        t.SetRadius(2.0)
        assert _probe()["sized"] == [t]
        assert projectiles.sized_torpedo_in(pset) is True
        assert projectiles.sized_torpedo_in(other) is False
        t.SetRadius(0.0)
        assert _probe()["sized"] == []
        assert projectiles.sized_torpedo_in(pset) is False
    finally:
        App.g_kSetManager.DeleteSet("RegistryOther")


# ── The EXTENSION readers ───────────────────────────────────────────────────

def test_the_extension_readers_answer_the_records(scene):
    pset, src = scene
    t = _torp(pset, src)
    assert t._get_source_ship() is src
    assert Torpedo()._get_source_ship() is None
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    from engine.appc import weapon_config
    ammo = TorpedoAmmoType("Photon")
    assert ammo._is_unlimited() is True
    assert weapon_config._unlimited(ammo) is True
    ammo.SetMaxTorpedoes(4)
    assert ammo._is_unlimited() is False
    assert weapon_config._unlimited(ammo) is False


# ── The main-thread rule on the registry's entry points (fix round 2) ──────

def _off_main(fn):
    errors = []

    def run():
        try:
            fn()
        except RuntimeError as e:
            errors.append(str(e))
    th = threading.Thread(target=run)
    th.start()
    th.join()
    return errors


_ENTRY_POINTS = {
    "torpedo_scan_mark_dirty": lambda t, src: projectiles._scan_mark_dirty(),
    "torpedo_scan_rebuild": lambda t, src: projectiles._scan_rebuild(),
    "torpedo_incoming_ids": lambda t, src: projectiles.incoming_ids(
        src, 1.0, 0, False),
    "torpedo_table_mark_dirty": lambda t, src: nc.torpedo_table_mark_dirty(),
    "torpedo_table_clear": lambda t, src: nc.torpedo_table_clear(),
    "torpedo_row_push_visual": lambda t, src: _h.torpedo_row_push_visual(t),
}


@pytest.mark.parametrize("name", sorted(_ENTRY_POINTS))
def test_a_registry_entry_point_is_refused_off_main_first(scene, name,
                                                         monkeypatch):
    """AB-2 (T11-R1 b's rule, fix round 2): each of the registry's other
    writers refuses off the main thread FIRST -- RuntimeError naming the
    function itself (so the list's own refusal cannot stand in), nothing
    written: the probe, the K3 handles, and no callout reached."""
    pset, src = scene
    t = _torp(pset, src)
    projectiles._scan_rebuild()
    nc._k3_table_current()
    if name == "torpedo_incoming_ids":
        projectiles._scan_mark_dirty()      # a query would rebuild it
    # (The by-name native_combat.available callout this spied on is gone:
    # the registry reads THE LIVE FLAG, C -- T20 slice 20-Z.)
    before, handles = _probe(), list(_h.combat_torp_handles())
    call = _ENTRY_POINTS[name]
    errors = _off_main(lambda: call(t, src))
    assert len(errors) == 1, errors
    assert name in errors[0] and "main thread" in errors[0], errors
    assert _probe() == before
    assert list(_h.combat_torp_handles()) == handles
    call(t, src)                            # the main thread still can


# ── No import per call on the scan path (fix round 2) ──────────────────────

def test_the_scan_path_runs_no_import(scene, monkeypatch):
    """Re-pins the retired test_scan_table_does_no_import_per_call (phase 6
    A3) on the C path: the registry's callouts (torpedo_scan.get_scan,
    native_combat's `_enabled`, projectiles._active) find their modules in
    sys.modules -- no builtins.__import__ on a velocity write, an append, a
    removal or an incoming-torpedo query."""
    pset, src = scene
    t = _torp(pset, src)
    projectiles.incoming_ids(src, 1.0, 0, False)        # the scan live
    gen = _probe()["scan_gen"]
    from engine.appc import torpedo_scan
    seen = []
    real = builtins.__import__

    def spy(name, *a, **k):
        seen.append(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", spy)
    _h.torpedo_set_members(t, _velocity=TGPoint3(0.0, 0.0, 7.0))  # follow
    followed = tuple(torpedo_scan.get_scan().velocity(t.GetObjID()))
    projectiles._active.remove(t)                       # scan_drop, row_drop
    projectiles._active.append(t)                       # scan_add, row_add
    projectiles.incoming_ids(src, 1.0, 0, False)
    monkeypatch.undo()
    assert _probe()["scan_gen"] == gen                  # rows, no rebuild
    assert followed == (0.0, 0.0, 7.0)                  # the row followed
    mine = {"engine.appc.torpedo_scan", "engine.appc.native_combat",
            "engine.appc.projectiles"}
    assert [n for n in seen if n in mine] == []


def test_an_unconfigured_rebuild_puts_no_row():
    """The torpedo table's rebuild door reads THE LIVE FLAG (20-Z): with the
    mirror down (_unconfigure) a torpedo in the list handed to
    torpedo_table_rebuild gets no K3 row and the table stays empty (review
    X I-1 / Y m-2: B1's C1 is constructible; the flag forced live would put
    a row in a mirror that is not live)."""
    import App
    from engine.appc import native_combat as nc
    from engine.appc import projectiles
    from engine.appc.projectiles import Torpedo
    nc.reset()
    projectiles.reset()
    nc._unconfigure()
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "C1Set")
    try:
        t = Torpedo()
        t.SetTranslateXYZ(0.0, 100.0, 0.0)
        projectiles.register(t, pset)
        assert t in projectiles._active
        assert _h.torpedo_table_rebuild(projectiles._active, True) == 0
        assert "_k3_row" not in t.__dict__
        assert _h.torpedo_registry_probe()["k3_rows"] == {}
    finally:
        projectiles.reset()
        App.g_kSetManager.DeleteSet("C1Set")
        nc.configure({})
