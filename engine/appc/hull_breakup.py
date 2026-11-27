"""After plating wear lands: did it cut a piece off, and if so, what comes off.

The single hook for every wear site (combat in hull_wear, the AddDamage /
death-cascade and warp-core records in visible_damage and warp_core_breach,
internal_blast), so weapons, collisions and deaths all sever the same way.
Spec: docs/superpowers/specs/2026-09-11-breakable-hull-components-design.md
(the original carve-driven design) and the layered hull damage specs.

`after_wear` asks the native side (`host_io.hull_split_parts`) to break off
every PIECE the wear has cut from the main body -- the structure parts that
leave together, as one chunk (Ruling 4) -- hiding them on the parent and
instancing a chunk that draws only them. The check is not free, so it is
throttled per ship to `kBreakupCheckInterval`: wear that lands inside the
window marks the ship *pending* rather than being dropped, and `drain()`,
called once per frame from host_loop, runs the deferred check as soon as the
window has elapsed. A sever detected half a second late is invisible.

The native check itself runs on a worker (final review Ruling 10): the first
call queues it and answers None, and the ship is then *awaiting*. `drain()`
polls an awaiting ship EVERY frame -- a poll of an unfinished job is one
future check, and the job is applied only if the ship's damage has not moved
since it was queued, so a poll held back to the 0.5 s window would find the
damage moved under steady fire and never apply. The window still spaces the
checks the WEAR asks for.

Rocks never sever this way (they crumble: engine.rocks.death), and an
articulated ship's parts leave through part_severance instead.
"""
import _dauntless_host as _h

# THE RULES ARE C (C runtime phase 2 Task 12 slice 3d; native/src/host/
# breakup_native.h THE BREAKUP), each the deleted Python body statement for
# statement, in its order; Python callers keep these names. The state (the
# per-ship throttle, the pending and awaiting ships, the per-ship split
# guard, the per-iid part labels) is C-held: `_h.breakup_state()` is its
# TEST-ONLY readback, `reset()` empties it.
#
# after_wear(ship, iid, ship_instances=None, now=None): [] for a None iid,
#   a ship damage_geometry.breakables_allowed_for refuses (the global flag,
#   a hull larger than a Galor), a rock (rocks crumble: engine.rocks.death)
#   or a rigged ship (articulation: its parts leave through part_severance,
#   or the same nacelle would sever twice). Inside the ship's throttle
#   window (kBreakupCheckInterval, game time from damage_decals) the wear
#   is marked pending; else the check. Returns the DebrisChunks this call
#   spawned: in the running game the first answer is the worker's None, so
#   spawns arrive through drain().
# drain(now=None): per frame, every awaiting native check is collected,
#   then every pending ship whose window has elapsed is checked.
# The check: host_io.hull_split_parts(iid) (None = still on its worker:
#   the ship awaits and drain() polls it EVERY frame; an Exception is
#   swallowed); a part already reported for (ship, iid) never spawns or
#   kills twice (its orphaned chunk instance is destroyed: no body will own
#   it); per fresh piece the subsystems whose mount left with it are
#   destroyed through SetCondition(0.0) (the native condition chain, the
#   destroyed-event source) -- by the mount's voxel label when it has one,
#   else the piece's bounds -- the particle controllers on it stop, then a
#   chunk (debris_chunk.spawn) or, for a sub-floor piece with no instance,
#   the breach burst (host_io.breach_burst).
# part_at_rest_point(ship, iid, point): the structure part whose voxel holds
#   an AUTHORED body-frame point (SHIP units, scaled by the hull's
#   GetScale()), or -1: the one test subsystem kill, emitter silencing and
#   host_loop._part_pose_at's lights share.
# severed_mask(iid): the severed structure parts' bitmask, 0 when none, a
#   stale id or no binding (never raises out of the frame).
# on_severed_part(ship, iid, point, mask=None): whether an authored point
#   sits on a part that broke off; each point is labelled once per mask
#   (a failed lookup is asked again next time).
# forget_instance(iid): drop iid's cached labels (a recycled id starts
#   clean). reset(): the mission swap.
kBreakupCheckInterval = _h.BREAKUP_CHECK_INTERVAL   # s; the full BFS is the worst case
after_wear = _h.breakup_after_wear
drain = _h.breakup_drain
reset = _h.breakup_reset
forget_instance = _h.breakup_forget_instance
part_at_rest_point = _h.breakup_part_at_rest_point
severed_mask = _h.breakup_severed_mask
on_severed_part = _h.breakup_on_severed_part
