"""Transient impact-VFX registry.

Per-impact descriptors are added by spawn(...); the native render feed
(native_combat.vfx_feed) draws them each frame. SHIELD severity is filtered
here — the shield bubble splash is handled by the renderer's shield_hit
pass directly and should not also appear as a hit_vfx descriptor.

Descriptor lifetime is per-descriptor: flash-only hits prune at
_FLASH_LIFETIME, while spark-bearing hits live to _SPARK_LIFETIME so they
cover the renderer's longer kSparkLife. Renderer-side fade/size timing is
per-tier and per-sprite (see native/.../hit_vfx_pass.cc).

The table is NATIVE (native/src/host/vfx_tables.h, vfx_bindings.h; native
App layer Stage 9+10 Task D2): ``spawn``, ``update_ages`` and ``reset`` ARE
the C bindings (no Python frame). An entry holds the values as doubles,
copied at spawn, its set by its row handle and its instance as an
InstanceId (anything else is a TypeError). ``snapshot()`` is a readback.

``spawn(position, normal=None, severity=Severity.HULL, *, instance_id=None,
body_point=None, body_normal=None, weapon_kind=1, spark_count=0,
pSet=None)``: `position` a point (.x/.y/.z) in `pSet`'s coordinates (the
struck ship's set; the feed drops a hit outside the viewed frame and
expresses one inside it in the viewed set's coordinates; no set: dropped);
`normal` a unit point or None (mesh trace missed); `severity` Severity
(SHIELD: no-op); the spark fields (spark_count 0 disables the burst):
instance_id the receiving ship's renderer instance (hull anchor),
body_point / body_normal 3-sequences in the ship body frame, weapon_kind
SPARK_KIND_PHASER (0) / _TORPEDO (1) / _ROCK (2).

``Severity`` is re-exported here so call sites that already import from
``hit_vfx`` don't need to learn the new module name.
"""
import _dauntless_host as _h

from engine.appc.hit_feedback import Severity
from engine.appc.math import TGPoint3


# Per-descriptor lifetimes. Flash-only hits (every phaser tick lands one) prune
# quickly so sustained fire doesn't pile up no-op descriptors; descriptors that
# carry a spark burst live long enough for the renderer's kSparkLife (5.0s).
_FLASH_LIFETIME = 0.7  # seconds — covers the renderer flash fade (tier total_life ≤ 0.65s)
_SPARK_LIFETIME = 3.2  # seconds — covers the renderer spark life (kSparkLife = 3.0s)

# The native table ages by these (pushed once; the only home of the numbers).
_h.hit_vfx_configure(_FLASH_LIFETIME, _SPARK_LIFETIME)

spawn = _h.hit_vfx_spawn
#: ``update_ages(dt)``: age every entry by dt; prune those past their
#: per-descriptor lifetime (spark-bearing entries live longer).
update_ages = _h.hit_vfx_update_ages
#: ``reset()``: drop every entry (mission swap, tests).
reset = _h.hit_vfx_reset


def snapshot() -> list[dict]:
    """The table as dicts (a readback, for tests): position (TGPoint3),
    normal (TGPoint3 or None), severity, age, instance_id, body_point,
    body_normal, weapon_kind, spark_count, set."""
    out = []
    for (pos, nrm, sev, age, iid, bp, bn, kind, sparks,
         pset) in _h.hit_vfx_rows():
        out.append({
            "position":    TGPoint3(*pos),
            "normal":      None if nrm is None else TGPoint3(*nrm),
            "severity":    sev,
            "age":         age,
            "instance_id": iid,
            "body_point":  bp,
            "body_normal": bn,
            "weapon_kind": kind,
            "spark_count": sparks,
            "set":         pset,
        })
    return out
