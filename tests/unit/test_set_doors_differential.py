"""The set membership doors against RECORDED VECTORS (native App layer
Stage 7d; spec docs/superpowers/specs/2026-11-18-native-app-stage7d-set-
membership-design.md sections 6.1-6.2, the oracle policy: freeze, record,
retire).

The vectors (tests/fixtures/set_doors_vectors.json.gz) were recorded in
Task 6 from the frozen door oracle (the retired tests/helpers/
set_doors_oracle.py: verbatim pure-Python copies of the three doors,
`_index_member`, GetObject / GetFirstObject / GetNextObject and the
facade's push decisions as they stood on the 7e tip, run over shadow sets)
while the native doors agreed with it after every op of every stream. This
test replays the same seeded op streams on real SetClasses and compares
with them. Objects appear by LABEL (pool position and maker), never by id
or handle value: ids and handles differ run to run.

The op streams (one per seed, 200 ops, one shared object pool):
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
    id-less member, a LEAVING entry, wrap, arguments that are not an exact
    int).
The pool holds one row-less ship (forget_row), so the Set row's -2 entry
is exercised.

After every op the replay must equal the vectors:
  - the op's plan (the stream itself: a drift of the generator is caught
    before it can pass for a door change) and its return value;
  - `_objects` and `_non_torpedo` items, in order;
  - every object's `_containing_set` and name;
  - the class list of every CT tag, the contact views (ships_in /
    nebulae_in), the torpedo / planet / sun / rock lists, the index
    handles, held_sets, sets_holding and recorded own ids;
  - per set, the target counts and targeting lists of every current
    target, and the flagged (SetDeleteMe) identifiers; delete_me_pending;
  - the Set row's `ships` / `nebulae` ids;
  - for a door op, the ordered effect log. The real side is spied:
    subscriber `_fire` (with its probe), every `AddEvent` (type, source,
    destination, string, and the destination's containing set and every
    Set row AT POST TIME), `sensor_contacts.on_exited_set`, ObjectGroup
    membership, `broadcast_object_deleted`, `publish_added` (each with the
    object's containing set at the call), `proximity_cache.bump`,
    `contact_refresh.mark_dirty`, `hum_allocator.mark_dirty`.

The four section 2.3 directed cases are vectors too (`directed/<name>`),
and each also asserts its stale-row shape directly.

A change to the doors' behaviour fails here. If it is MEANT, the vectors
are re-recorded in the same commit, and the commit says why (there is no
oracle left to re-record from: the new vectors are the new contract).

RE-RECORDING (only for an intended, reviewed door change; the diff of the
fixture is the review): run this file with DAUNTLESS_RECORD_VECTORS=1 (or a
path, to write there instead of over the fixture). The LIVE doors are then
recorded, not compared, and the fixture is written once every seed and
directed case has run. Run the whole file, then review the fixture's
diff (`git diff --stat`, then decode it) before committing. The recording
is deterministic: today it writes the committed bytes
(`test_the_writer_reproduces_the_committed_bytes` pins the encoding).

Non-launch: no mission boots, the sets are built headlessly.
"""
import gc
import gzip
import json
import os
import random
from pathlib import Path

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

SEEDS = range(8)
OPS_PER_SEED = 200
ABSENT = "<absent>"
VECTORS = (Path(__file__).resolve().parents[1] / "fixtures"
           / "set_doors_vectors.json.gz")
#: native_combat._KIND_SHIFT: a handle's kind is its top bits.
KIND_SHIFT = 60
#: native_combat.REF_UNREPRESENTABLE.
REF_UNREPRESENTABLE = -2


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


def _row_entry(obj, object_kind):
    """The Set row's entry for `obj` (native_combat._list_entry's rule, as
    the retired oracle froze it): its Object handle, or -2 for an object
    the mirror cannot name. Used only to OBSERVE stale rows."""
    d = getattr(obj, "__dict__", None)
    t = None if d is None else d.get("_nslot")
    if t is None or (t >> KIND_SHIFT) != object_kind:
        return REF_UNREPRESENTABLE
    return t


_LOADED = {}
#: Record mode (see the docstring): the value is a path, or "1" for the
#: fixture itself.
_RECORD_ENV = "DAUNTLESS_RECORD_VECTORS"
_RECORDED = {}


def _record_target():
    v = os.environ.get(_RECORD_ENV)
    if not v:
        return None
    return VECTORS if v == "1" else Path(v)


