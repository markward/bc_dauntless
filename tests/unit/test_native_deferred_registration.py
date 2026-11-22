"""One storage model: an object has a mirror row only once its row is pushed
(native App layer Stage 7a, spec
docs/superpowers/specs/2026-11-17-native-app-stage7a-configure-first-design.md
§2.2-2.3; our design).

* D1, deferred registration: a `register()` before the first `configure()`
  gives the object NO row (it is row-less, the dict path) and records it;
  `configure()` gives every recorded object its row, handles first, then
  pushes (Sets first), so a reference to an object registered later still
  resolves. `import App` makes two such objects (platform: configure()
  cannot run inside `import App`, its self-check imports App).
* `reset()` keeps the mirror live; `configure()` always pushes the mirror
  globals, the rigs and the part generation again (a test's combat_clear
  empties them).
* `_unconfigure()` is the test-only way back to the unconfigured state: it
  forgets every row first.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import importlib
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import App

import _dauntless_host as _h

from engine.appc import native_combat as nc
from tests.helpers.rowless import forget_row

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _templates():
    yield
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _ship(name, hardpoint="warbird", script=None):
    ship = App.ShipClass_Create(name)
    if script is not None:
        ship.SetScript(script)
    _load_hardpoint(ship, hardpoint)
    return ship


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


def test_import_time_singletons_get_their_rows_at_configure(tmp_path):
    """`import App` builds characters._NULL_MENU (an Object) and
    sets._null_set (a Set) before any configure() can run: neither has a
    row until configure(), which pushes both (the audit finds nothing)."""
    no_game = tmp_path / "no_game"
    no_game.mkdir()
    env = dict(os.environ)
    env["DAUNTLESS_GAME_DIR"] = str(no_game)
    env["DAUNTLESS_DATA_DIR"] = str(tmp_path / "data")
    env.pop("DAUNTLESS_NATIVE_AUDIT", None)
    code = textwrap.dedent("""
        import App
        import _dauntless_host as h
        from engine.appc import characters, sets
        from engine.appc import native_combat as nc
        menu, null_set = characters._NULL_MENU, sets._null_set
        assert not nc._enabled
        assert h.handle_of(menu) is None, "menu row before configure"
        assert h.handle_of(null_set) is None, "set row before configure"
        nc.configure({})
        hm = h.handle_of(menu)
        hs = h.handle_of(null_set)
        assert nc.row_object(hm) is menu and nc.row_object(hs) is null_set
        assert h.combat_dump(hm)["obj_id"] == menu.GetObjID()
        assert h.combat_dump(hm)["py_id"] == id(menu)
        nc.audit_mirror()
        assert nc.audit_failures() == [], nc.audit_failures()
        print("PUSHED")
    """)
    out = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT,
                         env=env, capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "PUSHED"


def _rows_but_templates():
    """row_objects() but the native-object records, which outlive
    forget_rows by design (a record is no row): property templates (C
    runtime phase 2 Task 7) and AI nodes and conditions (Task 17), so an
    earlier test's cached templates and live AI trees are listed."""
    native = {nc._kind(k) for k in ("Property", "AiNode", "Condition")}
    return [(h, o) for h, o in nc.row_objects()
            if (h >> nc._KIND_SHIFT) not in native]


def test_unconfigure_forgets_every_row():
    from engine.appc.subsystems import SensorSubsystem
    sub = SensorSubsystem("Before")
    assert handle_of(sub) is not None
    sub.SetBaseSensorRange(321.5)
    nc._unconfigure()
    assert not nc._enabled and not nc.audit_enabled()
    assert handle_of(sub) is None
    assert _rows_but_templates() == []
    assert _sm.get(sub, '_base_sensor_range') == 321.5      # its value, handed back


def test_an_object_built_unconfigured_has_no_row_until_configure():
    """A plain field write before configure() takes the dict path; a damage
    write raises (Stage 7a Task 3: no Python body stands in)."""
    from engine.appc.subsystems import SensorSubsystem
    nc._unconfigure()
    sub = SensorSubsystem("Deferred")
    sub.SetBaseSensorRange(777.25)
    assert handle_of(sub) is None         # no row, so nothing unpushed
    assert sub.GetBaseSensorRange() == 777.25   # the dict path
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        sub.SetCondition(0.5)
    nc.configure({})
    row = _dump(sub)
    assert row["_base_sensor_range"] == 777.25
    assert row["power_kind"] == 0               # the class facts, too
    sub.SetBaseSensorRange(555.5)               # live: pushed at once
    assert _dump(sub)["_base_sensor_range"] == 555.5


