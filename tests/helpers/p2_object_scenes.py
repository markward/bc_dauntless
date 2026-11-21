"""The C runtime phase 2 object contracts' recorder (phase 2, Task 3: r1 §6
"Task 0 candidates" 5, §7 traps 2 and 6; spec docs/superpowers/specs/
2026-11-21-c-runtime-phase2-native-objects-design.md §10; plan
docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md). Two
fixtures, recorded by ``python -m tests.helpers.p2_object_scenes
--record``:

* ``p2_group_membership_vectors.json.gz`` (:data:`GROUP_CASES`): ObjectGroup
  membership delivery with ONE group watching each name (the multi-group
  order becomes creation order in Task 8 and is recorded then, as
  ``p2_group_membership_multi``). Per op (an SDK call): its return, every
  event posted by it (ET_OBJECT_GROUP_OBJECT_ENTERED / EXITED_SET with the
  object, ET_OBJECT_GROUP_CHANGED at the tick queue's drain, the set
  doors' ET_ENTERED / EXITED_SET), and every group's App answers
  (``GetNameTuple``, ``IsNameInGroup``, ``IsEventFlagSet``,
  ``GetNumActiveObjects``, ``GetActiveObjectTuple``,
  ``GetActiveObjectTupleInSet`` per set, a WithInfo group's ``GetInfo``).
  Cases: enter / exit / move / delete / rename; flags per name and
  group-wide, cleared; a group-level flag set before a name is added; a
  sibling group holding the name without the flag (silent); edits
  (AddName / RemoveName / RemoveAllNames, an absent name) and their
  ET_OBJECT_GROUP_CHANGED at the drain; a handler that edits the group and
  one that raises, mid-delivery; ObjectGroupWithInfo.
* ``p2_group_membership_multi_vectors.json.gz`` (:data:`MULTI_CASES`;
  Task 8 Step 1, recorded at its BASE): SEVERAL groups watching one name,
  delivered in the groups' CREATION order (spec §10 ruling; at BASE the
  recorder imposed that order on ObjectGroup._live, whose WeakSet iterated
  in address order). Each watcher's instance handler logs its delivery.
  Cases: the order (watchers made in an order their labels are not in, a
  silent holder, a later watcher, a cleared flag, a re-armed flag, a name
  dropped and taken back); handler edits mid-delivery (an earlier watcher
  drops the name from a later one, which is then not delivered; one adds
  the name to a later group, which is; a group made mid-delivery is not;
  a watcher's handler raises).
* ``p2_set_doors_behaviour_vectors.json.gz`` (:data:`DOOR_CASES`): what
  the set doors do, REPLACING ``set_doors_vectors``' ``__class__``-swap
  ops (spec §10, Mark "Yes, both") with the SDK's own ways a ship becomes
  a rock: built in no set (``loadspacehelper.CreateShip`` of the stock
  Asteroid script, then added), and IN a set (``ShipClass_Create``,
  ``AddObjectToSet``, the asteroid hardpoint's ``LoadPropertySet``, then
  ``SetupProperties``: it becomes a rock while a member). Per op: the
  events, then every set's membership (``GetObjectList``, ``GetObject``
  per identifier, ``GetClassObjectList`` for CT_SHIP / CT_PLANET / CT_SUN /
  CT_DAMAGEABLE_OBJECT / CT_PHYSICS_OBJECT / CT_OBJECT, ``GetTargetableObjects``),
  every object's ``GetContainingSet`` / ``GetName`` / ``GetTarget`` /
  ``IsDying`` and whether it behaves as a rock (p2_damage_scenes'
  ``rock_behaviour``: SetAI ignored, shields zeroed, Cast), and the
  engine's rosters (``ship_iter.iter_ships`` / ``iter_non_rock_ships`` /
  ``iter_rocks``). Ops: add, overwrite an identifier, a second identifier,
  remove, re-add, move, delete, SetDeleteMe and the sweep, a ship
  targeting the rock and the rock leaving, a set deleted, and an
  ET_EXITED_SET handler that reads membership and moves the object again.

SEAMS -- BINDING on Task 8 (objects, groups, sets) and Task 12 (rocks):
events through ``App.g_kEventManager.AddEvent`` (looked up at each post);
the group ``ET_OBJECT_GROUP_CHANGED`` drained by ``GameLoop.tick``; the
rosters read through ``engine.appc.ship_iter`` (``iter_ships``,
``iter_non_rock_ships``, ``iter_rocks``); a rock recognised by
``p2_damage_scenes.rock_behaviour`` (App calls only); SDK handlers by
module-function name (``AddBroadcastPythonFuncHandler`` /
``AddPythonFuncHandlerForInstance``). A task that moves these keeps them
callable (or repoints this recorder in the same commit) with the vectors
unmoved.
The set doors' rock-ness is observed through the native readers of a
member's rock flag: ``sensor_occlusion.blocked`` and
``sensor_detection.can_detect`` (Task 12 / Task 19 keep them callable).

* Tasks 8, 9, 10, 11, 12, 14, 15, 16, 17 and 19 (every task whose code
  posts an event this fixture observes): every event is observed by the
  ``App.g_kEventManager.AddEvent`` spy (tests/helpers/p2_surface.Events,
  installed on the manager by attribute). Native code that posts (a
  callout included) must post through ``App.g_kEventManager.AddEvent``,
  looked up at call time, or the task repoints the spy in the same
  commit, with the vectors unmoved.

RNG: no op draws (measured: identical seeded 7 instead of SEED). Labels:
objects and sets by name (creation order on a clash), groups ``G<name>``.
A moved vector is BLOCKED (spec §10): diagnose, then Mark rules; never
re-record it.
"""
from __future__ import annotations

