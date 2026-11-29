#pragma once

#include <cstddef>
#include <cstdint>
#include <span>
#include <utility>
#include <vector>

#include "dauntless/combat/damage.h"
#include "dauntless/combat/mirror.h"

// The subsystem stage, native (phase 6 A1; plan
// docs/superpowers/plans/2026-11-05-phase6-b0-a1-subsystems.md, stage map
// docs/superpowers/plans/2026-11-05-phase6-a1-subsystem-stage-map.md; the
// walk without Python: native App layer Stage 3a, spec
// docs/superpowers/specs/2026-11-13-native-app-stage3a-power-shields-
// design.md §2, §4).
//
// The subsystem stage (engine/core/loop.py's _update_ship_subsystems, driven
// by engine/appc/native_subsystems.py) walks each ship of a set in roster
// order and runs, per ship, four pieces in this order: the shield
// generator's regen, the power plant's tick (with the consumer pump), the
// cloak's transition and the repair bay's tick. run() walks the whole set in
// one call, start to finish, with no Python call (our design, Stage 3a):
//
//   * the SDK-visible events a piece reports are QUEUED (THE ENTRIES), in
//     walk order, never posted mid-walk; the driver delivers them after
//     every set's walk and articulation (effect_queue.flush(boundary=
//     False)). BC queues its events too (TGEventManager's queue, RE tier;
//     when its pump runs relative to the tick is not reconstructed): the
//     delivery point is our design. A handler's change therefore reaches
//     no later ship or piece of the same stage (spec §2.3);
//   * articulation is the fifth piece of each ship (THE ARTICULATION
//     PIECE), native since Stage 3c Task 12. No other piece reads part
//     poses or articulation state, so its place changes nothing they
//     compute (checked, Stage 3a Task 5);
//   * the repair piece's condition writes are made in the mirror (the row
//     owns every value they write, Stage 3d); their effect-queue entries
//     (`dmg`) are queued by the binding after the walk, in one batch.
//
// THE ENTRIES (SubsystemEntry; the binding appends each to the combat
// effect queue, combat_effect_queue.h, as the EffectKind of the same name,
// in this order, once the walk is over: this library does not link the
// queue). Each one's state change is in the mirror before it is queued (the
// row owns it), so an entry always stands for an effect that happened:
//   SHIELD_CROSS  (generator, watcher 0-6, old, new): a shield watcher whose
//                 new value crosses one of its checks. The new value is
//                 committed to the row first (the watcher's value is its
//                 owner's row); delivery fires the checks crossed between
//                 old and new as registered THEN (ruling E3). Queued only
//                 when the walk sees a crossing against the checks
//                 registered AT WALK TIME (our design): unlike K0's WATCH,
//                 a check an earlier delivery in the same flush adds to a
//                 watcher with no walk-time crossing misses this tick's
//                 crossing (the pre-3a synchronous walk would not).
//   BATTERY_CROSS (plant, 0 main / 1 backup, old, new): the same, on a
//                 battery watcher.
//   BREACH        (plant): _breach_fired latched; delivery (C,
//                 subsystem_deliveries.h) takes the one death path.
//   DECLOAK       (cloak, was cloaked): a forced decloak. The piece snaps
//                 _cloak_state to DECLOAKED and resets _transition_elapsed
//                 itself (CloakingSubsystem._force_decloak's two writes);
//                 delivery logs, marks the contacts and, when it was
//                 CLOAKED, fires ET_DECLOAK_COMPLETED.
//   CLOAK_DONE    (cloak, 1 cloaked / 0 decloaked): the transition done,
//                 its state and clock written first.
//   REPAIR_CANNOT (bay, member): a destroyed queue member told the first
//                 time (added to _cannot_complete_notified first).
//   REPAIR_DONE   (bay, item): a repaired item at max; delivery discards it
//                 from the queue, then fires ET_REPAIR_COMPLETED.
//
// THE SKIPS (Task 8 rulings R8-1, R8-2, R8-4). A SHIELD, POWER, CLOAK or
// REPAIR piece the mirror cannot run -- a ship with no row when the walk
// starts (NO_ROW), a subsystem ref the mirror cannot name, a row not ready,
// an offline question it cannot answer -- is not run at all: nothing
// written, nothing queued. Each skip is logged in the session
// (SubsystemSession::skips) and counted per (piece, reason) process-wide
// (skip_count); the driver logs each reason once, and the goldens and the
// audit hold every count at 0. These are defensive: no stock code path
// leads to one (an object the mirror cannot encode, a non-engine class).
// The per-member skips go on with the rest: the pump's CONSUMER, the repair
// walk's QUEUE_MEMBER and REPAIR_ITEM. Nothing frees a row while the walk
// runs (no Python runs in it), so the skips of a row freed mid-walk
// (LOST_ROW, BAY_GONE, POST_BREACH_UNREADY) went with the mid-walk Python
// (our design, Stage 3a).
//
// THE OWNED FIELDS (native App layer Stage 3a; our design). A native piece
// writes the mirror and nothing else: every field it writes (the ones the
// former Python piece, deleted in phase 6 Task 8, wrote) is OWNED by the
// row -- Python reads it back from the subsystem's native record (an
// adopted watcher's value included; the native_combat OwnedField /
// OwnedFloatList / OwnedRampField descriptors are deleted, C runtime phase
// 2), with no copy back. Since Stage 3d the row
// owns the repair piece's `_condition`, `_threshold_state` and condition
// watcher values too: nothing is copied back.
//
// THE SHIELD PIECE (Task 3): the generator's regen (the deleted Python
// ShieldSubsystem.Update's, bit for bit; native only since Task 8), on the
// generator the ship's `_shield_subsystem` names. The ship's row ref
// decides: -1 (None) is no call at all; kRefUnrepresentable, or a
// since-freed row, is a skip (REF); a live row is native unless its
// shield_watch_ok is 0, a face list is not six long, or its `_is_offline`
// question is one the mirror cannot answer (subsystem_is_offline throws):
// then the piece is SKIPPED (THE SKIPS). A script that patches
// ShieldSubsystem's methods is NOT honoured (spec §3 "Mods and patches
// (Part A)": BC's per-tick update was internal C++ that ignored such
// patches). Then:
//   accum = accum + dt; below SHIELD_CHARGE_PERIOD_S: write accum, done.
//   accum = 0; ramp[f] = cur[f]/max[f] (0 where max <= 0, NaN too);
//   offline: if any face is non-zero, every face 0, then the watchers;
//            else done;
//   online:  per face with max != 0, cur = min-by-`>`(cur + cps*dt, max),
//            then the watchers.
// THE WATCHERS: indices 0..5 take GetSingleShieldPercentage(f), 6 takes
// GetShieldPercentage(). Each watcher's new value is written; one that
// crosses any of its checks (the watcher's crossing test) is also queued,
// SHIELD_CROSS (THE ENTRIES).
//
// THE POWER PIECE (Task 4): the plant's tick with its consumer pump (the
// deleted Python PowerSubsystem.Update's, bit for bit), on the plant the
// ship's `_power_subsystem` names. The ship's row ref decides as the
// shield's does: -1 (None) is no call; kRefUnrepresentable, a since-freed
// row or a row whose power_kind is not a plant's is a skip (REF). A live
// plant is native unless something the piece will read is one the mirror
// cannot answer -- then, after the breach (which reads only the plant's
// own row), a skip with nothing else written (power_unready): its
// `_property` unrepresentable or not power_props_ok (PROPERTY); its battery
// watchers not power_watch_ok (BATTERY_WATCH); its `_parent_ship` (whose
// `_powered_consumers` the pump walks) not a live ShipClass row
// (PARENT_SHIP); the interval's `_is_offline` question or condition
// percentage unanswerable (OFFLINE). A consumer not a live row of a known
// power_kind, or a tractor system whose children are not all live tractor
// beams, is passed over by the pump alone (CONSUMER, that consumer only;
// the rest of the plant runs). A script patching PowerSubsystem's, a
// consumer's or a property's methods is not honoured (spec §3 "Mods and
// patches (Part A)"), and neither is a consumer class's own
// GetPowerWanted: the wanted total is the attach-order sum of
// `_power_wanted` (what the former Python pump's guard read for every
// consumer class the engine has; deleted in phase 6 Task 8). Then, in
// order:
//   breach: IsDestroyed() and not _breach_fired -> _breach_fired = True,
//           BREACH queued, and the tick goes on;
//   no property: done (no interval, no pump, no watchers);
//   interval = interval + dt; at >= POWER_INTERVAL: elapsed = interval,
//           interval = 0 (RESET, not subtracted), dispensed = 0; unless
//           offline the recharge (PowerOutput * condPct * elapsed) fills
//           main up to MainBatteryLimit, spills to backup up to
//           BackupBatteryLimit, discards the rest; the conduit budgets,
//           UNCONDITIONALLY: main = min(main battery, MainConduitCapacity *
//           condPct * elapsed), backup = min(backup battery,
//           BackupConduitCapacity * elapsed); available = their sum;
//   the pacing: this tick's allowance = (main + backup conduit budget left,
//           each capped by its battery: min(conduit, max(battery, 0)))
//           * dt / (POWER_INTERVAL - interval), or all of it when that time
//           left is <= dt; every conduit draw below takes at most the
//           allowance left and lowers it by what it got (a tick wanting
//           no more than its allowance draws exactly as without it);
//   the pump, when the parent ship has consumers: the ship's sensor array
//           (_sensor_subsystem) first, then each other consumer in attach
//           order (the wanted total is summed in attach order), by its
//           power_kind (PoweredSubsystem's rules, the
//           tractor's _wants_power, the cloak's; the former Python
//           _update_power methods, deleted in phase 6 Task 8):
//           not wanting power zeroes its four draw fields (the cloak also
//           snapshots the backup battery into _backup_reserve); a free
//           consumer (normal*dt <= 0) is 0/0/1/1; DRAWS_DIRECT_FROM_MAIN
//           steals normal*dt from the main battery (StealPower) and the
//           cloak CLOAK_RESERVE_DRAIN_PER_SECOND*dt from the backup
//           (StealPowerFromReserve), NEITHER counted in _power_dispensed;
//           every other consumer draws normal*dt*slider through the
//           conduits by its POWER_MODE (0 main first, 1 backup first,
//           anything else -- PSM_DIRECT_MAIN (3) included -- the final
//           else, backup only), counted in _power_dispensed; then
//           _power_wanted_total is the attach-order sum;
//   the battery watchers, main then backup, each fed `battery / limit`
//           (0 when the limit is not > 0), as the shield watchers are:
//           written, and queued as BATTERY_CROSS when a check is crossed.
//
// THE CLOAK PIECE (Task 5): the cloak's transition (the deleted Python
// CloakingSubsystem.Update's, bit for bit), on the cloak the ship's
// `_cloaking_subsystem` names (decided as the shield's ref is; a live row
// whose power_kind is not a cloak's is a skip, REF). Its offline test is
// IsDisabled() or IsDestroyed() only (not _is_offline). Then, in Python's
// order:
//   offline: trying to cloak (CLOAKING or CLOAKED) -> forced decloak, else
//           nothing;
//   trying to cloak, CLOAK_RESERVE_DRAIN_PER_SECOND > 0 and _backup_reserve
//           (the power piece's snapshot, this tick's) <= MIN_RESERVE_TO_
//           HOLD_CLOAK -> forced decloak;
//   CLOAKING or DECLOAKING: _transition_elapsed += dt; at >= its
//           _transition_duration the state snaps (CLOAKED / DECLOAKED) and
//           the clock resets to 0, both written, then CLOAK_DONE queued.
// A forced decloak writes _cloak_state = DECLOAKED and _transition_elapsed
// = 0.0, then queues DECLOAK (was cloaked: the state was CLOAKED). Either
// is the piece's last line.
//
// THE REPAIR PIECE (Task 5): the bay's repair tick (the deleted Python
// RepairSubsystem.Update's, bit for bit), on the bay the ship's
// `_repair_subsystem` names (decided as the shield's ref is; a live row
// that is not is_repair_bay is a skip, REF). Its gates are the bay's own
// condition > 0 only (not _is_offline, dying or radiation).
//   dt <= 0, an empty queue, the bay's condition <= 0: done. Its
//           `_property` -1 is no teams: done; unrepresentable, stale or not
//           repair_props_ok: a skip (PROPERTY). NumRepairTeams <= 0 or
//           MaxRepairPoints <= 0: done. The bay's condition percentage must
//           be answerable (else a skip, OFFLINE, before any write);
//   THE WALK, over the queue in order: stop when it is past the end or
//           the worked list holds `teams`; a member whose condition is <= 0
//           is added to _cannot_complete_notified (written) and queued,
//           REPAIR_CANNOT, the first time, and passed over; any other
//           member leaves the notified set (written) and is worked. A
//           member with no live row (kRefUnrepresentable or freed) is
//           passed over, counted (a QUEUE_MEMBER skip), and the walk goes
//           on (ruling R8-4);
//   none worked: done. Else raw = (points * bayCondPct) * dt,
//           per_item = raw / len(worked); per item gain = per_item /
//           complexity (complexity <= 0 is 1.0), and ShipSubsystem.
//           Repair(gain): gain <= 0 is nothing, else the condition write
//           min(GetMaxCondition(), condition + gain) through damage.h's
//           set_condition (its writes and effect-queue entries in `dmg`,
//           the same as SetCondition's native chain makes; called
//           directly: by Part A and the Appc contract a patched damage
//           function or an instance patch on the item is not honoured
//           here, as nowhere in the damage chain);
//           completed when the condition is then >= GetMaxCondition().
//           An item the mirror cannot finish (a set_condition fallback, a
//           max condition it cannot read) has ITS writes undone and is
//           passed over, counted: a REPAIR_ITEM skip (our design, Stage 3a:
//           the original Appc never ran a script's override of the repair
//           chain; there is no Python hand-back). Every other item keeps
//           the same share;
//   the completions, in item order: REPAIR_DONE queued for each.
//
// THE ARTICULATION PIECE (native App layer Stage 3c, Task 12; spec
// 2026-11-14-native-app-stage3c-motion-design.md §6.1): the native port of
// articulation.tick_ship (articulation_step.h; the Python one is deleted,
// Stage 3e Task 11), the last piece of each ship with a row, in roster
// order -- where the driver ran tick_ship before. It
// writes the ship's articulation state, and for a ship whose pose moved its
// has_posed_parts and pose table; the session lists, by row handle in
// roster order, the ships whose pose moved (pose_changed: the driver's
// render push) and whose flag flipped (flag_flipped: the driver's
// hull-piece sync), and the refusals (art_refusals). The state is the
// row's own (Stage 3c Task 13: OWNED; the deleted native_combat.OwnedPoseMap
// was its view; the articulation methods read it in C, articulation_native.h).
// A ship with no row is the driver's
// articulation refusal (a NO_ROW skip's ship: articulation_refusals no_row;
// native App layer Stage 3e Task 6). `articulate` false (the frozen
// articulation oracle's arm only; no caller since hygiene slice 2.9) leaves
// the piece out.

