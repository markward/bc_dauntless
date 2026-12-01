"""The Tau Ceti shuttle service: ten Federation shuttles between Starbase 12
and the Dry Docks.

A shuttle is a record, not a world object, while it is docked: it is in no set
and costs nothing. `_launch` puts it into the Starbase 12 set at the bay's
"Docking Exit Start"; `_dock` takes it out again. The service runs in every
game mode, belongs to no mission group, and pauses (every shuttle docked,
timers frozen) while the player is in another system or an excluded mission
is current (_EXCLUDED_MISSIONS, controller ruling R9: E8M2). Away rule: only
a player in a system other than Tau Ceti pauses it; no live player, or the
player in the warp transit set, leaves it exactly as it is. Docking a shuttle
stops any NPC warp it is flying (a flythrough would otherwise drop it into
its destination later), and reset() takes every ship it still has out of the
world.

Each flying phase is one leg: `_enter` sets the phase and hands the ship the
leg's AI (`_give_ai`); a leg ends when that AI reports done (the AI driver
clears a finished tree) or the leg's own completion test holds. The Starbase
12 legs:

- UNDOCKING: BC's AI.Compound.UndockFromStarbase, then out along the bay axis
  to a clearance point beyond "Docking Exit End". Pushed out of the bay by
  BC's player docking, or the bay taken by the player: DEPARTING at once,
  collisions with the station off until clear of it.
- DEPARTING: intercept to the shuttle's own lane point.
- WARPING_OUT: BC's Warp to its own Dry Docks lane point; done once in
  DryDock and out of warp.
- APPROACHING: intercept to its own point round a clearance point outside
  the bay mouth; it holds there while the bay is taken.
- ENTERING: FollowWaypoints to that clearance point on the bay axis, then
  "Docking Entry" -> "Docking Entry End" (built the way
  DockWithStarbase.MakeWaypoints builds them), then docked.
- WAITING: Starbase 12 missing or dead; hold at its lane point until it is
  back.

One shuttle in the bay at a time: none launches or enters while another is
UNDOCKING or ENTERING, or while the player docks, is docked or undocks.
Arrivals first: a due shuttle stays docked while another holds outside the
bay. First come, first served: held arrivals enter in the order they began
holding (`held_seq`), whatever their order in the roster, and an arrival
whose approach ends while another holds joins the queue behind it. While
the bay is the player's, the service's shuttles are kept out of BC's
docking restore record (DockWithStarbase.g_kRestoreTranslateDict), which
would otherwise teleport them back into the bay when the player undocks.
Every shuttle has its own point (a 50 GU ring, ten points 31 GU apart) round
each region's lane point, where it arrives, departs and holds, and its own
holding point round the bay's clearance point, so two shuttles never share a
spot even once the one-a-minute stagger has drifted.

Collisions with Starbase 12 are off on the bay legs (UNDOCKING, ENTERING) and
back on after. AI.Compound.DockWithStarbase itself is never used: it takes
the player's camera and starts a cutscene.

The Dry Docks legs:

- TO_DOCK: intercept to a random standing dry dock ("Dry Dock", "Dry Dock2",
  "Dry Dock3"; the service's own Random) with a free orbit, among those the
  fewest other shuttles are bound for, stopping at the orbit's outer edge.
  No dock with a free orbit: hold at its own Dry Docks lane point.
- CIRCLING: BC's CircleObject round it, left side in, on its own orbit band
  (at half speed until it is side-on: _SETTLE_CIRCLE_SPEED), until the
  dock -> shuttle direction has turned CIRCLES full turns (real motion only)
  and it is the outermost shuttle there; else whole turns more.
- LEAVING_DOCKS: intercept to its own Dry Docks lane point.
- WARPING_BACK: BC's Warp to its own Starbase 12 lane point; done once in
  Starbase12 and out of warp, then APPROACHING.

Orbit bands come from the dock layout (controller ruling R7), not from the
plan's 40 / 60 GU floors, which it supersedes: Dry Dock and Dry Dock3 are 89
GU apart, so orbits that wide would cross. See _ORBIT_FLOOR_GU. Orbits fill
outwards and empty inwards, one shuttle flying in or out per dock at a time,
so no shuttle crosses another's orbit.

The chosen dock destroyed or gone on TO_DOCK or CIRCLING: choose again;
none standing: LEAVING_DOCKS.

Obstacle avoidance (controller ruling R10): the open-space legs and holds
(DEPARTING, TO_DOCK, LEAVING_DOCKS, APPROACHING, WAITING, the lane and
approach holds) run inside BC's AvoidObstacles preprocessor (`_avoiding`),
as the SDK's own compound AIs do; the engine has no other avoidance. The bay
legs (UNDOCKING, ENTERING) and CIRCLING are not wrapped, so avoidance never
pushes a shuttle off its circle or out of the bay. Where a wrapped leg flies
at its own target station, that station is out of the scan through the
per-pair collision mask the preprocessor reads: the dry dock on TO_DOCK (kept
through CIRCLING, lifted for LEAVING_DOCKS). Avoidance runs nowhere during an
in-system warp (BC skips it there). The docks and the Station are otherwise
cleared by route geometry, measured against today's layout
(home_stations.json): a change to where the Dry Docks stations stand must be
re-measured.

Losses: a shuttle whose ship dies (ship_lifecycle "destroyed") is LOST until
reset() (a mission change) and recorded as a `Loss` (`losses()`), with the
name of whoever fired the blow that started its death. A Quick Battle is a
simulation (`install(qb)`): a loss during it is never recorded, and when it
ends every shuttle it damaged or destroyed is DOCKED again, wherever it was,
with a fresh ship at its next launch. A set rebuilt (`on_region_built`) or
deleted outright docks only the shuttles that were in it.

The record, the module state, the service's own random stream, the
constants and the geometry / bay-point helpers are C (C runtime phase 2 T19b
S7a: native/src/host/shuttle_native.{h,cc}, whose header states the rules),
and so are the Starbase 12 half: launch, dock, the bay legs, the AI
builders and the bay queue (S7b), and the Dry Docks half with the phase
dispatch, `_enter` and the checks (S7c), and the frame: tick, the step,
park, presence, the bay owner, reset and the lifecycle, the Quick Battle
start and end (S7d); the names below bind them. A C helper calling another
calls its C body. Python keeps this docstring (the authority), `Phase`,
`Loss`, the `_ShuttleOwner` shell and the Quick Battle wrappers.
"""
from __future__ import annotations

