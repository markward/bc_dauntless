// Throwaway spike: GL context drawn on a second thread while main polls events.
// Usage: render_thread_spike [--main-lock=none|ops|poll|both]
//            [--render-lock=none|draw|swap|noswap] [--cgl-lock]
//            [--auto [--no-fullscreen] [--repeat <k>]]
// The CGL lock matrix (macOS; ignored elsewhere). AppKit's own lock inside
// [NSOpenGLContext update] is always there; these add ours:
//   --main-lock  what main locks: none (default); ops = each window-op call
//                (glfwSetWindowSize, glfwSetWindowPos, the SetWindowMonitor
//                paths, iconify, restore, the F key); poll = each
//                glfwPollEvents; both = ops and poll (the first wide design).
//   --render-lock what the render thread locks: none (default); draw = the
//                whole clear, draw, readback and swap; swap = only
//                glfwSwapBuffers; noswap = the clear, draw and readback,
//                released before glfwSwapBuffers.
//   --cgl-lock   alias for --main-lock=none --render-lock=draw (the game's
//                current design, docs/reference/engine/render-thread.md).
// The RESULT line prints main_lock=<x> render_lock=<y>. A pixel mismatch also
// prints GL_VIEWPORT, the drawable size probed by reads (see probe_extent),
// the size the frame used and the one g_fb held at its readback, the last
// framebuffer-size callback and render frames since the op. --auto also logs
// every framebuffer-size callback ([fbcb]) and each op's settled window and
// framebuffer size ([auto] op <n> settled ...), on stdout.
// --no-fullscreen skips the fullscreen pairs and the up-front monitor check (for
// runs with sleeping displays); --repeat <k> runs the resize section k times.
// --auto runs a scripted window-op sequence from main and exits with a verdict
// (0 pass, 2 hang, 3 GL errors, 4 pixel mismatch, 5 window state never
// arrived, 6 no monitor: every display asleep, so nothing is meaningful).
// On a hang it first runs `sample` on itself (every thread's stack) into
// $SPIKE_SAMPLE_FILE when that is set.
#include <glad/glad.h>
#include <GLFW/glfw3.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>

#include <unistd.h>

#ifdef __APPLE__
#include <OpenGL/OpenGL.h>
#endif

