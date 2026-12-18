#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/step_scan.h"

#include <algorithm>

namespace dauntless::combat {

namespace {

constexpr const char* kWhyNames[] = {
    "no_row", "stale", "is_dead", "not_ship", "duplicate", "set",
};
static_assert(sizeof(kWhyNames) / sizeof(kWhyNames[0]) ==
              static_cast<size_t>(ScanWhy::kCount));

void add_set(const Mirror& m, std::vector<int64_t>& sets, int64_t h) {
    if (h < 0 || m.set(h) == nullptr) return;
    if (std::find(sets.begin(), sets.end(), h) == sets.end())
        sets.push_back(h);
}

// The containing set of the Object row `h` (a torpedo's target or source),
// or -1 when it names no live row.
int64_t set_of(const Mirror& m, int64_t h) {
    const ObjectRow* r = h >= 0 ? m.object(h) : nullptr;
    return r ? r->_containing_set : -1;
}

}  // namespace

const char* scan_why_name(ScanWhy w) {
    return kWhyNames[static_cast<size_t>(w)];
}

void StepScan::begin() {
    ++serial;
    taken = false;
    ships.clear();
    index.clear();
    excluded.clear();
    sets.clear();
}

void StepScan::hold_roster(std::vector<int64_t> handles) {
    roster = std::move(handles);
    roster_held = true;
}

void StepScan::drop_roster() {
    roster.clear();
    roster_held = false;
}

void StepScan::exclude(ScanWhy why) {
    const auto i = static_cast<size_t>(why);
    ++counts[i];
    const uint32_t bit = uint32_t{1} << i;
    if (!(reported & bit)) {
        reported |= bit;
        fresh |= bit;
    }
}

void StepScan::reset_counts() {
    counts = {};
    reported = 0;
    fresh = 0;
}

StepScan& step_scan() {
    static StepScan s;
    return s;
}

void gather_roster(StepScan& s, int64_t obj_kind, int kind_shift) {
    s.fresh = 0;
    s.ships.reserve(s.roster.size());
    s.index.reserve(s.roster.size());
    for (size_t i = 0; i < s.roster.size(); ++i) {
        const int64_t h = s.roster[i];
        if ((h >> kind_shift) != obj_kind) {
            s.exclude(ScanWhy::no_row);
            continue;
        }
        s.ships.push_back(h);
        s.index.push_back(static_cast<int64_t>(i));
    }
}

void check_rows(const Mirror& m, StepScan& s) {
    s.sets.clear();
    std::vector<int64_t> ships, index;
    ships.reserve(s.ships.size());
    index.reserve(s.ships.size());
    std::vector<int64_t> kept;  // sorted, for the duplicate check
    for (size_t i = 0; i < s.ships.size(); ++i) {
        const int64_t h = s.ships[i];
        const ObjectRow* r = m.object(h);
        if (r == nullptr) {
            s.exclude(ScanWhy::stale);
            continue;
        }
        // A row is one object: a handle twice is the same ship listed twice
        // (map B8 risk 4). The first stays in.
        const auto at = std::lower_bound(kept.begin(), kept.end(), h);
        if (at != kept.end() && *at == h) {
            s.exclude(ScanWhy::duplicate);
            continue;
        }
        ScanWhy why = ScanWhy::kCount;
        const int64_t cs = r->_containing_set;
        if (r->is_damageable == 0)
            why = ScanWhy::is_dead;
        else if (r->is_ship_class == 0)
            why = ScanWhy::not_ship;
        else if (cs != -1 && (cs < 0 || m.set(cs) == nullptr))
            why = ScanWhy::set;
        if (why != ScanWhy::kCount) {
            s.exclude(why);
            s.excluded.push_back(h);
            continue;
        }
        kept.insert(at, h);
        ships.push_back(h);
        index.push_back(s.index[i]);
        if (cs != -1) add_set(m, s.sets, cs);
    }
    s.ships = std::move(ships);
    s.index = std::move(index);
    // The torpedoes' own sets, then their targets' and sources' (a target
    // outside ships_list is guided from its row: its set needs a frame).
    for (const TorpedoRow& t : m.torpedoes().rows()) {
        if (!t.alive) continue;
        if (t.cset >= 0) add_set(m, s.sets, t.cset);
        add_set(m, s.sets, set_of(m, m.torpedo_ref(t, TorpField::_target_ship)));
        add_set(m, s.sets, set_of(m, m.torpedo_ref(t, TorpField::_source_ship)));
    }
    s.taken = true;
}

// THE FRAME RULE, the step's copy (final review W-6; the host's shared one
// is native/src/host/frames_rows.h offset_between_sets): statuses instead of
// a Python fallback, no set-manager refusal, as frames.py for K3 / K4.
OffsetStatus offset_between(const Mirror& m, const StepScan&, int64_t a,
                            int64_t b, Vec3& out) {
    if (a == b) {
        // frames.py: `a is b` -> _ZERO if a SetClass else None, the frame
        // never resolved. Every Set row is a SetClass (sets.py registers
        // in SetClass.__init__).
        if (a == -1) return OffsetStatus::none;
        if (a < 0 || m.set(a) == nullptr) return OffsetStatus::unrepresentable;
        out = {0.0, 0.0, 0.0};
        return OffsetStatus::ok;
    }
    if (a == kRefUnrepresentable || b == kRefUnrepresentable)
        return OffsetStatus::unrepresentable;
    // frame_of(None) is None.
    if (a == -1 || b == -1) return OffsetStatus::none;
    const SetRow* fa = m.set(a);
    const SetRow* fb = m.set(b);
    if (fa == nullptr || fb == nullptr) return OffsetStatus::unrepresentable;
    if (fa->set_frame_sys == kFrameUnresolved ||
        fb->set_frame_sys == kFrameUnresolved)
        return OffsetStatus::missing;
    if (fa->set_frame_sys < 0 || fa->set_frame_sys != fb->set_frame_sys)
        return OffsetStatus::none;
    // tuple(b - a for a, b in zip(fa.anchor_gu, fb.anchor_gu))
    const Vec3& aa = fa->set_frame_anchor;
    const Vec3& ab = fb->set_frame_anchor;
    out = {ab[0] - aa[0], ab[1] - aa[1], ab[2] - aa[2]};
    return OffsetStatus::ok;
}

}  // namespace dauntless::combat