def test_pending_objects_get_rows_sets_first_with_refs_resolved():
    """A ship built before its set, both unconfigured: at configure() every
    reference resolves (the ship's set, the set's ship list, each
    subsystem's ship), because every handle exists before any push. (No
    hardpoint: its SetMaxCondition is a damage write, which raises before
    configure(); Stage 7a Task 3.)"""
    from engine.appc.subsystems import SensorSubsystem
    nc._unconfigure()
    # A ship with no record refuses its slot setters (C runtime phase 2
    # Task 13, ruling T14-1): the slot is written through the bridge's owned
    # descriptor, whose deferred push is what this pins (Task 20 deletes
    # both).
    ship = App.ShipClass()
    ship.SetName("Deferred Warbird")
    sensors = SensorSubsystem("Sensors")
    sensors.SetParentShip(ship)
    ship._sensor_subsystem = sensors
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "deferred_rows")
    try:
        pset.AddObjectToSet(ship, "Deferred Warbird")
        assert ship._sensor_subsystem is sensors
        for o in (ship, pset, sensors):
            assert handle_of(o) is None
        nc.configure({})
        assert _dump(ship)["_containing_set"] == _slot(pset)
        assert _dump(pset)["ships"] == [_slot(ship)]
        assert _dump(sensors)["_parent_ship"] == _slot(ship)
        assert _dump(ship)["_sensor_subsystem"] == _slot(sensors)
        nc.audit_mirror()
        assert nc.audit_failures() == [], nc.audit_failures()
    finally:
        App.g_kSetManager.DeleteSet("deferred_rows")


def test_a_deferred_object_row_is_freed_with_it():
    """ObjectClass's native base owns its transform slot before the object
    has a row (handle -1): the deferred registration sets the row's handle
    on that same base, so the object's death frees the row (C runtime
    phase 2 Task 5; tests/unit/test_native_base_lifetime.py pins the base)."""
    from engine.appc.objects import ObjectClass
    from engine.core import ids
    nc._unconfigure()
    obj = ObjectClass()
    nc.configure({})
    h = _slot(obj)
    ids.unregister(obj.GetObjID())
    del obj
    gc.collect()
    assert h in [f[0] for f in nc.pending_frees()]
    nc.drain()
    with pytest.raises(ValueError):
        _h.combat_dump(h)


def test_a_collected_pending_object_gets_no_row():
    from engine.appc.subsystems import SensorSubsystem
    from engine.core import ids
    nc._unconfigure()
    sub = SensorSubsystem("Gone before configure")
    ids.unregister(sub.GetObjID())
    del sub
    gc.collect()
    assert not nc._pending_rows
    nc.configure({})
    assert _rows_but_templates() == []


def test_reset_keeps_the_mirror_live():
    from engine.appc.subsystems import SensorSubsystem
    nc.configure({})
    nc.reset()
    assert nc._enabled
    sub = SensorSubsystem("After reset")
    sub.SetBaseSensorRange(12.5)
    assert _dump(sub)["_base_sensor_range"] == 12.5


def test_configure_after_combat_clear_pushes_the_mirror_state_again():
    """The conftest's wipe (forget_rows, combat_clear) empties the globals,
    the rigs and the part generation; configure() on a live mirror pushes
    them all again."""
    from engine.appc import articulated_part
    from engine.appc import weapon_subsystems as ws
    ship = _ship("Rigged", "birdofprey", "ships.BirdOfPrey")
    assert "birdofprey" in articulated_part.snapshot()
    nc.configure({})
    nc.bump_part_gen()
    nc.forget_rows()
    _h.combat_clear()
    assert _h.combat_get_rig("birdofprey") is None
    assert _h.combat_part_gen() == 1
    assert _h.combat_dump_globals()["TRACTOR_MAX_RANGE_GU"] == 0.0
    nc.configure({})
    assert _h.combat_get_rig("birdofprey") is not None
    assert _h.combat_part_gen() == nc.part_gen()
    assert _h.combat_dump_globals()["TRACTOR_MAX_RANGE_GU"] == \
        float(ws.TRACTOR_MAX_RANGE_GU)
    del ship


