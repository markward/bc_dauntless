"""The C runtime phase 2 articulation-query and nebula-sensor contracts'
recorder (phase 2, Task 3: r4 A5, A7, A10 T6-A and T6-N; plan
docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md). Two
fixtures, recorded by ``python -m tests.helpers.p2_parts_scenes --record``:

* ``p2_articulation_queries_vectors.json.gz`` (:data:`ART_CASES`): the
  Python queries over a ship's articulation (``engine.appc.articulation``,
  ``physical_parents``), on the stock Bird of Prey (its hardpoint rig) and
  on a Galaxy given a two-part rig of our own (a hinge with an anchor and a
  sliding part, each with a break fraction), registered the SDK way
  (``ArticulatedPartProperty_Create``, ``RegisterLocalTemplate``,
  ``articulated_part.snapshot_for_leaf``). Per step: ``rig_for`` names,
  ``detachable_for``, ``posed_part_names``, ``pose_for_part`` per part,
  ``transitions_of`` (state, fraction, duration), ``time_to_reach`` for
  every state, ``part_transform_point`` (by part name, by a property's
  physical parent, an unattributed point) and ``part_transform_vector``,
  ``physical_parents.part_for_property`` / ``art_source_for`` (with and
  without the SPV preview overlay). Steps: at rest; ``force_pose`` per
  state and None; ``force_part_pose`` (a rigged and an unrigged name);
  ``force_state_poses``; the dev override; and the game's loop ticking the
  parts toward the warp state (its warp engine WES_WARPING) and back.
* ``p2_nebula_sensor_vectors.json.gz`` (:data:`NEB_CASES`): a stock
  Galaxy's sensor range through nebulae (``nebula_runtime.NebulaTracker``,
  the host's per-tick ``update(set, dt)`` after the game's loop): two
  overlapping MetaNebulae of different sensor densities (one armed with
  SetupDamage), the ship moved outside -> A -> A and B -> B -> outside,
  then into a set with no nebula while scaled (the restore), and a second
  ship entering at the first sighting (the creation hit). Per step: the
  events (ET_ENTERED / EXITED_NEBULA by name; ET_ENVIRONMENT_DAMAGE
  counted), ``GetBaseSensorRange`` / ``GetSensorRange``, the saved base
  (state probe ``_nebula_sensor_saved`` / ``_nebula_sensor_base``), the
  hull and the shield faces.

SEAMS -- BINDING on Tasks 8 and 16: the articulation recorder WRITES a
ship's hardpoint leaf (the leaf its rig is keyed by, as the articulation
test rig does; since Task 16 the ship's native record member, written
through tests/helpers/art_members.set_leaf -- the deleted
``_articulation_leaf`` descriptor's write) and calls, as module attributes
looked up at call time,
``articulation.rig_for`` / ``detachable_for`` / ``posed_part_names`` /
``pose_for_part`` / ``transitions_of`` / ``time_to_reach`` /
``part_transform_point`` / ``part_transform_vector`` / ``force_pose`` /
``force_part_pose`` / ``force_state_poses`` / ``set_dev_override``,
``physical_parents.part_for_property`` / ``_h.art_source_for`` /
``set_preview`` / ``clear_preview``, ``articulated_part.snapshot_for_leaf``;
the nebula recorder calls ``nebula_runtime.NebulaTracker`` (``update``) and
reads the two probe names above. A task that moves these keeps them callable
(or repoints this recorder in the same commit) with the vectors unmoved.

* Tasks 8, 9, 10, 11, 12, 14, 15, 16, 17 and 19 (every task whose code
  posts an event this fixture observes): every event is observed by the
  ``App.g_kEventManager.AddEvent`` spy (tests/helpers/p2_surface.Events,
  installed on the manager by attribute). Native code that posts (a
  callout included) must post through ``App.g_kEventManager.AddEvent``,
  looked up at call time, or the task repoints the spy in the same
  commit, with the vectors unmoved.


RNG: nothing here draws (measured: identical seeded 7 instead of SEED).
Labels: ships by name, subsystems ``<ship>/<name>``, nebulae and sets by
name. Floats by ``float.hex()``. A moved vector is BLOCKED (spec §10):
diagnose, then Mark rules; never re-record it.
"""
from __future__ import annotations

