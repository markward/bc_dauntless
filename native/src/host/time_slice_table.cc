// native/src/host/time_slice_table.cc -- see time_slice_table.h.
//
// On DAUNTLESS_HOST_EXACT_FP_SOURCES: the sums and compares below replace
// time_slice.py's float arithmetic bit for bit (no contraction).
#include "time_slice_table.h"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <utility>

namespace dauntless::host::timeslice {

namespace {

constexpr double kSpent = std::numeric_limits<double>::infinity();

// A sum that is NaN is stored as spent, never as "unscheduled" (see
// schedule in the header).
double stored(double next) { return std::isnan(next) ? kSpent : next; }

// Never 0 (0 = no mark) and never reused, so a mark cannot match a newer
// table at a dead one's address. time_slice.py's mark holds the manager
// strongly, which rules out that match the same way.
std::atomic<std::uint64_t> g_next_serial{1};

}  // namespace

bool due(double t, double next) { return t > next + kExceed; }

bool unscheduled(const ProcState& st) { return std::isnan(st.next); }

void schedule(ProcState& st, double t) { st.next = stored(t + st.delay); }

void restamp(ProcState& st, double t) {
    st.next = st.delay > 0 ? stored(t + st.delay) : kSpent;
}

void stable_order(std::vector<DueEntry>& due_list) {
    std::stable_sort(due_list.begin(), due_list.end(),
                     [](const DueEntry& a, const DueEntry& b) {
                         return a.priority < b.priority;
                     });
}

ProcessTable::ProcessTable(ProcessHooks& hooks)
    : hooks_(hooks), serial_(g_next_serial.fetch_add(1)) {}

ProcessTable::~ProcessTable() {
    // Swapped out first, so a release that re-enters sees an empty table.
    std::vector<void*> entries = std::move(entries_);
    std::vector<void*> pending = std::move(pending_);
    entries_.clear();
    pending_.clear();
    for (void* ref : entries) {
        if (ref != nullptr) hooks_.release(ref);
    }
    for (void* ref : pending) hooks_.release(ref);
}

bool ProcessTable::marked(const ProcState& st) const {
    return st.mgr_serial == serial_ && st.epoch == epoch_;
}

void ProcessTable::append(ProcState& st, void* ref) {
    st.mgr_serial = serial_;
    st.epoch = epoch_;
    entries_.push_back(ref);
}

void ProcessTable::remove(ProcState& st, const void* target) {
    {
        Walk walk(*this);
        const std::size_t n = entries_.size();
        for (std::size_t i = 0; i < n && i < entries_.size(); ++i) {
            void* ref = entries_[i];
            if (ref == nullptr) continue;
            void* proc = hooks_.acquire(ref);
            const bool gone = proc == nullptr || proc == target;
            // Given back first: a tombstone that throws (std::bad_alloc)
            // then keeps no process handle. The drop never frees a process
            // here (it was alive before the acquire and no Python ran).
            if (proc != nullptr) hooks_.drop(proc);
            if (gone) tombstone(i);
        }
    }
    st.mgr_serial = 0;
    st.epoch = 0;
}

void ProcessTable::clear() {
    Walk walk(*this);
    for (std::size_t i = 0; i < entries_.size(); ++i) tombstone(i);
    ++epoch_;
}

std::size_t ProcessTable::compact() {
    visit_live([](void*) { return true; });
    return entries_.size();
}

namespace {

// The tick's due list: every handle is held until the tick ends, whichever
// way it leaves (S10, S11). time_slice.py's `due` list and its loop variable
// `proc` hold every due process until tick returns, so one that ran and lost
// every other reference stays alive -- and live in a _live() -- for the rest
// of the tick. The handles are given back in the order CPython frees those
// locals: the list in reverse order (list_dealloc), then the last process
// the loop reached (`proc`: the last one run, or the raiser).
//
// The TIMING differs on a failed tick (accepted platform difference, Task
// 8b.4; spec 3.2): the handles are given back when tick returns, while the
// Python body's locals lived on in its frame until the traceback went, i.e.
// through the caller's `except` block (longer if the exception is stored).
// So inside that block a process that ran and lost its other references is
// already freed here, and a count() is one lower. GameLoop does not catch the
// exception and nothing reads a manager inside such a handler.
class DueList {
public:
    explicit DueList(ProcessHooks& hooks) : hooks_(hooks) {}
    ~DueList() {
        const std::size_t n = due_.size();
        if (n == 0) return;
        const std::size_t last = reached_ < n ? reached_ : n - 1;
        for (std::size_t i = n; i-- > 0;) {
            if (i != last) hooks_.drop(due_[i].proc);
        }
        hooks_.drop(due_[last].proc);
    }
    DueList(const DueList&) = delete;
    DueList& operator=(const DueList&) = delete;

    std::vector<DueEntry> due_;
    std::size_t reached_ = 0;   // the last entry whose Update was called

private:
    ProcessHooks& hooks_;
};

}  // namespace

bool ProcessTable::tick(double game_time, double real_time) {
    DueList list(hooks_);
    {
        Walk walk(*this);
        const std::size_t n = entries_.size();
        for (std::size_t i = 0; i < n && i < entries_.size(); ++i) {
            void* ref = entries_[i];
            if (ref == nullptr) continue;
            void* proc = hooks_.acquire(ref);
            if (proc == nullptr) {          // dead: dropped (S13)
                tombstone(i);
                continue;
            }
            ProcState* st = hooks_.state(proc);
            if (st == nullptr) {
                hooks_.drop(proc);
                return false;
            }
            const double t = st->game ? game_time : real_time;   // S7
            if (unscheduled(*st)) {         // S6: first sight schedules only
                schedule(*st, t);
                hooks_.drop(proc);
                continue;
            }
            if (due(t, st->next)) {         // S5; held strongly (S10)
                try {
                    list.due_.push_back(DueEntry{proc, st, st->priority, t});
                } catch (...) {             // std::bad_alloc: keep no handle
                    hooks_.drop(proc);
                    throw;
                }
            } else {
                hooks_.drop(proc);
            }
        }
    }
    stable_order(list.due_);                // S8
    for (std::size_t i = 0; i < list.due_.size(); ++i) {
        list.reached_ = i;
        const DueEntry d = list.due_[i];
        if (!hooks_.update(d.proc, d.state->delay)) {   // S3
            return false;                   // S11: not restamped
        }
        restamp(*d.state, d.t);             // S9
    }
    return true;
}

void ProcessTable::tombstone(std::size_t i) {
    void* ref = entries_[i];
    if (ref == nullptr) return;
    // Queued first, then the slot nulled: a push that throws
    // (std::bad_alloc) leaves the entry where it was, still owned.
    pending_.push_back(ref);
    entries_[i] = nullptr;
}

void ProcessTable::end_walk() {
    if (--walking_ != 0) return;
    // The outermost walk: erase the tombstones (no hook runs), then release
    // outside any walk. Swapped out first: a release that re-enters and
    // walks gets its own pending list.
    std::erase(entries_, nullptr);
    std::vector<void*> pending;
    pending.swap(pending_);
    for (void* ref : pending) hooks_.release(ref);
}

}  // namespace dauntless::host::timeslice
