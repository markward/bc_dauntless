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
dispatch, `_enter` and the checks (S7c); the names below bind them. A C
helper calling another calls its C body.
"""
from __future__ import annotations

import enum
import logging
from dataclasses import dataclass

import _dauntless_host as _h

from engine.appc import ship_lifecycle
from engine.core.ids import implements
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


class _Battle:
    """The running Quick Battle, as far as the shuttles go."""

    def __init__(self):
        # index -> subsystem conditions when the battle started, or when the
        # shuttle launched during it.
        self.start: dict = {}
        # index -> the dead ship of a shuttle lost during the battle.
        self.lost: dict = {}


# The record is C: Shuttle(index, name, phase=Phase.DOCKED, ship=None,
# timer=0.0, dock_name=None, bearing_accum=0.0, bearing_prev=None,
# orbit_slot=0, leave_at=0.0, ai=None, leg=None, bay_station=None,
# dock_mask=None, held=False, held_seq=0, killer=None) (shuttle_native.h).
_h.shuttle_install(Phase, Loss)
Shuttle = _h.ShuttleRecord

# The module state is C (shuttle_native.h, THE STATE): `_st.battle` (a
# _Battle while a Quick Battle runs), `.started`, `.away`, `.bay_busy`,
# `.hold_seq` (the last queue place `_hold` handed out), `.enabled` (the
# dev-only off switch, dev_render_off "shuttle_service"); the roster, the
# losses and the printed tick failures are C-owned containers.
_st = _h.shuttle_state()
_roster = _st.roster
_losses = _st.losses
_tick_errors = _st.tick_errors

# roster() is `_roster` itself; losses() every shuttle lost since the last
# reset() (mission change), oldest first, a copy (a loss during a Quick
# Battle is never recorded); set_rng(r) copies random.Random r's state into
# the service's own stream (Ruling T19b-1), which reset() never touches.
roster = _h.shuttle_roster
losses = _h.shuttle_losses
set_rng = _h.shuttle_set_rng


def enabled() -> bool:
    return _st.enabled


def set_enabled(flag: bool) -> None:
    """The dev-only off switch, for a with/without cost capture
    (DAUNTLESS_DEV_RENDER_OFF=shuttle_service, engine/dev_render_off.py).
    Off: every flying shuttle docks and tick does nothing. Kept across
    reset() (a mission change); never persisted."""
    _st.enabled = bool(flag)
    if _st.enabled:
        return
    for s in _roster:
        if s.phase not in (Phase.DOCKED, Phase.LOST):
            try:
                _dock(s)
            except Exception as exc:  # noqa: BLE001 - dock the rest anyway
                _park(s, exc)


def reset() -> None:
    """Forget the roster and everything running. The owner stays registered.
    A ship still in the world (a mission change keeps BC's "warp" set, so a
    shuttle mid warp would be orphaned there) has its warp stopped, its AI
    dropped and is taken out of every set."""
    for s in _roster:
        if s.ship is None:
            continue
        try:
            _stop_warp(s.ship)
            s.ship.ClearAI()
            _remove_from_sets(s.ship)
        except Exception:  # noqa: BLE001 - reset must forget the rest anyway
            _log.exception("shuttles: taking %s out on reset failed", s.name)
    _roster.clear()
    _losses.clear()
    _st.battle = None
    _st.started = False
    _st.away = False
    _st.bay_busy = False
    _st.hold_seq = 0
    _tick_errors.clear()


# ── Lanes ────────────────────────────────────────────────────────────────────

# The lane helpers are C (shuttle_native.h, THE HELPERS): _lane_name(s),
# _approach_name(s), _add_lane(pSet, set_name), _both_regions() (_lane_axis
# is C-internal since S7b).
_lane_name = _h.shuttle_lane_name
_approach_name = _h.shuttle_approach_name
_add_lane = _h.shuttle_add_lane
_both_regions = _h.shuttle_both_regions


def on_region_built(pSet, set_name: str) -> None:
    """Called by region_hooks after a region set is built. Adds the lane point;
    a Tau Ceti set built again while the service runs replaces the old set
    object, so the shuttles that were in the old one are docked."""
    if set_name not in _ANCHORS:
        return
    _add_lane(pSet, set_name)
    for s in _roster:
        if s.phase is Phase.DOCKED or s.ship is None:
            continue
        held = s.ship.GetContainingSet()
        if held is not pSet and held is not None \
                and held.GetName() == set_name:
            _dock(s)
    _start_if_ready()


def _start_if_ready() -> None:
    if _st.started:
        return
    home, far = _both_regions()
    if home is None or far is None:
        return
    _st.started = True
    _restart()


def _restart() -> None:
    """Every shuttle docked, staggered one a minute from the first."""
    if not _roster:
        for i in range(1, COUNT + 1):
            _roster.append(Shuttle(index=i, name="SB12 Shuttle %d" % i))
    for s in _roster:
        if s.phase is Phase.LOST:
            continue
        if s.phase is not Phase.DOCKED:
            _dock(s)
        s.timer = (s.index - 1) * _STAGGER_S
        s.bearing_accum = 0.0
        s.dock_name = None


# ── Docking in and out of the world ──────────────────────────────────────────

# C (shuttle_native.h, S7b): _stop_warp(ship) stops the NPC warp `ship`
# is flying, if any (its WarpSequence aborted, any warp-in slide ended,
# the flythrough released); _remove_from_sets(ship) takes it out of every
# set that holds it; _dock(shuttle) takes the shuttle out of its set, drops
# its AI and stops any warp it is flying: it waits DOCK_S.
_stop_warp = _h.shuttle_stop_warp
_remove_from_sets = _h.shuttle_remove_from_sets
_dock = _h.shuttle_dock


# C (shuttle_native.h): _home_station() -> Starbase 12 if it is in its set
# and alive, else None; _hardpoint_world(station, hardpoint) -> world
# (location, forward, up) of a position / orientation hardpoint, the way
# DockWithStarbase.MakeWaypoints turns a bay point into a pose
# (AttributeError when the station has none); _bay_pose(station) -> that of
# "Docking Exit Start" (C-internal since S7b: _launch reads it C to C).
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
        for s in _roster:
            if s.index == record.key and s.ship is old:
                _dock(s)
                s.ship = None
                s.killer = None
        return None

    def after_rebuild(self, new, record) -> None:
        pass


owners.register(_ShuttleOwner())


# ── Losses ───────────────────────────────────────────────────────────────────

def ObjectExploding(pObject, pEvent):
    """ET_OBJECT_EXPLODING on a shuttle (an instance handler, registered when
    the ship is built): remember who fired the blow that started its death.
    The death itself is ship_lifecycle's "destroyed", at the end of the
    throes, which carries no killer."""
    try:
        import App
        # The event's CLASS really has it (implements skips BC's stub of it
        # on WeaponHitEvent, engine/core/app_surface.py).
        fid = pEvent.GetFiringPlayerID() \
            if implements(pEvent, "GetFiringPlayerID") else App.NULL_ID
        killer = App.TGObject_GetTGObjectPtr(fid) if fid else None
        for s in _roster:
            if s.ship is pObject:
                s.killer = None if killer is None else killer.GetName()
    finally:
        pObject.CallNextHandler(pEvent)


def _game_time() -> float:
    import App
    return App.g_kUtopiaModule.GetGameTime()


def _lose(s: Shuttle) -> None:
    """The shuttle's ship died: LOST until reset(), the loss recorded."""
    ship = s.ship
    pSet = ship.GetContainingSet()
    _release_bay(s)
    _release_dock(s)
    s.phase = Phase.LOST
    s.ship = None
    s.ai = None
    s.leg = None
    s.held = False
    s.dock_name = None
    killer, s.killer = s.killer, None
    if _st.battle is not None:
        _st.battle.lost[s.index] = ship      # a battle loss is never recorded
        return
    _losses.append(Loss(index=s.index, name=s.name,
                        set_name="" if pSet is None else pSet.GetName(),
                        game_time=_game_time(), killer=killer))


