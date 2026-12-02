// native/src/host/proximity_query_bindings.cc -- see
// proximity_query_bindings.h.
//
// The proximity query family, moved out of host_bindings.cc unchanged (C
// runtime phase 2 hygiene, Task 3 slice 3.9): THE PROXIMITY REPORT
// (proxpass::report_released) and GetNearObjects' cached query
// (`proxnear`), with the latter's four registrations (install, called at
// their old place in PYBIND11_MODULE). Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not.
#include "proximity_query_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <iterator>
#include <new>
#include <stdexcept>
#include <string>
#include <vector>

#include "app_rows.h"              // stale_handle_error, set_stale_from_pending
#include "avoid.h"                 // the avoidance scan's radius readers
#include "cxx_errors.h"            // THE GUARD: every raw entry registered through it
#include "compute_release.h"       // released_compute (THE COMPUTE RELEASE)
#include "instance_dict.h"         // k0_dict_of, type_tag
#include "proximity_pass.h"        // proxpass::report_released
#include "pyhelp.h"                // K0_INLINE
#include "dauntless/transform_store.h"

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

// THE PROXIMITY REPORT (Stage 11+12 Task B3, spec 2026-11-20 §5.2 B3;
// proximity_pass.h "THE REPORT"): the pass's table is C++ arrays the pass
// holds a reference to for its length, so the store's report over them is
// one released compute at ProxReport (timer 13, prox.compute). The pass is
// a plain C-API function (proximity_pass.cc), not a pybind binding, so a
// throw is translated here, after the release re-acquired the GIL as it
// unwound: false with a Python error set. (Declared in proximity_pass.h.)
namespace dauntless::host::proxpass {
bool report_released(const std::uint32_t* anchors, const std::uint32_t* objects,
                     const double* r2, const std::uint8_t* want, std::size_t n,
                     std::size_t start, std::vector<std::uint32_t>& out) {
    try {
        released_compute(ComputeSite::ProxReport, [&] {
            return dauntless::transform_store().proximity_report(
                anchors, objects, r2, want, n, start, out);
        });
        return true;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
    }
    return false;
}
}  // namespace dauntless::host::proxpass

namespace {

using dauntless::host::k0_dict_of;

}  // namespace

// ── GetNearObjects' cached query (engine/appc/planet.py) ────────────────────
// prox_near(cand, px, py, pz, r) is ProximityManager._near_objects_cached in
// one call, the same objects in the same order as a _ProximityIteration:
//   1. A radius per store-backed entry (`_size`): the engine's state
//      GetRadius returns, the guarded `_radius * _scale` -- from the Object
//      row through its handle (owned since Stage 7b Task 3; a row-less
//      object's dict floats) for a type the per-call TypeMemo found plain
//      (fast_radius, avoid::row_radius_dict), else avoid::read_radius;
//      planet._size(obj) is called only for an entry whose state is not
//      read here (not a plain float, no such field). No GetRadius is checked for a Python
//      override or patch (Stage 4b, spec 2026-11-15 §2.5; the Appc
//      contract, our design); the one engine override, ProximityCheck's,
//      never reaches a query (_build_cand skips checks). Read on every
//      query, never kept (a SetRadius / SetScale bumps no generation).
//   2. The kernel's own compare (TransformStore::near_indices_sized, built
//      with -ffp-contract=off) on the cache's `packed` handles, in place.
//   3. `_reports` per hit: physics, else participation (radius > 0) by the
//      same rule as step 1, else planet._radius_participates(obj); the
//      dup_of twin rule for a manager entry.
//   4. Unstored entries: `_reports`, then planet._unstored_reaches.
//   5. The two ascending index lists merged (sorted(keep + more)).
// Python runs in the order the Python path runs it. The cache's lists are
// held for the call; every item is re-read by index (bounds-checked) after
// any Python call, and an object is held while Python runs. A stale handle
// raises transform_store.StaleHandleError(what) from RuntimeError(what), as
// NativeTransformStore.near_indices_sized does; a point coordinate float()
// rejects with TypeError does too (that wrapper's float(x)).
namespace {
namespace proxnear {

struct Host {
    PyObject *s_objs, *s_is_set, *s_physics, *s_dup_of, *s_packed, *s_packed_pos,
        *s_unstored_pos;
    PyObject *s_size, *s_participates, *s_unstored_reaches, *s_iteration;
    // The radius type check is avoid's (avoid::type_reads_row_radius): ONE
    // captured descriptor pair for both hosts (Stage 7b Task 4).
    PyObject* planet;        // engine.appc.planet
};

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        p->s_objs = avoid::intern("objs");
        p->s_is_set = avoid::intern("is_set");
        p->s_physics = avoid::intern("physics");
        p->s_dup_of = avoid::intern("dup_of");
        p->s_packed = avoid::intern("packed");
        p->s_packed_pos = avoid::intern("packed_pos");
        p->s_unstored_pos = avoid::intern("unstored_pos");
        p->s_size = avoid::intern("_size");
        p->s_participates = avoid::intern("_radius_participates");
        p->s_unstored_reaches = avoid::intern("_unstored_reaches");
        p->s_iteration = avoid::intern("_ProximityIteration");
        p->planet = PyImport_ImportModule("engine.appc.planet");
        if (p->planet == nullptr) throw py::error_already_set();
        // Fetched now, as before it moved to app_rows.h.
        if (dauntless::host::stale_handle_error() == nullptr)
            throw py::error_already_set();
        return p;
    }();
    return *h;
}

