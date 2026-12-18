"""Native App layer Stage 3e, Task 7 (spec 2026-11-14-native-app-stage3e-close
§5, our design): the native rosters carry C++ handles, not Python objects.

The set index records each member's mirror handle (`si::ObjInfo.handle`):
pushed at the door (`set_index.record_args` reads the handle), by
`native_combat.register` (`set_index_set_handle`) and cleared by
`forget_rows` (`set_index_clear_handles`). A roster member is plain data
(key, handle, ship and rock flags) with NO reference held: the motion, rock
drift, tractor and publish walks touch no Python object; a motion stop
hands Python a handle, which it resolves through the weak row object
table (`native_combat.row_object`). The AI roster owns a reference only to
the ship it admits, taken in next().

Ruling (binding): a ship collected mid-walk is still stepped natively (its
row lives until the next drain); only its hand-off (a warp row's flight,
native since C runtime phase 2 Task 15; its AI tick) is lost.

The order is today's: `test_roster_order_equals_head_on_stock_scenes`
compares a trace of every roster read, walk segment and warp stop on two
stock scenes with the trace recorded on HEAD 39094f406, before the change,
and checks the AI roster's ticks follow that roster's order.
"""
from tests.helpers import sub_members as _sm
import gc
import hashlib
import json
import sys
import weakref

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import ai_driver, native_motion  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import set_index  # noqa: E402
from engine.appc.ai import PlainAI  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.objects import PhysicsObjectClass  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem)
from engine.appc.transform_store import get_store  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers import ai_walk_spy  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

DT = 1.0 / 60.0
MODEL = 0


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


# ── Scenes ───────────────────────────────────────────────────────────────────

def _set(name):
    pSet = App.SetClass_Create()
    pSet.SetName(name)
    App.g_kSetManager._sets[name] = pSet
    return pSet


def _ship(name, pSet, pos):
    ship = ShipClass()
    ship.SetName(name)
    ies = ImpulseEngineSubsystem("Impulse Engines")
    ship.SetImpulseEngineSubsystem(ies)
    _sm.put(ies, _max_condition=100.0)
    _sm.put(ies, _condition=100.0)
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    ies.TurnOn()
    pod = ShipSubsystem("pod")
    pod.SetMaxCondition(2600.0)
    ies.AddChildSubsystem(pod)
    ship.SetTranslateXYZ(*pos)
    R = TGMatrix3()
    R.MakeRotation(0.4 + 0.1 * len(name), TGPoint3(0.267, 0.534, 0.801))
    ship.SetMatrixRotation(R)
    pSet.AddObjectToSet(ship, name)
    ship.SetSpeed(3.0, TGPoint3(0.2, 1.0, -0.1), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.05, -0.1, 0.2))
    return ship


#: The scenes' AI warp targets (setless ships), kept alive for the flights.
_targets = []


def _warp(ship, ahead):
    """A real AI in-system warp (InSystemWarp) on `ship` at a setless target
    `ahead` GU along its nose, 10 GU standoff: `ahead` 13 arrives at the
    flight's first tick (its END post, ET_IN_SYSTEM_WARP False, runs its
    handlers inside the motion walk: the stop-and-callout); a far one flies
    on."""
    f = ship.GetWorldRotation().GetCol(1)
    p = ship.GetWorldLocation()
    t = ShipClass()
    t.SetTranslateXYZ(p.x + f.x * ahead, p.y + f.y * ahead, p.z + f.z * ahead)
    _targets.append(t)
    assert ship.InSystemWarp(t, 10.0) == 1


_end_actions = []


def _on_warp_end(_dest, event):
    if event.GetBool():
        return
    ship = App.ShipClass_Cast(event.GetDestination())
    for action in list(_end_actions):
        action(ship)


_END_HANDLER = __name__ + "._on_warp_end"


