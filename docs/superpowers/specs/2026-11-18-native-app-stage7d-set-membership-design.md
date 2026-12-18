# Native App layer Stage 7d — set membership written by native doors

**Status:** built, 2026-11-18 (Outcome §10). Designed 2026-11-18. Branch `ws/native-app-stage7d-set-membership`
off the Stage 7c tip (order 7a → 7e → 7b → 7c → **7d**). Recon: session
scratchpad `s7/recon-next/r-7de.md` §7d (its line numbers are from the stage0
branch; this spec cites the 7e tip, `~` = re-anchor by name). The 4d recon
§A (`.superpowers/sdd/2026-11-16-native-app-stage4d-main/recon/report.md` in
the stage0 worktree) is the rejected alternative.

**Rulings (Mark, 2026-11-18, binding):**
- **Design B, native doors.** Each membership door becomes one native call.
  That call writes both the C++ `SetIndex` and a read-only dict subtype held
  as `SetClass._objects` (and `_non_torpedo`), so readers keep exact dict
  semantics by construction.
  - The door also writes the Set row's contact ids natively. That removes
    the `_push` → `push_set_members` round trip.
  - `DAUNTLESS_SET_INDEX_AUDIT` is deleted.
  - `GetFirstObject` / `GetNextObject` / `GetObject` become native.
  - The 4d §A GC-tracked view is rejected.
- **`_containing_set`** (an Object field) moves to C++ ownership in 7d.
- **Oracle policy:** freeze → record → retire. A frozen door oracle and its
  seeded differential land first.
- **Per sub-stage end:** a headless golden A/B and 7d's own launch-tier tests.
  The perf capture, the merge gate and the live check happen at the end of
  stage 7.

Labels: **SDK-forced**, **our design**, **platform**. Abbreviations: "hb" =
`native/src/host/host_bindings.cc`, "nc" = `engine/appc/native_combat.py`,
"si" = hb's `namespace si` (~6264-6482).

## 1. Why, and what it does not buy

Today a set's membership has two copies. `SetClass._objects` (a plain dict)
is the truth. The native `SetIndex` mirrors it slot for slot, kept in step by
three Python doors and Python facade calls (`set_index.on_added` /
`on_leaving` / `on_removed`). The parts that keep it honest are:
- an AST writer guard (`tests/unit/test_set_index.py` ~604-760);
- an env audit (`DAUNTLESS_SET_INDEX_AUDIT`);
- a borrowed-key contract: the index's members are borrowed because the
  dict owns them.

On every contact-view change the Set row's `ships` / `nebulae` ids make a
C++ → Python → C++ round trip (`nc.push_set_members` reads
`contact_index.ships_in` back out of the index).

7d makes the index and the dict **one write**, so they cannot drift.
- The audit, the drift checks and the round trip go.
- `GetNextObject` goes from O(n) Python a call (an O(n²) SDK walk) to an
  O(log n) index lookup.

What 7d does **not** buy:
- **No threading gain.** Every door fires SDK broadcasts in Python:
  `ET_ENTERED_SET` / `ET_EXITED_SET`, subscribers, ObjectGroup and
  `sensor_contacts`. That is SDK-forced.
- **Negligible perf.** C-605 measured `_objects` at 83.3 reads a tick, about
  µs in total (derived).

The gain is structural.

## 2. Design (our design unless labelled)

### 2.1 `_h.SetMembers`: a read-only dict subtype

A C type with `tp_base = &PyDict_Type`. It has the same basicsize and no
extra fields, and it inherits dict's GC traverse and clear.

**What raises `TypeError`:**
- `__setitem__` and `__delitem__` (`mp_ass_subscript`);
- `pop`, `popitem`, `clear`, `update`, `setdefault`, `__ior__`;
- `__reduce__` and `__reduce_ex__`;
- `__init__` with any argument. `dict.__init__` would merge in C and bypass
  `__setitem__`.

**What still works:**
- every read: `get`, `[]`, `in`, `len`, `bool`, `keys` / `values` / `items`
  (live views), iteration, `==`, `repr`;
- `copy()`, `dict(m)` and `m | x`, which return a **plain dict**.

`isinstance(m, dict)` stays true.

**Construction:** `SetClass.__init__` binds `_objects` and `_non_torpedo` to
`_h.SetMembers()`.

**Subclasses.** The type allows subclassing (`Py_TPFLAGS_BASETYPE`) **for
tests only** (§6.3). The doors accept a `SetMembers` or a subtype
(`PyObject_TypeCheck`). Anything else raises `TypeError("a rebound
_objects")`: loud, never silent.

**Rebinding.** Rebinding either name outside `SetClass.__init__` is caught
by the extended AST guard (§6.3), not at runtime. A runtime refusal would
need a data descriptor on the class, which slows every read.

Platform notes:
- `PyDict_SetItem` / `PyDict_DelItem` act on a subtype directly and ignore
  its `mp_ass_subscript`, so the native doors write freely.
