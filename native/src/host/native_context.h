// The native context stack (Stage 5b, spec B11; "delivery" added Stage 8.0).
// Which native body the thread is in, for the Stage 4 exit probe's frame
// attribution: a body that stands in for an SDK body (fire::update, rating,
// the avoid scan) pushes kStandIn; one of ours they call (start-firing,
// TargetVisible, the K1 session, the sync) pushes kEngine; the delivery
// loops (due timer / process into handlers, Stage 8) push kDelivery. Python
// reads the innermost label with _dauntless_host.native_context() (None when
// the stack is empty). One stack per thread (a Scope pops on any exit, a
// throw included). Our design; defined once, here, so every TU shares it.
#pragma once

#include <Python.h>

#include "cxx_errors.h"  // THE GUARD: native_context_def registers through it

#include <vector>

namespace nativectx {

constexpr const char* kEngine = "engine";
// Pushed by fire::update, the rating and the avoid scan (Stage 5b Task 4).
constexpr const char* kStandIn = "stand-in";
// Pushed by the Stage 8 delivery loops (a due timer or process into handlers).
constexpr const char* kDelivery = "delivery";

inline std::vector<const char*>& stack() {
    thread_local std::vector<const char*> s;
    return s;
}

class Scope {
public:
    explicit Scope(const char* label) { stack().push_back(label); }
    ~Scope() { stack().pop_back(); }
    Scope(const Scope&) = delete;
    Scope& operator=(const Scope&) = delete;
};

inline const char* top() {
    const std::vector<const char*>& s = stack();
    return s.empty() ? nullptr : s.back();
}

inline PyObject* native_context_fn(PyObject*, PyObject*) {
    const char* label = top();
    if (label == nullptr) Py_RETURN_NONE;
    return PyUnicode_InternFromString(label);
}

inline PyMethodDef native_context_def = {
    "native_context", ::dauntless::host::cxx_errors::meth<&native_context_fn>(), METH_NOARGS,
    "native_context(): the innermost native body this thread is in, "
    "\"engine\", \"stand-in\" or \"delivery\" (spec B11), or None outside every one."};

}  // namespace nativectx

