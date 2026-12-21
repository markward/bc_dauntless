// native/src/ui_cef/cef_ozone_policy.h
//
// Which Ozone backend CEF runs on Linux, so the off-screen page is painted
// at the device scale factor we report. Header-only with no CEF dependency
// (native/tests/ui_cef/cef_ozone_policy_test.cc).
//
// WHY. In a Wayland session Chromium picks its Wayland backend by itself.
// That backend scales per WINDOW, and for it
// RenderWidgetHostViewBase::UpdateScreenInfo replaces the screen's device
// scale factor with the preferred scale of the view's native window. An
// off-screen (OSR) view has no native window, so the answer is always 1:
// the value DauntlessCefClient::GetScreenInfo reports is asked for and then
// thrown away, the page is painted at 1x, and the composite stretches it
// over the framebuffer. Measured 2026-12-21 (CEF 144, GNOME Wayland at
// 266%): a 1440x810 bitmap on a 3840x2160 framebuffer, the whole UI blurred.
// With the X11 or the headless backend the same run paints 3840x2160.
//
// The page never opens a window of its own, so the backend only decides
// where Chromium looks for a display, clipboard and input method:
//
//   x11       when an X server is reachable (DISPLAY set: X11 sessions and
//             Wayland sessions with XWayland). The clipboard keeps working.
//   headless  when there is no X server at all (Wayland without XWayland).
//             Needs no display; sharp, at the cost of the system clipboard.
//
// macOS and Windows have no Ozone: no switch there.
#pragma once

namespace dauntless::ui_cef {

/// The value for Chromium's `ozone-platform` switch on Linux, from the
/// DISPLAY environment variable (nullptr when unset).
inline const char* ozone_platform_for(const char* display_env) {
    if (display_env != nullptr && display_env[0] != '\0') return "x11";
    return "headless";
}

}  // namespace dauntless::ui_cef
