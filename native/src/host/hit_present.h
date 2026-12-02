// native/src/host/hit_present.h
//
// HIT_PRESENT delivered natively (native App layer Stage 9+10 Task D5; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2 D5,
// §15 items 1 and 5). The effect drain (effect_drain.h) calls the body with
// the entry's operand tuple, already resolved (the layout of tests/helpers/
// effect_operands.py hit_present_operands: no Python decode). What the deleted hit_feedback.present
// -> dispatch did, in its order:
//
//   1. classify: CRITICAL when a transition was given and the primary
//      subsystem is not the ship's hull (the ship row's _hull), SHIELD when
//      only the shields absorbed, else HULL;
//   2. the shield flash: the absorbed fraction (absorbed_shields / damage,
//      0 for damage <= 0) at least SHIELD_IMPACT_MIN_ABSORBED_FRACTION, the
//      hit given an instances map and the ship row's obj_iid an instance:
//      the shield_hit body at the shield point (else the hit point) in VIEW
//      coordinates, intensity shield_impact_intensity(weapon, single) x the
//      fraction, radius the shield radius (else the radius);
//   3. severity not SHIELD: the hull visual (hull_impact_visual below, ONE
//      body shared with K2's rests, k2_present.h: E1 review M4), then the
//      hull smoke's gates (a weapon with a roll, not a rock, the effect level
//      at least MEDIUM, a normal, the beam throttle keyed (ship, source)
//      BEFORE the roll, the roll rand(10) < threshold on P, an instance, the
//      body anchor) -> callout hull_hit_smoke._emit_smoke(ship, body point,
//      body normal);
//   4. the audio edge keyed (ship, severity) on the game clock -> callout
//      hit_feedback._play_audio(Severity, point, weapon_type) on an edge;
//   5. the camera kick (D2's camera shake) when the ship row is the player's
//      (the player_handle global) and the severity not SHIELD;
//   6. persist_decal, hull damage, a normal and an instance: the decal
//      (throttle keyed (ship, decal class), the damage_decal_add body), then
//      for a structural hit the plating wear in THE PENDING TABLE below,
//      inside its own swallow ("hull wear");
//   7. severance: structural, hull damage, a normal, persist_decal, an
//      instance map, the ship row's obj_eligible (K4's verdict) and an
//      instance: the body point -> part_severance.record_hit(ship, iid,
//      body point, absorbed_hull), the C body (breakup_native.h), called
//      directly.
//
// THE SWALLOW (hit_feedback.present's): an Exception out of the body ends it
// and goes to dev_mode.log_swallowed("hit_feedback.dispatch", e); anything
// else propagates (the drain's error rules). What was presented before it
// stays presented (D2 review Low-3): a row iid that is not an InstanceId
// (A1's -2) raises TypeError where the deleted Python's first host_io call
// with it raised.
//
// THE CALLOUTS: only _play_audio and _emit_smoke run Python; each is looked
// up on its module (sys.modules, imported if absent) at the call, so a
// patched one is called. The part check (hull_breakup.after_wear) and the
// severance (part_severance.record_hit) are C bodies (breakup_native.h),
// called directly (Ruling OVR-1 option A; checkpoint A sweep A2): a patch of
// either module attribute is seen by Python callers only; TEST-ONLY
// observers stand in for them (breakup_native.h THE PART-CHECK OBSERVERS).
// A swallowed error goes to the C log_swallowed (dev_log.h), called directly
// (Ruling OVR-1 slice 4f: no callout, so a patch of dev_mode.log_swallowed
// is not called). A HIT_PRESENT that opens
// none of their gates enters no Python frame.
// CLASSIFIED (Ruling OVR-12; checkpoint A sweep): both remaining callouts
// are KEPT. hit_feedback._play_audio is the Python audio layer's entry and
// hull_hit_smoke._emit_smoke the Python particle layer's: presentation, our
// own code rather than SDK script, staying Python until those layers move.
// Neither is a callback to retire here; the two that were (after_wear,
// record_hit) are the direct C calls above.
//
// STATE READS ARE ROWS (the patch rule): the hull handle, obj_iid,
// obj_eligible, is_rock and _containing_set of the ship's Object row, the
// player_handle global, and the instance's own VIEW offset (the sim source's
// sim_view_offset: the frame its translation is in) for the deleted
// _mesh_xyz's frames.view_offset (our design: equal to it whenever the host
// pushed the view it is drawn in, i.e. except between a view change and the
// next sync). A ship with no Object row has no hull, no instance and is no
// player (only test doubles are row-less). The game clock is
// float(App.g_kUtopiaModule.GetGameTime()) through the C getters, 0.0 on an
// Exception (damage_decals.current_game_time).
//
// THE THROTTLES are keyed by the Object row handle (an object with no row: by
// its address; spec §14 Q4, a cosmetic difference: a handle is never
// recycled): the audio edge (ship, severity), the decal (ship, class), the
// smoke (ship, source). hull_breakup keeps its own id() throttle.
//
// THE PENDING TABLE (hull_wear's _pending, §15 item 5): per ship, in insertion
// order (a dict's), a phaser's held wear in the ship's body frame. Holds the
// ship strongly (an untracked C root: nothing reaches the table from the
// ship, so no cycle), released when sent or at hull_wear.reset (the mission
// swap, the per-test reset). hull_wear.drain (per frame) is the native walk
// over it (drain() below). No raw pointer into it is held across a callout:
// an entry is taken out before it is sent.
//
// Every number and threshold is Python's, pushed at hit_feedback's import
// (hit_present_install); hull_wear.PHASER_RATE / COLLISION_MIN_HULL_DAMAGE
// (Developer Options -> Hull damage) are read from hull_wear's module dict
// at use, as the module read them. Built -ffp-contract=off
// (DAUNTLESS_HOST_EXACT_FP_SOURCES): the arithmetic is the deleted Python's.
// Main thread only, the GIL held. Off it the writer bindings (the install,
// hull_wear_drain / _reset, the three throttle resets) refuse FIRST, and the
// body is reached through the effect drain's flush or its direct delivery,
// both of which refuse off it first (AB-2; checkpoint A sweep A10; Ruling
// CPA-17 OD-T3; fix round 1 m1).
#pragma once

#include <array>
#include <cstdint>
#include <optional>

#include <pybind11/pybind11.h>

#include "scenegraph/instance.h"

namespace dauntless::host::hit_present {

using V3 = std::array<double, 3>;

// hit_present_install / hull_wear_* / the TEST readbacks; attaches the body
// to the effect drain (set_native_body(HIT_PRESENT)).
void install(pybind11::module_& m);

// The hull visual (hit_feedback._hull_impact_visual), ONE body for
// HIT_PRESENT and K2's resting contacts (k2_present.h). `point` set-local,
// `view_offset` the instance's (nullopt or zero: the point itself), `iid`
// the instance or nullopt; the anchor is world_to_body of the VIEW point
// (reported "world_to_body"), the spawn D2's hit_append (reported
// "hit_vfx"). Throws std::logic_error before hit_present_install.
struct HullVisual {
    V3 point{0, 0, 0};
    std::optional<V3> normal;
    std::int64_t severity = 1;     // HULL / CRITICAL (never SHIELD)
    bool phaser = false;           // weapon_type == "phaser"
    double absorbed_hull = 0.0;
    bool rock = false;             // the struck object's row is_rock
    std::optional<scenegraph::InstanceId> iid;
    std::optional<V3> view_offset;
    std::int64_t set = -1;         // its row's _containing_set
};
void hull_impact_visual(const HullVisual& v);

}  // namespace dauntless::host::hit_present
