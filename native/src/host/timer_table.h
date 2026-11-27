// native/src/host/timer_table.h
//
// The timer walk's data and rules, Python-free (spec 2026-11-18-native-app-
// stage8-timers-timeslice-proximity-design.md §2.2 T3-T9 and T12, §3.1 "The
// Python-free core"). The behavioural authority was the frozen oracle
// (TGTimer._advance and TGTimerManager.tick; retired at Stage 8.end, its
// traces are tests/fixtures/timer_vectors.json.gz);
// native/tests/host/timer_table_test.cc pins each ruled quirk here. The
// bindings (Stage 8a.3, timer_bindings.{h,cc}) wrap this with the CPython
// side: the records in TGTimer.__dict__, the strong TGTimer references, the
// AddEvent call.
//
//   TimerState    one timer's numbers (TGTimer's _start, _delay, _duration,
//                 _next_fire, _done), plain doubles: Python floats.
//   advance()     TGTimer._advance, bit for bit (T6, T7, T8).
//   OrderedIds<V> the manager's dict {obj_id: timer} with its insertion
//                 order (T3): an overwrite keeps its slot, an erase then an
//                 insert appends. Erase leaves a tombstone; tombstones are
//                 compacted only OUTSIDE a walk (our design: a slot index
//                 never moves under the walk's owner while the outermost
//                 WalkGuard is held. Compaction itself is amortised O(1) per
//                 erase anyway -- it runs only once tombstones outnumber the
//                 live entries -- and the snapshot holds ids, not slots).
//   walk()        steps a snapshot in order; a step's kAbort (a Python
//                 exception) stops it, the rest unstepped (T9).
//   step_timers() TGTimerManager.tick's loop body over a snapshot (T4, T5,
//                 T9), with the Python parts as callbacks.
//
// OWNERSHIP. The table never touches Python: V is opaque (the binding's V
// is a strong PyObject*). A value leaves the table in exactly these ways,
// and the binding releases it only AFTER the table's own mutation is
// complete, because a release may run Python (__del__ -> DeleteTimer /
// AddTimer) and re-enter the table:
//   erase / take_all   hand the value(s) back;
//   step_timers        passes a finished timer's value to `release`;
//   an OVERWRITE       insert_or_keep on a live id returns a slot that still
//                      holds the OLD value: the binding stores the new one
//                      first and releases the old one after. When the same
//                      object is re-added (SDK ConditionTimer.Activate's
//                      RemoveTimer + AddTimer, or a plain double add) the
//                      new reference is taken (INCREF) BEFORE the old one is
//                      dropped (DECREF), or the object could die in between.
// snapshot() COPIES V: with a raw PyObject* the copies are BORROWED. The
// binding takes a strong reference to every entry before any Python runs
// and drops them all after the walk, on an abort too (spec T11: a timer
// deleted mid-walk lives until the walk returns).
//
// VALIDITY. A slot index (insert_or_keep's return) stays valid until a
// compaction or a take_all -- so, inside a walk, until a take_all. A
// reference from at() or a pointer from find() is valid only until the next
// insert that APPENDS (inside a walk too: push_back may reallocate), a
// compaction or a take_all. Never hold one across anything that can run
// Python: an INCREF/DECREF pair can re-enter through __del__.
//
// NOT HERE (the binding's, 8a.3; spec §2.2): T1 the SDK surface and its
// float() coercion; T2 identity (compatible by construction: the ids are
// object ids); T10 the manager read per fire and posted through the C
// AddEvent, event_bus.h post (inside `deliver`, with the
// event-None check); T11 the snapshot's strong references (above); T12 the
// clock (`time += delta`, the settable `_time`): the caller advances it.
//
// Exact arithmetic: timer_table.cc is on DAUNTLESS_HOST_EXACT_FP_SOURCES.
// The rules use only >=, +=, <= 0 and > 0 (no multiply, so nothing to
// contract), as Python's float does.
//
// Python-free on purpose, so it is tested from C++ (native/tests/host).
#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <unordered_map>
#include <utility>
#include <vector>

