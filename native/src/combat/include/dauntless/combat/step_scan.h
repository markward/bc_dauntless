#pragma once

#include <array>
#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"

// The per-step ship scan and frame table that K4 (eligibility) and K3
// (projectiles) share (spec docs/superpowers/specs/2026-11-01-native-combat-
// k3-k4-design.md §4.1).
//
// At the top of `cb.eligibility` the driver scans the step's `ships_list`
// once (native_combat.step_scan -> the binding combat_step_scan): the
// binding reads each entry's Object handle from its instance dict and fills
// `ships` / `index`; check_rows() then checks the rows themselves and
// collects the distinct Set handles in play. Python resolves
// frames.frame_of(set) for each of those sets, EVERY step (never cached
// across steps), and sends the frame table (combat_step_frames).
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
    no_row,     // an entry with no Object row (binding)
    stale,      // its handle names no live Object row
    is_dead,    // no real IsDead (has_real_is_dead 0)
    not_ship,   // not a ShipClass (an engine ObjectClass subclass may
                // answer GetRadius from elsewhere: ProximityCheck)
    duplicate,  // the same row listed again (the first stays in)
    set,        // its _containing_set is unrepresentable or stale
    kCount
};
static_assert(static_cast<int>(ScanWhy::kCount) <= 32,
              "StepScan::reported is one bit per ScanWhy");

const char* scan_why_name(ScanWhy w);

// One frame-table entry: frames.frame_of(set) as Python resolved it this
// step. `key` is the frame key interned per step (two sets in one star
// system share it); -1 when frame_of returned None. `anchor` is anchor_gu.
struct FrameEntry {
    int64_t set = -1;
    int64_t key = -1;
    Vec3 anchor{0.0, 0.0, 0.0};
};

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
    // their sources', in first-seen order: every set a K3 or K4 compare can
    // meet has a frame (the driver frames each).
    std::vector<int64_t> sets;
    // This step's frame table (empty until combat_step_frames).
    std::vector<FrameEntry> frames;

    // Ships left out, by why, since reset_counts() (not by begin()), and
    // the whys already reported (bit i): exclude() sets `fresh` for a why
    // counted for the first time, for the driver's one log line.
    std::array<int64_t, static_cast<size_t>(ScanWhy::kCount)> counts{};
    uint32_t reported = 0;
    uint32_t fresh = 0;

    // A new step: empties the step's state, bumps the serial.
    void begin();
    // The frame entry for `set`, or nullptr.
    const FrameEntry* frame(int64_t set) const;
    // One ships_list entry left out, counted.
    void exclude(ScanWhy why);
    void reset_counts();
};

// Process-wide: one step at a time (GIL held, ruling J).
StepScan& step_scan();

// The row-level checks over s.ships / s.index (after the binding filled
// them): every handle a live ShipClass Object row with a real IsDead, no
// handle twice, every _containing_set none or a live Set; an entry that
// fails is left out (`exclude`, `excluded`). Fills s.sets (ships' sets,
// then the torpedo table's, its targets' and sources') and sets s.taken.
void check_rows(const Mirror& m, StepScan& s);

// frames.offset_between(set_a, set_b) over this step's frame table.
enum class OffsetStatus : int32_t {
    ok,               // `out` holds the offset (exact zeros for one set)
    none,             // Python returns None: other frame, or no set
    missing,          // a set with no frame-table entry
    unrepresentable,  // a -2 or stale set handle
};

// `a`, `b`: Set handles as an Object row's _containing_set holds them (-1
// None, -2 unrepresentable). Same handle: exact zeros for a live Set (a
// SetClass; frame never resolved), None for -1. Different: both frames
// looked up; either frame None or keys differ -> none; else b.anchor -
// a.anchor per component.
OffsetStatus offset_between(const Mirror& m, const StepScan& s, int64_t a,
                            int64_t b, Vec3& out);

}  // namespace dauntless::combat
