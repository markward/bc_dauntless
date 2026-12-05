#include "dauntless/camera/spring_body.h"

namespace dauntless::camera {

Vec3 SpringBody::step(const Vec3& goal, double dt, double omega, double zeta, double vmax) {
    if (dt <= 0.0) return pos_;
    const Vec3 acc = (goal - pos_) * (omega * omega) - vel_ * (2.0 * zeta * omega);
    vel_ = vel_ + acc * dt;
    if (vmax > 0.0) {
        const double sp = length(vel_);
        if (sp > vmax) vel_ = vel_ * (vmax / sp);
    }
    pos_ = pos_ + vel_ * dt;
    return pos_;
}

}  // namespace dauntless::camera
