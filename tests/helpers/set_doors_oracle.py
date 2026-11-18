"""THE FROZEN ORACLE of the set membership doors (native App layer Stage 7d
Task 1; spec docs/superpowers/specs/2026-11-18-native-app-stage7d-set-
membership-design.md section 6.1).

Verbatim copies, as they stood on the Stage 7e tip (bcc7f6332) before
Stage 7d moved the doors into C++, of:
  - engine/appc/sets.py: SetClass.AddObjectToSet (:240), _index_member
    (:308), GetObject (:326), RemoveObjectFromSet (:329),
    DeleteObjectFromSet (:353), _forget_in_proximity (:377),
    _clear_containing_set (:391), _broadcast_set_transition (:404),
    GetFirstObject (:449), GetNextObject (:454) and _fire (:186);
  - engine/appc/set_index.py: the facade's push decisions on_added (:113),
    on_leaving (:139), on_removed (:148) and hide_contacts (:287), and
    _push (:86) / _is_contact (:82);
  - engine/appc/planet.py: ProximityManager.UpdateObject (:423) and _forget
    (:432), as far as a door reaches them.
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
The world holds the containing-set map (an object's `_containing_set`), the
index's per-object records (native set_index.cc: the held-set list in
`hold` order, the handle and own id of the last add) and the effect log.

The contact view is modelled as the index's `distinct_live`: index (slot)
order, LEAVING entries skipped, de-duplicated by identity.

What is not modelled, because the differential never reaches it or never
reads it: the SetName rename (no reader compared), the "player"
identifier's identity hand-off (the differential never uses that name),
the off-main-thread queueing of a push (main thread only), a raising class
test, and the rosters' target counts.

It imports NOTHING from `engine` (the 4d R6 rule): every class test is an
injected callable, and so are the object's own id, its mirror handle and
its Set-row entry. The objects themselves are the real ones (the
differential shares one pool between the real sets and these): only the
methods the copied bodies call on them are called (`hasattr`,
`GetObjID`).

FROZEN (our design): nothing here is maintained alongside the engine. It
is the reference tests/unit/test_set_doors_differential.py compares the
real doors against, and it is retired to recorded vectors at the end of
Stage 7d (spec section 6.2). A change to the doors' behaviour changes this
oracle IN THE SAME COMMIT, or the differential no longer proves anything.
"""

_ABSENT = object()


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


class ShadowWorld:
    def __init__(self, is_ship, is_nebula, is_torpedo, is_planet, is_sun,
                 is_rock, *, own_id, handle, row_entry,
                 has_containing=lambda obj: hasattr(obj, "_containing_set")):
        self.is_ship = is_ship
        self.is_nebula = is_nebula
        self.is_torpedo = is_torpedo
        self.is_planet = is_planet
        self.is_sun = is_sun
        self.is_rock = is_rock
        self.own_id = own_id
        self.handle = handle
        self.row_entry = row_entry
        self.has_containing = has_containing
        self.sets = {}
        self.records = {}
        self.containing = {}   # id(obj) -> (obj, ShadowSet | None | value)
        self.log = []

    # ── setup ────────────────────────────────────────────────────────────
    def new_set(self, key, name):
        s = ShadowSet(key, name)
        self.sets[key] = s
        return s

    def track(self, obj, containing):
        """`obj` joins the pool with this `_containing_set` (anything not a
        ShadowSet stands for itself: None, or an absent marker)."""
        self.containing[id(obj)] = (obj, containing)

    def subscribe(self, key, callback):
        s = self.sets[key]
        if callback not in s.subscribers:
            s.subscribers.append(callback)

    # ── the doors (sets.py) ──────────────────────────────────────────────
    def add(self, key, identifier, obj):
        s = self.sets[key]
        if not isinstance(identifier, str):
            raise TypeError(
                f"AddObjectToSet: identifier must be a str, not "
                f"{type(identifier).__name__}")
        if self.has_containing(obj):
            self.containing[id(obj)] = (obj, s)
        previous = s.objects.get(identifier)
        s.objects[identifier] = obj
        self._on_added(s, identifier, obj, previous)
        self._index_member(s, identifier, obj, previous)
        if self.is_ship(obj):
            self.log.append(("published", obj))
        self._fire(s, "added", obj, identifier)
        self._broadcast_set_transition(s, obj, entered=True)
        self.log.append(("group", obj, True))
        return True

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
            self.log.append(("sensor_exited", s, obj))
            self.log.append(("group", obj, False))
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
            self.log.append(("sensor_exited", s, obj))
            self.log.append(("group", obj, False))
            self.log.append(("deleted", obj))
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
            self.log.append(("event", "entered", obj, ""))
        else:
            self.log.append(("event", "exited", obj, s.name))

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
        if identifier in s.index:
            self._hold(s.index[identifier], s, -1)
        s.index[identifier] = obj
        s.leaving.discard(identifier)
        rec = self.records.get(id(obj))
        if rec is None:
            rec = self.records[id(obj)] = _Record(obj)
        rec.handle = self.handle(obj)
        rec.own_id = self.own_id(obj)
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

    def state(self, objs):
        """Every observable the differential compares, for the sets and the
        pool `objs`."""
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
            }
        per_obj = [(self.containing_of(o), self.held_sets(o),
                    self.sets_holding(o), self.recorded_id(o)) for o in objs]
        return {"sets": sets, "objects": per_obj}

    # ── ProximityManager (planet.py), the one non-door writer it needs ───
    def pm_update(self, key, obj):
        s = self.sets[key]
        if s.pm is None:
            s.pm = []
        if not any(o is obj for o in s.pm):
            s.pm.append(obj)
            self.log.append(("bump",))
