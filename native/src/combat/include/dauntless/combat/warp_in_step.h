#pragma once

#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

// The native warp-state step (native App layer Stage 4d Task 5, spec
// docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md
// section 2.5; our design): warp_state.tick_warp_states' per-ship body,
// a bit-exact port of WarpEngineSubsystem.step_dewarp_drive (with
// _hold_ship and _end_dewarp_drive) then tick_transition. The Python
// bodies are gone from the engine; their frozen copy's runs are recorded
// test vectors, tests/fixtures/environment_step_vectors.json.gz. It reads
// and writes only the combat
// mirror and the transform store, and emits no event.
//
// Per ship (an Object handle), in Python's order:
//   1. no live Object row: NoRow (warp_lookup_stock, always 1 since Ruling
//      OVR-1 retired R5's override check, is deleted with its NotStock:
//      T20 slice 20-G5b);
//   2. `sub = ship.GetWarpEngineSubsystem()`: the row's
//      _warp_engine_subsystem; -1 (None) or a subsystem that is not a
//      WarpEngineSubsystem (warp_in_kind 0): nothing to do; -2 or a freed
//      row: DroppedRef (warp_in_kind 2, reached only by a raw test write
//      since Ruling OVR-1, is deleted with its NotStock: T20 slice 20-G5b);
//   3. step_dewarp_drive: no slide (_dewarp_drive []): nothing. Else the
//      parent (GetParentShip: _parent_ship, else the climb by
//      _parent_subsystem, ShipSubsystem._climb_to_ship); None (-1) ends the
//      slide unmoved. A parent the mirror cannot name or whose row is gone
//      is DroppedRef; one that is no ShipClass (is_ship_class 0; the
//      deleted warp_hold_stock held the same fact, T20 slice 20-G5b) is
//      NotStock;
//      dead (_dead), dying (_dying, or _life_time < DYING_THRESHOLD) or in
//      no set (_containing_set -1) ends the slide unmoved; a containing set
//      the mirror cannot name (-2) or whose row is gone is DroppedRef (our
//      design: Python would read it as a set and slide on). Otherwise
//      `elapsed += dt`, and the ship is held at the placement on landing
//      (elapsed >= 2.0 - 1e-9: then the slide ends) or at the smoothstep
//      lerp `a + (b - a) * k`, k = t*t*(3.0 - 2.0*t), t = elapsed / 2.0.
//      A hold the transform store cannot take (an invalid handle) is
//      BadTransform.
//      THE HOLD (_hold_ship): the store position and the slide's rotation,
//      _velocity (0, 0, 0), _angular_velocity (0, 0, 0) and _angular_space
//      1 (DIRECTION_WORLD_SPACE, written through Mirror::set_i so the field
//      is present: SetAngularVelocity's two writes), _current_speed 0.0,
//      _current_angular_velocity (0, 0, 0).
//      THE END (_end_dewarp_drive): _dewarp_drive [] (None), _placement -1,
//      then the parent's `arriving` re-read as native_combat._arriving_flag
//      reads it (its own warp engine's slide, after the clear) -- only with
//      a parent (push_arriving(None) writes nothing). A parent whose
//      _warp_engine_subsystem the mirror cannot read (-2, a freed row) is
//      DroppedRef, decided before anything is written: such a slide never
//      ends. Each tick that would land it is refused whole (R4: counted
//      dropped_ref, no Python fallback), so elapsed stops short of landing
//      and the ship stays held where the last step put it;
//   4. tick_transition: no transition ([] or absent): nothing. Else
//      `remaining -= dt`; remaining <= 1e-9 lands it (_warp_state 0,
//      _transition_remaining None), else the new remaining is written.
// A REFUSAL writes nothing of that ship (its slide and transition both
// wait); every number is computed as CPython computes it (double,
// left-associative, no fused multiply-add: this source is in the
// directory-wide -ffp-contract=off list).
namespace dauntless::combat::warp_in {

// Twins of WarpEngineSubsystem's class constants (the step's own: a class
// whose constants differ is stepped with these, Ruling OVR-1) and of
// objects.DYING_THRESHOLD.
constexpr double kDriveSeconds = 2.0;    // DEWARP_DRIVE_SECONDS
constexpr double kLandEpsilon = 1e-9;    // _LAND_EPSILON
constexpr int64_t kNotWarping = 0;       // WES_NOT_WARPING
constexpr int64_t kWorldSpace = 1;       // DIRECTION_WORLD_SPACE
constexpr double kDyingThreshold = 1.0e6;
// The slide's layout in the row's 16 doubles.
constexpr size_t kStart = 0, kEnd = 3, kRot = 6, kElapsed = 15,
                 kDriveLen = 16;
// warp_in_kind (Field comment).
constexpr int64_t kNotWarpEngine = 0, kStockWarpEngine = 1;

enum class WarpRefusal : int32_t {
    None = 0, NoRow, DroppedRef, BadTransform, NotStock, Unrepresentable,
    kCount
};
const char* warp_refusal_name(WarpRefusal r);

struct WarpStepResult {
    WarpRefusal refusal = WarpRefusal::None;
    // NotStock: the handle whose class is not stock (the ship, its warp
    // engine or the parent), for the log line naming it; else -1.
    int64_t not_stock = -1;
};

// One ship's warp-state step (the list above).
WarpStepResult warp_in_step(Mirror& m, dauntless::TransformStore& store,
                            int64_t ship, double dt);

// One refused ship of warp_in_step_all: its handle (-1 kept), the reason
// and the not-stock handle (-1 unless NotStock).
struct WarpStepRefused {
    int64_t handle = -1;
    WarpRefusal why = WarpRefusal::None;
    int64_t not_stock = -1;
};

// The stage (warp_state.tick_warp_states; native App layer Stage 11+12
// Task B1): warp_in_step per handle, in `handles` order (a handle listed
// twice is stepped twice), its refusals collected in that order. One call,
// so the binding releases the GIL around the whole loop.
std::vector<WarpStepRefused> warp_in_step_all(
    Mirror& m, dauntless::TransformStore& store,
    const std::vector<int64_t>& handles, double dt);

// One warp engine's step_dewarp_drive or tick_transition alone (the
// Python methods' bodies; the stage runs both through warp_in_step). `sub`
// with no row is NoRow; one that is not a WarpEngineSubsystem
// (warp_in_kind 0) is NotStock.
WarpStepResult dewarp_drive_step(Mirror& m, dauntless::TransformStore& store,
                                 int64_t sub, double dt);
WarpStepResult transition_step(Mirror& m, int64_t sub, double dt);

}  // namespace dauntless::combat::warp_in
