#pragma once

#include <array>
#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"

// The per-step ship scan that K4 (eligibility) and K3 (projectiles) share
// (spec docs/superpowers/specs/2026-11-01-native-combat-k3-k4-design.md
// §4.1).
//
// The scan reads the tick's Ships roster (native App layer Stage 11+12 Task
// B2, spec 2026-11-20 §5.2 B2), not a Python list. The roster is read ONCE
// per tick, where the host takes the tick's ship list (native_combat.
// tick_ships -> the binding combat_step_roster: the Ships roster, iter_ships'
// order, each member's handle from the set index, -1 row-less) and HELD
// (hold_roster) until the step ends (drop_roster: native_combat.clear_step,
// a test's combat_clear). At the top of `cb.eligibility` the driver scans
// it (native_combat.step_scan -> the binding combat_step_scan):
// gather_roster() fills `ships` / `index` from the held handles, check_rows()
// then checks the rows themselves and collects the distinct Set handles in
// play. A ship that leaves its set, or is deleted from it, after the tick's
// read stays in the step's scan; one added after it is in the next tick's
// (as when the host passed the tick's list). Their frames are the Set
// rows' (frames_table.h; native App layer Stage 11+12 Task A3): written by
// the frame's one door (native_combat.push_set_frame), so no per-step
// frame table is resolved or sent.
//
// EXCLUSION, NOT STAND-DOWN (Stage 3b spec 2026-11-13 §4.6; our design: a
// refusal applies to the smallest unit that names its cause). A ship the
// scan cannot represent is LEFT OUT of it -- not in `ships`, counted per
// ship by ScanWhy (counts, logged once by the driver) -- and the scan is
// always usable: K4 reads a left-out ship as ineligible, K3 never hit-tests
// it, and a torpedo guided at one with a row (`excluded`) flies on. The
// scan has no override reason (an instance attribute or an unseen class):
// a Python override of an engine method is not honoured (the Appc
// contract, Mark 2026-11-13).

namespace dauntless::combat {

// Why a ships_list entry was left out of the scan.
enum class ScanWhy : int32_t {
    no_row,     // an entry with no Object row (gather_roster)
    stale,      // its handle names no live Object row
    is_dead,    // no real IsDead (is_damageable 0)
    not_ship,   // not a ShipClass (an engine ObjectClass subclass may
                // answer GetRadius from elsewhere: ProximityCheck)
    duplicate,  // the same row listed again (the first stays in)
    set,        // its _containing_set is unrepresentable or stale
    kCount
};
static_assert(static_cast<int>(ScanWhy::kCount) <= 32,
              "StepScan::reported is one bit per ScanWhy");

const char* scan_why_name(ScanWhy w);

struct StepScan {
    // Bumped by every begin(): a kernel can tell a scan from the last one.
    uint64_t serial = 0;
    // A scan filled this step's state (check_rows ran since begin()).
    bool taken = false;
    // Object handle per ships_list entry kept, in list order, and the
    // entry's index in ships_list (K4 returns those).
    std::vector<int64_t> ships;
    std::vector<int64_t> index;
    // The live rows left out (stale, is_dead, not_ship, set): a torpedo
    // guided at one flies on (k3_projectiles.h). A duplicate's row stays in
    // `ships`, a row-less entry has no handle.
    std::vector<int64_t> excluded;
    // Distinct live Set handles named by the kept ship rows'
    // _containing_set, then by the torpedo rows' cset, their targets' and
    // their sources', in first-seen order (every live Set row has its
    // frame on the row).
    std::vector<int64_t> sets;

    // Ships left out, by why, since reset_counts() (not by begin()), and
    // the whys already reported (bit i): exclude() sets `fresh` for a why
    // counted for the first time, for the driver's one log line.
    std::array<int64_t, static_cast<size_t>(ScanWhy::kCount)> counts{};
    uint32_t reported = 0;
    uint32_t fresh = 0;

    // The tick's Ships roster read (Task B2): each member's handle (-1 for
    // a member with no row), in roster order, held from the tick's list
    // point until the step ends. begin() keeps it: a second scan in one
    // step scans the same read.
    std::vector<int64_t> roster;
    bool roster_held = false;

    // A new step: empties the step's state, bumps the serial. The held
    // roster is kept.
    void begin();
    // The tick's roster read, held (replacing any held one).
    void hold_roster(std::vector<int64_t> handles);
    // The step is over (or the mirror was cleared): no roster held.
    void drop_roster();
    // One ships_list entry left out, counted.
    void exclude(ScanWhy why);
    void reset_counts();
};

// Process-wide: one step at a time. Written ONLY on the main thread with
// the GIL held (the host's combat_step_roster / _scan / _reset refuse off
// native_combat._MAIN_IDENT's thread: Track A+B fix round 1, ruling AB-2),
// so released K3/K4, which read it on the main thread, never see a write
// land mid-compute.
StepScan& step_scan();

// The scan's gather (Task B2): s.ships / s.index from the held roster, in
// its order, each member's index its roster position; a member whose handle
// is not an Object handle (`(h >> kind_shift) != obj_kind`: -1 row-less) is
// left out (no_row, counted). Sets s.fresh to 0 first (the whys counted for
// the first time by this scan). Requires s.roster_held.
void gather_roster(StepScan& s, int64_t obj_kind, int kind_shift);

// The row-level checks over s.ships / s.index (after gather_roster filled
// them): every handle a live ShipClass Object row with a real IsDead, no
// handle twice, every _containing_set none or a live Set; an entry that
// fails is left out (`exclude`, `excluded`). Fills s.sets (ships' sets,
// then the torpedo table's, its targets' and sources') and sets s.taken.
void check_rows(const Mirror& m, StepScan& s);

// frames.offset_between(set_a, set_b) over the Set rows' frames
// (frames_table.h).
enum class OffsetStatus : int32_t {
    ok,               // `out` holds the offset (exact zeros for one set)
    none,             // Python returns None: other frame, or no set
    missing,          // a set whose row frame is unresolved (kFrameUnresolved:
                      // frame_of raised at its door)
    unrepresentable,  // a -2 or stale set handle
};

// `a`, `b`: Set handles as an Object row's _containing_set holds them (-1
// None, -2 unrepresentable). Same handle: exact zeros for a live Set (a
// SetClass; frame never resolved), None for -1. Different: both rows'
// frames read; either unresolved -> missing; either an own frame
// (kFrameOwn) or the system ids differ -> none; else b.anchor - a.anchor
// per component. The scan is not read (the frames are the rows'); the
// parameter keeps the kernels' call shape.
OffsetStatus offset_between(const Mirror& m, const StepScan& s, int64_t a,
                            int64_t b, Vec3& out);

}  // namespace dauntless::combat