namespace dauntless::combat {

// The pieces of one ship, in the walk's order; ARTICULATION (THE
// ARTICULATION PIECE) has no skips: a ship it cannot step is a refusal.
enum class SubsystemPiece : int32_t {
    SHIELD = 0,
    POWER = 1,
    CLOAK = 2,
    REPAIR = 3,
    ARTICULATION = 4,
    kCount
};

// What an entry reports (THE ENTRIES; the effect queue's kinds of the same
// names: combat_subsys_kinds() names them).
enum class SubsystemEffect : int32_t {
    SHIELD_CROSS = 0,
    BATTERY_CROSS,
    BREACH,
    DECLOAK,
    CLOAK_DONE,
    REPAIR_CANNOT,
    REPAIR_DONE,
    kCount
};

const char* subsystem_piece_name(SubsystemPiece p);
const char* subsystem_effect_name(SubsystemEffect e);

// Why a piece was skipped (THE SKIPS; combat_subsys_kinds() names them).
enum class SubsystemSkip : int32_t {
    NO_ROW = 0,       // the ship had no row when the walk started
    REF,              // the piece's subsystem unnamed, freed or of another kind
    SHIELD_UNREADY,   // the generator's lists or watchers not native-ready
    OFFLINE,          // an offline / condition question the mirror can't answer
    PROPERTY,         // the subsystem's property unnamed, freed or not *_ok
    BATTERY_WATCH,    // the plant's battery watchers not native-ready
    PARENT_SHIP,      // the plant's parent ship not a live ShipClass row
    CONSUMER,         // a consumer the pump cannot run (that consumer)
    QUEUE_MEMBER,     // a repair-queue entry unnamed or freed (that member)
    REPAIR_ITEM,      // a worked item the native chain can't finish (that item)
    kCount
};

const char* subsystem_skip_name(SubsystemSkip k);

// One skip: the ship's position, the piece, why, and the subsystem it was
// about (-1 when none).
struct SubsystemSkipRecord {
    int64_t ship_pos = -1;
    SubsystemPiece piece = SubsystemPiece::SHIELD;
    SubsystemSkip why = SubsystemSkip::NO_ROW;
    int64_t sub = -1;
};

// One queued event (THE ENTRIES): `sub` the generator, plant, cloak or bay
// row; `code` the watcher index (SHIELD_CROSS), 0 main / 1 backup
// (BATTERY_CROSS), the flag (DECLOAK: was cloaked; CLOAK_DONE: cloaked) or
// the member / item row (REPAIR_*); `old_value` / `new_value` a crossing's
// values (0 otherwise).
struct SubsystemEntry {
    SubsystemEffect kind = SubsystemEffect::SHIELD_CROSS;
    int64_t sub = -1;
    int64_t code = 0;
    double old_value = 0.0;
    double new_value = 0.0;
};

// One stage over one set: what the walk did.
struct SubsystemSession {
    std::vector<int64_t> ships;      // Object handles, roster order
    double dt = 0.0;
    // THE ENTRIES, in walk order.
    std::vector<SubsystemEntry> entries;
    // THE SKIPS, in walk order.
    std::vector<SubsystemSkipRecord> skips;
    // THE ARTICULATION PIECE: row handles in roster order. pose_changed: a
    // part's pose moved; flag_flipped: has_posed_parts flipped. The
    // refusals as (ship position, articulation::ArtRefusal), and how many
    // ships the step ran for (a rig, no refusal).
    std::vector<int64_t> pose_changed, flag_flipped;
    std::vector<std::pair<int64_t, int32_t>> art_refusals;
    int64_t art_stepped = 0;
    // The repair piece's condition writes (damage.h set_condition), every
    // ship's, in walk order: their effect-queue entries, queued by the
    // binding after the walk, and their undo log (no Python write: the row
    // owns every value, Stage 3d).
    DamageOut dmg;
};

namespace subsystems {

// One stage over `ship_handles` (roster order; -1: a ship with no row) for
// a tick of `dt`: the whole walk, every ship's five pieces (articulation
// left out when `articulate` is false: the oracle arm). Writes the mirror
// (the owned fields); queues nothing itself (the binding appends `entries`
// and `dmg`'s entries).
SubsystemSession run(Mirror& m, std::span<const int64_t> ship_handles,
                     double dt, bool articulate = true);

// THE SKIPS, process-wide: how many of (piece, reason) since the last
// reset_skip_counts().
uint64_t skip_count(SubsystemPiece p, SubsystemSkip why);
void reset_skip_counts();

}  // namespace subsystems

}  // namespace dauntless::combat
