"""Articulation is C (C runtime phase 2 Task 16; native/src/host/
articulation_native.h; spec docs/superpowers/specs/2026-11-21-c-runtime-
phase2-native-objects-design.md §3 "Pulled in").

The behaviour contract is tests/fixtures/p2_articulation_queries_vectors
(replayed by tests/unit/test_p2_contracts_b.py); these pin the shape:

* no Python attribute or descriptor holds a ship's leaf or pose state: they
  are its native record's members, kept across a lost row (the parked
  record) and pushed into the row's leaf id;
* the template is a native record inside the object, its methods C, and a
  Python patch of one changes Python callers only (the rig push and the
  queries read the record);
* the rig store pushes every change to the mirror by value;
* every write refuses off the main thread, nothing written;
* the attribution table answers the box rule, the model's cached answers
  and the SPV preview natively.
"""
from tests.helpers import main_thread
import sys
import threading

import pytest

import _dauntless_host as _h

from engine.appc import (articulated_part, articulation, native_combat,
                         part_pose, part_severance, physical_parents)
from engine.appc.articulated_part import ArticulatedPartProperty
from engine.appc.ships import ShipClass, ShipClass_Create
from tests.helpers import art_members, row_growth

LEAF = "nativeartleaf"


def _part(name="native wing", angle=40.0):
    p = ArticulatedPartProperty(name)
    p.SetAnchor(0.2, 0.0, 0.0)
    p.SetTransitionSeconds(1.0)
    p.SetStatePose("warp", 0.0, 0.0, 0.0, 0.0, angle, 0.0)
    p.SetBreakFraction(0.25)
    return p


def _ship(leaf=LEAF, parts=None):
    art_members.set_rig(leaf, (_part(),) if parts is None else parts)
    s = ShipClass_Create("NativeArt")
    art_members.set_leaf(s, leaf)
    return s


@pytest.fixture
def off_main(monkeypatch):
    def go():
        main_thread.name_main(monkeypatch, threading.get_ident() + 1)
    return go


# ── no attribute ─────────────────────────────────────────────────────────────

def test_no_attribute_or_descriptor_holds_the_ship_state():
    from engine.appc.objects import ObjectClass
    for cls in (ObjectClass, ShipClass):
        for name in ("_articulation_leaf", "_articulation_poses",
                     "_articulation_transitions"):
            assert name not in vars(cls), (cls, name)
    s = _ship()
    articulation.force_pose(s, "warp")
    assert not {"_articulation_leaf", "_articulation_poses",
                "_articulation_transitions"} & set(vars(s))
    assert art_members.leaf(s) == LEAF
    assert set(articulation.posed_part_names(s)) == {"native wing"}
    for name in ("PartLeafField", "OwnedPoseMap", "push_rig",
                 "push_all_rigs", "push_art_leaf", "push_art_dev_override"):
        assert not hasattr(native_combat, name), name
    for name in ("_dev_override", "_derived_boxes", "_leaf_models"):
        assert not hasattr(articulation, name), name
    assert not hasattr(articulated_part, "_BY_LEAF")
    assert not hasattr(part_severance, "_mount_parts")
    assert not hasattr(physical_parents, "_preview")


def test_the_leaf_is_the_record_member_and_the_row_id():
    s = _ship()
    h = _h.handle_of(s)
    assert _h.combat_dump(h)["art_leaf"] == LEAF
    art_members.set_leaf(s, "MixedCase")
    assert art_members.leaf(s) == "MixedCase"
    assert _h.combat_dump(h)["art_leaf"] == "mixedcase"
    art_members.set_leaf(s, None)
    assert _h.combat_dump(h)["art_leaf"] is None


def test_the_leaf_and_the_poses_survive_a_lost_row():
    """The parked record keeps them (objects_native.h THE PARKED RECORD)."""
    from tests.helpers.rowless import forget_row
    s = _ship()
    articulation.force_pose(s, "warp")
    want = articulation.pose_for_part(s, "native wing")
    assert not part_pose.is_identity(want)
    forget_row(s)
    assert _h.handle_of(s) is None
    assert art_members.leaf(s) == LEAF
    assert articulation.pose_for_part(s, "native wing") == want
    assert articulation.posed_part_names(s) == ("native wing",)


