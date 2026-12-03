// native/tests/renderer/hull_fill_cache_test.cc
//
// HullFillCache::prefetch runs on main (the prefetch_hull_fill binding) while
// the draw's get_for_source runs on the render thread (render-thread spec
// 6.1; Task 6 fix round 1). prefetch must not read the render-owned entry
// table, and the one worker thread must be started exactly once however many
// threads prefetch at the same moment: a second std::thread assigned over a
// joinable one is std::terminate.
#include <gtest/gtest.h>

#include <renderer/hull_fill_cache.h>

#include <atomic>
#include <chrono>
#include <string>
#include <thread>
#include <vector>

namespace {

TEST(HullFillCache, ConcurrentPrefetchesStartOneWorker) {
    // No GL needed: these sources do not exist, so the worker decodes each
    // to "no fill" and nothing is ever uploaded.
    constexpr int kRounds = 200;
    constexpr int kThreads = 8;
    for (int round = 0; round < kRounds; ++round) {
        renderer::HullFillCache cache;
        std::atomic<int> ready{0};
        std::vector<std::thread> threads;
        for (int t = 0; t < kThreads; ++t) {
            threads.emplace_back([&cache, &ready, round, t] {
                ready.fetch_add(1);
                while (ready.load() < kThreads) {}   // start together
                cache.prefetch("/nonexistent/hull_fill_cache_test/" + std::to_string(round) +
                               "_" + std::to_string(t) + ".nif");
            });
        }
        for (auto& th : threads) th.join();
    }
    SUCCEED();
}

TEST(HullFillCache, PrefetchRacingTheDrawsLookupsDecodesEverySource) {
    // The render side's get_for_source (no fill: no GL) against main's
    // prefetches of other sources: every source still decodes, once.
    renderer::HullFillCache cache;
    constexpr int kSources = 64;
    std::atomic<bool> go{false};
    std::thread main_side([&] {
        while (!go.load()) {}
        for (int i = 0; i < kSources; ++i)
            cache.prefetch("/nonexistent/hull_fill_cache_test/main_" + std::to_string(i) + ".nif");
    });
    go.store(true);
    for (int i = 0; i < kSources; ++i)
        (void)cache.get_for_source("/nonexistent/hull_fill_cache_test/draw_" +
                                   std::to_string(i) + ".nif");
    main_side.join();
    // Every main-side source reaches decoded_ (the draw side's too, which
    // get_for_source then takes). Bounded wait for the worker.
    for (int i = 0; i < 1000 && cache.decoded_pending() < static_cast<std::size_t>(kSources); ++i)
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    EXPECT_GE(cache.decoded_pending(), static_cast<std::size_t>(kSources));
}

}  // namespace
