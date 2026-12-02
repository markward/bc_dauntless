"""Rock death (rock-class spec §2): replaces ship_death for rocks.

At 0 HP: death script, ET_OBJECT_EXPLODING at once, pieces out, no splash,
no fireball; ET_OBJECT_DESTROYED fires after 0.5 s (rocks_native.cc
kRockDeathLife; or the lifetime a death script set -- E1M2 sets 0.5 s) and
the rock then leaves its set.
Pieces that are majors are real rocks (ShipClass, the rock flag) added to the parent's set
here; the death VFX is queued for the host (render-side), and every smaller
piece plus seeded gravel becomes the debris of the rock's free minor cloud
(engine.rocks.minors, minor-rocks spec §4): its halo detaches and drifts on.

Removal reuses ship_death.retire, so the ordering is exactly the ship one:
SetDead + ET_OBJECT_DESTROYED while still in the set, then target locks
cleared, then set removal, then ET_DELETE_OBJECT_PUBLIC.
"""
from dataclasses import dataclass

import _dauntless_host as _h

# Cap on the render-side VFX queue (THE DEATH VFX RING, rocks_native.h; read
# at each push). The host drains it every frame; headless nothing does, so a
# long run of rock deaths would grow it for ever. Past the cap the OLDEST
# entries go (a stale burst matters least).
kMaxQueuedSpecs = 256

# The dying rocks are native (native App layer Stage 9+10 Task C2; spec
# docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.2 "C2
# countdowns"; native/src/host/countdown_walks.h): a C table of {rock,
# time_left}, appended by begin(), walked by advance() after the ghosts.
# The ghost pairs are native too (Stage 11+12 Task C3; spec
# docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6.2 C3;
# native/src/host/rock_ghosts.h): a C table of {a, b, time_left}, appended
# by _ghost(), walked first by advance().


@dataclass(frozen=True)
class DeathVfxSpec:
    """One queued death VFX: built by the C break-up through this name (read
    at the call) and pushed onto THE DEATH VFX RING (rocks_native.h)."""
    loc: tuple
    radius_gu: float
    pSet: object


#: `any(e["rock"] is rock for e in <the dying table>)`.
is_dying_rock = _h.rock_death_is_dying
#: The dying table read back: fresh {"rock", "time_left"} dicts, in order.
entries = _h.rock_death_entries
#: (The ghost pair table's readback -- fresh {"a", "b", "time_left"} dicts,
#: in order -- is C only: ghosts_entries.)


#: THE ROCK DEATH (native/src/host/rocks_native.h; T20 slice 20-R2; the
#: deleted Python's answers are recorded test vectors, tests/fixtures/
#: rock_plan_vectors.json.gz): `begin(rock,
#: killer=None)` -- the death script (presentation scope), ET_OBJECT_EXPLODING,
#: collisions off, the lifetime read after the script into the dying table,
#: then the break-up (or, set-less, a warning once per reset()).
begin = _h.rock_death_begin_entry


#: The deleted Python's _strip_inward (rocks_native.h; no Python name now:
#: _dauntless_host.rock_strip_inward(vel, at, centre)): `vel` with its
#: component toward `centre` (seen from `at`) removed, `vel` itself when
#: unchanged. A piece born against an immovable killer must not keep flying
#: into it: its next contact would be lethal too.
#: THE DEBRIS (rocks_native.h; the deleted Python debris_specs' answers are
#: recorded test vectors, tests/fixtures/rock_plan_vectors.json.gz):
#: `debris_specs(name, pieces, at, loc,
#: parent_v, vels, R, centre=None)` -> the dead rock's free-cloud debris
#: (minor-rocks spec §4): every "chunk" piece, then round(debris_gravel_per_gu
#: x R) gravel pieces from a private C generator seeded by crc32(name +
#: "#gravel"), the largest max_debris_per_death kept, largest first.
debris_specs = _h.rock_debris_specs


#: THE BREAK-UP (native/src/host/rocks_native.h; T20 slice 20-R3a; the
#: deleted Python's scenes are recorded test vectors, tests/fixtures/
#: rock_plan_vectors.json.gz) is C, called by
#: the C begin: the VFX queued, the plan, every major piece a real rock
#: (RockClass_Create) added to the parent's set, the group ghosted, then the
#: free minor cloud (minors.register_free_cloud).


#: THE GHOSTING (native/src/host/rock_ghosts.h; T20 slice 20-R3a): mask
#: every pair in `objs` (EnableCollisionsWith both ways, raise-safe per
#: pair), then ghost each (the native table): unmasked by the walk once its
#: contact spheres are clear, or after kGhostMaxTime.
_ghost = _h.rock_death_ghost_body


def advance(dt: float) -> None:
    """The ghost pairs (C, rock_ghosts.h THE WALK), then the dying countdown
    (C, countdown_walks.h). retire() dispatches ET_OBJECT_DESTROYED /
    EXITED_SET / ET_DELETE_OBJECT_PUBLIC synchronously, and a handler may
    kill another rock (begin() appends): the countdown walks a SNAPSHOT,
    `time_left -= dt`, each rock at `<= 0.0` dropped and, unless a mission
    removed it first (no containing set) or object_lifetime already retired
    it (dead: a death script's SetLifeTime also registers the rock there),
    ship_death.retire's C body (a direct C call: Ruling OVR-1 slice 4b);
    then only what it processed is removed, by identity."""
    _h.ghosts_advance(dt)
    _h.rock_death_advance(dt)


#: THE DEATH VFX RING (native/src/host/rocks_native.h; T20 slice 20-R3b):
#: every queued DeathVfxSpec, oldest first, the ring emptied.
drain_death_vfx = _h.rock_death_drain_vfx


def reset() -> None:
    # The dying table, the set-less warning and THE DEATH VFX RING.
    _h.rock_death_reset()
    _h.ghosts_clear()

