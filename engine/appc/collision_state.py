"""Collision-owned state: the knockback overlay, the SDK's SetCollisionsOn
flag and the EnableCollisionsWith disabled-id set.

These three values live in C++ (native/src/combat/collision_store.h), keyed
by the object's mirror Object handle (``_dauntless_host.handle_of(obj)``) or, for a
debris chunk, by its record's key (``_dauntless_host.chunk_key``: a member
of the native chunk while it is live, C runtime phase 2 Task 12; the record
IS the chunk's pose row since native App layer Stage 11+12 Task C2,
native/src/host/debris_chunks.h).
Everything in the engine reads and writes them through this module.

An object with no key (a duck-typed test double with neither a mirror row
nor a chunk key; a Torpedo, row-less by design, has no collision state)
keeps none (Stage 3e; our design): it reads the defaults (no overlay,
collisions on, no disabled ids) and each write is a refusal, counted
(``refusals()["keyless"]``, 0 in stock play) and logged once, that changes
nothing. Before Stage 3e it kept the values in its own ``__dict__``, where
native_combat._drop handed a dropped row's state back. ``obj.__dict__``
lookups, never getattr: the object's own values only.
"""
from __future__ import annotations

from engine.appc.math import TGPoint3
from engine.appc import native_combat as _nc

_OBJECT = 0
_CHUNK = 1
_EMPTY = frozenset()
_refusals = {"keyless": 0}


def _h():
    return _nc._h


def refusals() -> dict:
    """Writes refused for an object with no key, since the last clear()."""
    return dict(_refusals)


def _refuse(obj, what: str) -> None:
    # Also the C doors' keyless refusal, called by name (collision_doors.h).
    _refusals["keyless"] += 1
    _nc._log_once(("collision_state", "keyless"),
                  "collision state: a %s write on a %s, which has neither a "
                  "mirror row nor a chunk key -- refused, nothing changes "
                  "(refusals keyless)" % (what, type(obj).__name__))


def key_of(obj):
    """(kind, key) of `obj` in the C++ store, or None when it has neither a
    mirror row nor a chunk key."""
    ck = _h().chunk_key(obj)
    if ck is not None:
        return (_CHUNK, ck)
    h = _h().handle_of(obj)
    if h is not None:
        return (_OBJECT, h)
    return None


def overlay(obj):
    """A fresh copy of the overlay, or None if the object never collided."""
    k = key_of(obj)
    if k is None:
        return None
    st = _h().combat_coll_get(*k)
    if not st[0]:
        return None
    return TGPoint3(st[1], st[2], st[3])


def set_overlay(obj, p) -> None:
    k = key_of(obj)
    if k is None:
        _refuse(obj, "overlay")
        return
    if p is None:
        _h().combat_coll_set_overlay(k[0], k[1], False, 0.0, 0.0, 0.0)
    else:
        _h().combat_coll_set_overlay(k[0], k[1], True, p.x, p.y, p.z)


def add_overlay(obj, dx, dy, dz) -> None:
    """overlay += (dx, dy, dz) (x = x + dx), creating a zero overlay first."""
    k = key_of(obj)
    if k is None:
        _refuse(obj, "overlay")
        return
    _h().combat_coll_add_overlay(k[0], k[1], dx, dy, dz)


def collisions_on(obj) -> bool:
    k = key_of(obj)
    if k is None:
        return True
    return bool(_h().combat_coll_get(*k)[4])


# THE SDK DOORS (SetCollisionsOn / EnableCollisionsWith) ARE C (T20 slice
# 20-J, Ruling CPA-83; native/src/host/collision_doors.h): the C writers
# with their C supersede counts. Off the main thread (a mod's own thread is a
# real off-main caller: ruling AB-2 / C-2) each queues FIRST a typed record
# of THE OFF-MAIN QUEUE (native/src/host/offmain_queue.h CollOn / CollWith),
# applied by the main thread's drain unless a main-thread write to the same
# key came since -- never an older value over a newer main write. A write
# on an object with no key is refused through _refuse above. These two names
# are the doors (CC-1 aliases); the DamageableObject methods call the C
# directly.
set_collisions_on = _nc._h.coll_set_collisions_on
set_collision_with = _nc._h.coll_set_collision_with


def disabled_ids(obj) -> frozenset:
    k = key_of(obj)
    if k is None:
        return _EMPTY
    ids = _h().combat_coll_get(*k)[5]
    return frozenset(ids) if ids else _EMPTY


def set_disabled_ids(obj, ids) -> None:
    k = key_of(obj)
    if k is None:
        _refuse(obj, "disabled-ids")
        return
    _h().combat_coll_set_disabled(k[0], k[1], sorted(ids))


def clear() -> None:
    """The collision state and the refusal count. The debris chunks'
    records are the chunk table's (``_dauntless_host.chunks_clear``)."""
    _refusals["keyless"] = 0
    h = _h()
    if h is not None and hasattr(h, "combat_coll_clear"):
        h.combat_coll_clear()
