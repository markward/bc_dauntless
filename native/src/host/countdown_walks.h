// native/src/host/countdown_walks.h
//
// The three countdown walks' Python surface (native App layer Stage 9+10
// Task C2; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-
// design.md §6.2 "C2 countdowns"). The tables and their rules are
// countdown_walks_core.h (Python-free, gtest CountdownWalks); this file owns
// the ONE process-wide table of each and binds it into _dauntless_host,
// where the Python modules take their functions (names kept):
//
//   engine.appc.object_lifetime (register, advance, reset, entries; the
//   expiry is C, death_native.h expire):
//     lifetime_register(obj)   `if obj is None: return`, identity dedupe,
//                              append
//     lifetime_advance(dt)     the walk (below)
//     lifetime_reset()         `_timed.clear()`
//     lifetime_entries()       the readback: the objects, in table order
//   engine.appc.subsystem_cascade (schedule, advance, reset, entries; the
//   gate and the fire are C, subsystem_deliveries.h):
//     subsys_cascade_schedule(ship)  the gate, then identity dedupe and
//                              append with SUBSYS_CASCADE_DELAY
//     subsys_cascade_advance(dt), subsys_cascade_reset()
//     subsys_cascade_entries() [{"ship", "time_left"}], fresh dicts
//     SUBSYS_CASCADE_DELAY     1.5 (CASCADE_DELAY)
//   engine.rocks.death (is_dying_rock, entries; begin and advance stay
//   Python and call; the ghost pairs, Python here, are rock_ghosts.h since
//   Stage 11+12 Task C3; the retire is C, death_native.h retire):
//     rock_death_begin(rock, life)  `_dying.append(...)` (float(life))
//     rock_death_is_dying(rock), rock_death_advance(dt),
//     rock_death_reset()
//     rock_death_entries()     [{"rock", "time_left"}], fresh dicts
//
// NO CALLOUT (Ruling OVR-1 slice 4b, option A): the lifetime walk's expiry
// and the rock walk's retire are C calls (death_native.h expire / retire),
// as the cascade's fire is (subsystem_deliveries.h), so a replaced module
// attribute (`ship_death.retire`) changes Python callers only. The deleted
// `object_lifetime._expire` had no other caller; the R6 harness observes
// the expiry's splash at the C death bodies' seam (death_native.h).
//
// THE LIFETIME STEP (the deleted body, statement for statement): a
// DamageableObject's life time is its record's member (C runtime phase 2
// Task 8, objects_native.h; the deleted OwnedScalar(float)): the main thread
// checked first (objects::main_only, as SetLifeTime), then `life -= dt` on
// the record; any other object's `getattr(obj, "_life_time", None)` (an
// AttributeError reads None) -> None drops the object, `life -= dt`
// (PyNumber_InPlaceSubtract), `obj._life_time = life` (PyObject_SetAttr:
// an attribute of its own); `life > 0.0` keeps it, else the C expiry
// (death_native.h expire).
//
// THE ROCK SKIP: `rock.GetContainingSet() is None or rock.IsDead()` read as
// the state those C getters read (spec §6.2: `_containing_set` and `_dead`,
// record members since C runtime phase 2; an OwnedRef and an OwnedScalar
// before, both deleted): objects::containing_set_of, then the record's
// `_dead` (a rock with no record raises ValueError): a patch of
// GetContainingSet or IsDead is not seen (the patch rule: a state read;
// spec §5.4).
//
// NO NATIVE CONTEXT is pushed around any C call above (Stage 8 ruling: these
// walks were never Stage 4 exit drivers; spec §6.2). Their profiler scopes
// (death.lifetime, dmg.cascade, gl.rock_death) are the callers' and stay.
//
// GC (our design; Review Focus 3): each table is a
// process-wide C root, never reachable from a Python object, exactly as the
// deleted module lists (`_timed`, `_active`, `_dying`, reachable from their
// modules) were roots: an entry's object is kept alive by the table either
// way, and no cycle can run through a root no Python object references. So
// nothing here is GC-tracked. The tables are emptied where the lists were
// (the modules' reset(): host_loop.reset_mission_state, mission_change,
// tests/conftest.py through tests/helpers/in_flight.py).
//
// Main thread, the GIL held.
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::countdown_walks {

// Add the bindings to `m`. Throws (pybind) on failure.
void install(pybind11::module_& m);

// subsystem_cascade.schedule(ship) for native callers (the death check, C
// runtime phase 2 Task 12 slice 3): the gate, then identity dedupe and
// append. 0, or -1 with a Python error (the gate's).
int cascade_schedule(PyObject* ship);

// rocks.death.is_dying_rock(rock) for native callers (rock promotion's
// _reap, promotion_native.h; C runtime phase 2 T19b S6): `rock` is in the
// rock death table (by identity). No Python call, no error.
bool rock_is_dying(PyObject* rock);
// rocks.death.begin's `_dying.append({"rock": rock, "time_left": life})`
// for the C rock death (rocks_native.h THE ROCK DEATH; T20 slice 20-R2):
// the binding rock_death_begin's body. No error.
void rock_begin(PyObject* rock, double life);

// object_lifetime.register(obj) for native callers (DamageableObject's C
// SetLifeTime; OVR-1 fix round 1 F4: no lookup of the module attribute, so a
// patch of it changes Python callers only): None ignored, identity dedupe,
// then append. 0, or -1 with the Python error (a C++ exception translated:
// cxx_errors.h).
int lifetime_register(PyObject* obj);

}  // namespace dauntless::host::countdown_walks
