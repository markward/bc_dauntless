// native/src/host/proximity_pass.cc -- see proximity_pass.h.
#include "proximity_pass.h"

#include "proximity_pass_core.h"

#include "dauntless/transform_store.h"

#include <algorithm>
#include <cstddef>
#include <vector>

namespace dauntless::host::proxpass {

namespace {

// Everything here is touched only under the GIL (every caller is a Python
// call or a C path called from one), so plain statics.
std::uint64_t g_epoch = 0;

// The table C holds between passes: the Python `_Table`, the set dict it
// was built from, the epoch its build read, and its four buffers (strong
// references; the buffers are borrowed per report).
struct Held {
    PyObject* table = nullptr;
    PyObject* set_dict = nullptr;
    PyObject* anchors = nullptr;
    PyObject* objects = nullptr;
    PyObject* r2 = nullptr;
    PyObject* want = nullptr;
    std::size_t n = 0;
    std::uint64_t epoch = 0;
};
Held g_held;

// The installed callables (proximity_install).
PyObject* g_build = nullptr;
PyObject* g_run = nullptr;
PyObject* g_finish = nullptr;
PyObject* g_observe = nullptr;      // test seam; nullptr in the engine

// Reported `_ALWAYS` rows run (want byte 2: an object or anchor that answers
// GetWorldLocation itself, an explicit anchor), for the perf capture.
std::uint64_t g_always_rows = 0;

constexpr std::uint8_t kAlways = 2;

void release(Held& h) {
    // Detach first: a release can run a __del__ that touches again.
    Held old = h;
    h = Held{};
    Py_XDECREF(old.table);
    Py_XDECREF(old.set_dict);
    Py_XDECREF(old.anchors);
    Py_XDECREF(old.objects);
    Py_XDECREF(old.r2);
    Py_XDECREF(old.want);
}

PyObject* interned(const char* s, PyObject*& slot) {
    if (slot == nullptr) slot = PyUnicode_InternFromString(s);
    return slot;
}

// App.g_kSetManager.__dict__["_set_dict"] (a new reference), or nullptr
// with a TypeError when the manager has none (it is not a SetManager).
PyObject* current_set_dict() {
    static PyObject* s_app = nullptr;
    static PyObject* s_mgr = nullptr;
    static PyObject* s_dict = nullptr;
    static PyObject* s_set_dict = nullptr;
    if (!interned("App", s_app) || !interned("g_kSetManager", s_mgr) ||
        !interned("__dict__", s_dict) || !interned("_set_dict", s_set_dict))
        return nullptr;
    PyObject* app = PyImport_GetModule(s_app);
    if (app == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        app = PyImport_Import(s_app);
        if (app == nullptr) return nullptr;
    }
    PyObject* mgr = PyObject_GetAttr(app, s_mgr);
    Py_DECREF(app);
    if (mgr == nullptr) return nullptr;
    PyObject* d = PyObject_GetAttr(mgr, s_dict);
    if (d == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
            Py_DECREF(mgr);
            return nullptr;
        }
        PyErr_Clear();
    }
    PyObject* out = nullptr;
    if (d != nullptr && PyDict_Check(d)) {
        out = PyDict_GetItemWithError(d, s_set_dict);
        Py_XINCREF(out);
    }
    Py_XDECREF(d);
    if (out == nullptr && !PyErr_Occurred())
        PyErr_Format(PyExc_TypeError,
                     "the proximity pass needs App.g_kSetManager to be a "
                     "SetManager (a '_set_dict' in its __dict__); got %R",
                     mgr);
    Py_DECREF(mgr);
    return out;
}

bool reusable(PyObject* set_dict) {
    return g_held.table != nullptr && g_held.set_dict == set_dict &&
           g_held.epoch == g_epoch;
}

// The four buffers of one report, released by the destructor.
class Buffers {
public:
    Buffers() = default;
    Buffers(const Buffers&) = delete;
    Buffers& operator=(const Buffers&) = delete;
    ~Buffers() {
        for (int i = 0; i < taken_; ++i) PyBuffer_Release(&views_[i]);
    }

