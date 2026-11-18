// native/src/host/owned_descr.h -- the C read of an owned field (native App
// layer Stage 7b Task 1, spec
// docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
// §3.1 option A, the controller's Q5 ruling). See owned_descr.cc. GIL held
// throughout.
#pragma once

#include <Python.h>

namespace dauntless::host::owned_descr {

// `_dauntless_host.OwnedDescr`, readied on first call (nullptr with an error
// set if PyType_Ready failed). Static: never freed.
PyTypeObject* type();

// The aggregate read bindings as raw C-API functions (Stage 7b Task 6b):
// combat_get_floats, combat_get_ids, combat_ids_contains, combat_get_vec,
// combat_get_spheres. A null-terminated static array; the module adds each.
PyMethodDef* read_binding_defs();

// Is `t`'s tp_descr_get the OwnedDescr C get (the test hook
// `_descr_get_is_c`)?
bool is_c_get(PyTypeObject* t);

// Read-your-writes off the main thread (Stage 7b, spec §5.4; native_combat
// `_owned_pending`): set while an owned field's write queued off the main
// thread waits for the drain. `pending_off_main()` is true only then AND on
// a thread other than the main one: the C get and the C getters' owned
// replicas then leave the read to the descriptor's Python body, which
// overlays the queued writes. A main-thread read tests one global bool.
void set_pending(bool on, unsigned long main_ident);
// set_pending, and the Python module global `_owned_pending` (`globals`, the
// module's dict) in the SAME call: no eval breaker lies between the two
// stores, so no thread switch or finalizer can split them (7b final review
// N1). `globals` is written through PyDict_SetItemString; false on failure
// (an error is set).
bool set_pending_both(bool on, unsigned long main_ident, PyObject* globals);
// Is `d`'s key table all str (a lookup runs no Python)? getters_internal.h's
// str_keys_only, for callers outside the getters.
bool dict_str_keys(PyObject* d);
bool pending();
inline bool pending_off_main();

// `_bench_getattr(obj, name, n)`: n PyObject_GetAttr reads of `obj.<name>`
// in a C loop; the elapsed nanoseconds, or nullptr with the read's error
// (test-only: the Q5 microbenchmark, tools/bench/owned_read_bench.py).
PyObject* bench_getattr(PyObject* obj, PyObject* name, long long n);

namespace detail {
extern bool g_pending;
extern unsigned long g_main_ident;
}  // namespace detail

inline bool pending_off_main() {
    return detail::g_pending && PyThread_get_thread_ident() != detail::g_main_ident;
}

}  // namespace dauntless::host::owned_descr
