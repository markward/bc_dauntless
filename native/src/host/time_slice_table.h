// native/src/host/time_slice_table.h
//
// The TimeSlice process table's Python-free core (native App layer Stage 8,
// Task 8b.2; spec docs/superpowers/specs/
// 2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
// sections 2.3 and 3.2). The authority was the frozen Python manager (the
// oracle, retired at Stage 8.end; its traces are
// tests/fixtures/time_slice_vectors.json.gz); the rules below carry its
// S-numbers.
//
// TWO PIECES:
//   ProcState      one process's scheduling data. It lives on the PROCESS
//                  (the binding's ProcessRecord, task 8b.3), never in a
//                  table entry: next_fire and priority survive Remove /
//                  clear and a re-Add (S12), and a process held twice in
//                  one table (duplicates are possible, S12) has ONE state.
//   ProcessTable   one manager's registration list: an ordered list of
//                  opaque, owned entry handles (the binding: a weakref with
//                  no callback each), the manager's serial and its epoch.
//
// THE TABLE NEVER TOUCHES PYTHON. Every handle is a void*; what it means is
// the ProcessHooks the owner installs (the binding: PyWeakref_GetRef,
// Py_DECREF, the record in __dict__, getattr(proc, "Update")(delay)). The
// gtests (native/tests/host/time_slice_table_test.cc) install fakes.
//
// THE TICK (S5-S11), in order:
//   1. one pass over the entries, in registration order: an entry whose
//      process is dead is dropped (S13); a live one picks its clock by its
//      flag (S7); an unscheduled one (next NaN) is scheduled
//      (next = t + delay) and skipped (S6); one with t > next + 1e-6 (S5)
//      joins the due list with a STRONG handle (S10), its priority and t
//      read now (S8);
//   2. the due list is stable-sorted by priority, lower first (S4, S8);
//   3. each due process gets Update(delay), the delay read just before the
//      call (S3); then it is restamped from t, the delay read again (S9).
//      An Update that fails stops the tick: the raiser is NOT restamped and
//      the rest do not run (S11). The due list is local, so a process
//      Removed, cleared or dropped during the tick still runs (S10), and
//      one added during it is first seen next tick. Every due handle is
//      held until the tick ends, as time_slice.py's `due` list and `proc`
//      local hold them (a process that ran stays alive, and live, for the
//      rest of the tick), and given back as CPython frees those locals: in
//      reverse order, then the last one reached (Task 8b.3). On a failed
//      tick they are given back when tick returns; the Python body's went
//      with its traceback, which the caller's `except` keeps alive
//      (accepted platform difference, Task 8b.4: spec 3.2).
//
// RE-ENTRANCY. Hook callbacks may call back into the table (a dealloc's
// __del__, a collection during a list build, an Update). Two rules keep
// that safe (our design):
//   * Entries are never erased during a WALK (a pass over the entry list:
//     the tick's collection, compaction, Remove, clear, visit_live). A walk
//     tombstones instead (the entry's handle moves to a pending list, still
//     owned) and the OUTERMOST walk, when it ends, erases the tombstones and
//     then releases the pending handles -- outside any walk, so a release
//     that re-enters sees a consistent table. walking_ is the nesting guard.
//   * A walk visits only the entries that existed when it began; an entry
//     appended during it is kept and first visited by the next walk.
// The Update phase is not a walk: it iterates the tick's own due list.
//
// ALLOCATION. No walk calls a hook that the binding implements with a
// Python allocation (acquire, drop, state, release do not allocate there),
// and the table itself allocates only C++ memory (the due list, the pending
// list). visit_refs (the binding's tp_traverse) allocates nothing.
//
// OUT OF MEMORY. Those two vectors are the only thing in the table that can
// throw (std::bad_alloc, from remove, clear, compact, visit_live and tick).
// A method that throws leaves every entry handle owned (a tombstone queues
// its handle before it nulls the slot) and every process handle given back;
// the walk ends and the due list is released as on any other exit. The
// binding turns it into MemoryError at every entry (Task 8b.4).
#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <vector>

