// The main -> render GPU resource queue (spec 2026-12-03-render-thread-design
// §6.4). Main pushes GL work it may not do itself (texture and mesh uploads)
// and hands over GL frees; the render thread runs both in drain().
//
// Frees are retired by packet serial: a free handed over while the latest
// published packet is S runs at the first drain() after note_retired(S), so a
// GL object is never deleted while a packet that may name it is still being
// drawn. Before any packet exists (S = 0) a free runs at the next drain().
//
// Thread-safe: push / defer_free / kick from any thread; note_published on
// main (at build_packet) and again, harmlessly, on the render side when it
// starts the packet; note_retired, drain, wait_for_work, close and
// drain_all_for_shutdown on the render thread (the thread with the GL context
// current).
//
// The render thread's idle wait between packets is wait_for_work (render-
// thread Task 9, render_thread.cc): a push wakes it, so a job no packet will
// bring (a blocking render_call) still runs at once; kick() wakes it for the
// render thread's other events (a packet, a stop, a profiler request).
#pragma once

#include <chrono>
#include <cstddef>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>

namespace renderer {

class GpuQueue {
public:
    /// Any thread. Jobs run FIFO in drain(), before that drain's frees.
    void push(std::function<void()> job);
    /// Any thread. Runs once every packet published so far has retired.
    void defer_free(std::function<void()> free_fn);
    /// Like push, unless the queue is closed (the render thread has made its
    /// final drain): then the job is dropped and false returned. render_call
    /// uses it, so a call that would block on a queue nobody drains throws.
    bool push_if_open(std::function<void()> job);
    /// Render: the final drain is done; push_if_open refuses from now on.
    /// push still queues (an upload or free, which shutdown's
    /// drain_all_for_shutdown runs). reopen() undoes it (a new render thread).
    void close();
    void reopen();
    /// Any thread: wake one wait_for_work (now, or the next one to start).
    void kick();
    /// Render: return true at once if a job is queued or a kick is pending
    /// (the kick is consumed), else wait up to `timeout` for either. False on
    /// a timeout with neither.
    bool wait_for_work(std::chrono::nanoseconds timeout);
    /// Main: packet `serial` handed over to the render side. Only ever moves
    /// forward: main notes a packet when it builds it, the render side again
    /// when it starts drawing it, by when main may have noted a newer one.
    void note_published(std::uint64_t serial);
    /// Render: packet `serial` finished drawing.
    void note_retired(std::uint64_t serial);
    /// Render: run every queued job (jobs a job pushes included), then every
    /// eligible free. A job or free that throws is logged and dropped; the
    /// rest still run. Returns how many jobs + frees ran.
    std::size_t drain();
    /// Render: run everything, frees included, ignoring serials. Called with
    /// the context still current, just before it is destroyed.
    void drain_all_for_shutdown();

    /// True when drain() would run something now: a queued job, or a free
    /// whose packets have all retired.
    bool has_due_work() const;
    /// Queued jobs / frees not yet run (diagnostics and tests).
    std::size_t pending_jobs() const;
    std::size_t pending_frees() const;

    /// Test seam: called by drain() once it has seen no job left and taken
    /// the frees it will run, outside the lock. A test pushes from it to
    /// stand in, deterministically, for another thread pushing at that
    /// moment. Empty (the default) in the engine.
    void set_between_phases_hook_for_test(std::function<void()> hook);

private:
    struct Free {
        std::uint64_t serial;
        std::function<void()> fn;
    };
    mutable std::mutex mutex_;
    std::condition_variable work_;
    bool kicked_ = false;
    bool closed_ = false;
    std::deque<std::function<void()>> jobs_;
    std::deque<Free> frees_;
    std::uint64_t published_ = 0;
    std::uint64_t retired_ = 0;
    std::function<void()> between_phases_hook_;
};

/// The process-wide queue the host drains in frame().
GpuQueue& gpu_queue();

}  // namespace renderer
