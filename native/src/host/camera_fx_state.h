// native/src/host/camera_fx_state.h
//
// THE CAMERA EFFECTS' RENDERER STATE that the cinematic director's adapter
// (cinematic_bindings.cc) overrides while it runs and restores on exit
// (spec docs/superpowers/specs/2026-12-04-cinematic-director-design.md §4.5,
// §5.4): depth of field (enable, params, near-field bleed), motion blur and
// the procedural sky's long-lens star scale.
//
// Owners: dauntless_dof is the renderer host's (host_bindings.cc, which
// draws it in frame()); dauntless_motion_blur and dauntless_procedural_sky
// are the renderer's (native/src/renderer/frame.cc). backdrop_pass.cc keeps
// its own one-line declaration of star_scale(): the renderer library does
// not include host headers.
//
// Main thread, GIL held: the drawn frame's state. frame()'s build_packet
// copies it into the frame packet (DOF via packet_sources, the star scale and
// motion blur in the RenderToggles snapshot); the draw reads only that copy.
//
// Declarations only, no inline or template body.
#pragma once

#include <renderer/dof.h>

namespace dauntless_dof {
bool enabled();
void set_enabled(bool e);
const renderer::DofParams& params();
void set_params(const renderer::DofParams& p);
bool near_bleed();
void set_near_bleed(bool v);
}  // namespace dauntless_dof

namespace dauntless_motion_blur {
bool enabled();
void set_enabled(bool v);
}  // namespace dauntless_motion_blur

namespace dauntless_procedural_sky {
float star_scale();
void set_star_scale(float v);
}  // namespace dauntless_procedural_sky
