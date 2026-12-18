#pragma once

#include <cstdint>
#include <vector>

// The state the native nebula tracker OWNS (native App layer Stage 4d,
// Task 1; spec docs/superpowers/specs/2026-11-16-native-app-stage4d-main-
// design.md section 2.1; nebula_track.h): what engine/appc/nebula_runtime.
// NebulaTracker kept in four dicts keyed by id(nebula) -- `_inside`,
// `_env_accum`, `_armed` -- held per Mirror and cleared with it. The fourth,
// `_sensor_saved`, is the ship rows' nebula_sensor_saved / nebula_sensor_base
// (mirror.h).
//
// Keys are Object handles (index + generation), never reused: a freed
// nebula's track and a freed ship's place in an inside list go with its row
// (drop_object), where the Python dicts kept the dead id, which a new object
// at the same address could answer to (our design).

namespace dauntless::combat {

// One nebula the tracker has visited, in first-visit order.
struct NebulaTrack {
    int64_t nebula = -1;            // its Object handle
    // `key in _inside`: false before the first visit and after a call on a
    // set with no nebula cleared `_inside` (the re-arm quirk: the next
    // visit is a first sighting again).
    bool has_inside = false;
    std::vector<int64_t> inside;    // `_inside[key]`: ships, first-entry order
    bool armed = false;             // `_armed[key]` (set on every visit)
    double accum = 0.0;             // `_env_accum[key]` (set on every visit)
};

struct NebulaTrackerState {
    std::vector<NebulaTrack> tracks;

    // Mirror::clear and the tracker's reset: every track gone.
    void clear() { tracks.clear(); }
    // Mirror::unregister_row of an Object row: its track, and its place in
    // every inside list.
    void drop_object(int64_t h);
};

}  // namespace dauntless::combat