import enum
import logging
from dataclasses import dataclass

import _dauntless_host as _h

from engine.appc import ship_lifecycle
from engine.systems import owners

_log = logging.getLogger(__name__)

# The constants are C's (shuttle_native.cc, each documented there: their one
# source, D7-3); these names bind the ones Python code or a test reads (the
# lane, ring, clearance and orbit-band distances are read only by C).
_C = _h.shuttle_constants()
COUNT = _C["COUNT"]
DOCK_S = _C["DOCK_S"]
CIRCLES = _C["CIRCLES"]
LANE_NAME = _C["LANE_NAME"]
OWNER_NAME = _C["OWNER_NAME"]
SCRIPT = _C["SCRIPT"]
SYSTEM_ID = _C["SYSTEM_ID"]
HOME_SET = _C["HOME_SET"]
FAR_SET = _C["FAR_SET"]
_ANCHORS = _C["_ANCHORS"]
_STAGGER_S = _C["_STAGGER_S"]
_POINT_GU = _C["_POINT_GU"]
_IN_SYSTEM_WARP_GU = _C["_IN_SYSTEM_WARP_GU"]
_EXIT_POINT = _C["_EXIT_POINT"]
_APPROACH_POINT = _C["_APPROACH_POINT"]
_ENTRY = _C["_ENTRY"]
_ENTRY_END = _C["_ENTRY_END"]
_PUSHED_GU = _C["_PUSHED_GU"]
_STATION_CLEAR_GU = _C["_STATION_CLEAR_GU"]
_ROUND_POINT = _C["_ROUND_POINT"]
_ROUND_MARGIN_GU = _C["_ROUND_MARGIN_GU"]
_DOCKED_GU = _C["_DOCKED_GU"]
_BAY_NEAR_GU = _C["_BAY_NEAR_GU"]
_BAY_AI_MODULES = _C["_BAY_AI_MODULES"]
_DRY_DOCKS = _C["_DRY_DOCKS"]
_SETTLE_CIRCLE_SPEED = _C["_SETTLE_CIRCLE_SPEED"]
_SETTLE_RAD = _C["_SETTLE_RAD"]
_DOCK_CLEAR_GU = _C["_DOCK_CLEAR_GU"]
_EXCLUDED_MISSIONS = _C["_EXCLUDED_MISSIONS"]
_TICK_ERRORS_MAX = _C["_TICK_ERRORS_MAX"]
_DAMAGE_TOLERANCE = _C["_DAMAGE_TOLERANCE"]
del _C