@pytest.fixture
def _warp_end():
    """The SDK-shaped ET_IN_SYSTEM_WARP broadcast handler: each of
    `_end_actions` runs at a flight's END post."""
    del _end_actions[:]
    del _targets[:]
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_IN_SYSTEM_WARP, App.g_kEventManager, _END_HANDLER)
    yield _end_actions
    App.g_kEventManager.RemoveBroadcastHandler(
        App.ET_IN_SYSTEM_WARP, App.g_kEventManager, _END_HANDLER)
    del _end_actions[:]
    del _targets[:]


def _pose(ship):
    p = ship.GetTranslate()
    return (p.x, p.y, p.z)


def _carried(obj):
    """The handle `obj`'s native base carries, -1 for none."""
    h = _h.handle_of(obj)
    return -1 if h is None else h


def _refcounts(objs):
    return [sys.getrefcount(o) for o in objs]


def _refusals():
    return {k: n for k, n in nm.counts()["motion_refusals"].items() if n}


# ── Today's order, recorded on HEAD before the change ───────────────────────

# sha256 of _trace's motion JSON, recorded on HEAD 39094f406 (the INCREF'd
# rosters reading the handle), by this very trace code. The AI ticks
# themselves are not digested: how often a ship's AI ticks
# depends on what the process ran before (measured: the scene's first run in
# a fresh process ticks two ships fewer times than a later run, on HEAD's
# recording too), so the AI roster is checked against the motion roster's
# order instead (each tick's root AI ticks follow it, multiplicity kept).
_HEAD = {
    ("motion_branches", False):
        "86041ad76d60509462634ff31039b3e7a18e010dd0a4c8cc10b6a34467db9d13",
    ("k1_gameloop_ai", True):
        "ec5bad7d1bc7ccde7ea596e798072d14bd8ae19acc87d39f9d0151041c82d181",
}


def _trace(name, ai, monkeypatch):
    """Every native roster read of one stock scene: at each motion stage's
    start both rosters (objects by name and first-seen number), at each warp
    stop the non-rock roster, each walk segment (mode, stop, stopped ship,
    kernel calls, refusals). With `ai`, each AI roster walk's root ticks are
    matched against the non-rock roster read as the walk began. Returns
    (motion digest, root AI ticks seen, AI ticks out of the roster's order,
    rows whose handle is not handle)."""
    from tests.helpers import golden_fight
    seen = {}
    ticks = []
    bad = []

    def canon(o):
        return "%s#%d" % (o.GetName(), seen.setdefault(id(o), len(seen)))

    def check(got):
        for o, h in got:
            if h != _carried(o):
                bad.append((o.GetName(), h, _carried(o)))

    real = nm.step_all

    def spy(dt):
        row = []
        for kind in ("non_rock_ships", "ships"):
            got = _h.combat_roster(kind)
            row.append([canon(o) for o, _ in got])
            check(got)
        ticks.append(row)
        return real(dt)

    monkeypatch.setattr(nm, "step_all", spy)

    # The walk's segments and warp stops, as the deleted Python driver's
    # binding calls and warp_flight.step calls made them (the native walk
    # reports them: combat_motion_trace, C runtime phase 2 Task 15).
    def trace(rec):
        if rec[0] == "stop":
            got = _h.combat_roster("non_rock_ships")
            ticks.append(["stop", canon(nc.row_object(rec[1])),
                          [canon(o) for o, _ in got]])
            check(got)
            return
        _seg, mode, stop, h, calls, refused = rec
        ship = nc.row_object(h) if h >= 0 else None
        ticks.append(["seg", mode, stop, None if ship is None else canon(ship),
                      calls, refused])

    walk = {"roster": [], "at": 0}
    ai_seen = [0]
    disorder = []
    real_all = ai_driver.tick_all_ai

    def walk_spy(sh):
        # A root walk of `sh`'s tree, seen where the roster makes it (the
        # root's dispatch, tests/helpers/ai_walk_spy.py; Stage 5a Task 6a:
        # the roster no longer looks tick_ai up; Stage 5c Task 8: nor calls
        # GetAI).
        if walk["roster"]:
            ai_seen[0] += 1
            try:
                walk["at"] = walk["roster"].index(id(sh), walk["at"]) + 1
            except ValueError:
                disorder.append((sh.GetName(), len(ticks)))

    def all_spy(game_time):
        got = _h.combat_roster("non_rock_ships")
        check(got)
        walk["roster"] = [id(o) for o, _ in got]
        walk["at"] = 0
        # Watched before the roster runs (a ship already watched is not
        # wrapped again). A ship that joins a set during this pass is
        # watched from the next pass on, so a walk of it in this pass is not
        # seen (the old tick_ai spy saw it, as an out-of-roster tick).
        ai_walk_spy.watch_roster_walks(monkeypatch, [o for o, _ in got],
                                       walk_spy)
        try:
            return real_all(game_time)
        finally:
            walk["roster"] = []
    if ai:
        monkeypatch.setattr(ai_driver, "tick_all_ai", all_spy)
    _h.combat_motion_trace(trace)
    try:
        golden_fight.run_scene(name, golden_fight.SCENES[name].arm)
    finally:
        _h.combat_motion_trace(None)
    motion = hashlib.sha256(json.dumps(ticks).encode()).hexdigest()
    return motion, ai_seen[0], disorder, bad


