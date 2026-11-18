"""Collision-owned state: the knockback overlay, the SDK's SetCollisionsOn
flag and the EnableCollisionsWith disabled-id set.

These three values live in C++ (native/src/combat/collision_store.h), keyed
by the object's mirror Object handle (``obj.__dict__["_nslot"]``) or, for a
debris chunk, by its ``_ckey``. Everything in the engine reads and writes
them through this module.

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
    _refusals["keyless"] += 1
    _nc._log_once(("collision_state", "keyless"),
                  "collision state: a %s write on a %s, which has neither a "
                  "mirror row nor a chunk key -- refused, nothing changes "
                  "(refusals keyless)" % (what, type(obj).__name__))


def key_of(obj):
    """(kind, key) of `obj` in the C++ store, or None when it has neither a
    mirror row nor a chunk key."""
    d = getattr(obj, "__dict__", None)
    if d is None:
        return None
    ck = d.get("_ckey")
    if ck is not None:
        return (_CHUNK, ck)
    h = d.get("_nslot")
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


def set_collisions_on(obj, on) -> None:
    k = key_of(obj)
    if k is None:
        _refuse(obj, "SetCollisionsOn")
        return
    _h().combat_coll_set_on(k[0], k[1], bool(on))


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
    """EnableCollisionsWith: (re-)enable or disable the pair with `peer_id`."""
    ids = set(disabled_ids(obj))
    if enabled:
        ids.discard(peer_id)
    else:
        ids.add(peer_id)
    set_disabled_ids(obj, ids)


def register_chunk(chunk) -> None:
    chunk.__dict__["_ckey"] = _h().combat_coll_chunk_add()


def push_chunk(chunk) -> None:
    """Push `chunk`'s pose row (what the native collision step reads of a
    DebrisChunk: GetWorldLocation, GetWorldRotation row-major, GetVelocity,
    the body-frame _current_angular_velocity or None, GetMass, GetRadius,
    GetScale, GetObjID and its set's mirror handle, -1 for none)."""
    ck = chunk.__dict__.get("_ckey")
    if ck is None:
        return
    loc, vel = chunk._loc, chunk._vel
    cav = chunk._current_angular_velocity
    s = chunk.__dict__.get("_containing_set")  # owned-guard: DebrisChunk, no ObjectClass
    sh = s.__dict__.get("_nslot", -1) if s is not None else -1
    _h().combat_coll_chunk_push(
        ck, (loc.x, loc.y, loc.z), chunk._rot.as_tuple(),
        (vel.x, vel.y, vel.z),
        None if cav is None else (cav.x, cav.y, cav.z),
        chunk.mass, chunk.radius, chunk.scale, chunk._obj_id, sh)


def release_chunk(chunk) -> None:
    ck = chunk.__dict__.get("_ckey")
    if ck is not None:
        _h().combat_coll_forget(_CHUNK, ck)
        # Drop the key too: a later ASK re-push (or an overlay write) must
        # not recreate a store entry nothing will ever forget.
        chunk.__dict__.pop("_ckey", None)


def clear() -> None:
    _refusals["keyless"] = 0
    h = _h()
    if h is not None and hasattr(h, "combat_coll_clear"):
        h.combat_coll_clear()
