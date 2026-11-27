#pragma once

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <utility>
#include <vector>

#include "dauntless/combat/mirror.h"

// The sensor-detection kernel: THE rule behind engine/appc/
// sensor_detection.py (`can_detect` and its pieces) and engine/appc/
// sensor_occlusion.py (`blocked`), answered from the Mirror with no Python
// crossing. It is the one implementation (C runtime phase 2 Task 20 slice
// 20k-c): the modules' public names are C entry points over it
// (native/src/host/sensor_queries.h).
//
// Each function is a line-for-line port of the deleted Python function of
// the SAME NAME (frozen in tests/helpers/oracle_sensor_detection.py and
// oracle_sensor_occlusion.py, the differentials' reference), in its gate
// order (docs/reference/engine/native-combat/can-detect-inputs.md §1, §4,
// §9.3), so the two read side by side. Floats
// are Python's: double, the same operand order, py_min/py_max in Python's
// argument order, and every comparison written so a NaN takes the branch
// Python takes.
//
// Arguments are Object row handles. `now` is a game time the caller reads
// (sensor_queries.h drift_now / occ_now): in concealment_at, the nebula
// drift clock (App.g_kTimerManager.GetGameTime()); in occ_blocked, the
// occlusion cache's clock (App.g_kUtopiaModule.GetGameTime()). These are
// NOT the same value today (CDM §3 #12
// assumed they were): the shim's TGTimerManager has no GetGameTime, so the
// drift clock reads 0.0. can_detect, which needs both, takes `occ_now`.
//
// REFUSAL. Every function throws std::invalid_argument when it cannot
// answer exactly as the Python rule would. No caller asks Python instead:
// the public entries count a refusal and answer False / 0.0
// (sensor_queries.h), the kernels count their own (k*_refusals). The cases:
//   * a ref it reaches reads kRefUnrepresentable (-2): a non-None Python
//     referent the mirror cannot name. -1 is None and is answered here;
//   * a ref it reaches names a row that is gone (stale);
//   * an Object's transform is invalid (Python's _get_xyz would log and read
//     the origin; unreachable for a registered object, CDM §9.5);
//   * the nebula noise meets a non-finite value (nebula_density.h
//     NonFiniteNoise: Python raises there, and the public entries raise
//     too, never a silent answer; R5);
//   * a case the mirror cannot prove matches the Python: a plain (non-Meta)
//     Nebula in `jammed` (Python calls a _Stub), a parent ship with no
//     ShipClass flag in `_out_of_action`, a MetaNebula with no _fbm.
// Only what the query actually reaches is checked, as in the Python.
//
// State written (sensor_state.h): the latch, the memo, the probe-walk guard
// and the occlusion caches, exactly where and when the Python writes its own.
// A throw can leave a write the Python would ALSO have made before raising at
// the same point (a latch flip, a rebuilt rock list); re-asking the same
// question gives the same answer.

