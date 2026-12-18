// native/src/ui_cef/cef_paint_buffers.h
//
// The CEF overlay bitmap's handover between main and the render side
// (render-thread spec 6.7). Header-only, no CEF or GL, so it is unit-tested on
// its own (native/tests/ui_cef/cef_handover_test.cc).
//
// Two buffers. OnPaint (main, inside the CEF pump) writes the WRITE buffer;
// publish takes the newest painted buffer into the frame packet (take), and
// the render side uploads from it and hands it back (release). So:
//
//   - A buffer the render side holds is never written. take() moves the
//     write target to the other buffer; a paint whose target is still held
//     waits for its release (paint). Under the one-frame pacing (spec 6.2:
//     main publishes N+1 only after the render side took N, which it does
//     after finishing N's upload and release) that wait never happens; it is
//     there so a broken pacing shows as a stall, not a torn overlay.
//   - Every buffer handed over holds every paint so far. A buffer that was
//     not the write target missed the paints that went into the other one;
//     each buffer keeps the union of those rects (`missed`) and copies them
//     from the other buffer before its next paint (a size change, or a union
//     past cef_dirty_rects.h's threshold, copies it whole).
//   - take() hands the rects painted since the previous take, which is what
//     the render side's texture (holding the previous take's picture) lacks.
//     With nothing painted since, it hands the newest buffer again with no
//     dirty rects and the same generation, so the upload policy
//     (cef_upload_policy.h) decides exactly as it did with one bitmap.
//
// Thread-safe: paint and take on main, release on the render side.
#pragma once

#include "cef_dirty_rects.h"

#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <vector>

namespace dauntless::ui_cef {

/// A buffer handed to the render side. pixels == nullptr: no paint yet.
struct TakenPaint {
    const std::uint8_t* pixels = nullptr;   // BGRA, tight rows of w pixels
    int w = 0, h = 0;
    DirtyRegion dirty;                      // painted since the previous take
    std::uint64_t generation = 0;           // paints so far
    int buffer = -1;                        // release() this
};

class PaintBuffers {
public:
    /// Main (OnPaint): CEF's whole w x h view and the rects that changed
    /// (cef_dirty_rects.h apply_paint). Waits while the write buffer is held.
    void paint(const std::uint8_t* buffer, int w, int h,
               const std::vector<PixelRect>& rects) {
        std::unique_lock<std::mutex> lock(mutex_);
        const int wi = write_;
        released_.wait(lock, [&] { return bufs_[wi].refs == 0; });
        Buf& b = bufs_[wi];
        Buf& other = bufs_[1 - wi];
        if (!b.missed.empty() && newest_ == 1 - wi) {
            if (b.missed.full() || paint_needs_full(b.w, b.h, other.w, other.h)) {
                b.px = other.px;
                b.w = other.w;
                b.h = other.h;
            } else {
                copy_rects(b.px.data(), other.px.data(), other.w, other.h,
                           b.missed.rects());
            }
        }
        b.missed.clear();

        DirtyRegion painted;
        apply_paint(b.px, b.w, b.h, painted, buffer, w, h, rects);
        add_to(other.missed, painted, w, h);
        add_to(since_take_, painted, w, h);
        newest_ = wi;
        ++generation_;
    }

    /// Main (publish): the newest painted buffer, held until release().
    TakenPaint take() {
        std::lock_guard<std::mutex> lock(mutex_);
        TakenPaint t;
        if (newest_ < 0) return t;
        const int give = newest_;
        // Fresh paints are in the write buffer: paint the other one next.
        if (give == write_) write_ = 1 - write_;
        Buf& b = bufs_[give];
        ++b.refs;
        t.pixels = b.px.data();
        t.w = b.w;
        t.h = b.h;
        t.dirty = since_take_;
        since_take_.clear();
        t.generation = generation_;
        t.buffer = give;
        return t;
    }

    /// Render side: done reading `buffer` (a TakenPaint's). -1 is ignored.
    void release(int buffer) {
        if (buffer < 0 || buffer > 1) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (bufs_[buffer].refs > 0) --bufs_[buffer].refs;
        }
        released_.notify_all();
    }

private:
    struct Buf {
        std::vector<std::uint8_t> px;
        int w = 0, h = 0;
        DirtyRegion missed;   // painted into the other buffer since this one was
        int refs = 0;         // takes not yet released
    };

    static void add_to(DirtyRegion& into, const DirtyRegion& painted, int w, int h) {
        if (painted.full()) {
            into.mark_full();
            return;
        }
        for (const PixelRect& r : painted.rects()) into.add(r, w, h);
    }

    std::mutex mutex_;
    std::condition_variable released_;
    Buf bufs_[2];
    int write_ = 0;
    int newest_ = -1;          // the buffer holding the newest paint
    DirtyRegion since_take_;
    std::uint64_t generation_ = 0;
};

}  // namespace dauntless::ui_cef
