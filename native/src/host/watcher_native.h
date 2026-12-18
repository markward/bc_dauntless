// native/src/host/watcher_native.h
//
// FloatRangeWatcher, native (T20 slice 20-W; Ruling T10-2 M1, CPA-2; C
// runtime phase 2 spec §5.4 "no Python accessor layer").
//
// `_dauntless_host.FloatRangeWatcherBase` is a C type whose struct is the
// watcher: its own value (`has_value`: an adopted watcher's value is its
// owner's RECORD's, subsystems_native.cc THE WATCHERS), the checks (an
// ordered vector of {id, threshold, direction, event}, the event held), the
// next id, the event manager, the constructor's `owner` and the adoption.
// engine/appc/float_range_watcher.py's FloatRangeWatcher derives it and
// keeps only its FRW_* class constants; its SDK methods (AddRangeCheck,
// RemoveRangeCheck, GetWatchedVariable) and the EXTENSION `_update` are the
// method table's (methods/watcher.def), the functions below. The deleted
// Python layer -- the `_value` data descriptor (_WatchedValue), the
// `_maybe_adopted` / `_guard` helpers, `_fire_crossed` / `_crossed` /
// `_fire` / `_resolve_manager` / `_update_queued` -- is these bodies, in
// the deleted Python's order (below).
//
// ADOPTION (THE ONE ADOPTION RULE, adopted_of): 1 a subsystem's condition
//   watcher (`cond_owner`, `cond_which`: its GetConditionWatcher /
//   GetCombinedPercentageWatcher, made and adopted by C), 2 a shield
//   generator's or a power plant's (`watch_owner`, `watch_index`: made and
//   adopted by their C __init__), 3 a pulse cannon's charge watcher (the
//   constructor's / weapon_init's `owner`, whose `_charge_watcher` slot
//   holds this watcher NOW). 0 nobody. Only C writes the adoption (adopt,
//   set_owner); the TEST-ONLY writer refuses it.
//
// ORDER (the deleted bodies, statement for statement):
//   _update(new)  the main-thread rule; new = float(new); no checks: the
//                 value written, done; old = the value (AttributeError
//                 "_value" when there is none); an `owner` and the effect
//                 queue deferring: the value written, then WATCH(self, old,
//                 new) appended, done; else fire_crossed(old, new) THEN the
//                 value written.
//   fire_crossed  the checks SNAPSHOT (a handler that adds or removes one
//                 cannot change the walk); per check in insertion order,
//                 downward `old >= t > new` / upward `old < t <= new`, its
//                 direction compared with the Python class's FRW_BELOW then
//                 FRW_ABOVE (read at each check), any other direction
//                 either way; a hit: event.SetFloat(new) (an attribute call:
//                 SetFloat is Python), then the manager -- the watcher's, else
//                 App.g_kEventManager read now (any Exception reading it: no
//                 manager) -- and, unless None, its AddEvent(event): the C
//                 AddEvent of an App manager (resolve_fixed + call_fixed:
//                 the App-call observer never saw this post, Rulings CPA-55,
//                 CPA-66), a test double's attribute. Errors propagate.
//   The value write: an adopted watcher whose record takes it -- the
//   record's (its own copy dropped); else its own.
//
// THREADS (CPA-53): every write -- AddRangeCheck, RemoveRangeCheck,
// `_update`, the record value write, the TEST-ONLY raw write -- checks the
// main thread FIRST (RuntimeError "... nothing was written"): an adopted
// watcher through its owner's rule (subsystems main_only), any other with
// its own text. Reads are not checked. The constructor writes only the new
// object (not checked).
//
// GC (W-7): the struct holds its events, its manager, its owner and its
// adopter (a cycle: owner -> its instance dict slot -> watcher -> owner);
// the type is GC-aware, traverse visits all of them, clear drops them.
//
// CPA-66: a read copies the struct (the checks with their events held)
// before its first allocation; a walk holds a snapshot, never an iterator
// into the live checks, across any call that can run Python.
//
// TEST ONLY (tests/helpers/watcher_members.py): watcher_members(w) -> dict,
// watcher_set_members(w, **members) (raw; refuses `checks` and the
// adoption), watcher_set_fire_observer(fn_or_None): with fn set, every
// fire_crossed is handed to fn(watcher, old, new, body) in place of its
// walk, and fn may call body() (Ruling OVR-6's wrap shape); the per-test
// reset clears it (tests/helpers/in_flight.py TEST_SEAMS).
//
// GIL held for everything here.
#pragma once

