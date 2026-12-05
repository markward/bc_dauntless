#pragma once
// Framing helpers (spike set_view_aspect / _frame_fov / _fit_fov).
#include <span>

#include "dauntless/camera/vec.h"

namespace dauntless::camera {

struct Sphere {
    Vec3 c;
    double r = 0.0;
};

// Framebuffer aspect with the letterbox bars removed.
double visible_aspect(int fb_w, int fb_h);
// Total bar fraction (both bars) for a 2.39:1 frame; >= kLetterboxMin, <= 0.5.
double letterbox_cover(int fb_w, int fb_h);
// The lens to push for a band-framed `band_fov` (radians): the letterbox is an overlay on the
// full framebuffer, so widen it to show the framing signed off at kLookCoverRef in the visible band.
double screen_fov(double band_fov, double cover);
// Vertical FOV (radians) that makes `radius` fill `fill` of the half-height.
double frame_fov(double radius, double dist, double fill, double lo_deg, double hi_deg);
// Vertical FOV (radians) holding every sphere in the visible frame times
// `margin`: fills the height OR the width, whichever binds first.
double fit_fov(const Vec3& eye, const Vec3& look, const Vec3& up_ref,
               std::span<const Sphere> s, double margin, double lo_deg,
               double hi_deg, double aspect);

}  // namespace dauntless::camera