- A Python-level `dict.__setitem__(m, k, v)` also bypasses the type. Only
  the guard catches that form.
- A subtype loses CPython 3.11's exact-dict specialisation of
  `BINARY_SUBSCR`. That costs tens of ns a read, on ≈83 reads a tick.

### 2.2 Native doors

There are three bindings, each one call. Each writes the dict(s) with
`PyDict_*`, the `SetIndex` core, and (§2.3) the Set row. Each returns a
small flags int:
- `NT_CHANGED`: `_non_torpedo` changed, so Python calls
  `proximity_cache.bump()`;
- `CONTACT`: the contact view changed, so Python calls
  `contact_refresh.mark_dirty("set")`;
- `DEFERRED`: an off-main call (§2.3).

| Binding | Replaces | Writes |
|---|---|---|
| `set_door_add(set, ident, obj, rec)` | `_objects[ident] = obj`, `set_index.on_added`, `_index_member` | the dict; the index add and bucket reassessment; `_non_torpedo` (below); the Set row when the contact view changed (today's `on_added` condition, exactly) |
| `set_door_leaving(set, ident)` | `set_index.on_leaving` | LEAVING on the entry; the Set row when the entry was visible and no longer is |
| `set_door_pop(set, name, absent)` | `_non_torpedo.pop`, `_objects.pop`, `set_index.on_removed` | `_non_torpedo` pop; `_objects` pop; the index remove; the Set row (today's `on_removed` condition). Returns `(removed or absent, flags)` |

**`rec`, the record arguments.** These are the values `on_added` computes
today, computed by Python in `set_index.record_args(obj)` **before** the
call: `is_contact`, `is_ship`, `target_id(obj.GetTarget())`,
`target_id(obj)` (own id), `is_rock`, `_handle(obj)`, `is_planet`, `is_sun`,
`_delete_me(obj)`, `is_torpedo`.

Today they are computed just *after* the dict write. Every read among them
is pure for engine classes:
- `isinstance`;
- the C slot getters `GetTarget` and `GetObjID`;
- `__dict__` reads.

So the move is unobservable.

The door itself stays native-only. Computing the class tests in C would need
C `isinstance` calls and `_target` reads. We do not do that: it gains µs and
risks exactness.

**`_non_torpedo` inside `set_door_add`** keeps today's three branches
(`sets.py` `_index_member` ~308-324) exactly:
1. **A torpedo:** pop `ident` if present (`NT_CHANGED` only then).
2. **A non-torpedo over a torpedo `previous`:** rebuild `_non_torpedo`
   **in place**, clear then refill from `_objects` in slot order without
   torpedo-flagged entries. This is the quirk of §3.4. The rebuild used to
   rebind the attribute; in place is the same for every reader. The one
   live iterator (`planet.ProximityManager._build_cand` ~523) runs no door
   mid-loop (code-read).
3. **Otherwise:** `_non_torpedo[ident] = obj`, which keeps its slot on an
   overwrite.

Branches 2 and 3 always set `NT_CHANGED`.

**A torpedo flag** is added to the index's per-object record: decided at the
door, re-pushed by `on_reclassified`. This follows the planet/sun pattern
(Stage 4c). `previous`'s flag is read **before** the core add, because the
add may erase `previous`'s record.

It is exact: a `__class__` swap goes through `native_combat.reclassify`
alone, and that path only converts rocks. So a flag decided at add equals
today's door-time `isinstance(…, Torpedo)`.

**Re-entrancy (our design, platform-backed).**
- Every reference a door drops is parked and released only after the
  dicts, the index and the Set row agree. This is si's `dead`-vector
  pattern, and it covers an overwritten `previous`, a popped value, and
  `_non_torpedo`'s cleared values.
- A GC-tracked allocation (the returned tuple) and the bucket `isinstance`
  tests may run Python: a collection, an SDK `__del__`, a re-entrant door.
  They happen only after the dict and the index core agree.
- `PyDict_SetItem` on an existing dict allocates only keys tables, which are
  not GC objects, so it starts no collection (platform).

The key-side hooks are a `str` subclass key's `__hash__` / `__eq__`:
- the identifier's, which runs exactly as today's `_objects[ident] = obj`
  did, on the same key object;
- in branch 2's rebuild, every `_objects` key's `__hash__`, re-hashed into
  the rebuilt `_non_torpedo` as the old comprehension did.

A plain `str` runs no Python there, and neither do the engine's `str`
subclasses (`_TGString`, `Race`), which override neither. A raise among the
`_non_torpedo` writes drops the set's buckets (rebuilt on the next read), so
the new entry is never left in no bucket (Task 2 review M3).

**`sets.py` doors after 7d:**

- **`AddObjectToSet`:** type check, `SetName`, `obj._containing_set = self`
  (the §2.5 owned setter), `record_args`, `set_door_add`, then the flag
  follow-ups in today's order: the contact mark, then the bump. Then
  `publish_added`, player identity, `_fire("added")`, `ET_ENTERED_SET` and
  ObjectGroup, unchanged.
- **`RemoveObjectFromSet` / `DeleteObjectFromSet`:**
  1. `obj = self._objects.get(name)`, which is the exact dict.
  2. `set_door_leaving`, then the handlers, unchanged, then
     `_clear_containing_set`.
  3. `set_door_pop`. If it returns `absent`, return None.
  4. Otherwise `hum_allocator.mark_dirty()`, the contact mark, then
     `_forget_in_proximity(removed)`. The `proximity_cache.bump()` on
     `NT_CHANGED` runs before step 3's absent check (`sets.py` 356-359), as
     the old code did, so an absent pop that changed `_non_torpedo` still
     bumps.

  An index read, `_h.set_index_holds(set, obj)`, replaces `_forget_in_proximity`'s
  `any(o is obj for o in self._objects.values())`. It counts every entry,
  LEAVING included, as the `values()` scan did.
- **Non-str or absent names.** A non-str or absent name in a removal is
  still a silent no-op. `set_door_pop` consults the index only after the
  dict pop found an entry, whose key the add door already required to be a
  `str`.

### 2.3 The Set row's contact ids, natively

There is one si helper, `write_contacts(set)`. It runs the native twin of
`nc._members` + `push_set_members`:
1. It reads `set.__dict__["_nslot"]`. It needs an exact int of Set kind,
   else it writes nothing, as `_slot_of(pSet) is None` returns today.
2. It builds `distinct_live(set, ship_cls)` and `nebula_cls`.
3. It maps each object to its **record handle**. A `kNoHandle`, or a handle
   that is not Object kind, becomes −2 (`REF_UNREPRESENTABLE`), which is
   `_list_entry`'s rule.
4. It writes `ships` and `nebulae` through the mirror's own setter, under
   the same stale-handle `ValueError` as `combat_set_ids`.

The record handle equals `_nslot` at every write point. That is what the
deleted audit checked: `register` pushes it (`set_index_set_handle`) and
`forget_rows` clears it.

**Who calls it:**
- the three doors;
- `set_index_hide` / `hide_all`, which `contact_index.reset` /
  `forget_set` and the mission swap use. They return the doors' flags:
  `set_index_hide` → `CONTACT` (with `DEFERRED` off main) or 0, and
  `set_index_hide_all` → `(changed sets, flags)` (our design, Task 3);
- `forget_set` / `reset`, which are test-only;
- `set_index_write_contacts(set)`, the one binding left for
  `nc.push_set_members`.

`nc.push_set_members` keeps its name and its `@_main_or_queue`. It now has
two callers:
- a Set's registration (`register`, k == Set);
- the off-main replay.

`nc._members` is deleted. `set_index._push` shrinks to
`contact_refresh.mark_dirty("set")`.

**Off the main thread** (the kernels-off-the-lock rule, LM §2.2), no mirror
write may happen. The door checks `PyThread_get_thread_ident()` against
`nc._MAIN_IDENT`. aitree's `on_descriptor_main_thread` is the precedent. Off
main, the door skips the row write and returns `DEFERRED`, and Python calls
`push_set_members(set)`, which queues as today. The dict and index writes
happen on any thread, as today.

**When it writes:** exactly today's push points.

| Door | Writes the Set row when |
|---|---|
| add | `(contact_new and not seen_new) or (seen_prev and not visible(previous))` |
| leaving | the entry was seen and is no longer visible |
| pop | the removed object was seen and is no longer visible |

`previous`'s contact-ness comes from its slot's ship/nebula bucket before
the overwrite, which is the class test it was added with.

Preserving these conditions also preserves one pre-existing quirk (inferred,
not seen in play). An object A has two entries, and its **first** entry is
overwritten by a non-contact. A stays visible, so nothing is pushed. But
`ships_in` now lists A after objects that were behind its first entry, so
the Set row's order is stale until the next push. Task 1's oracle
reproduces this. Fixing it would move order-sensitive readers (occlusion
iterates that list), so it stays out of 7d. It is filed as a follow-up.

### 2.4 SDK iteration and lookup, native

There are three C fixed getters on `SetClass` (4b's `install_fixed_getter`,
`kFixed`). A subclass's own Python method still wins: `_NullSet.GetObject`.

| Getter | C body | Exactness |
|---|---|---|
| `GetObject(name)` (METH_O, 198 SDK sites) | `PyDict_GetItemWithError(self.__dict__["_objects"], name)`, None if missing | It is `dict.get` on the same dict: same `TypeError` for an unhashable name. Our design |
| `GetFirstObject()` | first value by `PyDict_Next`, None if empty | the same dict |
| `GetNextObject(obj_id)` (METH_O) | **exact `int` argument:** the index's new per-set `by_id` (own id → ordered seqs, LEAVING entries included, `kNoId` never recorded) gives the first entry whose own id matches; return the next entry's object, wrapping to the first; None if no match. **Any other argument** (bool, float, str, a stub) runs the Python body, kept as `_get_next_object_py` with its `int(obj_id)` coercion | Argument-shape dispatch, as 7b's `GetChildSubsystem` does, not a gate on an override. Our design |

The index answer equals the Python body's in every engine case:
- **Own id.** `_obj_id` is written once, in `TGObject.__init__`
  (code-read), and the C getter `GetObjID` reads it.
- **Which objects have an id.** `implements` (the index) and `hasattr` (the
  body) agree for every TGObject.
- **LEAVING entries** are in `_objects`, and `by_id` includes them.
- **Multiplicity.** The *first* match comes from the ordered seq set.

The cases where they differ, all unreachable with engine classes, are §5.

`set_index.forget_set` / `reset` are test-only (code-read: production uses
`hide_*`). After them, a live set's `GetNextObject` answers None while its
dict still has members. That is the same divergence its class lists already
have (facade docstring).

### 2.5 `_containing_set` C++-owned

`ObjectClass._containing_set` changes from `NativeRefField("Set")` to
`OwnedRef("Set")`, the 3b kind with 7b's keep rule:
- the row holds the only copy;
- the referent lives in `_containing_set_keep`;
- a −2 referent is read back from the keep.

The reads go through the C read path 7b chose (its §3: `OwnedDescr` C get,
or a per-getter `kRef` replica), resolving through 7e's native weak table.

**Readers that read the dict today and must read the row:**
- C getter `GetContainingSet` (`c_getters.py` ~83, a slot getter on
  `_containing_set`): covered by 7b's path. Under 7b's option B it needs a
  `kRef` replica.
- hb `player_set` read (~14712-14730, `s_containing_set`);
- `startfire::target_ok` (~14850-14872). The dict-vs-row compare becomes a
  row read plus a weak-table resolve;
- `combat_k2_planets` (~23550-23600);
- `nc._k4_player_frame` (~9713, `player.__dict__.get("_containing_set")`).

**Outcome (Task 5, review I-1):** the C++ readers share `cset::read`
(host_bindings.cc), the descriptor's row path in C. Where it does not
answer (a row-less object, a dict it cannot read in place -- every dict on
CPython 3.15+ and free-threaded builds --, an owned write pending off the
main thread, a row whose object entry is gone), `viewing_set_in_place` and
`target_ok` take their counted Python fallbacks, and `combat_k2_planets`
reads `PyObject_GetAttr(ship, "_containing_set")` (AttributeError: None):
exact in every case. That one descriptor read is the only `_containing_set`
literal left in `native/src/host`, listed in the C++ ratchet with its reason.

**Not touched:**
- `Torpedo` (its property shadows the field and pushes the K3 table's
  `cset`; Torpedo stays Object-row-less by `_hidden_fields`);
- `DebrisChunk` (not an ObjectClass; `collision_state.py` ~147 and
  `native_collisions.py` ~214 read its plain attribute);
- `tests/helpers/one_set.InSet` doubles.

**The door write stays a Python setter call, at today's point.** Folding it
into `set_door_add` would need a per-type descriptor test (Torpedo's
property, a `_NamedStub`'s plain attribute), and that costs more than the
one call saves.

**Off the main thread,** an owned write is queued with its value (the
OwnedField rule). An off-main door's own handlers read the NEW set (7b's
read-your-writes overlay; probed in the final review: `GetContainingSet`,
`_containing_set`, `GetNextObject` and `GetObject` all saw the new set). The
stale window is on the MAIN thread, between the off-main door and the
drain: `GetContainingSet()` and the C++ readers (`player_set`, `target_ok`)
still read the old set while the new set's `_objects` already holds the
object. Before 7d the dict held the new set at once for every reader. The
only way to reach this is a door run by a finalizer on a non-main thread.
None was found (inferred). It is accepted and labelled in §5.

**After 7c.** If `_containing_set` is the last `NativeRefField` user on the
7c tip, 7d deletes `NativeRefField`. Check it in Task 5, because 7b §6.8
kept `NativeRefField` for 7c's `_target_subsystem`. (Closed, §10: it was
not the last user, so `NativeRefField` stays.) The mirrored-field
ledger (`test_mirrored_field_ledger.py`, 7b) loses `_containing_set`.

### 2.6 Deletions

- **`DAUNTLESS_SET_INDEX_AUDIT`, everywhere it is read:**
  - `GetClassObjectList`'s entry-count, scan and handle checks
    (`sets.py` ~614-640);
  - hb's target-rating `set_index_audit()` and its `"audit"` early return
    (~11068, and the reason text ~10922);
  - `ai_native.REASONS`' `"audit"`;
  - their tests.

  The recon missed the C++ and `ai_native` reads.
- **The facade's `on_added` / `on_leaving` / `on_removed`.**
- **`_index_member`.**
- **`nc._members`.**
- **The borrowed-key paragraphs.** In the facade docstring and si's
  comment, "borrowed because the dict owns them" becomes "borrowed; the
  door that writes the index writes the dict that owns them".
- **The raw `set_index_add` / `_leaving` / `_remove` bindings:** deleted
  from production use. Their direct test callers
  (`test_set_index.py` ~331-387, `test_native_combat_world.py` ~447) move
  onto the doors where the intent survives. Otherwise the binding stays,
  renamed `_test_set_index_add`, and so on.

**Kept:** `_sets` (`_SetDict` already pushes the order), ProximityManager's
own `_objects` list, and the read-only `set_index.handles` / `entry_count`
(tests).

## 3. Order that must not move (recon §7d.2), and how each is kept

| # | Observable | Kept by |
|---|---|---|
| 1 | Dict slot order: an overwrite keeps its slot, a pop then re-add goes to the end (our design, settled; goldens and AI target ties via `GetClassObjectList`; SDK-visible via `GetFirstObject` / `GetNextObject`) | `_objects` **is** a dict; the index's seq map already matches |
| 2 | Multiplicity: two identifiers make two entries; `GetNextObject` returns the entry after the **first** match | dict; `by_id` holds ordered seqs, first = min |
| 3 | Entries stay in `_objects` (and `_non_torpedo`) while the removal handlers run (SDK-visible: `ConditionIncomingTorps` reads `CT_TORPEDO` there) | the pop is a separate door call, after the handlers, as today |
| 4 | `_non_torpedo` order, including the torpedo → non-torpedo rebuild | §2.2's three branches, in place |
| 5 | Door side-effect order, broadcasts after the index update | `sets.py` keeps every Python call in place; the only moves are pure reads (`record_args`) and flag writes |
| 6 | A deleted set still answers like its dict (`test_set_index.py` ~574 ruling) | the dict persists and is never emptied; index unchanged |
| 7 | Live views: a mid-iteration door raises `RuntimeError` | dict views, by construction (the §A snapshot change is avoided) |
| 8 | `GetNextObject(-1)` skips id-less members | `kNoId` never enters `by_id` |

## 4. Traps

1. **One door, two stores, then Python.** No Python-reachable step may sit
   between the dict write and the index write (§2.2 re-entrancy). Tests
   force a collection inside each door and a re-entrant door from an SDK
   `__del__` (§6).
2. **`previous`'s torpedo flag** must be read before the core add (its
   record may go).
