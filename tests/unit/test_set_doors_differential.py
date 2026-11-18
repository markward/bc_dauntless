"""The set membership doors against their frozen oracle (native App layer
Stage 7d Task 1; spec docs/superpowers/specs/2026-11-18-native-app-stage7d-
set-membership-design.md section 6.1).

Seeded op streams run on real SetClasses and on tests/helpers/
set_doors_oracle.py side by side, over one shared object pool. The ops:
  - adds, overwrites (torpedo <-> non-torpedo among them), pop-then-re-add,
    removes, deletes, moves, an object under a second identifier;
  - removal handlers that re-add or remove; the subscriber reads
    membership, the containing set, the Set row and walks the set
    (GetFirstObject / GetNextObject on the leaving object) while it runs;
  - ProximityManager members, hide_contacts, rock reclassification;
  - ships' targets (set before an add and changed between ops) and
    SetDeleteMe flags (likewise);
  - a set the SetManager has dropped, still used by the doors;
  - GetObject / GetFirstObject / GetNextObject walks (-1, a duplicate, an
    id-less member, a LEAVING entry, wrap).
The pool holds one row-less ship (forget_row), so the Set row's -2 entry
is exercised.

After every op the real side must equal the oracle:
  - `_objects` and `_non_torpedo` items, in order;
  - every object's `_containing_set` and name;
  - the class list of every CT tag, the contact views (ships_in /
    nebulae_in), the torpedo / planet / sun / rock lists, the index
    handles, held_sets, sets_holding and recorded own ids;
  - per set, the target counts and targeting lists of every current
    target, and the flagged (SetDeleteMe) identifiers; delete_me_pending;
  - the Set row's `ships` / `nebulae` ids;
  - the ordered effect log. The real side is spied: subscriber `_fire`,
    every `AddEvent` (type, source, destination, string, and the
    destination's containing set and every Set row AT POST TIME),
    `sensor_contacts.on_exited_set`, ObjectGroup membership,
    `broadcast_object_deleted`, `publish_added` (each with the object's
    containing set at the call), `proximity_cache.bump`,
    `contact_refresh.mark_dirty`, `hum_allocator.mark_dirty`.

The rules the oracle computes per object (handle, own id, target id,
delete-me, Set-row entry) are its own frozen copies, never the engine's
live functions (Stage 7d changes them).

Non-launch: no mission boots, the sets are built headlessly.
"""
import gc
import random

import App
import pytest

import _dauntless_host as _h
from engine.appc import (
    contact_refresh, native_combat, object_types, objects as objects_mod,
    proximity_cache, sensor_contacts, set_index, ship_lifecycle,
)
from engine.appc.objects import ObjectClass, ObjectGroup
from engine.appc.placement import Waypoint
from engine.appc.planet import Planet, Planet_Create, Sun, Sun_Create
from engine.appc.projectiles import Torpedo
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.audio import hum_allocator
from engine.rocks.rock import RockClass, RockClass_Create
from tests.helpers.rowless import forget_row
from tests.helpers.set_doors_oracle import (
    ShadowSet, ShadowWorld, frozen_row_entry,
)

SEEDS = range(8)
OPS_PER_SEED = 200
ABSENT = "<absent>"


class _Bare:
    """An id-less member: no GetObjID, no SetName, no _containing_set."""


def _is_stub(obj):
    return isinstance(obj, App._NamedStub)


def _named(obj):
    """A TGObject of the pool: its SetName is ObjectClass.SetName (checked
    at make), it has an id and a name. Not a _NamedStub, not a _Bare."""
    return not (_is_stub(obj) or isinstance(obj, _Bare))


def _real_containing(obj):
    """`_containing_set` as the doors wrote it. A _NamedStub answers any
    attribute, so only its own __dict__ counts."""
    if _is_stub(obj) or isinstance(obj, _Bare):
        return obj.__dict__.get("_containing_set", ABSENT)  # owned-guard: a stub's plain attribute
    return getattr(obj, "_containing_set", ABSENT)


def _class_for(tag):
    from engine.appc.properties import ShipProperty
    cls = object_types.resolve_class(tag)
    return ShipClass if cls is ShipProperty else cls


@pytest.fixture
def _own_sets():
    """g_kSetManager._sets emptied for the test and restored after."""
    sets = App.g_kSetManager._sets
    saved = dict(sets)
    sets.clear()
    try:
        yield sets
    finally:
        sets.clear()
        sets.update(saved)


