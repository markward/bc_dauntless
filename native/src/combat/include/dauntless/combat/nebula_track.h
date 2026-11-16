#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <vector>

#include "dauntless/combat/mirror.h"

// The nebula tracker, native (native App layer Stage 4d, Task 1; spec
// docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md
// section 2.1, rulings R1-R5). It replaces the body of
// engine/appc/nebula_runtime.NebulaTracker.update(pSet, ships, dt), frozen
// in tests/helpers/nebula_radiation_oracle.py, statement by statement:
//
//   nebulae = the set's MetaNebulae (GetClassObjectList(CT_NEBULA) +
//             MetaNebula_Cast), ships = its ShipClasses
//             (GetClassObjectList(CT_SHIP)): both from the set's members in
//             `_objects` order WITH multiplicity, snapshotted at entry
//             (NebulaMember: the SetIndex's members, read by the binding);
//   no nebula: `_inside` cleared (armed and accumulators kept, so the next
//             visit is a first sighting again: the re-arm quirk, kept),
//             then each ship whose sensor range a nebula scaled
//             (nebula_sensor_saved) is restored: NEB_RESTORE;
//   per nebula occurrence, in member order:
//             first = it has no inside list (`key not in _inside`);
//             hull, shield = its `_damage` (GetDamage());
//             armed = hull > 0 or shield > 0 (written);
//             accum = accum (0 the first time) + dt; fire = armed and
//             accum >= 1/16, then accum -= 1/16 (written);
//             per ship occurrence, in member order, inside its spheres
//             (IsObjectInNebula, the store position):
//               joins `now` (once); not inside LAST call (`prev`): NEB_ENTER
//               (a ship listed twice enters twice); fire: NEB_ENV;
//             each ship of `prev` not in `now` that is still a member exits,
//             in the order the ships first appear: NEB_EXIT; inside = now.
//
// THE ENTRIES (NebulaEntry; the binding appends each to the combat effect
// queue, combat_effect_queue.h, as the EffectKind of the same name, in
// emission order; Python delivers them after the walk, nebula_runtime):
//   NEB_ENTER  (nebula, ship, first, hull, shield): ET_ENTERED_NEBULA, the
//              sensor scale, and on a first sighting the creation hit with
//              the damage read at the decision;
//   NEB_ENV    (nebula, ship): ET_ENVIRONMENT_DAMAGE, then the listeners;
//   NEB_EXIT   (nebula, ship): ET_EXITED_NEBULA, then the sensor restore;
//   NEB_RESTORE (ship): the sensor restore.
// Every decision is made before any delivery (ruling R1, our design): a
// handler's change to a later ship's position, a nebula's spheres or its
// damage reaches the next call, where Python's loop read it at once.
//
// THE REFUSALS (counted per call in NebulaSession::refusals; Python logs each
// reason once). Nothing is handed to Python:
//   ROWLESS_SHIP  a ship member with no mirror row (R4): not a ship of this
//                 call (never enters, exits silently);
//   NO_TRANSFORM  a ship row whose transform slot is not valid: the same;
//   NOT_STOCK     a MetaNebula whose CLASS overrides IsObjectInNebula or
//                 GetDamage (nebula_stock 0, decided per type at
//                 registration, R5): the nebula is not visited;
//   DAMAGE        a MetaNebula row whose `_damage` is not two numbers
//                 (unreachable: the field validates): not visited.
// A member with no row that is not a ship cannot be told a MetaNebula (the
// class flag is the row's): passed over (every engine object has a row; only
// a test's forget_rows makes one row-less).
//
// Positions are read from the live TransformStore slot, as ObjectClass.
// GetWorldLocation reads it (never the published pose: the stage runs
// outside the combat read window).

namespace dauntless::combat::nebula {

enum class NebulaEffect : int32_t { ENTER = 0, ENV, EXIT, RESTORE, kCount };
const char* nebula_effect_name(NebulaEffect e);

enum class NebulaRefusal : int32_t {
    ROWLESS_SHIP = 0, NO_TRANSFORM, NOT_STOCK, DAMAGE, kCount
};
const char* nebula_refusal_name(NebulaRefusal r);

struct NebulaMember {
    int64_t handle = -1;  // the member's Object row (-1: none)
    bool ship = false;    // isinstance(member, ShipClass) (the SetIndex flag)
};

struct NebulaEntry {
    NebulaEffect kind = NebulaEffect::ENTER;
    int64_t nebula = -1;  // RESTORE: -1
    int64_t ship = -1;
    bool first = false;   // ENTER only
    double hull = 0.0, shield = 0.0;  // ENTER only
};

struct NebulaSession {
    std::vector<NebulaEntry> entries;
    std::array<uint64_t, static_cast<size_t>(NebulaRefusal::kCount)>
        refusals{};
    // The nebula of each NOT_STOCK refusal, in refusal order (Python's log
    // line names its class).
    std::vector<int64_t> not_stock;
};

// ENV_DAMAGE_EVENT_HZ (nebula_runtime.py): the environment event's rate.
constexpr double kEnvDamageEventHz = 16.0;

// One NebulaTracker.update over `members` (a set's, in `_objects` order).
NebulaSession step(Mirror& m, std::span<const NebulaMember> members,
                   double dt);

// ships_in_armed_nebula: every ship inside a nebula whose last visit armed
// it, each once (track order, then inside order).
std::vector<int64_t> ships_in_armed(const Mirror& m);

// Whether `ship` is inside any tracked nebula (host_loop's `in_neb`).
bool inside_any(const Mirror& m, int64_t ship);

// NebulaTracker.reset: every track gone, and every Object row's
// nebula_sensor_saved cleared (the saved ranges forgotten, unrestored).
void reset(Mirror& m);

}  // namespace dauntless::combat::nebula
