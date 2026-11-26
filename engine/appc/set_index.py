"""The native set index: every SetClass's members by class, in C++.

`SetClass._objects` (a read-only `_h.SetMembers` dict) and this index are
written together, slot for slot, by the native membership doors
(native/src/combat/include/dauntless/combat/set_index.h; the doors are
host_bindings.cc's si::door_*), so that `SetClass.GetClassObjectList` is a
bucket read, not a scan of the whole set, and so the native AI stages can
ask the same questions without Python.

What it reproduces, exactly (spec 2026-11-05-phase6-engine-stages-native,
§4.1):

- **Order.** Dict slot order: an overwritten identifier keeps its slot, a
  popped one that is added again goes to the end.
- **Multiplicity.** One entry per identifier; an object under two identifiers
  is listed twice, as the scan lists it.
- **Removal timing.** The removal doors run their handlers BEFORE
  `_objects.pop`. `_h.set_door_leaving` (before the handlers) hides the
  entry from the contact view (`ships_in`, `nebulae_in`, `sets_holding`)
  only; `_h.set_door_pop` (after them) pops it from the dicts and takes it
  out of the class lists. So a handler reading `GetClassObjectList` during an
  ET_EXITED_SET broadcast still sees the leaving object (SDK
  ConditionIncomingTorps reads CT_TORPEDO there).
- **Class test.** `isinstance`, when a bucket is created, when a member is
  added, and again for every bucket holding an object whose `__class__`
  changed (`on_reclassified`, from `native_combat.reclassify`: a test's
  swap; the engine makes none since rock-ness became a flag). The same two
  points push each object's ship, ROCK and TORPEDO flags, which the
  native rosters (and the add door's `_non_torpedo` rebuild, Stage 7d) read
  (native App layer Stage 3c). The rock flag is the object record's
  (rocks_native.h THE FLAG); its writer pushes it too (rocks_native.h
  index_set_rock, a C call).
- **Set order.** `App.g_kSetManager._sets`' values, pushed whole by every
  write of that dict (`push_set_order`, from sets._SetDict): the native
  rosters walk the sets in it.
- **Planet, sun and delete-me flags** (native App layer Stage 4c, spec
  2026-11-15-native-app-stage4c-rosters section 2.1; our design).
  isinstance Planet / Sun, decided at the door and re-pushed by
  `on_reclassified` (a class fact, never per call), and the object's
  SetDeleteMe flag (its native record's, objects_native.h), read at the door and
  pushed by `on_delete_me` (from ObjectClass.SetDeleteMe, its only writer):
  the Planets / PlanetsNoSun / Collidables / DeleteMe rosters read them, and
  the host's deletion pass reads the delete-me flag (`delete_me_pending`,
  `flagged_identifiers`; Stage 4c Task 6). A write of ``_delete_me`` that
  bypasses SetDeleteMe on an object a set holds is not seen.
- **Handles.** Each object's mirror handle (`_h.handle_of`, -1 for none), passed
  at the door, pushed by registration (`native_combat.register`, the C
  `native_register`: native/src/host/row_register.h) and cleared by
  `native_combat.forget_rows` (native App layer Stage 3e Task 7): the native
  rosters carry it instead of the object.

Written by exactly three doors in engine/appc/sets.py (AddObjectToSet,
RemoveObjectFromSet, DeleteObjectFromSet), each ONE native call
(`_h.set_door_add` / `set_door_leaving` / `set_door_pop`, native App layer
Stage 7d, spec 2026-11-18-native-app-stage7d-set-membership section 2.2)
that writes `_objects`, `_non_torpedo` and the index together, so they
cannot drift. Both dicts are `_h.SetMembers`: every Python mutator raises;
`dict.__setitem__(s._objects, ...)` and a rebinding are caught by the writer
guard (tests/unit/test_set_index.py), and a door refuses a rebound dict.
There is no Python copy to fall back to, and no audit: one writer leaves
nothing to compare (`DAUNTLESS_SET_INDEX_AUDIT` is deleted). When a door
changes a set's contact view it also writes the Set row's ship and nebula
ids itself (si::write_contacts), with no Python round trip; only a Set's
registration writes them through the `set_index_write_contacts` binding
(native_combat._push_extras), and an off-main door's write is a native record for the drain (`_defer`). The doors' observable behaviour (dicts,
index, Set row, containing set, broadcast order) is pinned by the phase 2
behaviour contract (tests/fixtures/p2_set_doors_behaviour_vectors.json.gz,
tests/helpers/p2_object_scenes.py; it replaced the retired door oracle's
set_doors_vectors at C runtime phase 2 Task 8).

Lifetime: exactly each set's own, never a reset call. Members are BORROWED;
the door that writes the index writes the dict that owns them, and each set
is held by a weakref whose callback forgets it, so a set and its members die
as if the index did not exist. A reset tied to the mission swap
would be wrong: HostController runs host_loop.reset_mission_state BEFORE
reset_sdk_globals tears down against still-live sets, and tests/conftest.py
keeps sets across tests. A set deleted by a carry-over mission change is not
forgotten either: while anything still holds it, its lists must keep matching
its `_objects`. `forget_set` and `reset` remain as explicit calls (test-only:
after them a live set's lists, and the doors' torpedo and contact reads of
its older members, no longer follow its `_objects`).
"""
from __future__ import annotations

