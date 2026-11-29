// native/src/host/store_offmain.cc -- the transform store's off-main queue
// and the shared main-thread test (store_offmain.h).
#include "store_offmain.h"

#include <cstdio>
#include <mutex>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"
#include "gil_guard.h"

namespace py = pybind11;

namespace dauntless::host::store_offmain {

namespace {

enum class Kind : std::uint8_t { Position, Rotation, Free, Superseded };

struct Record {
    Kind kind;
    std::uint32_t index;
    std::uint32_t generation;
    std::array<double, 9> v;  // Position: v[0..2]; Rotation: all nine
    // The slot field's main-thread door writes when it was queued (a write
    // only; final review W-3).
    std::uint64_t seen = 0;
};

std::mutex& queue_mutex() {
    static auto* m = new std::mutex();
    return *m;
}

// Never destroyed (no teardown order); holds no Python object.
std::vector<Record>& queue() {
    static auto* q = new std::vector<Record>();
    return *q;
}

// THE SUPERSEDE RULE's counts (final review W-3): per slot index, the main
// thread's door writes to its position ([0]) and rotation ([1]), under the
// queue's mutex. Keyed by index alone: a record whose slot was freed and
// reissued is stale at the drain and skipped anyway. Never destroyed.
std::vector<std::array<std::uint64_t, 2>>& main_writes() {
    static auto* w = new std::vector<std::array<std::uint64_t, 2>>();
    return *w;
}

int field_of(Kind k) { return k == Kind::Position ? 0 : 1; }

// The count under the mutex (0 for a slot never written on the main thread).
std::uint64_t main_writes_locked(std::uint32_t index, int field) {
    const auto& w = main_writes();
    return index < w.size() ? w[index][field] : 0;
}

void push(Record r) {
    const std::lock_guard<std::mutex> lock(queue_mutex());
    if (r.kind != Kind::Free) r.seen = main_writes_locked(r.index, field_of(r.kind));
    queue().push_back(r);
}

void note_main_write(std::uint32_t index, int field) {
    const std::lock_guard<std::mutex> lock(queue_mutex());
    auto& w = main_writes();
    if (index >= w.size()) w.resize(static_cast<std::size_t>(index) + 1, {0, 0});
    ++w[index][field];
}

bool g_logged_stale = false;

// THE MAIN THREAD'S IDENT (store_offmain.h): the one captured at the
// module's init, and the TEST-ONLY override.
enum class Override { None, Ident, Never };
bool g_have_ident = false;
unsigned long g_ident = 0;
Override g_override = Override::None;
unsigned long g_override_ident = 0;

}  // namespace

int on_main_thread() {
    DAUNTLESS_REQUIRE_GIL("store_offmain::on_main_thread");
    switch (g_override) {
        case Override::Never: return 0;
        case Override::Ident:
            return PyThread_get_thread_ident() == g_override_ident ? 1 : 0;
        case Override::None: break;
    }
    if (!g_have_ident) {
        PyErr_SetString(PyExc_SystemError,
                        "store_offmain: the main thread's ident was never captured "
                        "(_dauntless_host's init)");
        return -1;
    }
    return PyThread_get_thread_ident() == g_ident ? 1 : 0;
}

void require_main(const char* door) {
    const int main = on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0)
        throw std::runtime_error(std::string(door) +
                                 ": off the main thread (the main thread)");
}

int check_main(const char* door) {
    const int main = on_main_thread();
    if (main < 0) return -1;
    if (main == 1) return 0;
    PyErr_Format(PyExc_RuntimeError, "%s: off the main thread (the main thread)", door);
    return -1;
}

void queue_position(std::uint32_t index, std::uint32_t generation, double x, double y,
                    double z) {
    push(Record{Kind::Position, index, generation, {x, y, z, 0, 0, 0, 0, 0, 0}});
}

void queue_rotation(std::uint32_t index, std::uint32_t generation,
                    const std::array<double, 9>& r) {
    push(Record{Kind::Rotation, index, generation, r});
}

void queue_free(std::uint32_t index, std::uint32_t generation) {
    push(Record{Kind::Free, index, generation, {}});
}

void note_main_position(std::uint32_t index) { note_main_write(index, 0); }

void note_main_rotation(std::uint32_t index) { note_main_write(index, 1); }

std::size_t pending() {
    const std::lock_guard<std::mutex> lock(queue_mutex());
    return queue().size();
}