namespace dauntless::host::timers {

// TGTimer's numbers. Defaults are TGTimer.__init__'s.
struct TimerState {
    double start = 0.0;
    double delay = -1.0;
    double duration = -1.0;
    double next_fire = 0.0;
    bool done = false;
};

// TGTimer._advance(abs_time); returns whether the timer fired (the
// oracle's _fire_pending). Our design, kept like for like with the oracle:
//   done            -> nothing (T8: done is sticky; neither AddTimer nor
//                      SetTimerStart resets it);
//   while abs >= next_fire: fired; delay <= 0 -> done, return (one-shot);
//                           else next_fire += delay   (T6: collapse, ONE fire)
//   duration > 0 and abs >= duration -> done   (T7: the ABSOLUTE clock,
//                                               not the timer's start)
// Like the oracle, a positive delay too small to move next_fire loops
// forever; every SDK delay is far above that.
bool advance(TimerState& s, double abs_time);

// A step's verdict: kAbort is a Python exception (T9).
enum class Step : int { kContinue = 0, kAbort = 1 };

struct WalkResult {
    std::size_t stepped = 0;  // entries handed to the step, the aborting one included
    bool aborted = false;
};

template <class V>
class OrderedIds {
public:
    struct Entry {
        std::int64_t id;
        V value;
    };

    // `timers[id] = ...`: an existing id keeps its slot; a new one appends.
    // Returns the slot, for at(): a new slot's value is V{}.
    std::size_t insert_or_keep(std::int64_t id) {
        auto it = index_.find(id);
        if (it != index_.end()) return it->second;
        slots_.push_back(Slot{id, V{}, true});
        const std::size_t slot = slots_.size() - 1;
        index_.emplace(id, slot);
        ++live_;
        return slot;
    }

    OrderedIds() = default;
    OrderedIds(const OrderedIds&) = delete;  // owns its values once (V may own)
    OrderedIds& operator=(const OrderedIds&) = delete;

    // The value at a slot insert_or_keep returned. See VALIDITY above: the
    // slot survives a walk (until a take_all); this reference only until
    // the next appending insert, compaction or take_all.
    V& at(std::size_t slot) { return slots_[slot].value; }

    // `timers.pop(id, None)`: the value, or nullopt if the id is absent.
    std::optional<V> erase(std::int64_t id) {
        auto it = index_.find(id);
        if (it == index_.end()) return std::nullopt;
        Slot& s = slots_[it->second];
        std::optional<V> out(std::move(s.value));
        s.value = V{};
        s.live = false;
        index_.erase(it);
        --live_;
        ++tombstones_;
        if (walking_ == 0) maybe_compact();
        return out;
    }

    // The live value for `id`, or nullptr. VALIDITY as at().
    V* find(std::int64_t id) {
        auto it = index_.find(id);
        return it == index_.end() ? nullptr : &slots_[it->second].value;
    }
    const V* find(std::int64_t id) const {
        auto it = index_.find(id);
        return it == index_.end() ? nullptr : &slots_[it->second].value;
    }
    bool contains(std::int64_t id) const { return index_.count(id) != 0; }

    std::size_t size() const { return live_; }        // live entries
    std::size_t slot_count() const { return slots_.size(); }  // live + tombstones

    // The live entries in insertion order: a copy, so nothing done to the
    // table afterwards changes it (T4).
    std::vector<Entry> snapshot() const {
        std::vector<Entry> out;
        out.reserve(live_);
        for (const Slot& s : slots_)
            if (s.live) out.push_back(Entry{s.id, s.value});
        return out;
    }

    // Calls f(const V&) -> int on every live value in insertion order,
    // allocating nothing (tp_traverse; the live view's reads); stops at
    // and returns the first nonzero result, else 0. `f` must not mutate
    // the table.
    template <class F>
    int for_each_live(F&& f) const {
        for (const Slot& s : slots_) {
            if (!s.live) continue;
            if (const int r = f(s.value)) return r;
        }
        return 0;
    }

    // `timers.clear()`: the table is empty when this returns; the values,
    // in order, are the caller's to release.
    std::vector<V> take_all() {
        std::vector<V> out;
        out.reserve(live_);
        for (Slot& s : slots_)
            if (s.live) out.push_back(std::move(s.value));
        slots_.clear();
        index_.clear();
        live_ = 0;
        tombstones_ = 0;
        return out;
    }

