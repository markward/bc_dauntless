// Throwaway spike: GL context drawn on a second thread while main polls events.
// Usage: render_thread_spike [--cgl-lock]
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
        glViewport(0, 0, g_fb_w.load(), g_fb_h.load());
        glClearColor(0.5f + 0.5f * std::sin(t), 0.5f + 0.5f * std::sin(t * 0.7f + 2),
                     0.5f + 0.5f * std::sin(t * 1.3f + 4), 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
        glUseProgram(prog);
        glUniform1f(u_angle, t);
        glDrawArrays(GL_TRIANGLES, 0, 6);
        GLenum e = glGetError();
        if (e != GL_NO_ERROR) std::fprintf(stderr, "GL error 0x%x\n", e);
        glfwSwapBuffers(win);
#ifdef __APPLE__
        if (g_cgl_lock) CGLUnlockContext(cgl);
#endif
        g_render_frames.fetch_add(1);
    }
    glfwMakeContextCurrent(nullptr);
}

}  // namespace

int main(int argc, char** argv) {
    for (int i = 1; i < argc; ++i)
        if (std::strcmp(argv[i], "--cgl-lock") == 0) g_cgl_lock = true;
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

    bool fullscreen = false;
    int sx = 0, sy = 0, sw = 800, sh = 600;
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
            if (!fullscreen) {
                glfwGetWindowPos(win, &sx, &sy);
                glfwGetWindowSize(win, &sw, &sh);
                GLFWmonitor* m = glfwGetPrimaryMonitor();
                const GLFWvidmode* vm = glfwGetVideoMode(m);
                glfwSetWindowMonitor(win, m, 0, 0, vm->width, vm->height,
                                     vm->refreshRate);
            } else {
                glfwSetWindowMonitor(win, nullptr, sx, sy, sw, sh, 0);
            }
#ifdef __APPLE__
            if (g_cgl_lock && mcgl) CGLUnlockContext(mcgl);
#endif
            fullscreen = !fullscreen;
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
