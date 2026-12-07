// native/src/host/cinematic_bindings.h
//
// THE CINEMATIC DIRECTOR'S HOST ADAPTER (cinematic_bindings.cc; spec
// docs/superpowers/specs/2026-12-04-cinematic-director-design.md §5.4-5.5):
// owns the one CinematicDirector (native/src/camera), fills its SceneView
// from the native stores, steps it, applies its renderer effects and exposes
// the `_dauntless_host.cinematic` submodule.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// A global namespace, not dauntless::host:: (Ruling H-32).
namespace cinematic_bindings {
// The `cinematic` submodule: frame, time_scale, next_shot, stop, reset,
// letterbox_cover, current_shot, _test_only_scene.
void install(pybind11::module_& m);
}  // namespace cinematic_bindings