using avoid::own;

// The cache's lists, held for the call.
struct Cand {
    py::object objs, is_set, physics, dup_of, packed_pos, unstored_pos;
};

PyObject* list_attr(PyObject* cand, PyObject* name) {
    PyObject* v = PyObject_GetAttr(cand, name);
    if (v == nullptr) throw py::error_already_set();
    if (!PyList_Check(v)) {
        Py_DECREF(v);
        PyErr_Format(PyExc_TypeError, "prox_near: cand.%U is not a list", name);
        throw py::error_already_set();
    }
    return v;
}

// `list[i]` as Python indexes it (i >= 0 here): borrowed, IndexError past the
// end. Re-read after any Python call rather than held across it. Fields are
// read directly: CPython's static-inline accessors are calls at -O0.
K0_INLINE PyObject* at(const py::object& list, Py_ssize_t i) {
    auto* l = reinterpret_cast<PyListObject*>(list.ptr());
    if (i < 0 || i >= l->ob_base.ob_size) {
        PyErr_SetString(PyExc_IndexError, "list index out of range");
        throw py::error_already_set();
    }
    return l->ob_item[i];
}

K0_INLINE Py_ssize_t index_at(const py::object& list, Py_ssize_t i) {
    PyObject* o = at(list, i);
    const Py_ssize_t v = o->ob_type == &PyLong_Type ? PyLong_AsSsize_t(o)
                                                    : PyNumber_AsSsize_t(o, PyExc_IndexError);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

bool truth_at(const py::object& list, Py_ssize_t i) {
    return avoid::truth(at(list, i));
}

// The type half of the fast read, remembered for the call per type and
// re-decided when the type's version tag moves (any attribute of it or of a
// base set or deleted). `fast`: its `__dict__` is the instance slot
// (typefacts::plain_dict), `__getattribute__` is object's, and `_radius` /
// `_scale` resolve to the descriptors avoid's host captured from
// ObjectClass, which it found to be the OwnedScalar (the ONE check,
// avoid::type_reads_row_radius, Stage 7b Task 4). Then `obj._radius` is the
// Object row's value (avoid::row_radius_dict: the OwnedScalar's read, in C),
// and anything that read leaves to the descriptor goes to the generic read.
// Class-layout facts (our design), never a check of a Python override of
// GetRadius.
struct TypeMemo {
    const Host* host = &proxnear::host();
    PyTypeObject* type = nullptr;
    unsigned int tag = 0;
    bool fast = false;
};

// How many radius reads the memo's fast verdict served (fast_radius past
// its `m.fast` test). TEST ONLY (_test_prox_memo_hits): proof that a type
// with no version tag never uses the memo (tests/unit/test_type_tag.py).
std::uint64_t g_memo_fast_hits = 0;

void decide(PyTypeObject* t, unsigned int tag, TypeMemo& m) {
    // The verdict first: it can throw (avoid's Host first-use init, the
    // typefacts probe class), and a throw must leave the memo naming the
    // type it last DECIDED, never this type with the previous verdict
    // (Stage 7b Task 4 review N2; RadiusMemo's order). The memo is per
    // call and a throw ends the call, so this is order only today.
    const bool fast = avoid::type_reads_row_radius(t);
    m.type = t;
    m.tag = tag;
    m.fast = fast;
}

// ObjectClass.GetRadius's body read from the Object row (or a row-less
// object's dict): true with `out` set, false (no error) when the generic
// path must decide. No Python runs once the type is decided.
K0_INLINE bool fast_radius(PyObject* o, TypeMemo& m, double& out) {
    PyTypeObject* t = o->ob_type;
    const unsigned int tag = dauntless::host::type_tag(t);  // instance_dict.h
    if (tag == 0) return false;  // no tag: the memo never applies (generic read)
    if (t != m.type || tag != m.tag) {
        // decide() may build typefacts' first-use probe class, which can run
        // arbitrary code: hold `o` (borrowed from the caller's list) across
        // it.
        Py_INCREF(o);
        try {
            decide(t, tag, m);
        } catch (...) {
            Py_DECREF(o);
            throw;
        }
        Py_DECREF(o);
    }
    if (!m.fast) return false;
    ++g_memo_fast_hits;
    return avoid::row_radius_dict(o, k0_dict_of(o), out);
}

PyObject* call_planet(PyObject* name, PyObject* o) {
    py::object fn = own(PyObject_GetAttr(host().planet, name));
    return PyObject_CallOneArg(fn.ptr(), o);
}

// planet._size(obj).
double size_of(PyObject* o, TypeMemo& m) {
    double v;
    if (fast_radius(o, m, v)) return v;
    py::object keep = py::reinterpret_borrow<py::object>(o);
    if (avoid::read_radius(o, v)) return v;
    py::object r = own(call_planet(host().s_size, o));
    v = PyFloat_AsDouble(r.ptr());
    if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// planet._radius_participates(obj).
bool participates(PyObject* o, TypeMemo& m) {
    double v;
    if (fast_radius(o, m, v)) return v > 0.0;
    py::object keep = py::reinterpret_borrow<py::object>(o);
    if (avoid::read_radius(o, v)) return v > 0.0;
    py::object r = own(call_planet(host().s_participates, o));
    return avoid::truth(r.ptr());
}

// planet._reports(cand, i).
bool reports(const Cand& c, Py_ssize_t i, TypeMemo& m) {
    if (truth_at(c.is_set, i)) return truth_at(c.physics, i) || participates(at(c.objs, i), m);
    const Py_ssize_t d = index_at(c.dup_of, i);
    return d < 0 || !(truth_at(c.physics, d) || participates(at(c.objs, d), m));
}

// float(o), as NativeTransformStore.near_indices_sized takes it.
double coordinate(PyObject* o) {
    if (PyFloat_CheckExact(o)) return PyFloat_AS_DOUBLE(o);
    PyObject* f = PyNumber_Float(o);
    if (f == nullptr) throw py::error_already_set();
    const double v = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return v;
}

// StaleHandleError(msg) from <the pending exception>: the store wrapper's
// `raise StaleHandleError(str(exc)) from exc` (app_rows.h), thrown.
void raise_stale_from_pending() {
    dauntless::host::set_stale_from_pending();
    throw py::error_already_set();
}

// Step 2: the hit positions (ascending) of `packed` within reach.
void compare(PyObject* packed, const std::vector<double>& radii, PyObject* const* xyz,
             double r, std::vector<std::uint32_t>& hits) {
    double p[3];
    for (int k = 0; k < 3; ++k) {
        try {
            p[k] = coordinate(xyz[k]);
        } catch (py::error_already_set& e) {
            e.restore();
            if (PyErr_ExceptionMatches(PyExc_TypeError)) raise_stale_from_pending();
            throw py::error_already_set();
        }
    }
    Py_buffer view;
    if (PyObject_GetBuffer(packed, &view, PyBUF_FORMAT | PyBUF_ND) != 0)
        throw py::error_already_set();
    const bool flat = view.itemsize == sizeof(std::uint32_t) && view.ndim == 1 &&
                      view.shape[0] % 2 == 0;
    const std::size_t n = flat ? static_cast<std::size_t>(view.shape[0]) / 2 : 0;
    if (!flat || n != radii.size()) {
        PyBuffer_Release(&view);
        PyErr_SetString(PyExc_ValueError,
                        !flat ? "handles: flat uint32 (index, generation) pairs"
                              : "radii: one per handle pair");
        throw py::error_already_set();
    }
    std::string stale;
    try {
        dauntless::transform_store().near_indices_sized(
            static_cast<const std::uint32_t*>(view.buf), n, radii.data(), p, r, hits);
    } catch (const dauntless::StaleHandle& e) {
        stale = e.what();
    } catch (...) {
        PyBuffer_Release(&view);
        throw;
    }
    PyBuffer_Release(&view);
    if (!stale.empty()) {
        PyErr_SetString(PyExc_RuntimeError, stale.c_str());
        raise_stale_from_pending();
    }
}

PyObject* near(PyObject* cand_obj, PyObject* const* xyz, PyObject* r_obj) {
    auto& h = host();
    const double r = PyFloat_AsDouble(r_obj);
    if (r == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    Cand c;
    c.objs = own(list_attr(cand_obj, h.s_objs));
    c.is_set = own(list_attr(cand_obj, h.s_is_set));
    c.physics = own(list_attr(cand_obj, h.s_physics));
    c.dup_of = own(list_attr(cand_obj, h.s_dup_of));
    c.packed_pos = own(list_attr(cand_obj, h.s_packed_pos));
    c.unstored_pos = own(list_attr(cand_obj, h.s_unstored_pos));

    py::object packed = own(PyObject_GetAttr(cand_obj, h.s_packed));

    TypeMemo memo;
    std::vector<Py_ssize_t> keep;
    if (avoid::truth(packed.ptr())) {  // `if cand.packed:`
        std::vector<double> radii;
        radii.reserve(static_cast<std::size_t>(PyList_GET_SIZE(c.packed_pos.ptr())));
        for (Py_ssize_t k = 0; k < PyList_GET_SIZE(c.packed_pos.ptr()); ++k)
            radii.push_back(size_of(at(c.objs, index_at(c.packed_pos, k)), memo));
        std::vector<std::uint32_t> hits;
        compare(packed.ptr(), radii, xyz, r, hits);
        for (std::uint32_t k : hits) {
            const Py_ssize_t i = index_at(c.packed_pos, static_cast<Py_ssize_t>(k));
            if (reports(c, i, memo)) keep.push_back(i);
        }
    }
    if (PyList_GET_SIZE(c.unstored_pos.ptr()) > 0) {
        std::vector<Py_ssize_t> more;
        py::object fn;
        for (Py_ssize_t k = 0; k < PyList_GET_SIZE(c.unstored_pos.ptr()); ++k) {
            const Py_ssize_t i = index_at(c.unstored_pos, k);
            if (!reports(c, i, memo)) continue;
            if (!fn) fn = own(PyObject_GetAttr(h.planet, h.s_unstored_reaches));
            py::object o = py::reinterpret_borrow<py::object>(at(c.objs, i));
            PyObject* args[5] = {o.ptr(), xyz[0], xyz[1], xyz[2], r_obj};
            py::object res = own(PyObject_Vectorcall(fn.ptr(), args, 5, nullptr));
            if (avoid::truth(res.ptr())) more.push_back(i);
        }
        if (!more.empty()) {
            if (keep.empty()) {
                keep.swap(more);
            } else {
                std::vector<Py_ssize_t> merged;
                merged.reserve(keep.size() + more.size());
                std::merge(keep.begin(), keep.end(), more.begin(), more.end(),
                           std::back_inserter(merged));
                keep.swap(merged);
            }
        }
    }
    // _ProximityIteration([objs[i] for i in keep]).
    py::object items = own(PyList_New(static_cast<Py_ssize_t>(keep.size())));
    for (std::size_t k = 0; k < keep.size(); ++k) {
        PyObject* o = at(c.objs, keep[k]);
        Py_INCREF(o);
        PyList_SET_ITEM(items.ptr(), static_cast<Py_ssize_t>(k), o);
    }
    py::object cls = own(PyObject_GetAttr(h.planet, h.s_iteration));
    return PyObject_CallOneArg(cls.ptr(), items.ptr());
}

PyObject* prox_near_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 5) {
        PyErr_SetString(PyExc_TypeError, "prox_near(cand, px, py, pz, r)");
        return nullptr;
    }
    try {
        return near(args[0], args + 1, args[4]);
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
}

PyMethodDef prox_near_def = {
    "prox_near",
    cxx_errors::meth<&prox_near_fn>(),
    METH_FASTCALL,
    "prox_near(cand, px, py, pz, r): ProximityManager._near_objects_cached, "
    "radii and participation read natively from the engine's state."};

PyObject* prox_memo_hits_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_memo_fast_hits);
}