namespace {

std::atomic<int> g_fb_w{800}, g_fb_h{600};
std::atomic<bool> g_quit{false};
std::atomic<long> g_render_frames{0};
std::atomic<long> g_main_frames{0};
std::atomic<long> g_gl_errors{0};
// Pixel check handshake: main sets req=1; render thread reads the back buffer
// before swapping and answers res=1 (ok) or 2 (mismatch).
std::atomic<int> g_px_req{0}, g_px_res{0};
enum class MainLock { None, Ops, Poll, Both };
enum class RenderLock { None, Draw, Swap, NoSwap };
MainLock g_main_lock = MainLock::None;
RenderLock g_render_lock = RenderLock::None;
const char* main_lock_name(MainLock m) {
    switch (m) {
    case MainLock::None: return "none";
    case MainLock::Ops: return "ops";
    case MainLock::Poll: return "poll";
    case MainLock::Both: return "both";
    }
    return "?";
}
const char* render_lock_name(RenderLock r) {
    switch (r) {
    case RenderLock::None: return "none";
    case RenderLock::Draw: return "draw";
    case RenderLock::Swap: return "swap";
    case RenderLock::NoSwap: return "noswap";
    }
    return "?";
}
bool main_locks_ops() { return g_main_lock == MainLock::Ops || g_main_lock == MainLock::Both; }
bool main_locks_poll() { return g_main_lock == MainLock::Poll || g_main_lock == MainLock::Both; }
#ifdef __APPLE__
std::atomic<CGLContextObj> g_cgl{nullptr};   // set by the render thread
#endif

// Main-side hold of the CGL lock when `on` (and the context exists).
struct MainCglLock {
#ifdef __APPLE__
    CGLContextObj cgl = nullptr;
    explicit MainCglLock(bool on) : cgl(on ? g_cgl.load() : nullptr) {
        if (cgl) CGLLockContext(cgl);
    }
    ~MainCglLock() {
        if (cgl) CGLUnlockContext(cgl);
    }
#else
    explicit MainCglLock(bool) {}
#endif
};

// Diagnostics: the last framebuffer-size callback, and the render frame at
// the start of the current op.
std::atomic<long> g_fb_cb_count{0};
std::atomic<long> g_fb_cb_frame{-1};   // render frame count when it last fired
std::atomic<long> g_op_frame_base{0};
std::atomic<int> g_op_n{0};   // the --auto op in progress (0 = settle)
bool g_auto_log = false;      // --auto: log every framebuffer-size callback

void fb_cb(GLFWwindow*, int w, int h) {
    g_fb_w.store(w);
    g_fb_h.store(h);
    g_fb_cb_count.fetch_add(1);
    const long frame = g_render_frames.load();
    g_fb_cb_frame.store(frame);
    // Main thread (inside an op or a poll), so it interleaves in order with
    // the [auto] op lines on stdout.
    if (g_auto_log) {
        std::printf("[fbcb] %dx%d render_frame=%ld op=%d\n", w, h, frame, g_op_n.load());
        std::fflush(stdout);
    }
}

// The drawable's real size, from the render thread. No public API gives it:
// CGLGetSurface is private and returns surface IDs, not a size, and the GL
// default framebuffer has no size query. So probe it: the frame was cleared
// with alpha 1, and a read outside the drawable returns 0 (undefined by the
// spec, 0 in practice), so the last row/column with alpha > 0 along y=0 and
// x=0 is its extent. Binary search, ~12 reads a side; only on a mismatch.
int probe_extent(int limit, bool along_x) {
    auto inside = [&](int i) {
        unsigned char p[4] = {0, 0, 0, 0};
        glReadPixels(along_x ? i : 0, along_x ? 0 : i, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, p);
        return p[3] > 0;
    };
    if (limit <= 0 || !inside(0)) return 0;
    int lo = 0, hi = limit;   // inside(lo), and hi is past what we probe
    while (hi - lo > 1) {
        const int mid = lo + (hi - lo) / 2;
        if (inside(mid)) lo = mid;
        else hi = mid;
    }
    return lo + 1;
}

const char* kVs = R"(#version 410 core
uniform float u_angle;
layout(location=0) in vec2 p;
void main(){ float c=cos(u_angle), s=sin(u_angle);
  gl_Position = vec4(0.5*vec2(c*p.x - s*p.y, s*p.x + c*p.y), 0.0, 1.0); })";
const char* kFs = R"(#version 410 core
out vec4 o; void main(){ o = vec4(1.0, 0.9, 0.2, 1.0); })";

GLuint compile(GLenum t, const char* src) {
    GLuint s = glCreateShader(t);
    glShaderSource(s, 1, &src, nullptr);
    glCompileShader(s);
    GLint ok = 0;
    glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
    if (!ok) std::fprintf(stderr, "shader compile failed\n");
    return s;
}

