"""THE FROZEN ORACLE of the set membership doors (native App layer Stage 7d
Task 1; spec docs/superpowers/specs/2026-11-18-native-app-stage7d-set-
membership-design.md section 6.1).

Verbatim copies, as they stood on the Stage 7e tip (a2a6ca2d9; the three
files were last changed in afbb4dd0f) before Stage 7d moved the doors into
C++, of:
  - engine/appc/sets.py: SetClass.AddObjectToSet (:240), _index_member
    (:308), GetObject (:326), RemoveObjectFromSet (:329),
    DeleteObjectFromSet (:353), _forget_in_proximity (:377),
    _clear_containing_set (:391), _broadcast_set_transition (:404),
    GetFirstObject (:449), GetNextObject (:454) and _fire (:186);
  - engine/appc/set_index.py: the facade's push decisions on_added (:113),
    on_leaving (:139), on_removed (:148) and hide_contacts (:287), _push
    (:86) / _is_contact (:82), and the rules `target_id` (:75), `_handle`
    (:95) and `_delete_me` (:169), copied below as frozen_*;
  - engine/appc/native_combat.py: `_list_entry` (:6434), the Set row's
    entry rule, copied below as frozen_row_entry;
  - engine/appc/objects.py: ObjectClass.SetName's rename notice (:218), as
    far as the door's SetName call reaches it;
  - engine/appc/planet.py: ProximityManager.UpdateObject (:423) and _forget
    (:432), as far as a door reaches them;
  - the index's own writes (native set_index.cc add / mark_leaving /
    remove / hide_contacts / set_target / set_delete_me and the `hold`
    order).
run over ShadowSets instead of SetClasses.

A ShadowSet holds:
  - `objects` / `non_torpedo`: plain dicts, SetClass._objects /
    _non_torpedo;
  - `index`: the native SetIndex's entries (identifier -> object, dict slot
    order = the index's sequence order: an overwrite keeps its slot, a pop
    then re-add goes to the end) and `leaving`, its LEAVING identifiers.
    Kept apart from `objects` because the doors write them at different
    points (the dict before on_added, the index inside it; the dict pop
    before on_removed);
  - the Set row's `ships` / `nebulae` ids, written only at a push;
  - its ProximityManager's object list (None until one is made);
  - its subscribers.
The world holds each object's `_containing_set` and name, the index's
per-object records (set_index.cc ObjInfo: the held-set list in `hold`
order, and the handle, own id, target id and delete-me flag) and the
effect log. Each broadcast the door makes is logged with the context a
handler would see at that moment: the object's containing set and every
set's Set row ids.

The contact view is modelled as the index's `distinct_live`: index (slot)
order, LEAVING entries skipped, de-duplicated by identity.

What is not modelled, because the differential never reaches it: the
"player" identifier's identity hand-off (the differential never uses that
name), the off-main-thread queueing of a push (main thread only), a
raising class test.

It imports NOTHING from `engine` (the 4d R6 rule): every class test is an
injected callable, and so are the two facts about a pool object's class
that the door's SetName call depends on (`renames`, `posts_rename`) and
the object's current target (`target_of`). The rules the facade computes
from an object (own id, handle, delete-me flag, Set-row entry) are frozen
copies HERE, not the engine's live functions, which Stage 7d changes. The
objects themselves are the real ones (the differential shares one pool
between the real sets and these): only the methods the copied bodies call
on them are called (`hasattr`, `GetObjID`).

FROZEN (our design): nothing here is maintained alongside the engine. It
is the reference tests/unit/test_set_doors_differential.py compares the
real doors against, and it is retired to recorded vectors at the end of
Stage 7d (spec section 6.2). A change to the doors' behaviour changes this
oracle IN THE SAME COMMIT, or the differential no longer proves anything.
"""

_ABSENT = object()

#: native_combat._KIND_SHIFT, frozen: a handle's kind is its top bits.
KIND_SHIFT = 60
#: native_combat.REF_UNREPRESENTABLE.
REF_UNREPRESENTABLE = -2