    // False with a Python error when an object is not a buffer of the
    // expected shape: anchors and objects 2n uint32, r2 n doubles, want n
    // bytes.
    bool take(PyObject* anchors, PyObject* objects, PyObject* r2,
              PyObject* want, std::size_t n) {
        PyObject* objs[4] = {anchors, objects, r2, want};
        for (PyObject* o : objs) {
            if (PyObject_GetBuffer(o, &views_[taken_], PyBUF_SIMPLE) < 0)
                return false;
            ++taken_;
        }
        const Py_ssize_t sizes[4] = {
            static_cast<Py_ssize_t>(sizeof(std::uint32_t)),
            static_cast<Py_ssize_t>(sizeof(std::uint32_t)),
            static_cast<Py_ssize_t>(sizeof(double)), 1};
        const std::size_t counts[4] = {2 * n, 2 * n, n, n};
        for (int i = 0; i < 4; ++i) {
            if (views_[i].itemsize != sizes[i] ||
                views_[i].len !=
                    static_cast<Py_ssize_t>(counts[i]) * sizes[i]) {
                PyErr_SetString(
                    PyExc_ValueError,
                    "proximity pairs: uint32 anchor and object handle pairs, "
                    "one double r2 and one want byte per pair");
                return false;
            }
        }
        return true;
    }

    const std::uint32_t* anchors() const {
        return static_cast<const std::uint32_t*>(views_[0].buf);
    }
    const std::uint32_t* objects() const {
        return static_cast<const std::uint32_t*>(views_[1].buf);
    }
    const double* r2() const { return static_cast<const double*>(views_[2].buf); }
    const std::uint8_t* want() const {
        return static_cast<const std::uint8_t*>(views_[3].buf);
    }

private:
    Py_buffer views_[4] = {};
    int taken_ = 0;
};

// A strong reference for the length of a pass (a handler may touch, which
// drops C's own, or re-install the callables).
class Ref {
public:
    explicit Ref(PyObject* o) : o_(o) { Py_XINCREF(o_); }
    ~Ref() { Py_XDECREF(o_); }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    PyObject* get() const { return o_; }

private:
    PyObject* o_;
};

PyObject* call_row(PyObject* fn, PyObject* table, std::uint32_t k) {
    PyObject* key = PyLong_FromUnsignedLong(k);
    if (key == nullptr) return nullptr;
    // No native context (controller ruling, 8c.3): the old Python pass was
    // not a Stage 4 exit DRIVER, so what a reported row enters stays
    // "plain" there, as before; "delivery" is the timers' and TimeSlice's.
    PyObject* r = PyObject_CallFunctionObjArgs(fn, table, key, nullptr);
    Py_DECREF(key);
    return r;
}

PyObject* pass_fn(PyObject*, PyObject*) {
    if (g_build == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "proximity_pass: proximity_install has not run "
                        "(engine/appc/proximity_table.py installs it)");
        return nullptr;
    }
    {
        PyObject* set_dict = current_set_dict();
        if (set_dict == nullptr) return nullptr;
        if (!reusable(set_dict)) {
            const Ref build(g_build);
            PyObject* r = PyObject_CallOneArg(build.get(), set_dict);
            if (r == nullptr) {
                Py_DECREF(set_dict);
                return nullptr;
            }
            Py_DECREF(r);
            if (g_held.table == nullptr) {
                Py_DECREF(set_dict);
                PyErr_SetString(PyExc_RuntimeError,
                                "proximity_pass: the build set no table "
                                "(proximity_set_table)");
                return nullptr;
            }
        }
        Py_DECREF(set_dict);
    }
    const Ref table(g_held.table), anchors(g_held.anchors),
        objects(g_held.objects), r2(g_held.r2), want(g_held.want);
    const Ref run_fn(g_run), finish_fn(g_finish), observe(g_observe);
    const std::size_t n = g_held.n;
    const std::uint64_t built = g_held.epoch;
    // The `_ALWAYS` rows of the latest report (ascending, as reported).
    std::vector<std::uint32_t> always;

