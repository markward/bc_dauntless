"""Pose tables, part slots, mount order and the part-map generation in the
native combat mirror (native-combat posed parts, Task 1; spec
docs/superpowers/specs/2026-11-01-native-combat-posed-parts-design.md
§4.1-4.3, map docs/reference/engine/native-combat/posed-parts-map.md §2-3).

Python stays the only resolver of WHICH part a mount sits on. It pushes:

* per ship, the pose table: one entry per `articulation.posed_part_names`
  name, in that order -- R (row-major), t, Python's `is_identity`, and
  `name in _parts_detached`; empty while `_posed_flag` is 0;
* per subsystem, the part slot -- the table index of the part `_live_part`
  resolves for its own mount, detachment ignored -- stamped with the global
  part-map generation at resolution;
* per ship, the mount order (`combat._iter_subsystems`).

Every input of the resolution bumps the generation, so a slot whose inputs
changed reads stale (a fallback), never a wrong part. No kernel reads these
yet; these tests pin the pushes, the triggers and the audit.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine import host_io  # noqa: E402
from engine.appc import articulated_part, articulation, part_pose  # noqa: E402
from engine.appc import combat  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import part_severance, physical_parents  # noqa: E402
from engine.appc import subsystems as ss  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers.articulation_stage import step_articulation  # noqa: E402

DT = 1.0 / 60.0
LEAF = "birdofprey"


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _ship(name, hardpoint, script, at=(0.0, 0.0, 0.0)):
    """`script` None: a ship whose leaf is not known yet. ShipClass.SetScript
    resolves the leaf (Stage 3c Task 11), so the only ship with an unknown
    leaf is one whose script is not set: the tests of a leaf learned after
    register set it later (SetScript, or a direct write)."""
    ship = App.ShipClass_Create(name)
    if script is not None:
        ship.SetScript(script)
    mod_name = "ships.Hardpoints." + hardpoint
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    ship.SetTranslateXYZ(*at)
    return ship


def _make_scene():
    nc.configure({})
    assert nc._enabled
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "native_part_slots")
    bop = _ship("BoP1", "birdofprey", "ships.BirdOfPrey")
    galaxy = _ship("Galaxy1", "galaxy", "ships.Galaxy", at=(0.0, 300.0, 0.0))
    for ship in (bop, galaxy):
        pset.AddObjectToSet(ship, ship.GetName())
    # The leaf is resolved (at SetScript; leaf_for reads it back).
    assert articulation.leaf_for(bop) == LEAF
    assert [p.GetName() for p in articulation.parts_for_ship(bop)] == [
        "left wing", "left wing01"]
    return bop, galaxy


@pytest.fixture
def scene():
    """A Bird of Prey (rigged: both wings) and a Galaxy (no rig), one set,
    native combat on."""
    bop, galaxy = _make_scene()
    try:
        yield bop, galaxy
    finally:
        App.g_kSetManager.DeleteSet("native_part_slots")


def _row(obj):
    return _h.combat_dump(handle_of(obj))


def _hx(values):
    return tuple(float(v).hex() for v in values)


def _walk(ship):
    """Every subsystem of `ship`: its top-level subsystems (hull included)
    and their children, depth first."""
    out, seen = [], set()

    def visit(sub):
        if sub is None or id(sub) in seen:
            return
        seen.add(id(sub))
        out.append(sub)
        for c in _sm.get(sub, '_children', None) or ():
            visit(c)
    for s in ship.GetSubsystems():
        visit(s)
    return out


def _expected_slot(ship, sub):
    """The slot `_live_part` implies for `sub`'s own mount: the index of
    the part it resolves in posed_part_names, -1 for none."""
    p = sub.GetPosition()
    names = articulation.posed_part_names(ship)
    found = articulation._live_part(ship, None, (p.x, p.y, p.z), True,
                                    physical_parents.property_of(sub))
    return names.index(found) if found is not None else -1


def _cruise(bop):
    articulation.force_pose(bop, "cruise")
    assert nc._posed_flag(bop) == 1


def _audit_clean():
    nc.audit_mirror()
    assert nc.audit_failures() == []


def _wing_cannon(bop):
    """A subsystem whose mount resolves to a wing (non-vacuous slot)."""
    names = articulation.posed_part_names(bop)
    for sub in _walk(bop):
        if _expected_slot(bop, sub) >= 0:
            return sub, names
    raise AssertionError("no BoP subsystem sits on a wing")


# ── The pose table ───────────────────────────────────────────────────────────

def _assert_table_matches(ship):
    names = articulation.posed_part_names(ship)
    table = _row(ship)["part_poses"]
    poses = getattr(ship, "_articulation_poses", None) or {}
    detached = getattr(ship, "_parts_detached", None) or set()
    assert len(table) == len(names)
    for name, (r, t, identity, det) in zip(names, table):
        R, tt = poses.get(name, part_pose.IDENTITY)
        assert _hx(r) == _hx([R[i][j] for i in range(3) for j in range(3)])
        assert _hx(t) == _hx(tt)
        assert identity == part_pose.is_identity((R, tt))
        assert det == (name in detached)


def test_pose_table_matches_articulation_poses(scene):
    bop, _galaxy = scene
    _cruise(bop)
    _assert_table_matches(bop)
    assert all(not e[2] for e in _row(bop)["part_poses"])
    # One part off identity, the other at it: the identity bit is Python's.
    cruise = articulation.target_pose(articulation.parts_for_ship(bop)[0],
                                      "cruise")
    articulation.force_part_pose(bop, "left wing", cruise)
    _assert_table_matches(bop)
    assert [e[2] for e in _row(bop)["part_poses"]] == [False, True]
    # Mid-transition, tick by tick (the native articulation step's
    # whole-value writes): from cruise, an NPC with a target swings toward
    # red's identity pose.
    articulation.force_pose(bop, "cruise")
    bop.SetTarget(_galaxy)
    seen_mid = False
    for i in range(200):
        step_articulation(bop, DT)
        if i == 0:
            # The native step heads the wings for red (its record).
            assert articulation.transitions_of(bop)["left wing"][1] == "red"
        if nc._posed_flag(bop):
            _assert_table_matches(bop)
            seen_mid = seen_mid or bool(
                articulation.transitions_of(bop))
        else:
            assert _row(bop)["part_poses"] == []
    assert seen_mid
    _audit_clean()


def test_unposed_ship_pushes_empty_table(scene):
    bop, galaxy = scene
    nc.resolve_stale_part_slots([bop, galaxy])
    assert _row(galaxy)["part_poses"] == []
    # Rigged, but every part at its NIF pose: flag 0, empty table.
    articulation.force_pose(bop, None)
    assert nc._posed_flag(bop) == 0
    assert _row(bop)["part_poses"] == []
    _audit_clean()


def test_detached_bit_pushed_synchronously_on_sever(scene):
    bop, _galaxy = scene
    _cruise(bop)
    nc.resolve_stale_part_slots([bop])
    assert [e[3] for e in _row(bop)["part_poses"]] == [False, False]
    part_severance.sever(bop, None, "left wing01")
    # No step boundary in between: the very next read sees it.
    assert [e[3] for e in _row(bop)["part_poses"]] == [False, True]
    _assert_table_matches(bop)
    part_severance.reset_ship(bop)
    assert [e[3] for e in _row(bop)["part_poses"]] == [False, False]
    _audit_clean()


def test_deferred_registration_pushes_tables_and_mount_order():
    """Rows given at configure() to objects registered before it (Stage 7a
    D1; rowless.forget_row re-registers every object that way, a
    hardpointed ship can no longer be BUILT before configure(): its
    SetMaxCondition raises) push the part tables and the mount order."""
    bop, _galaxy = _make_scene()
    try:
        _cruise(bop)
        forget_row()                # every row again, by the pending path
        assert nc._enabled
        _assert_table_matches(bop)
        assert _row(bop)["mount_order"] == [
            handle_of(s) for s in combat._iter_subsystems(bop)]
        assert _h.combat_part_gen() == nc.part_gen()
    finally:
        App.g_kSetManager.DeleteSet("native_part_slots")


# ── Part slots ───────────────────────────────────────────────────────────────

def test_slot_matches_live_part(scene):
    bop, galaxy = scene
    _cruise(bop)
    nc.resolve_stale_part_slots([bop, galaxy])
    gen = nc.part_gen()
    assert _h.combat_part_gen() == gen
    on_wing = 0
    for sub in _walk(bop):
        row = _row(sub)
        want = _expected_slot(bop, sub)
        assert (row["part_slot"], row["part_gen"]) == (want, gen), \
            sub.GetName()
        on_wing += want >= 0
    assert on_wing > 0                      # not vacuous
    # Explicit physical parents: the BoP's systems name "birdofprey", not a
    # posable part -> -1 (identity).
    imp = bop.GetImpulseEngineSubsystem()
    assert physical_parents.property_of(imp).GetPhysicalParent() == LEAF
    assert _row(imp)["part_slot"] == -1
    _audit_clean()


def test_unresolved_leaf_is_never_resolved(scene):
    """R5: a ship whose leaf is not known yet is skipped -- never
    `leaf_for` from the resolver (it would cache "" for good)."""
    _bop, _galaxy = scene
    ship = App.ShipClass_Create("NoScript")
    assert ship.__dict__.get("_articulation_leaf") is None
    nc.resolve_stale_part_slots([ship])
    assert ship.__dict__.get("_articulation_leaf") is None


def _set_physical_parent(bop, sub):
    physical_parents.property_of(sub).SetPhysicalParent("left wing")


def _set_preview(bop, sub):
    physical_parents.set_preview(
        LEAF, {physical_parents.property_of(sub).GetName(): "left wing"})


def _clear_preview(bop, sub):
    physical_parents.clear_preview(LEAF)


def _leaf_model_learned(bop, sub, monkeypatch):
    monkeypatch.setattr(host_io, "instance_model", lambda iid: 4242)
    articulation.part_boxes_for(LEAF, 7)
    assert articulation.leaf_model(LEAF) == 4242


def _derived_boxes_learned(bop, sub, monkeypatch):
    monkeypatch.setitem(articulation._leaf_models, "testleaf", 99)
    monkeypatch.setattr(host_io, "model_nodes", lambda iid: [
        {"candidate": True, "name": "x", "bounds_min": (0.0, 0.0, 0.0),
         "bounds_max": (1.0, 1.0, 1.0)}])
    assert articulation.part_boxes_for("testleaf", 5)


def _rig_snapshot(bop, sub, monkeypatch):
    articulated_part.snapshot_for_leaf("testleaf")


def _rig_restore(bop, sub, monkeypatch):
    articulated_part.restore(dict(articulated_part._BY_LEAF))


def _rig_reset(bop, sub, monkeypatch):
    articulated_part.reset()


def _forced_name(bop, sub, monkeypatch):
    # A part the SPV poses by name: posed_part_names gains it.
    cruise = articulation.target_pose(articulation.parts_for_ship(bop)[0],
                                      "cruise")
    articulation.force_state_poses(
        bop, {"left wing": cruise, "left wing01": cruise, "head": cruise})
    assert "head" in articulation.posed_part_names(bop)


def _subsystem_position(bop, sub, monkeypatch):
    # The mount's one writer is SetProperty's copy (C runtime phase 2 Task
    # 9: no direct write of `_position` exists): a re-bind copies it again.
    sub.SetProperty(sub.GetProperty())


def _subsystem_property(bop, sub, monkeypatch):
    # Only _property is written (SetProperty(None) returns before the mount
    # fields): the bump must come from _property itself.
    p = sub.GetPosition()
    sub.SetProperty(None)
    assert physical_parents.property_of(sub) is None
    q = sub.GetPosition()
    assert (q.x, q.y, q.z) == (p.x, p.y, p.z)


def _keep_name(prop, monkeypatch):
    """Put the template's name back when the test ends (C runtime phase 2
    Task 7: the name is a member of its native record, no `_name`
    attribute to patch): SetName at the undo."""
    from tests.helpers import state_probe
    state_probe.restore_on_undo(monkeypatch, str(prop.GetName()),
                                prop.SetName)


def _property_rename(bop, sub, monkeypatch):
    prop = physical_parents.property_of(sub)
    _keep_name(prop, monkeypatch)                   # restored after
    prop.SetName(str(prop.GetName()) + " renamed")


_TRIGGERS = {
    "set_physical_parent": lambda b, s, m: _set_physical_parent(b, s),
    "set_preview": lambda b, s, m: _set_preview(b, s),
    "clear_preview": lambda b, s, m: _clear_preview(b, s),
    "leaf_model_learned": _leaf_model_learned,
    "derived_boxes_learned": _derived_boxes_learned,
    "rig_snapshot": _rig_snapshot,
    "rig_restore": _rig_restore,
    "rig_reset": _rig_reset,
    "posed_names_change": _forced_name,
    "subsystem_position": _subsystem_position,
    "subsystem_property": _subsystem_property,
    "property_rename": _property_rename,
}


@pytest.mark.parametrize("trigger", sorted(_TRIGGERS))
def test_each_trigger_bumps_generation(scene, trigger, monkeypatch):
    bop, _galaxy = scene
    # Process-wide caches the triggers write: restored after the test.
    monkeypatch.setattr(articulation, "_derived_boxes",
                        dict(articulation._derived_boxes))
    monkeypatch.setattr(articulated_part, "_BY_LEAF",
                        dict(articulated_part._BY_LEAF))
    monkeypatch.setattr(part_severance, "_mount_parts", {})
    _cruise(bop)
    nc.resolve_stale_part_slots([bop])
    sub, _names = _wing_cannon(bop)
    before = nc.part_gen()
    assert _row(sub)["part_gen"] == before          # fresh
    _TRIGGERS[trigger](bop, sub, monkeypatch)
    assert nc.part_gen() > before
    assert _h.combat_part_gen() == nc.part_gen()    # pushed at once
    assert _row(sub)["part_gen"] != _h.combat_part_gen()   # reads stale


def test_slot_resolved_before_model_learned_reads_stale_after(
        scene, monkeypatch):
    """Review Focus 1: a slot resolved by the box rule before the leaf's
    model was learned must read stale once `model_nearest_part` would
    answer differently -- never the old part."""
    bop, _galaxy = scene
    monkeypatch.setattr(part_severance, "_mount_parts", {})
    _cruise(bop)
    nc.resolve_stale_part_slots([bop])
    sub, names = _wing_cannon(bop)
    old = _row(sub)["part_slot"]
    other = names[1 - old]                  # the other wing
    monkeypatch.setattr(host_io, "instance_model", lambda iid: 4242)
    monkeypatch.setattr(host_io, "model_nearest_part",
                        lambda model, point: other)
    articulation.part_boxes_for(LEAF, 7)    # first realize: model learned
    # Python's answer changed...
    assert _expected_slot(bop, sub) == names.index(other)
    # ...and the old slot is no longer current.
    row = _row(sub)
    assert row["part_slot"] == old
    assert row["part_gen"] != _h.combat_part_gen()
    nc.resolve_stale_part_slots([bop])
    row = _row(sub)
    assert (row["part_slot"], row["part_gen"]) == (
        names.index(other), _h.combat_part_gen())
    _audit_clean()


def test_property_rename_under_preview_reads_stale(scene, monkeypatch):
    """The SPV preview overlay keys on prop.GetName(): renaming the
    property changes which part Python resolves, so the slot must read
    stale, and re-resolving gives Python's new answer."""
    bop, _galaxy = scene
    monkeypatch.setattr(part_severance, "_mount_parts", {})
    _cruise(bop)
    nc.resolve_stale_part_slots([bop])
    sub, names = _wing_cannon(bop)
    prop = physical_parents.property_of(sub)
    other = names[1 - _row(sub)["part_slot"]]
    physical_parents.set_preview(LEAF, {str(prop.GetName()): other})
    nc.resolve_stale_part_slots([bop])
    previewed = _row(sub)["part_slot"]
    assert previewed == names.index(other) == _expected_slot(bop, sub)
    _keep_name(prop, monkeypatch)                   # restored after
    prop.SetName(str(prop.GetName()) + " renamed")
    assert _expected_slot(bop, sub) != previewed      # Python's answer moved
    row = _row(sub)
    assert row["part_slot"] == previewed
    assert row["part_gen"] != _h.combat_part_gen()    # ...so the slot is stale
    nc.resolve_stale_part_slots([bop])
    row = _row(sub)
    assert (row["part_slot"], row["part_gen"]) == (
        _expected_slot(bop, sub), _h.combat_part_gen())
    _audit_clean()


