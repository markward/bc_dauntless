#pragma once

#include <cstdint>
#include <vector>

// The state the native defensive-cloak controller OWNS beside its row fields
// (native App layer Stage 4d, Task 3; spec docs/superpowers/specs/
// 2026-11-16-native-app-stage4d-main-design.md section 2.3;
// defensive_cloak.h): the Object rows that hold any of def_hiding /
// def_elapsed / def_cooldown_set (Mirror::set_defensive puts a row here),
// so the prune and the reset never walk every row. Held per Mirror and
// cleared with it.
//
// Handles (index + generation) are never reused: a freed row's handle names
// nothing and drops out at the next prune (our design).

namespace dauntless::combat {

struct DefensiveCloakState {
    std::vector<int64_t> tracked;

    // Mirror::clear: everything forgotten (the rows go with it).
    void clear() { tracked.clear(); }
};

}  // namespace dauntless::combat
