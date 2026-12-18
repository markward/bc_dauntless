// native/src/host/damage_queues.h
//
// The damage-system queues' Python surface (native App layer Stage 9+10
// Task C3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-
// design.md §6.2 "C3 damage-system queues"). The tables and their walks are
// damage_queues_core.h (Python-free, gtest DamageQueues); this file owns the
// ONE process-wide table of each, the per-entry bodies (the deleted Python
// bodies of warp_core_breach._emit_due / detonate, visible_damage.
// _advance_one / _resolve / _mesh_probe and internal_blast._blast /
// find_exits, statement for statement) and binds them into _dauntless_host,
// where the modules take their names:
//
//   engine.appc.warp_core_breach (arm, advance, reset; readbacks armed /
//   breached / growing; the detonate is the binding only):
//     dq_breach_arm(ship), dq_breach_advance(dt, ship_instances=None),
//     dq_breach_detonate(ship, ship_instances=None), dq_breach_reset(),
//     dq_breach_rows(), dq_breach_configure(...)
//   engine.appc.visible_damage (queue_* are death_native.h's, their checks
//   included, since C runtime phase 2 Task 12 slice 3, and call vd_queue;
//   clear_for, reset, advance; readback entries):
//     dq_vd_queue_body / _world / _scuff, dq_vd_clear_for(ship),
//     dq_vd_reset(), dq_vd_rows(), dq_vd_advance(dt=0.0,
//     ship_instances=None, budget_ms=None, clock=None),
//     dq_vd_configure(...), dq_set_plating(breach_wear, deck_break_wear)
//   engine.appc.internal_blast (queue is death_queue_blast, death_native.h,
//   its checks included, since C runtime phase 2 Task 12 slice 3;
//   advance, reset; readback entries; the hole radius is the binding only):
//     dq_ib_queue(ship, sub, radius) (the raw append), dq_ib_advance(dt=0.0,
//     ship_instances=None), dq_ib_reset(), dq_ib_rows(),
//     dq_ib_hole_radius(blast_radius, dist), dq_ib_configure(...)
//   dq_set_observer(fn | None)   TEST-ONLY: fn(name, *args) after each mesh
//                                query / record / shockwave (below)
//   dq_set_detonate_observer(fn | None)  TEST-ONLY (OVR-1 fix round 2 F4c):
//                                the drain's detonation becomes fn(ship,
//                                ship_instances, body) in place of the C
//                                detonate; body(ship, ship_instances) runs
//                                it. Cleared by tests/conftest.py.
//
//   dq_set_hit_vfx_observer(fn | None)  TEST-ONLY (OVR-1 fix round 2 F4d):
//                                an internal blast's exit flash becomes
//                                fn(position, kwargs, body) in place of the
//                                C spawn; body(position, **kwargs) makes it.
//                                Cleared by tests/conftest.py.
//
// The drain calls the C detonate directly, and an internal blast's exit
// flash is hit_vfx.spawn's C body (vfx_bindings.h hit_spawn_body), called
// directly (Ruling OVR-1 option A): a patch of hit_vfx.spawn is seen by
// Python callers only (the detonate has no Python name).
//
// THE RECORD LAYING is the host's own binding bodies (mesh_queries.h:
// ray_trace_mesh, hull_damage_add, damage_decal_add, breach_burst,
// world_to_body), each reached exactly as engine/host_io.py reached it (the
// instance-relative point formed in double from instance_translation, the
// narrowing a C cast; a stale id dropped or raised as host_io did). The
// shockwave goes into D2's native table (vfx_bindings.h shockwave_spawn).
// State reads come from the rows (the patch rule, spec §5.4): the pose from
// the transform store through the read window (combat_pose), a mount from
// combat::subsystem_world_position (its step memo while step_memo is
// active), GetRadius from the C getter, the containing set and the power
// subsystem from their owned references.
//
// THE PART CHECK at the deleted bodies' positions (hull_breakup.after_wear)
// is its C body (breakup_native.h), called directly (Ruling OVR-1 option A;
// checkpoint A sweep A2): a patch of the module attribute is seen by Python
// callers only; a TEST-ONLY observer stands in for it (breakup_native.h THE
// PART-CHECK OBSERVERS). Every deleted `except Exception` that logged goes,
// with its context string, to the C log_swallowed (dev_log.h; Ruling OVR-1
// slice 4f: no lookup, so a patch of the Python name is not called).
//
// CALLOUTS, the Python callees, each `getattr(module, name)` looked up AT
// EVERY CALL (C1's scheme: a module attribute replaced later, a test's or
// the R7 harness's spy, is the one called):
//   engine.systems.frames.view_offset     frames.view_offset(containing
//                                         set): view coordinates (ours,
//                                         Python-owned frame state; one call
//                                         per realised use)
//   engine.appc.damage_decals.current_game_time   a scuff decal's time
//   builtins.print                        internal_blast's two log lines
// No native context is pushed (Stage 8 ruling; spec §6.2).
//
// THE BUDGET (spec §14 Q1): visible damage keeps its 3 ms wall-clock budget,
// read from std::chrono::steady_clock (the deleted body's time.perf_counter,
// like for like); `clock` (a callable returning seconds) replaces it for
// tests.
//
// GC (our design; Review Focus 3): each table is a process-wide C root,
// never reachable from a Python object, exactly as the deleted module lists
// and set (`_armed`, `_breached`, `_growing`, the two `_pending`) were
// roots: an entry's ship / subsystem is kept alive by the table either way,
// and no cycle can run through a root no Python object references. Nothing
// here is GC-tracked. The tables are emptied where the lists were (the
// modules' reset(): host_loop.reset_mission_state, tests/conftest.py
// through tests/helpers/in_flight.py's IN_FLIGHT_RESETS).
//
// Main thread, the GIL held. Off the main thread every dq_* writer binding
// refuses FIRST (AB-2; checkpoint A sweep A10: store_offmain::require_main,
// RuntimeError naming the entry, nothing written); the readbacks and the
// TEST-ONLY seams are not checked. The C pushes below are reached through
// doors that check (death_native.cc's, the drains').
#pragma once

