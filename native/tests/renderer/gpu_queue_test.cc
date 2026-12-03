// renderer::GpuQueue (renderer/gpu_queue.h, spec 2026-12-03-render-thread-
// design §6.4): main pushes GL jobs and hands over frees; the render side
// runs jobs FIFO in drain(), and a free only after every packet published
// before it has retired.
#include <gtest/gtest.h>

#include <renderer/gpu_queue.h>

#include <chrono>
#include <thread>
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

// Render-thread Task 9: main notes a packet published when it builds it, and
// the render side notes it again when it starts drawing it, by then behind
// the packet main is building. The published serial never moves back, or a
// free handed over for the newer packet would run while it still draws.
TEST(GpuQueue, NotePublishedNeverMovesBack) {
    renderer::GpuQueue q;
    int ran = 0;
    q.note_published(2);
    q.note_published(1);
    q.defer_free([&] { ++ran; });
    q.note_retired(1);
    q.drain();
    EXPECT_EQ(ran, 0) << "packet 2 may still name the object";
    q.note_retired(2);
    q.drain();
    EXPECT_EQ(ran, 1);
}

// The render thread's idle wait (spec 6.4: it drains the queue while it
// waits for a packet) wakes on a push, so a blocking render_call made between
// packets runs at once instead of waiting for a packet that never comes.
TEST(GpuQueue, APushWakesAWaiter) {
    renderer::GpuQueue q;
    const auto t0 = std::chrono::steady_clock::now();
    std::thread pusher([&] {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        q.push([] {});
    });
    const bool woke = q.wait_for_work(std::chrono::seconds(5));
    const auto waited = std::chrono::steady_clock::now() - t0;
    pusher.join();
    EXPECT_TRUE(woke);
    EXPECT_LT(waited, std::chrono::seconds(2)) << "the push must wake the wait";
    EXPECT_EQ(q.pending_jobs(), 1u);
}

// kick(): the render thread's other wake sources (a packet, a stop, a
// profiler request) wake the same wait; one kick wakes one wait.
TEST(GpuQueue, AKickWakesOneWait) {
    renderer::GpuQueue q;
    q.kick();
    EXPECT_TRUE(q.wait_for_work(std::chrono::seconds(5))) << "a kick before the wait counts";
    EXPECT_FALSE(q.wait_for_work(std::chrono::milliseconds(10)))
        << "the kick was consumed: nothing left to wake for";
}

// Carried item 1: once the render thread has made its final drain it closes
// the queue, and a render_call's push is refused (it throws) instead of
// queueing a job nobody will run.
TEST(GpuQueue, AClosedQueueRefusesPushIfOpen) {
    renderer::GpuQueue q;
    q.close();
    EXPECT_FALSE(q.push_if_open([] {}));
    EXPECT_EQ(q.pending_jobs(), 0u);
    q.push([] {});
    EXPECT_EQ(q.pending_jobs(), 1u) << "an upload push is still kept (shutdown drains it)";
    q.reopen();
    EXPECT_TRUE(q.push_if_open([] {}));
    EXPECT_EQ(q.pending_jobs(), 2u);
}

// Render-thread Task 10 (carried item 9): the render thread times its idle
// drain apart from its wait for a packet only when the drain has something
// to run: a job, or a free whose packets have all retired.
TEST(GpuQueue, HasDueWorkSeesJobsAndDueFreesOnly) {
    renderer::GpuQueue q;
    EXPECT_FALSE(q.has_due_work());
    q.push([] {});
    EXPECT_TRUE(q.has_due_work());
    q.drain();
    EXPECT_FALSE(q.has_due_work());
    q.note_published(1);
    q.defer_free([] {});
    EXPECT_FALSE(q.has_due_work()) << "packet 1 may still name the object";
    q.note_retired(1);
    EXPECT_TRUE(q.has_due_work());
    q.drain();
    EXPECT_FALSE(q.has_due_work());
}
