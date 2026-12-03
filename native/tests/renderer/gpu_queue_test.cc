// renderer::GpuQueue (renderer/gpu_queue.h, spec 2026-12-03-render-thread-
// design §6.4): main pushes GL jobs and hands over frees; the render side
// runs jobs FIFO in drain(), and a free only after every packet published
// before it has retired.
#include <gtest/gtest.h>

#include <renderer/gpu_queue.h>

#include <vector>

TEST(GpuQueue, FreeWaitsForRetire) {
    renderer::GpuQueue q;
    int ran = 0;
    q.note_published(1);
    q.defer_free([&] { ++ran; });
    q.drain();
    EXPECT_EQ(ran, 0) << "packet 1 may still name the object";
    q.note_retired(1);
    q.drain();
    EXPECT_EQ(ran, 1);
    q.drain();
    EXPECT_EQ(ran, 1) << "a free runs once";
}

TEST(GpuQueue, FreeBeforeAnyPacketRunsAtNextDrain) {
    renderer::GpuQueue q;
    int ran = 0;
    q.defer_free([&] { ++ran; });
    EXPECT_EQ(ran, 0) << "never inline";
    q.drain();
    EXPECT_EQ(ran, 1);
}

TEST(GpuQueue, FreeWaitsForTheLatestPublishedPacketNotAnEarlierOne) {
    renderer::GpuQueue q;
    int ran = 0;
    q.note_published(1);
    q.note_published(2);
    q.defer_free([&] { ++ran; });
    q.note_retired(1);
    q.drain();
    EXPECT_EQ(ran, 0);
    q.note_retired(2);
    q.drain();
    EXPECT_EQ(ran, 1);
}

TEST(GpuQueue, JobsRunInOrder) {
    renderer::GpuQueue q;
    std::vector<int> order;
    for (int i = 0; i < 5; ++i) q.push([&order, i] { order.push_back(i); });
    EXPECT_TRUE(order.empty()) << "push never runs the job";
    EXPECT_EQ(q.pending_jobs(), 5u);
    EXPECT_EQ(q.drain(), 5u);
    EXPECT_EQ(order, (std::vector<int>{0, 1, 2, 3, 4}));
    EXPECT_EQ(q.pending_jobs(), 0u);
}

TEST(GpuQueue, JobsRunBeforeTheSameDrainsFrees) {
    renderer::GpuQueue q;
    std::vector<char> order;
    q.defer_free([&] { order.push_back('f'); });
    q.push([&] { order.push_back('j'); });
    q.drain();
    EXPECT_EQ(order, (std::vector<char>{'j', 'f'}));
}

TEST(GpuQueue, AThrowingJobDoesNotStopTheRest) {
    renderer::GpuQueue q;
    int ran = 0;
    q.push([] { throw std::runtime_error("upload failed"); });
    q.push([&] { ++ran; });
    EXPECT_NO_THROW(q.drain());
    EXPECT_EQ(ran, 1);
}

TEST(GpuQueue, ShutdownDrainIgnoresSerials) {
    renderer::GpuQueue q;
    int jobs = 0, frees = 0;
    q.note_published(7);
    q.defer_free([&] { ++frees; });
    q.push([&] { ++jobs; });
    q.drain_all_for_shutdown();
    EXPECT_EQ(jobs, 1);
    EXPECT_EQ(frees, 1);
    EXPECT_EQ(q.pending_frees(), 0u);
}

// Fix round 1 (review Important 1): main may push an upload job J and then
// the free F of the same object while the render thread is between drain()'s
// job phase and its free phase. F must never run before J: run first, it
// deletes names J has not created yet, and J's object then leaks. The seam
// pushes J + F at exactly that moment, standing in for the other thread.
TEST(GpuQueue, AFreePushedBetweenThePhasesNeverRunsBeforeItsJob) {
    renderer::GpuQueue q;
    std::vector<char> order;
    bool pushed = false;
    q.set_between_phases_hook_for_test([&] {
        if (pushed) return;
        pushed = true;
        q.push([&] { order.push_back('j'); });
        q.defer_free([&] { order.push_back('f'); });
    });
    q.drain();
    q.drain();
    EXPECT_EQ(order, (std::vector<char>{'j', 'f'}))
        << "the free ran before the upload job it frees";
}