@pytest.mark.parametrize("name,ai", sorted(_HEAD))
def test_roster_order_equals_head_on_stock_scenes(name, ai, monkeypatch,
                                                  tmp_path):
    """The rosters' order (with multiplicity), the motion walk's segments
    and its mid-walk warp stops (each followed by a rescan) are exactly
    HEAD's (the digest); every row's handle is its handle. The AI roster's
    ticks are checked for ORDER and NO EXTRAS only: each tick's root AI
    ticks follow the motion roster's order, multiplicity kept, and tick no
    ship outside it. Not for completeness: how often a ship's AI ticks
    depends on what the process ran before (the _HEAD note), so a ship the
    AI roster skipped would not fail this test."""
    from tests.helpers import bc_assets
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    try:
        motion, ai_ticks, disorder, bad = _trace(name, ai, monkeypatch)
    finally:
        if _h.combat_k3_open():
            _h.combat_k3_abandon()
        if _h.combat_k2_open():
            _h.combat_k2_abandon()
    assert bad == []
    assert motion == _HEAD[(name, ai)]
    if ai:
        assert ai_ticks > 1000, ai_ticks
        assert disorder == []


# ── No reference held ────────────────────────────────────────────────────────

def test_the_motion_walk_holds_no_member_at_a_stop(_warp_end):
    """At a warp stop (its flight's post running SDK handlers mid-walk) no
    member of any set has a reference more than before the stage: the walk's
    snapshot is plain data. The stopped ship is resolved from its handle."""
    s1, s2 = _set("S1"), _set("S2")
    a = _ship("A", s1, (0.01, 0.0, 0.0))
    w = _ship("W", s1, (0.0, 0.01, 0.0))
    c = _ship("C", s1, (0.0, 0.0, 0.01))
    thing = PhysicsObjectClass()
    s1.AddObjectToSet(thing, "Thing")
    d = _ship("D", s2, (0.02, 0.0, 0.0))
    _warp(w, 13.0)
    watched = [a, c, thing, d]
    during = []
    _warp_end.append(lambda ship: during.append((ship, _refcounts(watched))))
    before = _refcounts(watched)
    native_motion.tick_all_ship_motion(DT)
    assert [s for s, _ in during] == [w]
    assert during[0][1] == before
    assert _refcounts(watched) == before


