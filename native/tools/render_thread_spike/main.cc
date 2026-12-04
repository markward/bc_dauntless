// Throwaway spike: GL context drawn on a second thread while main polls events.
// Usage: render_thread_spike [--cgl-lock] [--auto]
// --auto runs a scripted window-op sequence from main and exits with a verdict
// (0 pass, 2 hang, 3 GL errors, 4 pixel mismatch).
#include <glad/glad.h>
#include <GLFW/glfw3.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>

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
bool g_cgl_lock = false;
#ifdef __APPLE__
std::atomic<CGLContextObj> g_cgl{nullptr};
#endif

void fb_cb(GLFWwindow*, int w, int h) {
    g_fb_w.store(w);
    g_fb_h.store(h);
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
        if (g_cgl_lock) CGLLockContext(cgl);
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
            glReadPixels(2, 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, k);
            auto near = [](const unsigned char* p) {
                return std::abs(p[0] - 255) <= 2 && std::abs(p[1] - 230) <= 2 &&
                       std::abs(p[2] - 51) <= 2;
            };
            bool ok = near(c) && !near(k);
            if (!ok)
                std::fprintf(stderr, "[auto] pixel mismatch %dx%d centre=%d,%d,%d corner=%d,%d,%d\n",
                             w, h, c[0], c[1], c[2], k[0], k[1], k[2]);
            g_px_req.store(0);
            g_px_res.store(ok ? 1 : 2);
        }
        glfwSwapBuffers(win);
#ifdef __APPLE__
        if (g_cgl_lock) CGLUnlockContext(cgl);
#endif
        g_render_frames.fetch_add(1);
    }
    glfwMakeContextCurrent(nullptr);
}

struct FsState {
    bool fullscreen = false;
    int sx = 0, sy = 0, sw = 800, sh = 600;
};

// Shared by the F key and --auto. Caller holds the CGL lock if requested.
void set_fullscreen(GLFWwindow* win, FsState& st, bool on) {
    if (on == st.fullscreen) return;
    if (on) {
        glfwGetWindowPos(win, &st.sx, &st.sy);
        glfwGetWindowSize(win, &st.sw, &st.sh);
        GLFWmonitor* m = glfwGetPrimaryMonitor();
        const GLFWvidmode* vm = glfwGetVideoMode(m);
        glfwSetWindowMonitor(win, m, 0, 0, vm->width, vm->height, vm->refreshRate);
    } else {
        glfwSetWindowMonitor(win, nullptr, st.sx, st.sy, st.sw, st.sh, 0);
    }
    st.fullscreen = on;
}

void poll_locked(bool cgl_lock) {
#ifdef __APPLE__
    CGLContextObj cgl = g_cgl.load();
    if (cgl_lock && cgl) CGLLockContext(cgl);
#endif
    glfwPollEvents();
#ifdef __APPLE__
    if (cgl_lock && cgl) CGLUnlockContext(cgl);
#endif
    g_main_frames.fetch_add(1);
}