import sys
import types

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw

FORMAT = 1
SEED = 20261121

#: The log a scene's SDK-shaped handlers write.
LOG = []


class Scene:
    def __init__(self, mp):
        self.mp = mp
        self.w = pw.World(mp, None)
        self.labels = self.w.labels
        self.sets = []
        self.objects = []
        self.groups = []
        self.rows = []
        del LOG[:]

    def new_set(self, name):
        s = App.SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
        self.labels.name(s, name)
        self.sets.append(s)
        return s

    def obj(self, obj, label):
        self.labels.name(obj, label)
        self.objects.append(obj)
        return obj

    def ship(self, name):
        from engine.appc.ships import ShipClass_Create
        return self.obj(ShipClass_Create(name), name)

    def group(self, label, cls=None):
        g = (cls or App.ObjectGroup)()
        self.labels.name(g, label)
        self.groups.append(g)
        return g

    def op(self, tag, fn, snap):
        try:
            res = ps.enc(fn(), self.labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        log = cv.hexify(list(LOG))
        del LOG[:]
        events = self.w.take()
        state = snap()
        self.w.take()           # the snapshot's own probes post: not the op's
        del LOG[:]
        self.rows.append([tag, res, log, events, state])

    def tick(self, tag, snap, n=1):
        """The game's loop (the tick queue's drain posts the group edits)."""
        self.op(tag, lambda: self.w.tick(n), snap)


# ── group membership ────────────────────────────────────────────────────────

def _flags():
    G = App.ObjectGroup
    return (G.ENTERED_SET, G.EXITED_SET, G.GROUP_CHANGED)


def _groups_snap(sc, names):
    def snap():
        out = []
        for g in sc.groups:
            row = [ps.enc(g, sc.labels),
                   sorted(ps.enc(list(g.GetNameTuple()))),
                   [[n, g.IsNameInGroup(n)] + [g.IsEventFlagSet(n, f)
                                              for f in _flags()]
                    for n in names],
                   ps.call(g, "GetNumActiveObjects"),
                   sorted(str(x) for x in ps.enc(list(
                       g.GetActiveObjectTuple()), sc.labels)),
                   [[ps.enc(s, sc.labels), sorted(str(x) for x in ps.enc(
                       list(g.GetActiveObjectTupleInSet(s)), sc.labels))]
                    for s in sc.sets]]
            if ps.public(type(g), "GetInfo", None) is not None:
                row.append([[n, ps.call(g, "GetInfo", (n,), sc.labels)]
                            for n in names])
            out.append(row)
        return out
    return snap


def _enter_exit(mp):
    sc = Scene(mp)
    a, b = sc.new_set("SetA"), sc.new_set("SetB")
    bart = sc.ship("Bart")
    lisa = sc.ship("Lisa")
    names = ("Bart", "Lisa", "Homer")
    g = sc.group("GBart")
    other = sc.group("GLisa")
    snap = _groups_snap(sc, names)
    ENTER, EXIT, CHANGED = _flags()
    sc.op("AddName Bart", lambda: g.AddName("Bart"), snap)
    sc.op("SetEventFlag Bart ENTER", lambda: g.SetEventFlag("Bart", ENTER),
          snap)
    sc.op("SetEventFlag Bart EXIT", lambda: g.SetEventFlag("Bart", EXIT),
          snap)
    sc.op("other AddName Lisa", lambda: other.AddName("Lisa"), snap)
    sc.op("other SetEventFlag ENTER (group-wide)",
          lambda: other.SetEventFlag(ENTER), snap)
    sc.op("other AddName Homer (after the group flag)",
          lambda: other.AddName("Homer"), snap)
    sc.tick("tick", snap)
    sc.op("add Bart to A", lambda: a.AddObjectToSet(bart, "Bart"), snap)
    sc.op("add Lisa to A", lambda: a.AddObjectToSet(lisa, "Lisa"), snap)
    sc.op("remove Bart from A", lambda: a.RemoveObjectFromSet("Bart"), snap)
    sc.op("add Bart to B", lambda: b.AddObjectToSet(bart, "Bart"), snap)
    sc.op("move Lisa A->B", lambda: (a.RemoveObjectFromSet("Lisa"),
                                     b.AddObjectToSet(lisa, "Lisa")), snap)
    sc.op("ClearEventFlag Bart EXIT", lambda: g.ClearEventFlag("Bart", EXIT),
          snap)
    sc.op("remove Bart from B (no exit flag)",
          lambda: b.RemoveObjectFromSet("Bart"), snap)
    sc.op("add Bart to A as Homer", lambda: a.AddObjectToSet(bart, "Homer"),
          snap)
    sc.op("SetName Bart->Homer", lambda: bart.SetName("Homer"), snap)
    sc.op("remove Homer", lambda: a.RemoveObjectFromSet("Homer"), snap)
    homer = sc.ship("Homer")
    sc.op("add Homer to A", lambda: a.AddObjectToSet(homer, "Homer"), snap)
    sc.op("delete Lisa from B", lambda: b.DeleteObjectFromSet("Lisa"), snap)
    sc.tick("tick", snap, 2)
    return sc.rows


def _edits(mp):
    sc = Scene(mp)
    a = sc.new_set("SetA")
    names = ("Bart", "Lisa", "Maggie")
    for n in names:
        a.AddObjectToSet(sc.ship(n), n)
    g = sc.group("GEdit")
    w = sc.group("GWithInfo", App.ObjectGroupWithInfo)
    snap = _groups_snap(sc, names)
    CHANGED = App.ObjectGroup.GROUP_CHANGED
    sc.op("AddName Bart (no GROUP_CHANGED yet)", lambda: g.AddName("Bart"),
          snap)
    sc.tick("tick", snap)
    sc.op("SetEventFlag GROUP_CHANGED (group-wide)",
          lambda: g.SetEventFlag(CHANGED), snap)
    sc.op("AddName Lisa", lambda: g.AddName("Lisa"), snap)
    sc.op("AddName Bart again", lambda: g.AddName("Bart"), snap)
    sc.tick("tick (one CHANGED)", snap)
    sc.op("RemoveName Absent", lambda: g.RemoveName("Absent"), snap)
    sc.tick("tick", snap)
    sc.op("RemoveName Lisa", lambda: g.RemoveName("Lisa"), snap)
    sc.op("AddName Maggie", lambda: g.AddName("Maggie"), snap)
    sc.tick("tick", snap)
    sc.op("RemoveAllNames", lambda: g.RemoveAllNames(), snap)
    sc.tick("tick", snap)
    sc.op("info SetEventFlag Lisa GROUP_CHANGED (per name)",
          lambda: w.SetEventFlag("Lisa", CHANGED), snap)
    sc.op("info AddNameAndInfo Bart", lambda: w.AddNameAndInfo("Bart", 7),
          snap)
    sc.op("info AddNameAndInfo Lisa", lambda: w.AddNameAndInfo(
        "Lisa", "info"), snap)
    sc.tick("tick (Lisa's flag predates her)", snap)
    sc.op("info RemoveName Bart", lambda: w.RemoveName("Bart"), snap)
    sc.tick("tick", snap)
    sc.op("info RemoveName Lisa", lambda: w.RemoveName("Lisa"), snap)
    sc.op("info GetInfo absent", lambda: w.GetInfo("Absent"), snap)
    sc.tick("tick", snap)
    return sc.rows


def _handler_edits(mp):
    sc = Scene(mp)
    a = sc.new_set("SetA")
    names = ("Bart", "Lisa")
    bart, lisa = sc.ship("Bart"), sc.ship("Lisa")
    g = sc.group("GHandler")
    ENTER, EXIT, CHANGED = _flags()
    for n in names:
        g.AddName(n)
    g.SetEventFlag(ENTER)
    g.SetEventFlag(EXIT)
    mod = types.ModuleType("_p2_group_handlers")

    def entered(_obj, evt):
        obj = evt.GetObjPtr()
        LOG.append(["entered", obj.GetName(),
                    ps.enc(obj.GetContainingSet(), sc.labels),
                    g.IsNameInGroup(obj.GetName())])
        if obj.GetName() == "Bart":
            g.RemoveName("Lisa")
        if obj.GetName() == "Lisa":
            raise RuntimeError("a handler that raises")

    def exited(_obj, evt):
        obj = evt.GetObjPtr()
        LOG.append(["exited", obj.GetName(),
                    ps.enc(obj.GetContainingSet(), sc.labels)])
        g.AddName("Lisa")
    mod.entered, mod.exited = entered, exited
    mp.setitem(sys.modules, "_p2_group_handlers", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET, a,
        "_p2_group_handlers.entered", g)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_OBJECT_GROUP_OBJECT_EXITED_SET, a,
        "_p2_group_handlers.exited", g)
    snap = _groups_snap(sc, names)
    sc.op("add Bart (handler removes Lisa)",
          lambda: a.AddObjectToSet(bart, "Bart"), snap)
    sc.op("add Lisa (not watched now)",
          lambda: a.AddObjectToSet(lisa, "Lisa"), snap)
    sc.op("remove Bart (handler adds Lisa)",
          lambda: a.RemoveObjectFromSet("Bart"), snap)
    g.SetEventFlag(ENTER)
    sc.op("remove Lisa", lambda: a.RemoveObjectFromSet("Lisa"), snap)
    sc.op("add Lisa (handler raises)",
          lambda: a.AddObjectToSet(lisa, "Lisa"), snap)
    sc.tick("tick", snap)
    return sc.rows