def test_the_drift_tractor_and_publish_walks_leave_every_refcount():
    """The rock drift stage, the tractor step and the publish read their
    rosters with no reference taken or kept."""
    from engine.rocks import motion as rock_motion
    from engine.rocks.rock import RockClass_Create
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.0, 0.0))
    rock = RockClass_Create(1.0, name="Rock")
    rock.SetVelocity(TGPoint3(0.5, -0.25, 0.125))
    pSet.AddObjectToSet(rock, "Rock")
    thing = PhysicsObjectClass()
    pSet.AddObjectToSet(thing, "Thing")
    watched = [a, rock, thing]
    before = _refcounts(watched)
    p0 = _pose(rock)
    rock_motion.tick_all(DT)
    assert _pose(rock) != p0                    # the drift walk ran
    native_motion.tick_tractors(DT)
    nm.publish_stage()
    assert _refcounts(watched) == before


def _ai_ship(name, pSet, pos):
    ship = _ship(name, pSet, pos)
    ship.SetAI(PlainAI())
    return ship


def test_the_ai_roster_holds_only_the_ship_it_ticks(monkeypatch):
    """While one ship's AI ticks (Python), no other member of its set holds
    a reference from the roster: only the admitted ship is owned."""
    pSet = _set("S")
    a = _ai_ship("A", pSet, (0.0, 0.0, 0.0))
    b = _ai_ship("B", pSet, (5.0, 0.0, 0.0))
    c = _ai_ship("C", pSet, (10.0, 0.0, 0.0))
    thing = PhysicsObjectClass()
    pSet.AddObjectToSet(thing, "Thing")
    others = {a: [b, c, thing], b: [a, c, thing], c: [a, b, thing]}

    def measure(ship):
        # One frame shape for both reads (a comprehension's would differ).
        return _refcounts(others[ship])

    before = [measure(a), measure(b), measure(c)]
    during = []

    def spy(ship):
        # As the roster walks the ship (its root's dispatch, heard by the walk
        # observer since Stage 5c Task 8)
        # (tests/helpers/ai_walk_spy.py).
        during.append((ship.GetName(), measure(ship)))

    ai_walk_spy.watch_roster_walks(monkeypatch, [a, b, c], spy)
    ai_driver.tick_all_ai(1.0)
    assert during == list(zip(["A", "B", "C"], before))


# ── Handles in the index ─────────────────────────────────────────────────────

def test_roster_admits_a_ship_added_mid_mission():
    """A ship built and added after the stage has run is a roster row with
    its handle (>= 0, its handle, read from the index) and flies."""
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.0, 0.0))
    for _ in range(3):
        native_motion.tick_all_ship_motion(DT)
    b = _ship("B", pSet, (0.0, 0.02, 0.0))
    assert _h.set_index_handles(pSet) == [_carried(a), _carried(b)]
    rows = _h.combat_roster("non_rock_ships")
    assert [(o, h) for o, h in rows] == [(a, _carried(a)), (b, _carried(b))]
    assert all(h >= 0 for _o, h in rows)
    p0 = _pose(b)
    native_motion.tick_all_ship_motion(DT)
    assert _pose(b) != p0
    assert _refusals() == {}


def test_a_ship_registered_after_joining_a_set_gets_its_handle():
    """A ship in a set with no row (forget_rows) reads -1 in the index;
    registering it again pushes its new handle (set_index_set_handle), so
    the roster hands the kernel its live row: no no_row refusal. (It does
    not fly: its subsystems were re-registered while it had no row, so
    their refs to it read -2 and the kernel refuses it dropped_ref, a
    forget_row artefact.)"""
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.0, 0.0))
    b = _ship("B", pSet, (0.0, 0.02, 0.0))
    forget_row(b)
    assert _h.set_index_handles(pSet) == [_carried(a), -1]
    nc.register(b, "Object")
    assert _carried(b) >= 0
    assert _h.set_index_handles(pSet) == [_carried(a), _carried(b)]
    assert [h for _o, h in _h.combat_roster("ships")] == [_carried(a),
                                                         _carried(b)]
    nm.reset()
    native_motion.tick_all_ship_motion(DT)
    assert "no_row" not in _refusals()


