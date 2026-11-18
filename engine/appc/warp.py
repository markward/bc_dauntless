"""Warp Stage 1 — the hard-cut warp spine.

WarpSequence_Create builds a TGSequence that (1) loads + switches to the
destination set, (2) moves the player into it at the placement, (3) drops the
source set's render instances and restores player control. The source set
itself is never deleted -- it stands, ready to be re-realized on return.
Renderer realize/teardown is reached via module-level hooks the host
registers; unset hooks make those steps no-ops (headless set/placement logic
still runs). See docs/superpowers/specs/2026-06-22-warp-stage1-hard-cut-design.md.
"""
import functools
import math
import weakref

from engine.appc.actions import TGAction, TGSequence
from engine.core.ids import implements

# Name of the set the player occupies WHILE in warp transit. At burst the
# player is pulled out of the source set into this one (no lights, no
# backdrops, no other ships unless a mission put them there) until the
# destination swap lands, and the source set's RENDER INSTANCES are dropped --
# the set itself stands, it is not deleted. So during transit nothing from the
# system left behind keeps drawing or lighting the scene, but its objects
# still simulate and the set is there to return to.
#
# This is BC's own persistent "warp" set (spec §1b), not an engine-only
# artifact: E6M5/E7M6 load placements into it and queue cutscenes there,
# E6M1-E6M5's PlayerEntersWarpSet handler (ET_ENTERED_SET) creates ships in it
# during the tunnel, and 12 missions test GetName() == "warp" as their
# in-transit guard. It is created on first use and never deleted by the
# tunnel itself -- only MissionLib.DeleteShipsFromWarpSetExceptForMe (a
# mission's own housekeeping) or a mission change clears it.
_WARP_TRANSIT_SET_NAME = "warp"


def WarpSequence_GetWarpSet():
    """BC's warp set: one set named "warp", created on first use and kept.
    E6M5/E7M6 load placements into it (Warp_P.LoadPlacements("warp")) and
    E6M1-E6M5 create ships there on ET_ENTERED_SET; MissionLib.
    DeleteShipsFromWarpSetExceptForMe clears it. Persistent by design
    (spec §1b, HelmMenuHandlers.py:407)."""
    import App
    from engine.appc.sets import SetClass_Create
    s = App.g_kSetManager.GetSet(_WARP_TRANSIT_SET_NAME)
    if s is None:
        s = SetClass_Create()
        App.g_kSetManager.AddSet(s, _WARP_TRANSIT_SET_NAME)
    return s

# Host-registered render hooks: fn(pSet) -> None. None => skip (headless).
_realize_hook = None
_teardown_hook = None
# Optional current-player fallback when App.Game_GetCurrentPlayer() is None.
_player_hook = None
# Destination preload over the tunnel (engine/warp_preload.py), host-bound.
# Player warps only. None => no preload: the hold ends at its floor as before.
#   begin(dest_set_name)  at burst      ready() -> bool    polled by the hold
#   replan()  after a mission change    end()  on Completed/Abort
#   pending() -> [str]  named in the "late" line when the cap releases
_preload_begin_hook = None
_preload_ready_hook = None
_preload_replan_hook = None
_preload_end_hook = None
_preload_pending_hook = None
# The WarpSequence whose preload is running: only it may end it, so an older
# warp finishing late never ends a newer warp's preload.
_preload_owner = None


def configure_warp_hooks(realize=None, teardown=None, current_player=None,
                         preload_begin=None, preload_ready=None,
                         preload_replan=None, preload_end=None,
                         preload_pending=None):
    global _realize_hook, _teardown_hook, _player_hook
    global _preload_begin_hook, _preload_ready_hook, _preload_replan_hook
    global _preload_end_hook, _preload_pending_hook, _preload_owner
    _realize_hook = realize
    _teardown_hook = teardown
    _player_hook = current_player
    _preload_begin_hook = preload_begin
    _preload_ready_hook = preload_ready
    _preload_replan_hook = preload_replan
    _preload_end_hook = preload_end
    _preload_pending_hook = preload_pending
    _preload_owner = None


def reset_preload_state():
    """Forget the running preload's owner. For a mission swap, which drops
    the timers mid-tunnel so the owning WarpSequence never reaches Completed
    or Abort; the caller ends the preload itself (warp_preload.end())."""
    global _preload_owner
    _preload_owner = None


# NPCs parked in the warp set by a blind warp (no destination: AI Warp's
# WarpBlindly). BC's sequence moves them there and hides them (SDK
# WarpSequence.SetupSequence: HideShip, MOVE_ACTION_1) and nothing brings them
# back. The warp set outlives a mission change, so engine/core/mission_change
# drops these at the change rather than carrying every retreat into every
# later mission. CHOSEN behaviour: what BC does with them is unknown. Weak, so
# a ship deleted some other way leaves on its own.
_parked_blind = weakref.WeakSet()


def parked_blind_warpers(transit_set):
    """The NPCs in `transit_set` that a blind warp parked there and that have
    not left since. Never the current player."""
    if transit_set is None:
        return []
    objects = getattr(transit_set, "_objects", {})
    return [o for o in list(objects.values())
            if o in _parked_blind and not _is_current_player(o)]


def forget_parked_blind(ship=None):
    """Drop `ship`'s parked mark; every mark with no argument (mission swap /
    test isolation)."""
    if ship is None:
        _parked_blind.clear()
    else:
        _parked_blind.discard(ship)


# ── Warp-VFX flythrough (Stage 2) ────────────────────────────────────────────
# Distance-based transit duration. T = clamp(T_MIN, T_MAX, T_BASE + K*dist),
# dist in galaxy-map units between the source and destination system vantages.
# K tuned so a mid-galaxy hop (~150 units) lands ≈ 20 s. Unmapped vantage (None
# on either side) => T_BASE (a short transit, no parallax). Scaled 4× over the
# original (T_MIN/T_MAX/T_BASE/K = 2/10/2/0.02) per live tuning — the streak
# phase reads too brief at the base values.
_T_MIN, _T_MAX, _T_BASE, _K = 8.0, 40.0, 8.0, 0.08

# Align/turn phase: the ship slows + swings onto the warp heading before the
# streak transit begins. The duration is derived from the actual turn angle and
# the ship's impulse-engine max angular velocity (so the turn respects the
# ship's real turn-rate limit — a big swing takes longer than a small one),
# clamped so a near-zero turn still has a brief beat and a 180 isn't endless.
_T_ALIGN_MIN, _T_ALIGN_MAX = 0.5, 8.0
_OMEGA_FALLBACK = 0.5   # rad/s (~29 deg/s) when no impulse subsystem reports one

# When the flash/whoosh occurs inside "Enter Warp.wav" (s from the clip start).
# The clip is 2.65s; the old fixed-1.5s align stayed in sync, so the flash sits
# ~1.5s in. The SFX is started t_align - this so the flash lands on the burst.
# Tunable to the real clip.
_SFX_ENTER_FLASH_AT = 1.5


def _align_duration(ship, heading):
    """Seconds to swing onto `heading` at the ship's max angular velocity."""
    try:
        fwd = ship.GetWorldRotation().GetCol(1)
        dot = fwd.x * heading[0] + fwd.y * heading[1] + fwd.z * heading[2]
    except Exception:
        return _T_ALIGN_MIN
    dot = -1.0 if dot < -1.0 else (1.0 if dot > 1.0 else dot)
    angle = math.acos(dot)            # radians, 0..pi
    omega = 0.0
    try:
        ies = ship.GetImpulseEngineSubsystem()
        if ies is not None:
            omega = ies.GetMaxAngularVelocity()
    except Exception:
        omega = 0.0
    if omega <= 1e-4:
        omega = _OMEGA_FALLBACK
    # The manager eases the turn with a smoothstep (peak rate ~1.5x the mean),
    # so stretch the window by 1.5 to keep the PEAK turn rate <= omega.
    t = 1.5 * angle / omega
    return _T_ALIGN_MIN if t < _T_ALIGN_MIN else (_T_ALIGN_MAX if t > _T_ALIGN_MAX else t)


def _parts_warp_time(ship):
    """Earliest burst time that lets `ship`'s articulated parts finish first:
    the time until they reach their warp pose, plus one sim tick (they start
    moving on the tick AFTER _WarpVfxBeginAction flips the warp state), plus
    the full pre-burst boost. The boost -- the last _T_ENTER_BOOST s, ramping
    cruise -> in-system warp speed -- is what reads as the jump (the camera is
    locked to the ship, so it never visibly vanishes), so it must not start
    until the parts have settled. The ship turns at its own rate, then waits
    aligned for this. Fail-open: 0.0 (no hold) if the rig cannot be read."""
    try:
        from engine.appc import articulation
        t = articulation.time_to_reach(ship, "warp")
    except Exception:  # noqa: BLE001 - never block a warp on a rig read
        return 0.0
    if t <= 0.0:
        return 0.0
    from engine.core.loop import TICK_DELTA
    from engine.warp_vfx import _T_ENTER_BOOST
    return t + TICK_DELTA + _T_ENTER_BOOST


