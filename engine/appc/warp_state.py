"""Ship-level warp-state facade over WarpEngineSubsystem's WES_* machine.

BC's canonical "is this ship warping?" test is
`GetWarpEngineSubsystem().GetWarpState() != WES_NOT_WARPING` — the same test
its own scripts make (WarpSequence.py:638, HelmMenuHandlers.py:2465,
ConditionInRange.py:209). Every engine read/write of that state goes through
this module so the stub guards live in one place.

THE GUARD THAT MATTERS: is_ship_warping() is isinstance(ShipClass)-checked.
A Planet has no GetWarpEngineSubsystem of its own, but it is a BC name, so
the class carries an explicit stub (engine/core/app_surface.py, Stage 4d)
that returns a truthy _Stub when called, and `_Stub != WES_NOT_WARPING` is
True (App.py:1955) — duck-typing here would mark every planet, moon and sun in
the game as warping, and (via collisions._collisions_enabled) make them all
non-collidable.

Spec: docs/superpowers/specs/2026-07-13-warp-collision-suppression-design.md
"""

from engine.appc.subsystems import WarpEngineSubsystem
from engine.appc.ships import ShipClass

# The ship-level state and the flythrough registry are C (C runtime phase 2
# Task 15 fix round 1; native/src/host/travel_native.h): the state is the
# warp engine's kind record, read and written by its C functions; the
# registry -- the ships the timed flythrough warp is flying, a LIST in
# registration order (the SDK's Warp AI/action can warp an NPC out through
# the same entry point while the player's own flythrough is mid-align, so
# more than one ship can be registered; C-1 in
# docs/superpowers/sdd/final-review-findings.md) -- is a native list of the
# ships, identity-checked. It only guarantees the flythrough's warp state
# cannot leak: the host loop syncs it to WES_NOT_WARPING once the warp
# animator goes inactive.
import _dauntless_host as _h


# Warp-in slide distance is scaled by ship radius, but ships report
# GetRadius() == 0 until realised. The host installs a seeder that loads the
# model; tests/headless fall back to the "fallback_radius_gu" dial.
_radius_seeder = None


def set_radius_seeder(fn) -> None:
    global _radius_seeder
    _radius_seeder = fn


def warp_in_radius(ship) -> float:
    r = ship.GetRadius()
    if r > 0.0:
        return r
    if _radius_seeder is not None:
        try:
            _radius_seeder(ship)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("warp-in radius seeder failed")
        r = ship.GetRadius()
        if r > 0.0:
            return r
    from engine.appc import warp_in_dials
    return warp_in_dials.get("fallback_radius_gu")


#: The ship's warp state; WES_NOT_WARPING when it has no warp subsystem.
get_state = _h.warp_get_state
#: Set the ship's warp state (SetWarpState's body). No-op when it has no
#: warp subsystem.
set_state = _h.warp_set_state
#: True only for a ShipClass whose warp state is not WES_NOT_WARPING.
#: isinstance-guarded on purpose (the module docstring): never a probe.
is_ship_warping = _h.warp_is_ship_warping
#: True while `ship`'s warp engine slides it onto its warp-in placement.
is_arriving = _h.warp_is_arriving


def tick_warp_states(dt: float) -> None:
    """Advance every ship's warp-in slide, then its pending dewarp transition
    (see WarpEngineSubsystem.TransitionToState). Runs on GAME time inside
    GameLoop.tick, before ship motion -- so it is frozen under pause, the
    headless harness drives it too, and (the host runs the sim ticks before
    collisions.tick_collisions) a dewarp that completes this frame is
    collidable this frame rather than next.

    NATIVE (native App layer Stage 4d Task 5, spec 2026-11-16-native-app-
    stage4d-main section 2.5; our design): ``combat_warp_states_step`` runs
    warp_in_step.h per ship of the native ``warp_active`` roster (the ships
    whose warp engine's row holds a slide or a transition, in iter_ships'
    order, multiplicity kept), committed to the rows and the transform
    store: no Python runs per ship. Its own stage, NOT kernel M's motion
    stage: shuttles, wings and the warp-in flash read the arrival before
    motion runs. Refusals are counted in native_motion.counts()
    ["warp_refusals"] (R4, R5). The Python bodies it replaced are deleted;
    their runs are recorded test vectors (tests/fixtures/
    environment_step_vectors.json.gz)."""
    from engine.appc import native_motion
    native_motion.warp_states_step(dt)


#: Register a ship the timed flythrough warp is flying (identity-checked:
#: twice is a no-op; a second, different ship does not evict the first).
begin_flythrough = _h.warp_begin_flythrough
#: The most-recently-registered flythrough ship, or None.
flythrough_ship = _h.warp_flythrough_ship
#: Every ship currently registered (a new list).
flythrough_ships = _h.warp_flythrough_ships
#: Whether `ship` (identity) is registered.
is_flythrough = _h.warp_is_flythrough
#: Clear a flythrough ship's warp state and drop its registration; with no
#: argument, every registered ship (the warp animator is a singleton).
end_flythrough = _h.warp_end_flythrough
#: Leak guard: once the warp animator is inactive, release every ship.
sync_flythrough = _h.warp_sync_flythrough
#: Drop every registration without touching any ship (mission swap).
reset = _h.warp_flythrough_reset
