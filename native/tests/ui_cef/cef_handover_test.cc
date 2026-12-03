// native/tests/ui_cef/cef_handover_test.cc
//
// The CEF overlay bitmap's two-buffer handover (cef_paint_buffers.h; render-
// thread spec 6.7, plan Task 7 Review Focus 4). Main takes the newest painted
// buffer into a frame packet; the render side uploads from it while main's
// next CEF pump paints. A buffer handed to the render side is never written
// until the render side releases it, and every buffer handed over holds every
// paint so far.
#include "cef_paint_buffers.h"

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <thread>
#include <vector>

using dauntless::ui_cef::PaintBuffers;
using dauntless::ui_cef::PixelRect;
using dauntless::ui_cef::TakenPaint;

namespace {

// A BGRA buffer whose every byte depends on (seed, index), so two seeds
// differ at every byte and a misplaced copy cannot pass by accident.
std::vector<std::uint8_t> pattern(int w, int h, int seed) {
    std::vector<std::uint8_t> v(static_cast<size_t>(w) * h * 4);
    for (size_t i = 0; i < v.size(); ++i)
        v[i] = static_cast<std::uint8_t>((i * 7 + seed * 31 + 1) & 0xFF);
    return v;
}

// `base` with the pixels inside `r` taken from `src` (same size).
std::vector<std::uint8_t> overlay(std::vector<std::uint8_t> base,
                                  const std::vector<std::uint8_t>& src, int w,
                                  PixelRect r) {
    for (int y = r.y; y < r.y + r.h; ++y)
        for (int x = r.x; x < r.x + r.w; ++x)
            for (int c = 0; c < 4; ++c) {
                const size_t i = (static_cast<size_t>(y) * w + x) * 4 + c;
                base[i] = src[i];
            }
    return base;
}

std::vector<std::uint8_t> bytes_of(const TakenPaint& t) {
    return {t.pixels, t.pixels + static_cast<size_t>(t.w) * t.h * 4};
}

constexpr int W = 8, H = 4;

}  // namespace

TEST(CefHandover, UploadingBufferNeverWritten) {
    PaintBuffers pb;
    const auto p0 = pattern(W, H, 1);
    pb.paint(p0.data(), W, H, {});                 // first paint: whole
    const TakenPaint a = pb.take();
    ASSERT_NE(a.pixels, nullptr);
    ASSERT_EQ(bytes_of(a), p0);

    const auto p1 = pattern(W, H, 2);
    const auto p2 = pattern(W, H, 3);
    const PixelRect r1{0, 0, 2, 2}, r2{4, 1, 3, 2};
    pb.paint(p1.data(), W, H, {r1});
    pb.paint(p2.data(), W, H, {r2});
    const TakenPaint b = pb.take();

    // A is still being uploaded: neither paint touched it.
    EXPECT_EQ(bytes_of(a), p0) << "a paint wrote the buffer the render side holds";
    EXPECT_NE(b.buffer, a.buffer);
    // B holds both paints over A's picture, and says which rects changed.
    EXPECT_EQ(bytes_of(b), overlay(overlay(p0, p1, W, r1), p2, W, r2));
    EXPECT_FALSE(b.dirty.full());
    EXPECT_EQ(b.dirty.rects().size(), 2u);
    EXPECT_GT(b.generation, a.generation);

    // Released, A's buffer is the next one written: caught up to B, then the
    // new paint. B's is untouched while it is held.
    const auto b_bytes = bytes_of(b);
    pb.release(a.buffer);
    const auto p3 = pattern(W, H, 4);
    const PixelRect r3{1, 2, 2, 2};
    pb.paint(p3.data(), W, H, {r3});
    EXPECT_EQ(bytes_of(b), b_bytes);
    EXPECT_EQ(bytes_of(a), overlay(b_bytes, p3, W, r3));
    pb.release(b.buffer);
    const TakenPaint c = pb.take();
    EXPECT_EQ(c.buffer, a.buffer);
    EXPECT_EQ(bytes_of(c), overlay(b_bytes, p3, W, r3));
}

TEST(CefHandover, APaintWaitsForTheBufferItWouldWrite) {
    // Under the one-frame pacing a paint never lands while both buffers are
    // held. If it ever did, it waits for the release rather than writing a
    // buffer the render side is reading.
    PaintBuffers pb;
    const auto p0 = pattern(W, H, 1);
    pb.paint(p0.data(), W, H, {});
    const TakenPaint a = pb.take();
    const auto p1 = pattern(W, H, 2);
    pb.paint(p1.data(), W, H, {PixelRect{0, 0, 2, 2}});
    const TakenPaint b = pb.take();
    ASSERT_NE(a.buffer, b.buffer);

    const auto p2 = pattern(W, H, 3);
    std::atomic<bool> done{false};
    std::thread painter([&] {
        pb.paint(p2.data(), W, H, {PixelRect{5, 0, 2, 2}});
        done = true;
    });
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    EXPECT_FALSE(done.load()) << "the paint did not wait for the held buffer";
    EXPECT_EQ(bytes_of(a), p0);
    pb.release(a.buffer);
    painter.join();
    EXPECT_TRUE(done.load());
    pb.release(b.buffer);
}

TEST(CefHandover, NothingPaintedSinceTheLastTakeHandsTheNewestAgain) {
    PaintBuffers pb;
    EXPECT_EQ(pb.take().pixels, nullptr) << "no bitmap yet: nothing to hand";
    const auto p0 = pattern(W, H, 1);
    pb.paint(p0.data(), W, H, {});
    const TakenPaint a = pb.take();
    pb.release(a.buffer);
    const TakenPaint again = pb.take();
    EXPECT_EQ(again.buffer, a.buffer);
    EXPECT_EQ(again.generation, a.generation);
    EXPECT_TRUE(again.dirty.empty());
    EXPECT_EQ(bytes_of(again), p0);
    pb.release(again.buffer);
}

TEST(CefHandover, ASizeChangeReachesTheOtherBufferWhole) {
    PaintBuffers pb;
    pb.paint(pattern(W, H, 1).data(), W, H, {});
    const TakenPaint a = pb.take();
    pb.release(a.buffer);
    const auto big = pattern(6, 6, 5);
    pb.paint(big.data(), 6, 6, {});                // size change: whole
    const TakenPaint b = pb.take();
    EXPECT_TRUE(b.dirty.full());
    pb.release(b.buffer);
    const auto p = pattern(6, 6, 6);
    const PixelRect r{2, 2, 2, 3};
    pb.paint(p.data(), 6, 6, {r});                 // into A's old 8x4 buffer
    const TakenPaint c = pb.take();
    EXPECT_EQ(c.buffer, a.buffer);
    ASSERT_EQ(c.w, 6);
    ASSERT_EQ(c.h, 6);
    EXPECT_EQ(bytes_of(c), overlay(big, p, 6, r));
    pb.release(c.buffer);
}