def _on_lifecycle(event: str, ship) -> None:
    if event != "destroyed":
        return
    for s in _roster:
        if s.ship is ship and s.phase is not Phase.LOST:
            _lose(s)
            return


ship_lifecycle.subscribe(_on_lifecycle)


# ── Quick Battle ─────────────────────────────────────────────────────────────
# A battle is a simulation (spec §6): when it ends, every shuttle it damaged
# or destroyed comes back docked, wherever it was, and its losses are never
# recorded. The service does this itself; sim_restore leaves the shuttles out
# of its snapshot (the owner's `restores_after_battle`), which would rebuild a
# shuttle that merely moved on and leave two objects for one index.

# A subsystem this much below its battle-start condition was damaged.
_DAMAGE_TOLERANCE = 1e-6

_MARK = "_dauntless_shuttle_service_orig"


def _conditions(ship) -> list:
    from engine.appc.subsystems import iter_subsystems
    return [sub.GetCondition() for sub in iter_subsystems(ship)]


def _damaged(s: Shuttle, battle: _Battle) -> bool:
    """Any subsystem below its condition when the battle started (or when
    the shuttle launched during it). Shields are not damage: they recharge."""
    before = battle.start.get(s.index)
    if before is None or s.ship is None:
        return False
    now = _conditions(s.ship)
    return len(now) != len(before) or any(
        n < b - _DAMAGE_TOLERANCE for n, b in zip(now, before))


