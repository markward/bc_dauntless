// native/src/renderer/window.cc
#include "renderer/window.h"

#include <glad/glad.h>
#include <GLFW/glfw3.h>

#include "renderer/thread_role.h"

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>

#ifdef __APPLE__
#include <OpenGL/OpenGL.h>   // CGLGetCurrentContext, CGLEnable / kCGLCEMPEngine
#endif

namespace renderer {

namespace {

std::atomic<int> g_glfw_users{0};

void ensure_glfw() {
    if (g_glfw_users.fetch_add(1) == 0) {
        // macOS: GLFW defaults GLFW_COCOA_CHDIR_RESOURCES to TRUE, so glfwInit()
        // chdir's the process into the app bundle's Resources directory. We embed
        // GLFW in a CPython process whose cwd is the project root, and all asset
        // paths resolve relative to it (renderer::resolve_asset_path prepends
        // the configured game root, default "game"). Letting GLFW hijack the
        // cwd breaks every subsequent relative asset load — and leaks across
        // pytest tests in one process. Opt out.
        glfwInitHint(GLFW_COCOA_CHDIR_RESOURCES, GLFW_FALSE);
        if (!glfwInit()) {
            g_glfw_users.fetch_sub(1);
            throw std::runtime_error("renderer::Window: glfwInit failed");
        }
    }
}

void release_glfw() {
    // glfwTerminate() intentionally omitted: re-initialising GLFW on macOS
    // deadlocks in [NSApp run] because applicationDidFinishLaunching: only
    // fires once per process, so the second glfwInit has no event to stop
    // its run-loop on (see third_party/glfw/src/cocoa_init.m:634). The OS
    // reclaims GLFW state at process exit.
    g_glfw_users.fetch_sub(1);
}

}  // namespace

Window::Window(int width, int height, const std::string& title, bool visible) {
    ensure_glfw();

    glfwWindowHint(GLFW_CONTEXT_VERSION_MAJOR, 4);
    glfwWindowHint(GLFW_CONTEXT_VERSION_MINOR, 1);
    glfwWindowHint(GLFW_OPENGL_PROFILE, GLFW_OPENGL_CORE_PROFILE);
    glfwWindowHint(GLFW_OPENGL_FORWARD_COMPAT, GL_TRUE);
    glfwWindowHint(GLFW_VISIBLE, visible ? GLFW_TRUE : GLFW_FALSE);

    handle_ = glfwCreateWindow(width, height, title.c_str(), nullptr, nullptr);
    if (!handle_) {
        release_glfw();
        throw std::runtime_error("renderer::Window: glfwCreateWindow failed");
    }

    glfwMakeContextCurrent(handle_);

#ifdef __APPLE__
    // The CGL lock's context (renderer/gl_context_lock.h).
    cgl_context_ = CGLGetCurrentContext();
    // Apple's multithreaded GL engine moves driver work (the per-draw
    // validation behind space.opaque, and the swap) onto a driver thread:
    // ≈ 1 ms of main-thread render at 64 ships (perf register SIG-194).
    // ON by default since 2026-11-05 at Mark's call, after his live check of
    // the phase 5a build; DAUNTLESS_GL_MP_ENGINE=0 turns it off.
    const char* mp = std::getenv("DAUNTLESS_GL_MP_ENGINE");
    if (!(mp != nullptr && std::strcmp(mp, "0") == 0)) {
        const CGLError err = CGLEnable(static_cast<CGLContextObj>(cgl_context_), kCGLCEMPEngine);
        if (err == kCGLNoError)
            std::fprintf(stderr, "[gl] multithreaded engine: on\n");
        else
            std::fprintf(stderr, "[gl] multithreaded engine: failed (%d)\n",
                         static_cast<int>(err));
    }
#endif

    // The user pointer lets per-window callbacks (cursor, etc.) dispatch
    // back to this Window instance.
    glfwSetWindowUserPointer(handle_, this);

    glfwSetCursorPosCallback(handle_, [](GLFWwindow* w, double x, double y) {
        if (auto* self = static_cast<Window*>(glfwGetWindowUserPointer(w))) {
            self->on_cursor_pos(x, y);
        }
    });

    glfwSetScrollCallback(handle_, [](GLFWwindow* w, double /*xoffset*/, double yoffset) {
        if (auto* self = static_cast<Window*>(glfwGetWindowUserPointer(w))) {
            self->add_scroll_y(yoffset);
        }
    });

    glfwSetCharCallback(handle_, [](GLFWwindow* w, unsigned int codepoint) {
        if (auto* self = static_cast<Window*>(glfwGetWindowUserPointer(w))) {
            self->text_events_.push({kTextEventChar, static_cast<int>(codepoint), 0, GLFW_PRESS, 0});
        }
    });

    glfwSetKeyCallback(handle_, [](GLFWwindow* w, int key, int scancode, int action, int mods) {
        auto* self = static_cast<Window*>(glfwGetWindowUserPointer(w));
        if (!self) return;
        // Clipboard/undo chords first: resolve the LAYOUT's letter (an AZERTY
        // Cmd+A is GLFW_KEY_Q) and queue a CefFrame command. edit_command_for
        // only ever returns non-None when the primary modifier (Cmd on
        // macOS, Ctrl elsewhere) is held, so the glfwGetKeyName lookup is
        // only worth doing then -- no behaviour change, just skips the
        // lookup on every other key press.
        if (action != GLFW_RELEASE && (mods & (GLFW_MOD_SUPER | GLFW_MOD_CONTROL))) {
            const char* name = glfwGetKeyName(key, scancode);
            if (name && name[0] && !name[1]) {
                const EditCommand cmd = edit_command_for(name[0], mods);
                if (cmd != EditCommand::None) {
                    self->text_events_.push({kTextEventEdit, static_cast<int>(cmd), scancode, action, mods});
                    return;
                }
            }
        }
        // Every key press/repeat/release is queued now, not just the
        // editing-key subset: TextEventTranslator (renderer/text_input.h)
        // needs to see a held key's RELEASE to emit its KEYUP, and it needs
        // to see every PRESS to decide whether a following char event
        // pairs with it. The game never reads this queue for bindings --
        // only Window::key_state does, via glfwGetKey directly -- so
        // widening it has no effect on gameplay input.
        self->text_events_.push({kTextEventKey, key, scancode, action, mods});
    });

    if (!gladLoadGLLoader(reinterpret_cast<GLADloadproc>(glfwGetProcAddress))) {
        glfwDestroyWindow(handle_);
        handle_ = nullptr;
        release_glfw();
        throw std::runtime_error("renderer::Window: gladLoadGLLoader failed");
    }

    // Visible windows default to vsync; hidden (offscreen/test) ones run
    // uncapped. Recorded, not just applied -- the frame profiler reports the
    // real value so a reader is never told "present is the vsync wait" on a
    // capture that was never capped.
    set_swap_interval(visible ? 1 : 0);
}

void Window::set_swap_interval(int interval) noexcept {
    // glfwSwapInterval acts on the CURRENT context: the render thread's
    // (spec 6.8). Main asks for a change with a packet request.
    DAUNTLESS_ASSERT_RENDER();
    if (!handle_) return;
    glfwSwapInterval(interval);
    swap_interval_ = interval;
}

Window::~Window() {
    if (crosshair_cursor_) {
        glfwDestroyCursor(crosshair_cursor_);
        crosshair_cursor_ = nullptr;
    }
    if (handle_) {
        glfwDestroyWindow(handle_);
        handle_ = nullptr;
        release_glfw();
    }
}

Window::Window(Window&& other) noexcept
    : handle_(other.handle_),
      crosshair_cursor_(other.crosshair_cursor_),
      cgl_context_(other.cgl_context_),
      scroll_y_accum_(other.scroll_y_accum_),
      mouse_dx_accum_(other.mouse_dx_accum_),
      mouse_dy_accum_(other.mouse_dy_accum_),
      last_cursor_x_(other.last_cursor_x_),
      last_cursor_y_(other.last_cursor_y_),
      cursor_seeded_(other.cursor_seeded_),
      swap_interval_(other.swap_interval_),
      text_events_(std::move(other.text_events_)),
      key_gate_(std::move(other.key_gate_)),
      polled_keys_(std::move(other.polled_keys_)) {
    other.handle_ = nullptr;
    other.crosshair_cursor_ = nullptr;
    other.cgl_context_ = nullptr;
    other.scroll_y_accum_ = 0.0;
    other.mouse_dx_accum_ = 0.0;
    other.mouse_dy_accum_ = 0.0;
    other.cursor_seeded_  = false;
    if (handle_) glfwSetWindowUserPointer(handle_, this);
}

Window& Window::operator=(Window&& other) noexcept {
    if (this != &other) {
        if (crosshair_cursor_) {
            glfwDestroyCursor(crosshair_cursor_);
        }
        if (handle_) {
            glfwDestroyWindow(handle_);
            release_glfw();
        }
        handle_ = other.handle_;
        crosshair_cursor_ = other.crosshair_cursor_;
        other.crosshair_cursor_ = nullptr;
        cgl_context_ = other.cgl_context_;
        other.cgl_context_ = nullptr;
        scroll_y_accum_ = other.scroll_y_accum_;
        mouse_dx_accum_ = other.mouse_dx_accum_;
        mouse_dy_accum_ = other.mouse_dy_accum_;
        last_cursor_x_  = other.last_cursor_x_;
        last_cursor_y_  = other.last_cursor_y_;
        cursor_seeded_  = other.cursor_seeded_;
        swap_interval_  = other.swap_interval_;
        text_events_    = std::move(other.text_events_);
        key_gate_       = std::move(other.key_gate_);
        polled_keys_    = std::move(other.polled_keys_);
        other.handle_ = nullptr;
        other.scroll_y_accum_ = 0.0;
        other.mouse_dx_accum_ = 0.0;
        other.mouse_dy_accum_ = 0.0;
        other.cursor_seeded_  = false;
        if (handle_) glfwSetWindowUserPointer(handle_, this);
    }
    return *this;
}

bool Window::should_close() const noexcept {
    return handle_ ? glfwWindowShouldClose(handle_) != 0 : true;
}

void Window::swap_buffers() noexcept {
    if (handle_) glfwSwapBuffers(handle_);
}

void Window::poll_events() noexcept {
    glfwPollEvents();
}

void Window::framebuffer_size(int* w, int* h) const noexcept {
    if (handle_) glfwGetFramebufferSize(handle_, w, h);
    else { *w = 0; *h = 0; }
}

void Window::window_size(int* w, int* h) const noexcept {
    if (handle_) glfwGetWindowSize(handle_, w, h);
    else { *w = 0; *h = 0; }
}

void Window::content_scale(float* x, float* y) const noexcept {
    *x = 1.0f;
    *y = 1.0f;
    if (handle_) glfwGetWindowContentScale(handle_, x, y);
}

bool Window::key_state(int glfw_key) noexcept {
    if (!handle_) return false;
    polled_keys_.insert(glfw_key);
    return key_gate_.report(glfw_key, glfwGetKey(handle_, glfw_key) == GLFW_PRESS);
}

namespace {

// The monitor the window overlaps most, so a full-screen toggle stays on the
// screen the player put the window on. glfwGetPrimaryMonitor would always
// yank it to the main display, which is wrong the moment a second monitor
// exists -- and this project is developed across two.
GLFWmonitor* monitor_for(GLFWwindow* win) {
    int wx = 0, wy = 0, ww = 0, wh = 0;
    glfwGetWindowPos(win, &wx, &wy);
    glfwGetWindowSize(win, &ww, &wh);

    int count = 0;
    GLFWmonitor** monitors = glfwGetMonitors(&count);
    GLFWmonitor* best = nullptr;
    int best_area = -1;
    for (int i = 0; i < count; ++i) {
        int mx = 0, my = 0;
        glfwGetMonitorPos(monitors[i], &mx, &my);
        const GLFWvidmode* mode = glfwGetVideoMode(monitors[i]);
        if (mode == nullptr) continue;
        // Area of the window's intersection with this monitor.
        const int ox = (std::min)(wx + ww, mx + mode->width)  - (std::max)(wx, mx);
        const int oy = (std::min)(wy + wh, my + mode->height) - (std::max)(wy, my);
        const int area = (ox > 0 && oy > 0) ? ox * oy : 0;
        if (area > best_area) { best_area = area; best = monitors[i]; }
    }
    return best != nullptr ? best : glfwGetPrimaryMonitor();
}

}  // namespace

void Window::set_fullscreen(bool on) {
    if (handle_ == nullptr || on == is_fullscreen()) return;

    if (on) {
        // Remember where to come back to: glfwSetWindowMonitor(nullptr, ...)
        // takes an explicit rectangle and GLFW keeps no history of its own.
        glfwGetWindowPos(handle_, &windowed_x_, &windowed_y_);
        glfwGetWindowSize(handle_, &windowed_w_, &windowed_h_);

        GLFWmonitor* monitor = monitor_for(handle_);
        const GLFWvidmode* mode = monitor ? glfwGetVideoMode(monitor) : nullptr;
        if (monitor == nullptr || mode == nullptr) return;  // no display to go to
        // CGL lock: none on main (ruled 2026-12-04). AppKit locks inside
        // [NSOpenGLContext update] (GLFW's windowDidResize / windowDidMove);
        // a render frame straddling this resize may draw once at the old size
        // (render-thread.md "CGL lock"). Same for the windowed branch below.
        glfwSetWindowMonitor(handle_, monitor, 0, 0,
                             mode->width, mode->height, mode->refreshRate);
    } else {
        // A zero stored size means we never recorded one (set_fullscreen(false)
        // before any true). Fall back to the current framebuffer rather than
        // restoring a 0x0 window that the player cannot see or grab.
        if (windowed_w_ <= 0 || windowed_h_ <= 0) {
            windowed_w_ = 1280;
            windowed_h_ = 720;
        }
        // CGL lock: see the branch above.
        glfwSetWindowMonitor(handle_, nullptr, windowed_x_, windowed_y_,
                             windowed_w_, windowed_h_, 0);
    }

    // glfwSetWindowMonitor does not preserve the swap interval across the
    // context's surface change on every driver, and a silently-unsynced
    // window renders as a tearing, uncapped frame rate. Re-applying it needs
    // the GL context, which this thread (main) no longer holds once the
    // render thread owns it: the caller asks the render side for it (the
    // host's set_fullscreen binding queues a swap-interval request, spec
    // 6.8), never glfwSwapInterval here.
}

bool Window::is_fullscreen() const noexcept {
    return handle_ != nullptr && glfwGetWindowMonitor(handle_) != nullptr;
}

void Window::set_key_capture(bool on) {
    if (on) {
        key_gate_.capture();
        return;
    }
    // Only keys the game has polled can matter: it reads keys only through
    // key_state, and polled_keys_ covers every key the game polled before
    // release. The game polls its keys every frame, so a key first polled
    // after release is one nobody was reading. (key_pressed reports a held
    // key's first query as an edge -- pre-existing, out of scope here.)
    // Scanning the full GLFW range instead would hit its code gaps, which
    // raise GLFW_INVALID_ENUM.
    std::vector<int> down;
    if (handle_) {
        for (int k : polled_keys_) {
            if (glfwGetKey(handle_, k) == GLFW_PRESS) down.push_back(k);
        }
    }
    key_gate_.release(down);
}

bool Window::mouse_button_state(int glfw_button) const noexcept {
    if (!handle_) return false;
    return glfwGetMouseButton(handle_, glfw_button) == GLFW_PRESS;
}

double Window::consume_scroll_y() noexcept {
    double v = scroll_y_accum_;
    scroll_y_accum_ = 0.0;
    return v;
}

void Window::add_scroll_y(double dy) noexcept {
    scroll_y_accum_ += dy;
}

std::vector<TextEvent> Window::drain_text_events() {
    return text_events_.drain();
}

void Window::cursor_pos(double* out_x, double* out_y) const noexcept {
    if (!out_x || !out_y) return;
    double x = 0.0, y = 0.0;
    if (cursor_seeded_) {
        x = last_cursor_x_;
        y = last_cursor_y_;
    } else if (handle_) {
        // No callback has fired yet (window just created, cursor outside
        // viewport).  Query GLFW directly so callers don't see NaN/garbage.
        glfwGetCursorPos(handle_, &x, &y);
    }
    // Convert GLFW screen coords (logical pixels) to framebuffer coords
    // (physical pixels) so callers comparing against framebuffer-space
    // rects get consistent results on Retina/high-DPI displays.
    if (handle_) {
        int win_w = 0, win_h = 0, fb_w = 0, fb_h = 0;
        glfwGetWindowSize(handle_, &win_w, &win_h);
        glfwGetFramebufferSize(handle_, &fb_w, &fb_h);
        if (win_w > 0) x *= static_cast<double>(fb_w) / static_cast<double>(win_w);
        if (win_h > 0) y *= static_cast<double>(fb_h) / static_cast<double>(win_h);
    }
    *out_x = x;
    *out_y = y;
}

void Window::on_cursor_pos(double x, double y) noexcept {
    if (cursor_seeded_) {
        mouse_dx_accum_ += x - last_cursor_x_;
        mouse_dy_accum_ += y - last_cursor_y_;
    }
    last_cursor_x_ = x;
    last_cursor_y_ = y;
    cursor_seeded_ = true;
}

void Window::consume_mouse_delta(double* dx, double* dy) noexcept {
    *dx = mouse_dx_accum_;
    *dy = mouse_dy_accum_;
    mouse_dx_accum_ = 0.0;
    mouse_dy_accum_ = 0.0;
}

void Window::set_cursor_shape(int shape) noexcept {
    if (!handle_) return;
    if (shape == 1) {
        if (!crosshair_cursor_) {
            crosshair_cursor_ = glfwCreateStandardCursor(GLFW_CROSSHAIR_CURSOR);
        }
        // A null result (platform has no such shape) falls through to the
        // arrow rather than leaving a stale pointer in place.
        glfwSetCursor(handle_, crosshair_cursor_);
    } else {
        glfwSetCursor(handle_, nullptr);
    }
}

void Window::set_cursor_locked(bool locked) noexcept {
    if (!handle_) return;
    glfwSetInputMode(handle_, GLFW_CURSOR,
                     locked ? GLFW_CURSOR_DISABLED : GLFW_CURSOR_NORMAL);
    // Enable raw, unaccelerated mouse motion when the platform supports
    // it. macOS in particular benefits — without raw motion, GLFW's
    // virtual cursor in disabled mode can produce zero deltas in some
    // window-focus states. glfwRawMouseMotionSupported() returns false
    // on platforms where the call would be a no-op, so this is safe to
    // call unconditionally.
    if (glfwRawMouseMotionSupported()) {
        glfwSetInputMode(handle_, GLFW_RAW_MOUSE_MOTION,
                         locked ? GLFW_TRUE : GLFW_FALSE);
    }
    // Drop the seed so the next cursor-pos event re-anchors and we don't
    // see a giant warp delta on lock-state change.
    cursor_seeded_ = false;
    // Flush any pre-existing accumulator content. While the cursor is
    // unlocked nothing consumes the deltas, so they accumulate across
    // every cursor movement in the space scene. Without this flush, the
    // first tick after entering bridge mode would apply the entire
    // pre-bridge cursor history as one giant delta and slam the camera
    // pitch into its clamp.
    mouse_dx_accum_ = 0.0;
    mouse_dy_accum_ = 0.0;
}

}  // namespace renderer