def encode_vectors(cases) -> bytes:
    """The fixture's bytes: compact sorted JSON, gzip level 9, mtime 0 and
    no file name and the OS byte pinned to 0xff ("unknown", which zlib's
    gzip writes; this platform's gzip module writes its own), so the same
    vectors always give the same file."""
    text = json.dumps(cases, sort_keys=True, separators=(",", ":"))
    blob = bytearray(gzip.compress(text.encode("utf-8"), compresslevel=9,
                                   mtime=0))
    blob[9] = 0xFF
    return bytes(blob)


def _vectors() -> dict:
    """The recorded vectors: {case: [step, ...]}; each step is
    {"op", "plan", "out", "log", "delta"} (`log` None for an op that is no
    door; `delta` the state paths whose value changed since the last
    step)."""
    if not _LOADED:
        with gzip.open(VECTORS, "rt", encoding="utf-8") as fh:
            _LOADED.update(json.load(fh))
    return _LOADED


def _json(v):
    """`v` as the vectors hold it (JSON: tuples are lists)."""
    return json.loads(json.dumps(v))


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


# ── Labels: what the vectors hold instead of objects, ids and handles ──────

def _labelled(d, x):
    """`x` with every pool object as its label and every set as its key."""
    if isinstance(x, SetClass):
        return d.key_of[id(x)]
    if isinstance(x, list):
        return [_labelled(d, v) for v in x]
    if isinstance(x, tuple):
        return tuple(_labelled(d, v) for v in x)
    if isinstance(x, dict):
        return {k: _labelled(d, v) for k, v in x.items()}
    # The pool keeps every object alive, so an id names one object.
    return d.label.get(id(x), x)


def _handle_labels(d):
    """Each pool object's mirror handle -> its label."""
    out = {}
    for o in d.pool:
        h = getattr(o, "__dict__", {}).get("_nslot")
        if type(h) is int:
            out[h] = d.label[id(o)]
    return out


def _id_labels(d):
    """Each named pool object's GetObjID() -> its label."""
    return {o.GetObjID(): d.label[id(o)] for o in d.pool if _named(o)}


def _norm_handle(v, handles):
    if not isinstance(v, int) or v < 0:
        return v
    return ["handle", handles.get(v, "<not a pool object's>")]


def _norm_id(v, ids):
    if v == -1:
        return v
    return ["id", ids.get(v, "<not a pool object's>")]


def _norm_arg(a, ids):
    """A GetNextObject argument: a member's id (or a float built from one)
    as its label; anything else as a tagged literal."""
    if type(a) is bool:
        return ["bool", a]
    if type(a) is float:
        if a.is_integer() and int(a) in ids:
            return ["float", ids[int(a)]]
        if (a - 0.5).is_integer() and int(a - 0.5) in ids:
            return ["half", ids[int(a - 0.5)]]
        return ["float", repr(a)]
    if type(a) is int:
        return ["id", ids[a]] if a in ids else ["int", str(a)]
    return a


def _norm_context(c, handles):
    containing, rows = c
    return (containing, tuple((k, [_norm_handle(e, handles) for e in ships],
                               [_norm_handle(e, handles) for e in nebulae])
                              for k, ships, nebulae in rows))


def _norm_log(log, handles):
    out = []
    for e in log:
        if e[0] == "event":
            e = e[:5] + (_norm_context(e[5], handles),)
        elif e[0] == "fire":
            probe = e[5]
            e = e[:5] + (probe[:6] + (_norm_context(probe[6], handles),),)
        out.append(e)
    return out


def snapshot(d, plan, out, log, state):
    """One step as the vectors hold it, from labelled-or-raw values: the
    plan, the return value, the log (None: not compared) and the state
    (flattened to {path: value})."""
    handles, ids = _handle_labels(d), _id_labels(d)
    out = _labelled(d, out)
    if plan is not None and plan[0] == "walk":
        out = [(_norm_arg(k, ids) if k not in ("first", "walk") else k, v)
               for k, v in out]
    flat = {"pending": state["delete_me_pending"],
            "targets": _labelled(d, state["targets"])}
    for key, st in _labelled(d, state["sets"]).items():
        for field, v in st.items():
            if field in ("handles", "row_ships", "row_nebulae"):
                v = [_norm_handle(e, handles) for e in v]
            flat["s/%s/%s" % (key, field)] = v
    for i, (c, held, holding, own_id, name) in enumerate(
            _labelled(d, state["objects"])):
        flat["o/%d" % i] = (c, held, holding, _norm_id(own_id, ids), name)
    for key, tags in _labelled(d, state["classes"]).items():
        for tag, v in tags.items():
            flat["c/%s/%s" % (key, tag)] = v
    return _json({
        "plan": _labelled(d, plan),
        "out": out,
        "log": None if log is None else _norm_log(_labelled(d, log),
                                                  handles),
        "state": flat,
    })