# ── the template ─────────────────────────────────────────────────────────────

def test_the_template_is_native_and_its_methods_are_c():
    p = _part()
    assert isinstance(p, _h.ArticulatedPartBase)
    for name in ("SetAnchor", "SetStatePose", "pose_for", "GetName",
                 "authored_states"):
        assert type(vars(ArticulatedPartProperty)[name]).__name__ == \
            "method_descriptor", name
    assert p.anchor == (0.2, 0.0, 0.0)
    assert p.transition_seconds == 1.0
    assert p.break_fraction == 0.25
    assert p.authored_states() == ("warp",)
    assert p.pose6_for("warp") == (0.0, 0.0, 0.0, 0.0, 40.0, 0.0)
    assert p.pose6_for("red") is None
    assert p.pose_for("red") == part_pose.IDENTITY
    with pytest.raises(ValueError, match="unknown articulation state"):
        p.SetStatePose("purple", 0, 0, 0, 0, 0, 0)


def test_a_patch_of_pose_for_reaches_python_callers_only(monkeypatch):
    s = _ship()
    want = articulation.time_to_reach(s, "warp")
    monkeypatch.setattr(ArticulatedPartProperty, "pose_for",
                        lambda self, st: part_pose.IDENTITY)
    assert articulation.time_to_reach(s, "warp") == want
    assert articulation.target_pose(_part(), "warp") != part_pose.IDENTITY
    p = articulated_part.parts_for_leaf(LEAF)[0]
    assert p.pose_for("warp") == part_pose.IDENTITY    # the Python caller


def test_the_store_pushes_every_change_to_the_mirror():
    p = _part(angle=10.0)
    art_members.set_rig(LEAF, (p,))
    got = _h.art_rig_pushed(LEAF)
    assert [e[0] for e in got] == ["native wing"]
    before = got[0][3]["warp"]
    p.SetStatePose("warp", 0.0, 0.0, 0.0, 0.0, 80.0, 0.0)  # held: re-pushed
    assert _h.art_rig_pushed(LEAF)[0][3]["warp"] != before
    gen = articulated_part.generation()
    articulated_part.restore({})
    assert articulated_part.generation() == gen + 1
    assert _h.art_rig_pushed(LEAF) is None
    assert articulated_part.parts_for_leaf(LEAF) == ()


_PY311_GC = pytest.mark.skipif(
    sys.version_info >= (3, 12),
    reason="3.12+ runs a collection at the eval breaker, never inside an "
           "allocation")


@_PY311_GC
def test_the_pushed_rig_read_is_the_rig_before_any_python_runs():
    """CPA-66 (T20 slice 20-G5b fix round 1, review X m-1): art_rig_pushed
    copies the leaf's rig before it builds any Python object, so a
    collection's callback that pushes another rig for the leaf meanwhile
    does not reach the answer; the next read sees the new rig. Called bare
    (no helper between the read and the callback)."""
    import gc
    a = (_part("left part", 10.0), _part("right part", 20.0),
         _part("aft part", 30.0))
    art_members.set_rig(LEAF, a)
    want = _h.art_rig_pushed(LEAF)
    assert [e[0] for e in want] == ["left part", "right part", "aft part"]
    ran = []

    def repush_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            art_members.set_rig(LEAF, (_part("other", 80.0),))

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.set_threshold(1)
        gc.callbacks.append(repush_meanwhile)
        gc.enable()
        got = _h.art_rig_pushed(LEAF)
    finally:
        gc.callbacks.remove(repush_meanwhile)
        gc.set_threshold(*threshold)
        if not was_enabled:
            gc.disable()
        del hold
    assert ran, "no collection ran inside the read"
    assert got == want
    assert [e[0] for e in _h.art_rig_pushed(LEAF)] == ["other"]


def _pose(angle):
    return (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            (angle, 0.0, 0.0))


