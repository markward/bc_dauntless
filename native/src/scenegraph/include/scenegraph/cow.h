// native/src/scenegraph/include/scenegraph/cow.h
//
// Copy-on-write holder for large per-instance blocks (render-thread spec 5:
// "large persistent per-instance data is shared by version"). A frame
// packet's world snapshot copies each Instance; a Cow member makes that copy
// share the block instead of duplicating it, and the main thread's next write
// clones it first, so the packet's view never changes under the draw.
#pragma once

#include <atomic>
#include <memory>

namespace scenegraph {

template <typename T>
class Cow {
public:
    /// An empty T, so get() is always valid.
    Cow() : p_(std::make_shared<T>()) {}

    /// Copying shares the block. No move operations are declared, so a
    /// "move" is this copy too and a moved-from Cow still holds a value.
    Cow(const Cow&) = default;
    Cow& operator=(const Cow&) = default;

    const T& get() const noexcept { return *p_; }

    /// The block, writable. Clones it first while anyone else shares it.
    /// use_count() may be stale against another thread dropping its copy
    /// (a packet retiring on the render thread): the worst case is one
    /// needless clone, never a write to a shared block, because only the
    /// owner (main) copies a Cow. When it reads 1, the other holder's last
    /// reads of the block happened before its release-ordered decrement of
    /// the count, which use_count()'s relaxed load does not synchronise with:
    /// the acquire fence does, so main's writes below never race the render
    /// thread's last reads.
    T& mutate() {
        if (p_.use_count() > 1) p_ = std::make_shared<T>(*p_);
        else std::atomic_thread_fence(std::memory_order_acquire);
        // Every block is made non-const by make_shared<T> above, so writing
        // through it is defined; the const in p_ is for every other reader.
        return const_cast<T&>(*p_);
    }

    /// How many holders share the block (tests and diagnostics).
    long use_count() const noexcept { return p_.use_count(); }

private:
    std::shared_ptr<const T> p_;
};

}  // namespace scenegraph
