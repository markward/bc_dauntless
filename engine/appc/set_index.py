"""The native set index: every SetClass's members by class, in C++.

`SetClass._objects` stays the source of truth; this mirrors it slot for slot
(native/src/combat/include/dauntless/combat/set_index.h) so that
`SetClass.GetClassObjectList` is a bucket read, not a scan of the whole set,
and so the native AI stages can ask the same questions without Python.

What it reproduces, exactly (spec 2026-11-05-phase6-engine-stages-native,
§4.1):

- **Order.** Dict slot order: an overwritten identifier keeps its slot, a
  popped one that is added again goes to the end.
- **Multiplicity.** One entry per identifier; an object under two identifiers
  is listed twice, as the scan lists it.
- **Removal timing.** The removal doors run their handlers BEFORE
  `_objects.pop`. `on_leaving` (before the handlers) hides the entry from the
  contact view (`ships_in`, `nebulae_in`, `sets_holding`) only; `on_removed`
  (at the pop) takes it out of the class lists. So a handler reading
  `GetClassObjectList` during an ET_EXITED_SET broadcast still sees the
  leaving object (SDK ConditionIncomingTorps reads CT_TORPEDO there).
- **Class test.** `isinstance`, when a bucket is created, when a member is
  added, and again for every bucket holding an object whose `__class__`
  changed (`on_reclassified`, from `native_combat.reclassify`: the rock
  conversion in engine/rocks/rock.py is the only `__class__` swap). The
  same two points push each object's ship and ROCK flags, which the native
  rosters read (native App layer Stage 3c).
- **Set order.** `App.g_kSetManager._sets`' values, pushed whole by every
  write of that dict (`push_set_order`, from sets._SetDict): the native
  rosters walk the sets in it.
- **Planet, sun and delete-me flags** (native App layer Stage 4c, spec
  2026-11-15-native-app-stage4c-rosters section 2.1; our design).
  isinstance Planet / Sun, decided at the door and re-pushed by
  `on_reclassified` (a class fact, never per call), and the object's
  SetDeleteMe flag (``__dict__["_delete_me"]``), read at the door and
  pushed by `on_delete_me` (from ObjectClass.SetDeleteMe, its only writer):
  the Planets / PlanetsNoSun / Collidables / DeleteMe rosters read them, and
  the host's deletion pass reads the delete-me flag (`delete_me_pending`,
  `flagged_identifiers`; Stage 4c Task 6). A write of ``_delete_me`` that
  bypasses SetDeleteMe on an object a set holds is not seen.
- **Handles.** Each object's mirror handle (`_nslot`, -1 for none), passed
  at the door, pushed by `native_combat.register` and cleared by
  `native_combat.forget_rows` (native App layer Stage 3e Task 7): the native
  rosters carry it instead of the object.

Kept in step by exactly three doors in engine/appc/sets.py
(AddObjectToSet, RemoveObjectFromSet, DeleteObjectFromSet), the only writers
of `_objects` (guarded by tests/unit/test_set_index.py). A write that bypasses
them desyncs the index silently; `DAUNTLESS_SET_INDEX_AUDIT=1` makes
GetClassObjectList compare against the old scan, and each member's index
handle against its `_nslot`, and raise on any difference.
There is no Python copy to fall back to.

Lifetime: exactly each set's own, never a reset call. Members are BORROWED
(the set's `_objects` dict keeps them alive, and the index mirrors it), and
each set is held by a weakref whose callback forgets it, so a set and its
members die as if the index did not exist. A reset tied to the mission swap
would be wrong: HostController runs host_loop.reset_mission_state BEFORE
reset_sdk_globals tears down against still-live sets, and tests/conftest.py
keeps sets across tests. A set deleted by a carry-over mission change is not
forgotten either: while anything still holds it, its lists must keep matching
its `_objects`. `forget_set` and `reset` remain as explicit calls.

Members are borrowed, so a write that bypasses the doors can leave a dangling
key: the writer guard is what makes that safe, and the audit checks the
entry count against `len(_objects)` before it reads the index.
"""
from __future__ import annotations

import _dauntless_host as _h

from engine.appc import contact_refresh
from engine.core.ids import implements


def target_id(target) -> int:
    """The count key of a ship's target: its GetObjID(), -1 for none."""
    if target is None or not implements(target, "GetObjID"):
        return -1
    return int(target.GetObjID())


def _is_contact(obj) -> bool:
    return isinstance(obj, (_ShipClass, _Nebula))


def _push(pSet) -> None:
    """The set's contact view changed: refresh the native combat mirror, and
    mark the player's contact list for re-derivation (a flag only: this runs
    inside the set door)."""
    from engine.appc import native_combat
    native_combat.push_set_members(pSet)
    contact_refresh.mark_dirty("set")


def _handle(obj) -> int:
    """`obj`'s mirror handle for the native rosters: its
    ``__dict__["_nslot"]`` when exactly an int, else -1 (native App layer
    Stage 3e Task 7; our design). Read once, here at the door; one per
    object (an object under two identifiers is one handle). A row made later
    is pushed by native_combat.register (set_index_set_handle);
    native_combat.forget_rows clears them all."""
    d = getattr(obj, "__dict__", None)
    h = -1 if d is None else d.get("_nslot", -1)
    return h if type(h) is int else -1


