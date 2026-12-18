// native/tests/host/render_mirror_test.cc
//
// Main's mirror of the draw's far-tier fades (render_mirror.h). The draw
// computes fades for the rocks flagged when the packet was built; main may
// switch the tier off or unflag a rock after that (a JS->Python handler in the
// inline CEF pump; any binding once the draw runs on its own thread), zeroing
// the fade. The mirror must not write the old fade back over that zero, or the
// rock's mesh stays skipped with no impostor drawn: the rock vanishes.
#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>
#include <vector>

#include "render_mirror.h"

namespace {

std::uint64_t key_of(scenegraph::InstanceId id) {
    return (static_cast<std::uint64_t>(id.index) << 32) | id.generation;
}

TEST(RenderMirror, FarFadesReachFlaggedRocksWhileTheTierIsOn) {
    scenegraph::World world;
    const auto rock = world.create_instance(0);
    const std::unordered_map<std::uint64_t, float> fades{{key_of(rock), 0.75f}};
    dauntless::host::mirror_far_fades(world, fades, {key_of(rock)}, true);
    EXPECT_EQ(world.get(rock)->far_fade, 0.75f);
}

TEST(RenderMirror, FarFadesNeverUndoMainsZeroing) {
    scenegraph::World world;
    const auto kept = world.create_instance(0);
    const auto unflagged = world.create_instance(0);
    const std::unordered_map<std::uint64_t, float> fades{
        {key_of(kept), 1.0f}, {key_of(unflagged), 1.0f}};

    // far_set_rocks dropped `unflagged` after the draw built its fade.
    dauntless::host::mirror_far_fades(world, fades, {key_of(kept)}, true);
    EXPECT_EQ(world.get(kept)->far_fade, 1.0f);
    EXPECT_EQ(world.get(unflagged)->far_fade, 0.0f) << "an unflagged rock's zero was undone";

    // far_set_enabled(false) zeroed every flagged rock after the draw.
    world.get(kept)->far_fade = 0.0f;
    dauntless::host::mirror_far_fades(world, fades, {key_of(kept)}, false);
    EXPECT_EQ(world.get(kept)->far_fade, 0.0f) << "the tier is off: its zero was undone";
}

}  // namespace