def test_forget_row_round_trip():
    """tests/helpers/rowless.forget_row: the named object is row-less, every
    other one has a fresh row with its references resolved."""
    ship = _ship("Kept")
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "forget_row_trip")
    try:
        pset.AddObjectToSet(ship, "Kept")
        sensors = ship.GetSensorSubsystem()
        old = _slot(ship)
        forget_row(sensors)
        assert nc._enabled
        assert handle_of(sensors) is None
        assert _slot(ship) != old
        assert _dump(ship)["_containing_set"] == _slot(pset)
        assert _dump(pset)["ships"] == [_slot(ship)]
        assert _dump(ship)["_sensor_subsystem"] == nc.REF_UNREPRESENTABLE
        nc.audit_mirror()
        assert nc.audit_failures() == [], nc.audit_failures()
    finally:
        App.g_kSetManager.DeleteSet("forget_row_trip")


# ── Review fixes (Task 2 review I1, M2) ─────────────────────────────────────

def _mapped(*names):
    from engine.systems import region_hooks
    sets = []
    for name in names:
        s = App.SetClass_Create()
        s.SetName(name)
        region_hooks.mark_mapped(s)
        sets.append(s)
    return sets


def test_reset_keeps_the_profile_rows_live_sets_name():
    """reset() keeps every row live, so it keeps the Profile rows Python
    knows its sets name (I1): the audit stays clean after reset() and
    configure(), and a later replace of the system's row still re-pushes
    every surviving set (Stage 5b Task 7's fix)."""
    from engine.systems import resolve
    first, second, third = _mapped("Vesuvi4", "Vesuvi4", "Vesuvi4")
    old = _dump(first)["profile"]
    assert old >= 0
    nc.reset()
    nc.configure({})
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()
    resolve.reset_cache()
    nc.push_set_frame(second)                   # the replace
    new = _dump(second)["profile"]
    assert new >= 0 and new != old
    assert [_dump(s)["profile"] for s in (first, third)] == [new, new]


class _Boom(Exception):
    pass


def _fail_once(monkeypatch, fn_name, after):
    """`nc.<fn_name>` raises _Boom on its call number `after` (0-based),
    once; every other call runs the real one."""
    real = getattr(nc, fn_name)
    calls = [0]

    def wrapped(*a, **k):
        n = calls[0]
        calls[0] += 1
        if n == after:
            raise _Boom(fn_name)
        return real(*a, **k)
    monkeypatch.setattr(nc, fn_name, wrapped)


def _assert_no_unpushed_row(objs):
    """The invariant: an object holds the handle only when its row is pushed
    (here: it reads back what the object holds, by the audit)."""
    for o in objs:
        assert handle_of(o) is None, o


@pytest.mark.parametrize("fn_name,after", [("_register_row", 1),
                                           ("_push_all", 1)],
                         ids=["registration", "push"])
def test_a_failed_configure_leaves_no_unpushed_row_and_a_retry_finishes(
        monkeypatch, fn_name, after):
    """M2: a raise half-way through the first configure() (an object's
    registration, or one's push) leaves the mirror unconfigured with every
    pending object row-less and still pending; the next configure()
    finishes the job."""
    from engine.appc.subsystems import SensorSubsystem
    nc._unconfigure()
    subs = [SensorSubsystem("Pending %d" % i) for i in range(3)]
    for i, s in enumerate(subs):
        s.SetBaseSensorRange(100.0 + i)
        _sm.put(s, _condition=0.25 * (i + 1))          # owned: the dict, no row
    _fail_once(monkeypatch, fn_name, after)
    with pytest.raises(_Boom):
        nc.configure({})
    assert not nc._enabled
    _assert_no_unpushed_row(subs)
    for i, s in enumerate(subs):
        assert _sm.get(s, '_condition') == 0.25 * (i + 1)   # the dict, unchanged
    monkeypatch.undo()
    nc.configure({})
    assert nc._enabled and not nc._pending_rows
    for i, s in enumerate(subs):
        row = _dump(s)
        assert row["_base_sensor_range"] == 100.0 + i
        assert row["_condition"] == 0.25 * (i + 1)
    nc.audit_mirror()
    assert nc.audit_failures() == [], nc.audit_failures()