PyMethodDef prox_memo_hits_def = {
    "_test_prox_memo_hits", cxx_errors::meth<&prox_memo_hits_fn>(), METH_NOARGS,
    "_test_prox_memo_hits() -> int: TEST ONLY. How many radius reads "
    "prox_near's per-call TypeMemo served from its fast verdict."};

PyObject* radius_row_reads_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(avoid::g_row_radius_reads);
}

PyMethodDef radius_row_reads_def = {
    "_test_radius_row_reads", cxx_errors::meth<&radius_row_reads_fn>(), METH_NOARGS,
    "_test_radius_row_reads() -> int: TEST ONLY. How many radius reads "
    "prox_near and the avoidance scan answered in C from the Object row "
    "(or a row-less object's dict) (Stage 7b Task 3)."};

// _test_read_radius(o) -> float | None: TEST ONLY. avoid::read_radius(o),
// the avoidance scan's radius read (its RadiusMemo and the row read
// included): the double it produced, or None where it left the read to
// Python (Stage 7b Task 4, the Task 3 review's L3).
PyObject* test_read_radius_fn(PyObject*, PyObject* o) {
    try {
        double v;
        if (!avoid::read_radius(o, v)) {
            if (PyErr_Occurred()) return nullptr;
            Py_RETURN_NONE;
        }
        return PyFloat_FromDouble(v);
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
}

PyMethodDef test_read_radius_def = {
    "_test_read_radius", cxx_errors::meth<&test_read_radius_fn>(), METH_O,
    "_test_read_radius(o) -> float | None: TEST ONLY. The avoidance scan's "
    "radius read of `o` (avoid::read_radius), or None when it reads none."};

}  // namespace proxnear
}  // namespace

namespace proximity_query_bindings {
void install(py::module_& m) {
    m.add_object("prox_near",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &proxnear::prox_near_def, nullptr, m.attr("__name__").ptr())));
    m.add_object("_test_prox_memo_hits",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &proxnear::prox_memo_hits_def, nullptr, m.attr("__name__").ptr())));
    m.add_object("_test_radius_row_reads",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &proxnear::radius_row_reads_def, nullptr, m.attr("__name__").ptr())));
    m.add_object("_test_read_radius",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &proxnear::test_read_radius_def, nullptr, m.attr("__name__").ptr())));
}
}  // namespace proximity_query_bindings