def _collect_during(read, meanwhile):
    """Run ``read()`` bare with a collection due at its first allocation;
    the collection's callback runs ``meanwhile()`` once. The answer."""
    import gc
    ran = []

    def cb(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            meanwhile()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.set_threshold(1)
        gc.callbacks.append(cb)
        gc.enable()
        got = read()
    finally:
        gc.callbacks.remove(cb)
        gc.set_threshold(*threshold)
        if not was_enabled:
            gc.disable()
        del hold
    assert ran, "no collection ran inside the read"
    return got


@_PY311_GC
def test_a_poses_read_is_the_state_before_any_python_runs():
    """CPA-66 (T20 slice 20-Xa P1; 20-I3a review X m-6): art_poses copies
    the ship's poses before it builds a key or a pose, so a collection's
    callback that writes the same ship's poses meanwhile does not reach
    the answer (the old loop read the record while it allocated); the next
    read sees the new poses. Called bare."""
    s = _ship()
    _h.art_state_put(s, poses={"a": _pose(1.0), "b": _pose(2.0),
                               "c": _pose(3.0)})
    want = _h.art_poses(s)
    other = {"x": _pose(7.0), "y": _pose(8.0), "z": _pose(9.0)}
    got = _collect_during(lambda: _h.art_poses(s),
                          lambda: _h.art_state_put(s, poses=other))
    assert got == want
    assert set(_h.art_poses(s)) == {"x", "y", "z"}


@_PY311_GC
def test_a_transitions_read_is_the_state_before_any_python_runs():
    """CPA-66 (20-Xa P1, the same loop's twin): art_transitions and
    transitions_of copy the ship's transitions before they build any
    Python object. Called bare."""
    s = _ship()
    for read in (_h.art_transitions, articulation.transitions_of):
        _h.art_state_put(s, transitions={
            "a": (_pose(1.0), "warp", 0.25, 1.0),
            "b": (_pose(2.0), "warp", 0.5, 2.0)})
        want = read(s)
        other = {"x": (_pose(7.0), "red", 0.75, 3.0),
                 "y": (_pose(8.0), "red", 0.125, 4.0)}
        got = _collect_during(
            lambda: read(s),
            lambda: _h.art_state_put(s, transitions=other))
        assert got == want, read
        assert set(read(s)) == {"x", "y"}


# ── off the main thread ─────────────────────────────────────────────────────

def test_every_write_refuses_off_the_main_thread(off_main):
    s = _ship()
    p = articulated_part.parts_for_leaf(LEAF)[0]
    poses_before = art_members.poses(s)
    off_main()
    # Each refusal is that entry's own: its name leads the message (some
    # other RuntimeError met off the main thread would not).
    for door, call in (
            ("ArticulatedPartProperty.SetAnchor", lambda: p.SetAnchor(9.0, 9.0, 9.0)),
            ("ArticulatedPartProperty.SetStatePose", lambda: p.SetStatePose("red", 1, 1, 1, 1, 1, 1)),
            ("set_dev_override", lambda: articulation.set_dev_override("warp")),
            ("art_set_leaf", lambda: art_members.set_leaf(s, "other")),
            ("force_pose", lambda: articulation.force_pose(s, "warp")),
            ("art_rig_reset", lambda: articulated_part.reset()),
            ("set_preview", lambda: physical_parents.set_preview(LEAF, {"a": None}))):
        with pytest.raises(RuntimeError) as e:
            call()
        assert str(e.value).startswith(door + ":"), e.value
    assert p.anchor == (0.2, 0.0, 0.0)
    assert p.pose6_for("red") is None
    assert articulation.dev_override() is None
    assert art_members.leaf(s) == LEAF
    assert art_members.poses(s) == poses_before
    assert articulated_part.parts_for_leaf(LEAF) == (p,)


def test_the_rig_push_and_the_leaf_seams_refuse_off_the_main_thread_first(
        off_main):
    """CPA-53 (final review I1): art_rig_push_all and the TEST seams
    art_set_leaf_boxes / art_set_leaf_model check the thread FIRST, so off
    it each refuses with its door's articulation message and nothing is
    written. Each write is armed to show: the mirror's rigs and globals
    dropped while the store keeps the rig and the dev override (the push
    would put both back, as configure's does below), and a leaf's boxes
    and model handle set (each seam would replace them)."""
    leaf = "nativeartseams"
    art_members.set_rig(LEAF, (_part(),))
    articulation.set_dev_override("warp")
    _h.art_set_leaf_boxes(leaf, {"armed": ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))})
    _h.art_set_leaf_model(leaf, 41)
    boxes = _h.art_part_boxes_for(leaf)
    assert boxes
    native_combat.forget_rows()
    _h.combat_clear()                 # the mirror's rigs and globals
    assert _h.art_rig_pushed(LEAF) is None
    assert _h.combat_dump_globals()["art_dev_override"] == -1
    off_main()
    for door, call in (
            ("art_rig_push_all", lambda: _h.art_rig_push_all()),
            ("art_set_leaf_boxes", lambda: _h.art_set_leaf_boxes(leaf, None)),
            ("art_set_leaf_model", lambda: _h.art_set_leaf_model(leaf, 7))):
        with pytest.raises(RuntimeError) as e:
            call()
        assert str(e.value).startswith(
            door + ": articulation's state is written on the main thread "
            "only"), e.value
    assert _h.art_rig_pushed(LEAF) is None
    assert _h.combat_dump_globals()["art_dev_override"] == -1
    assert _h.art_leaf_model(leaf) == 41
    assert _h.art_part_boxes_for(leaf) == boxes
    _h.test_set_main_ident(None)
    native_combat.configure()         # its push: the armed state was real
    assert _h.art_rig_pushed(LEAF) is not None
    assert _h.combat_dump_globals()["art_dev_override"] == 3
    _h.art_attribution_forget(boxes=True, leaf=leaf)


