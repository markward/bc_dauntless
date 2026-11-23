#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <utility>
#include <vector>

#include "dauntless/combat/mirror.h"

// The radiation driver, native (native App layer Stage 4d, Task 2; spec
// docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md
// section 2.2, rulings R1-R5). It replaces the per-tick body of
// engine/appc/radiation.RadiationDriver.update(ships, dt, shared), frozen in
// tests/helpers/nebula_radiation_oracle.py, statement by statement:
//
//   ships = the set's ShipClasses (GetClassObjectList(CT_SHIP)): its
//           members in `_objects` order WITH multiplicity, snapshotted at
//           entry (RadiationMember: the SetIndex's members, read by the
//           binding);
//   _tick_outages: each outage in start order loses dt and ENDS (its
//           subsystem's _radiation_out written 0, the entry dropped) at
//           <= 0 seconds or when its ship is not one of this call's ships
//           that is neither dying nor dead (not out of action);
//   per ship occurrence, in member order, skipped when the difficulty
//           multiplier m <= 0, the ship is warping (warp_state.
//           is_ship_warping: its warp engine's _warp_state != 0), or it is
//           inside an ARMED local nebula (`shared`: the nebula tracker's
//           ships_in_armed, nebula_track.h); else r = the profile's
//           `radiation` column at its distance from the star (profile.
//           sample_for_object: the set row's resolved frame, dist3 of the
//           store position plus the anchor to the star); r <= 0 skipped; else
//           acc = its accumulator (0.0 if none) + dt, and while
//           acc >= 1/16: acc -= 1/16, RAD_ENV(ship, r, m); acc written;
//   every accumulator of a ship not served this call is dropped.
//
// THE ENTRY (RadiationEntry; the binding appends each to the combat effect
// queue as EffectKind::RAD_ENV "RDD", in emission order): Python delivers it
// after the walk (radiation.deliver_env): ET_ENVIRONMENT_DAMAGE to the ship,
// and, if its handler chain ran to the end, apply_chunk(ship, r, m) at once
// -- the gate and its damage adjacent, so a later chunk's handler reads what
// the earlier chunk drained. Every decision of the call is made before any
// delivery (ruling R1, our design): a handler's change to a later ship (its
// warp state, its set, its position) reaches the next call.
//
// THE REFUSALS (counted per call in RadiationSession::refusals; Python logs
// each reason once). Nothing is handed to Python; a refused ship is not
// served (no event, its accumulator dropped):
//   ROWLESS_SHIP  a ship member with no mirror row (R4); it is not one of
//                 the call's ships, so its outages end;
//   NOT_STOCK     its class overrides GetWarpEngineSubsystem (Object
//                 warp_lookup_stock 0), or its warp engine's class overrides
//                 IsWarping (Subsystem is_warping_stock 0): only a raw
//                 test write since Ruling OVR-1 retired R5 (AUD-3);
//   WARP_REF      its _warp_engine_subsystem names no row (-2 or freed);
//   FRAME         its containing set, or that set's resolved frame, cannot
//                 be read (-2 / a freed row, Python's frame lookup raised)
//                 (R4);
//   NO_TRANSFORM  its transform slot is not valid when r needs its
//                 position.
//
// Positions are read from the live TransformStore slot, as ObjectClass.
// GetWorldLocation reads it (the stage runs outside the combat read window).

namespace dauntless::combat::radiation {

enum class RadiationRefusal : int32_t {
    ROWLESS_SHIP = 0, NOT_STOCK, WARP_REF, FRAME, NO_TRANSFORM, kCount
};
const char* radiation_refusal_name(RadiationRefusal r);

struct RadiationMember {
    int64_t handle = -1;  // the member's Object row (-1: none)
    bool ship = false;    // isinstance(member, ShipClass) (the SetIndex flag)
};

struct RadiationEntry {
    int64_t ship = -1;
    double r = 0.0;     // the profile radiation at the decision
    double m = 0.0;     // the difficulty multiplier
};

struct RadiationSession {
    std::vector<RadiationEntry> entries;
    std::array<uint64_t, static_cast<size_t>(RadiationRefusal::kCount)>
        refusals{};
    // The object of each NOT_STOCK refusal (the ship, or its warp engine),
    // in refusal order (Python's log line names its class).
    std::vector<int64_t> not_stock;
};

// radiation.EVENT_HZ: the environment event's rate.
constexpr double kEventHz = 16.0;

// One RadiationDriver.update over `members` (a set's, in `_objects` order)
// for a tick of `dt` at difficulty multiplier `mult` (radiation._mult()).
RadiationSession step(Mirror& m, std::span<const RadiationMember> members,
                      double dt, double mult);

// _maybe_start_outage's registration: subsystem `sub` goes out
// (_radiation_out written 1) for `seconds`, its ship `ship` (-1: none, or a
// ship with no row: ended by the next step). An entry already listed for
// `sub` keeps its place and takes the new ship and seconds (a dict write).
// False, and nothing written, when `sub` names no live Subsystem row.
bool outage_start(Mirror& m, int64_t sub, int64_t ship, double seconds);
// Whether `sub` is listed (the outage pool's exclusion).
bool outage_listed(const Mirror& m, int64_t sub);
// (subsystem, seconds left) in start order (active_outages).
std::vector<std::pair<int64_t, double>> outages(const Mirror& m);
// (ship, seconds banked) for every ship holding an accumulator.
std::vector<std::pair<int64_t, double>> accumulators(const Mirror& m);

// RadiationDriver.reset: every outage ended in start order (written 0 on
// each live row) and every accumulator dropped.
void reset(Mirror& m);
// A new RadiationDriver: the list and the accumulators forgotten. The
// accumulator fields are zeroed on their rows (rad_accum, rad_accum_set);
// no _radiation_out is written (the old driver's subsystems stay as they
// are, as today's Python left them with its dict).
void forget(Mirror& m);

}  // namespace dauntless::combat::radiation
