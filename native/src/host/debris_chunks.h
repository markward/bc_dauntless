// native/src/host/debris_chunks.h
//
// DEBRIS CHUNKS, NATIVE (native App layer Stage 11+12 Task C2; spec
// docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6.2
// C2, ruling 19; C runtime phase 2 Task 12). A detached hull chunk
// (engine/appc/debris_chunk.py) is a NATIVE OBJECT: `_dauntless_host.
// DebrisChunkBase`, whose struct holds its RECORD's key while it is live
// (the record is a row of the collision store, collision_store.h ChunkRow:
// the pose the native collision step reads IS the chunk) and, once
// released, the record's last values (owned, freed with the object). Its
// place is the store's live order (spawn order, oldest first), and the live
// table here (key -> the chunk, strong: the deleted module list `_live`)
// keeps every live chunk alive. debris_chunk.DebrisChunk is its shadow, an
// ordinary Python class: its methods are the native type's own (a chunk is
// no BC class, so it has no method-table entries: Task 12, T6-4), and its
// __dict__ holds only the Python-object slots: `iid`, `_origin_ref` (a
// weakref to the parent: a chunk outlives it by design), `_cset` (the
// containing set object, what GetContainingSet returns). The record's
// other fields are read through chunk_row and written through chunk_set
// (no Python accessor layer).
//
// THE TICK (chunks_tick(dt), the deleted debris_chunk.tick, in its order):
//   1. the cap eviction: while the live count > debris_chunk.kMaxLiveChunks
//      (the module global, read at each tick: turnable live), the oldest is
//      released and its render instance destroyed;
//   2. every live chunk's integration: loc += vel * dt, then the rotation
//      R . (R_pitch . R_yaw . R_roll) (TGMatrix3.MakeRotation and
//      MultMatrix, bit for bit; X, then Z, then Y), a zero tumble skipped;
//   3. per chunk, after EVERY chunk moved: the parent mask's release (the
//      mask is dropped when the parent is gone, or once the chunk is clear
//      of its CONTACT boundary: |loc - p|^2 >= (radius * COLLISION_RADIUS_
//      SCALE + contact_radius(parent))^2, p = parent.GetWorldLocation(); the
//      parent and both collisions names read through Python, as the deleted
//      body read them), then the transform push: the set handle refreshed
//      from `_cset` (the deleted push_chunk's read), the mesh origin
//      loc - R . centroid shifted into the VIEWED set's coordinates
//      (frames_rows::view_handle(), pushed by the caller just before:
//      host_loop pushes frames.viewing_set()) and pushed as the row-major
//      TRS matrix (rotation * render_scale); outside the viewed frame the
//      instance is hidden (once), and shown again (once) when it returns.
//   The frame is frames.py's for ANY set, from the Set row (step_scan.h
//   offset_between, the K3/K4 reader: no set-manager filter), so a set
//   never AddSet-ed, or DeleteSet-ed while its chunk lives (the chunk holds
//   it, so its row lives on), is placed as frames.py places it.
//   A swallow is the deleted body's `except Exception as _e:
//   dev_mode.log_swallowed("debris chunk transform push", _e)`: a chunk
//   with no centroid (AttributeError), and a frame frames.py raises on (an
//   unresolved frame: a broken map, ruling A3-2; or a set handle with no
//   live row, unreachable while the chunk holds its set): ValueError,
//   counted "frames", nothing pushed. A raise in the integration or the
//   mask release propagates, as it did.
//
// RELEASE (eviction, chunks_clear): the record, its collision state and its
// place are forgotten, the object's key goes (chunk_key answers None:
// collision_state then reads the defaults, as after the deleted
// release_chunk) and the record's last values stay in its struct: a
// released chunk keeps
// answering its getters (a ghost pair's unmask reads its GetObjID after the
// eviction), and a later chunk's key is never one of its. Then, when
// destroying, its render instance is destroyed (instance_ops.h).
//
// An `iid` that is not an InstanceId (a test double) draws nothing: the
// tick's renderer calls for it are skipped (a null renderer's outcome).
//
// RENDER OBSERVER (TEST ONLY; chunks_set_render_observer(fn), no argument:
// off): fn(name, iid, value) for each renderer call, before it is applied,
// name "set_visible" (value the flag), "set_world_transform" (the 16
// doubles, a list), "destroy_instance" (None); iid the chunk's `iid`.
//
// Bindings (install):
//   chunk_spawn(chunk, iid, origin_ship, cells, mass, radius, scale,
//               centroid, loc, rot9, vel, angular, obj_id, set,
//               render_scale) -> key
//   chunks_tick(dt)
//   chunks_live() -> [chunk, ...]            live order
//   chunks_clear(destroy=False)              every chunk released; with
//                                            `destroy`, its instance too
//   chunk_row(chunk) -> (loc, rot9, vel, ang|None, frame_hidden, mass,
//                        radius, scale, obj_id, set_handle,
//                        centroid|None, cells, live)
//   chunk_set(chunk, what, value)            what: "loc", "vel", "ang",
//                                            "frame_hidden", "set"
//   chunk_key(obj) -> key | None             the live record's key; None
//                                            released or not a chunk
//   chunks_set_render_observer(fn=None)      TEST ONLY
//   chunks_counts() -> {"frames": n}         unresolved-frame skips since
//                                            the last chunks_clear
// Main thread, the GIL held; a write refuses inside a released compute.
// Off the main thread every writer (chunks_tick, chunk_spawn, chunk_set,
// the containing-set write, DebrisChunk.SetTranslateXYZ, chunks_clear)
// refuses FIRST, before that compute check (AB-2; checkpoint A sweep A10,
// tracks23 I3: the compute check alone let them through with no compute
// held): RuntimeError naming the writer.
#pragma once