void render_thread(GLFWwindow* win) {
    glfwMakeContextCurrent(win);
    if (!gladLoadGLLoader((GLADloadproc)glfwGetProcAddress)) {
        std::fprintf(stderr, "gladLoadGLLoader failed\n");
        g_quit = true;
        return;
    }
#ifdef __APPLE__
    CGLContextObj cgl = CGLGetCurrentContext();
    const char* mp = std::getenv("DAUNTLESS_GL_MP_ENGINE");
    if (!(mp != nullptr && std::strcmp(mp, "0") == 0)) {
        CGLError err = CGLEnable(cgl, kCGLCEMPEngine);
        std::fprintf(stderr, "[gl] multithreaded engine: %s (%d)\n",
                     err == kCGLNoError ? "on" : "failed", (int)err);
    }
    g_cgl.store(cgl);
#endif
    glfwSwapInterval(1);

    GLuint prog = glCreateProgram();
    glAttachShader(prog, compile(GL_VERTEX_SHADER, kVs));
    glAttachShader(prog, compile(GL_FRAGMENT_SHADER, kFs));
    glLinkProgram(prog);
    GLint u_angle = glGetUniformLocation(prog, "u_angle");
    const float quad[] = {-1, -1, 1, -1, 1, 1, -1, -1, 1, 1, -1, 1};
    GLuint vao, vbo;
    glGenVertexArrays(1, &vao);
    glBindVertexArray(vao);
    glGenBuffers(1, &vbo);
    glBindBuffer(GL_ARRAY_BUFFER, vbo);
    glBufferData(GL_ARRAY_BUFFER, sizeof(quad), quad, GL_STATIC_DRAW);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, nullptr);

    auto t0 = std::chrono::steady_clock::now();
    while (!g_quit.load()) {
#ifdef __APPLE__
        if (g_render_lock == RenderLock::Draw || g_render_lock == RenderLock::NoSwap)
            CGLLockContext(cgl);
#endif
        float t = std::chrono::duration<float>(
                      std::chrono::steady_clock::now() - t0).count();
        const int vw = g_fb_w.load(), vh = g_fb_h.load();
        glViewport(0, 0, vw, vh);
        glClearColor(0.5f + 0.5f * std::sin(t), 0.5f + 0.5f * std::sin(t * 0.7f + 2),
                     0.5f + 0.5f * std::sin(t * 1.3f + 4), 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
        glUseProgram(prog);
        glUniform1f(u_angle, t);
        glDrawArrays(GL_TRIANGLES, 0, 6);
        GLenum e = glGetError();
        if (e != GL_NO_ERROR) {
            std::fprintf(stderr, "GL error 0x%x\n", e);
            g_gl_errors.fetch_add(1);
        }
        if (g_px_req.load() == 1) {
            const int w = vw, h = vh;
            unsigned char c[4] = {0, 0, 0, 0}, k[4] = {0, 0, 0, 0};
            glReadBuffer(GL_BACK);
            glReadPixels(w / 2, h / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, c);
            // What g_fb holds at the readback (the frame used w x h, read at
            // its start): a callback mid-frame shows here.
            const int now_w = g_fb_w.load(), now_h = g_fb_h.load();
            glReadPixels(2, 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, k);
            auto near = [](const unsigned char* p) {
                return std::abs(p[0] - 255) <= 2 && std::abs(p[1] - 230) <= 2 &&
                       std::abs(p[2] - 51) <= 2;
            };
            bool ok = near(c) && !near(k);
            if (!ok) {
                GLint vp[4] = {0, 0, 0, 0};
                glGetIntegerv(GL_VIEWPORT, vp);
                // Probe a little past the viewport, in case the drawable is larger.
                const int dw = probe_extent(w + 256, true);
                const int dh = probe_extent(h + 256, false);
                std::fprintf(stderr,
                             "[auto] pixel mismatch %dx%d centre=%d,%d,%d corner=%d,%d,%d"
                             " viewport=%d,%d,%dx%d drawable_probe=%dx%d"
                             " frame_used=%dx%d g_fb_at_readback=%dx%d"
                             " fb_cb=%dx%d fb_cb_count=%ld fb_cb_frames_ago=%ld"
                             " frames_since_op=%ld\n",
                             w, h, c[0], c[1], c[2], k[0], k[1], k[2],
                             vp[0], vp[1], vp[2], vp[3], dw, dh, w, h, now_w, now_h,
                             g_fb_w.load(), g_fb_h.load(), g_fb_cb_count.load(),
                             g_fb_cb_frame.load() < 0
                                 ? -1L : g_render_frames.load() - g_fb_cb_frame.load(),
                             g_render_frames.load() - g_op_frame_base.load());
            }
            g_px_req.store(0);
            g_px_res.store(ok ? 1 : 2);
        }
#ifdef __APPLE__
        if (g_render_lock == RenderLock::Swap) CGLLockContext(cgl);
        if (g_render_lock == RenderLock::NoSwap) CGLUnlockContext(cgl);
#endif
        glfwSwapBuffers(win);
#ifdef __APPLE__
        if (g_render_lock == RenderLock::Draw || g_render_lock == RenderLock::Swap)
            CGLUnlockContext(cgl);
#endif
        g_render_frames.fetch_add(1);
    }
    glfwMakeContextCurrent(nullptr);
}