def test_set_handle_on_an_object_no_set_holds_is_a_no_op():
    loose = PhysicsObjectClass()
    held = _h.set_index_tracked()["objects"]
    _h.set_index_set_handle(loose, 12345)
    assert _h.set_index_tracked()["objects"] == held
    pSet = _set("S")
    pSet.AddObjectToSet(loose, "Loose")         # the door reads the handle
    assert _h.set_index_handles(pSet) == [_carried(loose)]


def test_an_object_under_two_identifiers_has_one_handle():
    """The handle is per object: an object under two identifiers (or in two
    sets) is one handle, read by each of its rows."""
    s1, s2 = _set("S1"), _set("S2")
    a = _ship("A", s1, (0.0, 0.0, 0.0))
    s1.AddObjectToSet(a, "A2")
    s2.AddObjectToSet(a, "A3")
    h = _carried(a)
    assert _h.set_index_handles(s1) == [h, h]
    assert _h.set_index_handles(s2) == [h]
    _h.set_index_set_handle(a, h)               # same value: no change
    forget_row(a)
    assert _h.set_index_handles(s1) == [-1, -1]
    assert _h.set_index_handles(s2) == [-1]


def test_forget_rows_clears_every_handle():
    pSet = _set("S")
    a = _ship("A", pSet, (0.0, 0.0, 0.0))
    b = _ship("B", pSet, (1.0, 0.0, 0.0))
    assert -1 not in _h.set_index_handles(pSet)
    nc.forget_rows()
    _h.combat_clear()
    assert _h.set_index_handles(pSet) == [-1, -1]
    assert [h for _o, h in _h.combat_roster("ships")] == [-1, -1]
    assert (_carried(a), _carried(b)) == (-1, -1)


def test_clear_handles_binding_sets_every_handle_to_minus_one():
    pSet = _set("S")
    a = _ship("A", pSet, (0.0, 0.0, 0.0))
    h = _carried(a)
    _h.set_index_clear_handles()
    assert _h.set_index_handles(pSet) == [-1]
    _h.set_index_set_handle(a, h)
    assert _h.set_index_handles(pSet) == [h]


def test_each_index_handle_is_its_members_handle():
    """The index's handle of every member equals its handle, in `_objects`
    order (the deleted set index audit's handle check, asserted
    directly: Stage 7d spec 2026-11-18 section 6.3)."""
    pSet = _set("S")
    a = _ship("A", pSet, (0.0, 0.0, 0.0))
    _ship("B", pSet, (1.0, 0.0, 0.0))
    want = [set_index._handle(o) for o in pSet._objects.values()]
    assert _h.set_index_handles(pSet) == want
    assert -1 not in want
    h = _carried(a)
    _h.set_index_set_handle(a, h + 1)
    try:
        assert _h.set_index_handles(pSet) != want
    finally:
        _h.set_index_set_handle(a, h)
    assert _h.set_index_handles(pSet) == want


# ── A mid-walk stop: the rescan and a collected ship ────────────────────────

