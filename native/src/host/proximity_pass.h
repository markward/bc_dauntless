// native/src/host/proximity_pass.h
//
// The proximity pass in C (native App layer Stage 8c; spec
// docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
// proximity-design.md section 3.3). Task 8c.2: the EPOCH. Task 8c.3 adds
// the pass loop itself here.
//
// The epoch says "the pair table may be stale" (our design). Every door
// that can change which sets or which check lists the pass walks moves it:
//   (i)   every `_SetDict` write, on any owner, and the `SetManager._sets`
//         setter (engine/appc/sets.py);
//   (ii)  any write of a set's `_proximity_manager`, GetProximityManager's
//         lazy creation included (a property on SetClass);
//   (iii) the check-list, radius, anchor and registration writes
//         (engine/appc/planet.py, ai.py; through proximity_table.touch()).
// The table records the epoch its build read AFTER creating any missing
// manager (so the build's own creations do not invalidate it), and a pass
// that finds the epoch moved mid-way finishes the old way.
//
// A manager swap (App.g_kSetManager replaced) is not a write: the pass
// compares the set dict the table was built from instead.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::proxpass {

// The current epoch (for the C pass of 8c.3).
std::uint64_t epoch();

// Move the epoch: the table, if any, is stale.
void touch();

// Adds `proximity_touch()` and `proximity_epoch()` to the module: 0, or -1
// with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::proxpass
