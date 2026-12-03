// render_frame.cc, the draw's translation unit (render-thread spec 6.3, plan
// Task 6), includes no host header but its own: it sees the frame packet and
// render-owned objects only. The text test beside it
// (check_render_frame_isolation.cmake, CTest RenderFrameIsolation.NoHostGlobals)
// bans the host's global names; this one bans every other host header.
#include <gtest/gtest.h>

#include <fstream>
#include <regex>
#include <sstream>
#include <string>
#include <vector>

#ifndef DAUNTLESS_RENDER_FRAME_CC
#error "DAUNTLESS_RENDER_FRAME_CC must name native/src/host/render_frame.cc"
#endif

namespace {

std::vector<std::string> quoted_includes(const std::string& path) {
    std::ifstream in(path);
    EXPECT_TRUE(in.good()) << "cannot read " << path;
    std::vector<std::string> out;
    const std::regex inc(R"re(^\s*#\s*include\s*"([^"]+)")re");
    std::string line;
    while (std::getline(in, line)) {
        std::smatch m;
        if (std::regex_search(line, m, inc)) out.push_back(m[1].str());
    }
    return out;
}

}  // namespace

TEST(RenderFrameIsolation, IncludesOnlyItsOwnHostHeader) {
    // Host headers are the quoted includes (native/src/host); renderer,
    // scenegraph and assets headers are angle-bracketed library includes.
    const auto incs = quoted_includes(DAUNTLESS_RENDER_FRAME_CC);
    ASSERT_FALSE(incs.empty()) << "render_frame.cc includes nothing quoted";
    for (const auto& h : incs)
        EXPECT_EQ(h, "render_frame.h") << "render_frame.cc includes host header " << h;
}
