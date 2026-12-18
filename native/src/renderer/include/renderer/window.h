// native/src/renderer/include/renderer/window.h
#pragma once

#include <string>
#include <unordered_set>
#include <vector>

#include "renderer/key_gate.h"
#include "renderer/text_input.h"

struct GLFWwindow;
struct GLFWcursor;

namespace renderer {

class Window {
public:
    /// Construct a windowed GL 3.3 core context. `visible=false` creates a
    /// hidden window for offscreen tests. Throws std::runtime_error on
    /// GLFW or context-creation failure.
    Window(int width, int height, const std::string& title, bool visible = true);
    ~Window();

    Window(const Window&) = delete;
    Window& operator=(const Window&) = delete;
    Window(Window&&) noexcept;
    Window& operator=(Window&&) noexcept;

    bool should_close() const noexcept;
    void swap_buffers() noexcept;
    void poll_events() noexcept;

    /// Current framebuffer size in pixels (may differ from window size on
    /// HiDPI displays).
    void framebuffer_size(int* w, int* h) const noexcept;

    /// Current logical window size in screen coordinates. On HiDPI
    /// displays the framebuffer size is window_size × DPR — divide to
    /// recover the device-pixel ratio.
    void window_size(int* w, int* h) const noexcept;

    /// The desktop's UI scale for the monitor the window is on
    /// (glfwGetWindowContentScale): 1.5 at Windows' 150%, Xft.dpi / 96 on
    /// Linux X11, 2 on a Retina Mac. 1 x 1 with no window. GLFW requires the
    /// main thread: the render thread never calls it.
    void content_scale(float* x, float* y) const noexcept;

    /// State of a GLFW keyboard key AS THE GAME SEES IT: the raw GLFW level
    /// filtered through the KeyGate (all keys up while a CEF text field holds
    /// the keyboard; a key held across release stays up until released).
    /// The ONLY raw key read in native/src -- tests/tools/test_raw_key_reads.py.
    /// Not const: the gate's release mask updates as it observes releases.
    bool key_state(int glfw_key) noexcept;

    /// Hand the keyboard to (on) or take it back from (off) a CEF text field.
    /// Off masks every polled key still physically down (KeyGate::release).
    void set_key_capture(bool on);
    bool key_capture_active() const noexcept { return key_gate_.captured(); }

    /// Put the window full-screen on the monitor it currently sits on, or
    /// restore it to the position and size it had before.
    ///
    /// Full screen here means the monitor's CURRENT video mode -- no
    /// resolution change. That keeps alt-tab fast and leaves the desktop
    /// layout alone, at the cost of not being able to render below native
    /// resolution for speed, which nothing asks for yet.
    ///
    /// Idempotent: setting the state it is already in does nothing, so a
    /// settings pass that re-applies every value cannot flicker the window.
    ///
    /// Main thread. It does not re-apply the swap interval (that needs the
    /// context): the caller queues it for the render side.
    void set_fullscreen(bool on);
    bool is_fullscreen() const noexcept;

    /// Cached state of a GLFW mouse button (GLFW_MOUSE_BUTTON_*). Returns
    /// true while the button is held. State is updated by poll_events().
    bool mouse_button_state(int glfw_button) const noexcept;

    /// Return the accumulated mouse-wheel Y delta since the last call and
    /// reset the accumulator. Positive = scroll up. Updated from the GLFW
    /// scroll callback during poll_events().
    double consume_scroll_y() noexcept;

    /// Add `dy` to the internal scroll accumulator. Kept as a separate
    /// entry point so an overlay layer that consumed a scroll event can
    /// re-emit the unconsumed portion without bypassing the accumulator.
    void add_scroll_y(double dy) noexcept;

    /// Write the most recently observed cursor position (in screen pixels)
    /// to *out_x, *out_y.  Updated by GLFW's cursor-position callback.
    /// Before the first cursor event, returns the initial cursor pos
    /// queried from GLFW.
    void cursor_pos(double* out_x, double* out_y) const noexcept;

    /// Return the accumulated mouse cursor delta since the last call (in
    /// pixels) and reset the accumulator. Updated from the GLFW cursor
    /// callback during poll_events(). Deltas accumulate even when the
    /// cursor is unlocked; consumers gate use by other means.
    void consume_mouse_delta(double* dx, double* dy) noexcept;

    /// Lock or release the cursor. Locked = hidden + warped to centre
    /// each frame so motion produces unbounded raw deltas. Unlocked =
    /// normal cursor visible inside the window.
    void set_cursor_locked(bool locked) noexcept;

    /// OS pointer shape while the cursor is unlocked: 0 = the platform arrow,
    /// 1 = GLFW's standard crosshair (Manual Aim / mouse pick fire). The
    /// crosshair cursor object is created on first use and owned here; a
    /// locked (hidden) cursor is unaffected until it is released.
    void set_cursor_shape(int shape) noexcept;

    /// Public entry point for GLFW cursor-pos events. Subsystems that
    /// register their own GLFW cursor-pos callback MUST also call this
    /// so the Window's mouse-delta accumulator stays current. Without
    /// this forward, a downstream subscriber overwriting the callback
    /// silently breaks mouse-look.
    void on_cursor_pos(double x, double y) noexcept;

    GLFWwindow* native_handle() noexcept { return handle_; }

    /// macOS: the window's CGLContextObj (as void*, so this header stays
    /// free of Apple types), for renderer::GlContextLock; null elsewhere.
    /// Taken at construction, while the context is current on this thread.
    void* cgl_context() const noexcept { return cgl_context_; }

    /// Set the buffer-swap interval: 1 = vsync (default for a visible window),
    /// 0 = uncapped. Profiling a vsync-capped frame measures the monitor, not
    /// the renderer, so a capture run needs to turn it off.
    /// Render thread only (the context's thread); main queues a request.
    void set_swap_interval(int interval) noexcept;

    /// The interval last set on this context. The frame profiler reports it
    /// rather than assuming vsync: a hidden window already defaults to 0, so a
    /// report that hard-coded "present is the vsync wait" was telling every
    /// headless capture the opposite of the truth.
    int swap_interval() const noexcept { return swap_interval_; }

    /// Typed characters and every key press/repeat/release since the last
    /// call (oldest first), for forwarding to a CEF text field via
    /// renderer::TextEventTranslator. Filled by GLFW callbacks during
    /// poll_events(); bounded (see TextEventQueue).
    std::vector<TextEvent> drain_text_events();

private:
    GLFWwindow* handle_ = nullptr;
    GLFWcursor* crosshair_cursor_ = nullptr;
    void*       cgl_context_ = nullptr;   // CGLContextObj on macOS
    int         swap_interval_ = 1;
    double      scroll_y_accum_ = 0.0;
    double      mouse_dx_accum_ = 0.0;
    double      mouse_dy_accum_ = 0.0;
    double      last_cursor_x_  = 0.0;
    double      last_cursor_y_  = 0.0;
    bool        cursor_seeded_  = false;  // false until first cursor-pos event
    TextEventQueue text_events_;
    KeyGate key_gate_;
    std::unordered_set<int> polled_keys_;   // every key key_state was asked about
    // The windowed rectangle to restore when leaving full screen. GLFW does
    // not remember it: glfwSetWindowMonitor(nullptr, ...) demands an explicit
    // position and size, and without these the window would come back at
    // whatever the caller guessed.
    int windowed_x_ = 0, windowed_y_ = 0;
    int windowed_w_ = 0, windowed_h_ = 0;
};

}  // namespace renderer
