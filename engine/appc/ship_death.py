# engine/appc/ship_death.py
"""Ship death sequence — BC's explosion cascade, then removal.

Single owner of the dying -> dead transition. `begin(ship)` starts the throes
(and the death cascade); `advance(dt)` ticks every dying ship and, when its
timer expires, marks it dead (which fires ship_lifecycle.publish_destroyed),
broadcasts ET_OBJECT_DESTROYED, and removes it from its set. Plugs into the
per-frame _advance_combat hub the same way hit_vfx / particles do.

The throes window is no longer a fixed 5 s: `engine.appc.death_cascade` rolls
BC's 5-15 s per ship (honouring a mission-set lifetime), and drives the storm of
explosions that carves the hull open while it dies. That module owns everything
visual about a death; this one owns the lifecycle.

See docs/superpowers/specs/2026-06-11-ship-death-sequence-design.md and
engine/appc/death_cascade.py.
"""

import _dauntless_host as _h

import engine.dev_mode as dev_mode
from engine.appc import ai_teardown, death_cascade, explosion_lights

# There is no selectable window after the throes. On the original exe the
# player's target clears and the reticule vanishes on the SAME SAMPLE the
# dying phase ends (stbc-oracle bible §12.2a V7, `camera_kill/*`); a five-
# second "linger" in which the dead hull stayed in the target list, locks and
# reticule kept, used to sit here and read live as the reticule hanging on
# the wreck. The hull itself still stays, as a hulk (below).
WRECK_LINGER_DURATION = 0.0   # kept as a name for callers that drive a death
                              # to completion; the phase is gone

# How many dead hulls stay in the world at once. Oldest evicted.
#
# BC removed the hull the moment the death lifetime expired. Five quiet
# seconds after a 5-15 s death reads as vanishing on the spot, so a dead hull
# STAYS as a hulk — scenery, not a target.
#
# Persisting costs nothing to wire — both the renderer's instance reaper and
# the collision roster walk set membership with no dead filter, so a
# hull left in its set keeps drawing and colliding by construction. It does
# cost per frame, though: every hulk is a full hull draw plus collision pairs.
# Hence a cap rather than true permanence; a long fight cannot grow the scene
# without limit. This is a deliberate DEVIATION from BC, not recovered
# behaviour. The C walk's constant (death_walk_core.h kMaxHulks).
MAX_HULKS = _h.DEATH_MAX_HULKS

# The longest throes BC can roll. Callers that need to drive a death to
# completion (tests, teardown) advance by this rather than by a per-ship value
# they cannot know — the throes are randomised per ship now.
MAX_THROES_DURATION = death_cascade.THROES_MAX

# The registry of in-progress death sequences is NATIVE (native App layer
# Stage 9+10 Task C1; spec 2026-11-19-native-app-stage9-10-design.md §6.2):
# native/src/host/death_walk{,_core}.h own the table and walk it at
# advance()'s call site (cb.death, before K1 / K2), calling one Python body
# per due item: death_cascade._fire_blast per blast, death_cascade._fire_final
# for the barrage, and, at the throes' end, _mark_dead's sequence (SetDead,
# the AI teardown with ai_teardown.release_tree, _end_in_system_warp,
# _broadcast_destroyed) and the lock scan in C; _remove for an evicted hulk.
# The callouts are looked up by name at every call (death_walk.h), so a
# replaced module attribute is the one called.
#
# entries() reads the table back: [{"ship", "phase" ("throes" | "hulk"),
# "time_left", "cascade": None | {"duration", "elapsed", "blasts",
# "next_index", "last_sound_at", "final_fired", "rand"}}].


# THE BODIES ARE C (C runtime phase 2 Task 12 slice 3; native/src/host/
# death_native.h THE THROES), statement for statement:
#
# _out_of_action(ship): True when `ship` is dying or dead -- the single
#   definition of 'inert' the AI and weapon gate sites call. MRO-guarded
#   (engine.core.ids.implements), NOT hasattr-guarded: IsDying / IsDead are
#   DamageableObject surface, and a Waypoint / Planet / LightPlacement has
#   neither.
# begin(ship, killer=None): the death sequence; idempotent (a ship already
#   dying or dead is ignored). SetDying(True); BC's window
#   (death_cascade.roll_duration, honouring a set lifetime) and the
#   cascade's plan against it into the native walk's entry; the mission's
#   death script (RunDeathScript) in the presentation scope (ruling R1),
#   raise-safe; ET_OBJECT_EXPLODING with the killer's id (friendly-fire
#   attribution, MissionLib.ObjectStartedExploding); then SPLASH queued, so
#   every death splashes once AFTER its EXPLODING handlers ran (native
#   damage M2).
# deliver_splash(ship): SPLASH's delivery, splash_damage.apply raise-safe.
_out_of_action = _h.death_out_of_action
begin = _h.death_ship_begin
deliver_splash = _h.death_deliver_splash