class Phase(enum.Enum):
    DOCKED = 1
    UNDOCKING = 2
    DEPARTING = 3
    WARPING_OUT = 4
    TO_DOCK = 5
    CIRCLING = 6
    LEAVING_DOCKS = 7
    WARPING_BACK = 8
    APPROACHING = 9
    ENTERING = 10
    WAITING = 11
    LOST = 12


@dataclass
class Loss:
    """One shuttle destroyed outside a Quick Battle: which, in which set, at
    what game time, and who fired the blow that started its death (None when
    unattributed)."""
    index: int
    name: str
    set_name: str
    game_time: float
    killer: str | None


# The record is C: Shuttle(index, name, phase=Phase.DOCKED, ship=None,
# timer=0.0, dock_name=None, bearing_accum=0.0, bearing_prev=None,
# orbit_slot=0, leave_at=0.0, ai=None, leg=None, bay_station=None,
# dock_mask=None, held=False, held_seq=0, killer=None) (shuttle_native.h).
_h.shuttle_install(Phase, Loss)
Shuttle = _h.ShuttleRecord

# The module state is C (shuttle_native.h, THE STATE): the roster (`_roster`,
# roster() returns that list), the losses (losses(): every shuttle lost
# since the last reset() (mission change), oldest first, a copy; a loss
# during a Quick Battle is never recorded), the printed tick failures
# (`_tick_errors`), the running Quick Battle and the flags.
# `_h.shuttle_set_rng(r)` (tests only) copies random.Random r's state into
# the service's own stream (Ruling T19b-1), which reset() never touches.
roster = _h.shuttle_roster
losses = _h.shuttle_losses
_roster = roster()
_tick_errors = _h.shuttle_tick_errors()

# enabled() / set_enabled(flag): the dev-only off switch, for a with/without
# cost capture (DAUNTLESS_DEV_RENDER_OFF=shuttle_service,
# engine/dev_render_off.py). Off: every flying shuttle docks and tick does
# nothing. Kept across reset() (a mission change); never persisted.
enabled = _h.shuttle_enabled
set_enabled = _h.shuttle_set_enabled

# reset(): forget the roster and everything running. The owner stays
# registered. A ship still in the world (a mission change keeps BC's "warp"
# set, so a shuttle mid warp would be orphaned there) has its warp stopped,
# its AI dropped and is taken out of every set; one that cannot be is
# logged (this module's logger, ERROR, the exception attached) and the rest
# forgotten anyway.
reset = _h.shuttle_reset


# ── Lanes ────────────────────────────────────────────────────────────────────

# The lane helpers are C (shuttle_native.h, THE HELPERS): _lane_name(s),
# _approach_name(s) (_add_lane, _both_regions and _lane_axis are
# C-internal).
_lane_name = _h.shuttle_lane_name
_approach_name = _h.shuttle_approach_name

# C (shuttle_native.h, S7d): on_region_built(pSet, set_name), called by
# region_hooks after a region set is built, adds the lane point; a Tau Ceti
# set built again while the service runs replaces the old set object, so
# the shuttles that were in the old one are docked; the service starts
# once both regions are there (_restart: every shuttle docked, staggered
# one a minute from the first).
on_region_built = _h.shuttle_on_region_built
_restart = _h.shuttle_restart


# ── Docking in and out of the world ──────────────────────────────────────────

# C (shuttle_native.h, S7b): _stop_warp(ship) stops the NPC warp `ship`
# is flying, if any (its WarpSequence aborted, any warp-in slide ended,
# the flythrough released); _dock(shuttle) takes the shuttle out of its
# set, drops its AI and stops any warp it is flying: it waits DOCK_S.
_stop_warp = _h.shuttle_stop_warp
_dock = _h.shuttle_dock