def _non_ships(mp):
    sc = Scene(mp)
    a = sc.new_set("SetA")
    from engine.appc.planet import Planet_Create
    planet = sc.obj(Planet_Create(100.0, ""), "Moon")
    planet.SetName("Moon")
    wp = sc.obj(App.Waypoint_Create("Nav", "SetA", None), "Nav")
    g = sc.group("GMixed")
    for n in ("Moon", "Nav"):
        g.AddName(n)
    for f in _flags():
        g.SetEventFlag(f)
    snap = _groups_snap(sc, ("Moon", "Nav"))
    sc.op("add Moon", lambda: a.AddObjectToSet(planet, "Moon"), snap)
    sc.op("remove Moon", lambda: a.RemoveObjectFromSet("Moon"), snap)
    sc.op("Nav present", lambda: a.GetObject("Nav"), snap)
    sc.op("delete Nav", lambda: a.DeleteObjectFromSet("Nav"), snap)
    sc.tick("tick", snap)
    del wp
    return sc.rows


GROUP_CASES = {"enter_exit": _enter_exit, "edits": _edits,
               "handler_edits": _handler_edits, "non_ships": _non_ships}


# ── group membership: several groups watching one name ─────────────────────

def _multi_handler_module(mp, sc, edits):
    """`_p2_multi_handlers.on(group, evt)`: logs the delivery (which group,
    which event, the object) and runs the group's edit, if any, from
    `edits` (group label -> callable)."""
    mod = types.ModuleType("_p2_multi_handlers")

    def on(group, evt):
        label = ps.enc(group, sc.labels)
        LOG.append(["delivered", label, evt.GetEventType(),
                    ps.enc(evt.GetObjPtr(), sc.labels)])
        fn = edits.get(label)
        if fn is not None:
            fn()
    mod.on = on
    mp.setitem(sys.modules, "_p2_multi_handlers", mod)


