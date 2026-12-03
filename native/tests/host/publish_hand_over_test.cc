// native/tests/host/publish_hand_over_test.cc
//
// The hand-over's retire guarantee (publish_core.h run_handed_over; render-
// thread plan Task 7, fix round 1). A packet handed to the render side is
// retired and its CEF paint buffer released on EVERY exit of its draw. If a
// throw skipped either, the GPU queue would hold every later free behind the
// unretired serial, and the held paint buffer would make a later CEF paint
// wait forever (cef_paint_buffers.h): inline that deadlocks main.
#include <gtest/gtest.h>

#include <functional>
#include <stdexcept>
#include <vector>

#include <renderer/gpu_queue.h>

#include "publish_core.h"

namespace {

renderer::FramePacket packet(std::uint64_t serial, int cef_buffer) {
    renderer::FramePacket p;
    p.serial = serial;
    p.cef.buffer = cef_buffer;
    return p;
}

}  // namespace

TEST(PublishHandOver, ADrawThatThrowsStillReleasesAndRetires) {
    renderer::GpuQueue queue;
    std::vector<int> released;
    const auto pkt = packet(7, 1);
    bool freed = false;
    EXPECT_THROW(
        dauntless::host::run_handed_over(
            pkt, queue, [&](int b) { released.push_back(b); },
            [&](const std::function<void()>&) {
                // A free handed over while packet 7 draws waits for it.
                queue.defer_free([&] { freed = true; });
                throw std::runtime_error("the draw failed");
            }),
        std::runtime_error);
    EXPECT_EQ(released, std::vector<int>{1}) << "the CEF buffer stays held";
    queue.drain();
    EXPECT_TRUE(freed) << "packet 7 never retired: its frees wait forever";
}

TEST(PublishHandOver, ANormalDrawReleasesOnceInItsOwnOrder) {
    renderer::GpuQueue queue;
    std::vector<int> events;
    const auto pkt = packet(3, 0);
    dauntless::host::run_handed_over(
        pkt, queue, [&](int b) { events.push_back(100 + b); },
        [&](const std::function<void()>& release) {
            events.push_back(1);   // upload
            release();
            events.push_back(2);   // present
        });
    EXPECT_EQ(events, (std::vector<int>{1, 100, 2})) << "released once, after the upload";
    bool freed = false;
    queue.defer_free([&] { freed = true; });
    queue.drain();
    EXPECT_TRUE(freed);
}