namespace dauntless::host::timeslice {

// BC's measured rule's margin (S5): a frame within this of a process's
// delay is ON the delay, not past it. time_slice.py's _EXCEED.
inline constexpr double kExceed = 1e-6;

// TimeSliceProcess.NORMAL, a new process's priority (S4).
inline constexpr std::int64_t kNormal = 2;

// One process's scheduling data (spec 3.2 "The record").
struct ProcState {
    std::int64_t priority = kNormal;
    double delay = 0.0;
    bool game = true;           // the clock: game time (true) or real time
    // NaN = not yet scheduled (time_slice.py's None); +inf = a spent
    // one-shot. Written only through schedule / restamp.
    double next = std::numeric_limits<double>::quiet_NaN();
    // The dedupe mark (S12): the manager's serial (0 = none) and its epoch.
    std::uint64_t mgr_serial = 0;
    std::uint64_t epoch = 0;
};

// S5: t > next + 1e-6. False for an unscheduled (NaN) or spent (+inf) next.
bool due(double t, double next);

// The process has not been scheduled yet (next is NaN).
bool unscheduled(const ProcState& st);

// S6: the first tick that sees a process sets next = t + delay. A sum that
// is NaN (a NaN delay) is stored as +inf, never as "unscheduled" (our
// design): time_slice.py stores that NaN and never schedules or runs the
// process again, and +inf is the one NaN-free value that behaves the same.
void schedule(ProcState& st, double t);

// S9: after Update, delay > 0 gives next = t + delay (from this run, not
// the grid); anything else (0, negative, NaN) gives +inf. A NaN sum is
// stored as +inf, as in schedule.
void restamp(ProcState& st, double t);

// One entry of a tick's due list: the process (a strong handle), its state,
// and the priority and clock read when it was collected (S8, S9).
struct DueEntry {
    void* proc;
    ProcState* state;
    std::int64_t priority;
    double t;
};

// S8: stable sort by priority, lower first; ties keep registration order.
void stable_order(std::vector<DueEntry>& due);

// What a handle means. The binding implements these over CPython; none may
// throw. A handle the table OWNS is an entry handle ("ref"); a process
// handle ("proc") is strong while held and is given back by drop.
class ProcessHooks {
public:
    virtual ~ProcessHooks() = default;
    // A strong handle on the process `ref` names, or nullptr when it is
    // dead (the weakref's test, including an object being deallocated).
    virtual void* acquire(void* ref) = 0;
    // Give back a handle acquire returned.
    virtual void drop(void* proc) = 0;
    // The scheduling data on a live process, or nullptr when it has none
    // (the binding: no record; Python raises there, so the tick fails).
    // Valid while the process handle is held.
    virtual ProcState* state(void* proc) = 0;
    // Release an entry handle the table owned.
    virtual void release(void* ref) = 0;
    // Run the process's Update(delay). False = it raised (S11).
    virtual bool update(void* proc, double delay) = 0;
};

class ProcessTable {
public:
    explicit ProcessTable(ProcessHooks& hooks);
    // Releases every handle it still owns. Never during a walk.
    ~ProcessTable();
    ProcessTable(const ProcessTable&) = delete;
    ProcessTable& operator=(const ProcessTable&) = delete;
    ProcessTable(ProcessTable&&) = delete;
    ProcessTable& operator=(ProcessTable&&) = delete;

    // S12, Add's early return: st carries THIS table's mark at THIS epoch.
    bool marked(const ProcState& st) const;
    // Add's body: set st's mark to this table and epoch, append `ref` (now
    // owned) at the end. The caller checks marked() first. `ref` must not be
    // null: null is the walk's tombstone, so a null entry would be erased
    // unreleased by the next walk and skipped by every hook.
    void append(ProcState& st, void* ref);
    // S12/S13, Remove: drop the dead entries and every entry for `target`
    // (by handle identity), keeping the order of the rest; then clear st's
    // mark, whichever table set it.
    void remove(ProcState& st, const void* target);
    // S12, clear: drop every entry; epoch += 1, so an outliving process can
    // be added again.
    void clear();
    // _live / count: drop the dead entries, keeping the order; return how
    // many entries are left once the walk has ended.
    std::size_t compact();
    // _live: compact, calling f(proc) for each live entry in order, the
    // handle held for the call. f returns false to stop (the binding's list
    // build failing). Returns whether every call returned true.
    template <class F>
    bool visit_live(F&& f);
    // The tick (see the top of this file). False = a hook failed (an Update
    // raised, or a process had no state); what ran before it stands.
    bool tick(double game_time, double real_time);

    // tp_traverse: v(ref) for every handle the table owns (entries and
    // pending releases); the first nonzero result is returned. Allocates
    // nothing and calls no hook.
    template <class V>
    int visit_refs(V&& v) const;

    // The entry count, dead and tombstoned entries included (S13's bound).
    std::size_t size() const { return entries_.size(); }
    std::uint64_t serial() const { return serial_; }
    std::uint64_t epoch() const { return epoch_; }
    bool walking() const { return walking_ != 0; }

private:
    class Walk {
    public:
        explicit Walk(ProcessTable& t) : t_(t) { ++t_.walking_; }
        ~Walk() { t_.end_walk(); }
        Walk(const Walk&) = delete;
        Walk& operator=(const Walk&) = delete;

    private:
        ProcessTable& t_;
    };

    // Move entry i's handle (if any) to the pending releases.
    void tombstone(std::size_t i);
    // The end of a walk: the outermost one erases the tombstones, then
    // releases the pending handles outside any walk.
    void end_walk();

    ProcessHooks& hooks_;
    std::vector<void*> entries_;   // nullptr = tombstone (only in a walk)
    std::vector<void*> pending_;   // owned, released when the walk ends
    std::uint64_t serial_;
    std::uint64_t epoch_ = 0;
    int walking_ = 0;
};

template <class F>
bool ProcessTable::visit_live(F&& f) {
    Walk walk(*this);
    const std::size_t n = entries_.size();
    for (std::size_t i = 0; i < n && i < entries_.size(); ++i) {
        void* ref = entries_[i];
        if (ref == nullptr) continue;
        void* proc = hooks_.acquire(ref);
        if (proc == nullptr) {
            tombstone(i);
            continue;
        }
        const bool ok = f(proc);
        hooks_.drop(proc);
        if (!ok) return false;
    }
    return true;
}

template <class V>
int ProcessTable::visit_refs(V&& v) const {
    for (void* ref : entries_) {
        if (ref == nullptr) continue;
        if (int r = v(ref)) return r;
    }
    for (void* ref : pending_) {
        if (int r = v(ref)) return r;
    }
    return 0;
}

}  // namespace dauntless::host::timeslice
