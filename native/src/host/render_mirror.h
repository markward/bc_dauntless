// native/src/host/render_mirror.h
//
// Main's mirrors of what a draw produced (render-thread spec 6.6: Python reads
// main-side data). frame() applies them inside the inline hook, before the
// key snapshot, poll and CEF pump -- where the draw used to write them -- so a
// JS->Python handler in the pump sees them and its own writes stay last.
// Header-only, so host_tests covers it without the bindings. No GL, no Python.
#pragma once

#include <algorithm>
#include <cstdint>
#include <unordered_map>
#include <vector>

#include <scenegraph/world.h>

namespace dauntless::host {

/// Write the draw's far-tier fades (key = index << 32 | generation) back into
/// main's instances: what the draw used to write in place. Main's zeroing
/// stays authoritative: nothing is written while the tier is off, and only
/// keys still flagged (far_set_rocks) are written, so a rock that main
/// unflagged or a tier main switched off keeps its fade of 0.
inline void mirror_far_fades(scenegraph::World& world,
                             const std::unordered_map<std::uint64_t, float>& fades,
                             const std::vector<std::uint64_t>& flagged, bool far_enabled) {
    if (!far_enabled) return;
    for (const auto& [key, fade] : fades) {
        if (std::find(flagged.begin(), flagged.end(), key) == flagged.end()) continue;
        const scenegraph::InstanceId id{static_cast<std::uint32_t>(key >> 32),
                                        static_cast<std::uint32_t>(key & 0xffffffffu)};
        if (scenegraph::Instance* inst = world.get(id)) inst->far_fade = fade;
    }
}

}  // namespace dauntless::host