# Host-registered VFX hooks (None => instant Stage-1 path, headless-safe).
_vfx_start = None         # start(heading, t_align, t_transit, vantage, dst_vantage, t_hold=)
_vfx_stop = None          # stop()
_vfx_enabled = None       # () -> bool  (toggle AND renderer AND procedural sky)
_vfx_vantage_of = None    # (set_or_module) -> (x, y, z) | None


def configure_warp_vfx(start=None, stop=None, enabled=None, vantage_of=None):
    global _vfx_start, _vfx_stop, _vfx_enabled, _vfx_vantage_of
    _vfx_start, _vfx_stop, _vfx_enabled, _vfx_vantage_of = (
        start, stop, enabled, vantage_of)


def _transit_duration(src_vantage, dst_vantage):
    """Distance-scaled transit length (s). Either vantage None => T_BASE."""
    if src_vantage is None or dst_vantage is None:
        return _T_BASE
    dx = dst_vantage[0] - src_vantage[0]
    dy = dst_vantage[1] - src_vantage[1]
    dz = dst_vantage[2] - src_vantage[2]
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    t = _T_BASE + _K * dist
    return _T_MIN if t < _T_MIN else (_T_MAX if t > _T_MAX else t)


def _warp_heading(src_vantage, dst_vantage):
    """Normalized galaxy-map direction toward the destination system. The source
    set is often NOT galaxy-mapped (mission sets aren't in the sector model), so
    a None source is treated as the galaxy origin — the ship still turns toward
    the real destination direction. Only a missing/zero destination falls back to
    default ship-forward (0, 1, 0)."""
    if dst_vantage is None:
        return (0.0, 1.0, 0.0)
    sx, sy, sz = src_vantage if src_vantage is not None else (0.0, 0.0, 0.0)
    dx = dst_vantage[0] - sx
    dy = dst_vantage[1] - sy
    dz = dst_vantage[2] - sz
    m = math.sqrt(dx * dx + dy * dy + dz * dz)
    return (0.0, 1.0, 0.0) if m < 1e-6 else (dx / m, dy / m, dz / m)


def _play_attached(name, ship):
    """Play the registered sound ``name`` attached to ``ship``'s node, as BC
    does both warp sounds (WarpSequence.py:79-89, 285-297:
    ``pWarpSoundAction.SetNode(pShip.GetNode())``); the playing handle, or
    None. Both are loaded LS_3D, so an unattached play is pinned where it
    started -- inaudible by the crack once the ship has left at warp speed.
    Fail-open: a missing sound / absent manager never blocks a warp."""
    try:
        import App
        snd = App.g_kSoundManager.GetSound(name)
        if snd is None:
            return None
        getter = getattr(ship, "GetNode", None)
        node = getter() if getter is not None else None
        if node is None:
            snd.DetachFromNode()    # never ride a previous caller's node
            return snd.Play()
        return snd.Play(attach_node=node)
    except Exception:
        return None


class _WarpSoundAction(TGAction):
    """Play "Enter Warp" / "Exit Warp" attached to the warping ship (player or
    NPC, as BC). Fail-open (``_play_attached``)."""

    def __init__(self, name, ship):
        super().__init__()
        self._name = name
        self._ship = ship

    def _do_play(self):
        _play_attached(self._name, self._ship)


def _clear_all_targets(ship) -> None:
    """Drop the player's target + subsystem lock the instant warp engages.

    The target LIST needs no clearing: it is derived from the player's
    containing set, which mid-warp is BC's persistent "warp" set (spec §1b) --
    empty unless a mission has parked ships there (E6M1's Artrus ships), in
    which case the list lists them, as BC's would. Either way it repopulates
    from the destination on arrival. Fail-open: a failure here never blocks
    the warp.

    ⚠️ THIS IS THE ENGAGE-TIME CLEAR, AND IT DOES NOT STICK ON ITS OWN. It is
    ours, not BC's -- BC clears on ARRIVAL (PostWarpEnableMenu). Read
    `_ArrivalClearTargetsAction`, which is the one that holds, before deleting
    either as a duplicate of the other.
    """
    try:
        if ship is not None:
            if hasattr(ship, "SetTarget"):
                ship.SetTarget(None)
            if hasattr(ship, "SetTargetSubsystem"):
                ship.SetTargetSubsystem(None)
    except Exception:
        pass
    try:
        from engine.appc.target_menu import STTargetMenu_GetTargetMenu
        menu = STTargetMenu_GetTargetMenu()
        if menu is not None:
            menu.ClearPersistentTarget()
    except Exception:
        pass


def _stand_down_player_ai(ship) -> None:
    """Drop the player's bridge-officer AI: the Helm has the conn for the warp.

    ⚠️ MUST RUN AFTER `_clear_all_targets`, NOT BEFORE — the order is the whole
    point. Clearing the target posts ET_TARGET_WAS_CHANGED synchronously, and
    the SDK handler `Bridge.TacticalMenuHandlers.TargetChanged` responds by
    calling `UpdateOrders` -> `StartAI`, which BUILDS A FRESH ATTACK AI. Stand
    down first and that rebuild simply undoes it.

    Without this, an attack AI ordered before the warp keeps running for the
    whole align + transit, and its `SelectTarget` re-acquires the enemy one
    frame after the engage clear (via `AutoTargetChange` — see
    `_ArrivalClearTargetsAction` for the full chain). Live-reported 2026-09-07:
    the reticle, the target ship-display panel and the range/speed readouts all
    stayed on the ship being left behind for the entire warp.

    Same operation, and the same SDK justification, as
    `host_loop._PlayerControl._cancel_player_ai` (manual input overrides the
    current order) — `MissionLib.SetPlayerAI(ctrl, None)` is
    `pPlayer.ClearAI()` plus a controller update, done directly so this module
    never imports MissionLib. The controller is reset to **None, not "Helm"**:
    `TacticalMenuHandlers.GetOrderString` returns None for any controller
    outside `(None, "Tactical")`, so parking it on "Helm" would leave Tactical
    unable to take orders after the warp.

    Felix is not stood down permanently — `g_iOrderState` is untouched, so the
    next `UpdateOrders` restores him, which the player's first target pick in
    the destination system triggers through the same TargetChanged path.
    """
    if ship is None:
        return
    if hasattr(ship, "ClearAI"):
        ship.ClearAI()
    import sys
    ml = sys.modules.get("MissionLib")
    if ml is not None and hasattr(ml, "g_sPlayerShipController"):
        ml.g_sPlayerShipController = None


class _ClearTargetsAction(TGAction):
    """Drop every target at warp engage. Runs on BOTH the flythrough and the
    instant hard-cut path (added first in each), so the target list is empty
    the instant warp begins regardless of the Modern-VFX toggle. Fail-open.

    Also stands the player's AI down, which is what makes the clear HOLD for
    the transit rather than survive a single frame — see
    `_stand_down_player_ai`, whose ordering after the clear is load-bearing."""

    def __init__(self, ship):
        super().__init__()
        self._ship = ship

    def _do_play(self):
        # The player's targets and AI only: ClearAI on an NPC would kill the
        # very AI that ordered its warp.
        if not _is_current_player(self._ship):
            return
        _clear_all_targets(self._ship)
        try:
            _stand_down_player_ai(self._ship)
        except Exception as _e:
            from engine import dev_mode
            dev_mode.log_swallowed("stand down player AI for warp", _e)