def _multi_order(mp):
    sc = Scene(mp)
    a, b = sc.new_set("SetA"), sc.new_set("SetB")
    bart = sc.ship("Bart")
    # Created in this order; the labels are NOT in that order.
    gs = [sc.group(lab) for lab in ("GZulu", "GAlpha", "GMike", "GQuiet")]
    zulu, alpha, mike, quiet = gs
    ENTER, EXIT, CHANGED = _flags()
    _multi_handler_module(mp, sc, {})
    for g in (zulu, alpha, mike):
        g.AddName("Bart")
        g.SetEventFlag("Bart", ENTER)
        g.SetEventFlag("Bart", EXIT)
    quiet.AddName("Bart")       # holds the name, no flag: silent
    for g in gs:
        for et in (App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET,
                   App.ET_OBJECT_GROUP_OBJECT_EXITED_SET):
            g.AddPythonFuncHandlerForInstance(et, "_p2_multi_handlers.on")
    snap = _groups_snap(sc, ("Bart",))
    sc.op("add Bart to A (three watchers)",
          lambda: a.AddObjectToSet(bart, "Bart"), snap)
    late = sc.group("GBravo")
    late.AddPythonFuncHandlerForInstance(
        App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET, "_p2_multi_handlers.on")
    late.AddPythonFuncHandlerForInstance(
        App.ET_OBJECT_GROUP_OBJECT_EXITED_SET, "_p2_multi_handlers.on")
    sc.op("a later group watches Bart (group-wide flags)",
          lambda: (late.SetEventFlag(ENTER), late.SetEventFlag(EXIT),
                   late.AddName("Bart")), snap)
    sc.op("remove Bart from A (four watchers)",
          lambda: a.RemoveObjectFromSet("Bart"), snap)
    sc.op("GAlpha clears EXIT", lambda: alpha.ClearEventFlag("Bart", EXIT),
          snap)
    sc.op("first group re-arms ENTER (no reordering)",
          lambda: zulu.SetEventFlag("Bart", ENTER), snap)
    sc.op("add Bart to B", lambda: b.AddObjectToSet(bart, "Bart"), snap)
    sc.op("move Bart B->A", lambda: (b.RemoveObjectFromSet("Bart"),
                                     a.AddObjectToSet(bart, "Bart")), snap)
    sc.op("GMike drops Bart", lambda: mike.RemoveName("Bart"), snap)
    sc.op("GMike takes Bart back (stays third)",
          lambda: mike.AddName("Bart"), snap)
    sc.op("delete Bart from A", lambda: a.DeleteObjectFromSet("Bart"),
          snap)
    sc.tick("tick", snap)
    return sc.rows