3. **A stale Set handle** (a test's `combat_clear` without `forget_rows`)
   raises `ValueError` from the door, as today. It is raised **after** the
   dicts and the index agree. Today it escaped `on_added` before
   `_index_member`, which left `_non_torpedo` behind. Accepted (§5).
4. **Off main thread:** never a mirror write from the door (§2.3); the
   owned `_containing_set` write queues (§2.5).
5. **`GetNextObject` must include LEAVING entries and wrap**, and must
   never match `kNoId`.
6. **Guard forms.** The AST guard must also flag:
   - `dict.<mutator>(<x>._objects, …)` and `dict.__setitem__(…)` forms;
   - writes to `_non_torpedo`;
   - `__dict__["_non_torpedo"]`.

   Today it only knows `_objects`.
7. **C++ string readers.** hb reads `__dict__["_containing_set"]` in three
   places (§2.5). 7b's C++ owned-name ratchet
   (`test_owned_field_guard_cxx.py`) lists them and must end with no
   `_containing_set` dict read (Outcome: one descriptor read, §2.5). hb ~14728 checks only that `_objects` is present,
   which stays correct.
8. **The frozen `tests/helpers/oracle_k2_planets.py`** reads
   `d.get("_containing_set")` (~34). After §2.5 the dict has no such key. By
   the oracle policy this oracle is **forced to port**, so it is recorded
   and retired in Task 5 (§6.2), never edited in place.

## 5. Behaviour changes (none moves a stock fight; golden A/B must be identical)

1. **`GetNextObject` with an exact int** uses the id recorded at the door
   and `implements`. The Python body used live `GetObjID()` and `hasattr`.
   They differ only for:
   - a member whose `GetObjID()` is −1 (the body matched it; `by_id`
     never records −1);
   - a member whose id is not an int, or changes after the door;
   - a non-TGObject whose `GetObjID` is an instance attribute;
   - a `_NamedStub` member, whose `GetObjID` stub-telemetry hit is no
     longer recorded.

   None is reachable with engine classes. Our design.
2. **Main-thread readers between an off-main door and the drain read the
   old `_containing_set`** (Python and the C++ row readers; the door's own
   off-main handlers read the new one, 7b §5.4) (§2.5). Unreached
   (inferred). Our design (the owned rule).
3. **A stale Set handle raises after a consistent state** (§4.3). It is
   test-only.
4. **Rebinding `_objects` / `_non_torpedo` to a non-`SetMembers` makes the
   next door raise.** Today the index silently desynced. Engine code has
   no such site (the guard); a mod has none either (programme §3.2: the SDK
   never reads underscore fields).
5. **`pickle` / `copy.copy` of `_objects` raises `TypeError`.** Nothing
   pickles a set (4d recon §A).

## 6. Tests and oracles

### 6.1 Frozen door oracle (Task 1)

`tests/helpers/set_doors_oracle.py` is a verbatim pure-Python copy of
today's three doors, `_index_member`, `_forget_in_proximity`,
`_clear_containing_set`, `GetObject` / `GetFirstObject` / `GetNextObject`,
and the facade's push decisions. It runs over `ShadowSet`s:
- plain `objects` / `non_torpedo` dicts;
- a LEAVING identifier set;
- its own containing-set map;
- an effect log.

It **imports nothing from `engine`**: the class tests are injected callables
(the 4d R6 rule). The contact view is modelled as `distinct_live`: bucket
(slot) order, LEAVING skipped, de-duplicated by identity.

`tests/unit/test_set_doors_differential.py` runs seeded op streams (≥ 8
seeds × 200 ops) on real `SetClass`es and on the oracle side by side, with
the same object pool.

**The ops:**
- add, overwrite, pop-then-re-add, remove, delete;
- a second identifier;
- torpedo ↔ non-torpedo overwrites;
- a removal handler that re-adds (same ident, another set) or removes
  another entry;
- a deleted set used afterwards;
- `hide_contacts`;
- rock reclassification;
- `GetFirstObject` / `GetNextObject` walks, including −1, a duplicate, an
  id-less member and wrap.

**After every op, compared:**
- `list(_objects.items())` and `list(_non_torpedo.items())`;
- every object's `_containing_set`;
- class lists per CT tag, `ships_in` / `nebulae_in`, `held_sets`, handles;
- the Set row's `ships` / `nebulae` ids;
- the effect log, in order. Spies on the real side record: subscriber
  `_fire`, `AddEvent` (type, destination, string), `sensor_contacts.on_exited_set`,
  `ObjectGroup.broadcast_membership`, `broadcast_object_deleted`,
  `publish_added`, `proximity_cache.bump`, `contact_refresh.mark_dirty`,
  `hum_allocator.mark_dirty`.

**It must pass on the unchanged 7c tip** before any door changes. Three
planted mutations must each fail it:
- `_non_torpedo` rebuild → append;
- the `_objects.pop` moved before the handlers;
- `GetNextObject` returning the entry after the last match.

The mutations use the backup/restore-by-copy rule.

### 6.2 Record → retire

**The door oracle (Task 6).** Record the oracle's output for the
differential's seeds as vectors in `tests/fixtures/set_doors_vectors.json`.
Objects appear by label, never by id or handle value. Show that the vectors
catch the same three mutations. Then delete `set_doors_oracle.py`. The
differential then replays the op streams and compares with the vectors.

**`oracle_k2_planets.py` (Task 5).** Record vectors from its two users
(`test_stage4c_k2_planet_rows.py` and `test_set_index.py`; both non-launch,
grep) before §2.5 lands. Show the vectors catch a planted mutation of
`combat_k2_planets`, then retire the oracle.

### 6.3 Rewritten

- **`test_set_index.py`:**
  - the audit tests (~524-552) become "a mutator raises; `dict.__setitem__`
    is caught by the guard";
  - the writer guard (~604-760) is extended (§4.6);
  - the raw-binding GC tests (~265-407) move onto the doors (§2.6).
- **`test_native_target_rating.py`:** the audit case (~624-644) is deleted;
  the `"audit"` reason is gone.
- **`test_stage4c_host_walks.py`:** `_counted` (~78-82) rebinds `_objects`
  to a counting dict, which §2.1 forbids. It now builds a counting
  **`SetMembers` subclass** through a test-only
  `_h._set_members_copy(members, cls)` and rebinds in the test, which the
  guard allows because the guard scans `engine/`, `App.py` and `tools/`.
- **`test_native_combat_world.py`** (~447): onto the doors.
- **`test_stage3e_roster_handles.py`** (~444-457, the handle audit): moved
  onto a direct `set_index.handles(s) == [_handle(o) …]` assertion.
  **Launch-tier:** edited, not run until the end of 7d.

### 6.4 New, non-launch

- **`test_set_members_type.py`:**
  - each refused mutator, `__init__` args, `__reduce_ex__`;
  - `copy()` returns a plain dict;
  - `type(SetClass()._objects) is _h.SetMembers`;
  - a set ↔ ship cycle is collected and the index forgets the set;
  - a door inside a `values()` loop raises `RuntimeError`;
  - a collection forced inside each door (gc callback) and a re-entrant
    door from a `__del__` leave the dict and the index equal.
- **`test_set_row_contacts_native.py`:**
  - a main-thread door calls no `nc.push_set_members` / `_members` (spy);
  - an off-main door queues one push;
  - −2 for row-less and non-Object handles;
  - registration of a Set writes its ids;
  - the stale-handle raise leaves a consistent state.
- **`test_set_iteration_native.py`:**
  - the three getters are C descriptors;
  - `_NullSet.GetObject` keeps its override;
  - a non-int argument takes the Python body;
  - parity with the oracle walk;
  - no Python frame per `GetNextObject` call (`sys.setprofile` count).
- **`test_containing_set_owned.py`:**
  - no `_containing_set` key in a rowed object's `__dict__`;
  - the door writes the row;
  - −2 is read from the keep;
  - a re-add from an exit handler wins (`_clear_containing_set`);
  - an off-main write queues;
  - Torpedo's property still wins;
  - `forget_rows` hands it back;
  - `GetContainingSet`'s C path equals the slow body.
- **ctest `combat_SetIndex.*`:** the torpedo flag, `by_id` (ordered seqs,
  LEAVING, overwrite, pop, `kNoId`).

### 6.5 Keep green (non-launch)

- `test_set.py`, `test_set_index.py`, `test_set_index_targeting.py`
- `test_contact_index_set_maintenance.py`, `test_set_transition_events.py`
- `test_torpedo_set_membership.py`, `test_proximity_manager_iteration.py`
- `test_proximity_cached_candidates.py`, `test_proximity_cache_generation.py`
- `test_stage4c_collidables_roster.py`, `test_stage4c_host_walks.py`
- `test_stage4c_k2_planet_rows.py`, `test_object_groups.py`, `test_ship_iter.py`
- `test_stage3e_offmain.py`, `test_native_target_rating.py`
- `test_c_getters.py`, `test_system_frames.py`, `test_placement.py`
- `test_physics_object.py`, `test_native_can_detect.py`
- `test_native_k2_bindings.py`, `test_native_combat_world.py`
- `test_native_combat_mirror.py`, `test_native_deferred_registration.py`
- `test_native_row_free_events.py`, `test_owned_field_guard.py`
- the tree guards

## 7. Out of scope

- The §2.3 stale-order quirk: a follow-up, filed with Mark.
- Computing `record_args` natively.
- `_sets` and the set order.
- ProximityManager's own object list.
- Debris chunks' `_containing_set`.
- A runtime refusal of rebinding `_objects`.
- `set_index.forget_set` / `reset` (test-only; left as they are).

## 8. Verification

- **Per task:** the focused non-launch tests (plan) and the tree guards
  (`tests/docs`, `test_path_indirection`, `test_install_write_guard`,
  `test_gate_tiers`, `test_owned_field_guard`). The door differential is
  green after every task.
- **End of 7d (controller, standing consent):**
  - a headless golden A/B against the 7c tip: zero diff, else BLOCKED;
  - `test_native_ai_ab.py` identical;
  - 7d's launch-tier tests (plan, Final).
- **End of stage 7 (Mark):**
  - perf: `combat_stress` 128 Release, `gl.ai` and `scene_push` not worse;
  - the merge gate;
  - the live check: E1M1 (walk-on, Dock), a Quick Battle start / End /
    Restart, a warp between systems, a mission change (E2M2 region
    events), the bridge character walks (`GetNextObject` in MissionLib /
    CharacterMenuInterfaceHandlers).
- **Exit:**
  - one writer, by construction;
  - no `DAUNTLESS_SET_INDEX_AUDIT` in the tree;
  - `push_set_members` called only by registration and the off-main replay;
  - `_containing_set` off the mirrored ledger and out of every `__dict__`
    read in `engine/` and `native/src/host/`;
  - the door oracle retired to vectors.

## 9. Two small calls for Mark (defaults stated; the plan proceeds on them)

1. **`oracle_k2_planets.py`.** Default: record and retire (the policy). The
   alternative is a one-token read change from the dict to `getattr`, which
   is a port.
2. **The door oracle.** Default: retire it at the end of 7d (the policy).
   It imports no engine code, so keeping it live would cost nothing to
   maintain.

## 10. Outcome (2026-11-18)

Built on `ws/native-app-stage7d-set-membership`, design B as ruled, the
section 9 defaults taken (both oracles recorded and retired):

| Task | Commits | What |
|---|---|---|
| 1 | `af0a691c0`, `ada78b04f` | Frozen door oracle + seeded differential (8 seeds × 200 ops, 4 directed §2.3 cases); review fixes: post-time context, record args, frozen rules. 11 planted mutations caught. |
| 2 | `779c9bf7d` | `_h.SetMembers`; the three doors are one native call each (`set_door_add` / `_leaving` / `_pop`); `DAUNTLESS_SET_INDEX_AUDIT` and the facade's `on_*` deleted. |
| 3 | `7aed35828` | The doors (and the hides) write the Set row's contact ids natively (`si::write_contacts`); off main they return `DEFERRED` and Python queues `push_set_members`; `nc._members` deleted. |
| 4 | `ba15c36a8` | `GetObject` / `GetFirstObject` / `GetNextObject` as C fixed getters; `GetNextObject` with an exact int asks the index's `by_id`. |
| — | `cdf3f8454` | 7b tip merged forward (registration-table conflicts, both sides kept). |
| 5 | `f5a39dabd`, `f9b392cb1`, `80a02e5a6` | `oracle_k2_planets.py` recorded to `tests/fixtures/k2_planets_vectors.json` (56 cases) and retired; `_containing_set` is an `OwnedRef("Set")`; C++ readers share `cset::read`, k2 falls back to the descriptor (§2.5 Outcome). |
| 6 | this commit | The door oracle recorded to vectors and retired; the docs. |

**The door vectors (Task 6).** `tests/fixtures/set_doors_vectors.json.gz`
(gzip, mtime 0, no stored name; 117 KB, 1.4 MB raw): the 8 seeded streams
and the 4 directed §2.3 cases, recorded from the frozen oracle while the
native doors agreed with it after every step (the recorder asserted both).
Each step holds the op's plan, its return value, the effect log (door ops)
and the state paths that changed. Objects are labels (pool position and
maker); handles and object ids are the label of the pool object they name;
`GetNextObject` arguments are tagged by shape. Recording twice, in two
process orders, gave byte-identical files.
`tests/unit/test_set_doors_differential.py` replays the streams on real
SetClasses and compares every step; it also asserts the stream itself (the
plan), so a generator drift cannot pass for a door change. The coverage
counts are unchanged from Task 1's (the hidden-set part of `leaving_walk`
is now read from `sets_holding`, a lower bound: 380 against 381).