#include <Python.h>

#include <pybind11/pybind11.h>

#include <cstdint>
#include <utility>
#include <vector>

namespace dauntless::combat {
struct ChunkRow;
}

namespace dauntless::host::debris_chunks {

void install(pybind11::module_& m);

// ── For the rock ghost pairs (rock_ghosts.h, Stage 11+12 Task C3) ─────────
// `any(c is chunk for c in live())` (the deleted collisions.ghost_peer_gone's
// chunk rule): `chunk`'s key names a live record whose object is
// `chunk`. Never raises (an unreadable dict reads as not live).
bool is_live(PyObject* chunk);
// `chunk`'s record (the live row, else its released copy), what its C
// getters read; nullptr with the error set (TypeError: neither).
const dauntless::combat::ChunkRow* record_of(PyObject* chunk);
// `o` is a DebrisChunk (a DebrisChunkBase instance). No error set.
bool is_chunk(PyObject* o);
// chunk_key(o) as an int: the live record's key, -1 for a released chunk or
// any other object. No Python runs, no error set (collision_doors.cc).
std::int64_t key_of(PyObject* o);
// The set doors' write of a chunk's containing set (the object, kept in
// `_cset`, and its handle in the record). 0, or -1 with the error.
int set_containing_set(PyObject* chunk, PyObject* s);

// THE SPAWN FROM A PARENT (the deleted debris_chunk.spawn; T20 slice 20-R1;
// the binding chunk_spawn_from_parent is debris_chunk.spawn): the body of a
// chunk the native side has already instanced (`iid`), from its parent.
// The thread first (RuntimeError off the main thread, nothing drawn), then
// the compute refusal; a parent that is no ObjectClass (by its REAL type,
// objects_native.h is_object_class) is refused (TypeError) before anything
// is read. Then, in the deleted Python's order: the parent's
// GetWorldLocation, GetWorldRotation and GetVelocity (their C functions,
// method_table.h resolve_fixed: an override is never asked); the centroid
// (body frame, float()ed) rotated into world (TGPoint3.MultMatrixLeft's
// sums, -ffp-contract=off), the piece's centre = the parent's + it; the
// push along it (zero below 1e-6) x debris_chunk.kChunkSeparationSpeed
// added to the parent's velocity; THREE uniforms(-1, 1) from the C game
// stream (game_rng.h), x then y then z, normalised (a zero length reads 1)
// x debris_chunk.kChunkTumbleRate; the mass max(1.0, parent_mass x cells /
// total) (0 when `total` is falsy); the next chunk ObjID (a C counter from
// 0x7C000000, never reset; the first is 0x7C000001); GetScale; the
// DebrisChunk (debris_chunk.DebrisChunk read at the call, made without its
// Python __init__: `iid` into its dict, then chunk_spawn's record, render
// scale engine.host_loop.BC_MODEL_SCALE x scale); the parent's GetObjID as
// the chunk's one disabled id (collision_state.set_disabled_ids' store);
// the parent's GetContainingSet as the chunk's set. NEW chunk, or nullptr
// with the error (no C++ exception leaves it).
PyObject* spawn_from_parent(PyObject* iid, PyObject* origin_ship, PyObject* cells,
                            PyObject* centroid_gu, PyObject* radius_gu, PyObject* parent_mass,
                            PyObject* total) noexcept;

// ── For the collision step's roster (Stage 11+12 Task C1) ─────────────────
// The live chunks in their live order (oldest first): (key, chunk), the
// chunk BORROWED from the table, exactly the entries chunks_live() lists
// (a key with no object is skipped, as it skips it).
std::vector<std::pair<std::int64_t, PyObject*>> live_entries();

// ── The native type's methods (DebrisChunkBase's own, no table entry) ──────
// Each reads `self`'s record: the live row (its key), else its released
// copy; TypeError for an object with neither.
PyObject* get_world_location(PyObject* self, PyObject*);
PyObject* get_translate(PyObject* self, PyObject*);
PyObject* set_translate_xyz(PyObject* self, PyObject* const* args,
                            Py_ssize_t nargs, PyObject* kwnames);
PyObject* get_world_rotation(PyObject* self, PyObject*);
PyObject* get_velocity(PyObject* self, PyObject*);
PyObject* get_radius(PyObject* self, PyObject*);
PyObject* get_mass(PyObject* self, PyObject*);
PyObject* get_scale(PyObject* self, PyObject*);
PyObject* get_obj_id(PyObject* self, PyObject*);
PyObject* get_containing_set(PyObject* self, PyObject*);

}  // namespace dauntless::host::debris_chunks
