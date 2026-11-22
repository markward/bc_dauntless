"""The player's Set Course dash within one system (in-system-warp spec §2).

A Set Course whose destination region lies in the player's own mapped
system, and which names no mission or episode, does not take the tunnel:
the player flies the real system on a ``WarpFlight`` (engine/appc/
warp_flight.py) and drops out at the destination's arrival placement, at
rest, facing its travel direction; the arrival turn then swings it onto the
placement's rotation at its impulse turn rate (see the section at the end).
``warp.execute_warp`` forks here; everything else (rule C) keeps the tunnel.

Warp on Heading (``start_heading``) is the other dash: no destination and no
align -- it cruises through the "Enter Warp" pre-roll (and any parts hold),
then engages along the nose at HEADING_DASH_GUPS and runs
until a body ahead drops it out (at the body's region-arrival range, keeping
the impulse speed engaged at) or 0 / All Stop drops it out at rest.

Phases, all driven from ``tick`` once per frame:

* **align** -- the ship is held where it is and swung onto the path's first
  direction over ``warp._align_duration`` (the tunnel's own turn length);
* **parts hold** -- a ship whose articulated parts are not yet in their warp
  pose enters ``WES_WARP_INITIATED`` at the press and does not engage until
  they have settled (``_parts_time``): a Set Course dash holds aligned after
  its (unslowed) turn, a heading dash cruises on at its impulse speed. No
  parts, no hold, and no early warp state;
* **sound pre-roll** -- "Enter Warp" starts, attached to the ship,
  ``warp._SFX_ENTER_FLASH_AT`` s before the engage so its crack lands on it
  (BC WarpSequence.py:79-89 starts it at fEntryDelayTime - 1.5); the engage
  is therefore never sooner than that after the press (``_Dash.t_engage``).
  A heading dash cruises through it as through a parts hold;
* **engage** -- weapon loops silenced, ``WES_WARPING``, the flight begins,
  the button's queues start (``_on_engage_fx`` is the flash/sound hook);
* **flight** -- the flight moves the ship (~10 s: ``set_course_speed``);
* **drop-out** -- ``drop_out``, run once for a flight that ended for ANY
  reason (arrival, the 0 key, All Stop, or an AI order, which ends it
  through ``ShipClass._end_in_system_warp``).

A dash stopped during its align, or whose player dies (dying or dead, the
``ship_death._out_of_action`` test) at any point, is **cancelled** instead:
no hand-off, no ET_EXITED_WARP, no queue played -- and a dash that never
engaged hands the button's queues back, since none of them started.

Hand-offs are deferred for the whole dash (engine/systems/handoff.py) and
done here at the drop-out, so the order is ET_EXITED_SET, ET_ENTERED_SET,
then ET_EXITED_WARP (spec §3).

Where the button's queues play (spec §2): "before" at engage; "before_during"
-> "during" -> "after_during" chained from engage with no hold (a dash has no
transit to hold); "after" at drop-out.

The dash's state lives on the player (``player.__dict__["_dash"]``), never
in a module global, so nothing outlives the ship.

THE DASH IS C (C runtime phase 2 Task 15; native/src/host/travel_native.h
"THE DASH"): its record (``_dauntless_host.Dash``), its state machine and
every ship-state write (the setpoints, the velocity, the speed, the pose,
the warp state, the flight) are native; the entry points below are its
bindings. What stays here is what the C CALLS, by module attribute looked up
at call time (the tests and the contract recorder replace some): the
presentation hooks (``_on_engage_fx``, ``_on_drop_out_fx``,
``_on_cancel_fx``, ``_start_enter_warp``), the SDK and UI glue (the conn's
take, the Helm entries, the button's queue sequences, the bodies' arrival
ranges) and the same-system predicate.
"""
from __future__ import annotations

import math

import _dauntless_host as _h

_logged_body_fallback = False

# ── the C dash's entry points ──────────────────────────────────────────────
is_dashing = _h.dash_is_dashing
is_arrival_turning = _h.dash_is_arrival_turning
cancel_arrival_turn = _h.dash_cancel_arrival_turn
start_set_course = _h.dash_start_set_course
start_heading = _h.dash_start_heading
tick = _h.dash_tick
drop_out = _h.dash_drop_out
abandon = _h.dash_abandon
_state = _h.dash_state

ARRIVAL_ALIGNED_RAD = _h.DASH_ARRIVAL_ALIGNED_RAD


# ── hooks (ruling R3) ──────────────────────────────────────────────────────
#
# Weapon-loop silencing already happened at engage (warp._silence_ship_
# weapons, called from the C engage -- ruling R3 says Task 6 must not
# duplicate it). These hooks own only the screen flash / dust-smear /
# nacelle-glow clock (engine.dash_vfx) and the departure/arrival sounds,
# played attached to the ship as the tunnel's _WarpSoundAction and BC's
# WarpSequence.py do (warp._play_attached): the dash leaves at 10,000+
# GU/s, so an unattached LS_3D play is left behind before its crack. Gated
# on warp._is_current_player like every other player-scene effect in
# warp.py -- the dash is player-only today (spec §4 "NPCs: Player only for
# now"), so this is a defensive match to that convention rather than a
# live branch.

def _start_enter_warp(player):
    """"Enter Warp" on the player's ship, _SFX_ENTER_FLASH_AT before the
    engage; its playing handle, or None."""
    from engine.appc import warp
    if not warp._is_current_player(player):
        return None
    return warp._play_attached("Enter Warp", player)


