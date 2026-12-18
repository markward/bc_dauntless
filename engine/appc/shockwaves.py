# engine/appc/shockwaves.py
"""Warp-core breach shockwave registry.

A transient, age-driven world-VFX registry beside engine/appc/hit_vfx.py.
A warp-core breach's detonation spawns one shockwave at the warp core's world
position; host_loop ages the registry each tick and the native render feed
(native_combat.vfx_feed) draws it. The native ShockwavePass draws a
camera-facing ring + core flash whose size/animation derive from
(max_radius, age, lifetime).

The table is NATIVE (native/src/host/vfx_tables.h, vfx_bindings.h; native
App layer Stage 9+10 Task D2): ``spawn``, ``advance`` and ``reset`` ARE the
C bindings. ``spawn(center_world, max_radius_gu, lifetime, pSet=None,
tint=None)``: `center_world` a point (.x/.y/.z) or 3-tuple in `pSet`'s
coordinates (the breaching ship's set; the feed drops a shockwave outside
the viewed frame; None: in no frame, not drawn); `tint` (r, g, b)
multiplies the ring colour, white = today's look (spec 2026-10-16 §7.5).

See docs/superpowers/specs/2026-06-20-warp-core-breach-shockwave-design.md.
"""
import _dauntless_host as _h

SHOCKWAVE_LIFETIME = 1.4   # seconds — total ring/flash lifetime (was 0.7;
                           # doubled to run the expansion at ~50% speed)

spawn = _h.shockwaves_spawn
#: ``advance(dt)``: age every shockwave by dt; drop those at their lifetime.
advance = _h.shockwaves_advance
#: ``reset()``: clear the registry (mission swap / test teardown).
reset = _h.shockwaves_reset


def render_data() -> list:
    """The table as dicts (a readback, for tests): world_center (set-local),
    set, max_radius, age, lifetime, tint."""
    return [
        {"world_center": c, "set": s, "max_radius": r, "age": a,
         "lifetime": life, "tint": tint}
        for c, s, r, a, life, tint in _h.shockwaves_rows()
    ]
