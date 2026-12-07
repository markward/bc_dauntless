#pragma once
// A cinematic shot: one framing idea that runs for a few seconds (spike _Shot).
#include <cstdint>
#include <memory>
#include <optional>
#include <random>

#include "dauntless/camera/camera_pose.h"
#include "dauntless/camera/scene_view.h"

namespace dauntless::camera {

enum class ShotKind { Flyby, Underpass, Chase, Glide, Orbit, Ots, Reverse, Gunner,
                      Torpedo, Kill, Drone, Crossfire, Bystander, NearMiss, Establishing };

// Log/test name: flyby underpass chase glide orbit ots reverse gunner torpedo kill
// drone crossfire bystander near_miss establishing.
const char* shot_name(ShotKind);

class Shot {
public:
    virtual ~Shot() = default;
    // nullopt = the shot is over or cannot hold (forces a cut).
    virtual std::optional<CameraPose> frame(const SceneView& s, double dt) = 0;
    virtual bool exempt_from_watchdog() const { return false; }
    virtual double time_scale() const { return 1.0; }
};

// Can this shot start now? (spike validity rules, spec §4.1)
bool shot_valid(ShotKind, const SceneView&);

// nullptr only for Torpedo/Kill without a subject (both are about one object).
std::unique_ptr<Shot> make_shot(ShotKind, const SceneView&, std::mt19937&,
                                std::optional<int64_t> subject = {});

}  // namespace dauntless::camera
