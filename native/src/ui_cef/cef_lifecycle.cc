// native/src/ui_cef/cef_lifecycle.cc
#include "cef_lifecycle.h"

#include "cef_app.h"
#include "cef_client.h"
#include "cef_composite_pass.h"
#include "cef_dirty_rects.h"
#include "cef_paint_buffers.h"
#include "cef_upload_policy.h"

#include "platform/exe_path.h"
#include <renderer/gpu_queue.h>
#include <renderer/thread_role.h>

#include "include/cef_app.h"
#include "include/cef_browser.h"
// The library loader exists only on macOS and Windows; Linux links libcef.so
// directly and needs no runtime load step.
#if defined(__APPLE__) || defined(_WIN32)
#include "include/wrapper/cef_library_loader.h"
#endif

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <memory>
#include <string>

namespace dauntless::ui_cef {

namespace {

// CEF lifetime is process-wide; these statics are intentionally never
// destroyed (CEF expects to outlive normal C++ destructors).
int                                       g_saved_argc = 0;
char**                                    g_saved_argv = nullptr;
#if defined(__APPLE__) || defined(_WIN32)
std::unique_ptr<CefScopedLibraryLoader>   g_library_loader;
#endif
CefRefPtr<DauntlessCefApp>                g_app;
CefRefPtr<DauntlessCefClient>             g_client;
std::unique_ptr<CefCompositePass>         g_composite;
// Written on main (initialize, shutdown), read by the render side's
// composite as well: atomic.
std::atomic<bool>                         g_initialized{false};
std::function<void()>                     g_capture_reset;

// The composite pass, made by the first composite (the draw path, GL
// current) rather than by initialize() (main, which may hold no context).
void ensure_composite_pass() {
    DAUNTLESS_ASSERT_RENDER();
    if (!g_composite) g_composite = std::make_unique<CefCompositePass>();
}

// Overlay upload policy (perf-register A-1, P-10). DAUNTLESS_CEF_UPLOAD picks
// the mode at init; unset means `on_paint`: upload only a frame CEF repainted,
// and then only its dirty rects (cef_dirty_rects.h). `always` is the original
// every-frame whole-surface upload. When the variable is set, a one-line
// upload/skip count goes to stderr every kUploadStatsEvery composites so a
// capture shows how often CEF repaints.
struct UploadStats {
    int frames  = 0;
    int uploads = 0;
    int skips   = 0;
    double frame_ms_sum = 0.0;
    double frame_ms_max = 0.0;
};
constexpr int    kUploadStatsEvery = 600;
UploadMode       g_upload_mode = UploadMode::OnPaint;
bool             g_upload_stats_enabled = false;
std::uint64_t    g_uploaded_gen = 0;
UploadStats      g_upload_stats;

// On macOS without a .app bundle, CEF's NSBundle-based path discovery
// fails. We must tell CEF where its framework, locales, resources, and
// helper subprocess binary live. A checkout's helpers re-use this binary's
// argv0 (multi-role dispatch); the packaged .app's use its Helper apps.
// platform::cef_bundle_paths tells the layouts apart.
#ifdef __APPLE__
std::string framework_dir(const std::filesystem::path& exec_path) {
    return dauntless::platform::cef_bundle_paths(exec_path).framework_dir.string();
}
std::string main_bundle_dir(const std::filesystem::path& exec_path) {
    return dauntless::platform::cef_bundle_paths(exec_path).main_bundle.string();
}
std::string resources_dir(const std::filesystem::path& exec_path) {
    return framework_dir(exec_path) + "/Resources";
}
std::string locales_dir(const std::filesystem::path& exec_path) {
    return resources_dir(exec_path);
}
#endif

// CefMainArgs is one of the few CEF types whose constructor differs by
// platform: (argc, argv) on POSIX, (HINSTANCE) on Windows, where the process
// arguments come from GetCommandLine() instead.
//
// Inside the anonymous namespace with the rest of this file's helpers: it is
// a translation-unit detail with no declaration in any header, and external
// linkage would put a bare `make_main_args` in the link namespace.
CefMainArgs make_main_args(int argc, char* argv[]) {
#ifdef _WIN32
    (void)argc;
    (void)argv;
    return CefMainArgs(::GetModuleHandle(nullptr));
#else
    return CefMainArgs(argc, argv);
#endif
}

}  // namespace

int dispatch_subprocess(int argc, char* argv[]) {
    g_saved_argc = argc;
    g_saved_argv = argv;

#ifdef __APPLE__
    // On macOS the default LoadInMain() looks at <exec-dir>/../Frameworks/,
    // which fits neither a checkout (Task 8's symlink at build/Frameworks/)
    // nor a Helper app inside the packaged bundle, so compute the path.
    //
    // Ask the OS for the image path rather than canonical(argv[0]): the latter
    // resolves against the cwd, so it threw on a bare-name launch through PATH
    // and, uncaught, aborted the process (measured exit 134, one libc++abi
    // line, no smoke-check output).
    std::string exec_error;
    const std::filesystem::path exec_path =
        dauntless::platform::executable_path(argv[0], exec_error);
    if (exec_path.empty()) {
        std::fprintf(stderr,
                     "dauntless: cannot locate this executable to find the CEF "
                     "framework: %s\n", exec_error.c_str());
        return 1;
    }
    const std::string framework_lib =
        framework_dir(exec_path) + "/Chromium Embedded Framework";
    if (!cef_load_library(framework_lib.c_str())) {
        std::fprintf(stderr,
                     "dauntless: cef_load_library failed for %s\n",
                     framework_lib.c_str());
        return 1;
    }
#elif defined(_WIN32)
    // Windows CEF has no LoadInMain(): libcef.dll is loaded from an explicit
    // path in the main process, and from the command line in helper processes.
    // The build copies CEF's Release/ next to the executable, so the DLL sits
    // beside argv[0].
    g_library_loader = std::make_unique<CefScopedLibraryLoader>();
    bool is_subprocess = false;
    for (int i = 1; i < argc; ++i) {
        if (std::string(argv[i]).rfind("--type=", 0) == 0) {
            is_subprocess = true;
            break;
        }
    }
    if (is_subprocess) {
        if (!g_library_loader->LoadInSubProcessAssert(nullptr)) {
            std::fprintf(stderr, "dauntless: failed to load libcef.dll "
                                 "in a helper process.\n");
            return 1;
        }
    } else {
        // Ask the OS for the image path rather than canonical(argv[0]): the
        // latter throws on a bare-name launch through PATH, and rewrites a
        // substituted/mapped drive back to its target, which then trips CEF's
        // own "Found libcef.dll at unexpected path" check.
        std::string exec_error;
        const std::filesystem::path exec_path =
            dauntless::platform::executable_path(argv[0], exec_error);
        if (exec_path.empty()) {
            std::fprintf(stderr,
                         "dauntless: cannot locate this executable to find "
                         "libcef.dll: %s\n", exec_error.c_str());
            return 1;
        }
        const std::wstring dll_path =
            (exec_path.parent_path() / "libcef.dll").wstring();
        if (!g_library_loader->LoadInMainAssert(dll_path.c_str(), nullptr,
                                                /*allow_unsigned=*/true,
                                                nullptr)) {
            std::fprintf(stderr, "dauntless: failed to load libcef.dll\n");
            return 1;
        }
    }
#else
    // Linux: libcef.so is a link-time dependency, resolved by the dynamic
    // loader before main(); there is no CefScopedLibraryLoader to run.
#endif

    CefMainArgs main_args = make_main_args(argc, argv);
    g_app = new DauntlessCefApp();
    // CefExecuteProcess returns >= 0 for helper roles and -1 for the
    // main browser process. Callers exit with the returned code if it's
    // >= 0, otherwise proceed to initialize().
    return CefExecuteProcess(main_args, g_app, nullptr);
}

bool initialize(int view_width, int view_height,
                const std::string& html_path,
                float device_scale_factor) {
    if (g_initialized) return true;
    if (!g_app) {
        std::fprintf(stderr, "ui_cef: dispatch_subprocess must run first\n");
        return false;
    }

    CefMainArgs main_args = make_main_args(g_saved_argc, g_saved_argv);

    CefSettings settings;
    settings.no_sandbox                  = true;
    settings.windowless_rendering_enabled = true;
    settings.external_message_pump       = false;
    settings.multi_threaded_message_loop = false;
    settings.command_line_args_disabled  = true;

    // Stable on-disk cache dir, one PER BUILD (see platform::cef_cache_dir).
    // Without one CEF falls back to a default and warns about unintended
    // process-singleton behavior; a stable path also lets the GPU/shader cache
    // persist across runs. A single shared folder broke a second build
    // launched while another was running: Chromium's singleton handed its
    // startup to the running game, which opened a stray browser window.
    std::filesystem::path cache_exec_path = std::filesystem::current_path();
    if (g_saved_argc > 0) {
        std::string exec_error;
        const std::filesystem::path p =
            dauntless::platform::executable_path(g_saved_argv[0], exec_error);
        if (!p.empty()) cache_exec_path = p;
    }
    const std::filesystem::path cef_cache_dir = dauntless::platform::cef_cache_dir(
        std::filesystem::temp_directory_path(), cache_exec_path);
    std::error_code cef_cache_ec;
    std::filesystem::create_directories(cef_cache_dir, cef_cache_ec);
    CefString(&settings.root_cache_path) = cef_cache_dir.string();

    // Silence Chromium's own logging. It reports internal failures we neither
    // cause nor can fix -- notably the GCM driver's startup registration
    // ("DEPRECATED_ENDPOINT"), which retries on a backoff and so reappears
    // every ~20s in the game console.
    //
    // Two cheaper fixes were tried and MEASURED NOT TO WORK on this CEF build,
    // so do not re-add them: the `disable-background-networking` command-line
    // switch (reached the binary -- confirmed via `strings` -- errors still
    // printed), and `settings.log_file` (no file was created and stderr was
    // unchanged). Severity is the only lever that actually takes effect.
    //
    // Safe ONLY because DauntlessCefClient::OnConsoleMessage now prints panel
    // console.log/warn/error itself and returns true. Before that change this
    // line would have silently killed all CEF panel logging, since those
    // messages reached the terminal through the very logger being disabled.
    settings.log_severity = LOGSEVERITY_FATAL;

#ifdef __APPLE__
    // No .app bundle: tell CEF where everything lives. Every path below hangs
    // off this one, browser_subprocess_path included, so a wrong answer here
    // shows up as CEF failing to start or helpers never spawning.
    //
    // Same reason as dispatch_subprocess for not calling canonical(argv[0]):
    // it throws on a bare-name launch through PATH. The argc == 0 fallback is
    // preserved -- an embedder can reach initialize() without ever handing us
    // argv, and cwd is the only guess available then.
    std::filesystem::path exec_path = std::filesystem::current_path();
    if (g_saved_argc > 0) {
        std::string exec_error;
        exec_path =
            dauntless::platform::executable_path(g_saved_argv[0], exec_error);
        if (exec_path.empty()) {
            std::fprintf(stderr,
                         "ui_cef: cannot locate this executable to set the CEF "
                         "framework paths: %s\n", exec_error.c_str());
            return false;
        }
    }
    CefString(&settings.framework_dir_path)     = framework_dir(exec_path);
    CefString(&settings.main_bundle_path)       = main_bundle_dir(exec_path);
    CefString(&settings.resources_dir_path)     = resources_dir(exec_path);
    CefString(&settings.locales_dir_path)       = locales_dir(exec_path);
    CefString(&settings.browser_subprocess_path) =
        dauntless::platform::cef_bundle_paths(exec_path).subprocess.string();
#endif

    if (!CefInitialize(main_args, settings, g_app, nullptr)) {
        std::fprintf(stderr, "ui_cef: CefInitialize failed\n");
        return false;
    }

    g_client = new DauntlessCefClient(view_width, view_height);
    g_client->set_device_scale_factor(device_scale_factor);

    CefWindowInfo window_info;
    window_info.SetAsWindowless(0);  // OSR; no parent

    CefBrowserSettings browser_settings;
    browser_settings.windowless_frame_rate = 60;
    // Transparent backdrop so the 3D scene shows through everywhere the
    // page is not painted.
    browser_settings.background_color = 0x00000000;

    // canonical() throws if the UI document is missing; that killed the process
    // with no diagnostic instead of naming the file it could not find.
    std::string html_error;
    const std::filesystem::path html_resolved =
        dauntless::platform::canonical_or_error(html_path, html_error);
    if (html_resolved.empty()) {
        std::fprintf(stderr, "ui_cef: cannot open the UI document: %s\n",
                     html_error.c_str());
        return false;
    }
    const std::string url = std::string("file://") + html_resolved.string();

    CefBrowserHost::CreateBrowser(window_info, g_client, url,
                                  browser_settings, nullptr, nullptr);

    // No GL here: the composite pass is made by the first composite, on the
    // thread that holds the context (render-thread spec §4).
    {
        const char* mode = std::getenv("DAUNTLESS_CEF_UPLOAD");
        g_upload_mode = parse_upload_mode(mode);
        g_upload_stats_enabled = mode != nullptr && *mode != '\0';
        g_uploaded_gen = 0;
        g_upload_stats = UploadStats{};
        if (g_upload_stats_enabled) {
            std::fprintf(stderr, "[cef-upload] mode=%s\n",
                         upload_mode_name(g_upload_mode));
        }
    }
    g_initialized = true;
    return true;
}

void resize(int view_width, int view_height, float device_scale_factor) {
    if (!g_initialized || !g_client) return;
    g_client->set_view_size(view_width, view_height);
    g_client->set_device_scale_factor(device_scale_factor);
    auto browser = g_client->browser();
    if (!browser) return;  // not created yet; new size applies on first paint
    auto host = browser->GetHost();
    if (!host) return;
    // NotifyScreenInfoChanged re-queries GetScreenInfo (device_scale_factor
    // + rect) so a DPR change — e.g. dragging the window to a different-DPI
    // monitor — re-rasters at the new density. WasResized re-queries
    // GetViewRect and re-lays-out the page at the new logical size. The next
    // OnPaint delivers a bitmap matching the framebuffer, so composite()'s
    // fullscreen blit is 1:1 instead of a stretch.
    host->NotifyScreenInfoChanged();
    host->WasResized();
}

void pump() {
    if (!g_initialized) return;
    CefDoMessageLoopWork();
    // NOTE: we deliberately do NOT force host->Invalidate(PET_VIEW) here.
    // Forcing a full-view re-raster every pump (even rate-limited to 60 Hz)
    // makes CEF's software rasteriser (--disable-gpu / --disable-gpu-
    // compositing) re-raster the entire 2560x1440 page on the CPU
    // repeatedly. It can't finish in time, so it delivers partial frames —
    // panel borders/headers paint but the bodies don't — for clusters of
    // several frames, which is the HUD flicker (proven via paired overlay/
    // framebuffer dumps: the overlay buffer itself arrives body-less).
    // CEF auto-invalidates the regions our JS DOM mutations actually dirty,
    // so panels still repaint on change without the blunt full-view force.
}

renderer::CefFrameRef take_frame() {
    if (!g_initialized || !g_client) return {};
    const TakenPaint t = g_client->paints().take();
    renderer::CefFrameRef f;
    if (t.pixels == nullptr) return f;
    f.pixels = t.pixels;
    f.w = t.w;
    f.h = t.h;
    f.stride = t.w * 4;
    f.dirty_full = t.dirty.full();
    if (!f.dirty_full) {
        f.dirty.reserve(t.dirty.rects().size());
        for (const PixelRect& r : t.dirty.rects()) f.dirty.push_back({r.x, r.y, r.w, r.h});
    }
    f.generation = t.generation;
    f.buffer = t.buffer;
    return f;
}

void release_frame(int buffer) {
    // The client outlives every packet that names its buffers: cef_shutdown
    // waits for the render side first (host_bindings.cc).
    if (g_client) g_client->paints().release(buffer);
}

void composite_upload(const renderer::CefFrameRef& frame) {
    if (!frame.pixels) return;   // no CEF, or nothing painted yet
    ensure_composite_pass();
    const int w = frame.w, h = frame.h;
    const std::uint8_t* pixels = frame.pixels;
    const std::uint64_t gen = frame.generation;
    const bool allocated = g_composite->allocated();
    const bool differs = g_composite->size_differs(w, h);
    if (should_upload(g_upload_mode, allocated, differs, gen, g_uploaded_gen)) {
        // The rects every paint since the previous packet's take copied into
        // the bitmap; the rest of the texture already matches it
        // (cef_dirty_rects.h, cef_paint_buffers.h).
        DirtyRegion dirty;
        if (frame.dirty_full) {
            dirty.mark_full();
        } else {
            for (const auto& r : frame.dirty) dirty.add(PixelRect{r[0], r[1], r[2], r[3]}, w, h);
        }
        if (upload_needs_full(g_upload_mode, allocated, differs, dirty)) {
            g_composite->upload(pixels, w, h);
        } else {
            g_composite->upload_rects(pixels, w, h, dirty.rects());
        }
        g_uploaded_gen = gen;
        ++g_upload_stats.uploads;
    } else {
        ++g_upload_stats.skips;
    }
    // Wall time between composites = the whole frame, measured without the
    // frame profiler (whose GPU queries are under suspicion themselves).
    {
        using Clock = std::chrono::steady_clock;
        static Clock::time_point prev;
        const auto now = Clock::now();
        if (prev.time_since_epoch().count() != 0) {
            const double ms =
                std::chrono::duration<double, std::milli>(now - prev).count();
            g_upload_stats.frame_ms_sum += ms;
            if (ms > g_upload_stats.frame_ms_max) g_upload_stats.frame_ms_max = ms;
        }
        prev = now;
    }
    if (g_upload_stats_enabled && ++g_upload_stats.frames >= kUploadStatsEvery) {
        const auto t = g_composite->take_draw_timings();
        const double n = t.draws > 0 ? t.draws : 1;
        std::fprintf(stderr,
                     "[cef-upload] mode=%s last %d frames: %d uploaded, %d "
                     "skipped, %llu paints total | frame mean %.2f ms max %.1f "
                     "ms | draw mean ms: setup %.3f query %.3f draw %.3f "
                     "restore %.3f\n",
                     upload_mode_name(g_upload_mode), g_upload_stats.frames,
                     g_upload_stats.uploads, g_upload_stats.skips,
                     static_cast<unsigned long long>(gen),
                     g_upload_stats.frame_ms_sum / g_upload_stats.frames,
                     g_upload_stats.frame_ms_max,
                     t.setup_ms / n, t.query_ms / n, t.draw_ms / n,
                     t.restore_ms / n);
        g_upload_stats = UploadStats{};
    }
}

void composite_draw() {
    if (!g_initialized) return;
    ensure_composite_pass();
    g_composite->draw();
}

void composite(const renderer::CefFrameRef& frame) {
    composite_upload(frame);
    composite_draw();
    release_frame(frame.buffer);
}

void toggle_devtools() {
    if (!g_client || !g_client->browser()) return;
    auto host = g_client->browser()->GetHost();
    if (!host) return;
    if (host->HasDevTools()) {
        host->CloseDevTools();
    } else {
        CefWindowInfo info;
        // DevTools opens in a native OS window — managed by CEF, not by us.
        host->ShowDevTools(info, g_client, CefBrowserSettings(), CefPoint());
    }
}

bool devtools_open() {
    if (!g_client || !g_client->browser()) return false;
    auto host = g_client->browser()->GetHost();
    return host && host->HasDevTools();
}

void reload() {
    if (g_client && g_client->browser()) g_client->browser()->Reload();
}

void execute_javascript(const std::string& script) {
    if (!g_client || !g_client->browser()) return;
    // CreateBrowser is asynchronous: the browser handle appears well before
    // the document's <script> tags have run (measured ~340 ms on this
    // machine). The host loop pushes UI state from frame 1, so without this
    // gate every push in that window raised "<fn> is not defined" in the
    // page — a real console error for each frame, most visibly from the
    // per-frame reticle-text push, which is the only one that fires
    // unconditionally at boot. Dropping is correct rather than merely quiet:
    // these are per-frame state pushes that the next frame re-sends, and the
    // load-end handler invalidates the panel snapshot caches so everything
    // else re-emits once the page is ready.
    if (!g_client->page_loaded()) return;
    auto frame = g_client->browser()->GetMainFrame();
    if (!frame) return;
    frame->ExecuteJavaScript(script, frame->GetURL(), 0);
}

void send_mouse_move(int x, int y) {
    if (!g_client || !g_client->browser()) return;
    auto host = g_client->browser()->GetHost();
    if (!host) return;
    CefMouseEvent ev;
    ev.x = x;
    ev.y = y;
    ev.modifiers = 0;
    host->SendMouseMoveEvent(ev, /*mouseLeave=*/false);
}

void send_mouse_click(int x, int y, int button, bool is_down) {
    if (!g_client || !g_client->browser()) return;
    auto host = g_client->browser()->GetHost();
    if (!host) return;
    CefMouseEvent ev;
    ev.x = x;
    ev.y = y;
    ev.modifiers = 0;
    cef_mouse_button_type_t btn = MBT_LEFT;
    if (button == 1) btn = MBT_MIDDLE;
    else if (button == 2) btn = MBT_RIGHT;
    // Single click — CEF wants click_count=1 on press and on the
    // matching release. Double-clicks would pass 2; we never generate
    // those from Python's edge-only mouse helpers.
    host->SendMouseClickEvent(ev, btn, /*mouseUp=*/!is_down, /*clickCount=*/1);
}

void send_mouse_wheel(int x, int y, int delta_y) {
    if (!g_client || !g_client->browser()) return;
    auto host = g_client->browser()->GetHost();
    if (!host) return;
    CefMouseEvent ev;
    ev.x = x;
    ev.y = y;
    ev.modifiers = 0;
    host->SendMouseWheelEvent(ev, /*deltaX=*/0, /*deltaY=*/delta_y);
}

void send_key_intent(int type, int windows_vk, int native_code,
                      char16_t character, char16_t unmodified_character,
                      int glfw_mods) {
    if (!g_client || !g_client->browser()) return;
    auto host = g_client->browser()->GetHost();
    if (!host) return;
    // renderer::CefKeyType's four values (RawKeyDown/KeyDown/KeyUp/Char)
    // are defined to match cef_key_event_type_t's KEYEVENT_* values 0-3 --
    // see text_input.h's CefKeyType doc comment -- so this cast is exact,
    // not a remap.
    CefKeyEvent ev;
    ev.type = static_cast<cef_key_event_type_t>(type);
    ev.windows_key_code = windows_vk;
    ev.native_key_code = native_code;
    ev.character = character;
    ev.unmodified_character = unmodified_character;
    uint32_t m = 0;
    if (glfw_mods & 0x1) m |= EVENTFLAG_SHIFT_DOWN;    // GLFW_MOD_SHIFT
    if (glfw_mods & 0x2) m |= EVENTFLAG_CONTROL_DOWN;  // GLFW_MOD_CONTROL
    if (glfw_mods & 0x4) m |= EVENTFLAG_ALT_DOWN;      // GLFW_MOD_ALT
    if (glfw_mods & 0x8) m |= EVENTFLAG_COMMAND_DOWN;  // GLFW_MOD_SUPER
    ev.modifiers = m;
    host->SendKeyEvent(ev);
}

void edit_command(int cmd) {
    if (!g_client || !g_client->browser()) return;
    auto frame = g_client->browser()->GetFocusedFrame();
    if (!frame) frame = g_client->browser()->GetMainFrame();
    if (!frame) return;
    switch (cmd) {
        case 1: frame->SelectAll(); break;
        case 2: frame->Copy(); break;
        case 3: frame->Paste(); break;
        case 4: frame->Cut(); break;
        case 5: frame->Undo(); break;
        case 6: frame->Redo(); break;
        default: break;
    }
}

void set_event_handler(std::function<void(const std::string&)> handler) {
    if (!g_client) return;
    g_client->set_event_handler(std::move(handler));
}

void set_load_end_handler(std::function<void()> handler) {
    if (g_client) {
        g_client->set_load_end_handler(std::move(handler));
    }
}

void set_capture_reset_handler(std::function<void()> handler) {
    g_capture_reset = std::move(handler);
}

void fire_capture_reset() {
    if (g_capture_reset) g_capture_reset();
}

void shutdown() {
    // First, before anything is torn down: the render side's composite reads
    // it, and from here on it composites nothing and makes no pass. The host
    // has drained the render side already (cef_shutdown calls
    // wait_for_render), so no packet holds a buffer or draws g_composite.
    if (!g_initialized.exchange(false)) return;
    // Its GL handles are deleted on the GL thread: the GPU queue's next
    // drain (the host's shutdown drains it while the context is current).
    if (g_composite) {
        std::shared_ptr<CefCompositePass> pass(g_composite.release());
        renderer::gpu_queue().defer_free([pass]() mutable { pass.reset(); });
    }
    g_client = nullptr;
    CefShutdown();
    g_app = nullptr;
#ifdef __APPLE__
    cef_unload_library();
#endif
}

}  // namespace dauntless::ui_cef