class _Log(list):
    """The real side's effect log. `context(obj)` is what a handler of a
    broadcast about `obj` sees (set by _Diff)."""
    context = None


@pytest.fixture
def spies(monkeypatch):
    """The real side's effect log: every spied call, in order."""
    log = _Log()
    bump, mark, hum = (proximity_cache.bump, contact_refresh.mark_dirty,
                       hum_allocator.mark_dirty)
    kinds = {App.ET_ENTERED_SET: "entered", App.ET_EXITED_SET: "exited",
             App.ET_NAME_CHANGE: "name_change"}

    def containing(obj):
        return log.context(obj)[0]

    def spy_bump():
        log.append(("bump",))
        bump()

    def spy_mark(reason):
        log.append(("mark_dirty", reason))
        mark(reason)

    def spy_hum():
        log.append(("hum",))
        hum()

    def spy_event(event):
        t = event.GetEventType()
        dest = event.GetDestination()
        log.append(("event", kinds.get(t, t), event.GetSource(), dest,
                    event.GetCString(), log.context(dest)))

    monkeypatch.setattr(proximity_cache, "bump", spy_bump)
    monkeypatch.setattr(contact_refresh, "mark_dirty", spy_mark)
    monkeypatch.setattr(hum_allocator, "mark_dirty", spy_hum)
    monkeypatch.setattr(ship_lifecycle, "publish_added",
                        lambda ship: log.append(
                            ("published", ship, containing(ship))))
    monkeypatch.setattr(sensor_contacts, "on_exited_set",
                        lambda pSet, obj: log.append(
                            ("sensor_exited", pSet, obj, containing(obj))))
    monkeypatch.setattr(ObjectGroup, "broadcast_membership", classmethod(
        lambda cls, obj, *, entered: log.append(
            ("group", obj, entered, containing(obj)))))
    monkeypatch.setattr(objects_mod, "broadcast_object_deleted",
                        lambda obj: log.append(
                            ("deleted", obj, containing(obj))))
    # SetManager.DeleteSet's release (forget_deleted_with_sets) marks the
    # objects deleted and releases ids and AI (objects.py:1679-1746); it
    # touches no door state. Spied out, so the members keep their ids and
    # rows and the set can be used by the doors after it was dropped.
    monkeypatch.setattr(objects_mod, "forget_deleted_with_sets",
                        lambda sets, spare_in_transit: None)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", spy_event)
    return log


