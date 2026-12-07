// native/src/host/frame_prepare.h
//
// The main-side CPU work frame() does before it draws (render-thread spec
// 4 and 6.5). It reads and writes what Python owns (the transform store, the
// instances, the minor and near rock fields, animation) and touches NO GL, so
// a later render thread can run the draw while main runs the next prepare.
#pragma once

#include <renderer/frame_packet.h>   // SpaceView
#include <scenegraph/camera.h>

namespace dauntless::host {

// What the draw needs that prepare_frame computed: the framebuffer size, the
// render clock, the seconds since the previous frame, the device scale, and
// the frame's one space render (its camera with the aspect it is drawn at, its
// target height, the viewscreen RTT size) -- decided on main so the near band
// is built there (near_built: its output is in globals' g_near_out_main).
struct PreparedFrame {
    int fb_w = 0;
    int fb_h = 0;
    double now = 0.0;
    float dt = 0.0f;
    float device_scale = 1.0f;
    renderer::SpaceView space_view = renderer::SpaceView::None;
    scenegraph::Camera space_camera;
    float space_target_h = 0.0f;
    int viewscreen_w = 0, viewscreen_h = 0;
    bool near_built = false;
};

// In order: framebuffer size, device scale and clock; the transform-store
// sweep; render space; attached dynamic lights; the minor and near rock steps
// (under their enable flags); World::propagate; skinned animation; bridge
// node clips; the frame's space view (viewscreen sizing included) and the
// near band's build for it. Throws if there is no window.
PreparedFrame prepare_frame();

// The store sweep alone (prepare_frame's step 2); also reached by the
// test-only _test_only_sync_instance_transforms binding.
void sync_instance_transforms_from_store();

}  // namespace dauntless::host
