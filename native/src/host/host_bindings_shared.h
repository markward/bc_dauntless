// native/src/host/host_bindings_shared.h
//
// The host bindings' cross-cutting infrastructure (C runtime phase 2
// hygiene, Task 3; Ruling H-30): what more than one family of the split
// host_bindings.cc needs and no one family owns. Functions are defined in
// host_bindings_shared.cc; THE COMPUTE RELEASE's types and templates are
// defined here whole. Global, as they were (anonymous) in host_bindings.cc.
//
// It carries inline and template bodies: never include it from a
// DAUNTLESS_HOST_EXACT_FP_SOURCES file (one COMDAT under two flag sets).
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <thread>

#include "gil_guard.h"                  // NoPythonScope
#include "dauntless/combat/mirror.h"    // compute_depth

namespace py = pybind11;

// THE MAIN-THREAD RULE for a raw binding (CPA-53; Ruling T20-48): the
// first statement, before its arity check and any conversion. False with
// RuntimeError "<door>: off the main thread (the main thread)" off it.
// Its callers: the K1 session's raw entries, the field counts' reset and
// the FireScript sync (fire_script_bindings.cc) and the fast damage entries
// (damage_bindings.cc).
bool main_first(const char* door);

// ── THE COMPUTE RELEASE (moved from host_bindings.cc unchanged; C runtime
// phase 2 hygiene, Task 3 slice 3.9; Ruling H-30: the GIL release is
// cross-cutting infrastructure). Used by host_bindings.cc's released
// sites (K1's step, kbind, the combat mirror scope, the collision walk's
// segment) and THE PROXIMITY REPORT.
// compute_timers() and gil_probe() are defined, once, in
// host_bindings_shared.cc.

// THE COMPUTE TIMERS (kernels off the lock, Task 1; spec
// 2026-11-03-kernels-off-the-lock-design.md goal 1): a steady_clock span
// around exactly each kernel's compute call -- K0-K3's next(), K3's
// apply_hits (counted as K3's) and K4's k4_eligible -- accumulated per
// kernel (index 0-4; 5 is kernel M, the motion step; 6 the subsystem
// stage's walk, native App layer Stage 3d; 7-13 the sites native App layer
// Stage 11+12 releases, one each: compute_kernel below) and read-and-reset
// by combat_compute_take. Each index reports as one frame profiler row
// (engine/core/frame_profiler.py COMPUTE_ROWS). Pure C++
// inside the span (no CPython): the GIL release (THE GIL RELEASE, below)
// encloses it. A throwing compute still closes its span (RAII) and counts.
struct ComputeTimer {
    std::int64_t ns = 0;
    std::int64_t calls = 0;
};
constexpr int kComputeKernels = 14;

// The timers' one instance (host_bindings_shared.cc).
std::array<ComputeTimer, kComputeKernels>& compute_timers();

class ComputeSpan {
public:
    explicit ComputeSpan(int kernel)
        : t_(compute_timers()[static_cast<size_t>(kernel)]),
          t0_(std::chrono::steady_clock::now()) {}
    ~ComputeSpan() {
        t_.ns += std::chrono::duration_cast<std::chrono::nanoseconds>(
                     std::chrono::steady_clock::now() - t0_)
                     .count();
        ++t_.calls;
    }
    ComputeSpan(const ComputeSpan&) = delete;
    ComputeSpan& operator=(const ComputeSpan&) = delete;

private:
    ComputeTimer& t_;
    std::chrono::steady_clock::time_point t0_;
};