def handles(pSet) -> list:
    """Each entry's handle as the index holds it, in `_objects` order (the
    audit compares them with `_handle`)."""
    return _h.set_index_handles(pSet)


def on_added(pSet, identifier: str, obj, previous=None) -> None:
    """`pSet._objects[identifier] = obj` just ran (AddObjectToSet).
    `previous` is what the identifier held before, if anything (the caller
    keeps it alive until this returns)."""
    contact_new = _is_contact(obj)
    contact_prev = (previous is not None and previous is not obj
                    and _is_contact(previous))
    seen_new = contact_new and _h.set_index_visible(pSet, obj)
    seen_prev = contact_prev and _h.set_index_visible(pSet, previous)
    own_id = target_id(obj)  # the id other ships' targets count it under
    handle = _handle(obj)
    is_planet = isinstance(obj, _Planet)
    is_sun = is_planet and isinstance(obj, _Sun)
    delete_me = _delete_me(obj)
    if isinstance(obj, _ShipClass):
        _h.set_index_add(pSet, identifier, obj, True, target_id(obj.GetTarget()),
                         own_id, isinstance(obj, _rock_class()), handle,
                         is_planet, is_sun, delete_me)
    else:
        _h.set_index_add(pSet, identifier, obj, False, -1, own_id, False,
                         handle, is_planet, is_sun, delete_me)
    if ((contact_new and not seen_new)
            or (seen_prev and not _h.set_index_visible(pSet, previous))):
        _push(pSet)


def on_leaving(pSet, identifier: str, obj) -> None:
    """A removal door is about to run its handlers for `identifier`, which
    holds `obj`."""
    seen = _is_contact(obj) and _h.set_index_visible(pSet, obj)
    _h.set_index_leaving(pSet, identifier)
    if seen and not _h.set_index_visible(pSet, obj):
        _push(pSet)


def on_removed(pSet, identifier: str, removed) -> None:
    """A removal door popped `identifier` (which held `removed`) from
    `pSet._objects`. Only an entry that is still visible changes the
    contact view (a handler re-added it)."""
    from engine.audio import hum_allocator
    hum_allocator.mark_dirty()  # flag write only: a removed ship stops humming
    seen = _is_contact(removed) and _h.set_index_visible(pSet, removed)
    _h.set_index_remove(pSet, identifier)
    if seen and not _h.set_index_visible(pSet, removed):
        _push(pSet)


def on_reclassified(obj) -> None:
    """`obj.__class__` changed (native_combat.reclassify): its buckets, and
    its ship, rock, planet and sun flags (the native rosters read them)."""
    is_planet = isinstance(obj, _Planet)
    _h.set_index_reclassified(obj, isinstance(obj, _ShipClass),
                              isinstance(obj, _rock_class()), is_planet,
                              is_planet and isinstance(obj, _Sun))


def _delete_me(obj) -> bool:
    """The SetDeleteMe flag as the old per-member deletion pass read it
    (tests/helpers/oracle_host_walks.py): the truth of
    ``__dict__["_delete_me"]`` (never getattr: a TGObject __getattr__ _Stub
    is truthy)."""
    d = getattr(obj, "__dict__", None)
    return False if d is None else bool(d.get("_delete_me", False))


def on_delete_me(obj) -> None:
    """ObjectClass.SetDeleteMe just wrote ``obj._delete_me``: the DeleteMe
    roster's flag (a no-op while no set holds `obj`; the door reads it)."""
    _h.set_index_set_delete_me(obj, _delete_me(obj))


def push_set_order(sets: list) -> None:
    """``App.g_kSetManager._sets`` changed (sets._SetDict): its values, in
    its order, for the native rosters (native App layer Stage 3c, spec
    2026-11-14 section 4.5)."""
    _h.set_index_set_order(sets)


_ROCK = []


def _rock_class():
    """RockClass, imported on first use (engine.rocks.rock imports the ship
    classes, which import the sets)."""
    if not _ROCK:
        from engine.rocks.rock import RockClass
        _ROCK.append(RockClass)
    return _ROCK[0]


def on_target_changed(ship) -> None:
    """`ship._target` just changed (ShipClass.SetTarget, the only writer)."""
    _h.set_index_set_target(ship, target_id(ship._target))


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
    do to a set that may still be alive."""
    if _h.set_index_hide(pSet):
        _push(pSet)


def hide_all_contacts() -> None:
    """hide_contacts for every set the index tracks."""
    for pSet in _h.set_index_hide_all():
        _push(pSet)


def forget_set(pSet) -> None:
    """Forget `pSet` now. Explicit only: a set's death forgets it anyway, and
    forgetting a set that is still alive makes its lists diverge from its
    `_objects`."""
    changed = _h.set_index_hide(pSet)
    _h.set_index_forget_set(pSet)
    if changed:
        _push(pSet)


def reset() -> None:
    """Forget every set. Explicit only: a set's death forgets it anyway."""
    changed = _h.set_index_hide_all()
    _h.set_index_reset()
    for pSet in changed:
        _push(pSet)


def _configure():
    from App import Nebula
    from engine.appc.planet import Planet, Sun
    from engine.appc.ships import ShipClass
    _h.set_index_configure(ShipClass, Nebula)
    return ShipClass, Nebula, Planet, Sun


_ShipClass, _Nebula, _Planet, _Sun = _configure()
