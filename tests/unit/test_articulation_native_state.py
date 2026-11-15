"""The native articulation step's state and refusals, seen from Python
(native App layer Stage 3c, Tasks 12-13; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md §6; articulation_step.h).

* the two pose dicts are OWNED by the ship's C++ row
  (native_combat.OwnedPoseMap): a read is a fresh read-only mapping, never
  a __dict__ value; Python's writes (the SPV's force_*) are whole-value and
  the step goes on from them; a value that cannot be encoded raises at the
  setter;
* after a set's walk, in roster order, the render push (pose_sink) and on
  a flag flip the hull pieces' re-sync run in Python; a row an earlier
  ship's after-walk Python drops hands the pose state back into __dict__;
* a rig Python cannot encode is a counted refusal (articulation_refusals
  "rig"); so is a state only a native write can mark unrepresentable
  ("state", a counted guard): the ship holds its pose;
* the mirror audit covers the rig, the leaf, the severed parts and the
  state's mark.
"""
import importlib
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_art_state"),
    reason="native articulation step not built")

from engine.appc import articulated_part, articulation  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_subsystems  # noqa: E402
from engine.core.loop import TICK_DELTA  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

LEAF = "birdofprey"
WINGS = ("left wing", "left wing01")


def _ship(name, hardpoint, script, at=(0.0, 0.0, 0.0)):
    """loadspacehelper.CreateShip's order (SDK-forced): SetScript, the
    hardpoint reload (which snapshots the rig), SetupProperties."""
    ship = App.ShipClass_Create(name)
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


@pytest.fixture
def bop():
    assert nc._enabled
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "art_state")
    ship = _ship("BoP1", "birdofprey", "ships.BirdOfPrey")
    pset.AddObjectToSet(ship, ship.GetName())
    native_subsystems.reset_counts()
    try:
        yield ship
    finally:
        App.g_kSetManager.DeleteSet("art_state")
        App.g_kModelPropertyManager.ClearLocalTemplates()


def _stage(n=1):
    for _ in range(n):
        App.g_kTimerManager._time += TICK_DELTA
        native_subsystems.step_all(TICK_DELTA)


def _native(ship):
    return _h.combat_art_state(ship.__dict__["_nslot"])


def _row_ticks(calls):
    """A tick_ship spy recording only the ships WITH a row: an earlier
    test's set can still hold row-less ships (their rows forgotten), which
    keep the Python step until Stage 3e."""
    def tick_ship(ship, dt):
        if "_nslot" in ship.__dict__:
            calls.append(ship.GetName())
    return tick_ship


def _hex_dicts(ship):
    """The two pose mappings as Python's readers see them (the getters).
    Compared with _hex_native, it checks GETTER CONSISTENCY only: the row
    owns the state (Stage 3c Task 13), so the getters read the very values
    _hex_native dumps. The step's own values are pinned by the frozen
    oracle (tests/integration/test_native_articulation_differential.py)."""
    def pose(p):
        return (tuple(float(c).hex() for row in p[0] for c in row),
                tuple(float(c).hex() for c in p[1]))
    return ({n: pose(p) for n, p in ship._articulation_poses.items()},
            {n: (pose(t[0]), t[1], float(t[2]).hex(), float(t[3]).hex())
             for n, t in ship._articulation_transitions.items()})


def _hex_native(ship):
    _ps, _ts, _bad, poses, trs = _native(ship)

    def pose(r, t):
        return (tuple(c.hex() for c in r), tuple(c.hex() for c in t))
    return ({n: pose(r, t) for n, r, t in poses},
            {n: (pose(r, t), st, u.hex(), dur.hex())
             for n, r, t, st, u, dur in trs})


def test_the_step_runs_natively_and_is_read_through_the_getters(bop):
    calls = []
    real = articulation.tick_ship
    try:
        articulation.tick_ship = _row_ticks(calls)
        _stage(3)
    finally:
        articulation.tick_ship = real
    assert calls == []
    assert native_subsystems.counts()["articulation"] == 3
    poses_set, trs_set, bad, poses, trs = _native(bop)
    assert poses_set and trs_set and not bad
    assert [n for n, _r, _t in poses] == list(WINGS)
    assert [t[0] for t in trs] == list(WINGS)
    assert _hex_dicts(bop) == _hex_native(bop)


def test_a_forced_pose_reaches_the_native_state_and_the_step_goes_on(bop):
    _stage(3)
    articulation.force_pose(bop, "red")         # the SPV's NIF-side pose
    poses_set, trs_set, _bad, poses, trs = _native(bop)
    assert trs == []                            # dropped by the force
    red = {n: articulation.target_pose(p, "red")
           for n, p in zip(WINGS, articulation.parts_for_ship(bop))}
    assert {n: (r, t) for n, r, t in poses} == {
        n: (tuple(c for row in p[0] for c in row), tuple(p[1]))
        for n, p in red.items()}
    _stage(1)                                   # cruise: on its way again
    assert len(_native(bop)[4]) == len(WINGS)
    assert _hex_dicts(bop) == _hex_native(bop)


