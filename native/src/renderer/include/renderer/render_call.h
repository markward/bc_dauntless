// render_call: a rare, small GL call made from main (spec 2026-12-03-render-
// thread-design §4): read_pixel, set_swap_interval. Frequent or large GL work
// goes through gpu_queue().push (async) or stored state the pass applies at
// its next draw, never through here.
//
// In inline mode (DAUNTLESS_RENDER_INLINE=1), or on the render thread (before
// any render thread is marked, every thread is), `f` runs directly. Otherwise
// it is pushed onto the GPU queue and the caller blocks until the render
// thread's next drain has run it; its result, or the exception it threw, comes
// back through a std::promise.
//
// It blocks: a binding calling it from Python must release the GIL around it
// (py::gil_scoped_release), or a render-thread job that needs the GIL would
// deadlock against the waiting main thread.
//
// Two requirements on the render thread for the blocking branch (both met by
// native/src/host/render_thread.cc):
//
// (a) Its idle wait for the next packet MUST also wake on a GPU-queue push and
//     drain (spec §6.4: "drains the queue while it waits"). A render_call made
//     while main is between publishes is a job no packet will bring: if the
//     render thread only wakes for packets, it waits for a packet the blocked
//     main thread never sends, and both hang.
// (b) When it exits (shutdown), it MUST call mark_render_thread_stopped()
//     (thread_role.h) and then drain the queue one last time, so a job pushed
//     just before the mark still completes. After the mark, a render_call
//     from any other thread throws std::runtime_error at once instead of
//     blocking on a queue nobody will drain. It then closes the queue, and a
//     push made after that final drain is refused (GpuQueue::push_if_open):
//     the call throws the same error. (Clearing the render mark
//     instead would be wrong: with no mark, every thread passes for the
//     render thread and `f` would run inline on main, with no GL context.)
#pragma once

#include <renderer/gpu_queue.h>
#include <renderer/render_clock.h>
#include <renderer/thread_role.h>

#include <exception>
#include <future>
#include <memory>
#include <stdexcept>
#include <type_traits>
#include <utility>

namespace renderer {

template <class F>
auto render_call(F&& f) -> decltype(f()) {
    using R = decltype(f());
    if (render_inline() || on_render_thread()) return f();
    if (render_thread_stopped())
        throw std::runtime_error("render_call: the render thread has stopped");

    auto promise = std::make_shared<std::promise<R>>();
    std::future<R> result = promise->get_future();
    // shared_ptr: std::function needs a copyable target and F may be move-only.
    auto fn = std::make_shared<std::decay_t<F>>(std::forward<F>(f));
    const bool queued = gpu_queue().push_if_open([promise, fn]() {
        try {
            if constexpr (std::is_void_v<R>) {
                (*fn)();
                promise->set_value();
            } else {
                promise->set_value((*fn)());
            }
        } catch (...) {
            promise->set_exception(std::current_exception());
        }
    });
    // Closed: the render thread has made its final drain (it closes the
    // queue after it, render_thread.cc), so nothing would run the job.
    if (!queued)
        throw std::runtime_error("render_call: the render thread has stopped");
    return result.get();
}

}  // namespace renderer
