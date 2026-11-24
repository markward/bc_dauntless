// native/src/host/sensor_contacts_native.h
//
// THE PLAYER'S CONTACT MANAGER: ITS STATE AND ITS SMALL ENTRIES IN C
// (C runtime phase 2 T19b part B slice S3; Rulings T19b-1, T20k-1 B-2 / B-3,
// CPA-49 B-2a / NB-2, CPA-53). engine/appc/sensor_contacts.py's docstring is
// the authority for WHAT the manager does; this file holds its state and
// the entries that module binds under its old names: reset, is_pending,
// current_player, _sensors_of, player_knows, shows_identity,
// concealed_since, schedule_scan, on_exited_set, _sync_player.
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
// Python's own `except Exception: False`). No production caller and no
// test passes either (probed at this slice).
//
// THREADS (Ruling CPA-53): every entry that writes the state checks the
// main thread FIRST, before any argument is read: reset, schedule_scan,
// on_exited_set, _sync_player, the private writers and the two test seams.
// The readers check nothing of their own.
//
// CALLS: the App methods by their C functions (method_table's fixed
// entries: a patch or an override is never consulted); the clock is
// sensor_queries::occ_now; engine Python that stays is called BY NAME at
// each call (callout.h): engine.core.game.Game_GetCurrentGame,
// sensor_media.medium_unknown, sensor_dials.get, contact_refresh.mark_dirty,
// unknown_labels.release / reset.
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

// current_player(): the current game's player (NEW; None for no game, no
// player, or any Exception on the way). nullptr only for a BaseException
// that is no Exception.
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

}  // namespace dauntless::host::sensor_contacts