    auto report = [&](std::size_t start, std::vector<std::uint32_t>& out) {
        {
            Buffers b;
            if (!b.take(anchors.get(), objects.get(), r2.get(), want.get(), n))
                return false;
            dauntless::transform_store().proximity_report(
                b.anchors(), b.objects(), b.r2(), b.want(), n, start, out);
            always.clear();
            for (std::uint32_t k : out)
                if (b.want()[k] == kAlways) always.push_back(k);
        }
        if (observe.get() != nullptr) {
            PyObject* rows = PyTuple_New(static_cast<Py_ssize_t>(out.size()));
            if (rows == nullptr) return false;
            for (std::size_t i = 0; i < out.size(); ++i) {
                PyObject* k = PyLong_FromUnsignedLong(out[i]);
                if (k == nullptr) {
                    Py_DECREF(rows);
                    return false;
                }
                PyTuple_SET_ITEM(rows, static_cast<Py_ssize_t>(i), k);
            }
            PyObject* s = PyLong_FromSize_t(start);
            PyObject* r = s == nullptr ? nullptr
                          : PyObject_CallFunctionObjArgs(observe.get(), s,
                                                         rows, nullptr);
            Py_XDECREF(s);
            Py_DECREF(rows);
            if (r == nullptr) return false;
            Py_DECREF(r);
        }
        return true;
    };
    auto run = [&](std::uint32_t k) -> int {
        if (std::binary_search(always.begin(), always.end(), k))
            ++g_always_rows;
        PyObject* r = call_row(run_fn.get(), table.get(), k);
        if (r == nullptr) return -1;
        const int truth = PyObject_IsTrue(r);
        Py_DECREF(r);
        return truth;
    };
    auto finish = [&](std::uint32_t k) {
        PyObject* r = call_row(finish_fn.get(), table.get(), k);
        if (r == nullptr) return false;
        Py_DECREF(r);
        return true;
    };
    const PassResult res =
        run_pass(built, report, run, [] { return g_epoch; }, finish);
    if (res == PassResult::kError) return nullptr;
    Py_RETURN_NONE;
}

void replace(PyObject*& slot, PyObject* value) {
    PyObject* old = slot;
    Py_XINCREF(value);
    slot = value;
    Py_XDECREF(old);
}

PyObject* install_fn(PyObject*, PyObject* args, PyObject* kwargs) {
    static const char* kw[] = {"build", "run", "finish", "observe", nullptr};
    PyObject *build, *run, *finish, *observe = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "OOO|O:proximity_install",
                                     const_cast<char**>(kw), &build, &run,
                                     &finish, &observe))
        return nullptr;
    if (!PyCallable_Check(build) || !PyCallable_Check(run) ||
        !PyCallable_Check(finish) ||
        (observe != Py_None && !PyCallable_Check(observe))) {
        PyErr_SetString(PyExc_TypeError,
                        "proximity_install(build, run, finish, observe=None): "
                        "callables");
        return nullptr;
    }
    replace(g_build, build);
    replace(g_run, run);
    replace(g_finish, finish);
    replace(g_observe, observe == Py_None ? nullptr : observe);
    Py_RETURN_NONE;
}

PyObject* set_table_fn(PyObject*, PyObject* args) {
    PyObject *table, *set_dict, *anchors, *objects, *r2, *want;
    unsigned long long epoch;
    Py_ssize_t n;
    if (!PyArg_ParseTuple(args, "OOKOOOOn:proximity_set_table", &table,
                          &set_dict, &epoch, &anchors, &objects, &r2, &want,
                          &n))
        return nullptr;
    if (n < 0) {
        PyErr_SetString(PyExc_ValueError, "proximity_set_table: n < 0");
        return nullptr;
    }
    {
        Buffers b;
        if (!b.take(anchors, objects, r2, want, static_cast<std::size_t>(n)))
            return nullptr;
    }
    Held h;
    h.table = table;
    h.set_dict = set_dict;
    h.anchors = anchors;
    h.objects = objects;
    h.r2 = r2;
    h.want = want;
    h.n = static_cast<std::size_t>(n);
    h.epoch = epoch;
    for (PyObject* o : {table, set_dict, anchors, objects, r2, want})
        Py_INCREF(o);
    release(g_held);
    g_held = h;
    Py_RETURN_NONE;
}

PyObject* reusable_table_fn(PyObject*, PyObject*) {
    if (g_held.table == nullptr) Py_RETURN_NONE;
    PyObject* set_dict = current_set_dict();
    if (set_dict == nullptr) return nullptr;
    const bool ok = reusable(set_dict);
    Py_DECREF(set_dict);
    if (!ok) Py_RETURN_NONE;
    Py_INCREF(g_held.table);
    return g_held.table;
}

