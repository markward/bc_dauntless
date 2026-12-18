// native/src/host/store_offmain.h
//
// THE TRANSFORM STORE'S OFF-MAIN RULE (native App layer Stage 11+12 Task
// A2; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
// §4.2 A2, ruling 6; our design). The Stage 3e / 7b off-main rule (a write
// made on a thread other than the main thread is queued for the
// main thread's drain, never applied there) extended to the transform
// store's doors (transform_bindings.cc):
//
//   transform_set_position / transform_set_rotation off the main thread
//       queue a record (index, generation, values);
//   transform_free off the main thread is deferred to the same queue;
//   transform_alloc off the main thread raises RuntimeError
//       "transform_alloc: off the main thread; nothing was written"
//       (a handle cannot be queued: the caller needs it now; as
//       native_combat.register does, Stage 3e spec §2.5).
//
// The records are applied in order on the main thread by
// native_combat.drain() (transform_offmain_drain, first, before the
// pending frees and queued pushes). A queued write is invisible until then:
// no read-your-writes overlay (ruling 6; a reader on the writing thread sees
// the old pose until the drain). A record whose handle went stale before the
// drain (its slot freed) is skipped, logged once per process on stderr.
//
// NEVER AN OLDER VALUE OVER A NEWER MAIN WRITE (the rule of the deleted
// native_combat._main_or_queue; the collision doors' C-2, collision_doors.h;
// final review W-3, our design):
// each slot counts its main-thread DOOR writes, position and rotation apart
// (transform_set_position / _set_rotation's main halves call
// note_main_position / note_main_rotation); a queued write carries the
// count it saw, and at the drain it lands only if no door write to that
// slot field came since -- else it is dropped (not counted as applied). A
// queued write that lands does not count, so queued writes still land in
// call order. A kernel's store write (kernel M, the collision step, K3, the
// tractor, the warp-in step) is no door write: it integrates from what it
// read, and the queued write still lands over it at the drain (the
// deferral, test_store_offmain.py's held-compute test). Frees and the
// alloc are unchanged.
//
// THE MAIN THREAD'S IDENT (T20 slice 20-F1; Ruling T20-3 F-7; our design)
// is this file's: `threading.main_thread().ident`, read ONCE at
// _dauntless_host's init (install) and held in C. It is only as good as
// `threading`'s own answer: CPython names the thread that first imported
// `threading` the main thread, so the capture would be wrong if
// _dauntless_host were that first import off the main thread (never on the
// host, whose embedded import runs on main, nor under pytest), and it is
// not refreshed after a fork() from a non-main thread (Python re-points
// main_thread() there; the C ident is not). on_main_thread() compares
// PyThread_get_thread_ident() with it and runs no Python; it is THE
// main-thread test, the one every C writer makes first (aitree.cc
// on_descriptor_main_thread, set_index_bindings.cc si::on_main_thread
// and articulation_native.cc main_only_door are calls of it) and the one engine
// Python makes (`_dauntless_host.is_main_thread()`). The deleted
// native_combat `_MAIN_IDENT` global was read by name at each call. A test
// fakes off-main through the TEST-ONLY `test_set_main_ident(ident | None)`
// (an int names that thread main, a negative one no thread; None restores
// the captured ident; cleared with the other seams, tests/helpers/
// in_flight.py TEST_SEAMS), which every reader follows at once. Presentation P's draws refuse off the main thread by the
// same test (presentation_rng.cc, ruling 7).
//
// The queue is locked (a std::mutex), so it stays sound with no GIL; the
// drain applies a batch it took under the lock, so a record appended during
// the apply waits for the next drain. Emptied by transform_offmain_clear:
// engine.host_loop.reset_mission_state and tests/helpers/in_flight.py
// IN_FLIGHT_RESETS. The clear drops the queued WRITES but applies the
// queued FREES (a stale one skipped), so a slot freed off the main thread
// is never leaked by a swap (Track A+B fix round 1, A-m4).
//
// Bindings (install; it captures the main thread's ident first):
//   is_main_thread() -> bool             THE main-thread test
//   main_thread_ident() -> int           the ident it compares with
//   test_set_main_ident(ident | None)    a test's override of that ident
//   transform_offmain_pending() -> int   the queued records (tests)
//   transform_offmain_drain() -> int     apply them in order (main thread):
//                                        the number applied
//   transform_offmain_clear()            drop the writes unapplied, apply
//                                        the frees (main thread)
#pragma once

#include <Python.h>

#include <array>
#include <cstddef>
#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::store_offmain {

// 1 on the main thread, 0 off it, -1 with a Python error (the ident was
// never captured: install did not run). The GIL held; no Python runs.
int on_main_thread();

// A host-only door the engine calls on the main thread only (Track A+B fix
// round 1, ruling AB-2: a write to data a released compute reads, with no
// real off-main caller): off the main thread, RuntimeError "<door>: off
// the main thread; nothing was written" (THE ONE SHAPE every off-main
// refusal has, the door first); pybind11::error_already_set
// on a Python error. The GIL held.
void require_main(const char* door);

// require_main for a raw PyMethodDef entry (or any C caller that must not
// throw): 0 on the main thread; off it -1 with the same RuntimeError
// "<door>: off the main thread; nothing was written" set; -1 with the error
// on a failed test. The GIL held; no Python runs. (The hygiene phase,
// slice 1.3: `if (check_main("<door>") < 0) return nullptr;`, the entry's
// first statement.)
int check_main(const char* door);

// The doors' off-main halves (the GIL held, off the main thread).
void queue_position(std::uint32_t index, std::uint32_t generation, double x, double y,
                    double z);
void queue_rotation(std::uint32_t index, std::uint32_t generation,
                    const std::array<double, 9>& r);
void queue_free(std::uint32_t index, std::uint32_t generation);

// The doors' main-thread halves: count a write to the slot's position /
// rotation (the supersede rule above).
void note_main_position(std::uint32_t index);
void note_main_rotation(std::uint32_t index);

std::size_t pending();
// Main thread only: apply the queued records in order; the number applied
// (a stale record is skipped, not counted).
std::size_t drain();
// Main thread only: drop the queued writes, apply the queued frees.
void clear();

void install(pybind11::module_& m);

}  // namespace dauntless::host::store_offmain