struct FsState {
    bool fullscreen = false;
    int sx = 0, sy = 0, sw = 800, sh = 600;
};

// Shared by the F key and --auto. Callers lock per --main-lock (op()).
void set_fullscreen(GLFWwindow* win, FsState& st, bool on) {
    if (on == st.fullscreen) return;
    if (on) {
        glfwGetWindowPos(win, &st.sx, &st.sy);
        glfwGetWindowSize(win, &st.sw, &st.sh);
        // GLFW lists no monitor while every display sleeps (CGDisplayIsAsleep).
        GLFWmonitor* m = glfwGetPrimaryMonitor();
        if (m == nullptr) return;
        const GLFWvidmode* vm = glfwGetVideoMode(m);
        glfwSetWindowMonitor(win, m, 0, 0, vm->width, vm->height, vm->refreshRate);
    } else {
        glfwSetWindowMonitor(win, nullptr, st.sx, st.sy, st.sw, st.sh, 0);
    }
    st.fullscreen = on;
}

// Main's poll, under the CGL lock for --main-lock=poll|both.
void poll() {
    {
        MainCglLock lock(main_locks_poll());
        glfwPollEvents();
    }
    g_main_frames.fetch_add(1);
}

// One window-op call, under the CGL lock for --main-lock=ops|both.
template <class F>
void op(F&& f) {
    MainCglLock lock(main_locks_ops());
    f();
}

