#include "dauntless/camera/framing.h"

#include <algorithm>

#include "dauntless/camera/cinematic_tuning.h"

namespace dauntless::camera {

namespace {
constexpr double kPi = 3.14159265358979323846;
double deg2rad(double d) { return d * kPi / 180.0; }
}  // namespace

double letterbox_cover(int fb_w, int fb_h) {
    if (fb_h <= 0) return 0.0;
    return clamp(1.0 - (double(fb_w) / double(fb_h)) / kLetterboxAspect, kLetterboxMin, 0.5);
}

double visible_aspect(int fb_w, int fb_h) {
    if (fb_w <= 0 || fb_h <= 0) return 16.0 / 9.0;
    return double(fb_w) / (double(fb_h) * std::max(0.2, 1.0 - letterbox_cover(fb_w, fb_h)));
}

double frame_fov(double radius, double dist, double fill, double lo_deg, double hi_deg) {
    if (dist <= 1e-6 || fill <= 1e-12) return deg2rad(hi_deg);
    const double deg = 2.0 * std::atan(radius / (fill * dist)) * 180.0 / kPi;
    return deg2rad(clamp(deg, lo_deg, hi_deg));
}

double fit_fov(const Vec3& eye, const Vec3& look, const Vec3& up_ref,
               std::span<const Sphere> s, double margin, double lo_deg,
               double hi_deg, double aspect) {
    const Vec3 fwd = unit(look - eye);
    const Vec3 up = unit(up_ref - fwd * dot(up_ref, fwd), {0.0, 0.0, 1.0});
    const Vec3 right = cross(fwd, up);
    const double asp = aspect > 1e-6 ? aspect : 16.0 / 9.0;
    double need = 0.0;
    for (const Sphere& sp : s) {
        const Vec3 v = sp.c - eye;
        const double z = dot(v, fwd);
        if (z <= sp.r * 1.05) continue;  // behind / around the lens: can't frame
        const double tx = (std::abs(dot(v, right)) + sp.r) / (z - sp.r);
        const double ty = (std::abs(dot(v, up)) + sp.r) / (z - sp.r);
        need = std::max({need, ty, tx / asp});
    }
    if (need <= 0.0) return deg2rad(hi_deg);
    const double deg = 2.0 * std::atan(need * margin) * 180.0 / kPi;
    return deg2rad(clamp(deg, lo_deg, hi_deg));
}

}  // namespace dauntless::camera

namespace dauntless::camera {

double screen_fov(double band_fov, double cover) {
    const double k = (1.0 - kLookCoverRef) / (1.0 - cover);
    if (k == 1.0) return band_fov;
    return 2.0 * std::atan(std::tan(band_fov * 0.5) * k);
}

}  // namespace dauntless::camera
