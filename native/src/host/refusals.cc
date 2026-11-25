// native/src/host/refusals.cc
//
// The setter refusal counter (refusals.h THE COUNTER; C runtime phase 2
// Task 20 slice 20-G1, decision G1-1). Before, a Python dict in
// native_combat that every C refusal reached by attribute.
#include "refusals.h"

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

#include "cxx_errors.h"
#include "store_offmain.h"

namespace dauntless::host::refusals {

namespace {

// name -> index into g_rows; g_rows keeps first-refusal order, so the dict
// the read builds is deterministic.
struct Row {
    std::string name;
    std::int64_t count;
};
std::unordered_map<std::string, std::size_t> g_index;
std::vector<Row> g_rows;

void count_utf8(const char* name) {
    try {
        const std::string key(name);
        auto it = g_index.find(key);
        if (it != g_index.end()) {
            ++g_rows[it->second].count;
            return;
        }
        g_rows.push_back(Row{key, 1});
        g_index.emplace(key, g_rows.size() - 1);
    } catch (...) {
        // No memory: the refusal still raises; only its count is lost.
    }
}

// setter_refusals(): {name: count}, a fresh dict, first-refusal order.
PyObject* py_read(PyObject*, PyObject*) {
    // Copied first: building the dict allocates, and an allocation can run
    // Python (a collection's finaliser may refuse a write and count).
    std::vector<Row> rows;
    rows = g_rows;
    PyObject* out = PyDict_New();
    if (out == nullptr) return nullptr;
    for (const Row& r : rows) {
        PyObject* v = PyLong_FromLongLong(r.count);
        if (v == nullptr || PyDict_SetItemString(out, r.name.c_str(), v) < 0) {
            Py_XDECREF(v);
            Py_DECREF(out);
            return nullptr;
        }
        Py_DECREF(v);
    }
    return out;
}

// setter_refusals_clear(): THE MAIN-THREAD RULE first, then empty.
PyObject* py_clear(PyObject*, PyObject*) {
    const int on = store_offmain::on_main_thread();
    if (on < 0) return nullptr;
    if (on == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "setter_refusals_clear: the refusal counter is cleared on the "
                        "main thread only");
        return nullptr;
    }
    g_index.clear();
    g_rows.clear();
    Py_RETURN_NONE;
}

// _setter_refusals_count(name): one more refusal under `name` -- the Python
// descriptors' `_cannot_hold` (native_combat.py), which goes with them in
// this slice's next commit, and this binding with it.
PyObject* py_count(PyObject*, PyObject* name) {
    count(name);
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"_setter_refusals_count", cxx_errors::meth<&py_count>(), METH_O,
     "_setter_refusals_count(name): count one refusal (the Python descriptors')."},
    {"setter_refusals", cxx_errors::meth<&py_read>(), METH_NOARGS,
     "setter_refusals(): {member name: refusals since the last clear}, a fresh "
     "dict in first-refusal order. Each is a value a native setter raised "
     "TypeError for because its record cannot hold it."},
    {"setter_refusals_clear", cxx_errors::meth<&py_clear>(), METH_NOARGS,
     "setter_refusals_clear(): empty the refusal counter (main thread only)."},
    {nullptr, nullptr, 0, nullptr},
};

} // namespace

void count(PyObject* name) {
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    if (name != nullptr && PyUnicode_Check(name)) {
        const char* utf8 = PyUnicode_AsUTF8(name);
        if (utf8 != nullptr) count_utf8(utf8);
    }
    PyErr_Clear();
    PyErr_Restore(t, v, tb);
}

void count(const char* name) {
    if (name != nullptr) count_utf8(name);
}

int install(PyObject* module) { return PyModule_AddFunctions(module, kDefs); }

} // namespace dauntless::host::refusals