def _multi_handler_edits(mp):
    sc = Scene(mp)
    a = sc.new_set("SetA")
    bart = sc.ship("Bart")
    first, second, third, fourth = [
        sc.group(lab) for lab in ("GFirst", "GSecond", "GThird", "GFourth")]
    ENTER, EXIT, CHANGED = _flags()
    made = []

    def first_edit():
        if not made:                    # the first delivery only
            third.RemoveName("Bart")    # a later watcher drops the name

    def second_edit():
        if made:
            return
        fourth.AddName("Bart")          # a later group takes the name
        g = App.ObjectGroup()           # a group made mid-delivery
        sc.labels.name(g, "GNew")
        made.append(g)
        g.SetEventFlag(ENTER)
        g.AddName("Bart")
        g.AddPythonFuncHandlerForInstance(
            App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET, "_p2_multi_handlers.on")

    def third_edit():
        raise RuntimeError("a watcher's handler raises")
    _multi_handler_module(mp, sc, {"GFirst0": first_edit,
                                   "GSecond0": second_edit,
                                   "GThird0": third_edit})
    for g in (first, second, third):
        g.AddName("Bart")
    for g in (first, second, third, fourth):
        g.SetEventFlag(ENTER)
        g.SetEventFlag(EXIT)
        for et in (App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET,
                   App.ET_OBJECT_GROUP_OBJECT_EXITED_SET):
            g.AddPythonFuncHandlerForInstance(et, "_p2_multi_handlers.on")
    snap = _groups_snap(sc, ("Bart",))
    sc.op("add Bart (GFirst drops GThird, GSecond adds GFourth + a new "
          "group)", lambda: a.AddObjectToSet(bart, "Bart"), snap)
    sc.op("remove Bart (GThird gone)", lambda: a.RemoveObjectFromSet("Bart"),
          snap)
    sc.op("GThird takes Bart back", lambda: third.AddName("Bart"), snap)
    sc.op("add Bart again (the new group is now a watcher; GThird raises)",
          lambda: a.AddObjectToSet(bart, "Bart"), snap)
    sc.tick("tick", snap)
    return sc.rows


