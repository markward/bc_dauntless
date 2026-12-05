#include "dauntless/camera/finishing.h"

#include <algorithm>
#include <cmath>
#include <numbers>

#include "dauntless/camera/cinematic_tuning.h"

namespace dauntless::camera {

namespace {
void push_out(Vec3& eye, const Vec3& c, double r) {
    const Vec3 d = eye - c;
    const double lim = kHullClearance * r;
    if (length(d) < lim) eye = c + unit(d, {0.0, 0.0, 1.0}) * lim;
}
}  // namespace

void clear_hulls(Vec3& eye, const SceneView& s) {
    if (s.have_player) push_out(eye, s.player.pos, std::max(s.player.radius, kMinShipRadiusGu));
    for (const ShipView& o : s.others)  // live hulls only (spike ctx.others)
        if (!o.dying && !o.dead) push_out(eye, o.pos, std::max(o.radius, kMinShipRadiusGu));
}

void apply_roll(CameraPose& p) {
    const Vec3 k = unit(p.look - p.eye, {0.0, 1.0, 0.0});
    Vec3 up = p.up - k * dot(p.up, k);
    up = unit(up, unit(cross(k, {0.0, 0.0, 1.0}), {1.0, 0.0, 0.0}));
    if (p.roll != 0.0) {
        const double c = std::cos(p.roll), s = std::sin(p.roll);
        up = up * c + cross(k, up) * s;  // k . up == 0
    }
    p.up = up;
}

void BlastBoom::kick(const Vec3& at, double radius, const Vec3& eye, double scale) {
    const double d = length(at - eye);
    const double k = clamp(1.0 - d / (kBoomReachRadii * std::max(radius, 0.5)), 0.0, 1.0);
    boom_ = std::max(boom_, scale * k * k);
}

void BlastBoom::step(double dt) {
    if (dt > 0.0) boom_ *= std::exp(-dt / kBoomTauS);
}

double BlastBoom::angle_rad() const {
    return boom_ * kBoomMaxDeg * (std::numbers::pi / 180.0);
}

}  // namespace dauntless::camera