def _on_engage_fx(player) -> None:
    """Engage flash (Task 6). "Enter Warp" is already playing: it started
    its pre-roll before the engage (_start_enter_warp)."""
    from engine.appc import warp
    if not warp._is_current_player(player):
        return
    import App
    from engine import dash_vfx
    dash_vfx.get().engage(App.g_kUtopiaModule.GetGameTime())


def _on_drop_out_fx(player) -> None:
    """Drop-out flash + "Exit Warp", attached to the player (Task 6)."""
    from engine.appc import warp
    if not warp._is_current_player(player):
        return
    import App
    from engine import dash_vfx
    dash_vfx.get().drop_out(App.g_kUtopiaModule.GetGameTime())
    warp._play_attached("Exit Warp", player)


def _on_cancel_fx() -> None:
    """A dash that ends with no drop-out (cancelled; the player swapped
    away) drops its VFX at once: nothing else would ramp the dust smear cap
    and the nacelle glow back down. Not gated on the current player -- the
    clock only ever runs for the player's dash, and after a player swap the
    ship being cancelled is no longer the current player."""
    from engine import dash_vfx
    dash_vfx.reset()


# ── SDK and UI glue (the C dash calls these) ───────────────────────────────

def _take_conn(player) -> None:
    """The Helm has the conn (ruling R12): drop the targets and stand the
    player's AI down exactly as the tunnel's _ClearTargetsAction does at the
    start of its sequence -- clear FIRST, then stand down (see
    warp._stand_down_player_ai for why the order matters)."""
    from engine.appc import warp
    warp._clear_all_targets(player)
    warp._stand_down_player_ai(player)


def _enable_helm_menu() -> None:
    """warp_button.engage greyed the whole Helm menu (WarpPressed's
    SetDisabled); a Set Course dash disables only its entries (dash_helm)."""
    from engine import bridge_officers
    bridge_officers.enable_helm_menu()


def _helm_sync(player) -> None:
    from engine.appc import dash_helm
    dash_helm.sync(player)


def _play_engage_queues(queues) -> None:
    """Where the button's queues play (spec §2): "before" at engage;
    "before_during" -> "during" -> "after_during" chained from engage with
    no hold (a dash has no transit to hold)."""
    import App
    from engine.appc import warp
    seq = App.TGSequence_Create()
    warp.queue_before(seq, queues)
    warp.queue_transit(seq, queues, None)
    seq.Play()


def _play_after_queue(queues) -> None:
    """The "after" queue, at the drop-out."""
    import App
    from engine.appc import warp
    seq = App.TGSequence_Create()
    warp.queue_after(seq, queues)
    seq.Play()


def _heading_standoffs(player) -> dict:
    """{body name: standoff from its centre} for the player's heading
    flight (rulings R1, R9): its arrival range (``handoff.arrival_range``:
    the distance to its owning region's "Player Start", system
    coordinates) -- where the tunnel would frame it; any other body (a
    star, a body whose region is not loaded) one radius above the surface
    (the flight's 2 x radius). A body whose arrival range already holds the
    ship at engage (it starts there) uses radius + clearance instead, so the
    dash neither ends on its first tick nor passes through the body.

    R14 (cutting the standoff so the drop point lands inside the region's
    sphere) is retired (Mark, 2026-09-28): a region now contains every point
    within reach of a body it owns (handoff.region_reach), and the arrival
    range is always inside that reach, so a drop-out there hands off from
    any direction.

    Computed once, at the press: the flight's ray never changes, so each
    drop point measured from the centre is the same from every point along
    it."""
    from engine.systems import frames, handoff, resolve
    f = frames.frame_of(frames.containing_set(player))
    m = (resolve.map_of(f.key[1])
         if f is not None and f.key[0] == "system" else None)
    here = frames.system_position(player)
    here = tuple(here[1:]) if here is not None else None
    table = {}
    for b in (m.bodies if m is not None else ()):
        sd = handoff.arrival_range(b)
        if sd is None:
            continue
        centre = tuple(float(c) for c in b.position_gu)
        if here is not None and sd >= math.dist(here, centre):
            sd = b.radius_gu + _h.warp_clearance_gu(b.radius_gu)
        table[b.name] = float(sd)
    return table


def _log_body_fallback(dest_set) -> None:
    global _logged_body_fallback
    from engine import dev_mode
    if dev_mode.is_enabled() and not _logged_body_fallback:
        _logged_body_fallback = True
        print("[dash] no body-free path to %s; taking the tunnel"
              % dest_set.GetName(), flush=True)


# ── queries ────────────────────────────────────────────────────────────────

def is_same_system_dash(player, dest_module, mission, episode) -> bool:
    """Whether a Set Course to ``dest_module`` dashes instead of tunnelling:
    the player is in a mapped region, the destination set is loaded and in
    the same system, and the course names no mission or episode (a mission
    change needs the transit -- rule C)."""
    if mission or episode or player is None:
        return False
    import App
    from engine.appc import warp
    from engine.systems import frames, region_hooks, resolve
    src = frames.containing_set(player)
    if src is None or not region_hooks.is_mapped(src):
        return False
    system = resolve.system_of(src.GetName())
    dest_name = warp._set_name_from_module(dest_module)
    if system is None or dest_name is None:
        return False
    if resolve.system_of(dest_name) != system:
        return False
    return App.g_kSetManager.GetSet(dest_name) is not None