PyObject* installed_fn(PyObject*, PyObject*) {
    PyObject* slots[4] = {g_build, g_run, g_finish, g_observe};
    PyObject* out = PyTuple_New(4);
    if (out == nullptr) return nullptr;
    for (Py_ssize_t i = 0; i < 4; ++i) {
        PyObject* o = slots[i] != nullptr ? slots[i] : Py_None;
        Py_INCREF(o);
        PyTuple_SET_ITEM(out, i, o);
    }
    return out;
}

PyObject* touch_fn(PyObject*, PyObject*) {
    touch();
    Py_RETURN_NONE;
}

PyObject* epoch_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_epoch);
}

PyObject* always_rows_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_always_rows);
}

PyMethodDef kDefs[] = {
    {"proximity_touch", &touch_fn, METH_NOARGS,
     "proximity_touch(): move the proximity epoch (a door: a set dict, a "
     "set's manager, a check list, radius, anchor or registration "
     "changed), so the pass's pair table is stale; the table C holds is "
     "dropped."},
    {"proximity_epoch", &epoch_fn, METH_NOARGS,
     "proximity_epoch() -> int: the proximity epoch. A table built at this "
     "epoch is reusable while it stays the same."},
    {"proximity_install", reinterpret_cast<PyCFunction>(&install_fn),
     METH_VARARGS | METH_KEYWORDS,
     "proximity_install(build, run, finish, observe=None): the pass's "
     "callables. build(set_dict) rebuilds and calls proximity_set_table; "
     "run(table, k) runs a reported row (truthy: a handler may have run); "
     "finish(table, k) finishes the pass the old way. observe(start, rows), "
     "a test seam, sees each report."},
    {"proximity_installed", &installed_fn, METH_NOARGS,
     "proximity_installed() -> (build, run, finish, observe): what "
     "proximity_install registered (None for a missing one)."},
    {"proximity_set_table", &set_table_fn, METH_VARARGS,
     "proximity_set_table(table, set_dict, epoch, anchors, objects, r2, "
     "want, n): the table the pass holds, built from set_dict at epoch."},
    {"proximity_reusable_table", &reusable_table_fn, METH_NOARGS,
     "proximity_reusable_table(): the table the next pass reuses, or None "
     "when it rebuilds (another epoch or another App.g_kSetManager set "
     "dict)."},
    {"proximity_pass", &pass_fn, METH_NOARGS,
     "proximity_pass(): one ProximityCheck pass (planet."
     "evaluate_proximity_checks; engine/appc/proximity_table.py)."},
    {"proximity_always_rows", &always_rows_fn, METH_NOARGS,
     "proximity_always_rows() -> int: reported _ALWAYS rows run since "
     "start (rows the store cannot test)."},
};

// At interpreter exit (an atexit hook, so the interpreter is still alive):
// release the held table and the installed callables, so what only they
// hold (the last table's sets, checks and watched objects) dies there,
// `__del__` included, as the 8c.2 module global `_table` did at module
// teardown (8c.3 review L1). A pass after it raises (no build installed).
PyObject* release_at_exit_fn(PyObject*, PyObject*) {
    release(g_held);
    PyObject* slots[4] = {g_build, g_run, g_finish, g_observe};
    g_build = g_run = g_finish = g_observe = nullptr;
    for (PyObject* o : slots) Py_XDECREF(o);
    Py_RETURN_NONE;
}

PyMethodDef kReleaseAtExit = {
    "_proximity_release_at_exit", &release_at_exit_fn, METH_NOARGS,
    "Release the proximity pass's held table and callables (atexit)."};

}  // namespace

std::uint64_t epoch() { return g_epoch; }

void touch() {
    ++g_epoch;
    release(g_held);
}

int install(PyObject* module) {
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) return -1;
        if (PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_DECREF(fn);
            return -1;
        }
    }
    PyObject* at_exit = PyCFunction_NewEx(&kReleaseAtExit, nullptr, nullptr);
    if (at_exit == nullptr) return -1;
    PyObject* atexit = PyImport_ImportModule("atexit");
    PyObject* r = atexit == nullptr
                      ? nullptr
                      : PyObject_CallMethod(atexit, "register", "O", at_exit);
    Py_XDECREF(atexit);
    Py_DECREF(at_exit);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

}  // namespace dauntless::host::proxpass
