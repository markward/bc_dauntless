// See collision_frames.h.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/collision_frames.h"

#include <algorithm>

namespace dauntless::combat {

bool coll_is_warping(const Mirror& m, int64_t object) {
    if (object < 0) return false;
    const ObjectRow* o = m.object(object);
    if (!o || !o->is_ship_class) return false;
    const int64_t ref = o->_warp_engine_subsystem;
    if (ref < 0) return false;  // none (-1) or unrepresentable (-2)
    const SubsystemRow* sub = m.subsystem(ref);
    return sub && sub->warp()._warp_state != 0;
}

std::unordered_map<int64_t, SetFrame> coll_frames_from_rows(
    const Mirror& m, const std::vector<int64_t>& also,
    std::size_t* unresolved) {
    std::unordered_map<int64_t, SetFrame> out;
    std::size_t dropped = 0;
    for (const int64_t h : m.live_sets()) {
        const SetRow& r = *m.set(h);
        if (r.set_frame_sys == kFrameOwn) continue;
        if (r.set_in_manager == 0 &&
            std::find(also.begin(), also.end(), h) == also.end())
            continue;
        if (r.set_frame_sys < 0) {  // kFrameUnresolved (or any other < 0)
            ++dropped;
            continue;
        }
        out[h] = SetFrame{r.set_frame_sys, r.set_frame_anchor};
    }
    if (unresolved != nullptr) *unresolved = dropped;
    return out;
}

std::optional<Vec3> coll_offset_between(
    int64_t set_a, int64_t set_b,
    const std::unordered_map<int64_t, SetFrame>& frames) {
    if (set_a >= 0 && set_a == set_b) return Vec3{0.0, 0.0, 0.0};
    if (set_a < 0 || set_b < 0) return std::nullopt;
    const auto a = frames.find(set_a);
    const auto b = frames.find(set_b);
    if (a == frames.end() || b == frames.end()) return std::nullopt;
    if (a->second.system != b->second.system) return std::nullopt;
    return Vec3{b->second.anchor[0] - a->second.anchor[0],
                b->second.anchor[1] - a->second.anchor[1],
                b->second.anchor[2] - a->second.anchor[2]};
}

}  // namespace dauntless::combat
