#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <vector>

#include "dauntless/combat/mirror.h"

// The defensive-cloak controller, native (native App layer Stage 4d, Task 3;
// spec docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md
// section 2.3, rulings R1-R7). It replaces the per-tick body of
// engine/appc/defensive_cloak.tick_defensive_cloak (its frozen copy's runs
// are recorded test vectors, tests/fixtures/environment_step_vectors.json.gz),
// statement by statement:
//
//   ships = the Ships roster read whole at the call (`list(iter_ships())`:
//           every set in order, each set's members in `_objects` order,
//           WITH multiplicity, rocks included), one handle per member;
//   per ship occurrence, _update_ship:
//     no AI (has_ai 0: GetAI() is None)              -> forget, done;
//     no cloak (_cloaking_subsystem -1), or a cloak that IsDisabled() or
//       IsDestroyed() (ShipSubsystem's leaf rules)   -> forget, done;
//     no hull (_hull -1)                             -> done (nothing);
//     pct = hull.GetConditionPercentage();
//     hiding: elapsed += dt;
//       not IsTryingToCloak() (state not CLOAKING / CLOAKED)
//                                         -> forget, LOG(FORCED_OUT);
//       pct >= 0.70                       -> StopCloaking, forget,
//                                            LOG(REPAIRED, pct);
//       elapsed >= 60                     -> StopCloaking, forget with a
//                                            60 s cooldown, LOG(TIMEOUT);
//     not hiding: a cooldown runs down by dt and goes at <= 0; then
//       pct < 0.35 and a target (has_target, R7) and no cooldown and the
//       reserve recovered (no plant, or its backup limit falsy, or reserve
//       >= 0.5 * limit)                   -> StartCloaking, hiding,
//                                            elapsed 0, LOG(HIDE, pct);
//   the prune: every ship's state not in the snapshot is dropped
//   (`live_among` of the whole snapshot).
// forget = hiding 0, elapsed 0; the cooldown only set (never cleared) by it.
// StartCloaking / StopCloaking are CloakingSubsystem's: a no-op from
// CLOAKED / CLOAKING (from DECLOAKED / DECLOAKING); else the state
// (_cloak_state 1 / 3) and its clock (_transition_elapsed 0.0) are written
// here and the side effects queued (CLOAK_BEGIN / DECLOAK_BEGIN).
//
// THE ENTRIES (DefensiveEntry; the binding appends each to the combat effect
// queue in emission order): CLOAK_BEGIN(cloak) / DECLOAK_BEGIN(cloak), only
// when StartCloaking / StopCloaking acted (Python delivers the side-effect
// half: the dev log, ET_CLOAK_BEGINNING / ET_DECLOAK_BEGINNING, the SFX and,
// for CLOAK_BEGIN, the weapon stop); LOG(ship, code, pct), only when `dev`
// (the controller's dev trace). Every decision of the call is made before
// any delivery (ruling R1, our design): a handler's change to a later ship
// reaches the next call, and def_hiding is already set when the
// ET_CLOAK_BEGINNING handler runs.
//
// THE REFUSALS (counted per call in DefensiveSession::refusals; Python logs
// each reason once). Nothing is handed to Python; a refused ship is not
// decided (no entry, no state written for it):
//   ROWLESS_SHIP  a member with no Object row (R4);
//   NOT_STOCK     its cloak slot holds no cloak or its power slot no power
//                 plant (the ship half, def_ship_stock 0, reached only by a
//                 raw test write since Ruling OVR-1, is deleted with the
//                 field: T20 slice 20-G5b) (the row's kind record: C
//                 runtime phase 2 Task 10 -- a subsystem's methods are C,
//                 so its class's overrides and patches are not the step's
//                 business); the handle of the offending object goes on
//                 not_stock;
//   CLOAK_REF     its _cloaking_subsystem names no row (-2 or freed);
//   HULL          its _hull names no row, or the hull's max condition
//                 cannot be read (its property's MaxCondition the row
//                 could not hold);
//   POWER         its _power_subsystem names no row, or the plant's
//                 PowerProperty values are not the row's (power_props_ok
//                 0, a property the mirror cannot name).

namespace dauntless::combat::defensive_cloak {

// The tunables (our design; their Python twins in defensive_cloak.py were
// deleted in hygiene Task 5, tests pin these values).
// Hull-condition thresholds (fraction 0..1): hide below the first,
// re-engage at/above the second. The hysteresis gap prevents thrash.
constexpr double kCloakHullThreshold = 0.35;
constexpr double kFitToFightThreshold = 0.70;
// Anti-thrash re-entry gate (fraction 0..1 of the backup reserve's limit).
// A ship forced out of DEFENSIVE by reserve exhaustion has a ~0 reserve;
// without this gate it would re-enter at once (still crippled, still
// targeted) and re-fire StartCloaking every few frames. Requiring the
// reserve to rebuild past this fraction makes it fight via its SDK AI while
// its reactor recovers: a weak reactor stays out longer.
constexpr double kReentryReserveFraction = 0.5;
// Max seconds in one defensive episode (AI ships hid indefinitely); after a
// timeout the ship is held out for kCooldownS so a healthy ship cannot
// re-cloak on the next frame. Both tunable by eye.
constexpr double kTimeoutS = 60.0;
constexpr double kCooldownS = 60.0;

enum class DefensiveRefusal : int32_t {
    ROWLESS_SHIP = 0, NOT_STOCK, CLOAK_REF, HULL, POWER, kCount
};
const char* defensive_refusal_name(DefensiveRefusal r);

enum class DefensiveEffect : int32_t { CLOAK_BEGIN = 0, DECLOAK_BEGIN, LOG };

// LOG's code: which dev trace line (DEF_LOG's C body,
// subsystem_deliveries.cc b_def_log).
enum class DefensiveLog : int32_t {
    FORCED_OUT = 0, REPAIRED, TIMEOUT, HIDE
};

struct DefensiveEntry {
    DefensiveEffect kind = DefensiveEffect::CLOAK_BEGIN;
    int64_t subject = -1;   // the cloak (CLOAK_BEGIN / DECLOAK_BEGIN), the
                            // ship (LOG)
    DefensiveLog code = DefensiveLog::FORCED_OUT;
    double pct = 0.0;       // the hull fraction (REPAIRED, HIDE)
};

struct DefensiveSession {
    std::vector<DefensiveEntry> entries;
    std::array<uint64_t, static_cast<size_t>(DefensiveRefusal::kCount)>
        refusals{};
    // The object of each NOT_STOCK refusal, in refusal order (Python's log
    // line names its class).
    std::vector<int64_t> not_stock;
};

// One tick_defensive_cloak over `ships` (the Ships roster's handles, -1 for
// a member with no row) for a tick of `dt`; LOG entries only with `dev`.
DefensiveSession step(Mirror& m, std::span<const int64_t> ships, double dt,
                      bool dev);

// is_defensive: Object handle `ship` hides (def_hiding); false for a stale
// or non-Object handle.
bool hiding(const Mirror& m, int64_t ship);

}  // namespace dauntless::combat::defensive_cloak
