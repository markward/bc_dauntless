// native/src/host/radiation_chunk.h
//
// RADIATION'S CHUNK IN C (C runtime phase 2 Task 19; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §10 "Six small non-goal writers are pulled in too").
//
// The deleted Python bodies of engine/appc/radiation.py's
// RadiationDriver.apply_chunk, _shields_absorbing and _maybe_start_outage,
// step for step (the deleted Python bodies' runs are recorded test vectors,
// tests/fixtures/environment_step_vectors.json.gz):
//
//   radiation_apply_chunk(ship, radiation, mult, rng) -> bool
//     1/16 s of drain: nothing for an immune ship (IsImmuneToDamage);
//     else per face SHIELD_PER_S x r x m x dt off each shield face while
//     the generator absorbs (nebula_runtime._shields_up, then not
//     subsystems._is_offline, then a face above 0), else HULL_PER_S x r x
//     m x dt off the hull (DamageSystem, or the hull's condition when the
//     ship has none); then the outage roll from `rng` (rng.random(), then
//     rng.choice(pool), rng.uniform(5, 20): the same draws in the same
//     order), the outage registered natively (radiation::outage_start).
//     True when the roll drew a subsystem with no row (the driver's
//     `rowless_outage` refusal: Python counts and logs it).
//
// THE RULE (Mark's option A): every App method is called as native code
// calls it (method_table::call_native: the C function of the first App
// class on the MRO that declares it; an object no App class of whose
// declares the name -- a test double, a family not yet C -- by
// attribute). `implements(obj, name)` is a type lookup on obj's MRO.
// SDK-forced and engine Python called out at call time, by name:
// nebula_runtime._shields_up, subsystems._is_offline (shared engine
// helpers, not radiation's), the subsystem classes for the pool's
// isinstance, and the driver's RNG.
//
// THREADS: main thread only, checked FIRST (RuntimeError; nothing drained,
// nothing drawn). Arithmetic is IEEE-exact with Python's left-to-right
// order (this file is in DAUNTLESS_HOST_EXACT_FP_SOURCES).
#pragma once

#include <Python.h>

namespace dauntless::host::radiation_chunk {

// Adds radiation_apply_chunk to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::radiation_chunk