import _dauntless_host as _h

from engine.appc import contact_refresh
from engine.core.ids import TGObject as _TGObject, implements


def target_id(target) -> int:
    """The count key of a ship's target: its GetObjID(), -1 for none.
    ShipClass.SetTarget's C function (ships_native.cc index_target) keys an
    ObjectClass target in C and asks this for any other referent.

    ONE KEY PER INDEX: an App object (a TGObject by its real type) is keyed
    by TGObject's own C GetObjID (`_GET_OBJ_ID`), the id the C writers use,
    whatever a subclass defines or a patch assigns (Ruling OVR-1: native
    code ignores Python overrides). A reader that asked the override would
    look under a key nothing was written under. Anything else (a test
    double) is asked by attribute."""
    if target is None:
        return -1
    if _TGObject in type(target).__mro__:
        return int(_GET_OBJ_ID(target))
    if not implements(target, "GetObjID"):
        return -1
    return int(target.GetObjID())


# The membership doors' flags (host_bindings.cc si::door_*; Stage 7d spec
# sections 2.2-2.3): `_non_torpedo` changed (proximity_cache.bump()); the
# contact view changed (`_push`), the door having written the Set row's
# ids itself; an off-main door left the Set row to Python (`_defer`).
NT_CHANGED = 1
CONTACT = 2
DEFERRED = 4


def _is_contact(obj) -> bool:
    return isinstance(obj, (_ShipClass, _Nebula))


def record_args(obj) -> tuple:
    """The ten values the add door records for `obj`, read before the door
    (spec section 2.2): ``(is_contact, is_ship, target id, own id, is_rock,
    handle, is_planet, is_sun, delete_me, is_torpedo)``. Every read is pure
    for engine classes (isinstance, the C getters GetTarget and GetObjID,
    ``__dict__`` reads), so reading them before the dict write
    rather than just after it is unobservable. The ship's target is its
    native record's, read by ShipClass's own C GetTarget (`_GET_TARGET`): a
    subclass override or a patch of GetTarget is not what the index counts
    (Ruling OVR-1, Mark's option A: native code ignores Python overrides)."""
    is_contact = _is_contact(obj)
    own_id = target_id(obj)  # the id other ships' targets count it under
    handle = _handle(obj)
    is_planet = isinstance(obj, _Planet)
    is_sun = is_planet and isinstance(obj, _Sun)
    delete_me = _delete_me(obj)
    if isinstance(obj, _ShipClass):
        is_ship, target = True, target_id(_GET_TARGET(obj))
        is_rock = bool(_h.object_is_rock(obj))
    else:
        is_ship, target, is_rock = False, -1, False
    return (is_contact, is_ship, target, own_id, is_rock, handle, is_planet,
            is_sun, delete_me, isinstance(obj, _torpedo_class()))