#include <pybind11/pybind11.h>

#include <vector>

namespace dauntless::host::damage_queues {

// Add the bindings to `m`. Throws (pybind) on failure.
void install(pybind11::module_& m);

// internal_blast's queue append (the cap evicting the OLDEST entry), and
// its RADIUS_SCALE (pushed by dq_ib_configure): the queue's checks are
// death_native.h's (C runtime phase 2 Task 12 slice 3). The GIL held.
void ib_push(PyObject* ship, PyObject* sub, double radius);
// visible_damage's appends (the queue_* checks and conversions are
// death_native.h's since Task 12 slice 3): `kind` 0 a body volume, 1 a world
// hole; a scuff. The GIL held.
void vd_queue(int kind, PyObject* ship, double x, double y, double z, double influ,
              double strength);
void vd_queue_scuff(PyObject* ship, double x, double y, double z, double radius,
                    double intensity, std::vector<double> tangent, double dent);
double ib_radius_scale();

// warp_core_breach.arm(ship) for native callers (the death check, C
// runtime phase 2 Task 12 slice 3): None ignored, a ship already queued or
// breached ignored. The GIL held; never raises.
void breach_arm(PyObject* ship);

// visible_damage.clear_for(ship) for native callers (DamageableObject's C
// RemoveVisibleDamage; OVR-1 fix round 1 F4: no lookup of the module
// attribute, so a patch of it changes Python callers only): the ship's
// not-yet-emitted volumes dropped. 0, or -1 with the Python error (a C++
// exception translated: cxx_errors.h).
int vd_clear_for(PyObject* ship);

}  // namespace dauntless::host::damage_queues