#include <Python.h>

#include <cstdint>
#include <vector>

namespace dauntless::host::watcher {

// Add FloatRangeWatcherBase and the TEST-ONLY functions to `module`: 0, or
// -1 with a Python error.
int install(PyObject* module);

// Whether `o` is a watcher (FloatRangeWatcherBase or a subclass).
bool is_watcher(PyObject* o);

// engine.appc.float_range_watcher.FloatRangeWatcher, BORROWED (held for
// the process from its first use), or nullptr with an error.
PyObject* python_class();

// FloatRangeWatcher(initial), NEW.
PyObject* make(double initial);

// THE ONE ADOPTION RULE: 0 nobody, 1 a condition watcher, 2 an owned one
// (a generator's or a plant's), 3 a pulse cannon's charge watcher; *owner
// BORROWED, *slot its which / index (0 for 3). -1 with an error.
int adopted_of(PyObject* w, PyObject** owner, long* slot);

// `w` adopted by `owner` as kind 1 (slot: which) or 2 (slot: index). 0.
int adopt(PyObject* w, PyObject* owner, int kind, long slot);
// `w`'s constructor owner (a pulse cannon's: kind 3 while its slot holds
// `w`). 0.
int set_owner(PyObject* w, PyObject* owner);
// For an adopted watcher whose owner's record checks it (push_owned_watch):
// the adoption's raw fields. *kind2_owner is `watch_owner` (BORROWED, or
// nullptr), *index `watch_index`, *other true when it also has a
// `cond_owner` or an `owner`.
void owned_fields(PyObject* w, PyObject** kind2_owner, long* index, bool* other);

// Its own value: 1 with *out, 0 none.
int own_value(PyObject* w, double* out);
void drop_own_value(PyObject* w);

// The number of checks.
std::int64_t check_count(PyObject* w);
// The checks as the record encodes them, appended to *out: per check its
// threshold and direction code (2 FRW_BELOW, 1 FRW_ABOVE, 3 any other:
// fire_crossed's order of tests), read from a snapshot. 0, or -1.
int encode_checks(PyObject* w, double* count, std::vector<double>* out);

// The main-thread rule for a write of `w` (`what`: the method). 0, or -1.
int guard(PyObject* w, const char* what);

// `_update`'s body after the guard and float(): 0, or -1.
int update(PyObject* w, double new_value);
// `w._update(v)` as native code calls it (option A: the C body, the guard
// first; a patch or override of `_update` is never called): a `w` that is
// no watcher raises TypeError naming `what`. 0, or -1.
int native_update(PyObject* w, double v, const char* what);
// The crossings between `old` and `new` (the observer seam first): 0, or -1.
int fire_crossed(PyObject* w, double old_value, double new_value);
// fire_crossed for a delivery's slot `w` and its operand objects: a `w`
// that is no watcher raises TypeError naming `kind`. 0, or -1.
int deliver_crossed(PyObject* w, PyObject* old_v, PyObject* new_v, const char* kind);

// The method table's entries (methods/watcher.def).
PyObject* add_range_check(PyObject* self, PyObject* const* args, Py_ssize_t nargs);
PyObject* remove_range_check(PyObject* self, PyObject* check_id);
PyObject* get_watched_variable(PyObject* self, PyObject*);
PyObject* py_update(PyObject* self, PyObject* new_value);

}  // namespace dauntless::host::watcher