def _profiled(scope_name):
    """Run an action's ``_do_play`` inside a frame-profiler scope, so a
    spike it owns is attributable in the spike log."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self):
            from engine.core import frame_profiler
            with frame_profiler.scope(scope_name):
                return fn(self)
        return wrapper
    return deco


class _ArrivalClearTargetsAction(TGAction):
    """Drop the target AGAIN on arrival — BC's clear, and the one that holds.

    Ported from the second half of `PostWarpEnableMenu`
    (Bridge/HelmMenuHandlers.py:939-948), which stock BC schedules at the end
    of its warp sequence (WarpSequence.py:324) and comments: "Clear the
    player's target, and the persistent target info in the target menu, so
    that we don't retarget the same thing when we return to the old set (or if
    the object follows us to the new set)." We had ported that function's
    menu-enable half as `_EnableHelmMenuAction` and left this half behind.

    WHY THE ENGAGE-TIME `_ClearTargetsAction` IS NOT ENOUGH, and why deleting
    this as a duplicate of it re-opens a reported bug: clearing at engage posts
    ET_TARGET_WAS_CHANGED, whose SDK handler
    `Bridge.TacticalMenuHandlers.TargetChanged` runs `UpdateOrders` ->
    `StartAI`. That rebuilds the player's AI from a still-live Tactical attack
    order, reading `GetTarget()` — now None — so the new `SelectTarget` starts
    with no target. On its next update the player is STILL IN THE SOURCE SET
    (the flythrough align phase lasts seconds), so it re-picks the same enemy
    and pushes it back via `AutoTargetChange`, which is gated only on the
    "Target At Will" button that `CreateTacticalMenu` builds SetChosen(1) — on
    by default. The player then arrived in the new system still targeting a
    ship left behind in the source set: the reticle and tracking
    camera stayed welded to it while the target list, being derived from the
    current set, could not list it, so it could be neither selected nor cycled
    away from.

    Clearing HERE is immune to that race by construction rather than by
    timing: the player is already in the destination set, so every name the AI
    can push resolves against the new system or resolves to nothing.

    Added only on the branches that perform a REAL warp — a falsy destination
    degrades to "nothing happened", and a no-op warp must not eat the target.
    """

    def __init__(self, ship):
        super().__init__()
        self._ship = ship

    @_profiled("warp.clear_targets")
    def _do_play(self):
        # Player only, like the SDK's schedule of PostWarpEnableMenu
        # (WarpSequence.py:322).
        if _is_current_player(self._ship):
            _clear_all_targets(self._ship)


class _ArrivalExitedWarpAction(TGAction):
    """Post ET_EXITED_WARP (source = destination = the player) on the
    player's arrival -- ruling R16. Nine SDK hooks listen for it (E1M2
    FirstHavenHail, E2M6 PlayerEntersBiranu, E8M2 Briefing, ...), written
    for tunnel arrivals; the in-system dash posts it at every drop-out
    through the same `handoff.post_exited_warp`. Appended AFTER the
    placement and the arrival target clear, so a handler reads the arrival
    set and pose, and a target it picks is not cleared under it. Where BC's
    C++ posts it within its warp chain is inferred from those hooks.

    Player only, like every arrival beat here: the SDK hooks test the event
    against the player."""

    def __init__(self, ship):
        super().__init__()
        self._ship = ship

    @_profiled("warp.exited_warp")
    def _do_play(self):
        if _is_current_player(self._ship):
            from engine.systems import handoff
            handoff.post_exited_warp(self._ship)


def clear_arrived_course(ship, dest_module) -> None:
    """The player ``ship`` has arrived at ``dest_module``: spend the warp
    button's course if it still names it (STWarpButton.clear_course). Read
    live, not captured at engage: a mission change rebuilds the Helm menu,
    and its button. An NPC's arrival never touches the player's course."""
    if not _is_current_player(ship):
        return
    import App
    button = App.SortedRegionMenu_GetWarpButton()
    if button is not None:
        button.clear_course(dest_module)


class _ArrivalClearCourseAction(TGAction):
    """``clear_arrived_course`` on the player's arrival. Before
    ET_EXITED_WARP, so a handler of it may plot the next course."""

    def __init__(self, ship, dest_module):
        super().__init__()
        self._ship = ship
        self._dest = dest_module

    def _do_play(self):
        clear_arrived_course(self._ship, self._dest)


class _EnableHelmMenuAction(TGAction):
    """Restore the Helm menu on arrival — the counterpart to the
    `disable_helm_menu()` that `warp_button.engage` performs at engage time.

    BC's equivalent is PostWarpEnableMenu (Bridge/HelmMenuHandlers.py:918),
    which stock BC schedules into its own warp sequence at
    WarpSequence.py:324. This sequence is ours, so the scheduling is explicit.

    ⚠️ THIS IS ONLY PostWarpEnableMenu's FIRST HALF. Its second half clears the
    player's target, and lives here as `_ArrivalClearTargetsAction` — split out
    because that half must NOT run on a no-op warp, while this half must.

    Added UNCONDITIONALLY on both branches, deliberately outside the
    `_module_is_empty` guards: a falsy destination degrades the hard-cut path
    to "nothing happened", but the menu was already disabled at engage time,
    so a path that skips the re-enable leaves it dead for the session.

    Player warps only (`ship` None => unconditional): the SDK schedules
    PostWarpEnableMenu only when the warping ship is the player
    (WarpSequence.py:322), and an NPC's warp never disabled the menu."""

    def __init__(self, ship=None):
        super().__init__()
        self._ship = ship

    def _do_play(self):
        if self._ship is not None and not _is_current_player(self._ship):
            return
        from engine.bridge_officers import enable_helm_menu
        enable_helm_menu()


class _WarpVfxBeginAction(TGAction):
    """Align start: remove player control, slow the ship to a stop, and start
    the WarpVFX manager on the warp heading. Targets are cleared by the separate
    _ClearTargetsAction (added alongside this one). Every step is fail-open — a
    failure here never blocks the set-swap chain (control is restored on arrival
    by _ArriveFinalizeAction regardless)."""

    def __init__(self, ship, heading, t_align, t_transit, vantage=None,
                 dst_vantage=None, t_hold=0.0):
        super().__init__()
        self._ship = ship
        self._a = (heading, t_align, t_transit, vantage, dst_vantage)
        self._hold = t_hold

    def _do_play(self):
        # Control and the WarpVFX tunnel are the player's: an NPC's warp
        # (AI/PlainAI/Warp.py) only enters the warp FSM below.
        player = _is_current_player(self._ship)
        if player:
            try:
                import MissionLib
                MissionLib.RemoveControl()
            except Exception:
                pass
        # Enter BC's warp FSM. This is the state BC's own scripts read
        # (WarpSequence.py:638, HelmMenuHandlers.py:2465), and it is what makes
        # the ship non-collidable for the flight (collisions._collisions_enabled).
        try:
            from engine.appc import warp_state
            from engine.appc.subsystems import WarpEngineSubsystem
            warp_state.begin_flythrough(self._ship)
            warp_state.set_state(self._ship, WarpEngineSubsystem.WES_WARP_INITIATED)
        except Exception:
            pass
        # Ship motion during warp is driven by the host's _PlayerControl warp
        # speed profile — a ship-level SetSpeed here is inert for the player and
        # is intentionally omitted.
        if player and _vfx_start is not None:
            try:
                _vfx_start(*self._a, t_hold=self._hold)
            except Exception:
                pass


class _WarpVfxEndAction(TGAction):
    """Defensive late-stop for the WarpVFX manager. The manager self-deactivates
    after its post-arrival decel tail (the host drives the speed glide-down to 0
    over those final seconds); this action is scheduled to fire just after the
    tail as a belt-and-suspenders stop. Fail-open.

    Takes the ship this sequence belongs to and releases only THAT ship's
    flythrough registration — the registry can hold more than one ship at
    once (e.g. an NPC warping out mid-align alongside the player), and
    releasing everyone here would clear a still-in-flight ship's state early.
    """

    def __init__(self, ship):
        super().__init__()
        self._ship = ship

    def _do_play(self):
        # The WarpVFX singleton is the player's; an NPC's warp never started it.
        if _vfx_stop is not None and _is_current_player(self._ship):
            try:
                _vfx_stop()
            except Exception:
                pass
        # Leave the warp FSM: the decel tail is done, the ship is back at
        # impulse, and it becomes collidable again.
        try:
            from engine.appc import warp_state
            warp_state.end_flythrough(self._ship)
        except Exception:
            pass


class _MissionChangePoint(TGAction):
    """The point in transit, after the after-during queue, where a
    cross-mission warp changes mission (spec §2). A name equal to the current
    one -- or a change a direct load already made (E5M4) -- is a no-op."""

    def __init__(self, seq):
        super().__init__()
        self._seq = seq

    def _do_play(self):
        mission = self._seq.GetDestinationMission()
        episode = self._seq.GetDestinationEpisode()
        if mission or episode:
            from engine.core import mission_change, frame_profiler
            with frame_profiler.scope("warp.mission_change"):
                mission_change.change(mission=mission, episode=episode)
            # The new mission's Initialize may have built the destination
            # set's ships: queue them on the running preload.
            if _preload_replan_hook is not None:
                _preload_replan_hook()


# The tunnel is the loading screen: past its floor, the player's hold waits
# for the destination preload, polling every PRELOAD_POLL_S, but never more
# than PRELOAD_CAP_S past the floor -- then it releases anyway and names what
# was still pending. Both run on g_kRealtimeTimerManager, which advances per
# SIM TICK (1/60 s each; at most MAX_FRAME_DT of ticks per render frame, and
# frozen under pause) -- so "30 s" is 30 s of sim ticks, not wall clock: a
# frame that stalls for seconds advances the cap by at most MAX_FRAME_DT.
PRELOAD_CAP_S = 30.0
PRELOAD_POLL_S = 0.05