class _Diff:
    """One seed: the real sets, the oracle, the shared pool, the op stream."""

    MAKERS = ("ship", "ship", "ship", "rock", "planet", "sun", "nebula",
              "torpedo", "torpedo", "stub", "waypoint", "bare")
    OPS = ("add", "add", "add", "overwrite", "torp_flip", "readd", "remove",
           "delete", "remove_absent", "second_name", "second_name", "move",
           "handler", "handler", "hide", "reclassify", "pm_update",
           "delete_set", "new_set", "walk", "walk", "get", "dup_overwrite",
           "retarget", "delete_me")
    DOOR_OPS = {"add", "overwrite", "torp_flip", "readd", "remove", "delete",
                "remove_absent", "second_name", "move", "handler", "hide",
                "pm_update", "walk", "get", "dup_overwrite"}

    def __init__(self, seed, real_log, own_sets):
        self.rng = random.Random(seed)
        self.real_log = real_log
        real_log.context = self.real_context
        self.own_sets = own_sets
        self.object_kind = native_combat._kind("Object")   # captured once
        self.oracle = ShadowWorld(
            lambda o: isinstance(o, ShipClass),
            lambda o: isinstance(o, App.Nebula),
            lambda o: isinstance(o, Torpedo),
            lambda o: isinstance(o, Planet),
            lambda o: isinstance(o, Sun),
            lambda o: isinstance(o, RockClass),
            object_kind=self.object_kind,
            target_of=lambda o: o.GetTarget(),
            renames=lambda o: not isinstance(o, _Bare),
            posts_rename=_named)
        self.real = {}      # key -> SetClass
        self.key_of = {}    # id(SetClass) -> key
        self.deleted = set()
        self.hidden = set()
        self.pool = []
        self.label = {}     # id(obj) -> label
        self.n = 0
        self.pending = {"real": None, "oracle": None}
        self.reached = set()
        self.counts = dict.fromkeys(
            ("dup_walk", "idless_walk", "wrap", "minus_one", "torp_rebuild",
             "handler_readd", "handler_remove", "door_on_dropped_set",
             "reshown", "fire_probe_held", "leaving_walk", "targets_counted",
             "flagged_listed", "renamed", "rowless_row", "float_walk"), 0)
        self.stale = []     # (op, detail, set key): a Set row turned stale
        self.stale_states = 0
        self.quirk_candidates = 0   # overwrites of section 2.3's shape
        self.tags = [t for t in list(object_types.registered_tags())
                     + [App.CT_SHIP] if isinstance(_class_for(t), type)]
        # delete_me_pending counts every set the index tracks: the flagged
        # objects of sets still alive from before this test are a constant
        # base (collected first, so none dies mid-run).
        gc.collect()
        self.pending_base = set_index.delete_me_pending()
        # One row-less ship (M2), made before anything else: forget_row
        # re-registers every other object, so nothing else exists yet.
        rowless = ShipClass_Create(self.fresh("rowless"))
        forget_row(rowless)
        assert "_nslot" not in rowless.__dict__
        self.rowless = rowless
        self.adopt(rowless, "rowless")
        for _ in range(4):
            self.new_set()

    # ── the pool and the sets ────────────────────────────────────────────
    def fresh(self, stem):
        self.n += 1
        return "%s%d" % (stem, self.n)

    def new_set(self):
        key = "S%d" % len(self.real)
        s = SetClass()
        s.SetName(self.fresh("Set"))
        self.own_sets[s.GetName()] = s
        self.real[key] = s
        self.key_of[id(s)] = key
        self.oracle.new_set(key, s.GetName())
        s.subscribe(self._subscriber("real", key))
        self.oracle.subscribe(key, self._subscriber("oracle", key))
        return key

    def adopt(self, obj, what):
        if _named(obj):
            # The oracle's rename model is ObjectClass.SetName's.
            assert type(obj).SetName is ObjectClass.SetName, type(obj)
        self.label[id(obj)] = "o%d:%s" % (len(self.pool), what)
        self.pool.append(obj)
        self.oracle.track(obj, _real_containing(obj),
                          obj.GetName() if _named(obj) else None)
        return obj

    def make(self):
        rng = self.rng
        what = rng.choice(self.MAKERS)
        name = self.fresh(what)
        if what == "ship":
            obj = ShipClass_Create(name)
        elif what == "rock":
            obj = RockClass_Create(1.0, name=name)
        elif what == "planet":
            obj = Planet_Create(10.0, "")
        elif what == "sun":
            obj = Sun_Create(10.0, 10.0, 5.0)
        elif what == "nebula":
            obj = App.MetaNebula_Create(0.6, 0.35, 0.72, 145.0, 10.5,
                                        "i.tga", "e.tga")
        elif what == "torpedo":
            obj = Torpedo()
        elif what == "stub":
            obj = App._NamedStub(name)
        elif what == "waypoint":
            obj = Waypoint()
        else:
            obj = _Bare()
        # Record args a door reads off the object: a target and the
        # SetDeleteMe flag, set before the object first joins a set.
        if isinstance(obj, ShipClass) and self.pool and rng.random() < 0.5:
            obj.SetTarget(rng.choice(self.pool))
        if hasattr(type(obj), "SetDeleteMe") and rng.random() < 0.2:
            obj.SetDeleteMe(1)
        return self.adopt(obj, what)

    def pick_obj(self):
        if self.pool and self.rng.random() < 0.5:
            return self.rng.choice(self.pool)
        return self.make()

    def held(self):
        return [(k, i) for k, s in self.real.items() for i in list(s._objects)]

    def targets(self):
        """Every distinct current target of a pool ship, in pool order, and
        one object nobody targets (a count of 0)."""
        out = []
        for o in self.pool:
            if isinstance(o, ShipClass):
                t = o.GetTarget()
                if t is not None and not any(x is t for x in out):
                    out.append(t)
        spare = [o for o in self.pool if not any(x is o for x in out)]
        return out + spare[:1]

    # ── context a handler sees ───────────────────────────────────────────
    def real_context(self, obj):
        c = _real_containing(obj)
        rows = []
        for k, s in self.real.items():
            row = _h.combat_dump(s._nslot)
            rows.append((k, tuple(row["ships"]), tuple(row["nebulae"])))
        return (self.key_of[id(c)] if isinstance(c, SetClass) else c,
                tuple(rows))

    # ── removal handlers ─────────────────────────────────────────────────
    def _subscriber(self, side, key):
        def cb(event, obj, ident):
            if side == "real":
                s = self.real[key]
                walk = (s.GetFirstObject(),
                        s.GetNextObject(obj.GetObjID()) if _named(obj)
                        else None)
                probe = (ident in s._objects, ident in s._non_torpedo,
                         tuple(set_index.class_objects(s, Torpedo)),
                         tuple(set_index.ships_in(s)), s.GetObject(ident),
                         walk, self.real_context(obj))
                log = self.real_log
                if event == "removed" and _named(obj):
                    self.counts["leaving_walk"] += 1
            else:
                w = self.oracle
                sh = w.sets[key]
                walk = (w.first(key),
                        w.next(key, obj.GetObjID()) if _named(obj) else None)
                probe = (ident in sh.objects, ident in sh.non_torpedo,
                         tuple(w.class_list(key, w.is_torpedo)),
                         tuple(w.distinct_live(key, w.is_ship)),
                         w.get(key, ident), walk, w._context(obj))
                log = self.oracle.log
            log.append(("fire", key, event, obj, ident, probe))
            action = self.pending[side]
            if event != "removed" or action is None:
                return
            self.pending[side] = None
            what, k2, ident2 = action
            if what == "readd":
                self._door(side, "add", k2, ident2, obj)
            else:
                self._door(side, what, k2, ident2)
        return cb

    def _door(self, side, door, key, *args):
        if side == "real":
            s = self.real[key]
            fn = {"add": lambda i, o: s.AddObjectToSet(o, i),
                  "remove": s.RemoveObjectFromSet,
                  "delete": s.DeleteObjectFromSet}[door]
        else:
            fn = {"add": lambda i, o: self.oracle.add(key, i, o),
                  "remove": lambda i: self.oracle.remove(key, i),
                  "delete": lambda i: self.oracle.delete(key, i)}[door]
        return fn(*args)

    # ── one op ───────────────────────────────────────────────────────────
    def op(self):
        rng = self.rng
        held = self.held()
        name = rng.choice(self.OPS)
        if name in ("overwrite", "torp_flip", "readd", "remove", "delete",
                    "move", "handler", "second_name", "dup_overwrite") \
                and not held:
            name = "add"
        plan = self._plan(name, held)
        return (name, plan) + self.run(name, plan)

    def run(self, name, plan):
        before_stale = self._stale_keys()
        detail = self._stale_detail(name, plan)
        self.real_log.clear()
        self.oracle.log.clear()
        real_out = self._run("real", name, plan)
        oracle_out = self._run("oracle", name, plan)
        self.pending = {"real": None, "oracle": None}
        self.reached.add(name)
        return before_stale, detail, real_out, oracle_out

    def _plan(self, name, held):
        rng = self.rng
        keys = list(self.real)
        if name == "add":
            return ("add", rng.choice(keys), self.fresh("id"), self.make())
        if name == "second_name":
            # Half the time into its own set: one object, two entries.
            k, i = rng.choice(held)
            return ("add", k if rng.random() < 0.5 else rng.choice(keys),
                    self.fresh("alias"), self.real[k]._objects[i])
        if name == "dup_overwrite":
            # An entry of an object held twice by the set, overwritten.
            dups = [(k, i) for k, i in held
                    if sum(1 for o in self.real[k]._objects.values()
                           if o is self.real[k]._objects[i]) > 1]
            if dups:
                k, i = rng.choice(dups)
                return ("add", k, i, self.pick_obj())
            k, i = rng.choice(held)
            return ("add", rng.choice(keys), self.fresh("alias"),
                    self.real[k]._objects[i])
        if name == "overwrite":
            k, i = rng.choice(held)
            return ("add", k, i, self.pick_obj())
        if name == "torp_flip":
            k, i = rng.choice(held)
            if isinstance(self.real[k]._objects[i], Torpedo):
                cands = [o for o in self.pool if not isinstance(o, Torpedo)]
            else:
                cands = [o for o in self.pool if isinstance(o, Torpedo)]
            obj = rng.choice(cands) if cands else self.make()
            return ("add", k, i, obj)
        if name == "readd":
            k, i = rng.choice(held)
            return ("readd", k, i, self.real[k]._objects[i])
        if name in ("remove", "delete"):
            k, i = rng.choice(held)
            return (name, k, i)
        if name == "remove_absent":
            return (rng.choice(("remove", "delete")), rng.choice(keys),
                    rng.choice((None, 7, "nope")))
        if name == "move":
            k, i = rng.choice(held)
            to = rng.choice(keys)
            return ("move", k, i, to, rng.choice((i, self.fresh("moved"))),
                    self.real[k]._objects[i])
        if name == "handler":
            k, i = rng.choice(held)
            door = rng.choice(("remove", "delete"))
            if rng.random() < 0.5:
                action = ("readd", rng.choice(keys), i)
            else:
                k2, i2 = rng.choice(held)
                action = (rng.choice(("remove", "delete")), k2, i2)
            return ("handler", door, k, i, action)
        if name == "hide":
            return ("hide", rng.choice(keys))
        if name == "reclassify":
            cands = [o for o in self.pool if type(o) in (ShipClass, RockClass)]
            return ("reclassify", rng.choice(cands) if cands else None)
        if name == "pm_update":
            cands = [o for o in self.pool if _named(o)]
            return ("pm_update", rng.choice(keys),
                    rng.choice(cands) if cands else None)
        if name == "delete_set":
            live = [k for k in keys if k not in self.deleted]
            return ("delete_set", rng.choice(live) if live else None)
        if name == "new_set":
            return ("new_set",)
        if name == "retarget":
            ships = [o for o in self.pool if isinstance(o, ShipClass)]
            target = (rng.choice(self.pool) if rng.random() < 0.8 else None)
            return ("retarget", rng.choice(ships), target)
        if name == "delete_me":
            cands = [o for o in self.pool if hasattr(type(o), "SetDeleteMe")]
            return ("delete_me", rng.choice(cands), rng.choice((0, 1)))
        if name == "walk":
            # Half the time a set holding an object twice, when there is one.
            dups = [k for k, s in self.real.items()
                    if len({id(o) for o in s._objects.values()})
                    < len(s._objects)]
            return ("walk", rng.choice(dups) if dups and rng.random() < 0.5
                    else rng.choice(keys))
        return ("get", rng.choice(keys),
                rng.choice([i for _k, i in held] + ["nope"]))

    def _run(self, side, name, plan):
        what = plan[0]
        w = self.oracle
        if what in ("add", "remove", "delete"):
            if what == "add":
                return self._door(side, "add", plan[1], plan[2], plan[3])
            return self._door(side, what, plan[1], plan[2])
        if what == "readd":
            _, k, i, obj = plan
            self._door(side, "remove", k, i)
            return self._door(side, "add", k, i, obj)
        if what == "move":
            _, k, i, to, i2, obj = plan
            self._door(side, "remove", k, i)
            return self._door(side, "add", to, i2, obj)
        if what == "handler":
            _, door, k, i, action = plan
            self.pending[side] = action
            return self._door(side, door, k, i)
        if what == "hide":
            if side == "real":
                set_index.hide_contacts(self.real[plan[1]])
            else:
                w.hide(plan[1])
            return None
        if what == "reclassify":
            obj = plan[1]
            if side == "real" and obj is not None:
                obj.__class__ = (RockClass if type(obj) is ShipClass
                                 else ShipClass)
                native_combat.reclassify(obj)
            return None   # the oracle's class tests are live
        if what == "retarget":
            _, ship, target = plan
            if side == "real":
                ship.SetTarget(target)
            else:
                w.retarget(ship)
            return None
        if what == "delete_me":
            _, obj, flag = plan
            if side == "real":
                obj.SetDeleteMe(flag)
            else:
                w.flag_delete_me(obj)
            return None
        if what == "pm_update":
            _, k, obj = plan
            if obj is None:
                return None
            if side == "real":
                self.real[k].GetProximityManager().UpdateObject(obj)
            else:
                w.pm_update(k, obj)
            return None
        if what == "delete_set":
            k = plan[1]
            if side == "real" and k is not None:
                App.g_kSetManager.DeleteSet(self.real[k].GetName())
                self.deleted.add(k)
            return None
        if what == "new_set":
            if side == "real":
                self.new_set()
            return None
        if what == "walk":
            return self._walk(side, plan[1])
        return (w.get(plan[1], plan[2]) if side == "oracle"
                else self.real[plan[1]].GetObject(plan[2]))

    def _walk(self, side, key):
        """GetFirstObject, GetNextObject on every member's id (a duplicate
        among them), -1, an absent id, and the SDK's walk-until-wrap; and
        the arguments that are not an exact int (Stage 7d Task 4: they take
        the Python body): bool, a float equal to a member's id, a fractional
        float, and ints past int64."""
        if side == "real":
            s = self.real[key]
            first, nxt = s.GetFirstObject, s.GetNextObject
        else:
            first = lambda: self.oracle.first(key)        # noqa: E731
            nxt = lambda i: self.oracle.next(key, i)      # noqa: E731
        out = [("first", first())]
        members = list(self.real[key]._objects.values())
        ids = [o.GetObjID() for o in members if _named(o)]
        shapes = [True, False, 2 ** 70, -(2 ** 70)]
        if ids:
            shapes += [float(ids[0]), ids[0] + 0.5]
        for obj_id in ids + [-1, 10 ** 9] + shapes:
            out.append((obj_id, nxt(obj_id)))
        obj, steps = first(), 0
        while obj is not None and steps <= len(members) + 1:
            if not _named(obj):
                break
            obj = nxt(obj.GetObjID())
            out.append(("walk", obj))
            steps += 1
        if side == "real":
            self._count_walk(key, members)
        return out

    def _count_walk(self, key, members):
        c = self.counts
        c["minus_one"] += 1
        if any(isinstance(o, _Bare) for o in members):
            c["idless_walk"] += 1
        if any(sum(1 for m in members if m is o) > 1 for o in members
               if not isinstance(o, _Bare)):
            c["dup_walk"] += 1
        if len(members) > 1:
            c["wrap"] += 1
        if self.oracle.sets[key].leaving:   # hidden entries (hide)
            c["leaving_walk"] += 1
        if any(_named(o) for o in members):  # a float equal to a member's id
            c["float_walk"] += 1

    # ── the comparison ───────────────────────────────────────────────────
    def lab(self, x):
        if isinstance(x, ShadowSet):
            return x.key
        if isinstance(x, SetClass):
            return self.key_of[id(x)]
        if isinstance(x, list):
            return [self.lab(v) for v in x]
        if isinstance(x, tuple):
            return tuple(self.lab(v) for v in x)
        if isinstance(x, dict):
            return {k: self.lab(v) for k, v in x.items()}
        # The pool keeps every object alive, so an id names one object.
        return self.label.get(id(x), x)

    def real_state(self, targets):
        sets = {}
        for key, s in self.real.items():
            pm = s.__dict__.get("_proximity_manager")
            row = _h.combat_dump(s._nslot)
            sets[key] = {
                "objects": list(s._objects.items()),
                "non_torpedo": list(s._non_torpedo.items()),
                "ships": list(set_index.ships_in(s)),
                "nebulae": list(set_index.nebulae_in(s)),
                "torpedoes": set_index.class_objects(s, Torpedo),
                "planets": set_index.class_objects(s, Planet),
                "suns": set_index.class_objects(s, Sun),
                "rocks": set_index.class_objects(s, RockClass),
                "handles": set_index.handles(s),
                "row_ships": list(row["ships"]),
                "row_nebulae": list(row["nebulae"]),
                "pm": None if pm is None else list(pm._objects),
                "targeted_by": [set_index.targeted_by_count(s, t)
                                for t in targets],
                "targeting": [set_index.targeting(s, t) for t in targets],
                "flagged": set_index.flagged_identifiers(s),
            }
        per_obj = []
        for o in self.pool:
            c = _real_containing(o)
            per_obj.append((
                self.key_of[id(c)] if isinstance(c, SetClass) else c,
                [self.key_of[id(x)] for x in set_index.held_sets(o)],
                [self.key_of[id(x)] for x in set_index.sets_holding(o)],
                _h.set_index_obj_id(o),
                o.GetName() if _named(o) else None))
        return {"sets": sets, "objects": per_obj,
                "delete_me_pending":
                    set_index.delete_me_pending() - self.pending_base}

    def compare(self, where, real_out, oracle_out, compare_log):
        assert self.lab(real_out) == self.lab(oracle_out), where
        if compare_log:
            assert self.lab(list(self.real_log)) == self.lab(
                self.oracle.log), where
        targets = self.targets()
        want = self.lab(self.oracle.state(self.pool, targets))
        got = self.lab(self.real_state(targets))
        for key in want["sets"]:
            for field in want["sets"][key]:
                assert got["sets"][key][field] == want["sets"][key][field], (
                    where, key, field)
        for i, (g, w) in enumerate(zip(got["objects"], want["objects"])):
            assert g == w, (where, self.label[id(self.pool[i])])
        assert got["delete_me_pending"] == want["delete_me_pending"], where
        for key, s in self.real.items():
            for tag in self.tags:
                cls = _class_for(tag)
                assert self.lab(s.GetClassObjectList(tag)) == self.lab(
                    self.oracle.class_list(
                        key, lambda o, c=cls: isinstance(o, c))), (
                    where, key, tag)
        c = self.counts
        if any(n for st in got["sets"].values() for n in st["targeted_by"]):
            c["targets_counted"] += 1
        if any(st["flagged"] for st in got["sets"].values()):
            c["flagged_listed"] += 1
        if any(e[0] == "event" and e[1] == "name_change"
               for e in self.real_log):
            c["renamed"] += 1
        if any(-2 in st["row_ships"] for st in got["sets"].values()):
            c["rowless_row"] += 1

    # ── observations (counted, never asserted against the engine) ───────
    def row_entry(self, obj):
        return frozen_row_entry(obj, self.object_kind)

    def _stale_keys(self):
        out = set()
        for key, s in self.real.items():
            row = _h.combat_dump(s._nslot)
            fresh_ships = [self.row_entry(o) for o in set_index.ships_in(s)]
            fresh_neb = [self.row_entry(o) for o in set_index.nebulae_in(s)]
            if (list(row["ships"]) != fresh_ships
                    or list(row["nebulae"]) != fresh_neb):
                out.add(key)
        return out

    def _stale_detail(self, name, plan):
        """For an overwrite: is it spec section 2.3's case (a contact's
        entry overwritten while the contact stays visible elsewhere)?"""
        if plan[0] != "add":
            return name
        _, k, i, obj = plan
        s = self.real[k]
        prev = s._objects.get(i)
        if prev is None or prev is obj or not isinstance(
                prev, (ShipClass, App.Nebula)):
            return name
        others = [j for j, o in s._objects.items() if o is prev and j != i]
        return "2.3" if others else name

    def observe(self, name, plan, before_stale, detail):
        c = self.counts
        after = self._stale_keys()
        if detail == "2.3":
            self.quirk_candidates += 1
        self.stale_states += len(after)
        for key in after - before_stale:
            self.stale.append((name, detail, key))
        if plan[0] == "handler":
            action = plan[4]
            c["handler_readd" if action[0] == "readd"
              else "handler_remove"] += 1
        key = plan[2] if plan[0] == "handler" else (
            plan[1] if len(plan) > 1 and isinstance(plan[1], str) else None)
        # A door on a set SetManager.DeleteSet dropped from `_sets` (its
        # release spied out: see `spies`): the doors keep working on it.
        if key in self.deleted and name in self.DOOR_OPS:
            c["door_on_dropped_set"] += 1
        if name == "hide":
            self.hidden.add(key)
        elif plan[0] == "add" and key in self.hidden:
            self.hidden.discard(key)
            c["reshown"] += 1
        if any(e[0] == "fire" and e[2] == "removed" and e[5][0]
               for e in self.real_log):
            c["fire_probe_held"] += 1
        if name == "torp_flip":
            _, k, i, obj = plan
            items = list(self.real[k]._objects)
            if not isinstance(obj, Torpedo) and items[-1] != i:
                c["torp_rebuild"] += 1