MULTI_CASES = {"order": _multi_order, "handler_edits": _multi_handler_edits}


# ── set doors ───────────────────────────────────────────────────────────────

_CT = ("CT_SHIP", "CT_PLANET", "CT_SUN", "CT_DAMAGEABLE_OBJECT",
       "CT_PHYSICS_OBJECT", "CT_OBJECT")


def _is_rock(obj, labels):
    from tests.helpers.p2_damage_scenes import rock_behaviour
    try:
        return rock_behaviour(obj, labels)
    except Exception as e:  # noqa: BLE001  the failure IS the answer
        return ["raise", type(e).__name__]


def _doors_snap(sc, idents):
    def snap():
        from engine.appc import ship_iter
        lab = sc.labels
        sets = []
        for s in sc.sets:
            if App.g_kSetManager.GetSet(s.GetName()) is not s:
                sets.append([ps.enc(s, lab), "dropped",
                             sorted(str(x) for x in ps.enc(
                                 list(s.GetObjectList()), lab))])
                continue
            sets.append([
                ps.enc(s, lab),
                [str(x) for x in ps.enc(list(s.GetObjectList()), lab)],
                [[i, ps.enc(s.GetObject(i), lab)] for i in idents],
                [[ct, sorted(str(x) for x in ps.enc(list(
                    s.GetClassObjectList(ps.public(App, ct))), lab))]
                 for ct in _CT],
                sorted(str(x) for x in ps.enc(
                    list(s.GetTargetableObjects()), lab))])
        objs = [[ps.enc(o, lab), ps.enc(o.GetContainingSet(), lab),
                 ps.call(o, "GetName"), ps.call(o, "GetTarget", (), lab),
                 ps.call(o, "IsDying"), _is_rock(o, lab), pw.pose(o, lab)]
                for o in sc.objects]
        rosters = [sorted(str(x) for x in ps.enc(list(fn()), lab))
                   for fn in (ship_iter.iter_ships,
                              ship_iter.iter_non_rock_ships,
                              ship_iter.iter_rocks)]
        return [sets, objs, rosters, _sensing(sc)]
    return snap


def _sensing(sc):
    """Each watched (observer, target) pair: what the native readers of a
    set member's rock flag answer about it. ``can_detect`` and the
    observer's sensors (a major rock on the line of sight hides the target:
    sensor_occlusion, answered by the native kernel from the set index's
    rock bucket), only while both share a set."""
    from engine.appc import sensor_detection, sensor_occlusion
    out = []
    for a, b in getattr(sc, "sense", ()):
        sa = a.GetContainingSet()
        if sa is None or sa is not b.GetContainingSet():
            out.append([ps.enc(a, sc.labels), ps.enc(b, sc.labels), None])
            continue
        sen = a.GetSensorSubsystem()
        out.append([ps.enc(a, sc.labels), ps.enc(b, sc.labels), [
            bool(sensor_occlusion.blocked(a, b)),
            bool(sensor_detection.can_detect(a, b)),
            ps.call(sen, "IsObjectVisible", (b,)),
            ps.call(sen, "IsObjectNear", (b,))]])
    return out


def _rock_in_set_ship(sc, s, name):
    """A ship that becomes a rock WHILE a member of `s`, the SDK's calls:
    ShipClass_Create, AddObjectToSet, the asteroid hardpoint's
    LoadPropertySet, SetupProperties."""
    import importlib
    ship = sc.ship(name)
    s.AddObjectToSet(ship, name)
    App.g_kModelPropertyManager.ClearLocalTemplates()
    mod = importlib.import_module("ships.Hardpoints.asteroid")
    importlib.reload(mod)
    mod.LoadPropertySet(ship.GetPropertySet())
    return ship