def _has_obj_id(obj) -> bool:
    """`implements(obj, "GetObjID")` (engine/core/ids.py:209) for the pool:
    the class defines it somewhere in its MRO. (The engine's version also
    refuses an app-surface stub; GetObjID is never one.)"""
    return any("GetObjID" in k.__dict__ for k in type(obj).__mro__)


def frozen_target_id(target) -> int:
    """set_index.target_id: the count key of a target, -1 for none."""
    if target is None or not _has_obj_id(target):
        return -1
    return int(target.GetObjID())


def frozen_handle(obj) -> int:
    """set_index._handle: ``__dict__["_nslot"]`` when exactly an int, else
    -1."""
    d = getattr(obj, "__dict__", None)
    h = -1 if d is None else d.get("_nslot", -1)
    return h if type(h) is int else -1


def frozen_delete_me(obj) -> bool:
    """set_index._delete_me: the truth of ``__dict__["_delete_me"]``."""
    d = getattr(obj, "__dict__", None)
    return False if d is None else bool(d.get("_delete_me", False))


def frozen_row_entry(obj, object_kind) -> int:
    """native_combat._list_entry: the Object handle, or -2 for an object
    the mirror cannot name."""
    d = getattr(obj, "__dict__", None)
    t = None if d is None else d.get("_nslot")
    if t is None or (t >> KIND_SHIFT) != object_kind:
        return REF_UNREPRESENTABLE
    return t


class ShadowSet:
    def __init__(self, key, name):
        self.key = key
        self.name = name
        self.objects = {}
        self.non_torpedo = {}
        self.index = {}
        self.leaving = set()
        self.subscribers = []
        self.pm = None
        self.row_ships = []
        self.row_nebulae = []


class _Record:
    """set_index.cc ObjInfo, the parts a door decides: `held` is
    [[set key, multiplicity], ...] in first-entry order."""

    def __init__(self, obj):
        self.obj = obj   # kept alive: the record is keyed by id()
        self.held = []
        self.handle = -1
        self.own_id = -1
        self.target = -1
        self.delete_me = False