def _discard(ship, name: str) -> None:
    """Take a shuttle's old ship out of the world for good, as sim_restore
    does with an object it replaces: a fresh one is built at the next
    launch."""
    from engine.appc import ship_death
    from engine.appc.objects import broadcast_object_deleted
    ship_death.forget(ship)
    ship_death._clear_target_locks(ship)
    _stop_warp(ship)
    pSet = ship.GetContainingSet()
    if pSet is not None and pSet.GetObject(name) is ship:
        pSet.RemoveObjectFromSet(name)
    broadcast_object_deleted(ship)


def _battle_started() -> None:
    """A start with a battle already running (StartSimulation2 again, no End
    between) merges into it: the first start's conditions and the battle's
    losses so far are kept; only a shuttle not yet recorded is added."""
    if _st.battle is None:
        _st.battle = _Battle()
    for s in _roster:
        if s.ship is not None and s.phase is not Phase.LOST:
            _st.battle.start.setdefault(s.index, _conditions(s.ship))


def _battle_ended() -> None:
    """Every shuttle the battle destroyed or damaged goes docked, its old ship
    discarded; the rest carry on. Each shuttle has its own try."""
    battle, _st.battle = _st.battle, None
    if battle is None:
        return
    for s in _roster:
        try:
            if s.index in battle.lost:
                _discard(battle.lost[s.index], s.name)
                _dock(s)
            elif _damaged(s, battle):
                ship = s.ship
                _dock(s)
                _discard(ship, s.name)
                s.ship = None
                s.killer = None     # the discarded ship's, not the next one's
        except Exception as exc:  # noqa: BLE001 - the others still come back
            _park(s, exc)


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
        fresh = _st.battle is None
        try:
            _battle_started()
        except Exception:  # noqa: BLE001 - never stop BC's start
            _log.exception("shuttles: noting the battle start failed")
        try:
            return orig(*args)
        except Exception:
            if fresh:
                _st.battle = None     # no battle started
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
# `phase` and starts its leg, `_has_check(phase)` / `_check(s)` run the
# phase's check. Every enter, C's and this binding's, is the step "enter"
# of the TEST-ONLY step observer (tests/helpers/shuttle_steps.py). The
# bindings below are those Python code or a test still calls; the dock
# choice draws from the service's own stream (set_rng).
_hold_bay = _h.shuttle_hold_bay
_release_bay = _h.shuttle_release_bay
_release_dock = _h.shuttle_release_dock
_plain = _h.shuttle_plain
_start_departing = _h.shuttle_start_departing
_bay_free = _h.shuttle_bay_free
_arrival_held = _h.shuttle_arrival_held
_enter = _h.shuttle_enter
_has_check = _h.shuttle_has_check
_check = _h.shuttle_check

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