class _NoShip:
    """A bad argument: no ObjectClass, no GetScript."""


def test_leaf_for_refuses_off_the_main_thread_first(off_main, monkeypatch):
    """m15 / R-t16-1: leaf_for fills the ship's leaf cache (a record write)
    after asking the ship script, so THE MAIN-THREAD RULE is checked FIRST:
    off the main thread a ship or a bad argument raises RuntimeError, the
    script is never asked and the cache is untouched."""
    asked = []
    from engine.appc import override_routing
    for name in ("hardpoint_leaf_for_script", "hardpoint_leaf_for_ship"):
        real = getattr(override_routing, name)
        monkeypatch.setattr(override_routing, name,
                            lambda a, _r=real, _n=name: asked.append(_n) or _r(a))
    s = ShipClass_Create("NativeArtUnresolved")
    bad = _NoShip()
    assert art_members.leaf(s) is None
    off_main()
    for arg in (s, bad, None):
        # The refusal is the object rule's door (its entry name leads the
        # message), not leaf_for's own "no native record" for bad / None.
        with pytest.raises(RuntimeError) as e:
            articulation.leaf_for(arg)
        assert str(e.value).startswith(
            "%s.art_leaf_for:" % type(arg).__name__), e.value
    assert asked == []
    assert art_members.leaf(s) is None
    assert "_articulation_leaf" not in vars(bad)


def test_set_script_refuses_off_the_main_thread_before_the_script(off_main):
    """Final review m1 (CC-5): ShipClass.SetScript writes the script, then
    resolves the leaf (a record write), so THE MAIN-THREAD RULE is checked
    FIRST: off the main thread the refusal is SetScript's own and neither
    the script nor the leaf is written."""
    s = ShipClass_Create("NativeArtSetScript")
    before = s.GetScript()
    assert art_members.leaf(s) is None
    off_main()
    with pytest.raises(RuntimeError) as e:
        s.SetScript("ships.Galaxy")
    assert str(e.value).startswith("ShipClass.SetScript:"), e.value
    assert "nothing was written" in str(e.value)
    assert s.GetScript() == before
    assert art_members.leaf(s) is None


def test_posed_part_names_fills_no_leaf_cache_off_the_main_thread(
        off_main, monkeypatch):
    """posed_part_names resolves the leaf through leaf_for, so a read that
    would FILL the leaf cache is refused off the main thread before the ship
    script is asked (checkpoint A sweep A9a item 7; A6-4 fix round 1 did it
    in leaf_for); a ship whose leaf is kept answers anywhere."""
    asked = []
    from engine.appc import override_routing
    for name in ("hardpoint_leaf_for_script", "hardpoint_leaf_for_ship"):
        real = getattr(override_routing, name)
        monkeypatch.setattr(override_routing, name,
                            lambda a, _r=real, _n=name: asked.append(_n) or _r(a))
    fresh = ShipClass_Create("NativeArtUnresolvedPosed")
    kept = _ship()
    names = articulation.posed_part_names(kept)
    del asked[:]
    off_main()
    with pytest.raises(RuntimeError) as e:
        articulation.posed_part_names(fresh)
    assert str(e.value).startswith("posed_part_names:"), e.value
    assert asked == []
    assert art_members.leaf(fresh) is None
    assert articulation.posed_part_names(kept) == names