def test_an_unencodable_write_raises_and_changes_nothing(bop):
    _stage(2)
    held = _hex_native(bop)
    with pytest.raises(TypeError):
        bop._articulation_transitions = {"left wing": object()}
    with pytest.raises(TypeError):
        bop._articulation_poses = {"left wing": ((1, 0), (0, 0, 0))}
    with pytest.raises(TypeError):
        bop._articulation_poses = {7: ((1, 0, 0), (0, 1, 0), (0, 0, 1))}
    with pytest.raises(TypeError):              # in place: owned, read-only
        bop._articulation_poses["left wing"] = None
    assert _hex_native(bop) == held
    assert _native(bop)[2] is False


def test_an_unrepresentable_state_is_a_counted_refusal(bop):
    """Only a direct native write can mark the state unrepresentable (the
    setter raises first): the step refuses the ship, counted, until a
    representable write."""
    _stage(2)
    held = _hex_native(bop)[0]
    _h.combat_set_art_state_unrepresentable(bop.__dict__["_nslot"])
    assert _native(bop)[2] is True              # unrepresentable
    _stage(4)
    assert native_subsystems.articulation_refusals()["state"] == 4
    assert _hex_native(bop)[0] == held          # held its pose
    articulation.force_pose(bop, None)          # representable again
    _stage(1)
    assert native_subsystems.articulation_refusals()["state"] == 4
    assert native_subsystems.counts()["articulation"] == 3


def test_an_unencodable_rig_is_a_counted_refusal(bop):
    _stage(2)
    held = _hex_native(bop)[0]
    part = articulated_part.ArticulatedPartProperty_Create("left wing")
    part.SetStateAngle("cruise", float("inf"))  # its pose math raises
    snap = dict(articulated_part._BY_LEAF)
    try:
        articulated_part.restore({**snap, LEAF: (part,)})
        assert _h.combat_rig_unrepresentable(LEAF)
        _stage(3)
        assert native_subsystems.articulation_refusals()["rig"] == 3
        assert _hex_native(bop)[0] == held
        nc._failures.clear()
        nc.audit_mirror()
        assert nc.audit_failures() == []        # the mark is what is due
    finally:
        articulated_part.restore(snap)
    assert not _h.combat_rig_unrepresentable(LEAF)


def test_the_audit_covers_rig_leaf_detached_and_state(bop):
    _stage(2)
    h = bop.__dict__["_nslot"]
    nc._failures.clear()
    nc.audit_mirror()
    assert nc.audit_failures() == []
    _h.combat_set_art_leaf(h, "galaxy")
    _h.combat_set_art_detached(h, ["left wing"])
    _h.combat_set_art_state_unrepresentable(h)
    _h.combat_set_rig("someleaf", [])
    good = _h.combat_get_rig(LEAF)
    _h.combat_set_rig(LEAF, good[:1])
    nc._failures.clear()
    nc.audit_mirror()
    failures = set(nc.audit_failures())
    for want in (("ShipClass", "art_leaf"), ("ShipClass", "art_detached"),
                 ("ShipClass", "art_state"), ("rig", LEAF)):
        assert want in failures, (want, failures)
    nc._failures.clear()


# ── Task 13: the pose state is owned by C++ (spec §6.3-6.4) ─────────────────

#: Every Python name the articulation state used to keep on a ship.
_STATE_KEYS = ("_articulation_poses", "_articulation_transitions",
               "_rigless_key", "_rigless_gen")


def test_pose_state_never_in_dict(bop):
    """The two pose dicts are C++-owned: after 120 ticks of a swinging BoP
    none of the articulation state is in its __dict__, and the getter reads
    the native state."""
    _stage(120)
    assert not [k for k in _STATE_KEYS if k in bop.__dict__], [
        k for k in _STATE_KEYS if k in bop.__dict__]
    _ps, _ts, _bad, poses, _trs = _native(bop)
    assert [n for n, _r, _t in poses] == list(WINGS)
    assert _hex_dicts(bop) == _hex_native(bop)