class _Diff:
    """One stream: the real sets, the shared pool, the op stream."""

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

    def __init__(self, seed, real_log, own_sets, case):
        self.rng = random.Random(seed)
        self.real_log = real_log
        real_log.context = self.real_context
        self.own_sets = own_sets
        self.recording = _record_target() is not None
        if self.recording:
            self.steps = []
            self.recorded = _RECORDED[case] = []
        else:
            self.steps = _vectors()[case]
        self.step_no = 0
        self.expected = {}
        self.object_kind = native_combat._kind("Object")   # captured once
        self.real = {}      # key -> SetClass
        self.key_of = {}    # id(SetClass) -> key
        self.deleted = set()
        self.hidden = set()
        self.pool = []
        self.label = {}     # id(obj) -> label
        self.n = 0
        self.pending = None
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
        # One row-less ship, made before anything else: forget_row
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
        s.subscribe(self._subscriber(key))
        return key

    def adopt(self, obj, what):
        if _named(obj):
            # The rename notice the vectors hold is ObjectClass.SetName's.
            assert type(obj).SetName is ObjectClass.SetName, type(obj)
        self.label[id(obj)] = "o%d:%s" % (len(self.pool), what)
        self.pool.append(obj)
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
    def _subscriber(self, key):
        def cb(event, obj, ident):
            s = self.real[key]
            walk = (s.GetFirstObject(),
                    s.GetNextObject(obj.GetObjID()) if _named(obj) else None)
            probe = (ident in s._objects, ident in s._non_torpedo,
                     tuple(set_index.class_objects(s, Torpedo)),
                     tuple(set_index.ships_in(s)), s.GetObject(ident),
                     walk, self.real_context(obj))
            if event == "removed" and _named(obj):
                self.counts["leaving_walk"] += 1
            self.real_log.append(("fire", key, event, obj, ident, probe))
            action = self.pending
            if event != "removed" or action is None:
                return
            self.pending = None
            what, k2, ident2 = action
            if what == "readd":
                self._door("add", k2, ident2, obj)
            else:
                self._door(what, k2, ident2)
        return cb

    def _door(self, door, key, *args):
        s = self.real[key]
        fn = {"add": lambda i, o: s.AddObjectToSet(o, i),
              "remove": s.RemoveObjectFromSet,
              "delete": s.DeleteObjectFromSet}[door]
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
        out = self._run(name, plan)
        self.pending = None
        self.reached.add(name)
        return before_stale, detail, out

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

    def _run(self, name, plan):
        what = plan[0]
        if what in ("add", "remove", "delete"):
            if what == "add":
                return self._door("add", plan[1], plan[2], plan[3])
            return self._door(what, plan[1], plan[2])
        if what == "readd":
            _, k, i, obj = plan
            self._door("remove", k, i)
            return self._door("add", k, i, obj)
        if what == "move":
            _, k, i, to, i2, obj = plan
            self._door("remove", k, i)
            return self._door("add", to, i2, obj)
        if what == "handler":
            _, door, k, i, action = plan
            self.pending = action
            return self._door(door, k, i)
        if what == "hide":
            set_index.hide_contacts(self.real[plan[1]])
            return None
        if what == "reclassify":
            obj = plan[1]
            if obj is not None:
                obj.__class__ = (RockClass if type(obj) is ShipClass
                                 else ShipClass)
                native_combat.reclassify(obj)
            return None
        if what == "retarget":
            _, ship, target = plan
            ship.SetTarget(target)
            return None
        if what == "delete_me":
            _, obj, flag = plan
            obj.SetDeleteMe(flag)
            return None
        if what == "pm_update":
            _, k, obj = plan
            if obj is not None:
                self.real[k].GetProximityManager().UpdateObject(obj)
            return None
        if what == "delete_set":
            k = plan[1]
            if k is not None:
                App.g_kSetManager.DeleteSet(self.real[k].GetName())
                self.deleted.add(k)
            return None
        if what == "new_set":
            self.new_set()
            return None
        if what == "walk":
            return self._walk(plan[1])
        return self.real[plan[1]].GetObject(plan[2])

    def _walk(self, key):
        """GetFirstObject, GetNextObject on every member's id (a duplicate
        among them), -1, an absent id, and the SDK's walk-until-wrap; and
        the arguments that are not an exact int (Stage 7d Task 4: they take
        the Python body): bool, a float equal to a member's id, a fractional
        float, and ints past int64."""
        s = self.real[key]
        first, nxt = s.GetFirstObject, s.GetNextObject
        out = [("first", first())]
        members = list(s._objects.values())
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
        self._count_walk(s, members)
        return out

    def _count_walk(self, s, members):
        c = self.counts
        c["minus_one"] += 1
        if any(isinstance(o, _Bare) for o in members):
            c["idless_walk"] += 1
        if any(sum(1 for m in members if m is o) > 1 for o in members
               if not isinstance(o, _Bare)):
            c["dup_walk"] += 1
        if len(members) > 1:
            c["wrap"] += 1
        # A member every entry of which is LEAVING (a hidden set): the set
        # is held but does not show it.
        if any(not any(x is s for x in set_index.sets_holding(o))
               for o in members):
            c["leaving_walk"] += 1
        if any(_named(o) for o in members):  # a float equal to a member's id
            c["float_walk"] += 1

    # ── the comparison ───────────────────────────────────────────────────
    def state(self):
        targets = self.targets()
        sets = {}
        classes = {}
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
            classes[key] = {str(tag): s.GetClassObjectList(tag)
                            for tag in self.tags}
        per_obj = []
        for o in self.pool:
            c = _real_containing(o)
            per_obj.append((
                c, list(set_index.held_sets(o)),
                list(set_index.sets_holding(o)),
                _h.set_index_obj_id(o),
                o.GetName() if _named(o) else None))
        return {"sets": sets, "objects": per_obj, "classes": classes,
                "targets": targets,
                "delete_me_pending":
                    set_index.delete_me_pending() - self.pending_base}

    def compare(self, where, name, plan, out):
        """The step against the next recorded one (in record mode: the
        step is recorded, not compared)."""
        got = snapshot(self, plan, out,
                       list(self.real_log) if name in self.DOOR_OPS
                       or name == "start" else None,
                       self.state())
        if self.recording:
            st = got["state"]
            assert set(self.expected) <= set(st), (where, "a state path went")
            delta = {p: v for p, v in st.items()
                     if p not in self.expected or self.expected[p] != v}
            self.expected.update(delta)
            self.recorded.append({"op": name, "plan": got["plan"],
                                  "out": got["out"], "log": got["log"],
                                  "delta": delta})
            self.step_no += 1
            self._count(got["state"])
            return
        assert self.step_no < len(self.steps), (where, "past the vectors")
        want = self.steps[self.step_no]
        self.step_no += 1
        assert got["plan"] == want["plan"], (where, "the op stream drifted")
        assert want["op"] == name, where
        assert got["out"] == want["out"], (where, "return value")
        assert got["log"] == want["log"], (where, "effect log")
        self.expected.update(want["delta"])
        assert sorted(got["state"]) == sorted(self.expected), (
            where, "state paths")
        bad = [p for p in sorted(self.expected)
               if got["state"][p] != self.expected[p]]
        assert not bad, (where, bad[:5], [(got["state"][p], self.expected[p])
                                          for p in bad[:2]])
        self._count(got["state"])

    def _count(self, st):
        c = self.counts
        if any(n for p, v in st.items() if p.endswith("/targeted_by")
               for n in v):
            c["targets_counted"] += 1
        if any(v for p, v in st.items() if p.endswith("/flagged")):
            c["flagged_listed"] += 1
        if any(e[0] == "event" and e[1] == "name_change"
               for e in self.real_log):
            c["renamed"] += 1
        if any(-2 in v for p, v in st.items() if p.endswith("/row_ships")):
            c["rowless_row"] += 1

    def finish(self, where):
        if self.recording:
            return
        assert self.step_no == len(self.steps), (where, "vectors left over")

    # ── observations (counted, never asserted against the engine) ───────
    def row_entry(self, obj):
        return _row_entry(obj, self.object_kind)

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
    d = _Diff(seed, real_log, own_sets, "seed/%d" % seed)
    d.compare((seed, "start"), "start", None, None)
    for step in range(OPS_PER_SEED):
        name, plan, before_stale, detail, out = d.op()
        d.compare((seed, step, name), name, plan, out)
        d.observe(name, plan, before_stale, detail)
    d.finish(seed)
    return d


