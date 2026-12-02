// native/src/host/k2_present.h
//
// K2's resting contacts presented natively, every one (native App layer
// Stage 9+10 Task E1; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §8.2). The drain (combat_k2_drain, k2_beam_bindings.cc)
// hands every rest the session queued (k2_beams.h, RESTING CONTACTS) to
// present_all, in queue order. What the deleted Python did for one --
// native_combat._k2_present_rest -> host_loop._phaser_contact ->
// hit_feedback.beam_contact -> _hull_impact_visual -- is done here:
//
//   gone      any of (bank, target, ship, system) no longer live (walk.live
//             through the session's applier context): skipped, counted
//             "k2_present_gone" (the Python batch's rule); so is a rest
//             whose bank or target walk.live still answers (pinned) but
//             whose mirror row is gone (unreachable: nothing frees a row
//             inside a session; E1 review M3: counted, not a logic_error
//             out of the combat step);
//   unpresentable  a rest the drain cannot present (our design, counted
//             "k2_present_unpresentable", nothing drawn): its shields answer
//             unknown (the kernel could not read the target's shields; the
//             deleted Python evaluated combat.shields_block itself), its
//             power level not an index of PHASER_INTENSITY_SCALE (Python
//             raised IndexError); the first one since the counts' reset is named
//             once
//             (take_fresh -> combat_k2_drain's return -> the K2 refusals'
//             one-line log; E1 review M2);
//   the point the Python rebuilt (_k2_points): the impact IS target_pos on
//             the "fallback" tier, the emitter on "origin", the bubble entry
//             on "bubble" (THE BLOCKER), else the traced point;
//   tick_damage = _phaser_damage_for_tick (the deleted host_loop function;
//             its runs: tests/fixtures/k2_kernel_vectors.json.gz)(bank._max_damage,
//             bank._max_damage_distance, dist, dt) *
//             PHASER_INTENSITY_SCALE[level] (dt the session's, level the
//             system's _power_level taken at contact time); radius =
//             combat.weapon_splash_radius(bank, None): the bank's
//             _damage_radius_factor when > 0, else the default. The bank's
//             values are read from its ROW (state reads, the one patch rule:
//             a Python patch of GetMaxDamage / GetDamageRadiusFactor is not
//             seen, as the damage pulse never saw one);
//   shields up: with an instance id, the splash at the bubble entry (else
//             the point), shifted into VIEW coordinates by the INSTANCE's
//             sim_view_offset at presentation (ruling 13, Mark 2026-11-20:
//             unify; as HIT_PRESENT; the point itself for a zero offset or a
//             stale id), minus the instance's
//             double translation (a stale instance pushes nothing), narrowed,
//             through the shield_hit binding's body (rgba 0: the default
//             glow); no instance id: nothing (beam_contact's return);
//   shields down: _hull_impact_visual, severity HULL, weapon "phaser",
//             through the ONE body HIT_PRESENT presents with
//             (hit_present.h hull_impact_visual; E1 review M4): its spark
//             policy, the rock kind / count (the target row's is_rock, read
//             before any callout: E1 review M1), with an instance id and a
//             normal the body anchor of the VIEW point (no anchor, no
//             sparks, when it fails), then D2's hit-VFX append at the
//             set-local point in the target's containing set.
//
// Each presented rest counts "k2_present_native". Every number and
// threshold is Python's, sent by native_combat._k2_send_present_constants
// (combat_k2_present_constants) and, for the hull visual, at hit_feedback's
// import (hit_present_install): none is a C++ literal. Each step is
// reported to the presentation observer (presentation_observer.h).
// Built -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES): tick_damage is
// the deleted Python's arithmetic. Main thread only, the GIL held.
#pragma once

#include <array>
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

// combat_k2_present_constants's body: the drain's presentation constants
// (the K2 driver, kernel_drivers.cc, sends them when they change).
void set_constants(double intensity, double default_radius, std::array<double, 3> scale,
                   std::int64_t severity_hull);

// Present `rests` in order (combat_k2_drain's body). Throws std::logic_error
// when there is one to present and no applier context is installed or the
// constants were never sent; a Python error (walk.live, the observer)
// propagates and the rests after it are not presented.
void present_all(const std::vector<dauntless::combat::K2Rest>& rests);

struct Counts {
    std::int64_t presented = 0;      // "k2_present_native"
    std::int64_t gone = 0;           // "k2_present_gone"
    std::int64_t unpresentable = 0;  // "k2_present_unpresentable"
    bool unpresentable_named = false;  // take_fresh named it since the reset
};
Counts& counts();

// The presentation refusals counted for the FIRST time since the counts'
// reset ("k2_present_unpresentable"), each named once: combat_k2_drain
// returns them for native_combat._k2_log_refusals (E1 review M2).
std::vector<const char*> take_fresh();

}  // namespace dauntless::host::k2_present
