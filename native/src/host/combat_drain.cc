// native/src/host/combat_drain.cc
//
// THE DRAIN: see combat_drain.h.
#include "combat_drain.h"

#include <Python.h>

#include <array>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <vector>

#include <pybind11/pybind11.h>

#include "callout.h"
#include "cxx_errors.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "native_base.h"
#include "offmain_queue.h"
#include "part_slots.h"
#include "proximity_pass.h"
#include "set_index.h"
#include "store_offmain.h"
#include "row_register.h"
#include "dev_log.h"

namespace dauntless::host::combat_drain {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace kd = dauntless::host::kernel_drivers;
namespace ks = dauntless::host::kernel_session;
namespace nb = dauntless::host::native_base;
namespace so = dauntless::host::store_offmain;

using pyhelp::call;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;


// THE BOUND (F-8) and its TEST-ONLY override.
constexpr std::int64_t kPendingFreesWarn = 10000;
std::optional<std::int64_t> g_warn_override;

std::int64_t bound() { return g_warn_override ? *g_warn_override : kPendingFreesWarn; }

// test_drain_sites(): the drains entered at each site.
std::array<std::int64_t, static_cast<std::size_t>(Site::kCount)> g_sites{};
constexpr const char* kSiteNames[] = {"binding", "k1_entry", "k2", "k0", "k3"};
static_assert(sizeof(kSiteNames) / sizeof(kSiteNames[0]) ==
              static_cast<std::size_t>(Site::kCount));

// THE MAIN-THREAD RULE's refusal (the deleted Python refusal's text).
void main_only(const char* door) {
    const int main = so::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "%s: off the main thread (the main thread only); nothing was written",
                     door);
        throw py::error_already_set();
    }
}

// _warn_pending_frees(count): THE ONCE TABLE's log_once("pending_frees",
// <the line>) (dev_log.h; T20 slice 20-Z); an Exception swallowed (the deleted `except
// Exception: pass`), any other raise propagated.
void warn_pending_frees(std::size_t count) {
    PyObject* key = PyUnicode_FromString("pending_frees");
    PyObject* msg = key == nullptr
                        ? nullptr
                        : PyUnicode_FromFormat(
                              "%zu mirror frees pending, more than %lld: nothing has "
                              "drained them (no tick ran?)",
                              count, static_cast<long long>(bound()));
    const int rc = msg == nullptr ? -1 : dauntless::host::dev_log::log_once(key, msg);
    Py_XDECREF(key);
    Py_XDECREF(msg);
    if (rc == 0) return;
    if (PyErr_ExceptionMatches(PyExc_Exception)) {
        PyErr_Clear();
        return;
    }
    throw py::error_already_set();
}

// The entry's transform slot freed: transform_free's body (off the main
// thread it is queued, store_offmain.h; on it, the compute tripwire, then
// the store's free). An Exception swallowed: a store reset (tests) or
// interpreter teardown can invalidate the handle first (the deleted
// _apply_free's `except Exception: pass`); any other Python error (a
// BaseException, reachable only through the main-thread test's own error)
// propagates, as there (fix round 1, review X m-7). A C++ exception is an
// Exception at the binding.
void free_slot(const nb::PendingFree& e) {
    if (e.xi < 0) return;
    constexpr std::int64_t kMax = std::numeric_limits<std::uint32_t>::max();
    try {
        if (e.xi > kMax || e.xg < 0 || e.xg > kMax)
            throw std::out_of_range("transform_free: a handle out of range");
        const auto i = static_cast<std::uint32_t>(e.xi);
        const auto g = static_cast<std::uint32_t>(e.xg);
        const int main = so::on_main_thread();
        if (main < 0) throw py::error_already_set();
        if (main == 0) {
            so::queue_free(i, g);
            return;
        }
        cb::refuse_during_compute("transform_free");
        dauntless::transform_store().free(i, g);
    } catch (py::error_already_set& x) {
        if (!x.matches(PyExc_Exception)) throw;
    } catch (...) {
    }
}

// The deleted _apply_free(h, slot): the slot, then the part state's forget
// (C, not swallowed), then the row's unregister (an Exception swallowed: a
// combat_clear may have freed it).
void apply_free(const nb::PendingFree& e) {
    free_slot(e);
    if (e.h < 0) return;
    dauntless::host::part_slots::forget(e.h);
    try {
        unregister_row(e.h);
    } catch (py::error_already_set& x) {
        if (!x.matches(PyExc_Exception)) throw;
    } catch (...) {
        // A C++ exception is a Python Exception at the binding (the
        // mirror's stale-handle refusal, the compute tripwire).
    }
}

// The deleted _apply_batch(frees, rows): in order; an entry that raises is
// consumed, the later ones go back in front of the list, in order, and the
// raise propagates (as a Python error). `rows` false: the slots only.
void apply_batch(const std::vector<nb::PendingFree>& batch, bool rows) {
    for (std::size_t i = 0; i < batch.size(); ++i) {
        const nb::PendingFree e = batch[i];  // a copy: Python runs below
        try {
            if (rows)
                apply_free(e);
            else
                free_slot(e);
        } catch (...) {
            nb::requeue_frees(batch, i + 1);
            ks::rethrow_as_python();
        }
        if (rows) nb::count_applied();
    }
}