def test_a_mid_walk_stop_rereads_the_rest_of_the_set(_warp_end):
    """Carried in from Task 5. A warp row's flight posts its END, and the
    handler changes every handle (forget_row of a ship in a later set: the
    whole mirror re-made): the walk re-reads the handles of the rest of its
    set, so the ship after it flies natively on its new row. Only the
    forgotten ship is refused. (A held flight runs no Python since C runtime
    phase 2 Task 15, so the resume AT a stopped row after a callout is
    gone; the collected ship's resume is the next test's.)"""
    s1, s2 = _set("S1"), _set("S2")
    a = _ship("A", s1, (0.01, 0.0, 0.0))
    w = _ship("W", s1, (0.0, 0.01, 0.0))
    c = _ship("C", s1, (0.0, 0.0, 0.01))
    x = _ship("X", s2, (0.02, 0.0, 0.0))
    _warp(w, 13.0)
    old = {s: _carried(s) for s in (a, w, c)}
    calls = []

    def act(ship):
        calls.append(ship)
        if len(calls) == 1:
            forget_row(x)
    _warp_end.append(act)
    poses = {s: _pose(s) for s in (a, w, c, x)}
    nm.reset()
    native_motion.tick_all_ship_motion(DT)
    assert calls == [w]
    assert all(_carried(s) != old[s] for s in (a, w, c))
    assert _h.set_index_handles(s1) == [_carried(a), _carried(w), _carried(c)]
    for s in (a, w, c):
        assert _pose(s) != poses[s], s.GetName()
    assert _pose(x) == poses[x]
    assert _refusals() == {"no_row": 1}


def test_a_ship_collected_mid_walk_is_still_stepped_natively(_warp_end):
    """Ruling: a warp row's flight posts its END and the SDK handler deletes
    a later warp ship of the same set and drops its last reference, so it is
    collected mid-walk (spec Review Focus 4: nothing touches freed memory).
    Its row lives until the drain, so the walk still steps it natively (its
    transform moves), but its own flight, which needs the object, is
    skipped this tick."""
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.0, 0.0))
    w1 = _ship("W1", pSet, (0.0, 0.01, 0.0))
    w2 = _ship("W2", pSet, (0.0, 0.0, 0.01))
    c = _ship("C", pSet, (0.02, 0.0, 0.0))
    _warp(w1, 13.0)                     # arrives (posts) at the first tick
    _warp(w2, 50000.0)                  # flies on
    xf = w2.__dict__["_xform"]
    gone = weakref.ref(w2)
    del w2
    calls = []

    def act(ship):
        calls.append(ship.GetName())
        if ship is w1 and len(calls) == 1:
            pSet.DeleteObjectFromSet("W2")
            gc.collect()
            assert gone() is None
    _warp_end.append(act)
    p0 = get_store().get_positions([xf])[0]
    nm.reset()
    native_motion.tick_all_ship_motion(DT)
    assert calls == ["W1"]
    assert get_store().get_positions([xf])[0] != p0     # stepped natively
    assert _refusals() == {}
    # The skipped flight is counted (final fix wave; 0 in stock).
    counts = nm.counts()
    assert counts["collected_skips"] == 1
    assert counts["motion_warp_rows"] == 1
    nc.drain()
    p_c = _pose(c)
    native_motion.tick_all_ship_motion(DT)                # the next tick: A,
    assert calls == ["W1"]                              # W1, C only
    assert _pose(c) != p_c
    del a


def test_a_ship_collected_mid_ai_walk_is_not_ticked(monkeypatch):
    """The AI roster's analogue: an earlier ship's AI tick deletes a later
    ship and drops its last reference; the collected ship's AI (which needs
    Python) is not ticked. A ship removed from its set but still alive is
    ticked, as the snapshot rule says."""
    pSet = _set("S")
    a = _ai_ship("A", pSet, (0.0, 0.0, 0.0))
    _ai_ship("B", pSet, (5.0, 0.0, 0.0))
    c = _ai_ship("C", pSet, (10.0, 0.0, 0.0))
    d = _ai_ship("D", pSet, (15.0, 0.0, 0.0))
    gone = weakref.ref(pSet.GetObject("B"))
    ticked = []

    def spy(ship):
        # As the roster walks the ship (its root's dispatch, heard by the walk
        # observer since Stage 5c Task 8)
        # (tests/helpers/ai_walk_spy.py; it holds the ship weakly).
        ticked.append(ship.GetName())
        if ship is a:
            pSet.DeleteObjectFromSet("B")
            pSet.RemoveObjectFromSet("C")       # alive: the test holds it
            gc.collect()
            assert gone() is None

    ai_walk_spy.watch_roster_walks(
        monkeypatch, [a, pSet.GetObject("B"), c, d], spy)
    ai_driver.tick_all_ai(1.0)
    assert ticked == ["A", "C", "D"]
    assert ai_driver.roster_refusals() == {"no_row": 0}
    del c, d


