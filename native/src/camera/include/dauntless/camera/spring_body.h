#pragma once
// A camera with mass: a damped spring toward a moving goal, speed-capped
// (spike _Body), so it lags and catches up like a hand-held camera.
#include "dauntless/camera/vec.h"

namespace dauntless::camera {

class SpringBody {
public:
    void reset(const Vec3& p, const Vec3& v = {}) { pos_ = p; vel_ = v; }
    Vec3 step(const Vec3& goal, double dt, double omega, double zeta, double vmax);
    const Vec3& pos() const { return pos_; }
    const Vec3& vel() const { return vel_; }

private:
    Vec3 pos_, vel_;
};

}  // namespace dauntless::camera