import _dauntless_host as _h
import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw

FORMAT = 1
SEED = 20261121
TICK = 1.0 / 60.0
LEAF = "p2rig"


def _hx(v):
    return cv.hexify(v)


def _pose(p):
    """A part pose (R rows, t) as hex."""
    R, t = p
    return _hx([[list(r) for r in R], list(t)])


def _rig():
    """Our two-part rig, registered the SDK way and snapshotted for
    :data:`LEAF`."""
    from engine.appc import articulated_part as ap
    App.g_kModelPropertyManager.ClearLocalTemplates()
    hinge = ap.ArticulatedPartProperty_Create("p2 hinge")
    hinge.SetAnchor(0.5, 0.2, 0.0)
    hinge.SetTransitionSeconds(1.5)
    hinge.SetStatePose("warp", 0.0, 0.0, 0.0, 0.0, 70.0, 0.0)
    hinge.SetStatePose("red", 0.0, 0.0, 0.0, 0.0, -30.0, 10.0)
    hinge.SetBreakFraction(0.3)
    slide = ap.ArticulatedPartProperty_Create("p2 slide")
    slide.SetTransitionSeconds(0.75)
    slide.SetStatePose("warp", 0.0, -0.4, 0.1, 0.0, 0.0, 0.0)
    slide.SetStatePose("yellow", 0.1, 0.0, 0.0, 5.0, 0.0, 0.0)
    for p in (hinge, slide):
        App.g_kModelPropertyManager.RegisterLocalTemplate(p)
    ap.snapshot_for_leaf(LEAF)
    App.g_kModelPropertyManager.ClearLocalTemplates()


class Art:
    def __init__(self, w, ship, leaf):
        self.w = w
        self.ship = ship
        self.leaf = leaf
        self.rows = []
        from engine.appc.properties import SubsystemProperty
        self.prop = SubsystemProperty()
        self.prop.SetName("P2 Mount")
        self.points = ((0.9, 0.3, -0.5), (-0.2, 1.1, 0.4))

    def answers(self):
        from engine.appc import articulated_part, articulation
        from engine.appc import physical_parents as pp
        s = self.ship
        parts = articulation.rig_for(self.leaf)
        names = [p.GetName() for p in parts]
        posed = list(articulation.posed_part_names(s))
        trs = articulation.transitions_of(s)
        out = {
            "rig": names,
            "detachable": _hx(sorted(articulation.detachable_for(
                self.leaf).items())),
            "posed": posed,
            "poses": [[n, _pose(articulation.pose_for_part(s, n))]
                      for n in posed + ["no such part"]],
            "transitions": [[n, _pose(tr[0]), tr[1], _hx(tr[2]),
                             _hx(tr[3])]
                            for n, tr in sorted(trs.items())],
            "reach": [[st, _hx(articulation.time_to_reach(s, st))]
                      for st in articulated_part.STATES],
        }
        xf = []
        for n in names + [None]:
            for p in self.points:
                xf.append([n, ps.enc(articulation.part_transform_point(
                    s, p, n))])
                xf.append([n, "authored=False", ps.enc(
                    articulation.part_transform_point(s, p, n,
                                                      authored=False))])
            xf.append([n, "vector", ps.enc(articulation.part_transform_vector(
                s, (0.0, 1.0, 0.0), n))])
        for parent in names + [None, "missing part"]:
            self.prop.SetPhysicalParent(parent)
            p0 = self.points[0]
            xf.append(["prop", parent,
                       pp.part_for_property(self.leaf, self.prop, p0),
                       _h.art_source_for(self.leaf, self.prop),
                       ps.enc(articulation.part_transform_point(
                           s, p0, prop=self.prop))])
        self.prop.SetPhysicalParent(None)
        out["transform"] = xf
        return out

    def step(self, tag, fn=None):
        w = self.w
        res = None
        if fn is not None:
            try:
                res = ps.enc(fn())
            except Exception as e:  # noqa: BLE001  the failure IS the answer
                res = ["raise", type(e).__name__]
        self.rows.append([tag, res, self.answers(), w.take()])

    def tick(self, n, every, tag):
        for k in range(n):
            self.w.tick()
            if (k + 1) % every == 0:
                self.step("%s+%d" % (tag, k + 1))


