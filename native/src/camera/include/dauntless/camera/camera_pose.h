#pragma once
// What a shot hands back: the camera, its lens and depth-of-field request.
#include <cstdint>
#include <optional>

#include "dauntless/camera/vec.h"

namespace dauntless::camera {

struct DofRequest {
    bool on = false;
    double focus_gu = 0, blend = 0, near_sharp_gu = 0, near_full_gu = 0;
};

struct CameraPose {
    Vec3 eye, look, up;
    double fov_y = 0, roll = 0;
    DofRequest dof;
    bool cut = false;
    double time_scale = 1.0;
    std::optional<int64_t> subject;
    const char* shot = "";
};

}  // namespace dauntless::camera