def test_a_rowless_ship_leaving_every_set_mid_ai_walk_is_counted(monkeypatch):
    """Final fix wave (Task 7 minor): a row-less ship (forget_row) that an
    earlier ship's AI tick removes from its set is passed over, as a
    row-less ship still in its set is refused: both are counted
    roster_refusals no_row (the AI roster's counted-refusal rule), never
    ticked."""
    pSet = _set("S")
    a = _ai_ship("A", pSet, (0.0, 0.0, 0.0))
    r = _ai_ship("R", pSet, (5.0, 0.0, 0.0))
    forget_row(r)
    ticked = []

    def spy(ship):
        # As the roster walks the ship (its root's dispatch, heard by the walk
        # observer since Stage 5c Task 8)
        # (tests/helpers/ai_walk_spy.py).
        ticked.append(ship.GetName())
        if ship is a:
            pSet.RemoveObjectFromSet("R")       # alive: the test holds it

    ai_walk_spy.watch_roster_walks(monkeypatch, [a, r], spy)
    before = ai_driver.roster_refusals()["no_row"]
    ai_driver.tick_all_ai(1.0)
    assert ticked == ["A"]
    assert ai_driver.roster_refusals()["no_row"] == before + 1
    del a, r


def test_a_stranger_at_a_collected_ships_address_is_not_ticked_in_its_place(
        monkeypatch):
    """Final fix wave (Task 7 minor): the index record's serial guards the
    roster against address reuse. An earlier ship's AI tick deletes B and
    drops its last reference; a new ship X is then built at B's old address
    (its set-index key) and added to a LATER set. Reached at B's old slot,
    the key's record is X's, with a new serial: B's member is passed over
    (B is collected) and X is ticked once, in its own set, never in B's
    place (without the serial compare in roster::refresh it is ticked
    twice). Skipped when CPython does not reuse the address."""
    pSet = _set("S")
    later = _set("T")
    a = _ai_ship("A", pSet, (0.0, 0.0, 0.0))
    _ai_ship("B", pSet, (5.0, 0.0, 0.0))
    c = _ai_ship("C", pSet, (10.0, 0.0, 0.0))
    old_id = id(pSet.GetObject("B"))
    gone = weakref.ref(pSet.GetObject("B"))
    ticked = []
    made = []

    def spy(ship):
        # As the roster walks the ship (its root's dispatch, heard by the walk
        # observer since Stage 5c Task 8)
        # (tests/helpers/ai_walk_spy.py; it holds the ship weakly).
        ticked.append(ship.GetName())
        if ship is a and not made:
            pSet.DeleteObjectFromSet("B")
            gc.collect()
            assert gone() is None
            # Bare objects first (no __init__): only blocks of the ship's
            # own size are taken, so B's freed block is reached quickly.
            for _ in range(200000):
                cand = ShipClass.__new__(ShipClass)
                made.append(cand)
                if id(cand) == old_id:
                    cand.__init__()
                    cand.SetName("X")
                    cand.SetAI(PlainAI())
                    later.AddObjectToSet(cand, "X")
                    ai_walk_spy.watch_roster_walks(monkeypatch, [cand], spy)
                    break

    ai_walk_spy.watch_roster_walks(
        monkeypatch, [a, pSet.GetObject("B"), c], spy)
    ai_driver.tick_all_ai(1.0)
    if not made or id(made[-1]) != old_id:
        pytest.skip("CPython did not reuse the collected ship's address")
    assert ticked == ["A", "C", "X"]
    assert ai_driver.roster_refusals() == {"no_row": 0}
    del a, c