def _art_script(a):
    from engine.appc import articulated_part, articulation
    from engine.appc import physical_parents as pp
    s = a.ship
    a.step("rest")
    for st in articulated_part.STATES + (None,):
        a.step("force_pose:%s" % st, lambda st=st: articulation.force_pose(
            s, st))
    names = [p.GetName() for p in articulation.rig_for(a.leaf)]
    pose = ((( 0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
            (0.05, 0.1, -0.02))
    a.step("force_part_pose:rigged", lambda: articulation.force_part_pose(
        s, names[0], pose))
    a.step("force_part_pose:fresh", lambda: articulation.force_part_pose(
        s, "spv fresh part", pose))
    a.step("force_state_poses", lambda: articulation.force_state_poses(
        s, {names[-1]: pose, "spv fresh part": pose}))
    a.step("force_pose:none", lambda: articulation.force_pose(s, None))
    a.step("preview", lambda: pp.set_preview(a.leaf, {"P2 Mount": names[0]}))
    a.step("preview_auto", lambda: pp.set_preview(a.leaf,
                                                  {"P2 Mount": None}))
    a.step("clear_preview", lambda: pp.clear_preview(a.leaf))
    a.step("override:warp", lambda: articulation.set_dev_override("warp"))
    a.tick(30, 15, "override")
    a.step("override:none", lambda: articulation.set_dev_override(None))
    a.step("override:bad", lambda: articulation.set_dev_override("nope"))
    we = s.GetWarpEngineSubsystem()
    a.step("warping", lambda: we.SetWarpState(
        App.WarpEngineSubsystem.WES_WARPING))
    a.tick(150, 10, "to_warp")
    a.step("not_warping", lambda: we.SetWarpState(
        App.WarpEngineSubsystem.WES_NOT_WARPING))
    a.tick(40, 5, "back")
    a.step("red_alert", lambda: s.SetAlertLevel(App.ShipClass.RED_ALERT))
    a.tick(90, 10, "red")


def _art_bop(mp):
    w = pw.World(mp, "P2A")
    s = w.ship("BirdOfPrey", "Bop")
    from engine.appc import articulation
    a = Art(w, s, articulation.leaf_for(s))
    w.take()
    _art_script(a)
    return a.rows


def _art_ours(mp):
    w = pw.World(mp, "P2A")
    _rig()
    s = w.ship("Galaxy", "Rigged")
    from tests.helpers import art_members
    art_members.set_leaf(s, LEAF)
    a = Art(w, s, LEAF)
    w.take()
    _art_script(a)
    return a.rows


ART_CASES = {"bird_of_prey": ("art", _art_bop), "our_rig": ("art", _art_ours)}


# ── nebula sensor ───────────────────────────────────────────────────────────

def _nebula(name, density, centre, radius, armed):
    neb = App.MetaNebula_Create(155.0 / 255.0, 90.0 / 255.0, 185.0 / 255.0,
                                145.0, density,
                                "data/Backgrounds/nebulaoverlay.tga",
                                "data/Backgrounds/nebulaexternal.tga")
    if armed:
        neb.SetupDamage(150.0, 20.0)
    neb.AddNebulaSphere(centre[0], centre[1], centre[2], radius)
    return neb


class Neb:
    def __init__(self, w, tracker):
        self.w = w
        self.tracker = tracker
        self.rows = []
        self.names = pw.event_names()

    def answers(self, ship):
        w = self.w
        sen = ship.GetSensorSubsystem()
        sh = ship.GetShields()
        return [ps.enc(ship, w.labels),
                ps.call(sen, "GetBaseSensorRange"),
                ps.call(sen, "GetSensorRange"),
                pw.probe(ship, ("_nebula_sensor_saved",
                                "_nebula_sensor_base")),
                ps.call(ship.GetHull(), "GetCondition"),
                [ps.call(sh, "GetCurShields", (f,)) for f in range(6)]]

    def run(self, tag, ships, n, pset=None, move=None):
        """`n` ticks: the game's loop, then the tracker over `pset`; one
        row per tick that posted a nebula edge, and at the end. ENV events
        are counted, not listed."""
        w = self.w
        env = self.names and App.ET_ENVIRONMENT_DAMAGE
        count = 0
        for k in range(n):
            if move is not None:
                move(k)
            w.tick()
            self.tracker.update(pset or w.set, TICK)
            events = w.take()
            count += sum(1 for e in events if e[0] == env)
            edges = [e for e in events if e[0] != env]
            if edges or k == n - 1:
                self.rows.append([tag, k + 1, edges, count,
                                  [self.answers(s) for s in ships]])


def _neb_world(mp):
    from engine.appc.nebula_runtime import NebulaTracker
    w = pw.World(mp, "P2N")
    a = _nebula("NebA", 0.5, (0.0, 3000.0, 0.0), 1500.0, True)
    b = _nebula("NebB", 0.25, (0.0, 5000.0, 0.0), 1500.0, False)
    for neb, name in ((a, "NebA"), (b, "NebB")):
        w.set.AddObjectToSet(neb, name)
        w.labels.name(neb, name)
    return w, Neb(w, NebulaTracker())


def _neb_path(mp):
    w, n = _neb_world(mp)
    g = w.ship("Galaxy", "Galaxy", (0.0, 0.0, 0.0))
    w.take()
    n.run("outside", [g], 30)
    for tag, y in (("in_a", 2500.0), ("a_and_b", 4000.0), ("b_only", 5800.0),
                   ("outside", 9000.0), ("in_b", 5500.0), ("in_a_again",
                                                          2000.0)):
        g.SetTranslateXYZ(0.0, y, 0.0)
        g.UpdateNodeOnly()
        n.run(tag, [g], 40)
    g.GetSensorSubsystem().SetConditionPercentage(0.25)
    n.run("damaged_sensor", [g], 20)
    other = App.SetClass_Create()
    App.g_kSetManager.AddSet(other, "P2N2")
    w.labels.name(other, "P2N2")
    w.set.RemoveObjectFromSet("Galaxy")
    other.AddObjectToSet(g, "Galaxy")
    n.run("clear_set", [g], 20, pset=other)
    return n.rows


def _neb_first_sighting(mp):
    w, n = _neb_world(mp)
    g = w.ship("Galaxy", "Galaxy", (0.0, 3000.0, 0.0))
    v = w.ship("Vorcha", "Vorcha", (0.0, 5200.0, 0.0))
    v.GetShields().TurnOff()
    w.take()
    n.run("first", [g, v], 60)
    v.SetTranslateXYZ(0.0, 9000.0, 0.0)
    v.UpdateNodeOnly()
    n.run("vorcha_out", [g, v], 30)
    v.SetTranslateXYZ(0.0, 3200.0, 0.0)
    v.UpdateNodeOnly()
    n.run("vorcha_in_a", [g, v], 30)
    return n.rows


NEB_CASES = {"path": ("neb", _neb_path),
             "first_sighting": ("neb", _neb_first_sighting)}

FIXTURES = {"p2_articulation_queries_vectors.json.gz": ART_CASES,
            "p2_nebula_sensor_vectors.json.gz": NEB_CASES}


def run(mp, case):
    _kind, fn = case
    ps.seed(SEED)
    try:
        return fn(mp)
    finally:
        from engine.appc import articulation
        from engine.appc import physical_parents as pp
        articulation.set_dev_override(None)
        pp.clear_preview()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        from engine.core.game import _set_current_game
        _set_current_game(None)


def check_p2_articulation_queries(doc):
    for name, rows in doc["cases"].items():
        assert rows[0][2]["rig"], "%s has no rig" % name
        reach = [r[2]["reach"] for r in rows]
        assert any(float.fromhex(x[1][1]) > 0.0 for rr in reach for x in rr), \
            name
        moved = [r for r in rows if r[0].startswith("to_warp")
                 and r[2]["transitions"]]
        assert moved, "%s never swung toward warp" % name


def check_p2_nebula_sensor(doc):
    path = doc["cases"]["path"]
    ranges = {str(r[4][0][1]) for r in path}
    assert len(ranges) >= 3, "the sensor range never changed: %r" % ranges
    first = doc["cases"]["first_sighting"]
    assert first[0][2], "nothing posted at the first sighting"


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))