def _player_presence():
    """True in Tau Ceti, False in any other system, None when it cannot be
    told: no live player, or the player in the warp transit set."""
    import App
    from engine.appc.warp import _WARP_TRANSIT_SET_NAME
    game = App.Game_GetCurrentGame()
    player = None if game is None else game.GetPlayer()
    pSet = None if player is None else player.GetContainingSet()
    if pSet is None or pSet.GetName() == _WARP_TRANSIT_SET_NAME:
        return None
    from engine.appc.sector_model import system_id_for_set
    return system_id_for_set(pSet.GetName()) == SYSTEM_ID


def _excluded_mission() -> bool:
    """The current mission is one the service stays out of: the module the
    mission was loaded from (Mission._module_name, as mission_change reads
    it) is in _EXCLUDED_MISSIONS."""
    import App
    game = App.Game_GetCurrentGame()
    episode = None if game is None else game.GetCurrentEpisode()
    mission = None if episode is None else episode.GetCurrentMission()
    name = None if mission is None else mission.__dict__.get("_module_name")
    return name in _EXCLUDED_MISSIONS


def _docking_tree(ai) -> bool:
    """`ai`'s tree was built by AI.Compound.DockWithStarbase or
    UndockFromStarbase: both run their steps as RunScript PlainAIs whose
    script module is the compound module itself (`SetScriptModule(__name__)`),
    the only thing a tree records about who built it. DockWithStarbase's one
    tree spans the approach, the docked wait and the undock; it is replaced
    (FlyForward) only once the ship is out."""
    from engine.appc.ai import PlainAI
    if ai is None:
        return False
    for node in ai.GetAllAIsInTree():
        if not isinstance(node, PlainAI) or node.GetScriptModule() != "RunScript":
            continue
        # The node's script-instance slot as it is (ai_native_objects.h THE
        # SLOTS), never GetScriptInstance(), which makes a data bag.
        script = node._script_instance
        module = None if script is None else script.__dict__.get("sModuleName")
        if isinstance(module, str) and \
                module.rsplit(".", 1)[-1] in _BAY_AI_MODULES:
            return True
    return False


def _player_owns_bay() -> bool:
    """Whether the player is docking at, docked in or undocking from Starbase
    12: in its set and either flying a docking/undocking tree or within
    _BAY_NEAR_GU of the bay mouth."""
    import App
    game = App.Game_GetCurrentGame()
    player = None if game is None else game.GetPlayer()
    pSet = None if player is None else player.GetContainingSet()
    if pSet is None or pSet.GetName() != HOME_SET:
        return False
    if _docking_tree(player.GetAI()):
        return True
    mouth = pSet.GetObject(_ENTRY)
    if mouth is not None:
        loc = mouth.GetWorldLocation()
    else:
        station = pSet.GetObject(_ANCHORS[HOME_SET])
        if station is None:
            return False
        loc = _hardpoint_world(station, "Docking Entry Start")[0]
    p = player.GetWorldLocation()
    return ((p.x - loc.x) ** 2 + (p.y - loc.y) ** 2 + (p.z - loc.z) ** 2
            <= _BAY_NEAR_GU * _BAY_NEAR_GU)