def _clear_target_locks(dying) -> None:
    """Release every lock held ON the dying ship: the target itself and the
    targeted-subsystem lock (which BC stores on the FIRING ship — see
    player.SetTargetSubsystem). The player's HUD reticle and tracking camera
    follow GetTarget, so they drop automatically. Raise-safe.

    Native (Stage 9+10 Task C1, death_walk.h THE LOCK SCAN): every ship in
    iter_ships() order other than `dying` whose target is it gets
    SetTarget(None) then SetTargetSubsystem(None); one swallow around the
    scan."""
    _h.death_clear_locks(dying)


# ship_death.advance(dt): tick every in-progress death sequence. A 'throes'
# entry that expires becomes a hulk on the spot: the death-marker fires,
# every lock on it is released (V7: the target and reticule clear on the
# same sample as BC's removal), and the hull stays in its set as scenery
# until evicted (MAX_HULKS, oldest first, through _remove). The walk is C
# (death_walk_core.h advance, the deleted body statement for statement).
advance = _h.death_advance


def _mark_dead(ship) -> None:
    """End of throes: mark the ship dead and broadcast ET_OBJECT_DESTROYED so
    mission logic and ship_lifecycle.publish_destroyed (fired by SetDead) run
    on schedule.

    Also tears down the ship's AI tree (spec #15): nothing outside ships.py
    ever touches the AI slot, so a destroyed ship's tree otherwise stays
    installed on the hulk forever, and its Warp leaf never runs LostFocus
    (which re-enables the collisions it disabled) — a killed ship mid-warp
    would end up permanently non-collidable.

    Tear the AI down the way ClearAI does — LostFocus down the tree (Warp's
    re-enables collisions, FireScript's stops firing) and detach — but
    WITHOUT ET_AI_DONE: that event means "the tree finished", and missions
    gate beats on it. A ship that died did not finish its orders. Then the
    tree is released here, as the delete does (ai_teardown.release_tree):
    until a collection, a dead tree's ConditionTimers (each in a cycle with
    its condition) kept firing ET_AI_TIMER
    (tests/integration/test_presentation_rng_falsifier.py).

    Native (Stage 9+10 Task C1, death_walk.h _MARK_DEAD): SetDead, the
    tree's deactivation (aitree's detach), release_tree, `_ai = None`, the
    in-system warp's abort, ET_OBJECT_DESTROYED."""
    _h.death_mark_dead(ship)


# _remove(ship): end of linger -- every lock on the wreck released, the
#   ship removed from its set by NAME only if the entry is this ship (a
#   rebuilt namesake survives; its own swallow), then
#   objects.broadcast_object_deleted. Locks clear while the handle is still
#   in the set, and EXITED_SET precedes ET_DELETE_OBJECT_PUBLIC (the 2026-09-19
#   NPC AI contract review M5). C (death_native.h).
_remove = _h.death_remove


# forget(ship): drop every death-sequence entry for `ship` without touching
# the ship or its set, so a ship being rebuilt or replaced is never killed or
# evicted later. In place under a running walk, as the old `_active[:] =`.
forget = _h.death_forget

# The table, read back (fresh dicts; see the registry note above).
entries = _h.death_entries


#: retire(ship): immediate removal, no throes / linger -- _mark_dead
#: (SetDead, ET_OBJECT_DESTROYED) then _remove. The lifetime countdown's
#: (engine.appc.object_lifetime). C (death_native.h).
retire = _h.death_retire


def is_targetable_wreck(ship) -> bool:
    """True while `ship` is dying or is a dead wreck still worth selecting.

    The HUD target list uses this to keep a dying ship selectable through
    its throes. Hulks are excluded deliberately: they persist for the rest of
    the battle, and a target list that fills with corpses is worse than one
    with no wrecks in it at all.

    Identity match against the active registry; no engine calls, so it is safe
    to call on any object."""
    return _h.death_is_targetable_wreck(ship)


#: _broadcast_exploding(ship, killer=None): ET_OBJECT_EXPLODING the instant
#: the throes begin (source == destination == ship; the killer's GetObjID,
#: else App.NULL_ID, as the firing player). _broadcast_destroyed(ship):
#: ET_OBJECT_DESTROYED at removal. Both raise-safe; C (death_native.h).
_broadcast_exploding = _h.death_broadcast_exploding
_broadcast_destroyed = _h.death_broadcast_destroyed


def reset() -> None:
    """Clear the registry (mission swap / test teardown).

    Also clears the explosion-light registry: a ship that died in the
    previous mission would otherwise keep lighting the next one from its
    old world position.
    """
    _h.death_reset()
    explosion_lights.reset()


def install_walk() -> None:
    """Register the death walk's callouts (death_walk.h death_install): each
    a (holder, name) pair the C walk looks up at every call. Called once,
    below."""
    _h.death_install((death_cascade, "_fire_blast"),
                     (death_cascade, "_fire_final"),
                     (ai_teardown, "release_tree"),
                     (_this, "_broadcast_destroyed"),
                     (_this, "_remove"),
                     (dev_mode, "log_swallowed"))


import sys as _sys  # noqa: E402

_this = _sys.modules[__name__]
install_walk()