def test_subsystem_moved_to_another_ship_reads_stale(scene):
    """A subsystem resolved on ship A, then attached to ship B: its slot
    was computed with A's leaf and names, so it must read stale."""
    bop, galaxy = scene
    _cruise(bop)
    nc.resolve_stale_part_slots([bop, galaxy])
    sub, _names = _wing_cannon(bop)
    assert _row(sub)["part_gen"] == _h.combat_part_gen()
    galaxy.GetPhaserSystem().AddChildSubsystem(sub)
    assert sub._climb_to_ship() is not bop
    assert _row(sub)["part_gen"] != _h.combat_part_gen()


# ── Mount order ──────────────────────────────────────────────────────────────

def _handles(subs):
    return [handle_of(s) for s in subs]


def test_mount_order_matches_iter_subsystems(scene):
    bop, galaxy = scene
    for ship in (bop, galaxy):
        assert _row(ship)["mount_order"] == _handles(
            combat._iter_subsystems(ship))
    # Attaching a child changes the order: pushed at once.
    extra = ss.ShipSubsystem("Extra")
    system = galaxy.GetPhaserSystem()
    system.AddChildSubsystem(extra)
    order = _row(galaxy)["mount_order"]
    assert order == _handles(combat._iter_subsystems(galaxy))
    assert handle_of(extra) in order
    # A new top-level subsystem (a cloak on the Galaxy).
    cloak = ss.ShipSubsystem("Cloak")
    galaxy.SetCloakingSubsystem(cloak)
    assert _row(galaxy)["mount_order"] == _handles(
        combat._iter_subsystems(galaxy))
    _audit_clean()


