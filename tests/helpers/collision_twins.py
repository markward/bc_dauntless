"""Collision helpers the tests use and no engine code calls (moved out of
engine/appc/collisions.py and engine/appc/collision_state.py in hygiene
Task 5, unchanged).

* `collisions_enabled` is the Python reference of the native collision
  step's two gates (native/src/combat/src/collision_step.cc: the
  collisions-on flag and not warping).
* `set_overlay` writes an object's collision overlay outright (the store
  writer production never needed: it only adds to one,
  collision_state.add_overlay).
"""
import _dauntless_host as _h

from engine.appc import collision_state
from engine.appc.warp_state import is_ship_warping


def collisions_enabled(obj):
    """Whether this object takes part in collision resolution.

    Two independent gates, which COMPOSE (neither overrides the other):

    1. The SDK's per-object DamageableObject.SetCollisionsOn flag; default True.
       Read through collision_state.collisions_on, which owns the flag
       (default True, also for objects that never had it set, e.g. Planet).

    2. Engine warp suppression: a ship in warp is non-collidable. Our flythrough
       flies the ship through populated sets at 100x max speed, where a contact
       is instantly lethal (_ke_damage is quadratic in closing speed) and the
       sphere broadphase can tunnel clean through a hull. BC never had this
       problem — it teleports the warping ship into an isolated warp set — so
       suppression restores BC's outcome, not a new behaviour.
       warp_state.is_ship_warping is isinstance(ShipClass)-guarded: do not
       inline it as a getattr probe, or every planet becomes non-collidable.
    """
    if not collision_state.collisions_on(obj):
        return False
    return not is_ship_warping(obj)


def set_overlay(obj, p) -> None:
    """Set `obj`'s overlay to TGPoint3 `p` (None: no overlay); an object
    with no key is THE KEYLESS REFUSAL (collision_doors.h)."""
    k = collision_state.key_of(obj)
    if k is None:
        _h.coll_refuse_keyless(obj, "overlay")
        return
    if p is None:
        _h.combat_coll_set_overlay(k[0], k[1], False, 0.0, 0.0, 0.0)
    else:
        _h.combat_coll_set_overlay(k[0], k[1], True, p.x, p.y, p.z)
