// native/src/renderer/include/renderer/cef_frame_ref.h
//
// The CEF overlay bitmap a frame packet carries to the render side (render-
// thread spec 6.7). Its own header so the renderer never includes ui_cef and
// ui_cef's take_frame() can name it without the whole frame packet.
#pragma once

#include <array>
#include <cstdint>
#include <vector>

namespace renderer {

/// The newest painted CEF bitmap (ui_cef::take_frame, cef_paint_buffers.h):
/// one of ui_cef's two paint buffers, held for the render side until
/// ui_cef::release_frame(buffer). pixels == nullptr: no paint yet (or no
/// CEF). The rects are what was painted since the previous packet's take,
/// so the render side's texture (holding that take's picture) needs only
/// them; dirty_full: the whole surface. `generation` counts paints: the same
/// generation as the previous packet's means nothing new.
struct CefFrameRef {
    const std::uint8_t* pixels = nullptr;   // BGRA
    int w = 0, h = 0, stride = 0;           // stride in bytes (w * 4)
    std::vector<std::array<int, 4>> dirty;  // x, y, w, h; top-left origin
    bool dirty_full = false;
    std::uint64_t generation = 0;
    int buffer = -1;
};

}  // namespace renderer
