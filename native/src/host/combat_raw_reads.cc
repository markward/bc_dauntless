// native/src/host/combat_raw_reads.cc -- the five raw read bindings of a
// mirror row's aggregate fields: combat_get_floats, combat_get_ids,
// combat_ids_contains, combat_get_vec, combat_get_spheres.
//
// Raw C-API functions, no pybind11 (native App layer Stage 7b Task 6b: the
// pybind11 dispatch was most of an aggregate read's cost). They lived beside
// the owned descriptors' C read in owned_descr.cc, which C runtime phase 2
// Task 20 slice 20-G1 deleted with the descriptors (decision G1-3); they
// are generic mirror bindings, so slice 20-G5 deletes them with the rest.
//
// The mirror throws for a caller's mistake; pybind11 mapped
// std::invalid_argument (a stale handle, a field of another storage type)
// to ValueError, std::out_of_range to IndexError and anything else the
// mirror throws to RuntimeError: these keep that. A handle or field id that
// is no int raises TypeError; a field id out of range is ValueError.
//
// Each reader takes the row's value BY VALUE (the mirror's getters return
// copies; the spheres are copied here) before it allocates a Python object:
// an allocation can run Python, which may move or rewrite the row (Ruling
// CPA-66).
#include "combat_raw_reads.h"

#include <algorithm>
#include <cstdint>
#include <exception>
#include <stdexcept>
#include <vector>

#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "dauntless/combat/mirror.h"

namespace dauntless::host::combat_raw_reads {

namespace cb = dauntless::combat;

namespace {

// A tuple of floats, or nullptr with an error set.
PyObject* floats_tuple(const double* v, size_t n) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(n));
    if (t == nullptr) return nullptr;
    for (size_t i = 0; i < n; ++i) {
        PyObject* x = PyFloat_FromDouble(v[i]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
    }
    return t;
}

PyObject* floats_tuple(const std::vector<double>& v) {
    return floats_tuple(v.data(), v.size());
}

// A tuple of ints, or nullptr with an error set.
PyObject* ids_tuple(const std::vector<std::int64_t>& v) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(v.size()));
    if (t == nullptr) return nullptr;
    for (size_t i = 0; i < v.size(); ++i) {
        PyObject* x = PyLong_FromLongLong(v[i]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
    }
    return t;
}

PyObject* mirror_error(const std::exception& e) {
    if (dynamic_cast<const std::invalid_argument*>(&e) != nullptr)
        PyErr_SetString(PyExc_ValueError, e.what());
    else if (dynamic_cast<const std::out_of_range*>(&e) != nullptr)
        PyErr_SetString(PyExc_IndexError, e.what());
    else
        PyErr_SetString(PyExc_RuntimeError, e.what());
    return nullptr;
}

// `nargs` int arguments into `out` (each an int64; TypeError otherwise).
bool int_args(const char* name, PyObject* const* args, Py_ssize_t nargs, Py_ssize_t want,
              long long* out) {
    if (nargs != want) {
        PyErr_Format(PyExc_TypeError, "%s() takes %zd arguments (%zd given)", name, want,
                     nargs);
        return false;
    }
    for (Py_ssize_t i = 0; i < want; ++i) {
        if (!PyLong_Check(args[i])) {
            PyErr_Format(PyExc_TypeError, "%s(): argument %zd must be an int", name, i + 1);
            return false;
        }
        out[i] = PyLong_AsLongLong(args[i]);
        if (out[i] == -1 && PyErr_Occurred()) return false;
    }
    return true;
}

bool field_arg(long long f, cb::Field* out) {
    if (f < 0 || f >= static_cast<long long>(cb::Field::kCount)) {
        PyErr_SetString(PyExc_ValueError, "combat mirror: unknown field");
        return false;
    }
    *out = static_cast<cb::Field>(f);
    return true;
}

PyObject* get_floats_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[2];
    cb::Field f{};
    if (!int_args("combat_get_floats", args, nargs, 2, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        return floats_tuple(cb::mirror().get_floats(a[0], f));
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* get_ids_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[2];
    cb::Field f{};
    if (!int_args("combat_get_ids", args, nargs, 2, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        return ids_tuple(cb::mirror().get_ids(a[0], f));
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* ids_contains_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[3];
    cb::Field f{};
    if (!int_args("combat_ids_contains", args, nargs, 3, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        const std::vector<std::int64_t> v = cb::mirror().get_ids(a[0], f);
        return PyBool_FromLong(std::find(v.begin(), v.end(), a[2]) != v.end());
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* get_vec_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    long long a[2];
    cb::Field f{};
    if (!int_args("combat_get_vec", args, nargs, 2, a) || !field_arg(a[1], &f))
        return nullptr;
    try {
        const std::vector<double> v = cb::mirror().get_fv(a[0], f);
        if (v.empty()) Py_RETURN_NONE;
        return floats_tuple(v);
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
}

PyObject* get_spheres_fn(PyObject*, PyObject* arg) {
    if (!PyLong_Check(arg)) {
        PyErr_SetString(PyExc_TypeError, "combat_get_spheres(): the handle must be an int");
        return nullptr;
    }
    const long long h = PyLong_AsLongLong(arg);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    // COPIED before anything is allocated (Ruling CPA-66; the 20-NC
    // re-review's carry): an allocation can run Python (a collection's
    // finaliser), which may grow the Object table or rewrite this row's
    // spheres, so no reference into the row is held across one.
    std::vector<cb::Sphere> spheres;
    try {
        const cb::ObjectRow* r = cb::mirror().object(h);
        if (r == nullptr) {
            PyErr_SetString(PyExc_ValueError, "combat mirror: stale or non-Object handle");
            return nullptr;
        }
        spheres = r->spheres;
    } catch (const std::exception& e) {
        return mirror_error(e);
    }
    PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(spheres.size()));
    if (out == nullptr) return nullptr;
    for (size_t i = 0; i < spheres.size(); ++i) {
        const cb::Sphere& sp = spheres[i];
        const double v[4] = {sp.x, sp.y, sp.z, sp.r};
        PyObject* x = floats_tuple(v, 4);
        if (x == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyTuple_SET_ITEM(out, static_cast<Py_ssize_t>(i), x);
    }
    return out;
}

PyMethodDef g_read_defs[] = {
    {"combat_get_floats",
     cxx_errors::meth<&get_floats_fn>(),
     METH_FASTCALL, "combat_get_floats(h, fid): a FloatList field as a tuple of floats."},
    {"combat_get_ids",
     cxx_errors::meth<&get_ids_fn>(),
     METH_FASTCALL, "combat_get_ids(h, fid): an id-list field as a tuple of ints."},
    {"combat_ids_contains",
     cxx_errors::meth<&ids_contains_fn>(),
     METH_FASTCALL,
     "combat_ids_contains(h, fid, id): is `id` in an id-list field (no "
     "tuple or frozenset is built)?"},
    {"combat_get_vec",
     cxx_errors::meth<&get_vec_fn>(),
     METH_FASTCALL,
     "combat_get_vec(h, fid): a Vec3 / Vec4 field as a tuple of floats, or "
     "None when the row holds it unset."},
    {"combat_get_spheres", cxx_errors::meth<&get_spheres_fn>(), METH_O,
     "combat_get_spheres(h): an Object row's spheres as a tuple of (x, y, "
     "z, r) float tuples."},
    {nullptr, nullptr, 0, nullptr}};

}  // namespace

PyMethodDef* defs() { return g_read_defs; }

}  // namespace dauntless::host::combat_raw_reads