def _run_seed(seed, real_log, own_sets):
    d = _Diff(seed, real_log, own_sets)
    d.compare((seed, "start"), None, None, True)
    for step in range(OPS_PER_SEED):
        name, plan, before_stale, detail, real_out, oracle_out = d.op()
        where = (seed, step, name, d.lab(plan))
        d.compare(where, real_out, oracle_out, name in _Diff.DOOR_OPS)
        d.observe(name, plan, before_stale, detail)
    return d


@pytest.mark.parametrize("seed", SEEDS)
def test_doors_match_the_frozen_oracle(seed, spies, _own_sets):
    d = _run_seed(seed, spies, _own_sets)
    assert d.reached == set(_Diff.OPS), set(_Diff.OPS) - d.reached


def test_the_seeds_reach_every_case(spies, _own_sets):
    """Over all seeds, each at least once: a walk over a set holding an
    object twice, an id-less member, -1, a wrap, a walk over LEAVING
    entries (in a removal handler, or a hidden set), the torpedo ->
    non-torpedo rebuild of a slot that is not last, both handler kinds, a
    handler that read its entry still in `_objects`, a door on a set the
    SetManager dropped, a hidden set shown again, a non-zero target count, a
    flagged identifier, a rename notice, a -2 Set-row entry, a walk with a
    float equal to a member's id."""
    total = {}
    stale = []
    stale_states = 0
    candidates = 0
    reached = set()
    for seed in SEEDS:
        spies.clear()
        _own_sets.clear()
        d = _run_seed(seed, spies, _own_sets)
        reached |= d.reached
        stale += d.stale
        stale_states += d.stale_states
        candidates += d.quirk_candidates
        for k, v in d.counts.items():
            total[k] = total.get(k, 0) + v
    assert reached == set(_Diff.OPS)
    for k, v in total.items():
        assert v > 0, (k, total)
    # Reported, never asserted (spec section 2.3: a pre-existing quirk the
    # oracle reproduces): how often a Set row went stale, and by what.
    by_kind = {}
    for name, detail, _key in stale:
        by_kind[detail] = by_kind.get(detail, 0) + 1
    print("\nsection 2.3 overwrites: %d; stale Set rows: %d transitions %r, "
          "%d (set, op) states" % (candidates, len(stale),
                                   sorted(by_kind.items()), stale_states))
    print("counts: %r" % (sorted(total.items()),))


