#pragma once
// The per-frame scene snapshot the host hands the cinematic camera (drawn poses).
#include <cstdint>
#include <optional>
#include <vector>

#include "dauntless/camera/vec.h"

namespace dauntless::camera {

struct ShipView {
    int64_t id = 0;
    Vec3 pos;
    Mat3 rot{Vec3{1, 0, 0}, Vec3{0, 1, 0}, Vec3{0, 0, 1}};  // columns: right, forward, up
    Vec3 vel;
    double radius = 1.0;
    bool dying = false, dead = false, hidden = false;
};

struct TorpView {
    int64_t id = 0;
    Vec3 pos, vel;
    int64_t target_id = 0;
};

struct SceneView {
    ShipView player;
    bool have_player = false;
    std::optional<int64_t> target_id;     // player's live target
    // Same set. The player's live target is always here, at any distance and even
    // when hidden; every other ship is within kNearbyGu and not hidden.
    std::vector<ShipView> others;
    int64_t player_set = -1;              // the player's containing set; a change restarts the shot
    bool player_firing = false;           // any player phaser bank firing
    std::vector<TorpView> player_torps;   // in flight, source == player
    double aspect = 16.0 / 9.0;           // visible aspect
    bool interactive = true;              // CinematicWindow.IsInteractive()
};

}  // namespace dauntless::camera