namespace dauntless::combat {

// The fallback for a ref the mirror cannot name: it reads kRefUnrepresentable
// (-2: a referent with no row, which since Stage 3e only a test fake or a
// test's forget_rows makes) or names a row that is gone. A
// std::invalid_argument, so every caller that catches the kernel's refusals
// catches this one too (the sensor entries count it `refused`,
// native/src/host/sensor_queries.h; no caller hands a sensor query to Python
// any more). The callers that need to tell it apart do so by type and count
// their own refusal: kernel M (motion_refusals DroppedRef: the ship
// holds still) and the render feed (refusals dropped_ref; Stage 3e Task 6,
// our design). Thrown for a Subsystem or Object ref (`_parent_subsystem`,
// `_parent_ship`, ...) and a `_property`.
struct UnnamedRef : std::invalid_argument {
    using std::invalid_argument::invalid_argument;
};

// Pieces of the subsystem surface the weapon fire gates (fire_gates.h) share:
// subsystems._is_offline after its IsDisabled/IsDestroyed test (radiation
// outage on the subsystem or its parent, then the parent ship out of action),
// and ShipSubsystem.GetConditionPercentage (the property max when set).
bool is_offline_after_condition(const Mirror& m, const SubsystemRow& sub);
double condition_percentage(const Mirror& m, const SubsystemRow& sub);

// ShipSubsystem.IsDisabled / IsDestroyed (reading _max_condition, not the
// property max) and subsystems._is_offline on a leaf subsystem, as the
// detection kernel asks them. subsystem_is_offline throws
// std::invalid_argument where the mirror cannot answer (an unrepresentable
// parent, a parent ship that is not a ShipClass row): the caller hands that
// question to Python. Shared with the subsystem stage (subsystem_step.cc:
// the shield piece; the power plant's recharge gate).
bool subsystem_is_disabled(const SubsystemRow& s);
bool subsystem_is_destroyed(const SubsystemRow& s);
bool subsystem_is_offline(const Mirror& m, const SubsystemRow& s);
// ShipSubsystem.GetMaxCondition: the property template's MaxCondition when
// set and > 0, else _max_condition. Throws std::invalid_argument for a
// `_property` the mirror cannot name (the subsystem stage's repair piece).
double subsystem_max_condition(const Mirror& m, const SubsystemRow& s);

// sensor_detection.effective_sensor_range
double effective_sensor_range(const Mirror& m, int64_t ship);

// sensor_detection.concealment_at
double concealment_at(const Mirror& m, int64_t ship, double now);

// sensor_detection.is_hidden_by_cloak
bool is_hidden_by_cloak(const Mirror& m, int64_t target);

// sensor_detection.jammed
bool jammed(const Mirror& m, int64_t observer, int64_t target);

// sensor_detection.in_reach (writes the probe-walk guard only)
bool in_reach(Mirror& m, int64_t observer, int64_t target);

// sensor_occlusion.blocked (owns both occlusion caches)
bool occ_blocked(Mirror& m, int64_t observer, int64_t target, double now);

// A SET LIST MEMBER the mirror cannot name (a -2 entry, or a freed row) in
// a list can_detect walks -- a set's ships (_major_rocks: the occluding
// rocks) or nebulae (_local_concealment, jammed) -- is SKIPPED, not a
// fall-back (Stage 3b, Task 4 review; our design, with Python's occlusion
// as precedent, which treats a failing member as "not blocked"): it
// neither blocks, conceals nor jams. One row-less ship in a set must not
// make every detection in that set unanswerable. Counted per entry walked
// (a rock walk is cached per tick, so once per walk), by list:
struct SensorSkips {
    int64_t rock_members = 0;         // _major_rocks: a set's ships
    int64_t concealment_nebulae = 0;  // _local_concealment: a set's nebulae
    int64_t jammed_nebulae = 0;       // jammed: a set's nebulae
};
// Process-wide (combat_sensor_skip_counts; native_combat.counts()
// "sensor_skipped_members").
SensorSkips& sensor_skips();

// How many times each query ANSWERED (returned; a throw is not counted)
// since the last reset. A query asked from inside another -- can_detect's
// own concealment sample, its occlusion test, a probe's can_detect -- is
// counted too, as the Python's public functions count nested calls. A
// readback for tests (sensor_query_counts; C runtime phase 2 Task 20, slice
// 20k-a): nothing in the kernel reads it. Process-wide, as SensorSkips.
struct SensorQueryCounts {
    int64_t can_detect = 0;
    int64_t concealment_at = 0;
    int64_t in_reach = 0;
    int64_t jammed = 0;
    int64_t effective_sensor_range = 0;
    int64_t is_hidden_by_cloak = 0;
    int64_t blocked = 0;  // occ_blocked
};
SensorQueryCounts& sensor_query_counts();

// sensor_detection.can_detect. `use_memo` is step_memo.active(): the memo is
// read and written only when it is true AND no optional argument is given
// (dist_sq and concealment absent, apply_concealment true), as the Python.
//
// Two clocks, as in the Python: `now` is the nebula drift clock
// (App.g_kTimerManager.GetGameTime), and
// `occ_now` the occlusion cache's (App.g_kUtopiaModule.GetGameTime). They are NOT the same value today: the
// shim's TGTimerManager has no GetGameTime, so _game_time() reads 0.0.
// `occ_now` absent means `now`.
bool can_detect(Mirror& m, int64_t observer, int64_t target, double now,
                bool use_memo, std::optional<double> dist_sq_gu = std::nullopt,
                bool apply_concealment = true,
                std::optional<double> concealment = std::nullopt,
                std::optional<double> occ_now = std::nullopt);

// sensor_occlusion.begin_tick / reset
void occ_begin_tick(Mirror& m, double now_gt);
void occ_reset(Mirror& m);

// sensor_detection.reset_concealment_state / _latched. `latched` throws on a
// handle that is not a live Object row, like set_latched.
void latch_reset(Mirror& m);
bool latched(const Mirror& m, int64_t observer, int64_t target);

// sensor_detection._set_latched for a registered pair (ruling R7: one latch
// owner). Throws std::invalid_argument, writing nothing, when either handle
// is not a live Object row.
void set_latched(Mirror& m, int64_t observer, int64_t target, bool broken);

// The audit (Task 6 fix 1): every observer latched against `target`, sorted.
// A native can_detect(a, b) -- its probe walk included -- writes only pairs
// whose target is b, so snapshot(b) / restore(b, snapshot) undoes all of it.
std::vector<int64_t> latch_snapshot(const Mirror& m, int64_t target);
// Replace target's pairs with `observers` (rows no longer live are skipped).
void latch_restore(Mirror& m, int64_t target,
                   const std::vector<int64_t>& observers);

// Every latched (observer, target) pair `h` is in, either side, sorted (a
// readback: the latch is the kernel's alone, and an unregistered row's pairs
// are dropped with it, SensorState::drop_object).
std::vector<std::pair<int64_t, int64_t>> latch_pairs_of(const Mirror& m,
                                                        int64_t h);

// step_memo.forget() for sensor_detection._answers AND subsystems._mounts
// (weapon_geometry.h's mount memo)
void memo_clear(Mirror& m);

}  // namespace dauntless::combat