# ── the dev override ─────────────────────────────────────────────────────────

def test_the_dev_override_is_the_steps_global():
    articulation.set_dev_override("warp")
    assert articulation.dev_override() == "warp"
    assert _h.art_dev_override_code() == 3
    s = _ship()
    assert articulation.time_to_reach(s, "warp") == 0.0
    with pytest.raises(ValueError):
        articulation.set_dev_override("nope")
    articulation.reset()
    assert articulation.dev_override() is None


# ── attribution ──────────────────────────────────────────────────────────────

_BOXES = {"wing": ((-1.0, -1.0, -1.0), (-0.2, 1.0, 1.0)),
          "body": ((-0.3, -1.0, -1.0), (0.3, 1.0, 1.0))}


def test_the_box_rule_the_model_answers_and_the_preview():
    art_members.set_boxes(LEAF, _BOXES)
    assert articulation.part_boxes_for(LEAF) == _BOXES
    assert part_severance.part_for_point(LEAF, (-0.8, 0.0, 0.0)) == "wing"
    assert part_severance.part_for_point(LEAF, (-0.25, 0.0, 0.0)) is None
    # No model: the box rule; a model's answer is cached per rounded point.
    assert part_severance.part_for_mount(LEAF, (-0.8, 0.0, 0.0)) == "wing"
    art_members.set_mount_part(LEAF, (0.1, 0.0, 0.0), "wing")
    assert part_severance.part_for_mount(LEAF, (0.1000000001, 0.0, 0.0)) \
        == "wing"
    prop = physical_parents.PropRef("Mount", "body")
    assert physical_parents.source_for(LEAF, prop) == "set"
    assert physical_parents.part_for_property(LEAF, prop, (-0.8, 0, 0)) \
        == "body"
    physical_parents.set_preview(LEAF, {"Mount": None})
    assert physical_parents.source_for(LEAF, prop) == "auto"
    physical_parents.clear_preview(LEAF)
    missing = physical_parents.PropRef("Mount", "no such part")
    assert physical_parents.source_for(LEAF, missing) == "missing"


def test_a_missing_parent_warns_once(capsys):
    art_members.set_boxes(LEAF, _BOXES)
    missing = physical_parents.PropRef("Mount", "gone")
    for _ in range(3):
        physical_parents.part_for_property(LEAF, missing, (-0.8, 0.0, 0.0))
    err = capsys.readouterr().err
    assert err.count("[physical-parents]") == 1
    assert "'gone'" in err


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
def test_a_bad_pose_write_raises_and_changes_nothing(row):
    """The deleted OwnedPoseMap's validation (Stage 3e setter rule): a value
    that is no {str: 3x3 + 3 numbers} mapping raises TypeError, nothing
    written, with or without a row."""
    from tests.helpers.rowless import forget_row
    s = _ship()
    articulation.force_pose(s, "warp")
    if not row:
        forget_row(s)
    before = (art_members.poses(s), art_members.transitions(s))
    for bad in (5, {"w": 5}, {7: part_pose.IDENTITY},
                {"w": ((1, 0, 0), (0, 1, 0)), }):
        with pytest.raises(TypeError):
            art_members.put(s, poses=bad)
    with pytest.raises(TypeError):
        art_members.put(s, transitions={"w": (part_pose.IDENTITY, "purple",
                                              0.0, 1.0)})
    assert (art_members.poses(s), art_members.transitions(s)) == before


# ── routed by TYPE (checkpoint A sweep A6-4b, Ruling CPA-17 OD-A1) ───────────

POSE = part_pose.pose_from6((0.0, 0.0, 0.0, 0.0, 45.0, 0.0))
POSE2 = part_pose.pose_from6((0.0, 0.0, 0.0, 0.0, 20.0, 0.0))


