"""Does a major rock block the line of sight from A to B?
(sensor continuity/occlusion spec, roadmap decision 7)

A major rock is a rock (the rock flag) in A's set whose SCALED radius
(rocks.rock.effective_radius, which also falls back to the hull radius
when a headless rock's base radius is 0) is at least the `min_blocker_radius_gu` dial. The test is the
segment between the two centres against each rock's sphere; A and B are never
their own occluders. A rock whose sphere contains the observer's centre or the
target's centre does not occlude that pair either: that ship is BESIDE the
rock, not behind it (final review fix 1 -- the segment would otherwise start
inside the sphere and every direction would read blocked). Planets, suns,
ships and minor/near-band rocks never occlude; fields between ships never
occlude.

Cost: can_detect has a dozen callers, some per frame and per torpedo, so
answers are cached per set, per (A, B), for the current game time, and each
set's list of major rocks is cached per game time AND per bucket size -- a rock
added or removed within the same tick (tests, spawns, breakups) changes the
bucket size and invalidates it. Both caches are keyed per set (final review fix
5), so callers alternating between sets in one tick do not thrash each other.
Never raises: a failure answers "not blocked" and is logged.

`begin_tick(now_gt)` (controller ruling) records the sensor manager's own
tick time and folds it into BOTH cache signatures alongside App's game time.
Production already advances App's game time every sim tick, so this changes
no observable behaviour there -- but tests/integration drive
`sensor_contacts.tick(player, now_gt)` (which calls `begin_tick` first thing;
see Task 4) with a STATIC App game time while moving rocks or ships between
ticks, and App time alone would then never invalidate either cache on a move.

ONE IMPLEMENTATION, in C (C runtime phase 2 Task 20, slice 20k-c): `blocked`,
`begin_tick` and `reset` ARE C entry points (native/src/host/
sensor_queries.h) over the kernel's rule and its two caches
(native/src/combat/src/sensor_detect.cc `occ_blocked`), bound below under
their old names. There is no Python copy (the deleted one's answers are
recorded test vectors, tests/fixtures/sensor_vectors.json.gz). A pair with an object
that has no mirror row, or one the kernel cannot answer, is a counted refusal
(sensor_detection.counts()): not blocked.

Gated by a module flag, DEFAULT ON: `enabled()`/`set_enabled()`. Shipped Off
during sub-project 2 and flipped On when it finished -- Mark 2026-10-06. The
developer-only switch lives at Developer Options -> Combat ->
"Sensor Occlusion" (`engine/ui/developer_options_panel.py`). `blocked()`
returns False immediately when disabled, before any cache work. The kernel
reads the flag through native_combat's globals push (`_push_native`).
"""
import _dauntless_host as _h

# On by default since sub-project 2 finished -- Mark 2026-10-06.
DEFAULT_ENABLED = True

_enabled = DEFAULT_ENABLED


def enabled() -> bool:
    return _enabled


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)
    _push_native()


def reset_enabled() -> None:
    """Restores the flag to DEFAULT_ENABLED. Separate from reset() -- this is
    a player/dev setting for the session, not per-tick cache state, so it is
    never cleared on mission swap; only tests (and a dev re-launch) call this."""
    global _enabled
    _enabled = DEFAULT_ENABLED
    _push_native()


def _push_native() -> None:
    """The native combat mirror holds the flag can_detect reads."""
    from engine.appc import native_combat
    native_combat.push_globals()


# begin_tick(now_gt): record the manager's own tick time for this tick. See
# the module docstring for why it is folded into the cache signatures rather
# than relying on App's game time alone.
begin_tick = _h.sensor_begin_tick

# reset(): both caches and the tick time (mission swap; the per-test reset).
reset = _h.sensor_occ_reset

# blocked(observer, target) -> bool: a major rock is on the pair's line of
# sight. False immediately when the flag is off, before any cache work.
blocked = _h.sensor_blocked