# ── The section 2.3 family, directed (pre-existing, inferred; kept by 7d,
#    a follow-up). In each, the contact view changes ORDER while every
#    object in it stays visible, so no push happens and the Set row keeps
#    the old order until the next push. The oracle reproduces each exactly;
#    a door that pushes on any contact-view change fails these. ──────────

def _directed(spies, own_sets, objs, steps):
    """Adopt `objs` (name -> object) into a fresh _Diff, run `steps` on
    both sides in set S0, comparing after each; return (diff, set)."""
    d = _Diff(0, spies, own_sets)
    for what, obj in objs:
        d.adopt(obj, what)
    for plan in steps:
        name = plan[0]
        before, detail, real_out, oracle_out = d.run(name, plan)
        d.compare(("directed", d.lab(plan)), real_out, oracle_out, True)
    return d, d.real["S0"]


def _assert_row_kept(d, s, old_order, view):
    assert set_index.ships_in(s) == tuple(view)
    row = list(_h.combat_dump(s._nslot)["ships"])
    assert row == [d.row_entry(o) for o in old_order]
    assert row != [d.row_entry(o) for o in view]
    assert d._stale_keys() == {"S0"}


def test_stale_order_first_entry_overwritten_by_a_non_contact(
        spies, _own_sets):
    """A has two entries, B between them; A's FIRST entry is overwritten by
    a non-contact. A stays visible: no push."""
    a, b, way = ShipClass_Create("A"), ShipClass_Create("B"), Waypoint()
    d, s = _directed(spies, _own_sets,
                     (("ship", a), ("ship", b), ("waypoint", way)),
                     [("add", "S0", "a1", a), ("add", "S0", "b", b),
                      ("add", "S0", "a2", a), ("add", "S0", "a1", way)])
    _assert_row_kept(d, s, (a, b), (b, a))