@pytest.mark.parametrize("seed", SEEDS)
def test_doors_match_the_recorded_vectors(seed, spies, _own_sets):
    d = _run_seed(seed, spies, _own_sets)
    assert d.reached == set(_Diff.OPS), set(_Diff.OPS) - d.reached


@pytest.fixture(scope="module", autouse=True)
def _write_recording():
    """Record mode: once every case has run, write the vectors."""
    yield
    target = _record_target()
    if target is None:
        return
    want = {"seed/%d" % s for s in SEEDS} | {
        "directed/" + n for n in DIRECTED}
    if set(_RECORDED) == want:
        target.write_bytes(encode_vectors(_RECORDED))


def test_the_writer_reproduces_the_committed_bytes():
    """The recorder's encoding is the fixture's: decoding the committed
    vectors and encoding them again gives the same bytes, so a re-record
    changes the file only where a door changed."""
    assert encode_vectors(_vectors()) == VECTORS.read_bytes()


def test_every_vector_is_replayed():
    """The vectors hold exactly the cases this file replays."""
    want = {"seed/%d" % s for s in SEEDS} | {
        "directed/" + n for n in DIRECTED}
    assert set(_vectors()) == want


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
    # vectors hold): how often a Set row went stale, and by what.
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
#    the old order until the next push. The vectors hold each exactly; a
#    door that pushes on any contact-view change fails these. ──────────

