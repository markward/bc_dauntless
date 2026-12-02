// native/src/host/render_host_state.h
//
// The renderer host's per-frame feeds that the kernel bindings write (C
// runtime phase 2 hygiene, Task 3 slice 3.1; Ruling H-30: their owner is the
// renderer host, host_bindings.cc, which defines them and draws them in
// frame()). Writers outside it: kbind::beam_feed (the phaser and tractor
// beams), kbind::torpedo_feed (the torpedoes and their pending lights) and
// kbind::set_dynamic_lights_budgeted (the dynamic-light feed), all in
// kernel_bindings.cc. Main thread, GIL held, as before.
//
// Global: file-private in host_bindings.cc until the Task 3 split; external
// now (Task 5 narrows it).
//
// Declarations only, no inline or template body.
#pragma once

#include <vector>

#include <pybind11/pybind11.h>

#include <renderer/frame.h>   // the beam, torpedo and dynamic-light descriptors

extern std::vector<renderer::TorpedoDescriptor> g_torpedoes;
extern std::vector<renderer::DynamicLightDescriptor> g_dynamic_lights;
extern std::vector<renderer::DynamicLightDescriptor> g_torpedo_lights_pending;
extern std::vector<renderer::DynamicLightDescriptor> g_explosion_lights_pending;
extern bool g_torpedo_lights_ready;
extern std::vector<renderer::PhaserBeamDescriptor> g_phaser_beams;
extern std::vector<renderer::PhaserBeamDescriptor> g_tractor_beams;

// One set_dynamic_lights dict, parsed (set_dynamic_lights and
// set_dynamic_lights_budgeted).
renderer::DynamicLightDescriptor dynamic_light_from_dict(const pybind11::dict& d);
