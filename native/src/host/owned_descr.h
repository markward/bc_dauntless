// native/src/host/owned_descr.h -- the Q5 prototype of a C read for owned
// fields (native App layer Stage 7b Task 1, spec
// docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
// §3.1 option A, not taken: test and benchmark only). See owned_descr.cc.
// GIL held throughout.
#pragma once

#include <Python.h>

namespace dauntless::host::owned_descr {

// `_dauntless_host.OwnedDescr`, readied on first call (nullptr with an error
// set if PyType_Ready failed). Static: never freed.
PyTypeObject* type();

// Is `t`'s tp_descr_get the OwnedDescr C get (the test hook
// `_descr_get_is_c`)?
bool is_c_get(PyTypeObject* t);

// `_bench_getattr(obj, name, n)`: n PyObject_GetAttr reads of `obj.<name>`
// in a C loop; the elapsed nanoseconds, or nullptr with the read's error
// (test-only: the Q5 microbenchmark, tools/bench/owned_read_bench.py).
PyObject* bench_getattr(PyObject* obj, PyObject* name, long long n);

}  // namespace dauntless::host::owned_descr