def test_new_subsystem_slot_is_stale_until_resolved(scene):
    bop, _galaxy = scene
    _cruise(bop)
    nc.resolve_stale_part_slots([bop])
    extra = ss.ShipSubsystem("Extra")
    bop.GetPulseWeaponSystem().AddChildSubsystem(extra)
    assert _row(extra)["part_gen"] != _h.combat_part_gen()
    nc.resolve_stale_part_slots([bop])
    assert _row(extra)["part_gen"] == _h.combat_part_gen()
    assert _row(extra)["part_slot"] == _expected_slot(bop, extra)


# ── Switch off and the audit ─────────────────────────────────────────────────

class _Recorder:
    """Stands in for the bindings module and records every name read."""

    def __init__(self, real):
        self._real = real
        self.names = []

    def __getattr__(self, name):
        self.names.append(name)
        return getattr(self._real, name)


def test_before_configure_pushes_nothing(monkeypatch):
    """Ships with no rows (the test-only `_unconfigure` forgets every row;
    Stage 7a D1: an object has a row only once it is pushed): no
    part-slot, mount-order, pose or severance write reaches the mirror.
    The stale-ship sweep may still ask which ships are stale (a read:
    none, with no row)."""
    bop, galaxy = _make_scene()
    # Found while the ship has its record: a ship with none refuses
    # GetSubsystems (C runtime phase 2 Task 13, ruling T14-1).
    sub, _names = _wing_cannon(bop)
    phasers = galaxy.GetPhaserSystem()
    nc._unconfigure()
    try:
        extra = ss.ShipSubsystem("Extra")
        cloak = ss.ShipSubsystem("Cloak")
        monkeypatch.setattr(part_severance, "_mount_parts", {})
        monkeypatch.setattr(articulated_part, "_BY_LEAF",
                            dict(articulated_part._BY_LEAF))
        rec = _Recorder(_h)
        monkeypatch.setattr(nc, "_h", rec)
        _cruise(bop)
        nc.resolve_stale_part_slots([bop, galaxy])
        nc.resolve_part_slots(bop)
        nc.push_mount_order(bop)
        _set_physical_parent(bop, sub)
        _set_preview(bop, sub)
        _clear_preview(bop, sub)
        _subsystem_position(bop, sub, monkeypatch)
        _subsystem_property(bop, sub, monkeypatch)
        _rig_restore(bop, sub, monkeypatch)
        phasers.AddChildSubsystem(extra)
        # A slot write on a ship with no record refuses, nothing pushed.
        with pytest.raises(RuntimeError, match="no native record"):
            galaxy.SetCloakingSubsystem(cloak)
        part_severance.sever(bop, None, "left wing01")
        part_severance.reset_ship(bop)
        # The collision piece mirror has no switch (our design: the native
        # collision step is the only path since stage 1 closed), so its
        # pushes are expected here; every other push must stay silent.
        # `handle_of` is a read of an object's native base (Task 5: it
        # was an instance-dict read the recorder never saw).
        assert [n for n in rec.names
                if not n.startswith("combat_coll_")
                and n != "combat_part_stale_ships"
                and n != "handle_of"] == []
    finally:
        App.g_kSetManager.DeleteSet("native_part_slots")