// The deleted _session_open(): `available() and (K0 open or K1's depth or
// K2 open or K3 open)`, the availability THE LIVE FLAG (row_register.h;
// T20 slice 20-Z, decision Z-3).
bool session_open() {
    if (!dauntless::host::row_register::live()) return false;
    return dauntless::host::kbind::k0_open() || cb::k1_kernel().depth() != 0 ||
           dauntless::host::kbind::k2_open() || dauntless::host::kbind::k3_open();
}

// The tick boundary's skipped drain, logged once with the four values.
void log_boundary_session() {
    Ref key = own(PyUnicode_FromString("boundary_session"));
    Ref msg = own(PyUnicode_FromFormat(
        "a drain at the tick boundary was skipped: a kernel session is still "
        "open (K0 %d, K1 depth %zu, K2 %d, K3 %d); frees and queued pushes "
        "wait until it closes",
        dauntless::host::kbind::k0_open() ? 1 : 0, cb::k1_kernel().depth(),
        dauntless::host::kbind::k2_open() ? 1 : 0, dauntless::host::kbind::k3_open() ? 1 : 0));
    if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
}

// THE DRAIN's report of a queued record whose apply raised (the deleted
// native_combat._queued_push_raised, statement for statement; T20 slice
// 20-Z): site = (site_name, label); if THE ONCE TABLE does not hold it, one
// line through log_once, then `traceback.print_exception(e,
// file=sys.stderr)`. Once per site.
PyObject* queued_push_raised(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "queued_push_raised(site_name, label, e)");
        return nullptr;
    }
    Ref site = own(PyTuple_Pack(2, args[0], args[1]));
    const int seen = dauntless::host::dev_log::logged(site.p);
    if (seen < 0) throw py::error_already_set();
    if (seen) Py_RETURN_NONE;
    Ref msg = own(PyUnicode_FromFormat(
        "a queued push (%S, %S) raised at the drain: %R; the drain carries on", args[0],
        args[1], args[2]));
    if (dauntless::host::dev_log::log_once(site.p, msg.p) < 0) throw py::error_already_set();
    Ref tb = own(PyImport_ImportModule("traceback"));
    Ref print = own(PyObject_GetAttrString(tb.p, "print_exception"));
    PyObject* err = PySys_GetObject("stderr");  // borrowed
    if (err == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "lost sys.stderr");
        throw py::error_already_set();
    }
    Ref file = ks::borrow(err);
    Ref kw = own(PyDict_New());
    if (PyDict_SetItemString(kw.p, "file", file.p) < 0) throw py::error_already_set();
    Ref a = own(PyTuple_Pack(1, args[2]));
    own(PyObject_Call(print.p, a.p, kw.p));
    Py_RETURN_NONE;
}

PyMethodDef g_raised_def = {
    "queued_push_raised", cxx_errors::meth<&queued_push_raised>(), METH_FASTCALL,
    "THE DRAIN's report of a queued record whose apply raised: one line and the "
    "traceback, once per site (combat_drain.h)."};

void drain_body(bool boundary) {
    // 2: the off-main records of the store, the set order and the
    // proximity retrigger, before any early out.
    so::drain();
    if (dauntless::host::set_index::offmain_drain() < 0) throw py::error_already_set();
    if (dauntless::host::proxpass::offmain_drain() < 0) throw py::error_already_set();
    // 3
    if (!(dauntless::host::offmain_queue::nonempty() || nb::any_pending_free())) return;
    // 4
    if (session_open()) {
        if (boundary) log_boundary_session();
        return;
    }
    if (Ref f = kd::armed(kd::Hook::DrainApplied); f.p != nullptr) call(f.p, {});
    // 5: THE FREES, batch after batch.
    std::vector<nb::PendingFree> batch;
    for (;;) {
        nb::take_frees(batch);
        if (batch.empty()) break;
        if (static_cast<std::int64_t>(batch.size()) > bound()) warn_pending_frees(batch.size());
        apply_batch(batch, true);
    }
    nb::recycle_frees(batch);
    // 6: THE OFF-MAIN QUEUE, a record's raise reported (queued_push_raised).
    // Retry-safe (the event_bus add_event shape; 20-Z review X m-3): a
    // failed creation leaves the slot empty for the next drain, never a
    // null with no error set for every later one.
    static PyObject* on_error = nullptr;
    if (on_error == nullptr) on_error = PyCFunction_New(&g_raised_def, nullptr);
    if (on_error == nullptr) throw py::error_already_set();
    if (dauntless::host::offmain_queue::drain_records(on_error) < 0)
        throw py::error_already_set();
}

// THE BINDINGS' argument reads: an int (operator.index), or None as -1.
std::int64_t as_handle(PyObject* o) {
    if (o == Py_None) return -1;
    Ref i = own(PyNumber_Index(o));
    const long long v = PyLong_AsLongLong(i.p);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return static_cast<std::int64_t>(v);
}

void defer_free_or_throw(std::int64_t h, std::int64_t xi, std::int64_t xg) {
    if (defer_free(h, xi, xg) < 0) throw py::error_already_set();
}

