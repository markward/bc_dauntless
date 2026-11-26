// native/src/host/offmain_queue.cc
//
// THE OFF-MAIN QUEUE: see offmain_queue.h.
#include "offmain_queue.h"

#include <array>
#include <cstdint>
#include <deque>
#include <stdexcept>
#include <utility>
#include <vector>

#include "cxx_errors.h"
#include "gil_guard.h"
#include "store_offmain.h"  // THE main-thread test

namespace py = pybind11;

namespace dauntless::host::offmain_queue {

namespace {

struct Record {
    std::uint64_t id;
    Kind kind;
    PyObject* ref;    // owned: a weak reference to the owner
    PyObject* fn;     // owned, Call only
    PyObject* arg;    // owned: Call's argument; CollOn / CollWith's value
    PyObject* label;  // owned str
    std::uint64_t seen = 0;  // CollOn / CollWith: the supersede count seen
};

std::deque<Record>& queue() {
    static auto* q = new std::deque<Record>();
    return *q;
}

std::uint64_t g_next_id = 1;
std::array<Apply, 2> g_apply{nullptr, nullptr};
std::array<ApplyValue, 5> g_apply_value{};

// THE APPLY OBSERVER (TEST ONLY): fn(label, owner) after each record the
// drain applied, or nullptr (owned).
PyObject* g_observer = nullptr;

// A typed kind's label and its site for the drain's on_error; nullptr for
// a Call (its own label, its callable's qualname).
const char* label_of(Kind k) {
    switch (k) {
        case Kind::SetContacts: return "push_set_members";
        case Kind::Findable: return "obj_id_findable";
        case Kind::CollOn: return "SetCollisionsOn";
        case Kind::CollWith: return "EnableCollisionsWith";
        case Kind::Call: break;
    }
    return nullptr;
}

const char* site_name_of(Kind k) {
    switch (k) {
        case Kind::SetContacts: return "offmain_queue.set_contacts";
        case Kind::Findable: return "offmain_queue.findable";
        case Kind::CollOn: return "offmain_queue.coll_on";
        case Kind::CollWith: return "offmain_queue.coll_with";
        case Kind::Call: break;
    }
    return nullptr;
}

void release(Record& r) {
    Py_XDECREF(r.ref);
    Py_XDECREF(r.fn);
    Py_XDECREF(r.arg);
    Py_XDECREF(r.label);
}

// Append a record; the references are taken (new ones made). 0 or -1.
int append(Kind kind, PyObject* owner, PyObject* fn, PyObject* arg, PyObject* label,
           std::uint64_t seen = 0) {
    DAUNTLESS_REQUIRE_GIL("offmain_queue::append");
    PyObject* ref = PyWeakref_NewRef(owner, nullptr);
    if (ref == nullptr) return -1;
    try {
        queue().push_back(Record{g_next_id, kind, ref, fn, arg, label, seen});
    } catch (...) {
        Py_DECREF(ref);  // nothing else was taken yet
        throw;
    }
    ++g_next_id;
    Py_XINCREF(fn);
    Py_XINCREF(arg);
    Py_INCREF(label);
    return 0;
}

// The record with `id` leaves the queue (the front, unless a nested drain
// or a clear took it already).
void take_out(std::uint64_t id) {
    auto& q = queue();
    for (auto it = q.begin(); it != q.end(); ++it) {
        if (it->id != id) continue;
        Record r = *it;
        q.erase(it);
        release(r);  // may run Python (a finalizer): the queue is consistent
        return;
    }
}

// `fn.__qualname__`, else repr(fn): a NEW str, or nullptr.
PyObject* site_of(const Record& r) {
    if (r.kind != Kind::Call) return PyUnicode_FromString(site_name_of(r.kind));
    PyObject* name = PyObject_GetAttrString(r.fn, "__qualname__");
    if (name != nullptr) return name;
    PyErr_Clear();
    return PyObject_Repr(r.fn);
}

// Apply one record to its live owner: 0, or -1 with a Python error.
// `*landed`: false when a value kind's applier dropped it (superseded).
int apply(const Record& r, PyObject* owner, bool* landed) {
    *landed = true;
    if (r.kind == Kind::Call) {
        PyObject* args[2] = {owner, r.arg};
        PyObject* out = PyObject_Vectorcall(r.fn, args, 2, nullptr);
        if (out == nullptr) return -1;
        Py_DECREF(out);
        return 0;
    }
    if (r.kind == Kind::CollOn || r.kind == Kind::CollWith) {
        const ApplyValue f = g_apply_value[static_cast<std::size_t>(r.kind)];
        if (f == nullptr) {
            PyErr_SetString(PyExc_SystemError, "offmain_queue: a kind with no applier");
            return -1;
        }
        const int rc = f(owner, r.arg, r.seen);
        if (rc < 0) return -1;
        *landed = rc != 0;
        return 0;
    }
    const Apply f = g_apply[static_cast<std::size_t>(r.kind)];
    if (f == nullptr) {
        PyErr_SetString(PyExc_SystemError, "offmain_queue: a kind with no applier");
        return -1;
    }
    return f(owner);
}

// The drain: the records present at entry, oldest first, each applied
// BEFORE it leaves. The number applied, or -1 with a Python error.
Py_ssize_t drain(PyObject* on_error) {
    DAUNTLESS_REQUIRE_GIL("offmain_queue::drain");
    auto& q = queue();
    const std::size_t n = q.size();
    Py_ssize_t applied = 0;
    for (std::size_t i = 0; i < n; ++i) {
        if (q.empty()) break;
        // A copy holding its own references: the apply may run Python,
        // which may drain or clear the queue (never a reference into it
        // across such a call).
        Record r = q.front();
        Py_INCREF(r.ref);
        Py_XINCREF(r.fn);
        Py_XINCREF(r.arg);
        Py_INCREF(r.label);
        PyObject* owner = PyWeakref_GetObject(r.ref);  // borrowed; None: gone
        int rc = 0;
        if (owner == nullptr) {
            rc = -1;
        } else if (owner != Py_None) {
            Py_INCREF(owner);
            bool landed = true;
            rc = apply(r, owner, &landed);
            if (rc == 0 && g_observer != nullptr) {
                // THE APPLY OBSERVER (TEST ONLY), before the record leaves:
                // (label, owner, landed) -- landed False for a value kind's
                // record its applier dropped (superseded; fix round 1,
                // reviews X M-2 / Y m-5).
                PyObject* obs = Py_NewRef(g_observer);
                PyObject* args[3] = {r.label, owner, landed ? Py_True : Py_False};
                PyObject* out = PyObject_Vectorcall(obs, args, 3, nullptr);
                Py_DECREF(obs);
                if (out == nullptr) rc = -1;
                Py_XDECREF(out);
            }
            // The owner's last reference may go here, running a finalizer:
            // any error it sees must not be the apply's.
            PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
            if (rc < 0) PyErr_Fetch(&t, &v, &tb);
            Py_DECREF(owner);
            if (rc < 0) PyErr_Restore(t, v, tb);
            if (rc == 0) ++applied;
        }
        if (rc < 0 && PyErr_ExceptionMatches(PyExc_Exception)) {
            // Reported, and the drain carries on (the queued push's own
            // rule: it ran inside a __del__, where Python reports and
            // carries on).
            PyObject *t, *v, *tb;
            PyErr_Fetch(&t, &v, &tb);
            PyErr_NormalizeException(&t, &v, &tb);
            if (tb != nullptr) PyException_SetTraceback(v, tb);
            PyObject* site = site_of(r);
            PyObject* out = nullptr;
            if (site != nullptr) {
                PyObject* args[3] = {site, r.label, v};
                out = PyObject_Vectorcall(on_error, args, 3, nullptr);
                Py_DECREF(site);
            }
            Py_XDECREF(t);
            Py_XDECREF(v);
            Py_XDECREF(tb);
            rc = out == nullptr ? -1 : 0;
            Py_XDECREF(out);
        }
        PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
        if (rc < 0) PyErr_Fetch(&t, &v, &tb);
        take_out(r.id);
        release(r);
        if (rc < 0) {
            PyErr_Restore(t, v, tb);
            return -1;
        }
    }
    return applied;
}

void clear() {
    DAUNTLESS_REQUIRE_GIL("offmain_queue::clear");
    auto& q = queue();
    while (!q.empty()) {
        Record r = q.front();
        q.pop_front();
        release(r);
    }
}

py::list pending() {
    // CPA-66: the records' references are taken out of the queue FIRST
    // (no Python runs, no allocation of a Python object), then the answer
    // is built: building it allocates, a collection may run there, and its
    // Python may append to (or drain, or clear) the queue -- never the
    // records this read began with.
    std::vector<std::pair<PyObject*, PyObject*>> taken;
    taken.reserve(queue().size());
    for (const Record& r : queue()) {
        Py_INCREF(r.ref);
        Py_INCREF(r.label);
        taken.emplace_back(r.ref, r.label);
    }
    struct Release {
        std::vector<std::pair<PyObject*, PyObject*>>& t;
        ~Release() {
            for (auto& [ref, label] : t) {
                Py_XDECREF(ref);
                Py_XDECREF(label);
            }
        }
    } release_all{taken};
    py::list out;
    for (auto& [ref, label] : taken) {
        PyObject* owner = PyWeakref_GetObject(ref);  // borrowed; None: gone
        if (owner == nullptr) throw py::error_already_set();
        py::object o = py::reinterpret_borrow<py::object>(owner);
        out.append(py::make_tuple(o, py::reinterpret_borrow<py::object>(label)));
    }
    return out;
}

void defer_call_binding(py::handle owner, py::handle fn, py::handle arg, py::handle label) {
    if (!PyUnicode_Check(label.ptr()))
        throw py::type_error("offmain_defer_call(owner, fn, arg, label: str)");
    if (append(Kind::Call, owner.ptr(), fn.ptr(), arg.ptr(), label.ptr()) < 0)
        throw py::error_already_set();
}

}  // namespace

void set_apply(Kind kind, Apply apply) {
    g_apply.at(static_cast<std::size_t>(kind)) = apply;
}

void set_apply_value(Kind kind, ApplyValue apply) {
    g_apply_value.at(static_cast<std::size_t>(kind)) = apply;
}

int push(Kind kind, PyObject* owner) {
    // The owner-only typed kinds: a Call has its own label and callable
    // (defer_call), a value kind its value (push_value).
    if (kind != Kind::SetContacts && kind != Kind::Findable) {
        PyErr_SetString(PyExc_SystemError, "offmain_queue::push: not a typed kind");
        return -1;
    }
    PyObject* label = PyUnicode_FromString(label_of(kind));
    if (label == nullptr) return -1;
    const int rc = append(kind, owner, nullptr, nullptr, label);
    Py_DECREF(label);
    return rc;
}

int push_value(Kind kind, PyObject* owner, PyObject* value, std::uint64_t seen) {
    // A C-API entry: no C++ exception crosses it (the as_c rule).
    try {
        if (kind != Kind::CollOn && kind != Kind::CollWith) {
            PyErr_SetString(PyExc_SystemError, "offmain_queue::push_value: not a value kind");
            return -1;
        }
        PyObject* label = PyUnicode_FromString(label_of(kind));
        if (label == nullptr) return -1;
        const int rc = append(kind, owner, nullptr, value, label, seen);
        Py_DECREF(label);
        return rc;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int defer_call(PyObject* owner, PyObject* fn, PyObject* arg, const char* label) {
    // A C-API entry: no C++ exception crosses it (the as_c rule; fix round
    // 1, review X m-8).
    try {
        PyObject* l = PyUnicode_FromString(label);
        if (l == nullptr) return -1;
        const int rc = append(Kind::Call, owner, fn, arg, l);
        Py_DECREF(l);
        return rc;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

bool nonempty() { return !queue().empty(); }

Py_ssize_t drain_records(PyObject* on_error) { return drain(on_error); }

void clear_records() { clear(); }

void install(py::module_& m) {
    m.def("offmain_pending", &pending,
          "The off-main queue's records, in recorded order: (owner, or None "
          "once it was collected, label) (offmain_queue.h).");
    m.def("offmain_queue_size", []() { return queue().size(); },
          "The off-main queue's records awaiting the drain.");
    m.def("offmain_queue_drain",
          [](py::handle on_error) {
              store_offmain::require_main("offmain_queue_drain");
              const Py_ssize_t n = drain(on_error.ptr());
              if (n < 0) throw py::error_already_set();
              return n;
          },
          "Apply the off-main queue in recorded order (main thread; "
          "native_combat.drain): the records applied. A record whose apply "
          "raises an Exception calls on_error(site, label, exception) and "
          "the drain carries on.");
    m.def("offmain_queue_clear", &clear,
          "Drop the off-main queue's records unapplied (forget_rows; tests).");
    m.def("offmain_defer_call", &defer_call_binding,
          "Record fn(owner, arg) for the main thread's drain, the owner held "
          "weakly (a collected owner's call is skipped).");
    m.def("set_index_defer_contacts",
          [](py::handle set) {
              if (push(Kind::SetContacts, set.ptr()) < 0) throw py::error_already_set();
          },
          "Record the Set row's contact ids for the main thread's drain (an "
          "off-main door or hide wrote none: set_index's DEFERRED).");
    m.def("test_offmain_enqueue", &defer_call_binding,
          "TEST ONLY: a Call record fn(owner, arg) under `label`, from any "
          "thread (the damage entries' kind).");
    m.def("offmain_set_apply_observer",
          [](py::handle fn) -> py::object {
              store_offmain::require_main("offmain_set_apply_observer");
              PyObject* old = g_observer;
              g_observer = fn.is_none() ? nullptr : Py_NewRef(fn.ptr());
              if (old == nullptr) return py::none();
              return py::reinterpret_steal<py::object>(old);
          },
          py::arg("fn") = py::none(),
          "TEST ONLY: fn(label, owner, landed) after each record the drain "
          "applies, before it leaves the queue; landed False for a record "
          "its applier dropped as superseded (None: off). The main thread "
          "first. Returns the observer it replaced.");
}

}  // namespace dauntless::host::offmain_queue