def test_a_prerecord_ship_keeps_its_leaf_in_the_record():
    """Type decides, not "has a record": a ShipClass whose __init__ never
    ran has no row and no parked record yet, and is still a ship. Its leaf
    and pose state are read as the defaults and written into the record
    (made parked); no attribute is grown and none is consulted."""
    ship = ShipClass.__new__(ShipClass)
    assert _h.handle_of(ship) is None
    # A read before any write: the defaults, whatever attributes say.
    ship._articulation_leaf = "fromanattribute"
    ship._articulation_poses = {"native wing": POSE}
    assert art_members.leaf(ship) is None
    assert articulation.pose_for_part(ship, "native wing") == part_pose.IDENTITY
    assert art_members.poses(ship) is None
    del ship._articulation_leaf, ship._articulation_poses
    # A write lands in the record.
    art_members.set_leaf(ship, "PreRecord")
    assert art_members.leaf(ship) == "PreRecord"
    assert articulation.leaf_for(ship) == "PreRecord"
    art_members.set_rig(LEAF, (_part(),))
    art_members.set_leaf(ship, LEAF)
    articulation.force_part_pose(ship, "native wing", POSE)
    assert articulation.pose_for_part(ship, "native wing") == POSE
    assert not {"_articulation_leaf", "_articulation_poses",
                "_articulation_transitions"} & set(vars(ship))


def test_pose_for_part_views_the_state_again_after_the_parts_getname():
    """A part that is no template is asked for its GetName, which is Python
    and may add rows (the record moves) and write the ship's poses: the
    pose answered is the state's AFTER the call, never one read through a
    record pointer held across it (A64-7)."""
    s = _ship()
    articulation.force_part_pose(s, "native wing", POSE)
    kept = []
    moved = []
    from engine.appc.objects import DamageableObject
    row_growth.prepare(_h.handle_of(s), DamageableObject, kept)

    class _Part:
        def GetName(self):
            # New rows until the ship's own row has MOVED (whatever the
            # table's capacity was when this test began), proved by the
            # row's address.
            moved.append(row_growth.grow_until_moved(
                _h.handle_of(s), ShipClass, kept))
            art_members.put(s, poses={"native wing": POSE2})
            return "native wing"

    assert articulation.pose_for_part(s, _Part()) == POSE2
    assert moved == [True]


class _NoRecord:
    """An object that is no ObjectClass, with everything the deleted
    attribute arms read or wrote."""
    _articulation_leaf = LEAF
    _articulation_poses = {"native wing": POSE}
    _articulation_transitions = {}


_SHIP_ENTRIES = (
    # (name, call(ship), is a write)
    ("art_leaf", lambda s: _h.art_leaf(s), False),
    ("art_poses", lambda s: _h.art_poses(s), False),
    ("art_transitions", lambda s: _h.art_transitions(s), False),
    ("transitions_of", lambda s: articulation.transitions_of(s), False),
    ("pose_for_part", lambda s: articulation.pose_for_part(s, "native wing"),
     False),
    ("posed_part_names", lambda s: articulation.posed_part_names(s), False),
    ("time_to_reach", lambda s: articulation.time_to_reach(s, "warp"), False),
    ("part_transform_point",
     lambda s: articulation.part_transform_point(s, (1.0, 0.0, 0.0),
                                                 "native wing"), False),
    ("part_transform_vector",
     lambda s: articulation.part_transform_vector(s, (1.0, 0.0, 0.0),
                                                  "native wing"), False),
    ("art_live_part",
     lambda s: art_members.live_part(s, "native wing", None), False),
    ("part_for_live_point",
     lambda s: part_severance.part_for_live_point(s, (1.0, 0.0, 0.0)), False),
    ("leaf_for", lambda s: articulation.leaf_for(s), True),
    ("art_set_leaf", lambda s: _h.art_set_leaf(s, "x"), True),
    ("force_pose", lambda s: articulation.force_pose(s, "warp"), True),
    ("force_part_pose",
     lambda s: articulation.force_part_pose(s, "native wing", POSE), True),
    ("force_state_poses",
     lambda s: articulation.force_state_poses(s, {"native wing": POSE}),
     True),
)