void pump_ms(int ms) {
    auto end = std::chrono::steady_clock::now() + std::chrono::milliseconds(ms);
    while (std::chrono::steady_clock::now() < end) {
        poll_locked(g_cgl_lock);
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}

// Runs one op with the CGL lock held (when requested), as the F key does.
template <class F>
void locked_op(F&& f) {
#ifdef __APPLE__
    CGLContextObj cgl = g_cgl.load();
    if (g_cgl_lock && cgl) CGLLockContext(cgl);
#endif
    f();
#ifdef __APPLE__
    if (g_cgl_lock && cgl) CGLUnlockContext(cgl);
#endif
}

int run_auto(GLFWwindow* win) {
    struct Op { const char* name; bool iconified; };
    FsState fs;
    int n = 0, pixel_fail = 0;
    bool iconified = false;
    const int sizes[][2] = {{1280, 800}, {640, 480}};
    auto finish = [&](int code) {
        std::printf("RESULT: FAIL code=%d ops=%d gl_errors=%ld pixel_fail=%d cgl_lock=%d\n",
                    code, n, g_gl_errors.load(), pixel_fail, g_cgl_lock ? 1 : 0);
        std::fflush(stdout);
        std::_Exit(code);
    };
    auto run = [&](const char* name, bool to_iconified, auto&& body) {
        ++n;
        long base = g_render_frames.load();
        auto t0 = std::chrono::steady_clock::now();
        locked_op(body);
        iconified = to_iconified;
        const long need = iconified ? 1 : 5;
        const int limit_ms = iconified ? 5000 : 3000;
        while (g_render_frames.load() - base < need) {
            poll_locked(g_cgl_lock);
            std::this_thread::sleep_for(std::chrono::milliseconds(2));
            auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                          std::chrono::steady_clock::now() - t0).count();
            if (ms > limit_ms) {
                std::printf("RESULT: FAIL hang after op %d %s\n", n, name);
                std::fflush(stdout);
                std::_Exit(2);
            }
        }
        long k = g_render_frames.load() - base;
        auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                      std::chrono::steady_clock::now() - t0).count();
        if (!iconified) {
            g_px_res.store(0);
            g_px_req.store(1);
            auto p0 = std::chrono::steady_clock::now();
            while (g_px_res.load() == 0) {
                poll_locked(g_cgl_lock);
                std::this_thread::sleep_for(std::chrono::milliseconds(2));
                if (std::chrono::steady_clock::now() - p0 > std::chrono::seconds(3)) {
                    std::printf("RESULT: FAIL hang after op %d %s (pixel read)\n", n, name);
                    std::fflush(stdout);
                    std::_Exit(2);
                }
            }
            if (g_px_res.load() == 2) {
                ++pixel_fail;
                std::printf("[auto] op %d %s PIXEL MISMATCH\n", n, name);
            }
        }
        std::printf("[auto] op %d %s ok render_frames+=%ld ms=%lld\n", n, name, k, (long long)ms);
        std::fflush(stdout);
        pump_ms(300);
    };

    pump_ms(500);
    for (int i = 0; i < 10; ++i)
        run("resize", false, [&] { glfwSetWindowSize(win, sizes[i % 2][0], sizes[i % 2][1]); });
    for (int i = 0; i < 10; ++i)
        run("move", false, [&] { glfwSetWindowPos(win, 40 + 30 * i, 60 + 20 * (i % 3)); });
    for (int i = 0; i < 4; ++i) {
        run("fullscreen_on", false, [&] { set_fullscreen(win, fs, true); });
        run("fullscreen_off", false, [&] { set_fullscreen(win, fs, false); });
    }
    for (int i = 0; i < 3; ++i) {
        run("iconify", true, [&] { glfwIconifyWindow(win); });
        run("restore", false, [&] { glfwRestoreWindow(win); });
    }

    if (g_gl_errors.load() > 0) finish(3);
    if (pixel_fail > 0) finish(4);
    std::printf("RESULT: PASS ops=%d gl_errors=0 pixel_fail=0 cgl_lock=%d\n", n, g_cgl_lock ? 1 : 0);
    std::fflush(stdout);
    g_quit = true;
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    bool auto_mode = false;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--cgl-lock") == 0) g_cgl_lock = true;
        if (std::strcmp(argv[i], "--auto") == 0) auto_mode = true;
    }
#ifndef __APPLE__
    if (g_cgl_lock) std::fprintf(stderr, "--cgl-lock is macOS only; ignored\n");
    g_cgl_lock = false;
#endif

    glfwInitHint(GLFW_COCOA_CHDIR_RESOURCES, GLFW_FALSE);
    if (!glfwInit()) return 1;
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
        int rc = run_auto(win);
        rt.join();
        glfwDestroyWindow(win);
        glfwTerminate();
        return rc;
    }

    FsState fs;
    bool f_prev = false;
    auto last = std::chrono::steady_clock::now();
    long last_render = 0, last_main = 0;

    while (!glfwWindowShouldClose(win) && !g_quit.load()) {
#ifdef __APPLE__
        CGLContextObj cgl = g_cgl.load();
        if (g_cgl_lock && cgl) CGLLockContext(cgl);
#endif
        glfwPollEvents();
#ifdef __APPLE__
        if (g_cgl_lock && cgl) CGLUnlockContext(cgl);
#endif
        g_main_frames.fetch_add(1);

        if (glfwGetKey(win, GLFW_KEY_ESCAPE) == GLFW_PRESS) break;
        bool f = glfwGetKey(win, GLFW_KEY_F) == GLFW_PRESS;
        if (f && !f_prev) {
#ifdef __APPLE__
            CGLContextObj mcgl = g_cgl.load();
            if (g_cgl_lock && mcgl) CGLLockContext(mcgl);
#endif
            set_fullscreen(win, fs, !fs.fullscreen);
#ifdef __APPLE__
            if (g_cgl_lock && mcgl) CGLUnlockContext(mcgl);
#endif
        }
        f_prev = f;

        auto now = std::chrono::steady_clock::now();
        if (now - last >= std::chrono::seconds(1)) {
            long r = g_render_frames.load(), m = g_main_frames.load();
            char title[128];
            std::snprintf(title, sizeof(title), "render_thread_spike  render %ld fps  main %ld fps%s",
                          r - last_render, m - last_main, g_cgl_lock ? "  [cgl-lock]" : "");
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