**Mutation proof (Task 6).** Task 1's 11 mutations, re-planted in the code
they now live in (`sets.py`, `set_index.py`, hb `si::door_*` /
`write_contacts`, `set_index.cc` `next_after_id`), each run against the
oracle-backed differential and the vector replay side by side (backup and
restore by `cp`, `diff` empty, C++ touched and rebuilt each time). Every one
failed the SAME tests on both sides: the `_non_torpedo` rebuild as an
append (6 seeds + coverage), the pop before the handlers (8 seeds, 2
directed, coverage), `GetNextObject` after the last match (all 13), the
containing set written after the ENTERED broadcast (all 13), the record
target from the ship itself (8 + coverage), `is_sun` / `delete_me` swapped
(8 + coverage), the add door writing the row on any contact (all 13), the
leaving door writing it whenever the entry was seen (8, 2 directed,
coverage), `GetNextObject` skipping LEAVING entries (8, 2 directed,
coverage), SetName after the containing-set write (all 13), and a row-less
entry as -1 (4 seeds + coverage; the directed -2 case is
`test_set_row_contacts_native.py`). None escaped the vectors, so no new
directed test was needed. `tests/helpers/set_doors_oracle.py` was then
deleted.

**Exit (§8):** one writer by construction; no `DAUNTLESS_SET_INDEX_AUDIT`;
`push_set_members` called by a Set's registration and the off-main replay
only; `_containing_set` off the mirrored ledger, one descriptor read left
in `native/src/host` (listed in the ratchet); the door oracle retired.