@pytest.mark.parametrize("name,call,write", _SHIP_ENTRIES,
                         ids=[e[0] for e in _SHIP_ENTRIES])
def test_articulation_refuses_a_non_object_after_the_thread_check(
        name, call, write, off_main):
    """A ship argument that is no ObjectClass (None too) has no native
    record: RuntimeError "<entry>: no native record (<type>)", the entry
    the one called, none of its attributes read or written (Ruling CPA-17
    OD-A2, CPA-36). A write checks the thread FIRST: off the main thread
    the refusal is the thread's."""
    art_members.set_rig(LEAF, (_part(),))
    for ship, tname in ((_NoRecord(), "_NoRecord"), (None, "NoneType")):
        before = dict(vars(ship)) if ship is not None else None
        with pytest.raises(RuntimeError) as e:
            call(ship)
        assert str(e.value) == "%s: no native record (%s)" % (name, tname)
        if ship is not None:
            assert vars(ship) == before
    if write:
        off_main()
        with pytest.raises(RuntimeError) as e:
            call(_NoRecord())
        # Not the no-record refusal pinned above: the thread's came first.
        assert str(e.value) != "%s: no native record (_NoRecord)" % name


_WRITE_DOORS = (
    ("art_set_leaf", lambda s: _h.art_set_leaf(s, "x")),
    # A leaf of the wrong type: the thread is refused before it is looked at.
    ("art_set_leaf", lambda s: _h.art_set_leaf(s, 5)),
    ("leaf_for", lambda s: articulation.leaf_for(s)),
    ("force_pose", lambda s: articulation.force_pose(s, "warp")),
    ("force_part_pose",
     lambda s: articulation.force_part_pose(s, "native wing", POSE)),
    ("force_state_poses",
     lambda s: articulation.force_state_poses(s, {"native wing": POSE})),
    # Reads that fill the leaf cache when it is empty (a record write).
    ("posed_part_names", lambda s: articulation.posed_part_names(s)),
    ("time_to_reach", lambda s: articulation.time_to_reach(s, "warp")),
    ("part_transform_point",
     lambda s: articulation.part_transform_point(s, (1.0, 0.0, 0.0),
                                                 "native wing")),
    ("part_for_live_point",
     lambda s: part_severance.part_for_live_point(s, (1.0, 0.0, 0.0))),
)


@pytest.mark.parametrize("name,call", _WRITE_DOORS,
                         ids=["%d-%s" % (i, e[0])
                              for i, e in enumerate(_WRITE_DOORS)])
def test_a_write_door_checks_the_thread_first_for_a_real_ship(
        name, call, off_main, monkeypatch):
    """THE MAIN-THREAD RULE is checked FIRST for an ObjectClass too (fix
    round 1, M5 / m2): off the main thread a real ship whose leaf is not
    resolved yet gets the thread's refusal from every write door, and from
    every read that would fill the leaf cache, before the ship script is
    asked, an argument is validated or anything is written."""
    asked = []
    from engine.appc import override_routing
    for fn in ("hardpoint_leaf_for_script", "hardpoint_leaf_for_ship"):
        real = getattr(override_routing, fn)
        monkeypatch.setattr(override_routing, fn,
                            lambda a, _r=real, _n=fn: asked.append(_n) or _r(a))
    art_members.set_rig(LEAF, (_part(),))
    s = ShipClass_Create("NativeArtUnresolved")
    assert art_members.leaf(s) is None
    off_main()
    with pytest.raises(RuntimeError) as e:
        call(s)
    # leaf_for's own door is the object rule's (objects::main_only).
    door = "ShipClass.art_leaf_for" if name == "leaf_for" else name
    assert str(e.value).startswith(door + ":"), e.value
    assert asked == []
    assert art_members.leaf(s) is None
    assert art_members.poses(s) is None


def test_the_test_helper_fails_closed_on_a_non_object():
    """art_members writes and reads a real ship's record only (A64-10)."""
    for use in (lambda o: art_members.set_leaf(o, "x"),
                lambda o: art_members.leaf(o),
                lambda o: art_members.put(o, poses={})):
        o = _NoRecord()
        with pytest.raises(TypeError):
            use(o)
        assert vars(o) == {}