def _doors_rocks(mp):
    sc = Scene(mp)
    a, b = sc.new_set("DoorA"), sc.new_set("DoorB")
    idents = ("Galaxy", "Rock", "Made", "Second", "Planet")
    snap = _doors_snap(sc, idents)
    g = sc.obj(ps.create_ship("Galaxy", "Galaxy"), "Galaxy")
    sc.op("add Galaxy", lambda: a.AddObjectToSet(g, "Galaxy"), snap)
    made = sc.obj(ps.create_ship("Asteroid", "Made"), "Made")
    sc.op("add CreateShip asteroid", lambda: a.AddObjectToSet(made, "Made"),
          snap)
    holder = {}
    sc.op("add a ShipClass, load the asteroid hardpoint",
          lambda: holder.setdefault("rock", _rock_in_set_ship(
              sc, a, "Rock")), snap)
    rock = holder["rock"]
    # The line of sight: the Galaxy at the origin, a Vor'cha behind where
    # the rock will sit (a major rock: scaled past the blocker radius).
    far = sc.obj(ps.create_ship("Vorcha", "Behind"), "Behind")
    far.SetTranslateXYZ(0.0, 600.0, 0.0)
    far.UpdateNodeOnly()
    sc.op("add Behind (seen past the ship-to-be)",
          lambda: a.AddObjectToSet(far, "Behind"), snap)

    def place():
        rock.SetTranslateXYZ(0.0, 300.0, 0.0)
        rock.SetScale(20.0)
        rock.UpdateNodeOnly()
    sc.sense = [(g, far)]
    sc.tick("tick x90 (the sensors powered)", snap, 90)
    sc.op("the ShipClass placed on the line of sight, scaled", place, snap)
    sc.tick("tick", snap)
    sc.op("SetupProperties in the set (becomes a rock)",
          lambda: rock.SetupProperties(), snap)
    sc.tick("tick (the rock now occludes)", snap)
    def drift():
        rock.SetAngularVelocity(pw.tg(0.0, 0.0, 0.5),
                                App.PhysicsObjectClass.DIRECTION_WORLD_SPACE)
        rock.SetVelocity(pw.tg(1.0, 0.5, 0.0))
    sc.op("the rock given a spin and a drift", drift, snap)
    sc.tick("tick x30 (the rock flies as a rock)", snap, 30)
    sc.op("Galaxy targets the rock", lambda: g.SetTarget(rock), snap)
    sc.op("rock under a second identifier",
          lambda: a.AddObjectToSet(rock, "Second"), snap)
    sc.op("remove Second", lambda: a.RemoveObjectFromSet("Second"), snap)
    sc.op("move rock A->B", lambda: (a.RemoveObjectFromSet("Rock"),
                                     b.AddObjectToSet(rock, "Rock")), snap)
    sc.op("Galaxy to B", lambda: (a.RemoveObjectFromSet("Galaxy"),
                                  b.AddObjectToSet(g, "Galaxy")), snap)
    sc.op("Galaxy targets the rock in B", lambda: g.SetTarget(rock), snap)
    from engine.appc.planet import Planet_Create
    planet = sc.obj(Planet_Create(50.0, ""), "Planet")
    sc.op("add planet as Rock (overwrite an identifier)",
          lambda: b.AddObjectToSet(planet, "Rock"), snap)
    sc.op("add planet as Planet", lambda: b.AddObjectToSet(planet, "Planet"),
          snap)
    sc.op("rock SetDeleteMe", lambda: rock.SetDeleteMe(1), snap)
    sc.tick("tick (the sweep)", snap, 2)
    sc.op("delete Made", lambda: a.DeleteObjectFromSet("Made"), snap)
    sc.tick("tick", snap)
    sc.op("delete set DoorA", lambda: App.g_kSetManager.DeleteSet("DoorA"),
          snap)
    sc.tick("tick", snap)
    return sc.rows


def _doors_handler(mp):
    sc = Scene(mp)
    a, b = sc.new_set("DoorA"), sc.new_set("DoorB")
    idents = ("Rock", "Galaxy")
    snap = _doors_snap(sc, idents)
    rock = sc.obj(ps.create_ship("Asteroid", "Rock"), "Rock")
    g = sc.obj(ps.create_ship("Galaxy", "Galaxy"), "Galaxy")
    a.AddObjectToSet(rock, "Rock")
    a.AddObjectToSet(g, "Galaxy")
    g.SetTarget(rock)
    mod = types.ModuleType("_p2_door_handlers")

    def exited(_obj, evt):
        obj = App.ObjectClass_Cast(evt.GetDestination())
        LOG.append(["exited", evt.GetCString(), ps.enc(obj, sc.labels),
                    ps.enc(obj.GetContainingSet(), sc.labels),
                    ps.enc(a.GetObject("Rock"), sc.labels),
                    [str(x) for x in ps.enc(list(a.GetObjectList()),
                                            sc.labels)]])
        if obj is rock and b.GetObject("Rock") is None:
            b.AddObjectToSet(rock, "Rock")
            LOG.append(["re-added", ps.enc(rock.GetContainingSet(),
                                           sc.labels)])
    mod.exited = exited
    mp.setitem(sys.modules, "_p2_door_handlers", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_EXITED_SET, a, "_p2_door_handlers.exited")
    sc.op("start", lambda: None, snap)
    sc.op("remove Rock (handler re-adds to B)",
          lambda: a.RemoveObjectFromSet("Rock"), snap)
    sc.op("remove Galaxy", lambda: a.RemoveObjectFromSet("Galaxy"), snap)
    sc.op("Galaxy to B", lambda: b.AddObjectToSet(g, "Galaxy"), snap)
    sc.op("delete Rock from B", lambda: b.DeleteObjectFromSet("Rock"), snap)
    sc.tick("tick", snap)
    return sc.rows


