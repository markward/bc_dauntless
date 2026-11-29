// native/src/host/presentation_rng.h
//
// The presentation generator P, native (native App layer Stage 9+10 Task
// D1; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §7.2 D1, decision 3: re-sequenced, not an MT19937 port). ONE process-wide
// presrng::Generator (presentation_rng_core.h), main thread only, the GIL
// held: each draw binding (rand, random, uniform, gauss, randrange) raises
// RuntimeError "presentation_rng: main thread only" on a thread other than
// the main thread (store_offmain.h), before it logs or draws (Stage 11+12 Task A2,
// spec 2026-11-20 ruling 7; the C draws below are the main thread's
// callers', unchecked). engine/appc/presentation_rng.py's draws ARE these bindings (no
// Python frame); its scope() / in_scope() / check_gameplay stay Python.
//
//   presrng_reset(seed=0x9E5E17)   reseed (any int, reduced mod 2^64); the
//                                  gauss cache cleared; a script restarts.
//                                  Off the main thread RuntimeError
//                                  "presrng_reset: off the main thread (the
//                                  main thread)" first, before the seed's
//                                  conversion (CPA-53; hygiene slice 1.1)
//   presrng_rand(n)                0 for n <= 0 (no draw), else [0, int(n))
//   presrng_random()               [0, 1)
//   presrng_uniform(a, b)          a + (b - a) * random()
//   presrng_gauss(mu, sigma)       Python's gauss formula, cached pair
//   presrng_randrange(*args)       Python 3.11's argument rules and errors
//                                  (index, then int() with its deprecation
//                                  warning; operands beyond int64 raise
//                                  OverflowError: our design, P never needs
//                                  them)
//   presrng_state()                an opaque tuple of ints ("did it move")
//   presrng_script(values | None)  TEST-ONLY: the script (core header), the
//                                  mapping of hit_present_corpus.ScriptedP
//   presrng_set_log(fn | None)     TEST-ONLY: the draw log. While set, EVERY
//                                  draw call -- a binding's or a C caller's
//                                  below -- first calls fn(method, args):
//                                  method one of "rand", "random",
//                                  "uniform", "gauss", "randrange"; args the
//                                  call's positional arguments (the Python
//                                  objects for a binding call). It reports
//                                  before the arguments are checked, so a
//                                  call that raises is still an event
//                                  (contract_vectors.p_event's format, which
//                                  install_p_log builds from it).
//   presrng_test_hooks()           TEST-ONLY: (log fn or None, script tuple
//                                  or None), for MonkeyPatch's undo
//   presrng_scope_enter()          the presentation scope's depth on THIS
//   presrng_scope_exit()           thread (C runtime phase 2 Task 4: moved
//   presrng_scope_depth()          from a Python threading.local so the C
//                                  GetRandomNumber, game_rng.h, reads it);
//                                  presentation_rng.scope() enters / exits
//
// The C draws below are for native presentation code (D3's particle seed,
// D5's smoke roll). They go through the same generator, script and log as
// the bindings; the log gets their arguments as Python ints / floats built
// from the C values, so a C caller replacing a Python call must pass the
// SAME numeric kinds the Python call passed (rand(10), not rand(10.0)) or a
// recorded P event moves. Each returns 0, or -1 with a Python error (only
// the test-only log can fail).
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::presrng {

// Add the bindings to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

int draw_rand(std::int64_t n, std::int64_t* out);

// The presentation scope's depth on the calling thread (0: no scope open).
int scope_depth();
// presentation_rng.scope() for native callers (the death cascade's blast,
// death_native.h): enter, then exit on every path (a guard).
void scope_enter();
void scope_exit();
struct Scope {
    Scope() { scope_enter(); }
    ~Scope() { scope_exit(); }
    Scope(const Scope&) = delete;
    Scope& operator=(const Scope&) = delete;
};

// presrng_rand(n) itself (log, main-thread check and all): what
// GetRandomNumber answers inside a scope. A new reference, or null with a
// Python error.
PyObject* rand_object(PyObject* n);
// presrng_randrange(*args) and presrng_gauss(mu, sigma) themselves (main-
// thread check, log, argument rules and errors): the draws
// ObjectClass.GetRandomPointOnModel makes inside a scope (checkpoint A
// sweep A8c-3, H4). A new reference, or null with a Python error.
PyObject* randrange_object(PyObject* const* args, Py_ssize_t nargs);
PyObject* gauss_object(PyObject* const* args, Py_ssize_t nargs);
int draw_random(double* out);
int draw_uniform(double a, double b, double* out);
int draw_gauss(double mu, double sigma, double* out);

}  // namespace dauntless::host::presrng