namespace {

// Apply a batch taken from the queue, in order; with `writes` false only
// its frees (the clear: the writes are dropped). The number applied.
std::size_t apply(const char* door, bool writes) {
    // A store door on the main thread: the compute tripwire, as the four
    // doors' main-thread halves (a released kernel M reads and writes the
    // store).
    dauntless::combat::refuse_during_compute(door);
    std::vector<Record> batch;
    {
        const std::lock_guard<std::mutex> lock(queue_mutex());
        batch.swap(queue());
        // A write a main-thread door write to its slot field superseded
        // since it was queued never lands (W-3): dropped, not counted.
        if (writes)
            for (Record& r : batch)
                if (r.kind != Kind::Free &&
                    main_writes_locked(r.index, field_of(r.kind)) != r.seen)
                    r.kind = Kind::Superseded;
    }
    TransformStore& store = transform_store();
    std::size_t applied = 0;
    for (const Record& r : batch) {
        if (r.kind == Kind::Superseded) continue;
        if (!writes && r.kind != Kind::Free) continue;
        try {
            switch (r.kind) {
                case Kind::Position:
                    store.set_position(r.index, r.generation, r.v[0], r.v[1], r.v[2]);
                    break;
                case Kind::Rotation:
                    store.set_rotation(r.index, r.generation, r.v);
                    break;
                case Kind::Free:
                    store.free(r.index, r.generation);
                    break;
                case Kind::Superseded:
                    break;
            }
            ++applied;
        } catch (const StaleHandle& e) {
            // Its slot was freed (or recycled) before the drain: nothing to
            // write. The rest still apply.
            if (!g_logged_stale) {
                g_logged_stale = true;
                std::fprintf(stderr,
                             "[transform-store] an off-main write or free met a stale "
                             "handle at the drain and was skipped (%s); logged once\n",
                             e.what());
            }
        }
    }
    return applied;
}

}  // namespace

std::size_t drain() { return apply("transform_offmain_drain", true); }

// THE MAIN-THREAD RULE first (CPA-53; final review I1): the clear applies
// the queued frees, which are transform store writes.
void clear() {
    require_main("transform_offmain_clear");
    apply("transform_offmain_clear", false);
}

void install(py::module_& m) {
    // THE MAIN THREAD'S IDENT: threading.main_thread().ident, read ONCE here
    // (Ruling T20-3 F-7: not PyThread_get_thread_ident(), which is the main
    // thread's only when the main thread is the importer).
    {
        const py::object ident =
            py::module_::import("threading").attr("main_thread")().attr("ident");
        g_ident = PyLong_AsUnsignedLong(ident.ptr());
        if (g_ident == static_cast<unsigned long>(-1) && PyErr_Occurred())
            throw py::error_already_set();
        g_have_ident = true;
    }
    m.def("is_main_thread",
          []() {
              const int main = on_main_thread();
              if (main < 0) throw py::error_already_set();
              return main == 1;
          },
          "Whether the caller is on the main thread: THE main-thread test, the "
          "one every C writer makes first (store_offmain.h).");
    m.def("main_thread_ident",
          []() -> py::object {
              if (g_override == Override::Never) return py::int_(-1);
              return py::reinterpret_steal<py::object>(PyLong_FromUnsignedLong(
                  g_override == Override::Ident ? g_override_ident : g_ident));
          },
          "The ident the main-thread test compares with (-1: no thread).");
    m.def("test_set_main_ident",
          [](py::handle ident) {
              if (ident.is_none()) {
                  g_override = Override::None;
                  return;
              }
              if (!PyLong_CheckExact(ident.ptr()))
                  throw py::type_error("test_set_main_ident(ident: int | None)");
              const unsigned long v = PyLong_AsUnsignedLong(ident.ptr());
              if (v == static_cast<unsigned long>(-1) && PyErr_Occurred()) {
                  PyErr_Clear();  // out of range (negative): never this thread
                  g_override = Override::Never;
                  return;
              }
              g_override_ident = v;
              g_override = Override::Ident;
          },
          "TEST ONLY: name the thread with this ident the main thread (a "
          "negative int: no thread is); None restores the captured one.");
    m.def("transform_offmain_pending", []() { return pending(); },
          "The transform store's off-main records awaiting the drain "
          "(store_offmain.h; tests).");
    m.def("transform_offmain_drain",
          []() {
              const int main = on_main_thread();
              if (main < 0) throw py::error_already_set();
              if (main == 0)
                  throw std::runtime_error(
                      "transform_offmain_drain: off the main thread "
                      "(the main thread)");
              return drain();
          },
          "Apply the transform store's off-main records in order (main thread; "
          "native_combat.drain()): the number applied, a stale one skipped.");
    m.def("transform_offmain_clear", []() { clear(); },
          "Drop the transform store's off-main WRITES unapplied and apply its "
          "deferred FREES, in order, so no slot freed off the main thread is "
          "leaked (the mission swap and the per-test reset; main thread).");
}

}  // namespace dauntless::host::store_offmain