DOOR_CASES = {"rocks": _doors_rocks, "handler": _doors_handler}

FIXTURES = {"p2_group_membership_vectors.json.gz": GROUP_CASES,
            "p2_group_membership_multi_vectors.json.gz": MULTI_CASES,
            "p2_set_doors_behaviour_vectors.json.gz": DOOR_CASES}


class _CreationOrderLive(type(App.ObjectGroup._live)):
    """THE CONTRACT'S ORDER, imposed at BASE (Task 8 Step 1, recorded
    before the native group registry existed): ObjectGroup._live iterated in
    CREATION order (each group's object id, which the id counter hands out
    in construction order) instead of the WeakSet's address order, so the
    multi-group fixture records the order the native registry delivers in
    (spec §10 "Group membership delivery order"). Removed with `_live`."""

    def __iter__(self):
        return iter(sorted(super().__iter__(), key=lambda g: g.GetObjID()))


def _creation_order(mp):
    if hasattr(App.ObjectGroup, "_live"):
        live = _CreationOrderLive()
        for g in App.ObjectGroup._live:
            live.add(g)
        mp.setattr(App.ObjectGroup, "_live", live)


def run(mp, case):
    ps.seed(SEED)
    try:
        if case in MULTI_CASES.values():
            _creation_order(mp)
        return case(mp)
    finally:
        del LOG[:]
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        from engine.core.game import _set_current_game
        _set_current_game(None)


def check_p2_group_membership(doc):
    cases = doc["cases"]
    et = {App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET,
          App.ET_OBJECT_GROUP_OBJECT_EXITED_SET}
    changed = App.ET_OBJECT_GROUP_CHANGED
    posts = [e for rows in cases.values() for r in rows for e in r[3]]
    assert any(e[0] in et for e in posts), "no membership delivery"
    assert any(e[0] == changed for e in posts), "no group change"
    # Single-group delivery only (Task 8 records the multi-group order).
    for rows in cases.values():
        for r in rows:
            got = [(e[0], str(e[3])) for e in r[3] if e[0] in et]
            assert len(got) == len(set(got)), (r[0], got)
    logs = [r[2] for r in cases["handler_edits"] if r[2]]
    assert logs, "the handlers never ran"


def check_p2_group_membership_multi(doc):
    et = {App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET,
          App.ET_OBJECT_GROUP_OBJECT_EXITED_SET}
    first = doc["cases"]["order"][0]
    dests = [str(e[2]) for e in first[3] if e[0] in et]
    # Creation order, not the labels' order (GZulu was made first).
    assert dests == ["GZulu0", "GAlpha0", "GMike0"], dests
    assert [r[1] for r in first[2]] == dests, first[2]
    edits = doc["cases"]["handler_edits"][0]
    got = [str(e[2]) for e in edits[3] if e[0] in et]
    assert "GThird0" not in got and "GFourth0" in got, got
    assert not any(d.startswith("GNew") for d in got), got


def check_p2_set_doors_behaviour(doc):
    rows = doc["cases"]["rocks"]
    became = [r for r in rows if r[0].startswith("SetupProperties")][0]
    rock = [o for o in became[4][1] if o[0] == "Rock0"][0]
    before = [r for r in rows if r[0].startswith("add a ShipClass")][0]
    rock_before = [o for o in before[4][1] if o[0] == "Rock0"][0]
    assert rock[5] != rock_before[5], "the ship never became a rock"
    assert became[4][2] != before[4][2], "the rosters never moved"


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))