def _push(pSet) -> None:
    """The set's contact view changed (CONTACT): mark the player's contact
    list for re-derivation (a flag only: this runs inside the set door). The
    native combat mirror's Set row was written by the door itself, on the
    main thread (si::write_contacts, Stage 7d spec section 2.3)."""
    contact_refresh.mark_dirty("set")


def _defer(pSet) -> None:
    """An off-main door or hide wrote no Set row (DEFERRED): recorded in
    the native off-main queue (offmain_queue.h SetContacts) for the main
    thread's drain, which writes the ids the set holds then."""
    _h.set_index_defer_contacts(pSet)


def _follow(pSet, flags: int) -> None:
    """A door's or a hide's contact follow-ups, in today's order: the Set
    row's queued push (only when DEFERRED), then the mark (CONTACT)."""
    if flags & DEFERRED:
        _defer(pSet)
    if flags & CONTACT:
        _push(pSet)


def _handle(obj) -> int:
    """`obj`'s mirror handle for the native rosters: the one its native
    base carries (``_h.handle_of``), else -1 (native App layer Stage 3e
    Task 7; our design). Read once, here at the door; one per
    object (an object under two identifiers is one handle). A row made later
    is pushed by registration (row_register.h: the set index's handle);
    native_combat.forget_rows clears them all."""
    h = _h.handle_of(obj)
    return -1 if h is None else h


def handles(pSet) -> list:
    """Each entry's handle as the index holds it, in `_objects` order
    (tests compare them with `_handle`)."""
    return _h.set_index_handles(pSet)


def on_reclassified(obj) -> None:
    """`obj.__class__` changed (native_combat.reclassify): its buckets, and
    its ship, rock, planet, sun and torpedo flags (the native rosters and
    the add door read them)."""
    is_planet = isinstance(obj, _Planet)
    _h.set_index_reclassified(obj, isinstance(obj, _ShipClass),
                              bool(_h.object_is_rock(obj)), is_planet,
                              is_planet and isinstance(obj, _Sun),
                              isinstance(obj, _torpedo_class()))


def _delete_me(obj) -> bool:
    """The SetDeleteMe flag: the native record's (objects_native.h; C
    runtime phase 2 Task 8), False for an object that is no ObjectClass."""
    return _h.object_delete_me(obj)


def on_delete_me(obj) -> None:
    """SetDeleteMe's flag changed: the DeleteMe
    roster's flag (a no-op while no set holds `obj`; the door reads it)."""
    _h.set_index_set_delete_me(obj, _delete_me(obj))


def push_set_order(sets: list) -> None:
    """``App.g_kSetManager._sets`` changed (sets._SetDict): its values, in
    its order, for the native rosters (native App layer Stage 3c, spec
    2026-11-14 section 4.5)."""
    _h.set_index_set_order(sets)


_TORPEDO = []


def _torpedo_class():
    """Torpedo, imported on first use (engine.appc.projectiles imports the
    ship classes, which import the sets)."""
    if not _TORPEDO:
        from engine.appc.projectiles import Torpedo
        _TORPEDO.append(Torpedo)
    return _TORPEDO[0]


def targeted_by_count(pSet, target) -> int:
    """Entries of `pSet` whose ship currently targets `target`. Target
    membership in `pSet` is irrelevant: the key is the target's GetObjID()."""
    return _h.set_index_targeted_by(pSet, target_id(target))


def targeting(pSet, target) -> list:
    """The ships of `pSet` targeting `target`, in set order, one per entry
    (an object under two identifiers is listed twice, as it is counted)."""
    return _h.set_index_targeting(pSet, target_id(target))


def popularity(pSet, rater, target) -> float:
    """The stock GetTargetRating fPopularity: other entries of `pSet`
    targeting `target`, the rater's own entries skipped. A float, as the SDK
    loop sums 1.0s."""
    return float(_h.set_index_popularity(pSet, rater, target_id(target)))


def class_objects(pSet, cls: type) -> list:
    """Members of `pSet` that are instances of `cls`, in `_objects` order, as
    a NEW list. The bucket is created on first use."""
    return _h.set_index_class_objects(pSet, cls)


def ships_in(pSet) -> tuple:
    """Distinct ShipClass members of `pSet` not leaving, first-entry order."""
    return _h.set_index_ships(pSet)


