"""Ships and nebulae by the set that contains them — the contact view of the
native set index.

There is ONE set index (engine/appc/set_index.py, native/src/combat/): the
same native door call that writes a SetClass's `_objects` writes it, slot
for slot (native App layer Stage 7d), and it answers both
`GetClassObjectList` and this contact view. This module is a thin reader over
it; it stores nothing. (It used to keep its own per-set buckets, kept in step
by a second pair of calls beside the index's, which is how the two could
drift.)

The view holds what EXISTS. It is observer-independent by construction: AI
ships and the player ask the same question, and the target, hail and scan lists
all read it. Anything observer-relative (range, cloak, nebula concealment) is
computed at read time by engine.appc.perception, never stored.

Only membership is held. Authored flags (IsTargetable / IsHailable /
IsScannable), alive-or-dead, and positions are read through to the object at
query time. Copying them would mean a write per change — and for positions, a
write per ship per frame — with a stale contact on any missed write, which is
the exact failure this index exists to remove.

What the view is: the DISTINCT `ShipClass` (or `Nebula`) members of the set,
in first-entry order, whose entry is not LEAVING. A removal door marks the
entry LEAVING before it runs its handlers, so the view stops listing the
object before any handler runs, while `GetClassObjectList` keeps listing it
until the pop (SDK ConditionIncomingTorps reads it during an exit broadcast).
The view is observer-independent and keyed by the SetClass OBJECT, not its
name: QuickBattle renames a set in place when reloading a region
(QuickBattle.py:2678 appends "Dupe").

Whenever a set's MEMBERSHIP (visibility) changes, the membership door (or
hide) that changed it writes the set's ship and nebula ids into the native combat mirror
itself (set_index_bindings.cc si::write_contacts; native App layer Stage 7d,
spec 2026-11-18 section 2.3), in the view's order at that moment (occlusion
iterates it). A change of ORDER alone, with every member still visible,
writes no row, so the row can keep an old order (the stale-order family:
spec section 10, follow-up for Mark). Off the main thread it writes
nothing and the write is recorded natively for the main thread's drain
(set_index._defer; offmain_queue.h SetContacts).

This view's correctness rests on one fact: SetClass.AddObjectToSet /
RemoveObjectFromSet / DeleteObjectFromSet (engine/appc/sets.py) are the ONLY
writers of a set's `_objects`, and each is ONE native call that writes the
dict and the index together (Stage 7d), so there is no second write to
miss. `_objects` is a read-only `_h.SetMembers` (every Python mutator
raises), and the writer guard in tests/unit/test_set_index.py catches a
`dict.__setitem__` bypass or a rebinding. Three call sites still bypass
the view and read the set's members directly instead of `nebulae_in` —
host_loop.py (nebula rendering, twice, `GetClassObjectList(App.CT_NEBULA)`)
and the native nebula tracker (native/src/combat nebula_track.h, the set
index's members) — so they agree with it only because that invariant holds. A second write path into `_objects` would desync
**sensors**, which read this view via `concealment_at`, from the
**renderer**, which still scans the set, with no exception on either side.

`reset()` and `forget_set(pSet)` HIDE rather than forget: the sets may still
be alive (a mission swap clears the view before the swap tears the sets down),
so their class lists and counts must keep matching `_objects`. A hidden set
shows a member again as soon as it is added.

Three deliberate differences from the old private buckets, each a drift
from the dict there: an identifier overwritten with another ship drops the old
ship from the view (it stayed listed forever); an object still present under a
second identifier stays listed when one of its entries is removed (one removal
dropped it); and after a hide (`reset` / `forget_set`), a hidden entry shown
again by an overwrite takes its ORIGINAL slot position, as the dict keeps it,
where the old buckets appended it at the end (hide; add X new; re-add Y under
its old name: the view is (Y, X), the old buckets gave (X, Y)). All three are
pinned in tests/unit/test_set_index.py (`test_drift_case_*`).
"""
from __future__ import annotations

from engine.appc import set_index


def ships_in(pSet) -> tuple:
    """Ships currently in *pSet*, in first-entry order. Empty for an unknown
    set."""
    return set_index.ships_in(pSet)


def ship_positions_in(pSet) -> tuple:
    """(ship, (x, y, z)) for every ship in *pSet*, same order as ships_in.

    Every listed ship is a ShipClass, so every one carries a transform-store
    handle. This still reads positions through to the object at query time,
    per the module docstring above — the only change is one bulk
    transform-store call for the whole set instead of one per ship, for
    callers that walk every ship in a set once per call.

    `perception.perceived_by` was that caller; it is C since T19b part B
    slice S5 and reads the same ships and store positions itself
    (native/src/host/perception_native.h), so no production code calls this
    any more: it serves tests and the frozen reference Python."""
    from engine.appc.transform_store import NativeTransformStore, get_store
    store = get_store()
    if type(store) is NativeTransformStore:
        return set_index.ship_positions_in(pSet)
    ships = ships_in(pSet)
    if not ships:
        return ()
    return tuple(zip(ships, store.get_positions([s._xform for s in ships])))


def nebulae_in(pSet) -> tuple:
    """Nebulae currently in *pSet*, in first-entry order. Empty for an
    unknown set or a set with none."""
    return set_index.nebulae_in(pSet)


def sets_holding(obj) -> list:
    """Every set whose ship or nebula view lists *obj*. For native_combat,
    when *obj*'s mirror row is dropped."""
    if not set_index._is_contact(obj):
        return []
    return set_index.sets_holding(obj)


def reset() -> None:
    """Empty every set's view. Called on mission swap and between tests."""
    set_index.hide_all_contacts()


def forget_set(pSet) -> None:
    """Empty *pSet*'s view -- a set deleted by a carry-over mission change
    (engine.core.mission_change), whose kept sets keep theirs."""
    set_index.hide_contacts(pSet)