def test_audit_mirror_compares_pose_table(scene):
    bop, galaxy = scene
    _cruise(bop)
    nc.resolve_stale_part_slots([bop, galaxy])
    _audit_clean()
    h = handle_of(bop)
    table = _row(bop)["part_poses"]
    r, t, identity, det = table[0]
    bad = [(tuple(r[:8]) + (r[8] + 1e-12,), t, identity, det)] + table[1:]
    _h.combat_set_part_poses(h, bad)
    nc.audit_mirror()
    assert ("ShipClass", "part_poses") in nc.audit_failures()


def test_audit_mirror_compares_slots_and_mount_order(scene):
    bop, galaxy = scene
    _cruise(bop)
    nc.resolve_stale_part_slots([bop, galaxy])
    sub, _names = _wing_cannon(bop)
    sh = handle_of(sub)
    _h.combat_set_part_slot(sh, -1, nc.part_gen())      # fresh, wrong
    _h.combat_set_mount_order(handle_of(galaxy), [])
    nc.audit_mirror()
    failures = nc.audit_failures()
    assert (type(sub).__name__, "part_slot") in failures
    assert ("ShipClass", "mount_order") in failures


# ── The pending set (phase 6 A3): resolve_stale_part_slots is O(1) when no
# ship is stale. Every way a ship's slots go stale lands it in the pending
# state (nc._part_pending, or every leafed handle while the generation moved
# since the last sweep); a sweep is today's full scan of `ships`, then a
# prune by state. One test per way.

