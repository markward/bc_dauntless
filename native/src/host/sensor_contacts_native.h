// native/src/host/sensor_contacts_native.h
//
// THE PLAYER'S CONTACT MANAGER: ITS STATE AND ITS SMALL ENTRIES IN C
// (C runtime phase 2 T19b part B slice S3; Rulings T19b-1, T20k-1 B-2 / B-3,
// CPA-49 B-2a / NB-2, CPA-53). engine/appc/sensor_contacts.py's docstring is
// the authority for WHAT the manager does; this file holds its state and
// the entries that module binds under its old names: reset, is_pending,
// current_player, _sensors_of, player_knows, shows_identity,
// concealed_since, schedule_scan, on_exited_set, _sync_player.
// And THE IDENTIFICATION COMMIT (slice S2, Ruling T20k-1 B-4):
// engine/appc/sensor_identification.py binds `_identify_one` to
// identify_one below; that module's docstring is its authority.
// And THE SWEEP (slice S4, Ruling CPA-49 NB-3): tick, the due commits, the
// sweep, the continuity clock, the lost track and the Science label sync;
// bound as `tick`, `_sweep`, `_lose_track`, `_scan_blocked`,
// `is_concealed`. The Python they replaced
// is frozen in tests/helpers/oracle_sensor_contacts.py (the reference of
// tests/unit/test_sensor_sweep_native.py and of the can_detect
// differentials' Python arm).
//
// THE SWEEP'S CONTRACT (per contact, in this order; the order of the
// events is what the SDK's handlers see): the two bands asked (the C
// IsObjectFar / IsObjectNear), then up to four ET_SENSORS_SHIP_FAR /
// NEAR_PROXIMITY posts (far entered, near entered, near left, far left),
// each a TGBoolEvent with the CONTACT as source and the sensors as
// destination, posted synchronously through the C AddEvent AFTER the
// membership is written; then the continuity clock (a known contact) or
// the passive arming (an unknown one); then the Science label. Every
// identification commits through identify_one. The walk goes over strong
// references taken first (the set's ships and planets, or pending's live
// entries), and reads the tables again after every step that runs Python.
//
// THE STATE (the deleted module globals):
//   near, far          membership (were WeakSets);
//   pending            object -> (due, by_scan), INSERTION ORDERED: a put on
//                      a present object keeps its place, a drop and a put
//                      moves it to the end (the order of
//                      ET_SENSORS_SHIP_IDENTIFIED);
//   concealed_since, scanned_at   object -> game time;
//   shown_real         object -> bool;
//   next sweep         None, or a game time;
//   player             THREE states: never recorded / recorded and alive /
//                      recorded and dead (a dead recorded player is a swap).
//
// WEAK, BY OBJECT (Ruling CPA-49 B-2a): each entry is keyed by the object's
// address with a callback-less weak reference beside it; an entry is live
// while the weak reference still answers that object. Never a row handle (a
// handle goes back to -1 while the object lives, and a row-less real object
// can be a contact), never a strong reference: a contact that dies leaves no
// live entry, and an address reused by a new object is told apart by the
// dead weak reference. Dead entries are dropped by the next write that adds
// an entry (a reader writes nothing). Identity is the key: no `__eq__` /
// `__hash__` of a contact is ever called.
//
// NO POINTER INTO A TABLE IS HELD ACROSS PYTHON: every step that can run
// Python (a by-name callout, a clock, a float(), making a weak reference,
// which can run a collection) is followed by a fresh lookup. The readbacks
// take strong references to the live objects first and build their Python
// containers after.
//
// REAL TYPES (Ruling CPA-49 NB-2; never isinstance, never an attribute
// probe): a ship is an object whose class carries ShipClass's
// GetSensorSubsystem row; a sensor array one that carries
// SensorSubsystem's IsObjectKnown row; an ObjectClass is
// objects::is_object_class. A player that is no ObjectClass is REFUSED
// (RuntimeError "...: no native record (<type>)"); a `sensors` argument
// that is no SensorSubsystem answers "not known" (the refusal, under the
// Python's own `except Exception: False`), COUNTED with the sensor
// queries' refusals (one python_rowless: Ruling CPA-54). No production caller and no
// test passes either (probed at this slice).
//
// THREADS (Ruling CPA-53): every entry that writes the state checks the
// main thread FIRST, before any argument is read: reset, schedule_scan,
// on_exited_set, _sync_player, _identify_one, tick, _sweep, _lose_track
// and the three test seams (test_put, test_set_scanned,
// test_drop_player_ref: state reset() clears); so do is_concealed and
// _scan_blocked, whose sensor queries count and whose refusal writes the
// swallow log. The other readers check nothing of their own.
//
// CALLS: the App methods by their C functions (method_table's fixed
// entries: a patch or an override is never consulted); the clock is
// sensor_queries::occ_now; engine Python that stays is called BY NAME at
// each call (callout.h): sensor_media.medium_unknown, sensor_dials.get,
// contact_refresh.mark_dirty, unknown_labels.release / reset,
// display_names.apply_display_name,
// science_scan_labels.rename_on_identify, and App's TGEvent_Create /
// ET_SENSORS_SHIP_IDENTIFIED / g_kEventManager for the commit's post; for
// the sweep, sensor_contacts._helm_exited_set and _scan_menu (the SDK's
// Helm ExitedSet and Science submenu callouts: a test's patch of one is
// seen), unknown_labels.current / placeholder, target_menu.
// STTargetMenu_GetTargetMenu (its row's `contact_for` / `targetable` and
// the SDK menu's GetButtonW / RenameButton by attribute: engine and SDK
// Python with no method rows), sensor_detection.
// ENHANCED_SENSOR_CONTEST (the module attribute, at each scan check),
// engine.appc.planet.Planet (the class a planet contact is told by) and
// App's TGBoolEvent_Create / ET_SENSORS_SHIP_FAR_PROXIMITY /
// ET_SENSORS_SHIP_NEAR_PROXIMITY. The sensor queries are the C bodies of
// sensor_queries.h (begin_tick, can_detect, in_reach, is_hidden_by_cloak,
// blocked, effective_sensor_range), counted there.
//
// NO PYTHON FUNCTION for the current player or the set's members (Ruling
// CPA-59; tests/unit/test_stage4_exit_no_python_ship_pass.py): the player
// is two field reads (engine.core.game._current_game, read by name at each
// call, then its `_player`), and the sweep's contacts come from the C set
// index (set_index::members: `list(set._objects.values())`), never
// Game_GetCurrentGame / GetPlayer / SetClass.GetObjectList. What the sweep
// still enters in Python: the band posts' event construction (TGBoolEvent
// is a Python App class), sensor_dials.get (a Python dial store), the
// by-name callouts above, and the posts' handlers.
//
// Every function: the GIL held; no C++ exception leaves it; nullptr / -1
// has the Python error set.
#pragma once

