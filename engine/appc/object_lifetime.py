# engine/appc/object_lifetime.py
"""Object lifetime countdown — faithful BC m_lifeTime (+0x14c) timed removal.

A DamageableObject whose SetLifeTime(N) is called with a finite value is
registered here. advance(dt) counts the object's lifetime down every frame and,
when it reaches zero, RETIRES the object: applies its faithful death splash
(BC m_splashDamage) then removes it from the world.

Mission scripts depend on this: E7M1 sets a doomed freighter's lifetime to 4.0
and plays only its own explosion VFX — nothing in the script removes the hull,
so without the engine countdown the wreck would linger forever.

This is a bounded, script-driven subset of the DEFERRED
DamageableObject::update() (DamageableObject.md sec 4.4); the full per-frame
damage-pool servicing is not reconstructed.
"""
import _dauntless_host as _h

# The death walk's Python callouts are installed by ship_death's import
# (death_install) until they are C; the C expiry's retire reaches that walk.
from engine.appc import ship_death as _ship_death  # noqa: F401

# The registry is native (native App layer Stage 9+10 Task C2; spec
# docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.2 "C2
# countdowns"; native/src/host/countdown_walks.h): a C table of the objects
# themselves (not id()), so identity/strong-ref semantics match ship_death /
# warp_core_breach and CPython id-reuse cannot skip a recycled address. The
# walk reads and writes a DamageableObject's life time in its native record
# (objects_native.h; C runtime phase 2 Task 8) and EXPIRES each object that
# runs out in C (native/src/host/death_native.h expire; Ruling OVR-1 slice
# 4b, the deleted `_expire`): nothing for an object already dead
# (`hasattr(obj, "IsDead") and obj.IsDead()`, the C IsDead), else its
# faithful death splash (splash_damage.apply) then ship_death.retire, an
# Exception swallowed as "expire lifetime object". No callout: a patch of
# splash_damage.apply or ship_death.retire changes Python callers only.
#
#   register(obj)  `if obj is None: return`; idempotent by identity -- a
#                  re-issued SetLifeTime just refreshes the object's own
#                  _life_time, not the table
#   advance(dt)    count every registered object's lifetime down by `dt`:
#                  `life` = a DamageableObject's record life time, any
#                  other object's `getattr(obj, "_life_time", None)` (None:
#                  dropped),
#                  `life -= dt`, written back, `life > 0.0` keeps it, else
#                  the expiry; the table walked LIVE (an object registered
#                  by an expiry is visited in the same walk), then only the
#                  survivors kept
#   reset()        clear the registry (mission swap / test teardown)
#   entries()      the registry read back: its objects, in order
register = _h.lifetime_register
advance = _h.lifetime_advance
reset = _h.lifetime_reset
entries = _h.lifetime_entries
