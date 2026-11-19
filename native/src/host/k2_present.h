// native/src/host/k2_present.h
//
// K2's resting contacts presented natively, every one (native App layer
// Stage 9+10 Task E1; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §8.2). The drain (combat_k2_drain, host_bindings.cc)
// hands every rest the session queued (k2_beams.h, RESTING CONTACTS) to
// present_all, in queue order. What the deleted Python did for one --
// native_combat._k2_present_rest -> host_loop._phaser_contact ->
// hit_feedback.beam_contact -> _hull_impact_visual -- is done here:
//
//   gone      any of (bank, target, ship, system) no longer live (walk.live
//             through the session's applier context): skipped, counted
//             "k2_present_gone" (the Python batch's rule);
//   unpresentable  a rest the drain cannot present (our design, counted
//             "k2_present_unpresentable", nothing drawn): its shields answer
//             unknown (the kernel could not read the target's shields; the
//             deleted Python evaluated combat.shields_block itself), its
//             power level not an index of PHASER_INTENSITY_SCALE (Python
//             raised IndexError), or an instance id with no view offset for
//             its set (the driver sends one for every set of the step);
//   the point the Python rebuilt (_k2_points): the impact IS target_pos on
//             the "fallback" tier, the emitter on "origin", the bubble entry
//             on "bubble" (THE BLOCKER), else the traced point;
//   tick_damage = _phaser_damage_for_tick(bank._max_damage,
//             bank._max_damage_distance, dist, dt) *
//             PHASER_INTENSITY_SCALE[level] (dt the session's, level the
//             system's _power_level taken at contact time); radius =
//             combat.weapon_splash_radius(bank, None): the bank's
//             _damage_radius_factor when > 0, else the default. The bank's
//             values are read from its ROW (state reads, the one patch rule:
//             a Python patch of GetMaxDamage / GetDamageRadiusFactor is not
//             seen, as the damage pulse never saw one);
//   shields up: with an instance id, the splash at the bubble entry (else
//             the point), shifted into VIEW coordinates (frames.shifted:
//             the point itself for a zero offset), minus the instance's
//             double translation (a stale instance pushes nothing), narrowed,
//             through the shield_hit binding's body (rgba 0: the default
//             glow); no instance id: nothing (beam_contact's return);
//   shields down: _hull_impact_visual, severity HULL, weapon "phaser":
//             spark_params (count = the phaser base count when tick_damage
//             >= SPARK_HULL_THRESHOLD, else 0; kind phaser), a rock target
//             (the row's is_rock) the rock kind and, when sparking, the rock
//             count; with an instance id and a normal, world_to_body(iid,
//             the VIEW point, the normal) -- no anchor (instance id None,
//             no sparks) when it fails; then D2's hit-VFX append
//             (vfx::hit_append) at the set-local point, in the target's
//             containing set (its row's _containing_set).
//
// Each presented rest counts "k2_present_native". Every number and
// threshold is Python's, sent by native_combat._k2_send_present_constants
// (combat_k2_present_constants): none is a C++ literal. Each step is
// reported to the presentation observer (presentation_observer.h).
// Built -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES): tick_damage is
// the deleted Python's arithmetic. Main thread only, the GIL held.
#pragma once

#include <cstdint>
#include <vector>

#include <pybind11/pybind11.h>

#include "dauntless/combat/k2_beams.h"

namespace dauntless::host::k2_present {

// combat_k2_present_constants, presentation_set_observer, presentation_
// observer (readback).
void install(pybind11::module_& m);

// The session's dt (combat_k2_begin): the tick_damage slice's.
void begin(double dt);

// Present `rests` in order (combat_k2_drain's body). Throws std::logic_error
// when there is one to present and no applier context is installed or the
// constants were never sent; a Python error (walk.live, the observer)
// propagates and the rests after it are not presented.
void present_all(const std::vector<dauntless::combat::K2Rest>& rests);

struct Counts {
    std::int64_t presented = 0;      // "k2_present_native"
    std::int64_t gone = 0;           // "k2_present_gone"
    std::int64_t unpresentable = 0;  // "k2_present_unpresentable"
};
Counts& counts();

}  // namespace dauntless::host::k2_present