void pump_ms(int ms) {
    auto end = std::chrono::steady_clock::now() + std::chrono::milliseconds(ms);
    while (std::chrono::steady_clock::now() < end) {
        poll();
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}

// ---- watchdog thread -------------------------------------------------------
// Main's own waits cannot see a hang inside an op, glfwPollEvents or
// CGLLockContext, so this thread polls atomics and ends the process.
using Clock = std::chrono::steady_clock;
long now_ms() {
    return (long)std::chrono::duration_cast<std::chrono::milliseconds>(
               Clock::now().time_since_epoch()).count();
}
std::atomic<const char*> g_op_name{"start"};
std::atomic<long> g_phase_start_ms{0};
std::atomic<long> g_phase_limit_ms{0};   // 0 = not watched
std::atomic<long> g_phase_need{0};       // render frames needed (0 = time only)
std::atomic<long> g_phase_base{0};
std::atomic<bool> g_wd_stop{false};
long g_run_start_ms = 0;
bool g_no_fullscreen = false;
int g_repeat = 1;

void begin_phase(int n, const char* name, long limit_ms, long need) {
    g_op_n.store(n);
    g_op_name.store(name);
    g_phase_base.store(g_render_frames.load());
    g_phase_need.store(need);
    g_phase_start_ms.store(now_ms());
    g_phase_limit_ms.store(limit_ms);
}

[[noreturn]] void hang_exit(int n, const char* name) {
    if (const char* f = std::getenv("SPIKE_SAMPLE_FILE")) {
        char cmd[1024];
        std::snprintf(cmd, sizeof cmd, "/usr/bin/sample %d 3 -mayDie -file '%s' >/dev/null 2>&1",
                      (int)getpid(), f);
        std::system(cmd);
    }
    std::printf("RESULT: FAIL hang after op %d %s\n", n, name);
    std::fflush(stdout);
    std::_Exit(2);
}

void watchdog_thread() {
    while (!g_wd_stop.load()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        long t = now_ms();
        if (t - g_run_start_ms > 120000L + 10000L * (g_repeat - 1)) hang_exit(g_op_n.load(), "overall-deadline");
        long lim = g_phase_limit_ms.load();
        if (lim <= 0) continue;
        long need = g_phase_need.load();
        if (need > 0 && g_render_frames.load() - g_phase_base.load() >= need) continue;
        if (t - g_phase_start_ms.load() > lim) hang_exit(g_op_n.load(), g_op_name.load());
    }
}

[[noreturn]] void state_fail(int n, const char* name, const char* what) {
    std::printf("RESULT: FAIL state op %d %s: %s never arrived\n", n, name, what);
    std::fflush(stdout);
    std::_Exit(5);
}

// Pump events until pred() or 5 s; the watchdog allows 8 s for these phases.
template <class P>
bool wait_state(P&& pred) {
    auto t0 = Clock::now();
    while (!pred()) {
        poll();
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
        if (Clock::now() - t0 > std::chrono::seconds(5)) return false;
    }
    return true;
}

int run_auto(GLFWwindow* win, std::thread& rt) {
    FsState fs;
    int n = 0, pixel_fail = 0;
    bool iconified = false;
    const int sizes[][2] = {{1280, 800}, {640, 480}};
    g_run_start_ms = now_ms();
    std::thread wd(watchdog_thread);
    wd.detach();

    // The size a resize op asks for (0 = the op asks for none), for the
    // settled log line.
    int req_w = 0, req_h = 0;
    auto run = [&](const char* name, bool to_iconified, auto&& body, auto&& state_check,
                   const char* state_name) {
        ++n;
        const long need = to_iconified ? 1 : 5;
        const long limit = to_iconified ? 5000 : 3000;
        begin_phase(n, name, limit, need);
        long base = g_render_frames.load();
        g_op_frame_base.store(base);
        auto t0 = Clock::now();
        req_w = req_h = 0;
        op(body);
        iconified = to_iconified;
        while (g_render_frames.load() - base < need) {
            poll();
            std::this_thread::sleep_for(std::chrono::milliseconds(2));
        }
        long k = g_render_frames.load() - base;
        auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - t0).count();
        if (state_name) {
            begin_phase(n, name, 8000, 0);
            if (!wait_state(state_check)) state_fail(n, name, state_name);
        }
        {
            // The window's real size once the op's frames have drawn (main).
            int ww = 0, wh = 0, fw = 0, fh = 0;
            glfwGetWindowSize(win, &ww, &wh);
            glfwGetFramebufferSize(win, &fw, &fh);
            char req[32] = "-";
            if (req_w > 0) std::snprintf(req, sizeof(req), "%dx%d", req_w, req_h);
            std::printf("[auto] op %d settled window=%dx%d fb=%dx%d requested=%s"
                        " render_frame=%ld\n", n, ww, wh, fw, fh, req, g_render_frames.load());
            std::fflush(stdout);
        }
        bool px_bad = false;
        if (!iconified) {
            begin_phase(n, name, 3000, 0);   // pixel wait
            g_px_res.store(0);
            g_px_req.store(1);
            while (g_px_res.load() == 0) {
                poll();
                std::this_thread::sleep_for(std::chrono::milliseconds(2));
            }
            if (g_px_res.load() == 2) {
                ++pixel_fail;
                px_bad = true;
            }
        }
        std::printf("[auto] op %d %s %s render_frames+=%ld ms=%lld\n", n, name,
                    px_bad ? "PIXEL MISMATCH" : "ok", k, (long long)ms);
        std::fflush(stdout);
        begin_phase(n, name, 3000, 0);       // inter-op pump
        pump_ms(300);
    };
    auto none = [] { return true; };

    begin_phase(0, "settle", 3000, 0);
    pump_ms(500);
    for (int i = 0; i < 10 * g_repeat; ++i)
        run("resize", false, [&] {
                req_w = sizes[i % 2][0];
                req_h = sizes[i % 2][1];
                glfwSetWindowSize(win, req_w, req_h);
            },
            none, nullptr);
    for (int i = 0; i < 10; ++i)
        run("move", false, [&] { glfwSetWindowPos(win, 40 + 30 * i, 60 + 20 * (i % 3)); },
            none, nullptr);
    for (int i = 0; i < (g_no_fullscreen ? 0 : 4); ++i) {
        run("fullscreen_on", false, [&] { set_fullscreen(win, fs, true); },
            [&] { return glfwGetWindowMonitor(win) != nullptr; }, "fullscreen monitor");
        run("fullscreen_off", false, [&] { set_fullscreen(win, fs, false); },
            [&] { return glfwGetWindowMonitor(win) == nullptr; }, "windowed monitor");
    }
    for (int i = 0; i < 3; ++i) {
        run("iconify", true, [&] { glfwIconifyWindow(win); },
            [&] { return glfwGetWindowAttrib(win, GLFW_ICONIFIED) == 1; }, "iconified state");
        run("restore", false, [&] { glfwRestoreWindow(win); },
            [&] { return glfwGetWindowAttrib(win, GLFW_ICONIFIED) == 0; }, "restored state");
    }

    // Leave nothing stranded: windowed and not iconified.
    begin_phase(n, "cleanup", 8000, 0);
    op([&] {
        if (glfwGetWindowMonitor(win) != nullptr) set_fullscreen(win, fs, false);
        if (glfwGetWindowAttrib(win, GLFW_ICONIFIED)) glfwRestoreWindow(win);
    });
    pump_ms(300);

    // Bounded exit: join within 3 s or the watchdog calls it a hang.
    begin_phase(n, "exit-join", 3000, 0);
    g_quit = true;
    rt.join();
    g_phase_limit_ms.store(0);
    g_wd_stop = true;

    int code = 0;
    if (g_gl_errors.load() > 0) code = 3;
    else if (pixel_fail > 0) code = 4;
    if (code)
        std::printf("RESULT: FAIL code=%d ops=%d gl_errors=%ld pixel_fail=%d main_lock=%s"
                    " render_lock=%s fullscreen=%d\n",
                    code, n, g_gl_errors.load(), pixel_fail, main_lock_name(g_main_lock),
                    render_lock_name(g_render_lock), g_no_fullscreen ? 0 : 1);
    else
        std::printf("RESULT: PASS ops=%d gl_errors=0 pixel_fail=0 main_lock=%s render_lock=%s"
                    " fullscreen=%d\n", n, main_lock_name(g_main_lock),
                    render_lock_name(g_render_lock), g_no_fullscreen ? 0 : 1);
    std::fflush(stdout);
    return code;
}

}  // namespace