class _CountingShips(list):
    iterations = 0

    def __iter__(self):
        type(self).iterations += 1
        return super().__iter__()


@pytest.fixture
def resolved(monkeypatch, scene):
    """The ships resolve_part_slots is called for, in order, that it can
    resolve (a known leaf: for one without, the call is a no-op). The
    scene's Galaxy has its leaf learned too."""
    assert articulation.leaf_for(scene[1]) == "galaxy"
    calls = []
    real = nc.resolve_part_slots

    def spy(ship):
        if nc._leaf_known(ship) is not None:
            calls.append(ship)
        return real(ship)
    monkeypatch.setattr(nc, "resolve_part_slots", spy)
    return calls


def _settle(*ships):
    """Resolve everything stale (two passes: a resolution may bump)."""
    nc.resolve_stale_part_slots(list(ships))
    nc.resolve_stale_part_slots(list(ships))


def test_nothing_stale_scans_no_ship(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    ships = _CountingShips([bop, galaxy])
    _CountingShips.iterations = 0
    for _ in range(4):
        nc.resolve_stale_part_slots(ships)
    assert _CountingShips.iterations == 0


def test_a_generation_bump_resolves_every_ship_once(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    resolved.clear()
    nc.bump_part_gen()
    nc.resolve_stale_part_slots([bop, galaxy])
    nc.resolve_stale_part_slots([bop, galaxy])
    assert resolved == [bop, galaxy]


def test_a_ship_left_out_of_a_sweep_stays_pending(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    resolved.clear()
    nc.bump_part_gen()
    nc.resolve_stale_part_slots([galaxy])
    nc.resolve_stale_part_slots([galaxy])
    nc.resolve_stale_part_slots([bop])
    assert resolved == [galaxy, bop]


def test_a_bump_during_a_sweep_leaves_the_earlier_ships_pending(
        scene, resolved, monkeypatch):
    bop, galaxy = scene
    _settle(bop, galaxy)
    resolved.clear()
    real = nc.resolve_part_slots       # the spy
    bumped = []

    def bump_on_galaxy(ship):
        real(ship)              # the spy, recording
        if ship is galaxy and not bumped:
            bumped.append(1)
            nc.bump_part_gen()
    monkeypatch.setattr(nc, "resolve_part_slots", bump_on_galaxy)
    nc.bump_part_gen()
    nc.resolve_stale_part_slots([bop, galaxy])   # bop fresh, then a bump
    nc.resolve_stale_part_slots([bop, galaxy])   # both again
    nc.resolve_stale_part_slots([bop, galaxy])   # nothing
    assert resolved == [bop, galaxy, bop, galaxy]


def test_a_leaf_learned_after_register_is_resolved(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    late = _ship("BoP2", "birdofprey", None, at=(0.0, -300.0, 0.0))
    assert late.__dict__.get("_articulation_leaf") is None
    _settle(bop, galaxy, late)          # no leaf: nothing to resolve yet
    resolved.clear()
    late.SetScript("ships.BirdOfPrey")  # the leaf is learned here
    assert late.__dict__["_articulation_leaf"] == LEAF
    nc.resolve_stale_part_slots([bop, galaxy, late])
    nc.resolve_stale_part_slots([bop, galaxy, late])
    assert resolved == [late]
    assert nc._resolved_gen[handle_of(late)] == nc.part_gen()


def test_a_leaf_assigned_directly_is_resolved(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    late = _ship("BoP3", "birdofprey", None, at=(0.0, -300.0, 0.0))
    _settle(bop, galaxy, late)
    resolved.clear()
    late._articulation_leaf = LEAF
    nc.resolve_stale_part_slots([bop, galaxy, late])
    assert resolved == [late]


def test_a_leaf_on_a_class_without_the_descriptor_is_polled(
        scene, resolved):
    """A class shadowing the leaf descriptor (a test double's class
    attribute): its instance write is not seen, so its row is polled."""
    from engine.appc.ships import ShipClass

    class Shadowed(ShipClass):
        _articulation_leaf = None

    bop, galaxy = scene
    _settle(bop, galaxy)
    odd = Shadowed()
    odd.SetName("Odd")
    _settle(bop, galaxy, odd)
    resolved.clear()
    odd._articulation_leaf = "galaxy"
    assert odd.__dict__["_articulation_leaf"] == "galaxy"
    nc.resolve_stale_part_slots([bop, galaxy, odd])
    nc.resolve_stale_part_slots([bop, galaxy, odd])
    assert resolved == [odd]


def test_a_re_registered_ship_is_resolved(scene, resolved):
    """A ship given a new row (forgotten by a test's mirror wipe, then
    registered again) is resolved afresh."""
    bop, galaxy = scene
    _settle(bop, galaxy)
    resolved.clear()
    forget_row(galaxy)
    nc.drain()
    nc.register(galaxy, "Object")
    assert handle_of(galaxy) is not None
    nc.resolve_stale_part_slots([bop, galaxy])
    assert galaxy in resolved


def _late_bop(name, *settled):
    """A Bird of Prey added after the scene, everything settled, then its
    leaf learned: its row alone is pending, at the current generation (no
    bump involved)."""
    late = _ship(name, "birdofprey", None, at=(0.0, -300.0, 0.0))
    _settle(*settled, late)
    gen = nc.part_gen()
    late.SetScript("ships.BirdOfPrey")
    assert late.__dict__["_articulation_leaf"] == LEAF
    assert nc.part_gen() == gen
    return late


def test_a_resolution_that_raised_is_retried_without_a_bump(
        scene, resolved, monkeypatch):
    bop, galaxy = scene
    late = _late_bop("BoP5", bop, galaxy)
    sub, _names = _wing_cannon(late)
    gen = nc.part_gen()
    real = part_severance.part_for_mount

    def boom(leaf, point):
        raise RuntimeError("probe")
    monkeypatch.setattr(part_severance, "part_for_mount", boom)
    monkeypatch.setattr(physical_parents, "property_of", lambda s: None)
    nc.resolve_stale_part_slots([bop, galaxy, late])
    assert _row(sub)["part_gen"] != _h.combat_part_gen()     # left stale
    monkeypatch.setattr(part_severance, "part_for_mount", real)
    resolved.clear()
    nc.resolve_stale_part_slots([bop, galaxy, late])
    assert nc.part_gen() == gen         # no bump in between
    assert resolved == [late]
    assert _row(sub)["part_gen"] == _h.combat_part_gen()


def test_forgotten_caches_resolve_every_ship(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    resolved.clear()
    nc._forget_part_caches()
    nc.resolve_stale_part_slots([bop, galaxy])
    assert resolved == [bop, galaxy]


def test_a_mount_order_push_resolves_its_ship(scene, resolved):
    bop, galaxy = scene
    _settle(bop, galaxy)
    resolved.clear()
    nc.push_mount_order(galaxy)
    nc.resolve_stale_part_slots([bop, galaxy])
    assert galaxy in resolved


# ── Only the stale ships of the list are visited (Stage 4d Task 8) ──────────
# The sweep's candidates come from ONE native pass over `ships`
# (combat_part_stale_ships): a ship whose slots are fresh, or that has no
# row, costs no Python, and while the generation has not moved only a ship
# of THE PENDING SET is a candidate. So a pending ship the list does not
# hold (a ship something still holds after its set went: the Stage 4 exit
# check's 16-ship fight held the 8-ship run's nine) no longer makes every
# call a Python scan of the list.

@pytest.fixture
def visits(monkeypatch):
    """Every resolve_part_slots call, leafed ship or not, in order."""
    calls = []
    real = nc.resolve_part_slots

    def spy(ship):
        calls.append(ship)
        return real(ship)
    monkeypatch.setattr(nc, "resolve_part_slots", spy)
    return calls


def _sweep_lines(ships):
    """The Python lines one resolve_stale_part_slots call runs in its own
    body."""
    code = nc.resolve_stale_part_slots.__code__
    lines = [0]

    def local(_f, event, _a):
        if event == "line":
            lines[0] += 1
        return local

    def tracer(frame, _event, _arg):
        return local if frame.f_code is code else None
    sys.settrace(tracer)
    try:
        nc.resolve_stale_part_slots(ships)
    finally:
        sys.settrace(None)
    return lines[0]


def _held_pending(bop, galaxy):
    """A leafed Bird of Prey in no list the sweeps see, pending: resolved
    once, then a bump, then sweeps of the scene's ships only."""
    held = _ship("Held", "birdofprey", "ships.BirdOfPrey",
                 at=(0.0, -600.0, 0.0))
    _settle(bop, galaxy, held)
    nc.bump_part_gen()
    _settle(bop, galaxy)
    assert handle_of(held) in nc._part_pending
    return held


def test_a_pending_ship_in_no_list_costs_no_python_per_listed_ship(
        scene, visits):
    bop, galaxy = scene
    held = _held_pending(bop, galaxy)
    visits.clear()
    few = _sweep_lines([bop, galaxy])
    many = _sweep_lines([bop, galaxy] * 10)
    assert visits == []
    assert many == few, (few, many)
    # Still pending (THE PENDING SET: a later sweep of a list holding it
    # resolves it).
    assert handle_of(held) in nc._part_pending
    nc.resolve_stale_part_slots([bop, held])
    assert visits == [held]
    assert nc._resolved_gen[handle_of(held)] == nc.part_gen()


def test_the_sweep_visits_exactly_the_stale_ships_of_the_list(
        scene, visits):
    """No generation move: only the pending ships of the list are visited,
    in list order -- not a ship with no leaf (never resolved; the old scan
    called it, to do nothing), not the fresh ones, not the pending one the
    list lacks."""
    bop, galaxy = scene
    _held_pending(bop, galaxy)
    # Built before the settle (a new ship's mount order bumps the
    # generation).
    no_leaf = _ship("NoLeaf", "birdofprey", None, at=(0.0, -900.0, 0.0))
    late = _late_bop("BoP7", bop, galaxy, no_leaf)
    assert nc._leaf_known(no_leaf) is None
    visits.clear()
    nc.resolve_stale_part_slots([bop, no_leaf, galaxy, late])
    assert visits == [late]
    nc.resolve_stale_part_slots([bop, no_leaf, galaxy, late])
    assert visits == [late]


def test_a_ship_made_pending_during_a_sweep_is_resolved_in_it(
        scene, visits, monkeypatch):
    """A leaf learned while an earlier ship of the list resolves: the old
    scan reached the later ship stale and resolved it in the same sweep, so
    the candidates are found again after that resolution."""
    bop, galaxy = scene
    later = _ship("BoP9", "birdofprey", None, at=(0.0, -900.0, 0.0))
    late = _late_bop("BoP8", bop, galaxy, later)
    gen = nc.part_gen()
    real = nc.resolve_part_slots        # the spy

    def learn_on_late(ship):
        real(ship)
        if ship is late and nc._leaf_known(later) is None:
            later.SetScript("ships.BirdOfPrey")
    monkeypatch.setattr(nc, "resolve_part_slots", learn_on_late)
    visits.clear()
    nc.resolve_stale_part_slots([bop, galaxy, late, later])
    assert nc.part_gen() == gen         # no bump: the pending set's path
    assert visits == [late, later]
    assert nc._resolved_gen[handle_of(later)] == gen


def test_a_fresh_ship_marked_pending_leaves_the_set(scene, visits):
    """A leaf written again over resolved slots marks the row pending, but
    its slots are stamped at this generation: no sweep resolves it (the old
    scan did not either), and it leaves the pending set at the next sweep.
    Before, it stayed, and every later call scanned the list."""
    bop, galaxy = scene
    _settle(bop, galaxy)
    gen = nc.part_gen()
    bop._articulation_leaf = LEAF
    h = handle_of(bop)
    assert h in nc._part_pending and nc.part_gen() == gen
    visits.clear()
    nc.resolve_stale_part_slots([bop, galaxy])
    assert visits == []
    assert not nc._part_pending


def test_a_ship_listed_twice_is_resolved_once(scene, visits):
    bop, galaxy = scene
    _settle(bop, galaxy)
    nc.bump_part_gen()
    visits.clear()
    nc.resolve_stale_part_slots([bop, galaxy, bop])
    assert visits == [bop, galaxy]


# ── A leaf learned late ──────────────────────────────────────────────────────

def test_a_leaf_learned_late_repushes_the_table_in_its_order(scene):
    """A ship posed BEFORE its leaf was known has its table pushed in
    sorted(poses) order. Learning the leaf re-pushes it AT ONCE in
    posed_part_names order -- what the hull pieces (synced by that push)
    and an emitter registration index -- not at the next step boundary.
    Nothing was resolved against the sorted table: no generation bump."""
    bop, _galaxy = scene
    late = _ship("BoP4", "birdofprey", None, at=(0.0, -300.0, 0.0))
    parts = articulation.parts_for_ship(bop)
    late._articulation_poses = {
        "left wing": articulation.target_pose(parts[0], "cruise"),
        "left wing01": articulation.target_pose(parts[1], "cruise"),
        "aaa": part_pose.IDENTITY}
    assert nc._posed_flag(late) == 1
    assert late.__dict__.get("_articulation_leaf") is None
    gen = nc.part_gen()
    late._articulation_leaf = LEAF
    names = articulation.posed_part_names(late)
    assert names == ("left wing", "left wing01", "aaa")
    _assert_table_matches(late)
    assert nc._slot_names[handle_of(late)] == names
    assert nc.part_gen() == gen


def test_a_new_order_before_any_resolution_bumps_the_generation(scene):
    """Once the leaf is known, every pose-table push records its names, not
    only resolve_part_slots: a later push in another order moves the
    generation even for a ship never resolved, so anything registered
    against the first order (an emitter's slots) reads stale."""
    late = _ship("BoP5", "birdofprey", "ships.BirdOfPrey",
                 at=(0.0, -300.0, 0.0))
    assert articulation.leaf_for(late) == LEAF
    _cruise(late)
    assert handle_of(late) not in nc._resolved_gen
    gen = nc.part_gen()
    _forced_name(late, None, None)
    assert nc.part_gen() == gen + 1
    _assert_table_matches(late)


def test_names_recorded_while_unposed_bump_when_posed_in_a_new_order(scene):
    """The names are recorded at an EMPTY-table push too (they are what a
    slot resolved now indexes): an emitter registered against the rig's
    names while the ship was unposed reads stale when the SPV poses a part
    no hardpoint rigged, which joins the names."""
    late = _ship("BoP6", "birdofprey", "ships.BirdOfPrey",
                 at=(0.0, -300.0, 0.0))
    assert articulation.leaf_for(late) == LEAF
    assert nc._posed_flag(late) == 0
    h = handle_of(late)
    assert nc._slot_names[h] == articulation.posed_part_names(late)
    gen = nc.part_gen()
    _forced_name(late, None, None)
    assert nc.part_gen() == gen + 1