#include <Python.h>

namespace dauntless::host::sensor_contacts {

// Adds the sensor_contacts_* functions to `module`: 0, or -1.
int install(PyObject* module);

// THE C BODIES (what native callers use: a Python name bound to one of
// these entries is never looked up from C).

// current_player(): the current game's player (NEW; None for no game, for
// what holds no `_player` field, or any Exception on the way). Field reads
// only: no engine function is called (the module attribute read can still
// run Python: whatever sits in sys.modules answers it). nullptr only for a
// BaseException that is no Exception.
PyObject* current_player();

// _sensors_of(ship): the ship's sensor array (NEW; None for None, for an
// ObjectClass that is no ship, for a ship without one). nullptr: the
// refusal (no ObjectClass), or the method's own error.
PyObject* sensors_of(PyObject* ship);

// shows_identity(obj, now_gt, sensors, concealment): each optional one
// Py_None when absent. NEW (a bool; the dial comparison's own result at
// the end), or nullptr.
PyObject* shows_identity(PyObject* obj, PyObject* now_gt, PyObject* sensors,
                         PyObject* concealment);

// schedule_scan(obj, delay_s, now_gt): the main thread FIRST. 0, or -1.
int schedule_scan(PyObject* obj, PyObject* delay_s, PyObject* now_gt);

// _identify_one(sensors, obj): THE SINGLE COMMIT POINT of every
// identification path (the passive dwell, IdentifyObject's and
// ScanAllObjects' scans, ForceObjectIdentified). The main thread FIRST.
// In the Python's order, statement for statement:
//   1. None for either, a `sensors` that is no SensorSubsystem (the
//      counted refusal, Ruling CPA-54), or a
//      contact already known (IsObjectKnown, its C function; an Exception
//      from it too): 0, nothing done;
//   2. display_names.apply_display_name(obj), an Exception logged as
//      "identify display-name";
//   3. AddKnownObject (its C function), then
//      contact_refresh.mark_dirty("identified"): errors leave;
//   4. only when the sensors' owner (GetParentShip, its C function) IS the
//      current player: science_scan_labels.rename_on_identify(obj) THEN
//      unknown_labels.release(obj); an Exception logged as "identify
//      unknown-label rename";
//   5. ET_SENSORS_SHIP_IDENTIFIED posted with destination obj (the C
//      AddEvent, synchronously: handlers run here); an Exception logged as
//      "sensor identify broadcast".
// 1: newly identified; 0; -1 with the error. `sensors` and `obj` are
// borrowed: the caller holds them across the call (it runs Python).
int identify_one(PyObject* sensors, PyObject* obj);

// SHARED WITH THE PERCEPTION VERDICTS (perception_native.cc, slice S5): this
// file's own helpers, one copy.
//
// The thread FIRST: 0, or -1 (RuntimeError "<door>: off the main thread").
int require_main(const char* door);
// `o` is a ShipClass by its real type (REAL TYPES above): 1 / 0, or -1.
int is_ship_object(PyObject* o);
// `sensors.IsObjectKnown(obj)` as a truth, by its C function: 1 / 0, or -1.
// A `sensors` that is no SensorSubsystem knows nothing, COUNTED (CPA-54).
int sensors_know(PyObject* sensors, PyObject* obj);
// `obj.<name>(*args)` by the C function of obj's real class (CALLS above).
// *found is false (nullptr, NO error) when no App class on obj's MRO
// declares `name`. Else NEW, or nullptr with the error.
PyObject* call_fixed_method(PyObject* obj, const char* name, PyObject* const* args,
                            Py_ssize_t nargs, bool* found);
// A Python signature: `n` parameters, the first `max_pos` positional-or-
// keyword, the first `required` without a default. out[i] is borrowed;
// Py_None where absent. 0, or -1 (TypeError).
int parse_signature(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
                    const char* const* params, int n, int max_pos, int required,
                    PyObject** out);

}  // namespace dauntless::host::sensor_contacts
