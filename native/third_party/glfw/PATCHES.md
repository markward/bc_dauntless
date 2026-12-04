# Local patches to the vendored GLFW

GLFW is vendored at release 3.4 (`UPSTREAM_VERSION`). Every local change is
marked in the source with a `// dauntless patch:` comment (`# dauntless patch:`
in CMake), so `grep -rn "dauntless patch" native/third_party/glfw` lists them.
Re-apply them when updating GLFW.

## CGL lock around `[NSOpenGLContext update]` (render thread)

Dauntless draws and swaps on a render thread while main runs
`glfwPollEvents` (docs/reference/engine/render-thread.md). On macOS, GLFW's
Cocoa delegate calls `[NSOpenGLContext update]` on main when the window
resizes, moves or redraws its layer, or when the screens change. Apple's rule
for a context used from two threads: hold `CGLLockContext` around `update` and
around drawing and flushing. The render thread holds it over its draw
(`renderer::GlContextLock`); this patch holds it around each `update`:

- `src/cocoa_window.m`: `windowDidResize`, `windowDidMove`, `updateLayer`;
- `src/cocoa_init.m`: `applicationDidChangeScreenParameters`;
- `src/CMakeLists.txt`: links `-framework OpenGL` (GLFW 3.4 loads OpenGL at
  run time and does not link it, but `CGLLockContext` lives there).

On macOS 26, `-[NSOpenGLContext update]` already takes the same lock itself
(a sampled stack: `update` -> `-[NSOpenGLContext lock]` -> `CGLLockContext`),
so there the patch's lock nests around AppKit's. That is safe because the CGL
lock is recursive on one thread, which
`native/tests/renderer/gl_context_lock_test.cc` pins. The patch keeps the lock
explicit rather than relying on what AppKit does inside `update`.