def test_stale_order_first_entry_removed(spies, _own_sets):
    """A has two entries, B between them; A's FIRST entry is removed. A
    stays visible through the later one: on_leaving and on_removed push
    nothing."""
    a, b = ShipClass_Create("A"), ShipClass_Create("B")
    d, s = _directed(spies, _own_sets, (("ship", a), ("ship", b)),
                     [("add", "S0", "a1", a), ("add", "S0", "b", b),
                      ("add", "S0", "a2", a), ("remove", "S0", "a1")])
    _assert_row_kept(d, s, (a, b), (b, a))


def test_stale_order_first_entry_removed_by_a_handler(spies, _own_sets):
    """The same removal, run from a removal handler of another entry."""
    a, b, way = ShipClass_Create("A"), ShipClass_Create("B"), Waypoint()
    d, s = _directed(spies, _own_sets,
                     (("ship", a), ("ship", b), ("waypoint", way)),
                     [("add", "S0", "a1", a), ("add", "S0", "b", b),
                      ("add", "S0", "a2", a), ("add", "S0", "w", way),
                      ("handler", "remove", "S0", "w",
                       ("remove", "S0", "a1"))])
    _assert_row_kept(d, s, (a, b), (b, a))


def test_stale_order_visible_contact_added_under_an_earlier_slot(
        spies, _own_sets):
    """B and A are visible (row [B, A]); A is added under an EARLIER
    identifier that held a non-contact. `seen_new` is true and the previous
    object is no contact: no push, though ships_in is now (A, B)."""
    a, b, way = ShipClass_Create("A"), ShipClass_Create("B"), Waypoint()
    d, s = _directed(spies, _own_sets,
                     (("ship", a), ("ship", b), ("waypoint", way)),
                     [("add", "S0", "x", way), ("add", "S0", "b", b),
                      ("add", "S0", "a", a), ("add", "S0", "x", a)])
    _assert_row_kept(d, s, (b, a), (a, b))