def _case_first_entry_overwritten_by_a_non_contact():
    """A has two entries, B between them; A's FIRST entry is overwritten by
    a non-contact. A stays visible: no push."""
    a, b, way = ShipClass_Create("A"), ShipClass_Create("B"), Waypoint()
    return ((("ship", a), ("ship", b), ("waypoint", way)),
            [("add", "S0", "a1", a), ("add", "S0", "b", b),
             ("add", "S0", "a2", a), ("add", "S0", "a1", way)],
            (a, b), (b, a))


def _case_first_entry_removed():
    """A has two entries, B between them; A's FIRST entry is removed. A
    stays visible through the later one: the leaving and pop doors write
    no row."""
    a, b = ShipClass_Create("A"), ShipClass_Create("B")
    return ((("ship", a), ("ship", b)),
            [("add", "S0", "a1", a), ("add", "S0", "b", b),
             ("add", "S0", "a2", a), ("remove", "S0", "a1")],
            (a, b), (b, a))


def _case_first_entry_removed_by_a_handler():
    """The same removal, run from a removal handler of another entry."""
    a, b, way = ShipClass_Create("A"), ShipClass_Create("B"), Waypoint()
    return ((("ship", a), ("ship", b), ("waypoint", way)),
            [("add", "S0", "a1", a), ("add", "S0", "b", b),
             ("add", "S0", "a2", a), ("add", "S0", "w", way),
             ("handler", "remove", "S0", "w", ("remove", "S0", "a1"))],
            (a, b), (b, a))


def _case_visible_contact_added_under_an_earlier_slot():
    """B and A are visible (row [B, A]); A is added under an EARLIER
    identifier that held a non-contact. `seen_new` is true and the previous
    object is no contact: no push, though ships_in is now (A, B)."""
    a, b, way = ShipClass_Create("A"), ShipClass_Create("B"), Waypoint()
    return ((("ship", a), ("ship", b), ("waypoint", way)),
            [("add", "S0", "x", way), ("add", "S0", "b", b),
             ("add", "S0", "a", a), ("add", "S0", "x", a)],
            (b, a), (a, b))


DIRECTED = {
    "first_entry_overwritten_by_a_non_contact":
        _case_first_entry_overwritten_by_a_non_contact,
    "first_entry_removed": _case_first_entry_removed,
    "first_entry_removed_by_a_handler":
        _case_first_entry_removed_by_a_handler,
    "visible_contact_added_under_an_earlier_slot":
        _case_visible_contact_added_under_an_earlier_slot,
}


def _directed(spies, own_sets, name):
    """Adopt the case's objects into a fresh _Diff, run its steps in set
    S0, comparing each with the vectors; assert the stale-row shape."""
    objs, steps, old_order, view = DIRECTED[name]()
    d = _Diff(0, spies, own_sets, "directed/" + name)
    for what, obj in objs:
        d.adopt(obj, what)
    for plan in steps:
        op = plan[0]
        _before, _detail, out = d.run(op, plan)
        d.compare(("directed", name, op), op, plan, out)
    d.finish(name)
    s = d.real["S0"]
    assert set_index.ships_in(s) == tuple(view)
    row = list(_h.combat_dump(s._nslot)["ships"])
    assert row == [d.row_entry(o) for o in old_order]
    assert row != [d.row_entry(o) for o in view]
    assert d._stale_keys() == {"S0"}


@pytest.mark.parametrize("name", sorted(DIRECTED))
def test_stale_order_family(name, spies, _own_sets):
    _directed(spies, _own_sets, name)