def test_render_push_after_walk(bop, monkeypatch):
    """The render node push (pose_sink) of a swinging BoP runs after the
    set's walk, never inside it, and has run by the end of step_all."""
    from engine.appc import pose_sink
    state = {"in_walk": False}
    overrides = {}
    pushes = []
    real_run = _h.combat_subsys_run

    class _Wrapped:
        def __getattr__(self, name):
            return getattr(_h, name)

        @staticmethod
        def combat_subsys_run(*a, **k):
            state["in_walk"] = True
            try:
                return real_run(*a, **k)
            finally:
                state["in_walk"] = False

    def sink(ship):
        pushes.append(state["in_walk"])
        overrides[ship.GetName()] = dict(ship._articulation_poses)

    monkeypatch.setattr(native_subsystems, "_h", _Wrapped())
    monkeypatch.setattr(pose_sink, "_sink", sink)
    _stage(1)
    assert pushes == [False]                     # once, after the walk
    _ps, _ts, _bad, poses, _trs = _native(bop)
    assert set(overrides["BoP1"]) == {n for n, _r, _t in poses}
    assert _hex_dicts(bop)[0] == _hex_native(bop)[0]


def test_flag_flip_resyncs_hull_pieces(bop, monkeypatch):
    """A BoP that gains a target swings its wings home (red is identity):
    the stage whose step flips its has_posed_parts flag re-pushes its hull
    pieces (hull_bounds.sync_native_pieces, against the empty table)."""
    from engine.appc import hull_bounds
    pset = App.g_kSetManager.GetSet("art_state")
    other = _ship("Gal1", "galaxy", "ships.Galaxy", at=(50.0, 0.0, 0.0))
    pset.AddObjectToSet(other, other.GetName())
    _stage(150)                                  # settled in cruise
    h = bop.__dict__["_nslot"]
    assert _h.combat_dump(h)["has_posed_parts"] == 1
    calls = []
    real = hull_bounds.sync_native_pieces

    def spy(ship, names):
        calls.append((ship.GetName(), tuple(names)))
        return real(ship, names)
    monkeypatch.setattr(hull_bounds, "sync_native_pieces", spy)
    bop.SetTarget(other)
    for _tick in range(300):
        calls.clear()
        _stage(1)
        if _h.combat_dump(h)["has_posed_parts"] == 0:
            break
    else:
        pytest.fail("the wings never reached identity")
    assert ("BoP1", ()) in calls, calls


def test_spawn_does_not_tick_every_ship_in_python(bop, monkeypatch):
    """A ship spawn reloads its hardpoint file (SDK loadspacehelper), which
    re-snapshots its rig and bumps the articulation generation: no ship with
    a row runs the Python tick_ship for it (the rigless memo is gone)."""
    _stage(2)
    calls = []
    monkeypatch.setattr(articulation, "tick_ship", _row_ticks(calls))
    before = articulated_part.generation()
    pset = App.g_kSetManager.GetSet("art_state")
    other = _ship("Gal1", "galaxy", "ships.Galaxy", at=(50.0, 0.0, 0.0))
    pset.AddObjectToSet(other, other.GetName())
    assert articulated_part.generation() != before
    _stage(2)
    assert calls == []
    assert "_rigless_gen" not in other.__dict__
    assert "_rigless_key" not in other.__dict__


def test_a_row_dropped_after_the_walk_loses_a_later_ships_push(
        bop, monkeypatch):
    """An earlier ship's after-walk handler (its render push) leaves a later
    ship with no row (row-less via forget_rows (3e Task 6)): the later
    ship's pose state, stepped natively in that walk, is handed back into
    its __dict__ (as every owned field is). Its own render push that tick
    is lost: the stage's native roster holds no Python object (Stage 3e
    Task 8), and the handle the walk ran it under no longer finds it in
    native_combat._registry (the ruling for a ship collected mid-walk:
    only its Python hand-off is lost; forget_rows is tests only)."""
    from engine.appc import pose_sink
    pset = App.g_kSetManager.GetSet("art_state")
    late = _ship("BoP2", "birdofprey", "ships.BirdOfPrey",
                 at=(80.0, 0.0, 0.0))
    pset.AddObjectToSet(late, late.GetName())
    _stage(2)
    seen = {}
    pushed = []

    def sink(ship):
        pushed.append(ship.GetName())
        if ship is bop and "_nslot" in late.__dict__:
            seen["stepped"] = _hex_native(late)
            forget_row(late)
        if ship is late:
            seen["after"] = _hex_dicts(late)
    monkeypatch.setattr(pose_sink, "_sink", sink)
    from engine.appc import native_motion
    lost = native_motion.counts()["collected_skips"]
    _stage(1)
    assert "_nslot" not in late.__dict__
    assert pushed == ["BoP1"], pushed
    # The lost push is counted with motion's collected-ship skips (the
    # Task 8 ruling; final fix wave).
    assert native_motion.counts()["collected_skips"] == lost + 1
    assert _hex_dicts(late) == seen["stepped"]
    # The state is a plain __dict__ value now (a row-less ship's parts hold
    # this pose: an articulation no_row refusal from the next stage).
    assert "_articulation_poses" in late.__dict__  # owned-guard: a row-less or handed-back value, or a test fixture