def _forget_restore_records() -> None:
    """Take every shuttle out of BC's docking restore record.
    DockWithStarbase.SetupDockPositions records, by ObjID, each object it
    pushes from inside the starbase in g_kRestoreTranslateDict, and
    FinishedUndocking teleports it back there minutes later: a shuttle long
    gone on its way (or docked, or in another set) would jump into the bay.
    Only a module BC has loaded is touched; the scale record holds only the
    docking ship itself."""
    import sys
    dock = sys.modules.get("AI.Compound.DockWithStarbase")
    record = None if dock is None else getattr(dock, "g_kRestoreTranslateDict",
                                               None)
    if not record:
        return
    ids = {s.ship.GetObjID() for s in _roster if s.ship is not None}
    for pushed in record.values():
        if isinstance(pushed, dict):
            for obj_id in ids.intersection(pushed):
                del pushed[obj_id]


def _in_the_world(ship) -> bool:
    """The ship is in a set the set manager still holds."""
    import App
    pSet = ship.GetContainingSet()
    return pSet is not None and any(
        x is pSet for x in App.g_kSetManager.GetAllSets())


def _step(s: Shuttle, dt: float) -> None:
    if s.phase is Phase.DOCKED:
        s.timer -= dt
        if s.timer <= 0.0 and _bay_free(s) and not _arrival_held():
            # A due shuttle waits docked while the bay is the player's or
            # another shuttle's, and while an arrival holds outside it
            # (arrivals first: else a launch can take the bay the tick it
            # frees, before the arrival checked earlier in the tick sees it).
            _launch(s)
        return
    if not _has_check(s.phase):
        return
    from engine.appc import ship_death
    if ship_death._out_of_action(s.ship):
        return                  # dying: ship_lifecycle's "destroyed" ends it
    if not _in_the_world(s.ship):
        _dock(s)                # its set was deleted (E8M2 deletes Starbase12)
        return
    if s.bay_station is not None:
        station = _home_station()
        if station is not None and station is not s.bay_station:
            _hold_bay(s, station)       # Starbase 12 rebuilt: a new ObjID
    if s.leg is not s.phase:
        # Put into this phase from outside (a hand-over): start its leg.
        _enter(s, s.phase)
    else:
        _check(s)


def _park(s: Shuttle, exc) -> None:
    """One line, then the shuttle waits a full dock period instead of failing
    again every tick."""
    print(f"[shuttles] {s.name} not launched: {type(exc).__name__}: {exc}",
          flush=True)
    try:
        _dock(s)
    except Exception:  # noqa: BLE001 - parking must not raise either
        s.phase = Phase.DOCKED
        s.timer = DOCK_S


def tick(dt: float) -> None:
    """Never raises: it runs inside the unguarded GameLoop.tick.

    Pause rule: only a player in a system other than Tau Ceti, or an
    excluded mission (_EXCLUDED_MISSIONS), pauses the service; no live
    player, or the warp transit set, leaves it as it is."""
    if not _st.enabled:
        return
    try:
        if not _st.started:
            _start_if_ready()
            if not _st.started:
                return
        present = False if _excluded_mission() else _player_presence()
        if present is None:
            return
        if not present:
            if not _st.away:
                _st.away = True
                for s in _roster:
                    if s.phase not in (Phase.DOCKED, Phase.LOST):
                        _dock(s)
            return
        if _st.away:
            _st.away = False
            _restart()
        _st.bay_busy = _player_owns_bay()
        if _st.bay_busy:
            _forget_restore_records()
    except Exception as exc:  # noqa: BLE001 - the loop must keep running
        # A persistent failure prints once; varying ones at most
        # _TICK_ERRORS_MAX times in all.
        msg = f"[shuttles] tick failed: {type(exc).__name__}: {str(exc)[:120]}"
        if msg not in _tick_errors and len(_tick_errors) < _TICK_ERRORS_MAX:
            _tick_errors.add(msg)
            print(msg, flush=True)
        return
    for s in _roster:
        try:
            _step(s, dt)
        except Exception as exc:  # noqa: BLE001 - one shuttle must not stop the rest
            _park(s, exc)
