// native/src/host/particle_records.h
//
// The particle controllers' CPython side (native App layer Stage 9+10 Task
// D3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §7.2 D3). The numbers and rules are particle_core.h's; this is what holds
// them to Python:
//
//   ParticleRecord  a controller's numbers (particle_core.h ParticleState),
//                   NOT GC-tracked: it holds no Python object (the timers'
//                   TimerRecord precedent, Stage 8a; not a mirror row: the
//                   handle's kind field is full). Made by
//                   _dauntless_host.particle_record(), which draws the
//                   controller's seed from P (presentation_rng.h
//                   draw_random: the one draw particles.py's __init__ made,
//                   at the same point of construction), and held in the
//                   controller's __dict__ as `_prec`
//                   (engine/appc/particles.py). Its fields read and write as
//                   attributes (particles.py's `_emit_life` ... properties).
//                   No tp_new, not picklable.
//   the registry    particles.py's `_active`: the controller OBJECTS (strong)
//                   in registration order, each with its record, once each
//                   (identity). A process-wide root, as the module list was.
//
// The SDK setters, the key adders and the analytic lifecycle are C method
// descriptors on AnimTSParticleController / SparkParticleController (and
// SetUpRandomVelocity on ExplosionPlumeController, the class BC declares
// it on: T20 slice 20-L), installed through the generated method table (methods/particle.def;
// method_table.h). Ordinary class
// attributes (the Appc contract, our design): no switch, no gate. The
// tolerant __getattr__ (any other Set* / Add* a no-op) stays Python, on the
// class.
//
// SetEmitFromObject / AttachEffect store the object in the controller's
// __dict__ (`_emit_from` / `_attach_node`, GC-visible, read by
// part_severance / hull_breakup / the kind:native spawn) and classify it in
// the record by row handle (particle_core.h EmitFrom / AttachTo).
//
// Module functions (pybind11):
//   particle_record()             a new record (defaults, the seed drawn)
//   particles_register(c) / _deregister(c) / _advance(dt) / _reset()
//   particles_active()            [controller, ...] in order
//   particles_active_count()
//   particles_rows()              [(controller, effect_age,
//                                 effective_stop_age, has_live), ...]
//   particles_snapshot()          the descriptors in each controller's own
//                                 set coordinates (no view), as dicts
//   particles_feed(ctx)           push this frame's emitter list into the
//                                 renderer (vfx_bindings.h's ctx); {skip
//                                 reason: n}
//   particles_feed_debug(ctx=None) TEST-ONLY: the list as host_loop's
//                                 deleted _build_particle_render_data
//                                 returned it, in doubles; no ctx: this
//                                 frame's view (render_feeds.h debug_ctx)
//   particles_set_of(c)           the set a controller's world-space emit
//                                 position is local to (particles.py's
//                                 _controller_set), or None
//   particle_emitters_debug()     the list the renderer holds, as pushed
//                                 (floats widened)
// Main thread only, the GIL held. Off it every writer refuses FIRST (AB-2;
// checkpoint A sweep A10): the registry bindings and particle_record
// (store_offmain::require_main), the controller methods that write (before
// the record is looked up or an argument converted) and the record's
// setters (inside the setter templates, before the delete check: OD-T6),
// each with RuntimeError naming it, and particles_feed (it replaces the
// renderer's emitter list). The reads (particles_snapshot, the TEST-ONLY
// particles_feed_debug: a local list) are not checked.
#pragma once

#include <Python.h>

#include <vector>

#include <pybind11/pybind11.h>

#include "renderer/frame.h"

namespace dauntless::host::particles {

// Ready the record type and add the module functions to `m`. Throws
// (pybind) on failure.
void install(pybind11::module_& m);

// particles.active() for a C caller (OVR-1 fix round 2 F4e: the breakup
// silencer calls it directly, so a patch of particles.active is seen by
// Python callers only): the registered controllers in order, a NEW list,
// or nullptr with an error. No C++ exception.
PyObject* active_list();

// ── The C method descriptors (methods/particle.def) ────────────────────────
// Each reads `self._prec` (TypeError: not a ParticleRecord). The numbers
// take float() (int() for the counts), at the call: our design, the copy at
// spawn (particle_core.h).
PyObject* add_color_key(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);  // (t, r, g, b)
PyObject* add_alpha_key(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);  // (t, a)
PyObject* add_size_key(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames);   // (t, s)
PyObject* set_emit_velocity(PyObject* self, PyObject* v);
PyObject* set_angle_variance(PyObject* self, PyObject* v);
PyObject* set_emit_life(PyObject* self, PyObject* v);
PyObject* set_emit_life_variance(PyObject* self, PyObject* v);
PyObject* set_emit_frequency(PyObject* self, PyObject* v);
PyObject* set_effect_life_time(PyObject* self, PyObject* v);
PyObject* set_inherits_velocity(PyObject* self, PyObject* on);  // 1.0 / 0.0
PyObject* set_draw_old_to_new(PyObject* self, PyObject* on);    // 1 / 0
PyObject* set_texture_cells(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames);  // max(1, int(cols)), rows
PyObject* set_emit_from_object(PyObject* self, PyObject* obj);
PyObject* attach_effect(PyObject* self, PyObject* node);
PyObject* set_emit_position_and_direction(PyObject* self, PyObject* const* args,
                                          Py_ssize_t nargs, PyObject* kwnames);
PyObject* set_emit_radius(PyObject* self, PyObject* v);
PyObject* set_up_random_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames);  // (cone, speed)
PyObject* set_target_alpha_blend_modes(PyObject* self, PyObject* const* args,
                                       Py_ssize_t nargs, PyObject* kwnames);
PyObject* set_damping(PyObject* self, PyObject* v);      // Spark
PyObject* set_tail_length(PyObject* self, PyObject* v);  // Spark
PyObject* stop_emitting(PyObject* self, PyObject*);
PyObject* is_emitting(PyObject* self, PyObject*);
PyObject* has_live_particles(PyObject* self, PyObject*);
PyObject* effective_stop_age(PyObject* self, PyObject*);

// The renderer's per-frame emitter list the feed fills (host_bindings.cc
// owns it; frame() reads it).
std::vector<renderer::ParticleEmitterDescriptor>& sink_particle_emitters();

// particles_feed(ctx)'s body for a native caller (the VFX feed,
// render_feeds.h): THE MAIN-THREAD RULE first; {skip reason: n}.
pybind11::dict push_feed(const pybind11::dict& ctx);

}  // namespace dauntless::host::particles