// THE GIL RELEASE (kernels off the lock, Task 3; spec goal 3): a kernel's
// compute -- K0-K3's next(), K3's apply_hits (its hits' native damage),
// kernel M's motion step and, since native App layer Stage 3d (spec
// 2026-11-14-native-app-stage3d-conditions-design.md §4.2), the subsystem
// stage's walk (subsystems::run: its repair piece's condition writes are
// the rows' own, nothing goes back into Python) and, since Stage 11+12
// Task B1 (spec 2026-11-20 §5.2 B1), the environment stages (the defensive
// cloak, the warp states through warp_in_step_all, the nebula tracker, the
// radiation driver, the tractor force) and, since Task C1 (§6.2 C1), the
// collision step (begin's snapshot and each segment of the pair walk
// between stops) -- runs with the GIL
// released, and only the compute: everything before and
// after it in a binding is CPython (the scans, the
// resolver, the queue appends, the record build) and keeps the lock. Each
// site is one released_compute call whose lambda is the kernel call alone
// (tests/unit/test_native_k1_holds_gil.py guards the source). K4 and
// can_detect keep the GIL: single short calls (lock map 5.2).
//
// Any other CPython thread may run while the GIL is released (platform).
// Safe because no Python another thread runs meanwhile mutates what compute
// reads or writes; the main thread itself is in compute. The combat library
// has no CPython (lock map 0), and its hooks (the trace hooks) read C++
// state only. The checklist, one line per mirror mutator Python can reach
// (native_combat; our design unless marked), each kept off a released
// compute:
//   [x] the record members' and watchers' writes (the C setters): each
//       checks the main thread first and refuses off it;
//   [x] the pushes with no real off-main caller -- the part state's
//       (part_slots.h), the launch cache's (launch_cache.h), the set
//       frames' re-push (set_frames.h), the globals and the player
//       (mirror_globals.h), push_arriving -- are C and check the main
//       thread first (T20 slice 20-Xb X-6 deleted the last Python push,
//       reclassify): off the main thread each REFUSES, RuntimeError,
//       the check first, nothing written (T20 slice 20-F1, Ruling T20-3
//       F-5; ruling AB-2. Stage 3e queued them);
//   [x] the writes with a REAL off-main caller are recorded in THE
//       OFF-MAIN QUEUE (offmain_queue.h) and applied by the main thread's
//       drain (THE DRAIN, combat_drain.h): the Set row's contact ids (an
//       off-main door or hide), the id registry's findable write (a
//       finalizer), SetCollisionsOn / EnableCollisionsWith (the C doors'
//       typed records, collision_doors.h; T20 slice 20-J), the set's
//       frame (push_set_frame: a
//       mod thread's AddSet renames the set) and the damage entries below;
//       no Python push queue is left (T20 slice 20-F2);
//   [x] a queued record that meets a stale handle at the drain is logged
//       once there and the drain carries on (combat_drain.h), not raised:
//       the thread that made it is gone;
//   [x] row frees (finalizers): recorded in the pending-free list
//       (native_base.h) and applied by THE DRAIN (combat_drain.h);
//   [x] the four non-kernel damage entries (apply_hit, set_condition,
//       damage_system, set_max_condition): an off-main call is deferred
//       whole to the drain, before it installs the process-wide applier
//       context, and counted `off_main` (OFF THE MAIN THREAD; Stage 3d
//       final review I1);
//   [x] register -> combat_register: native_combat.register raises
//       RuntimeError off the main thread (Stage 3e spec §2.5: queueing it
//       would leave a row-less window), and THE COMPUTE TRIPWIRE (mirror.h compute_depth,
//       counted by released_compute) makes register_row, unregister_row
//       and combat_unregister throw std::logic_error while a compute is
//       released, whoever calls them; the bindings combat_register,
//       combat_unregister and combat_row_bind RAISE off the main thread
//       first (store_offmain::require_main; the hygiene phase's slice 1.2);
//   [x] the frames table on the Set row (Stage 11+12 Task A3,
//       frames_rows.h): combat_set_system_frame is push_set_frame's write
//       (queued off the main thread, above); the viewed-set scalar (frame_view_set)
//       is pushed by host_loop on the main thread, between stages;
//   [x] the Set rows' set-manager membership (set_in_manager; Track A+B
//       fix round 1, ruling AB-2): set_index_set_order, every
//       SetManager._sets write, has a real off-main caller (a mod thread's
//       AddSet / RemoveSet): off the main thread it swaps the order (no
//       compute reads it) and DEFERS the rows' write to the main thread's
//       next settle (set_index_offmain_drain in native_combat.drain(), or
//       the next main-thread push); set_index_member_push is
//       push_set_frame's (queued off the main thread);
//   [x] the step scan (step_scan.h, read by released K3/K4):
//       combat_step_roster, combat_step_scan and combat_step_reset are
//       host-only bindings the engine calls on the main thread, so off it
//       they RAISE RuntimeError (store_offmain::require_main; ruling AB-2);
//   [x] the proximity pass's table (proximity_pass.h, read by the
//       released report): proximity_retrigger's want-byte patch is made
//       only on the main thread; off it (a mod thread's SetTriggerType)
//       it is deferred, and native_combat.drain() drops the table for the
//       next pass to rebuild (proximity_offmain_drain; ruling AB-2);
//   [x] the collision step's inputs (Stage 11+12 Task C1, read by the
//       released walk): coll_push_constants is a host-only door
//       (native_collisions.push_constants, at its import and after a
//       setter, main thread; no engine thread pushes), so off the main
//       thread it RAISES (store_offmain::require_main; ruling AB-2); the
//       held roster is written by combat_coll_roster and consumed by
//       combat_coll_begin, main-thread steps of the driver; the collision
//       store's writers (combat_coll_set_overlay, _add_overlay, _set_on,
//       _set_disabled, _forget, _clear, _set_pieces; the chunk records'
//       own doors already, debris_chunks.h) RAISE off the main thread
//       first (store_offmain::require_main; slice 1.2, with the held
//       roster's combat_coll_roster and combat_coll_end) and refuse inside
//       a released compute (THE COMPUTE TRIPWIRE), and the SDK doors with a real
//       off-main caller (a mod thread's SetCollisionsOn /
//       EnableCollisionsWith) are C (collision_doors.h; T20 slice 20-J):
//       off the main thread they queue a typed record for THE DRAIN
//       (combat_drain.h) first and never reach the store there;
//   [x] B1's state writers (final review W-5): combat_defensive_cloak_set
//       / _reset (the controller state released Cloak reads),
//       combat_nebula_reset (the tracker released Nebula reads),
//       combat_radiation_outage_start / combat_radiation_reset / _forget
//       (the outages and accumulators released Radiation reads),
//       combat_warp_sub_step (the slide / transition released WarpStates
//       reads and writes) and chunks_clear (debris_chunks.h; the chunk
//       records the released collision walk reads) are host-only doors
//       every engine caller makes on the main thread, so off it they
//       RAISE (store_offmain::require_main; ruling AB-2);
//   [x] the effect queue's object append is NOT a mirror mutator and no
//       released compute reads its entries: accepted during a compute,
//       GIL-serialised (ruling AB-1; combat_effect_queue.cc); its bindings
//       (combat_effect_post, _post_native, _post_typed, _take, _clear) are
//       main-thread doors: off it they RAISE first (slice 1.2);
//   [ ] off-main READS of rows a released compute writes are unsupported,
//       whole-vector re-assigns included (RepairSubsystem.
//       _cannot_complete_notified, the part poses): a reader could see a
//       torn value. No engine Python thread reads them (our design): the
//       only Python thread engine/ starts is log_tee's follower, which
//       touches no mirror; a mod's own thread is outside this contract.
//
// The release is declared BEFORE the span, so the compute timer closes
// before the GIL is re-acquired and never counts the wait for it. A throw
// re-acquires the GIL as it unwinds (the release's destructor), before
// pybind translates it; the driver then abandons its session as for any
// exception.
//
// The sites (native App layer Stage 11+12 Task A1, spec 2026-11-20 §4.2
// A1; edited ONLY there): K4 onwards are the stages Stage 11+12 releases
// (Tasks B1-B3, C1). A site with no released_compute call yet is a name
// and a timer only. tests/unit/test_native_k1_holds_gil.py pins the enum,
// compute_kernel and the profiler rows to one table.
enum class ComputeSite : int {
    K0, K1, K2, K3, K3Hits, Motion, Subsystems, K4, Cloak, WarpStates,
    Nebula, Radiation, Tractors, Collisions, ProxReport, kCount
};
constexpr int kComputeSites = static_cast<int>(ComputeSite::kCount);

