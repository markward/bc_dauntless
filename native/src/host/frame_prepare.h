// native/src/host/frame_prepare.h
//
// The main-side CPU work frame() does before it draws (render-thread spec
// 4 and 6.5). It reads and writes what Python owns (the transform store, the
// instances, the minor and near rock fields, animation) and touches NO GL, so
// a later render thread can run the draw while main runs the next prepare.
#pragma once

namespace dauntless::host {

// What the draw needs that prepare_frame computed: the framebuffer size, the
// render clock, and the seconds since the previous frame.
struct PreparedFrame {
    int fb_w = 0;
    int fb_h = 0;
    double now = 0.0;
    float dt = 0.0f;
};

// In order: framebuffer size and clock; the transform-store sweep; render
// space; attached dynamic lights; the stat counters' zeroing; the minor and
// near rock steps (under their enable flags); World::propagate; skinned
// animation; bridge node clips. Throws if there is no window.
PreparedFrame prepare_frame();

// The store sweep alone (prepare_frame's step 2); also reached by the
// test-only _test_only_sync_instance_transforms binding.
void sync_instance_transforms_from_store();

}  // namespace dauntless::host