# C (shuttle_native.h): _home_station() -> Starbase 12 if it is in its set
# and alive, else None; _hardpoint_world(station, hardpoint) -> world
# (location, forward, up) of a position / orientation hardpoint, the way
# DockWithStarbase.MakeWaypoints turns a bay point into a pose
# (AttributeError when the station has none).
_home_station = _h.shuttle_home_station
_hardpoint_world = _h.shuttle_hardpoint_world


# C (S7b): _launch(shuttle) creates (first time) or re-adds the shuttle at
# Starbase 12's exit point and starts the undock; no live Starbase 12: it
# stays docked.
_launch = _h.shuttle_launch


class _ShuttleOwner:
    """Registered so a battle restore knows these ships are the service's, not
    battle objects. The service restores them itself after a battle (install,
    controller ruling R1 option b): sim_restore never records them, so never
    asks for a rebuild."""
    name = OWNER_NAME
    restores_after_battle = True

    def rebuild(self, old, record):
        """Insurance, should a restore path ever ask: the shuttle whose
        current ship is `old` goes DOCKED and drops it (a fresh ship at its
        next launch). `old` is never re-added and nothing is built."""
        return _h.shuttle_owner_rebuild(old, record)

    def after_rebuild(self, new, record) -> None:
        pass


owners.register(_ShuttleOwner())


# ── Losses ───────────────────────────────────────────────────────────────────

# C (shuttle_native.h, S7d): ObjectExploding(pObject, pEvent), the
# ET_OBJECT_EXPLODING instance handler registered when a shuttle's ship is
# built (by this name), remembers who fired the blow that started its death
# (ids.implements: BC's stub of GetFiringPlayerID on WeaponHitEvent is no
# id), then CallNextHandler. The death itself is ship_lifecycle's
# "destroyed", at the end of the throes, which carries no killer:
# _on_lifecycle makes the shuttle LOST until reset() and records the
# `Loss` (its game time, its set's name, that killer).
ObjectExploding = _h.shuttle_object_exploding
_on_lifecycle = _h.shuttle_on_lifecycle
ship_lifecycle.subscribe(_on_lifecycle)


# ── Quick Battle ─────────────────────────────────────────────────────────────
# A battle is a simulation (spec §6): when it ends, every shuttle it damaged
# or destroyed comes back docked, wherever it was, and its losses are never
# recorded. The service does this itself; sim_restore leaves the shuttles out
# of its snapshot (the owner's `restores_after_battle`), which would rebuild a
# shuttle that merely moved on and leave two objects for one index.

_MARK = "_dauntless_shuttle_service_orig"


# C (shuttle_native.h, S7d): the battle's start conditions (each shuttle's
# subsystem conditions, subsystems.iter_subsystems) and its losses are C
# state. _battle_started() notes a start; one with a battle already running
# (StartSimulation2 again, no End between) merges into it: the first
# start's conditions and the battle's losses so far are kept. _battle_ended()
# docks every shuttle the battle destroyed or damaged (a subsystem more
# than _DAMAGE_TOLERANCE below its start condition; shields are not
# damage), its old ship discarded as sim_restore discards an object it
# replaces; the rest carry on; each shuttle has its own try.
_battle_running = _h.shuttle_battle_running
_battle_started = _h.shuttle_battle_started
_battle_ended = _h.shuttle_battle_ended
_battle_drop = _h.shuttle_battle_drop


def _chain(fn):
    """`fn`, then each function it wraps, following any `_dauntless_*_orig`
    link (ours or another module's)."""
    seen = set()
    while fn is not None and id(fn) not in seen:
        seen.add(id(fn))
        yield fn
        links = getattr(fn, "__dict__", {})
        fn = next((v for k, v in links.items()
                   if k.startswith("_dauntless_") and k.endswith("_orig")),
                  None)


def _wrap(qb, name, make) -> bool:
    current = qb.__dict__.get(name)
    if current is None or any(_MARK in getattr(f, "__dict__", {})
                              for f in _chain(current)):
        return False
    wrapper = make(current)
    wrapper.__name__ = name
    setattr(wrapper, _MARK, current)
    setattr(qb, name, wrapper)
    return True


def _make_start(orig):
    def StartSimulation2(*args):
        fresh = not _battle_running()
        try:
            _battle_started()
        except Exception:  # noqa: BLE001 - never stop BC's start
            _log.exception("shuttles: noting the battle start failed")
        try:
            return orig(*args)
        except Exception:
            if fresh:
                _battle_drop()        # no battle started
            raise
    return StartSimulation2