// The timer index (one per frame profiler row, COMPUTE_ROWS): K0-K3 0-3
// (K3Hits is K3's), K4 4, kernel M 5, the subsystem stage's walk 6, then
// one each for the Stage 11+12 sites.
constexpr int compute_kernel(ComputeSite s) {
    switch (s) {
        case ComputeSite::K0: return 0;
        case ComputeSite::K1: return 1;
        case ComputeSite::K2: return 2;
        case ComputeSite::K3: return 3;
        case ComputeSite::K3Hits: return 3;
        case ComputeSite::Motion: return 5;
        case ComputeSite::Subsystems: return 6;
        case ComputeSite::K4: return 4;
        case ComputeSite::Cloak: return 7;
        case ComputeSite::WarpStates: return 8;
        case ComputeSite::Nebula: return 9;
        case ComputeSite::Radiation: return 10;
        case ComputeSite::Tractors: return 11;
        case ComputeSite::Collisions: return 12;
        case ComputeSite::ProxReport: return 13;
        case ComputeSite::kCount: break;
    }
    return -1;
}
static_assert(compute_kernel(ComputeSite::ProxReport) == kComputeKernels - 1,
              "a ComputeSite past the compute timers");

// THE GIL PROBE (test only; tests/unit/test_native_gil_release.py,
// tests/integration/test_native_off_lock_stress.py). Unarmed -- always, in
// play -- a released compute pays one relaxed load. Armed, each released
// compute call counts itself per site, and whether PyGILState_Check() read 0
// inside it (callable without the GIL). Armed, it can also:
//   hold   the next `holds` calls each wait, GIL released, until another
//          thread's Python steps (combat_gil_probe_step) or `hold_ns`
//          passes: a churning thread then provably runs while compute does;
//          `ran` counts calls during whose release a step arrived, `during`
//          those with one across the compute call itself;
//   throw  std::runtime_error from inside the released region of the next
//          call at `throw_site` (Review Focus 3).
// The counters are the main thread's (it computes and takes them); `steps`
// is the only one another thread writes.
struct GilProbe {
    std::atomic<bool> armed{false};
    std::atomic<std::int64_t> steps{0};
    int holds = 0;
    std::int64_t hold_ns = 0;
    int throw_site = -1;
    std::int64_t thrown = 0;
    std::array<std::int64_t, kComputeSites> calls{}, released{}, ran{},
        during{};
};