int main(int argc, char** argv) {
    bool auto_mode = false;
    for (int i = 1; i < argc; ++i) {
        const char* a = argv[i];
        if (std::strcmp(a, "--cgl-lock") == 0) {
            g_main_lock = MainLock::None;
            g_render_lock = RenderLock::Draw;
        }
        if (std::strncmp(a, "--main-lock=", 12) == 0) {
            const char* v = a + 12;
            if (std::strcmp(v, "none") == 0) g_main_lock = MainLock::None;
            else if (std::strcmp(v, "ops") == 0) g_main_lock = MainLock::Ops;
            else if (std::strcmp(v, "poll") == 0) g_main_lock = MainLock::Poll;
            else if (std::strcmp(v, "both") == 0) g_main_lock = MainLock::Both;
            else {
                std::fprintf(stderr, "bad %s (none|ops|poll|both)\n", a);
                return 1;
            }
        }
        if (std::strncmp(a, "--render-lock=", 14) == 0) {
            const char* v = a + 14;
            if (std::strcmp(v, "none") == 0) g_render_lock = RenderLock::None;
            else if (std::strcmp(v, "draw") == 0) g_render_lock = RenderLock::Draw;
            else if (std::strcmp(v, "swap") == 0) g_render_lock = RenderLock::Swap;
            else if (std::strcmp(v, "noswap") == 0) g_render_lock = RenderLock::NoSwap;
            else {
                std::fprintf(stderr, "bad %s (none|draw|swap|noswap)\n", a);
                return 1;
            }
        }
        if (std::strcmp(argv[i], "--auto") == 0) auto_mode = true;
        if (std::strcmp(argv[i], "--no-fullscreen") == 0) g_no_fullscreen = true;
        if (std::strcmp(argv[i], "--repeat") == 0 && i + 1 < argc) {
            g_repeat = std::atoi(argv[++i]);
            if (g_repeat < 1) g_repeat = 1;
        }
    }
#ifndef __APPLE__
    if (g_main_lock != MainLock::None || g_render_lock != RenderLock::None)
        std::fprintf(stderr, "the CGL lock flags are macOS only; ignored\n");
    g_main_lock = MainLock::None;
    g_render_lock = RenderLock::None;
#endif
    std::fprintf(stderr, "[spike] main_lock=%s render_lock=%s\n",
                 main_lock_name(g_main_lock), render_lock_name(g_render_lock));

    glfwInitHint(GLFW_COCOA_CHDIR_RESOURCES, GLFW_FALSE);
    if (!glfwInit()) return 1;
    if (auto_mode && !g_no_fullscreen && glfwGetPrimaryMonitor() == nullptr) {
        std::printf("RESULT: FAIL no monitor (every display asleep?)\n");
        std::fflush(stdout);
        glfwTerminate();
        return 6;
    }
    if (auto_mode) glfwWindowHint(GLFW_AUTO_ICONIFY, GLFW_FALSE);
    g_auto_log = auto_mode;
    glfwWindowHint(GLFW_CONTEXT_VERSION_MAJOR, 4);
    glfwWindowHint(GLFW_CONTEXT_VERSION_MINOR, 1);
    glfwWindowHint(GLFW_OPENGL_PROFILE, GLFW_OPENGL_CORE_PROFILE);
    glfwWindowHint(GLFW_OPENGL_FORWARD_COMPAT, GL_TRUE);
    GLFWwindow* win = glfwCreateWindow(800, 600, "render_thread_spike", nullptr, nullptr);
    if (!win) return 1;
    int w, h;
    glfwGetFramebufferSize(win, &w, &h);
    g_fb_w = w;
    g_fb_h = h;
    glfwSetFramebufferSizeCallback(win, fb_cb);

    // The CMP engine enable in the render thread needs the context current
    // there; main releases it first.
    glfwMakeContextCurrent(win);
    glfwMakeContextCurrent(nullptr);
    std::thread rt(render_thread, win);

    if (auto_mode) {
        int rc = run_auto(win, rt);
        glfwDestroyWindow(win);
        glfwTerminate();
        return rc;
    }

    FsState fs;
    bool f_prev = false;
    auto last = std::chrono::steady_clock::now();
    long last_render = 0, last_main = 0;

    while (!glfwWindowShouldClose(win) && !g_quit.load()) {
        poll();

        if (glfwGetKey(win, GLFW_KEY_ESCAPE) == GLFW_PRESS) break;
        bool f = glfwGetKey(win, GLFW_KEY_F) == GLFW_PRESS;
        if (f && !f_prev) op([&] { set_fullscreen(win, fs, !fs.fullscreen); });
        f_prev = f;

        auto now = std::chrono::steady_clock::now();
        if (now - last >= std::chrono::seconds(1)) {
            long r = g_render_frames.load(), m = g_main_frames.load();
            char title[128];
            std::snprintf(title, sizeof(title),
                          "render_thread_spike  render %ld fps  main %ld fps  [main %s, render %s]",
                          r - last_render, m - last_main, main_lock_name(g_main_lock),
                          render_lock_name(g_render_lock));
            glfwSetWindowTitle(win, title);
            last_render = r;
            last_main = m;
            last = now;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    g_quit = true;
    rt.join();
    glfwDestroyWindow(win);
    glfwTerminate();
    return 0;
}
