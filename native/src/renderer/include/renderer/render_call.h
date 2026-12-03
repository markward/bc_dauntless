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
#pragma once

#include <renderer/gpu_queue.h>
#include <renderer/render_clock.h>
#include <renderer/thread_role.h>

#include <exception>
#include <future>
#include <memory>
#include <type_traits>
#include <utility>

namespace renderer {

template <class F>
auto render_call(F&& f) -> decltype(f()) {
    using R = decltype(f());
    if (render_inline() || on_render_thread()) return f();

    auto promise = std::make_shared<std::promise<R>>();
    std::future<R> result = promise->get_future();
    // shared_ptr: std::function needs a copyable target and F may be move-only.
    auto fn = std::make_shared<std::decay_t<F>>(std::forward<F>(f));
    gpu_queue().push([promise, fn]() {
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
    return result.get();
}

}  // namespace renderer