**Parked findings (reviews; test-only or unreachable):**
- Task 3 L1: a stale Set handle raising in `door_pop` (the row write) loses
  the returned flags, so the `proximity_cache.bump()` and the hum mark are
  skipped. Before, `_push` raised after both ran. The trigger is a test's
  `combat_clear` without `forget_rows` (§4.3).
- Task 3 I1: the same raise inside `set_index_hide_all`'s write loses the
  `(changed, flags)` return, so no set gets its mark; before, the earlier
  sets' marks were made.
- Task 4 lows: `SetIndex::rekey_id` is exercised only by ctest (an add that
  changes an object's id; engine classes cannot); `exact()` treats a failed
  `SetMembers` type lookup as "not exact" and takes the slower generic path.
  `GetNextObject(-1)` answers None (§3 #8, unreachable with engine ids).

**§2.5 "After 7c" check (closed):** `_containing_set` was not the last
`NativeRefField` user (`ai.py` node refs, at 515/1013/1065/1213, still use
it), so `NativeRefField` is kept; its deletion belongs to 7c's close-out.

**Follow-up for Mark: the §2.3 stale-order family (pre-existing, inferred,
not seen in play).** §2.3 named one case; Task 1 showed it is a family. In
each the contact view changes ORDER while every object in it stays
visible, so no door writes the Set row, and the row keeps the old order
until the next write:
1. a contact's first entry overwritten by a non-contact (§2.3's case);
2. a contact's first entry removed while a later entry keeps it visible
   (directly, or from another entry's removal handler);
3. a visible contact added under an EARLIER identifier that held a
   non-contact (`seen_new` stops the write).

The four directed vector cases cover all three (two for the removal); the
seeds hit 2 stale-row transitions (one `dup_overwrite`, one `handler`) and
17 stale (set, op) states. Order-sensitive readers of the row (occlusion
iterates it) see the old order. A fix would have each door write the row
when the view's ORDER changed, not only its membership (inferred); it
moves those readers, so it needs a golden A/B and Mark's call, and the
door vectors would be re-recorded in the same commit.

**Owed:** the end-of-7d headless golden A/B against the 7c tip and 7d's
launch-tier tests (the plan's list); at the end of stage 7, the perf
capture (`combat_stress` 128 Release), the merge gate and Mark's live check
(§8).
