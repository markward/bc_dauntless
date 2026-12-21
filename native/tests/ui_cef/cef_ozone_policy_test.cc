// native/tests/ui_cef/cef_ozone_policy_test.cc
//
// The Linux Ozone backend choice, without CEF. Chromium's Wayland backend
// discards the device scale factor an off-screen page reports (the UI was
// painted at 1x and stretched), so the choice must never be left to
// Chromium: it is x11 where an X server exists, headless otherwise.
#include "cef_ozone_policy.h"

#include <gtest/gtest.h>

using dauntless::ui_cef::ozone_platform_for;

TEST(CefOzonePolicy, AnXServerMeansX11) {
    EXPECT_STREQ(ozone_platform_for(":0"), "x11");
    EXPECT_STREQ(ozone_platform_for("localhost:10.0"), "x11");
}

TEST(CefOzonePolicy, NoXServerMeansHeadless) {
    EXPECT_STREQ(ozone_platform_for(nullptr), "headless");
    EXPECT_STREQ(ozone_platform_for(""), "headless");
}

TEST(CefOzonePolicy, NeverLeavesTheChoiceToChromium) {
    // "wayland" and "auto" are the two answers that lose the scale.
    for (const char* env : {(const char*)nullptr, "", ":0", ":1"}) {
        EXPECT_STRNE(ozone_platform_for(env), "wayland");
        EXPECT_STRNE(ozone_platform_for(env), "auto");
    }
}
