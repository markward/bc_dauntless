"""Collision-owned state: the knockback overlay, the SDK's SetCollisionsOn
flag and the EnableCollisionsWith disabled-id set.

These three values live in C++ (native/src/combat/collision_store.h), keyed
by the object's mirror Object handle (``_dauntless_host.handle_of(obj)``) or, for a
debris chunk, by its ``_ckey`` (its record's key, set while it is live by
``_dauntless_host.chunk_spawn``; the record IS the chunk's pose row since
native App layer Stage 11+12 Task C2, native/src/host/debris_chunks.h).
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

import weakref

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
    _refusals["keyless"] += 1
    _nc._log_once(("collision_state", "keyless"),
                  "collision state: a %s write on a %s, which has neither a "
                  "mirror row nor a chunk key -- refused, nothing changes "
                  "(refusals keyless)" % (what, type(obj).__name__))


def key_of(obj):
    """(kind, key) of `obj` in the C++ store, or None when it has neither a
    mirror row nor a chunk key."""
    d = getattr(obj, "__dict__", None)
    if d is not None:
        ck = d.get("_ckey")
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


# THE SDK DOORS OFF THE MAIN THREAD (native App layer Stage 11+12 Task C1,
# ruling AB-2; our design): the collision walk reads this store with the
# GIL released, and its writers refuse inside a released compute (the
# compute tripwire, host_bindings.cc). SetCollisionsOn and
# EnableCollisionsWith are SDK calls a mod's own thread can make (a real
# off-main caller, as AddSet and SetTriggerType are), so made off the main
# thread they are queued for the main thread's drain
# (native_combat._main_or_queue) and land there, in call order; the
# engine's other writes here run on the main thread.
#
# NEVER AN OLDER VALUE OVER A NEWER MAIN WRITE (_main_or_queue's invariant;
# Track C fix round 1, ruling C-2). Both doors carry their state in their
# arguments (the flag, the peer and enabled), so a plain re-run at the
# drain would land a value queued BEFORE a later main-thread write over it.
# Each key -- an object's flag, an object's pair with one peer id -- counts
# its main-thread writes (_MAIN_WRITES, weakly per object); a queued call
# carries the count it saw when it was queued, and its replay at the drain
# lands only if no main-thread write to that key came since. A queued write
# that lands does not count, so two queued writes land in call order.

_MAIN_WRITES = weakref.WeakKeyDictionary()   # obj -> {key: main writes}
_ON = "on"


def _main_writes(obj, key) -> int:
    try:
        return _MAIN_WRITES.get(obj, {}).get(key, 0)
    except TypeError:               # an object weakref cannot hold
        return 0


def _count_main_write(obj, key) -> None:
    try:
        per = _MAIN_WRITES.setdefault(obj, {})
    except TypeError:
        return
    per[key] = per.get(key, 0) + 1


def set_collisions_on(obj, on) -> None:
    """SetCollisionsOn: the flag (queued off the main thread)."""
    _set_on(obj, on, _main_writes(obj, _ON))


def _write_on(obj, on) -> None:
    k = key_of(obj)
    if k is None:
        _refuse(obj, "SetCollisionsOn")
        return
    _h().combat_coll_set_on(k[0], k[1], bool(on))


def _set_on_at_drain(obj, on, seen) -> None:
    """The queued SetCollisionsOn at the drain: dropped when a main-thread
    write to the flag came after it was queued."""
    if _main_writes(obj, _ON) == seen:
        _write_on(obj, on)


@_nc._main_or_queue("SetCollisionsOn", replay=_set_on_at_drain)
def _set_on(obj, on, _seen) -> None:
    _count_main_write(obj, _ON)
    _write_on(obj, on)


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


def set_collision_with(obj, peer_id, enabled) -> None:
    """EnableCollisionsWith: (re-)enable or disable the pair with `peer_id`
    (queued off the main thread)."""
    _set_with(obj, peer_id, enabled, _main_writes(obj, ("with", peer_id)))


def _write_with(obj, peer_id, enabled) -> None:
    ids = set(disabled_ids(obj))
    if enabled:
        ids.discard(peer_id)
    else:
        ids.add(peer_id)
    set_disabled_ids(obj, ids)


def _set_with_at_drain(obj, peer_id, enabled, seen) -> None:
    """The queued EnableCollisionsWith at the drain: dropped when a
    main-thread write to the same pair came after it was queued."""
    if _main_writes(obj, ("with", peer_id)) == seen:
        _write_with(obj, peer_id, enabled)


@_nc._main_or_queue("EnableCollisionsWith", replay=_set_with_at_drain)
def _set_with(obj, peer_id, enabled, _seen) -> None:
    _count_main_write(obj, ("with", peer_id))
    _write_with(obj, peer_id, enabled)


def clear() -> None:
    """The collision state and the refusal count. The debris chunks'
    records are the chunk table's (``_dauntless_host.chunks_clear``)."""
    _refusals["keyless"] = 0
    h = _h()
    if h is not None and hasattr(h, "combat_coll_clear"):
        h.combat_coll_clear()