class _HoldUntilAction(TGAction):
    """Completes no earlier than the start of the nominal transit's exit
    flash (sequence start + t_burst + 0.9 * t_transit), so a transit whose
    queues finish early still lasts its full length -- the swap follows the
    release 0.1 * t_transit later, at transit end under the flash. Completes
    at once when that deadline has already passed -- a queue or the master
    sequence ran long and the streak has been held (spec §1 "Transit holds").
    Game time, via g_kTimerManager, like TGSequence's own step delays.

    Past that floor the PLAYER's hold also waits for the destination preload
    (`preload_ready`) -- only when its sequence owns the running preload --
    polling on g_kRealtimeTimerManager, capped at PRELOAD_CAP_S. That
    manager advances per sim tick (clamped by host_loop's MAX_FRAME_DT,
    frozen under pause), so the cap is PRELOAD_CAP_S of sim ticks, not wall
    clock. Every wait goes through the one deferred timer _complete_after
    holds, so Abort() cancels the whole chain."""

    def __init__(self, seq, t_burst, t_transit):
        super().__init__()
        self._seq = seq
        self._span = float(t_burst) + 0.9 * float(t_transit)
        self._t_floor_real = 0.0    # real time the floor was reached

    def Play(self):
        import App
        self._playing = True
        start = self._seq._t_start
        now = App.g_kUtopiaModule.GetGameTime()
        # A sequence never Play()ed has no start: fail open to an early swap.
        remaining = 0.0 if start is None else start + self._span - now
        # <= 0 reaches the floor inline; otherwise a game-time timer (Abort
        # cancels).
        self._complete_after(remaining, on_elapsed=self._floor_reached,
                             mgr=App.g_kTimerManager)

    def _floor_reached(self):
        import App
        self._t_floor_real = App.g_kRealtimeTimerManager.get_time()
        self._poll()

    def _poll(self):
        import App
        if not self._playing:
            return
        # Only the warp that began the running preload waits on it: a stale
        # preload (its begin failed, or a swap dropped its owner) is never
        # this hold's to wait for.
        if (_preload_ready_hook is None
                or _preload_owner is not self._seq
                or not _is_current_player(self._seq._ship)
                or self._preload_ready()):
            self.Completed()
            return
        waited = App.g_kRealtimeTimerManager.get_time() - self._t_floor_real
        if waited >= PRELOAD_CAP_S:
            import sys
            print("[warp-preload] late: " + ", ".join(self._preload_pending()),
                  file=sys.stderr, flush=True)
            self.Completed()
            return
        self._complete_after(PRELOAD_POLL_S, on_elapsed=self._poll,
                             mgr=App.g_kRealtimeTimerManager)

    @staticmethod
    def _preload_pending():
        if _preload_pending_hook is None:
            return []
        try:
            return [str(p) for p in _preload_pending_hook()]
        except Exception as e:
            from engine import dev_mode
            dev_mode.log_swallowed("warp preload pending", e)
            return ["(unknown)"]

    @staticmethod
    def _preload_ready():
        # Fail open: a broken preload never holds the warp.
        try:
            return bool(_preload_ready_hook())
        except Exception as e:
            from engine import dev_mode
            dev_mode.log_swallowed("warp preload ready", e)
            return True


class _TransitReleaseAction(TGAction):
    """End the transit hold: the WarpVFX resumes with its exit flash to play.
    Releases iff _WarpDepartAction took the hold (seq._vfx_held). Fail-open,
    like _WarpVfxBeginAction -- never blocks the swap."""

    def __init__(self, seq):
        super().__init__()
        self._seq = seq

    def _do_play(self):
        if not self._seq._vfx_held:
            return
        self._seq._vfx_held = False
        try:
            import App
            from engine import warp_vfx
            warp_vfx.get().release(App.g_kUtopiaModule.GetGameTime())
        except Exception:
            pass


def _module_is_empty(module):
    """True when there's no destination module to load (None / empty /
    whitespace). Mirrors BC's `if pcDestModule != None:` guard in
    WarpSequence.SetupSequence — a falsy destination means 'no set change'."""
    return module is None or not str(module).strip()


def _set_name_from_module(module):
    """'Systems.Vesuvi.Vesuvi4' -> 'Vesuvi4' (mirrors WarpSequence.py)."""
    if _module_is_empty(module):
        return None
    s = str(module).strip()
    return s[s.rfind(".") + 1:] if "." in s else s


class ChangeRenderedSetAction(TGAction):
    """Load (if needed) and switch the rendered set. Faithful to BC's
    ChangeRenderedSetAction_Create(module) / _CreateFromSet(set)."""

    def __init__(self, module=None, pSet=None):
        super().__init__()
        self._module = module
        self._set = pSet
        # The warping ship, when a warp built this action (_warp_swap_action):
        # an NPC's destination is loaded but never made the rendered set.
        self._ship = None

    def _do_play(self):
        from engine.core import frame_profiler
        with frame_profiler.scope("warp.swap_set"):
            self._swap()

    def _swap(self):
        import App
        pSet = self._set
        if pSet is None:
            # No explicit set AND no module to load => no set change (no-op).
            # Mirrors BC's `if pcDestModule != None:` guard. A non-empty module
            # that fails to import/register still raises below (fail loud).
            if _module_is_empty(self._module):
                return
            name = _set_name_from_module(self._module)
            pSet = App.g_kSetManager.GetSet(name)
            if pSet is None:
                # Lazy-load: import the region module and Initialize() it.
                # Fail loud — a bad module raises here.
                import importlib
                from engine.core import frame_profiler
                with frame_profiler.scope("warp.region_init"):
                    mod = importlib.import_module(self._module)
                    mod.Initialize()
                pSet = App.g_kSetManager.GetSet(name)
                if pSet is None:
                    raise RuntimeError(
                        "warp: module %r Initialize() did not register set %r"
                        % (self._module, name))
        if self._ship is not None and not _is_current_player(self._ship):
            return
        App.g_kSetManager.MakeRenderedSet(pSet.GetName())
        if _realize_hook is not None:
            from engine.core import frame_profiler
            with frame_profiler.scope("warp.realize_set"):
                _realize_hook(pSet)


def ChangeRenderedSetAction_Create(module):
    return ChangeRenderedSetAction(module=module)


def ChangeRenderedSetAction_CreateFromSet(pSet):
    return ChangeRenderedSetAction(pSet=pSet)


def _warp_swap_action(dest_module, ship):
    """The warp's destination swap, scoped to the warping ship: for an NPC it
    loads the destination set without making it the rendered set. Built via
    ChangeRenderedSetAction_Create so tests that replace that factory keep
    seeing every swap."""
    swap = ChangeRenderedSetAction_Create(dest_module)
    if isinstance(swap, ChangeRenderedSetAction):
        swap._ship = ship
    return swap


class _PlacePlayerAction(TGAction):
    """Move the player ship from its source set into the destination set and
    position it at the named placement."""

    def __init__(self, ship, dest_name, placement):
        super().__init__()
        self._ship = ship
        self._dest_name = dest_name
        self._placement = placement

    @_profiled("warp.place_player")
    def _do_play(self):
        import App
        ship = self._ship
        # No destination set (e.g. None warp destination) => nothing to move
        # the player into. Degrade to a no-op: leave the ship where it is.
        if not self._dest_name:
            return
        dest = App.g_kSetManager.GetSet(self._dest_name)
        if dest is None:
            return
        # Remove from whatever set currently holds it.
        for s in list(App.g_kSetManager._sets.values()):
            if s.GetObject(ship.GetName()) is ship:
                s.RemoveObjectFromSet(ship.GetName())
        dest.AddObjectToSet(ship, ship.GetName())
        # A region whose default arrival sits on a station (DryDock) has its
        # own point; a placement a mission linked is kept (arrival_points).
        from engine.systems import arrival_points
        placement = arrival_points.placement_in(dest, self._placement)
        ship.PlaceObjectByName(placement)
        _begin_npc_arrival(ship, dest, placement)

        # Warp arrival velocity: EXACTLY ZERO. The ship arrives at rest.
        #
        # BC derives velocity by one of three rules during drop-out, and at
        # completion the not-warping entry action sets velocity to the ZERO
        # VECTOR. Established, not assumed: 243 reads of that vector, one
        # write, all three components zeroed.
        #
        # ⚠️ This replaced a WRONG implementation (2026-08-09) that preserved
        # the commanded throttle and re-aimed it along the placement's new
        # facing. That was a chosen default adopted because the reference could
        # not then reach the answer — and it was not what BC does. Do not
        # reintroduce it because arriving at rest feels worse to fly.
        #
        # Before either version, NOTHING set velocity here at all: whatever
        # vector the ship carried in survived the teleport.
        from engine.appc.math import TGPoint3
        if hasattr(ship, "_publish_velocity"):
            ship._publish_velocity(TGPoint3(0.0, 0.0, 0.0))
        # The placement turned the ship and nothing wrote its speed, so the
        # motion law's vector (ship_motion.step_vector_velocity's re-seed
        # contract) still holds the pre-warp course: drop it, through the
        # descriptor so kernel M's mirror drops it too, and the law re-seeds
        # along the new nose.
        if getattr(ship, "_motion_vel", None) is not None:
            ship._motion_vel = None


