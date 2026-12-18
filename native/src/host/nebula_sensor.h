// native/src/host/nebula_sensor.h
//
// A SHIP'S NEBULA SENSOR SCALE IS C (C runtime phase 2 Task 16; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §3 "Pulled in"; recon r4 A7).
//
// While a ship is inside a MetaNebula its sensor's base range is scaled by
// the nebula's sensor density, clamped to [0, 1] (NOT BC behaviour: the
// clamp is our guess, docs/superpowers/deferred/2026-09-28-nebula-sensor-
// scale-unmeasured.md), and the range it had is saved on the ship; leaving
// restores it. The saved base and its flag are the ship's native record
// members (mirror.h ObjectRow nebula_sensor_saved / nebula_sensor_base: the
// nebula step reads the flag for its restore entry, nebula_track.h); the
// base range is the sensor's (SubsystemRow _base_sensor_range, what
// effective_sensor_range reads). No Python attribute holds either, and the
// C path reads and writes them directly: a patch or override of
// SensorSubsystem.GetBaseSensorRange / SetBaseSensorRange changes Python
// callers only (programme spec §3.2).
//
// Like for like (ruling T3-1): ONE saved range per ship. A ship inside two
// nebulae keeps the first one's scale, and leaving EITHER restores the full
// range (the single-nebula assumption the Python had; pinned by
// tests/fixtures/p2_nebula_sensor_vectors.json.gz).
//
// Module functions (the nebula deliveries call them, nebula_runtime.py):
//   nebula_sensor_scale(ship, density)  NEB_ENTER's scale, after its event:
//       nothing for a ship with no Object row or no sensor (a sensor its
//       row cannot name, -2, and a slot holding another kind of subsystem
//       read as none) or one already scaled; else the
//       sensor's base range saved and multiplied by clamp(density, 0, 1).
//   nebula_sensor_restore(ship)         NEB_EXIT / NEB_RESTORE: a saved
//       range written back to the sensor (if it has one, as above) and the flag
//       cleared; nothing when none is saved.
//   nebula_sensor_state(ship)           TEST ONLY: (saved, base) from the
//       record (its row, or the parked record), or None for an object that
//       has neither.
// THE MAIN-THREAD RULE (objects_native.h): the two writers refuse off the
// main thread with RuntimeError, checked FIRST, nothing written; then the
// compute tripwire (mirror.h). The GIL is held.
#pragma once

#include <Python.h>

namespace dauntless::host::nebula_sensor {

// Adds the module functions above to `module`. 0, or -1 with an error.
int install(PyObject* module);

}  // namespace dauntless::host::nebula_sensor
