// The main -> render GPU resource queue (spec 2026-12-03-render-thread-design
// §6.4). Main pushes GL work it may not do itself (texture and mesh uploads)
// and hands over GL frees; the render thread runs both in drain().
//
// Frees are retired by packet serial: a free handed over while the latest
// published packet is S runs at the first drain() after note_retired(S), so a
// GL object is never deleted while a packet that may name it is still being
// drawn. Before any packet exists (S = 0) a free runs at the next drain().
//
// Thread-safe: push / defer_free from any thread; note_published on main;
// note_retired, drain and drain_all_for_shutdown on the render thread (the
// thread with the GL context current).
#pragma once

#include <cstddef>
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
    /// Main: packet `serial` handed over to the render side.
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
    std::deque<std::function<void()>> jobs_;
    std::deque<Free> frees_;
    std::uint64_t published_ = 0;
    std::uint64_t retired_ = 0;
    std::function<void()> between_phases_hook_;
};

/// The process-wide queue the host drains in frame().
GpuQueue& gpu_queue();

}  // namespace renderer