def _make_end(orig):
    def EndSimulation(*args):
        try:
            return orig(*args)
        finally:
            try:
                _battle_ended()
            except Exception:  # noqa: BLE001 - never mask BC's end
                _log.exception("shuttles: restoring after the battle failed")
    return EndSimulation


def install(qb) -> bool:
    """Wrap the Quick Battle module's StartSimulation2 and EndSimulation (as
    sim_restore does: SDK callers reach them through the module global); True
    when this call added a wrapper. Never installs twice."""
    added = _wrap(qb, "StartSimulation2", _make_start)
    return _wrap(qb, "EndSimulation", _make_end) or added


# ── Bay points ───────────────────────────────────────────────────────────────

# C (shuttle_native.h): _entry_points(station)
# builds "Docking Entry" -> "Docking Entry End", the approach point
# _CLEAR_GU outside the bay mouth (farther: _ROUND_MARGIN_GU outside the
# station's radius) and round it one approach / holding point per shuttle;
# _exit_point(station) the clearance point _CLEAR_GU beyond "Docking Exit
# End". (_placement, which gets or creates a waypoint as
# DockWithStarbase.MakeWaypoints does, is C-internal since S7b.)
_entry_points = _h.shuttle_entry_points
_exit_point = _h.shuttle_exit_point


# ── Legs ─────────────────────────────────────────────────────────────────────

# The legs are C (shuttle_native.h): the Starbase 12 half (S7b: the bay /
# dock collision masks, the AI builders, the bay legs, the bay queue) and
# the Dry Docks half (S7c: to a random dock with a free orbit, the circles,
# out to the lane), with the phase dispatch: `_enter(s, phase)` moves to
# `phase` and starts its leg. Every enter, C's and this binding's, is the
# step "enter" of the TEST-ONLY step observer
# (tests/helpers/shuttle_steps.py). The bindings below are those a test
# still calls; the dock choice draws from the service's own stream
# (seeded by `_h.shuttle_set_rng`).
_release_bay = _h.shuttle_release_bay
_plain = _h.shuttle_plain
_start_departing = _h.shuttle_start_departing
_enter = _h.shuttle_enter

# C (shuttle_native.h): _bands(dock_name) -> the dock's orbit bands, (near,
# far) innermost first (see _ORBIT_FLOOR_GU): disjoint, and none reaching
# half way to another standing station. Empty for a dock that is not
# standing. _distance(a, b) the world distance between two objects;
# _radial(ship, dock) dock -> ship in the dock's frame; _turned(a, b) the
# angle between directions a and b, 0..pi.
_bands = _h.shuttle_bands
_distance = _h.shuttle_distance
_radial = _h.shuttle_radial
_turned = _h.shuttle_turned


# ── The tick ─────────────────────────────────────────────────────────────────

# C (shuttle_native.h, S7d): _player_owns_bay() -> whether the player is
# docking at, docked in or undocking from Starbase 12: in its set and
# either flying a docking/undocking tree (a RunScript PlainAI whose script
# module is AI.Compound.DockWithStarbase or UndockFromStarbase) or within
# _BAY_NEAR_GU of the bay mouth. The step "player_owns_bay" of the
# TEST-ONLY step observer.
_player_owns_bay = _h.shuttle_player_owns_bay

# tick(dt): never raises an Exception (it runs inside the unguarded
# GameLoop.tick). Pause rule: only a player in a system other than Tau
# Ceti, or an excluded mission (_EXCLUDED_MISSIONS: the current mission's
# `_module_name`), pauses the service (every flying shuttle docked); no
# live player, or the warp transit set, leaves it as it is. While the bay
# is the player's, the shuttles are taken out of BC's docking restore
# record. Each shuttle then steps: a docked one counts down and launches
# when the bay is free and no arrival holds; a flying one whose ship is
# dying waits for "destroyed", one whose set was deleted docks, one handed
# a phase from outside starts its leg, else its phase's check runs. A
# failure of the frame prints `[shuttles] tick failed: <Type>: <first 120
# characters>` (each distinct line once, at most _TICK_ERRORS_MAX); a
# shuttle's failure prints `[shuttles] <name> not launched: <Type>: <exc>`
# and docks it (_park), which waits a full dock period instead of failing
# again every tick.
tick = _h.shuttle_tick