class ShadowWorld:
    def __init__(self, is_ship, is_nebula, is_torpedo, is_planet, is_sun,
                 is_rock, *, object_kind, target_of, renames, posts_rename,
                 has_containing=lambda obj: hasattr(obj, "_containing_set")):
        self.is_ship = is_ship
        self.is_nebula = is_nebula
        self.is_torpedo = is_torpedo
        self.is_planet = is_planet
        self.is_sun = is_sun
        self.is_rock = is_rock
        self.object_kind = object_kind
        self.target_of = target_of
        self.renames = renames
        self.posts_rename = posts_rename
        self.has_containing = has_containing
        self.sets = {}
        self.records = {}
        self.containing = {}   # id(obj) -> (obj, ShadowSet | None | value)
        self.names = {}        # id(obj) -> (obj, name)
        self.log = []

    def row_entry(self, obj):
        return frozen_row_entry(obj, self.object_kind)

    # ── setup ────────────────────────────────────────────────────────────
    def new_set(self, key, name):
        s = ShadowSet(key, name)
        self.sets[key] = s
        return s

    def track(self, obj, containing, name):
        """`obj` joins the pool with this `_containing_set` (anything not a
        ShadowSet stands for itself: None, or an absent marker) and name."""
        self.containing[id(obj)] = (obj, containing)
        self.names[id(obj)] = (obj, name)

    def subscribe(self, key, callback):
        s = self.sets[key]
        if callback not in s.subscribers:
            s.subscribers.append(callback)

    def _context(self, obj):
        """What a handler of a broadcast about `obj` can see: its containing
        set and every set's Set row."""
        return (self.containing_of(obj),
                tuple((k, tuple(s.row_ships), tuple(s.row_nebulae))
                      for k, s in self.sets.items()))

    # ── the doors (sets.py) ──────────────────────────────────────────────
    def add(self, key, identifier, obj):
        s = self.sets[key]
        if not isinstance(identifier, str):
            raise TypeError(
                f"AddObjectToSet: identifier must be a str, not "
                f"{type(identifier).__name__}")
        if self.renames(obj):
            self._set_name(obj, identifier)
        if self.has_containing(obj):
            self.containing[id(obj)] = (obj, s)
        previous = s.objects.get(identifier)
        s.objects[identifier] = obj
        self._on_added(s, identifier, obj, previous)
        self._index_member(s, identifier, obj, previous)
        if self.is_ship(obj):
            self.log.append(("published", obj, self.containing_of(obj)))
        self._fire(s, "added", obj, identifier)
        self._broadcast_set_transition(s, obj, entered=True)
        self.log.append(("group", obj, True, self.containing_of(obj)))
        return True

    def _set_name(self, obj, name):
        """ObjectClass.SetName: a genuine rename (old name non-empty and
        different) posts ET_NAME_CHANGE, source and destination the
        object."""
        if not self.posts_rename(obj):
            return
        old = self.names[id(obj)][1]
        self.names[id(obj)] = (obj, name)
        if old and name != old:
            self.log.append(("event", "name_change", obj, obj, "",
                             self._context(obj)))

    def _index_member(self, s, identifier, obj, previous):
        if self.is_torpedo(obj):
            if s.non_torpedo.pop(identifier, None) is not None:
                self.log.append(("bump",))
        elif previous is not None and self.is_torpedo(previous):
            s.non_torpedo = {k: v for k, v in s.objects.items()
                             if not self.is_torpedo(v)}
            self.log.append(("bump",))
        else:
            s.non_torpedo[identifier] = obj
            self.log.append(("bump",))

    def get(self, key, name):
        return self.sets[key].objects.get(name)

    def remove(self, key, name):
        s = self.sets[key]
        obj = s.objects.get(name)
        if obj is not None:
            self._on_leaving(s, name, obj)
            self._fire(s, "removed", obj, name)
            self._broadcast_set_transition(s, obj, entered=False)
            self.log.append(("sensor_exited", s, obj,
                             self.containing_of(obj)))
            self.log.append(("group", obj, False, self.containing_of(obj)))
            self._clear_containing_set(s, obj)
        if s.non_torpedo.pop(name, None) is not None:
            self.log.append(("bump",))
        removed = s.objects.pop(name, _ABSENT)
        if removed is _ABSENT:
            return None
        self._on_removed(s, name, removed)
        self._forget_in_proximity(s, removed)
        return removed

    def delete(self, key, name):
        s = self.sets[key]
        obj = s.objects.get(name)
        if obj is not None:
            self._on_leaving(s, name, obj)
            self._fire(s, "removed", obj, name)
            self._broadcast_set_transition(s, obj, entered=False)
            self.log.append(("sensor_exited", s, obj,
                             self.containing_of(obj)))
            self.log.append(("group", obj, False, self.containing_of(obj)))
            self.log.append(("deleted", obj, self.containing_of(obj)))
            self._clear_containing_set(s, obj)
        if s.non_torpedo.pop(name, None) is not None:
            self.log.append(("bump",))
        removed = s.objects.pop(name, _ABSENT)
        if removed is _ABSENT:
            return
        self._on_removed(s, name, removed)
        self._forget_in_proximity(s, removed)

    def _forget_in_proximity(self, s, obj):
        pm = s.pm
        if obj is None or pm is None or not any(o is obj for o in pm):
            return
        if any(o is obj for o in s.objects.values()):
            return
        # ProximityManager._forget (no ProximityCheck is ever a member here)
        s.pm = [o for o in pm if o is not obj]
        self.log.append(("bump",))

    def _clear_containing_set(self, s, obj):
        if (self.has_containing(obj)
                and self.containing.get(id(obj), (None, None))[1] is s):
            self.containing[id(obj)] = (obj, None)

    def _broadcast_set_transition(self, s, obj, *, entered):
        if not self.is_ship(obj):
            return
        if entered:
            self.log.append(("event", "entered", None, obj, "",
                             self._context(obj)))
        else:
            self.log.append(("event", "exited", None, obj, s.name,
                             self._context(obj)))

    def _fire(self, s, event, obj, identifier):
        for cb in list(s.subscribers):
            try:
                cb(event, obj, identifier)
            except Exception:
                pass

    # ── SDK iteration (sets.py) ──────────────────────────────────────────
    def first(self, key):
        s = self.sets[key]
        if not s.objects:
            return None
        return next(iter(s.objects.values()))

    def next(self, key, obj_id):
        s = self.sets[key]
        items = list(s.objects.values())
        for i, obj in enumerate(items):
            if hasattr(obj, "GetObjID") and obj.GetObjID() == int(obj_id):
                return items[(i + 1) % len(items)]
        return None

    # ── the facade's push decisions (set_index.py) ───────────────────────
    def _is_contact(self, obj):
        return self.is_ship(obj) or self.is_nebula(obj)

    def _push(self, s):
        s.row_ships = [self.row_entry(o)
                       for o in self.distinct_live(s.key, self.is_ship)]
        s.row_nebulae = [self.row_entry(o)
                         for o in self.distinct_live(s.key, self.is_nebula)]
        self.log.append(("mark_dirty", "set"))

    def _on_added(self, s, identifier, obj, previous):
        contact_new = self._is_contact(obj)
        contact_prev = (previous is not None and previous is not obj
                        and self._is_contact(previous))
        seen_new = contact_new and self._visible(s, obj)
        seen_prev = contact_prev and self._visible(s, previous)
        self._index_add(s, identifier, obj)
        if ((contact_new and not seen_new)
                or (seen_prev and not self._visible(s, previous))):
            self._push(s)

    def _on_leaving(self, s, identifier, obj):
        seen = self._is_contact(obj) and self._visible(s, obj)
        if identifier in s.index:
            s.leaving.add(identifier)
        if seen and not self._visible(s, obj):
            self._push(s)

    def _on_removed(self, s, identifier, removed):
        self.log.append(("hum",))
        seen = self._is_contact(removed) and self._visible(s, removed)
        self._index_remove(s, identifier)
        if seen and not self._visible(s, removed):
            self._push(s)

    def hide(self, key):
        s = self.sets[key]
        changed = bool(self.distinct_live(key, self.is_ship)
                       or self.distinct_live(key, self.is_nebula))
        s.leaving.update(s.index)
        if changed:
            self._push(s)

    # ── the native index (set_index.cc), as the doors write it ───────────
    def _hold(self, obj, s, delta):
        rec = self.records.get(id(obj))
        if rec is None:
            if delta > 0:
                rec = self.records[id(obj)] = _Record(obj)
                rec.held.append([s.key, delta])
            return
        for pair in rec.held:
            if pair[0] != s.key:
                continue
            pair[1] += delta
            if pair[1] <= 0:
                rec.held.remove(pair)
            if not rec.held:
                del self.records[id(obj)]
            return
        if delta > 0:
            rec.held.append([s.key, delta])

    def _index_add(self, s, identifier, obj):
        """on_added's set_index_add: the record args, then the core add."""
        is_ship = self.is_ship(obj)
        target = frozen_target_id(self.target_of(obj)) if is_ship else -1
        if identifier in s.index:
            self._hold(s.index[identifier], s, -1)
        s.index[identifier] = obj
        s.leaving.discard(identifier)
        rec = self.records.get(id(obj))
        if rec is None:
            rec = self.records[id(obj)] = _Record(obj)
        rec.handle = frozen_handle(obj)
        rec.own_id = frozen_target_id(obj)
        rec.target = target
        rec.delete_me = frozen_delete_me(obj)
        self._hold(obj, s, 1)

    def _index_remove(self, s, identifier):
        if identifier not in s.index:
            return
        obj = s.index.pop(identifier)
        s.leaving.discard(identifier)
        self._hold(obj, s, -1)

    def _visible(self, s, obj):
        return any(o is obj and k not in s.leaving
                   for k, o in s.index.items())

    # ── the two record writers outside the doors ─────────────────────────
    def retarget(self, ship):
        """ShipClass.SetTarget changed the resolved target:
        set_index.on_target_changed (a no-op while no set holds it)."""
        rec = self.records.get(id(ship))
        if rec is not None:
            rec.target = frozen_target_id(self.target_of(ship))

    def flag_delete_me(self, obj):
        """ObjectClass.SetDeleteMe: set_index.on_delete_me."""
        rec = self.records.get(id(obj))
        if rec is not None:
            rec.delete_me = frozen_delete_me(obj)

    # ── readers ──────────────────────────────────────────────────────────
    def distinct_live(self, key, test):
        s = self.sets[key]
        out = []
        for k, o in s.index.items():
            if k in s.leaving or not test(o):
                continue
            if not any(x is o for x in out):
                out.append(o)
        return out

    def class_list(self, key, test):
        """A class bucket: every index entry passing `test`, in slot order,
        LEAVING entries included, one per entry."""
        return [o for o in self.sets[key].index.values() if test(o)]

    def targeting(self, key, target):
        """set_index.targeting: the ship entries whose recorded target is
        `target`'s id, in slot order, LEAVING entries included."""
        tid = frozen_target_id(target)
        if tid == -1:
            return []
        return [o for o in self.sets[key].index.values()
                if self.is_ship(o) and self.records[id(o)].target == tid]

    def flagged(self, key):
        return [k for k, o in self.sets[key].index.items()
                if self.records[id(o)].delete_me]

    def delete_me_pending(self):
        return sum(1 for rec in self.records.values() if rec.delete_me)

    def held_sets(self, obj):
        rec = self.records.get(id(obj))
        return [] if rec is None else [k for k, _m in rec.held]

    def sets_holding(self, obj):
        return [k for k in self.held_sets(obj)
                if self._visible(self.sets[k], obj)]

    def recorded_id(self, obj):
        rec = self.records.get(id(obj))
        return -1 if rec is None else rec.own_id

    def containing_of(self, obj):
        value = self.containing[id(obj)][1]
        return value.key if isinstance(value, ShadowSet) else value

    def name_of(self, obj):
        return self.names[id(obj)][1]

    def state(self, objs, targets):
        """Every observable the differential compares, for the sets, the
        pool `objs` and the target candidates `targets`."""
        sets = {}
        for key, s in self.sets.items():
            sets[key] = {
                "objects": list(s.objects.items()),
                "non_torpedo": list(s.non_torpedo.items()),
                "ships": self.distinct_live(key, self.is_ship),
                "nebulae": self.distinct_live(key, self.is_nebula),
                "torpedoes": self.class_list(key, self.is_torpedo),
                "planets": self.class_list(key, self.is_planet),
                "suns": self.class_list(key, self.is_sun),
                "rocks": self.class_list(key, self.is_rock),
                "handles": [self.records[id(o)].handle
                            for o in s.index.values()],
                "row_ships": list(s.row_ships),
                "row_nebulae": list(s.row_nebulae),
                "pm": None if s.pm is None else list(s.pm),
                "targeted_by": [len(self.targeting(key, t))
                                for t in targets],
                "targeting": [self.targeting(key, t) for t in targets],
                "flagged": self.flagged(key),
            }
        per_obj = [(self.containing_of(o), self.held_sets(o),
                    self.sets_holding(o), self.recorded_id(o),
                    self.name_of(o) if self.posts_rename(o) else None)
                   for o in objs]
        return {"sets": sets, "objects": per_obj,
                "delete_me_pending": self.delete_me_pending()}

    # ── ProximityManager (planet.py), the one non-door writer it needs ───
    def pm_update(self, key, obj):
        s = self.sets[key]
        if s.pm is None:
            s.pm = []
        if not any(o is obj for o in s.pm):
            s.pm.append(obj)
            self.log.append(("bump",))
