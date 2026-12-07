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
// Since Task 3 slice 3.12 also the scene and the two appliers the render
// feed bindings (render_feed_bindings.cc) reach: g_world (the emitter
// feed's instance read), apply_ship_ops (render_feed_ships /
// render_feed_interp_mode) and apply_glow_ops (render_feed_glow_update).
// Their owner stays the renderer host, host_bindings.cc.
//
// Since the cinematic director (Task 8 of its plan, spec docs/superpowers/
// specs/2026-12-04-cinematic-director-design.md §5.4) also interp_drawn_pose:
// the cinematic adapter (cinematic_bindings.cc) frames DRAWN poses, the ones
// interp_compose draws. Its owner stays the renderer host, host_bindings.cc.
//
// Global: file-private in host_bindings.cc until the Task 3 split; external
// since, on purpose: another file uses each name declared here (Task 5 slice
// 5O kept it all).
//
// Declarations only, no inline or template body.
#pragma once

#include <vector>

#include <pybind11/pybind11.h>

#include <renderer/frame.h>   // the beam, torpedo and dynamic-light descriptors
#include <scenegraph/instance.h>
#include <scenegraph/world.h>

#include "dauntless/interp_buffer.h"   // dauntless::Pose

#include "dauntless/combat/render_feed.h"   // GlowOp, ShipOp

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

// The scene (host_bindings.cc's g_world).
extern scenegraph::World g_world;

// Apply the glow controller's / the ship render feed's ops to the renderer
// (host_bindings.cc, where each is documented).
void apply_glow_ops(const std::vector<dauntless::combat::GlowOp>& ops,
                    const std::vector<scenegraph::InstanceId>& ids,
                    const std::vector<pybind11::handle>& objs,
                    const pybind11::object& log);
void apply_ship_ops(const std::vector<dauntless::combat::ShipOp>& ops,
                    const std::vector<scenegraph::InstanceId>& ids,
                    const std::vector<pybind11::handle>& objs,
                    const pybind11::object& log);

// The DRAWN pose of a tracked instance (host_bindings.cc, where it is
// documented): set-local, before scale and view offset; false when there is
// nothing to draw.
bool interp_drawn_pose(const scenegraph::Instance& inst, double alpha,
                       dauntless::Pose& out);