// The probe's one instance (host_bindings_shared.cc).
GilProbe& gil_probe();

template <class F>
auto gil_probe_compute(ComputeSite site, F& compute) {
    GilProbe& p = gil_probe();
    const auto i = static_cast<size_t>(site);
    ++p.calls[i];
    if (PyGILState_Check() == 0) ++p.released[i];
    const std::int64_t entered = p.steps.load();
    if (p.holds > 0) {
        --p.holds;
        const auto until = std::chrono::steady_clock::now() +
                           std::chrono::nanoseconds(p.hold_ns);
        while (p.steps.load() == entered &&
               std::chrono::steady_clock::now() < until)
            std::this_thread::yield();
    }
    if (p.throw_site == static_cast<int>(site)) {
        p.throw_site = -1;
        ++p.thrown;
        throw std::runtime_error("combat GIL probe: thrown in compute");
    }
    const std::int64_t before = p.steps.load();
    auto r = compute();
    const std::int64_t after = p.steps.load();
    if (after != entered) ++p.ran[i];
    if (after != before) ++p.during[i];
    return r;
}

// THE COMPUTE TRIPWIRE's count (mirror.h compute_depth; Stage 3e): in
// BEFORE the release and out after the GIL is back, so no other thread can
// run Python inside the window without seeing it; a throw unwinds it too.
class ComputeDepth {
public:
    ComputeDepth() {
        dauntless::combat::compute_depth().fetch_add(1, std::memory_order_acq_rel);
    }
    ~ComputeDepth() {
        dauntless::combat::compute_depth().fetch_sub(1, std::memory_order_acq_rel);
    }
    ComputeDepth(const ComputeDepth&) = delete;
    ComputeDepth& operator=(const ComputeDepth&) = delete;
};

// The region also opens a NoPythonScope (gil_guard.h; Stage 11+12 Task A1):
// a DAUNTLESS_REQUIRE_GIL chokepoint reached inside it aborts in Debug.
template <class F>
auto released_compute(ComputeSite site, F&& compute) {
    const ComputeDepth depth;
    const py::gil_scoped_release release;
    const dauntless::host::NoPythonScope no_python;
    const ComputeSpan span(compute_kernel(site));
    if (gil_probe().armed.load(std::memory_order_relaxed)) [[unlikely]]
        return gil_probe_compute(site, compute);
    return compute();
}