    // take_all for a DEALLOC (checkpoint A sweep A9a item 11): every live
    // value handed to `release` in order, each already out of the table
    // when its release runs, the table empty after. THROW-FREE ON EVERY
    // STL: it builds no container (take_all's vector can throw bad_alloc,
    // and between Py_TRASHCAN_BEGIN and _END a throw skips _PyTrash_end and
    // leaves the thread's trash nesting raised for good), allocates
    // nothing, and only erases. `release` must not throw. A release that
    // re-enters: an add appends and is released by this loop too; a delete
    // marks its slot dead (compaction waits, as in a walk); a take_all
    // ends the loop.
    template <class F>
    void release_all_in_place(F&& release) noexcept {
        ++walking_;
        for (std::size_t i = 0; i < slots_.size(); ++i) {
            if (!slots_[i].live) continue;
            V v = std::move(slots_[i].value);
            slots_[i].value = V{};
            slots_[i].live = false;
            index_.erase(slots_[i].id);
            --live_;
            ++tombstones_;
            release(std::move(v));   // may re-enter: no slot reference is held
        }
        --walking_;
        slots_.clear();
        index_.clear();
        live_ = 0;
        tombstones_ = 0;
    }

    // Held for the length of a walk (nests): compaction waits for the end.
    class WalkGuard {
    public:
        explicit WalkGuard(OrderedIds& t) : t_(t) { ++t_.walking_; }
        ~WalkGuard() {
            if (--t_.walking_ == 0) t_.maybe_compact();
        }
        WalkGuard(const WalkGuard&) = delete;
        WalkGuard& operator=(const WalkGuard&) = delete;

    private:
        OrderedIds& t_;
    };

private:
    struct Slot {
        std::int64_t id;
        V value;
        bool live;
    };

    // In place, no allocation: live slots slide down in order and their
    // index entries are rewritten.
    void maybe_compact() {
        if (tombstones_ < kMinTombstones || tombstones_ <= live_) return;
        std::size_t w = 0;
        for (std::size_t r = 0; r < slots_.size(); ++r) {
            if (!slots_[r].live) continue;
            if (w != r) slots_[w] = std::move(slots_[r]);
            index_.find(slots_[w].id)->second = w;
            ++w;
        }
        slots_.erase(slots_.begin() + static_cast<std::ptrdiff_t>(w), slots_.end());
        tombstones_ = 0;
    }

    static constexpr std::size_t kMinTombstones = 16;

    std::vector<Slot> slots_;
    std::unordered_map<std::int64_t, std::size_t> index_;
    std::size_t live_ = 0;
    std::size_t tombstones_ = 0;
    int walking_ = 0;
};

// Steps every entry of `snap` in order; stops at the first kAbort.
template <class Range, class StepFn>
WalkResult walk(const Range& snap, StepFn&& step) {
    WalkResult r;
    for (const auto& e : snap) {
        ++r.stepped;
        if (step(e) == Step::kAbort) {
            r.aborted = true;
            break;
        }
    }
    return r;
}

// TGTimerManager.tick's walk over a snapshot taken at its start (the
// caller advances the clock and takes the snapshot first). `abs_time` is
// the manager's clock, read at EACH timer's turn (the oracle advances each
// with `self._time` read then, and a handler may write `_time`: T12). Per
// entry, at its turn:
//   state_of(e) -> TimerState*   the timer's record, looked up NOW, so an
//                                earlier handler's writes are seen (T5);
//                                nullptr aborts (today's AttributeError):
//                                the binding's state_of SETS the Python
//                                exception before it returns nullptr, so
//                                the tick never returns NULL without one
//                                (a SystemError);
//   advance; if it fired, deliver(e) -> Step   (the binding's AddEvent if
//                                the event is not None); kAbort stops the
//                                walk, the timer left as it is (T9: a
//                                one-shot that raised stays, done, and is
//                                popped silently next tick);
//   done is read again AFTER the delivery (state_of again: the handler ran
//   Python) and a finished timer is erased BY ID (T4: if it was re-added,
//   the re-added entry goes), its value then passed to release(V).
// A deleted entry is still stepped and still fires; an added one waits for
// the next tick; a re-armed one is stepped at its old position with its new
// fields (T4) -- all because the snapshot is a copy.
template <class V, class Range, class StateOf, class Deliver, class Release>
WalkResult step_timers(OrderedIds<V>& table, const Range& snap, const double& abs_time,
                       StateOf&& state_of, Deliver&& deliver, Release&& release) {
    typename OrderedIds<V>::WalkGuard guard(table);
    return walk(snap, [&](const auto& e) -> Step {
        TimerState* s = state_of(e);
        if (s == nullptr) return Step::kAbort;
        if (advance(*s, abs_time)) {
            if (deliver(e) == Step::kAbort) return Step::kAbort;
            s = state_of(e);
            if (s == nullptr) return Step::kAbort;
        }
        if (s->done) {
            if (std::optional<V> v = table.erase(e.id)) release(std::move(*v));
        }
        return Step::kContinue;
    });
}

}  // namespace dauntless::host::timers
