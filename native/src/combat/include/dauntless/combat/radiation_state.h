#pragma once

#include <cstdint>
#include <vector>

// The state the native radiation driver OWNS (native App layer Stage 4d,
// Task 2; spec docs/superpowers/specs/2026-11-16-native-app-stage4d-main-
// design.md section 2.2; radiation_step.h): what engine/appc/radiation.
// RadiationDriver kept in `_outages` (id(sub) -> [sub, id(ship), seconds]),
// held per Mirror and cleared with it. Its `_accum` dict is the ship rows'
// rad_accum / rad_accum_set (mirror.h); `accum_ships` lists the rows that
// hold one, so the step prunes them without walking every row.
//
// Handles (index + generation) are never reused: a freed row's handle names
// nothing, so a stale entry ends (its ship is not live) or drops out of
// accum_ships at the next step (our design; Python's dicts kept the object).

namespace dauntless::combat {

// One radiation outage, in start order (`_outages`' insertion order).
struct RadiationOutage {
    int64_t sub = -1;    // the subsystem's handle (its _radiation_out is 1)
    int64_t ship = -1;   // its ship's Object handle (-1: none)
    double seconds = 0.0;
};

struct RadiationState {
    std::vector<RadiationOutage> outages;
    std::vector<int64_t> accum_ships;  // rows with rad_accum_set == 1

    // Mirror::clear: everything forgotten, nothing written.
    void clear() {
        outages.clear();
        accum_ships.clear();
    }
};

}  // namespace dauntless::combat
