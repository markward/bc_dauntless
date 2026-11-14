"""The native articulation step's state and refusals, seen from Python
(native App layer Stage 3c, Task 12; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md §6; articulation_step.h).

* Python's writes of the two pose dicts (the SPV's force_*, a rebind) reach
  the native state whole, and the step goes on from them;
* after a set's walk the native state is read back into the dicts (the
  temporary bridge until Task 13 owns them);
* a rig, or a pose dict, Python cannot encode is a counted refusal: the
  ship holds its pose (articulation_refusals "rig" / "state");
* the mirror audit covers the rig, the leaf, the severed parts and the
  state.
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


def _hex_dicts(ship):
    d = ship.__dict__

    def pose(p):
        return (tuple(float(c).hex() for row in p[0] for c in row),
                tuple(float(c).hex() for c in p[1]))
    return ({n: pose(p) for n, p in d["_articulation_poses"].items()},
            {n: (pose(t[0]), t[1], float(t[2]).hex(), float(t[3]).hex())
             for n, t in d["_articulation_transitions"].items()})


def _hex_native(ship):
    _ps, _ts, _bad, poses, trs = _native(ship)

    def pose(r, t):
        return (tuple(c.hex() for c in r), tuple(c.hex() for c in t))
    return ({n: pose(r, t) for n, r, t in poses},
            {n: (pose(r, t), st, u.hex(), dur.hex())
             for n, r, t, st, u, dur in trs})


def test_the_step_runs_natively_and_is_read_back(bop):
    calls = []
    real = articulation.tick_ship
    try:
        articulation.tick_ship = lambda s, dt: calls.append(s)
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


def test_an_unencodable_pose_dict_is_a_counted_refusal(bop):
    _stage(2)
    held = _hex_native(bop)[0]
    bop._articulation_transitions = {"left wing": object()}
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
    _h.combat_set_art_state(h, [], None)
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