def _silence_ship_weapons(ship):
    """Stop any looping weapon-fire SFX on a ship's weapon banks.

    Energy banks (phaser/pulse) start a looped _PlayingSound on Fire() and stop
    it in StopFiring(). Warping out doesn't go through the normal cease-fire, so
    a mid-fire bank would loop forever in the new system. Walk each weapon
    system's child banks and StopFiring() any that expose it.

    Ship-only. Both callers hand us every member of the source set — waypoints,
    light placements and planets included — and only a ShipClass carries weapon
    systems. isinstance, NOT hasattr: before Stage 4d TGObject's catch-all
    __getattr__ returned a truthy _Stub for any missing engine method, so the
    four getters (and the
    GetNumChildSubsystems probe on each result) were called on every inert set
    member on every warp. That is the whole of heatmap ranks 25-28 / 40-43 /
    53-56 / 78-81 / 99-102 / 115-118."""
    from engine.appc.ships import ShipClass
    if not isinstance(ship, ShipClass):
        return
    for getter in ("GetPhaserSystem", "GetPulseWeaponSystem",
                   "GetTorpedoSystem", "GetTractorBeamSystem"):
        get = getattr(ship, getter, None)
        if not callable(get):
            continue
        try:
            wsys = get()
        except Exception:
            continue
        if wsys is None or not hasattr(wsys, "GetNumChildSubsystems"):
            continue
        try:
            n = wsys.GetNumChildSubsystems()
        except Exception:
            continue
        for i in range(n):
            bank = wsys.GetChildSubsystem(i)
            stop = getattr(bank, "StopFiring", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    pass


class _WarpDepartAction(TGAction):
    """Fires at BURST (transit start): drop the render instances of the system
    being left behind. The set itself is NOT deleted -- BC never deletes a set
    on warp.

    Silences every source-set ship's weapon loops, moves the player into BC's
    persistent warp set (get-or-create; never recreated, so a mission's own
    placements/ships already parked there survive), makes that the rendered
    set (so lighting + backdrops fall to neutral — the source sun stops
    lighting the scene), and tears down the source set's render instances
    only (its objects keep existing and the set stands, ready to be
    re-realized on return). The held destination swap still lands at
    transit-end.

    Fail-open: each step is guarded, and _ArriveFinalizeAction repeats the
    render teardown on arrival anyway (idempotent) if departure didn't
    complete.

    `hard_cut`: the no-flythrough warp's departure. It parks the ship in the
    warp set all the same -- a mission change carries only the warp set's
    occupant, and missions script "entered warp" (E6M1 PlayerEntersWarpSet
    creates the Artrus ships there) -- but sets no WES_WARPING, which only the
    flythrough's _WarpVfxEndAction clears. On either branch an NPC's
    departure touches nothing the player sees (no rendered-set change, no
    teardown, no silencing of other ships)."""

    def __init__(self, source_set, ship, seq=None, hard_cut=False,
                 blind=False):
        super().__init__()
        self._source = source_set
        self._ship = ship
        self._seq = seq     # records whether we took the WarpVFX hold
        self._hard_cut = hard_cut
        self._blind = blind  # no destination: the ship stays parked

    @_profiled("warp.depart")
    def _do_play(self):
        import App
        src = self._source
        ship = self._ship
        # Whether this departure changes the player's scene: only the
        # player's own warp does, on either branch -- an NPC's (every AI warp
        # takes this spine) moves the NPC alone.
        scene = _is_current_player(ship)
        # An NPC leaving the player's set flashes where it stands.
        if not scene and ship is not None:
            _flash_npc_departure(ship)
        # Burst: the ship is now at warp.
        if not self._hard_cut:
            try:
                from engine.appc import warp_state
                from engine.appc.subsystems import WarpEngineSubsystem
                warp_state.set_state(ship, WarpEngineSubsystem.WES_WARPING)
            except Exception:
                pass
        # 1. Silence looping weapon SFX on every source-set ship (incl. the
        #    player) before its render instances are torn down — otherwise a
        #    bank firing at the moment of warp loops on into transit / the new
        #    system.
        if scene and src is not None:
            for obj in list(getattr(src, "_objects", {}).values()):
                _silence_ship_weapons(obj)
        # 2. Park the player in BC's persistent warp set and render that, so
        #    the lighting/backdrop aggregation (which keys off the
        #    rendered/player set) yields neutral defaults instead of the
        #    source system's sun. The warp set is get-or-create -- it is
        #    never recreated, so a mission's placements/ships already parked
        #    there (spec §1b) survive departure.
        try:
            transit = WarpSequence_GetWarpSet()
            if ship is not None:
                for s in list(App.g_kSetManager._sets.values()):
                    if s.GetObject(ship.GetName()) is ship:
                        s.RemoveObjectFromSet(ship.GetName())
                transit.AddObjectToSet(ship, ship.GetName())
                # Parked for good (blind) or only passing through.
                if self._blind and not scene:
                    _parked_blind.add(ship)
                else:
                    _parked_blind.discard(ship)
            if scene:
                App.g_kSetManager.MakeRenderedSet(_WARP_TRANSIT_SET_NAME)
        except Exception:
            pass
        # The streak holds at its plateau until _TransitReleaseAction: the
        # swap now waits on the queues and the master sequence (spec §1).
        # Player only -- the WarpVFX singleton is the player's tunnel, and an
        # NPC warp must not freeze it. Only with a sequence, whose
        # _TransitReleaseAction is what lets go again.
        if self._seq is not None and _is_current_player(ship):
            try:
                from engine import warp_vfx
                warp_vfx.get().hold()
                self._seq._vfx_held = True
            except Exception:
                pass
        # 3. Drop the source set's RENDER instances. The set itself stands:
        #    departure is not a lifetime operation. BC's region modules delete
        #    a set only in Terminate(), which nothing calls; the bound is the
        #    mission change (host_loop's DeleteAllSets()). Returning to this set
        #    re-realizes it through _realize_hook.
        if scene and src is not None and _teardown_hook is not None:
            try:
                _teardown_hook(src)
            except Exception:
                pass
        # 4. Start preloading the destination for the tunnel to wait on
        #    (_HoldUntilAction). Player only, and only with a sequence -- its
        #    Completed/Abort is what ends the preload.
        if scene and self._seq is not None:
            _begin_preload(self._seq)


def _begin_preload(seq):
    """Begin the destination preload for the player's warp `seq`, which then
    owns it. Fail-open: a preload that will not start never blocks the warp."""
    global _preload_owner
    dest = _set_name_from_module(seq.GetDestination())
    if _preload_begin_hook is None or dest is None:
        return
    try:
        _preload_begin_hook(dest)
        _preload_owner = seq
    except Exception as e:
        from engine import dev_mode
        dev_mode.log_swallowed("warp preload begin", e)


class _ArriveFinalizeAction(TGAction):
    """Silence weapon-fire loops, drop the source set's render instances (if
    departure did not already), and return player control. Neither the
    source set nor the (persistent) warp set is deleted here. Idempotent
    w.r.t. the render teardown so it is safe whether or not
    _WarpDepartAction already ran it."""

    def __init__(self, source_set, ship=None):
        super().__init__()
        self._source = source_set
        self._ship = ship

    @_profiled("warp.arrive_finalize")
    def _do_play(self):
        import App
        src = self._source
        # Arrival: the exit-decel glide starts now, so the ship is dewarping —
        # still non-collidable until the animator finishes and _WarpVfxEndAction
        # clears the state. On the hard-cut path there is no flythrough ship
        # registered, so this correctly stays a no-op.
        try:
            from engine.appc import warp_state
            from engine.appc.subsystems import WarpEngineSubsystem
            if self._ship is not None and warp_state.is_flythrough(self._ship):
                warp_state.set_state(self._ship, WarpEngineSubsystem.WES_DEWARP_ENDING)
        except Exception:
            pass
        # Silence looping weapon SFX before we leave: the warping ship (which
        # has already moved to the destination) plus every ship left behind in
        # the source set, whose RENDER INSTANCES are about to be torn down (the
        # set itself stands). Otherwise a phaser fired at the moment of warp
        # loops forever in the new system.
        _silence_ship_weapons(self._ship)
        # The rest is the player's scene and control: an NPC arriving leaves
        # the source set's ships, render instances and the player's input
        # alone (the SDK returns control only for the player,
        # WarpSequence.py:311-316).
        if not _is_current_player(self._ship):
            return
        if src is not None:
            for obj in list(getattr(src, "_objects", {}).values()):
                _silence_ship_weapons(obj)
        # Drop the source set's render instances if departure did not (the
        # instant path has no departure). The set itself stands -- see
        # _WarpDepartAction step 3.
        if src is not None and App.g_kSetManager.GetSet(src.GetName()) is src:
            if App.g_kSetManager.get_explicit_rendered_set() is not src:
                if _teardown_hook is not None:
                    _teardown_hook(src)
        # The warp set itself is never deleted here -- it is BC's persistent
        # "warp" set (spec §1b): a mission's placements/ships parked there
        # survive arrival, and only MissionLib.DeleteShipsFromWarpSetExceptForMe
        # or a mission change clears it.
        # Undo SDK WarpPressed's RemoveControl (no-op if MissionLib absent).
        try:
            import MissionLib
            MissionLib.ReturnControl()
        except Exception:
            pass


class WarpSequence(TGSequence):
    def __init__(self, ship, dest_module, warp_time, placement, mission=None, episode=None, queues=None):
        super().__init__()
        self._ship = ship
        self._dest_module = dest_module
        self._warp_time = float(warp_time)
        self._placement = placement
        # Mission and episode names are carried from the warp button's
        # SetDestination call, which records the button's mission/episode
        # context so that cross-mission warps later have the context they need.
        self._dest_mission = mission or None
        self._dest_episode = episode or None
        # The five action queues from the button (BC SDK App.py:8723-8738),
        # played at their points by WarpSequence_Create (spec §1).
        self._queues = queues or {k: [] for k in ("before", "before_during", "during", "after_during", "after")}
        self._t_start = None    # game time of Play(); _HoldUntilAction's origin
        self._vfx_held = False  # _WarpDepartAction held the WarpVFX

    def GetShip(self):          return self._ship
    def GetDestination(self):   return self._dest_module
    def GetPlacementName(self):  return self._placement

    def _warp_engine(self):
        ship = self._ship
        get = getattr(ship, "GetWarpEngineSubsystem", None)
        return get() if callable(get) else None

    def Play(self) -> None:
        # Attach BEFORE the actions start so a ConditionWarpingToSet created
        # mid-warp (SetupInitialState reads GetWarpSequence) sees us, and so
        # SetWarpSequence's ET_SET_WARP_SEQUENCE ping reaches the ones that
        # already exist. spec #8: nothing called SetWarpSequence in production.
        engine = self._warp_engine()
        if engine is not None:
            engine.SetWarpSequence(self)
        # _HoldUntilAction measures the nominal transit from here.
        import App
        self._t_start = App.g_kUtopiaModule.GetGameTime()
        super().Play()

    def Completed(self) -> None:
        super().Completed()
        # Stated assumption: BC clears the sequence on arrival. The same
        # ping fires, so the condition re-reads None and turns off.
        self._detach_from_engine()
        self._end_preload()

    def Abort(self) -> None:
        # An aborted warp must not leave ConditionWarpingToSet reading
        # "warping" forever -- mirror Completed()'s detach.
        super().Abort()
        self._detach_from_engine()
        self._end_preload()
        self._release_if_stranded()

    def Stop(self) -> None:
        # A stopped warp ends its preload exactly as an aborted one does.
        super().Stop()
        self._end_preload()
        self._release_if_stranded()

    def _release_if_stranded(self) -> None:
        """A ship spared when its set was deleted (SetManager.DeleteSet:
        this sequence owned it, ships_in_transit) and still in that dead
        set: nothing will carry it out now, so it is released as it would
        have been at the delete (objects.forget_deleted_all; our design,
        Stage 4c fixes). A ship that already left (in the warp set or its
        destination) or was never in a set is untouched."""
        import App
        ship = self._ship
        d = getattr(ship, "__dict__", None)
        if d is None or d.get("_deleted") is True:
            return
        pSet = getattr(ship, "_containing_set", None)
        if pSet is None or any(
                s is pSet for s in App.g_kSetManager._sets.values()):
            return
        from engine.appc.objects import forget_deleted_all
        forget_deleted_all((ship,))

    def _end_preload(self) -> None:
        """End the preload this warp began (the player's), once -- and only
        while it is still the running one."""
        global _preload_owner
        if _preload_owner is not self:
            return
        _preload_owner = None
        if _preload_end_hook is not None:
            try:
                _preload_end_hook()
            except Exception as e:
                from engine import dev_mode
                dev_mode.log_swallowed("warp preload end", e)

    def _detach_from_engine(self) -> None:
        """Clear the engine's warp sequence, but only if it's still us --
        never clobber a newer sequence that has since attached."""
        engine = self._warp_engine()
        if engine is not None and engine.GetWarpSequence() is self:
            engine.SetWarpSequence(None)

    # ── Cross-mission / cross-episode destination ────────────────────────────
    # BC's WarpSequence can target a new mission or episode as well as a new
    # set (WarpSequence_GetDestinationMission 0x0061f7a0,
    # _GetDestinationEpisode 0x0061f810), set via SetEventDestination.
    #
    # WarpSequence_Create takes both from the warp button (execute_warp: the
    # Set Course pick or the mission's SetDestination); a plain set warp
    # leaves them None. They must EXIST and return a real falsy value then:
    # Conditions/ConditionWarpingToMission.py:23 does
    #     if pWarpSequence and (GetDestinationMission() or GetDestinationEpisode())
    # and a missing attribute resolves to a TRUTHY _Stub, which made that
    # condition fire for every warp in the game (heatmap rank 95).
    def GetDestinationMission(self):  return self._dest_mission
    def GetDestinationEpisode(self):  return self._dest_episode


def ships_in_transit() -> set:
    """id()s of the ships a PLAYING WarpSequence holds: from its Play() to
    its Completed/Abort/Stop, the sequence owns its ship -- _WarpDepartAction
    re-adds it to the warp set and the arrival places it in the destination,
    by reference. A set deleted under such a ship (E8M2's DeleteSet while
    Matan's Keldon departs) must not release it (objects.
    forget_deleted_with_sets). Read from the sequences' own fields in the id
    registry, where a playing action stays registered (actions.py): a ship
    with no warp engine warps too, so its engine's GetWarpSequence() is not
    the fact."""
    from engine.core import ids
    out = set()
    for o in ids._registry.copy().values():
        if isinstance(o, WarpSequence) and o.__dict__.get("_playing") is True:
            out.add(id(o.__dict__.get("_ship")))  # owned-guard: WarpSequence's
    return out


def WarpSequence_Cast(obj):
    """SWIG downcast. Returns the object if it IS a WarpSequence, else None.

    Load-bearing for the warp conditions: both
    Conditions/ConditionWarpingToSet.CheckState and .SequenceSet wrap
    GetWarpSequence() in this cast and then branch on `if pWarpSequence`.
    Undefined, it resolved to a truthy _Stub, so a ship with NO warp sequence
    still tested as warping (heatmap rank 62 -- 286 hits, the single
    highest-traffic name in this gap).
    """
    return obj if isinstance(obj, WarpSequence) else None


def WarpSequence_Create(ship, dest_module, warp_time=0.0, placement="Player Start", mission=None, episode=None, queues=None):
    import App
    seq = WarpSequence(ship, dest_module, warp_time, placement, mission=mission, episode=episode, queues=queues)
    dest_name = _set_name_from_module(dest_module)
    # Capture the source set NOW (before the player is moved).
    source = None
    for s in App.g_kSetManager._sets.values():
        if s.GetObject(ship.GetName()) is ship:
            source = s
            break
    # Stage 2 timed flythrough: only when the flythrough is live (toggle AND
    # renderer AND procedural sky, via the host predicate) AND there's a real
    # destination to fly to. The set swap is HELD until the transit ends AND
    # the in-transit queues / master sequence finish (spec §1 "Transit
    # holds"); the begin/end actions drive the WarpVFX manager. Fail-open: the
    # begin/end hook calls are try/excepted, so a VFX failure never blocks the
    # swap chain.
    flythrough = (bool(_vfx_enabled and _vfx_enabled())
                  and not _module_is_empty(dest_module))
    if flythrough:
        src_v = _vfx_vantage_of(source) if (_vfx_vantage_of and source) else None
        dst_v = _vfx_vantage_of(dest_module) if _vfx_vantage_of else None
        heading = _warp_heading(src_v, dst_v)
        t_transit = _transit_duration(src_v, dst_v)
        t_align = _align_duration(ship, heading)
        # The ship turns at its own rate over t_align, then HOLDS aligned until
        # its articulated parts reach their warp pose; only then does the
        # pre-burst boost start (see _parts_warp_time). Everything tied to the
        # jump keys off t_burst.
        t_burst = max(t_align, _parts_warp_time(ship))
        t_hold = t_burst - t_align
        total = t_burst + t_transit
        # Align start: remove control + start VFX (root @ 0). The "Enter Warp"
        # SFX is a separate root scheduled so its in-file flash (~_SFX_ENTER_
        # FLASH_AT into the clip) lands on the BURST (= t_burst), now that the
        # align length is angle-driven (the old fixed-1.5s align kept it in sync
        # by luck). The set-swap is CHAINED behind departure, the in-transit
        # queues, _HoldUntilAction and the exit flash (no earlier than
        # t_burst + t_transit);
        # placement + teardown + exit SFX + VFX-end chain after the swap,
        # firing on arrival.
        # Procedural-sky vantage to fly the backdrop from during transit: the
        # source system's galaxy position (fall back to the destination's when
        # the source is unmapped). None => the sky stays blacked out.
        sky_vantage = src_v if src_v is not None else dst_v
        seq.AddAction(_ClearTargetsAction(ship))
        # Pass the destination vantage too: when both endpoints are mapped the
        # sky vantage travels src->dst and arrives, so the destination's own
        # nebula looms ahead and envelops on exit instead of streaming past.
        seq.AddAction(_WarpVfxBeginAction(ship, heading, t_align, t_transit,
                                          sky_vantage, dst_v, t_hold=t_hold))
        enter_delay = t_burst - _SFX_ENTER_FLASH_AT
        if enter_delay < 0.0:
            enter_delay = 0.0
        seq.AddAction(_WarpSoundAction("Enter Warp", ship), enter_delay)
        # At BURST (t_burst, after the turn and any hold for articulated parts): drop the render instances of the system being left
        # behind and park the player in BC's persistent warp set (spec §1b --
        # not necessarily empty, a mission may have parked ships there), so
        # during the held transit the source system no longer draws or lights
        # the scene (the set itself stands, and its ships keep simulating --
        # see the Plan-2 note on left-behind-ship audibility).
        _add_before_queue(seq)
        depart = _WarpDepartAction(source, ship, seq)
        seq.AddAction(depart, t_burst)
        # Transit is chained, not timed (spec §1 "Transit holds"): departure ->
        # SDK WaitForQueued (player only) -> the in-transit queues -> the
        # mission-change point -> no earlier than 90 % of the nominal transit ->
        # release the streak (the exit flash plays) -> swap 0.1 * t_transit
        # later, at transit end under the flash. The SDK's own WaitForQueued
        # holds for MissionLib's master dialogue sequence; where BC's C++ puts
        # it in the chain is inferred.
        prev = depart
        if _is_current_player(ship):
            wait = App.TGScriptAction_Create("WarpSequence", "WaitForQueued")
            seq.AddAction(wait, prev)
            prev = wait
        prev = _add_transit_queues(seq, prev)
        hold = _HoldUntilAction(seq, t_burst, t_transit)
        seq.AddAction(hold, prev)
        release = _TransitReleaseAction(seq)
        seq.AddAction(release, hold)
        swap = _warp_swap_action(dest_module, ship)
        seq.AddAction(swap, release, 0.1 * t_transit)
        seq.AppendAction(_PlacePlayerAction(ship, dest_name, placement))
        seq.AppendAction(_ArriveFinalizeAction(source, ship))
        # BC's PostWarpEnableMenu clear — the player is in the destination set
        # by now, so this is the clear that holds. Placed at ARRIVAL rather
        # than at the end of the tail below: the reticle must drop the instant
        # you come out of warp, not _T_EXIT_DECEL seconds later.
        seq.AppendAction(_ArrivalClearTargetsAction(ship))
        seq.AppendAction(_ArrivalClearCourseAction(ship, dest_module))
        seq.AppendAction(_ArrivalExitedWarpAction(ship))
        seq.AppendAction(_WarpSoundAction("Exit Warp", ship))
        # The manager keeps running for _T_EXIT_DECEL seconds after arrival to
        # glide the ship from in-system warp speed down to 0; schedule the
        # defensive stop just past that tail (the manager also self-deactivates).
        from engine.warp_vfx import _T_EXIT_DECEL
        seq.AppendAction(_WarpVfxEndAction(ship), _T_EXIT_DECEL + 0.5)
        seq.AppendAction(_EnableHelmMenuAction(ship))
        _append_after_queue(seq)
        return seq

    # Falsy destination => no arrival: no placement, no destination swap (BC's
    # `if pcDestModule != None:` guard covers only the arrival half). The
    # PLAYER's warp then degrades to "nothing happened" and it stays in its
    # current set; an NPC's still departs into the warp set (the `elif`
    # below). Targets are only cleared when a real warp actually happens (real
    # destination). The per-action _do_play guards are the robust floor.
    if not _module_is_empty(dest_module):
        seq.AddAction(_ClearTargetsAction(ship))
    # Same queue order as the flythrough, with no tunnel to hold: the SDK's
    # WaitForQueued (player only) still gates the swap on the master sequence.
    _add_before_queue(seq)
    swap = _warp_swap_action(dest_module, ship)
    prev = None
    if not _module_is_empty(dest_module):
        prev = _WarpDepartAction(source, ship, hard_cut=True)
        seq.AddAction(prev)
    elif (ship is not None and not _is_current_player(ship)
          and getattr(ship, "GetName", lambda: "")() != "player"):
        # An NPC warping "blindly" (no destination: AI Warp with
        # WarpBlindly / WarpBlindlyNoCollisionsIfImpulseDisabled) still LEAVES.
        # BC's WarpSequence.SetupSequence builds the flash, HideShip and
        # MOVE_ACTION_1 ("Place the ship in the warp set") whatever the
        # destination; only the arrival half sits under its
        # `if pcDestModule != None`. Leaving is what posts ET_EXITED_SET,
        # which missions wait on: E2M0 moves on only once both retreating
        # Warbirds have exited Tevron2 (user report 2026-11-03: they turned
        # away and the campaign never progressed). The player's own
        # destination-less warp (the current player, or BC's "player" by
        # name) stays a no-op. The NPC stays parked in the warp set until the
        # mission change drops it (_parked_blind).
        prev = _WarpDepartAction(source, ship, hard_cut=True, blind=True)
        seq.AddAction(prev)
    if _is_current_player(ship):
        wait = App.TGScriptAction_Create("WarpSequence", "WaitForQueued")
        if prev is None:
            seq.AddAction(wait)
        else:
            seq.AddAction(wait, prev)
        prev = wait
    seq.AddAction(swap, _add_transit_queues(seq, prev))
    if not _module_is_empty(dest_module):
        seq.AppendAction(_PlacePlayerAction(ship, dest_name, placement))
        seq.AppendAction(_ArriveFinalizeAction(source, ship))
        seq.AppendAction(_ArrivalClearTargetsAction(ship))
        seq.AppendAction(_ArrivalClearCourseAction(ship, dest_module))
        seq.AppendAction(_ArrivalExitedWarpAction(ship))
    seq.AppendAction(_EnableHelmMenuAction(ship))
    _append_after_queue(seq)
    return seq


def _player_set():
    """The set the player is in now (read at use), or None."""
    import App
    try:
        player = App.Game_GetCurrentPlayer()
        if player is None and _player_hook is not None:
            player = _player_hook()
        return player.GetContainingSet() if player is not None else None
    except Exception:
        return None


def _flash_npc_departure(ship):
    """Warp-in flash for an NPC leaving the player's set (before it leaves)."""
    try:
        pset = _player_set()
        if pset is None or ship.GetContainingSet() is not pset:
            return
        import App
        App.WarpFlash_Create(ship)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("warp-in departure flash failed")


def _begin_npc_arrival(ship, dest, placement_name):
    """An NPC arriving in the player's set slides in from its warp exit point
    and flashes there. Elsewhere it is placed instantly (unchanged)."""
    if _is_current_player(ship) or dest is not _player_set():
        return
    try:
        import App
        from engine.appc.subsystems import WarpEngineSubsystem
        placement = App.PlacementObject_GetObject(dest, placement_name)
        sub = ship.GetWarpEngineSubsystem() if implements(ship, "GetWarpEngineSubsystem") else None
        if placement is None or sub is None:
            return
        sub.SetPlacement(placement)
        sub.SetWarpState(WarpEngineSubsystem.WES_WARPING)
        sub.TransitionToState(WarpEngineSubsystem.WES_DEWARP_INITIATED)
        from engine.appc import warp_state
        App.WarpFlash_CreateWithoutShip(
            dest, sub.GetWarpExitLocation(), sub.GetWarpExitRotation(),
            warp_state.warp_in_radius(ship))
    except Exception:
        import logging
        logging.getLogger(__name__).exception("warp-in arrival failed")


def _is_current_player(ship):
    """Whether `ship` is the player -- the gate on every player-scene effect
    of a warp (rendered set, render teardown, WarpVFX, control, helm menu,
    target menu). Every AI warp (AI/PlainAI/Warp.py) builds the same spine,
    and an NPC's must move only the NPC. Falls back to the host's player
    hook, as execute_warp does, when App has no current player."""
    import App
    try:
        player = App.Game_GetCurrentPlayer()
        if player is None and _player_hook is not None:
            player = _player_hook()
    except Exception:
        return False
    return player is not None and player is ship


def queue_before(seq, queues):
    """The button's "before" queue: roots, at their delays from the start.
    Shared by the tunnel and the dash (engine/appc/dash.py)."""
    for action, delay in queues.get("before", ()):
        seq.AddAction(action, delay)


def queue_transit(seq, queues, prev):
    """Chain before-during -> during -> after-during after `prev` (None =>
    the first is a root). Returns the last action added, or `prev` when the
    three queues are empty. Shared by the tunnel and the dash."""
    for key in ("before_during", "during", "after_during"):
        for action, delay in queues.get(key, ()):
            if prev is None:
                seq.AddAction(action, delay)
            else:
                seq.AddAction(action, prev, delay)
            prev = action
    return prev


def queue_after(seq, queues):
    """The button's "after" queue, appended at their delays. Shared by the
    tunnel and the dash."""
    for action, delay in queues.get("after", ()):
        seq.AppendAction(action, delay)


def _add_before_queue(seq):
    """The button's "before" queue: roots, at their delays from the start."""
    queue_before(seq, seq._queues)


def _add_transit_queues(seq, prev):
    """Chain before-during -> during -> after-during -> _MissionChangePoint
    after `prev` (None => the first is a root). Returns the last action."""
    prev = queue_transit(seq, seq._queues, prev)
    point = _MissionChangePoint(seq)
    if prev is None:
        seq.AddAction(point)
    else:
        seq.AddAction(point, prev)
    return point


def _append_after_queue(seq):
    """The button's "after" queue: after control returns, at their delays."""
    queue_after(seq, seq._queues)


def find_set_course_menu():
    """The live Helm > Set Course menu, or None before the bridge builds it.

    Same walk MissionLib.GetSystemOrRegionMenu:2582-2593 does, minus the bridge
    character: straight off the TacticalControlWindow, so it works whether the
    menus were built by HelmMenuHandlers.CreateMenus or by a test. Labels come
    from Bridge Menus.tgl for the same reason the SDK loads it — they are
    localized, and a hardcoded "Helm" would miss on a translated build.

    None (never a truthy _Stub) when anything is missing: callers treat it as
    "no mission override recorded" and fall back to BC's default placement.
    """
    import App
    try:
        tcw = App.TacticalControlWindow_GetTacticalControlWindow()
        db = App.g_kLocalizationManager.Load("data/TGL/Bridge Menus.tgl")
        try:
            helm = tcw.FindMenu(db.GetString("Helm"))
            if helm is None:
                return None
            return helm.GetSubmenuW(db.GetString("Set Course"))
        finally:
            App.g_kLocalizationManager.Unload(db)
    except Exception as _e:
        from engine import dev_mode
        dev_mode.log_swallowed("find Set Course menu", _e)
        return None


def set_course_placement(button, dest_module) -> None:
    """Record on the warp button where `dest_module` should drop the player out,
    and which mission (if any) that course starts.

    Called when a course is plotted. In stock BC the SortedRegionMenu's own
    course button carried this across; our CEF Set Course modal replaced those
    buttons, so the engine performs the same carry here.

    Always assigns — including the defaults — because one warp button serves
    every course in the game. Plotting an un-overridden system after an
    overridden one must not inherit the previous arrival point, mission, or
    episode.
    """
    from engine.appc.tg_ui.st_widgets import DEFAULT_ARRIVAL_PLACEMENT
    path = _region_menu_path(dest_module, find_set_course_menu())
    menu = path[-1] if path else None
    button.SetPlacementName(
        menu.GetPlacementName() if menu else DEFAULT_ARRIVAL_PLACEMENT)
    # BC's "warping here starts mission X" (SortedRegionMenu.SetMissionName /
    # SetEpisodeName, 67 SDK sites). Always assigned, like the placement, so a
    # plain course never inherits a previous one's mission (spec §1). Unlike
    # the placement, a region inherits its system menu's names.
    button.set_course_mission(_inherited_name(path, "GetMissionName"),
                              _inherited_name(path, "GetEpisodeName"))


def _inherited_name(path, getter):
    """The mission (or episode) name for the innermost SortedRegionMenu in
    `path`, inheriting the nearest ancestor region menu's name when it has
    none of its own; "" when no menu on the path is named.

    SDK missions name the SYSTEM menu (Systems/Utils.CreateSystemMenuInternal
    builds it on sSystemRegion), but for a multi-region system the star map
    offers only its region children, which carry no names -- so without the
    inheritance only the region equal to sSystemRegion would start the
    mission (E1M2 -> Episode 2 via Tevron, E2M1/E2M3/E3M2 via Vesuvi). Argued
    from the SDK authors' intent -- they name the system, not one region;
    BC's C++ lookup is unknown (inferred). Name by name: a region's own
    mission wins, and it still inherits the system's episode."""
    for menu in reversed(path):
        name = getattr(menu, getter)()
        if name:
            return name
    return ""


def region_menu_for_destination(dest_module, course_menu):
    """The live SortedRegionMenu offering `dest_module`, or None when the Set
    Course subtree has no such entry (or doesn't exist yet).

    BC keeps the mission's arrival/mission/episode overrides on the menu, not
    on the destination: MissionLib.LinkMenuToPlacement resolves a system (or a
    region inside it) to its SortedRegionMenu and calls SetPlacementName on
    it, and SetMissionName/SetEpisodeName follow the same pattern. So the
    lookup is "find the region menu that offers this destination module" — a
    walk of the LIVE Set Course subtree, deliberately not a module->menu
    registry, because a registry outlives the mission that filled it and the
    menu tree is rebuilt per mission (see the SDK's own ClearSetCourseMenu).

    Recursive: a system menu can hold per-region submenus, and
    GetSystemOrRegionMenu links either level.
    """
    path = _region_menu_path(dest_module, course_menu)
    return path[-1] if path else None


def _region_menu_path(dest_module, course_menu):
    """The SortedRegionMenus from the outermost down to the one offering
    `dest_module` (see region_menu_for_destination), or [] when none does."""
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu
    if not dest_module or course_menu is None:
        return []
    target = str(dest_module)

    def _walk(node):
        if isinstance(node, SortedRegionMenu):
            if node.GetRegionModule() == target:
                return [node]
        # __dict__ read, not getattr: the node's own children only (iterating
        # a _Stub never terminates).
        # STMenu stores children flat; TGPane stores (child, x, y) triples —
        # the Set Course subtree is menus, but it hangs off panes, so accept
        # both rather than depend on which one a caller hands us.
        for entry in node.__dict__.get("_children", []):  # owned-guard: UI widget, not a subsystem
            child = entry[0] if isinstance(entry, tuple) else entry
            found = _walk(child)
            if found:
                if isinstance(node, SortedRegionMenu):
                    return [node] + found
                return found
        return []

    return _walk(course_menu)


def placement_name_for_destination(dest_module, course_menu):
    """The arrival placement a mission has linked to `dest_module`, or the
    default when it has not linked one.

    Fail-soft. Every caller is on the warp path, where the sane degradation is
    BC's own default arrival rather than an exception — the same reason
    WarpSequence_Create's `placement` argument has a default at all.
    """
    from engine.appc.tg_ui.st_widgets import DEFAULT_ARRIVAL_PLACEMENT
    menu = region_menu_for_destination(dest_module, course_menu)
    return menu.GetPlacementName() if menu else DEFAULT_ARRIVAL_PLACEMENT


def execute_warp(button, event=None):
    """Builds and plays the warp spine for the button's destination.

    Called by `engine.appc.warp_button.engage` — the last step of the
    ET_WARP_BUTTON_PRESSED chain (spec §1), which stands in for SDK
    WarpPressed rather than being registered as a handler alongside it."""
    import App
    dest = button.GetDestination()
    if not dest:
        return
    player = App.Game_GetCurrentPlayer()
    if player is None and _player_hook is not None:
        player = _player_hook()
    if player is None:
        return
    # The button carries the mission's arrival placement (set when the course
    # was plotted). This used to be the hardcoded literal "Player Start", which
    # silently discarded every MissionLib.LinkMenuToPlacement override — most
    # visibly E1M1's, dropping the player 93 km from the Starbase 12 nav point
    # instead of the scripted 312 km.
    placement = button.GetPlacementName()
    mission = button.get_mission_name() or None
    episode = button.get_episode_name() or None
    queues = button.take_queues()
    # Same-system Set Course: the dash, not the tunnel (in-system-warp spec
    # §2; rule C keeps the tunnel for anything else). start_set_course
    # returns False when it cannot dash, and the tunnel runs as before.
    from engine.appc import dash
    if dash.is_same_system_dash(player, dest, mission, episode) and \
            dash.start_set_course(
                player, App.g_kSetManager.GetSet(_set_name_from_module(dest)),
                placement, queues, button=button, course=dest):
        return
    WarpSequence_Create(player, dest, button.GetWarpTime(), placement,
                        mission=mission, episode=episode,
                        queues=queues).Play()