def ship_positions_in(pSet) -> tuple:
    """((ship, (x, y, z)), ...) for ships_in(pSet), in one native call. A
    stale transform handle raises StaleHandleError, as get_positions does."""
    try:
        return _h.set_index_ship_positions(pSet)
    except (RuntimeError, TypeError) as exc:
        from engine.appc.transform_store import StaleHandleError
        raise StaleHandleError(str(exc)) from exc


def nebulae_in(pSet) -> tuple:
    """Distinct Nebula members of `pSet` not leaving, first-entry order."""
    return _h.set_index_nebulae(pSet)


def sets_holding(obj) -> list:
    """Every set holding `obj` under an entry that is not leaving."""
    return _h.set_index_sets_holding(obj)


def held_sets(obj) -> list:
    """Every set holding `obj`, LEAVING entries included (an entry stays in
    `_objects` until its removal door pops it, and while a mission swap has
    hidden its set), first-entry order: the sets ``any(o is obj for o in
    s._objects.values())`` is true for (host_loop._resolve_active_set,
    native App layer Stage 4c Task 6)."""
    return _h.set_index_held_sets(obj)


def delete_me_pending() -> int:
    """How many objects some set holds are flagged SetDeleteMe (one per
    object): 0 means host_loop._process_object_deletions has nothing to do
    (Stage 4c Task 6)."""
    return _h.set_index_delete_me_pending()


def flagged_identifiers(pSet) -> list:
    """`pSet`'s flagged entries' identifiers, in `_objects` order, LEAVING
    entries included: ``[k for k, o in pSet._objects.items() if
    o.__dict__.get("_delete_me", False)]``, read from the index (Stage 4c
    Task 6). [] for a set the index does not hold."""
    return _h.set_index_flagged_identifiers(pSet)


def entry_count(pSet) -> int:
    """Entries the index holds for `pSet`: len(pSet._objects) when in step."""
    return _h.set_index_entry_count(pSet)


def hide_contacts(pSet) -> None:
    """Empty `pSet`'s contact view (ships_in, nebulae_in, sets_holding) while
    its class lists and counts stay equal to its `_objects`. A later add shows
    its member. This is what a mission swap and a carry-over mission change
    do to a set that may still be alive. The binding writes the Set row
    of a changed view (on the main thread)."""
    _follow(pSet, _h.set_index_hide(pSet))


def hide_all_contacts() -> None:
    """hide_contacts for every set the index tracks."""
    changed, flags = _h.set_index_hide_all()
    for pSet in changed:
        _follow(pSet, flags | CONTACT)


def forget_set(pSet) -> None:
    """Forget `pSet` now. Explicit only: a set's death forgets it anyway, and
    forgetting a set that is still alive makes its lists diverge from its
    `_objects`. Its Set row is written empty by the hide (a forgotten set's
    view is empty too)."""
    flags = _h.set_index_hide(pSet)
    _h.set_index_forget_set(pSet)
    _follow(pSet, flags)


def reset() -> None:
    """Forget every set. Explicit only: a set's death forgets it anyway."""
    changed, flags = _h.set_index_hide_all()
    _h.set_index_reset()
    for pSet in changed:
        _follow(pSet, flags | CONTACT)


def _configure():
    from App import Nebula
    from engine.appc.planet import Planet, Sun
    from engine.appc.ships import ShipClass
    _h.set_index_configure(ShipClass, Nebula)
    return ShipClass, Nebula, Planet, Sun


_ShipClass, _Nebula, _Planet, _Sun = _configure()

#: ShipClass's own GetTarget, its method table's C function as installed
#: (c_getters), captured at import: the record's target for the index's
#: count whatever a subclass defines or a patch assigns later (Ruling OVR-1:
#: native code ignores Python overrides; Python callers still see them).
_GET_TARGET = _ShipClass.__dict__["GetTarget"]


#: TGObject and its own C GetObjID, captured at import as `_GET_TARGET` is:
#: the id every C writer of the index keys an App object under (target_id).
_GET_OBJ_ID = _TGObject.__dict__["GetObjID"]