py::list pending_frees() {
    // CPA-66: the list copied first; building the answer allocates (a
    // collection may run, recording more), and get_store() is Python.
    const std::vector<nb::PendingFree> copy = nb::copy_frees();
    py::object store;
    py::list out;
    for (const nb::PendingFree& e : copy) {
        py::object row = e.h < 0 ? py::object(py::none()) : py::object(py::int_(e.h));
        py::object slot = py::none();
        if (e.xi >= 0) {
            if (!store)
                store = py::reinterpret_steal<py::object>(
                    own(co::call_mod("engine.appc.transform_store", "get_store", {})).release());
            slot = py::make_tuple(store, py::make_tuple(e.xi, e.xg));
        }
        out.append(py::make_tuple(row, slot));
    }
    return out;
}

void discard_pending_rows() {
    main_only("combat_discard_pending_rows");
    dauntless::host::offmain_queue::clear_records();
    std::vector<nb::PendingFree> batch;
    for (;;) {
        nb::take_frees(batch);
        if (batch.empty()) break;
        apply_batch(batch, false);
    }
    nb::recycle_frees(batch);
}

py::dict drain_sites() {
    // The counters copied before any Python object is made (CPA-66).
    const auto sites = g_sites;
    py::dict d;
    for (std::size_t i = 0; i < sites.size(); ++i) d[kSiteNames[i]] = sites[i];
    return d;
}

}  // namespace

void drain(Site site, bool boundary) {
    ++g_sites[static_cast<std::size_t>(site)];
    // 1: off the main thread nothing (no raise).
    const int main = so::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0) return;
    try {
        drain_body(boundary);
    } catch (py::error_already_set&) {
        throw;
    } catch (...) {
        ks::rethrow_as_python();
    }
}

int defer_free(std::int64_t h, std::int64_t xi, std::int64_t xg) {
    // A C entry: no C++ exception crosses it (the as_c rule).
    try {
        nb::record_free(h < 0 ? -1 : h, xi < 0 ? -1 : xi, xi < 0 ? -1 : xg);
        const std::size_t n = nb::pending_free_count();
        if (static_cast<std::int64_t>(n) > bound()) warn_pending_frees(n);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

void install(py::module_& m) {
    m.attr("PENDING_FREES_WARN") = kPendingFreesWarn;
    m.def("combat_drain",
          [](bool boundary) { drain(Site::Binding, boundary); },
          py::arg("boundary") = false,
          "THE DRAIN (combat_drain.h; native_combat.drain is this): the "
          "off-main records, then every recorded free, then THE OFF-MAIN "
          "QUEUE, in recorded order, on the main thread; nothing off it, "
          "nothing while a kernel session is open (logged once at a tick "
          "boundary: `boundary`).");
    m.def("combat_defer_free",
          [](py::object h, py::object xform) {
              std::int64_t xi = -1, xg = -1;
              if (!xform.is_none()) {
                  Ref t = own(PySequence_Tuple(xform.ptr()));
                  if (PyTuple_GET_SIZE(t.p) != 2)
                      throw py::type_error(
                          "combat_defer_free(): xform is (index, generation)");
                  xi = as_handle(PyTuple_GET_ITEM(t.p, 0));
                  xg = as_handle(PyTuple_GET_ITEM(t.p, 1));
              }
              defer_free_or_throw(as_handle(h.ptr()), xi, xg);
          },
          py::arg("h") = py::none(), py::arg("xform") = py::none(),
          "Record a free (native_combat.defer_free is this): row `h` and/or "
          "transform slot `xform` = (index, generation), applied by the next "
          "drain; past PENDING_FREES_WARN pending, one line.");
    m.def("combat_unregister_handle",
          [](py::object h) { defer_free_or_throw(as_handle(h.ptr()), -1, -1); },
          py::arg("h"),
          "Record the free of row `h` (native_combat.unregister_handle is "
          "this): a replaced Profile row, which has no object to record it.");
    m.def("combat_pending_frees", &pending_frees,
          "(row handle or None, (store, (index, generation)) or None) per "
          "pending free, in recorded order (native_combat.pending_frees is "
          "this).");
    m.def("combat_discard_pending_rows", &discard_pending_rows,
          "forget_rows: THE OFF-MAIN QUEUE dropped unapplied, and every "
          "recorded free's transform slot freed, its row free dropped (the "
          "mirror was rebuilt). Main thread only.");
    m.def("test_set_pending_frees_warn",
          [](py::object n) {
              main_only("test_set_pending_frees_warn");
              if (n.is_none())
                  g_warn_override.reset();
              else
                  g_warn_override = as_handle(n.ptr());
          },
          py::arg("n"),
          "TEST ONLY: THE BOUND (PENDING_FREES_WARN) moved to `n`; None "
          "restores it. Main thread only.");
    m.def("test_drain_sites", &drain_sites,
          "TEST ONLY: the drains entered at each site since the process "
          "started: {\"binding\", \"k1_entry\", \"k2\", \"k0\", \"k3\"}.");
}

}  // namespace dauntless::host::combat_drain
