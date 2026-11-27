// native/src/host/properties_native.h
//
// PROPERTY TEMPLATES ARE NATIVE OBJECTS (C runtime phase 2 Task 7, the Track
// 0 proof family; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-
// native-objects-design.md §5.1, §10 "Property catch-all", "Native base
// type", "Method table source").
//
// engine/appc/properties.py's 29 classes are shadows over a native record:
// the combat mirror's Property row (dauntless/combat/mirror.h, THE NATIVE
// PROPERTY OBJECT; its typed members dauntless/combat/property_members.h).
//
//   THE RECORD is made with the template: TGModelProperty.__init__ is this
//   file's C function (installed by property_install), so every template --
//   a factory's or a class called directly -- has one, bound to its native
//   base (native_base::bind: handle_of(prop) is a Property handle) and in
//   the row object table. A Python subclass whose __init__ never calls ours
//   gets its record at its first C method (record_of). The shadow owns it:
//   its dealloc records the free, applied at the drain (combat_unregister).
//   A test's combat_clear / forget_rows leave it alone (Mirror::clear,
//   rowobj::clear): a template outlives the per-test reset.
//
//   EVERY APP METHOD of the 29 classes is a C function here, installed from
//   the property method table (methods/property.def): the typed members
//   convert as the deleted Python setters did (float(v), int(v), str(v), a
//   TGPoint3 copy, a colour's four floats) and are read back as fresh
//   objects. The values a kernel reads are written into the record by the
//   setter itself (no push): MaxCondition (+ _set, _ok), the five power
//   values (power_props_ok), the two repair values (repair_props_ok),
//   Groups (groups_ok), the firing chains (chains_ok). Native readers --
//   the kernels through Mirror::property, ShipSubsystem.GetMaxCondition
//   (getters_rows.cc, max_condition_value) -- read the record or the
//   mapping directly: a patch or subclass override of a property method
//   changes Python callers only (programme spec §3.2).
//
//   THE CATCH-ALL (spec §10 "Property catch-all"; our design, the deleted
//   TGModelProperty.__getattr__'s rules exactly): TGModelProperty.__getattr__
//   is this file's C function. `Set<F>(*args)` stores args[-1] under
//   (F, key(args[:-1])) in the template's instance-dict mapping
//   (`__dict__["_bag"]`, a dict; IndexError for no args); `Get<F>(*args)`
//   reads (F, key(args)), None when unset; any other missing name raises
//   AttributeError. key() is the args tuple, or (unhashable args) the tuple
//   with each unhashable element replaced by its repr. The BC bag names
//   (SetMaxCondition, SetGenus, ... : property.def's NAMED) are real C
//   methods over the same mapping and key, so their exact value is the
//   answer (SetMaxCondition("bad") reads "bad"); a kernel-read one also
//   refreshes the record. read_indexed_setter_args(prop, field, index) --
//   `property_indexed_args` -- reads the trailing args of the last
//   `Set<field>(index, *args)`.
//
//   THE MASK: _dauntless_host.PropertyMask(name), a non-data descriptor whose
//   read raises AttributeError, put on TGModelProperty for every public name
//   a base defines (engine/appc/properties.py _mask_inherited_names), so the
//   catch-all answers it (Task 5: the property surface did not change when
//   TGModelProperty became a TGObject).
//
// SDK-forced and engine Python called out (each a call by name, as the
// deleted bodies made it): SetTorpedoScript(0, ...) calls launch_cache.h's
// push_slot0(prop) (the deleted native_combat.push_slot0_launch: it imports
// the SDK projectile module, then writes the record's slot-0 launch); SetName and
// SetPhysicalParent bump articulation's part-slot generation (the C
// part_slots::bump_c, part_slots.h; T20 slice 20-I3a); the dev colour tracker's
// record() when property_color_tracking is on.
//
// THREADS. A write of a kernel-read value, and a record's allocation, refuse
// (RuntimeError) while a released compute runs (THE COMPUTE TRIPWIRE,
// mirror.h): a kernel may be reading the record. Otherwise any thread with
// the GIL may call (the deleted push queued an off-main write; no caller
// writes a template off the main thread). The GIL is held throughout.
#pragma once

#include <Python.h>

namespace dauntless::host::properties {

// Interns names and adds the module surface: property_install,
// property_indexed_args, property_torpedo_script, property_color_tracking
// and the PropertyMask type. 0, or -1 with a Python error.
int install(PyObject* module);

// ShipSubsystem.GetMaxCondition's `prop.GetMaxCondition()` for a native
// property template, as its C method answers it (the mapping's exact
// value, None unset): 1 with *out a new reference; 0 when `prop` is no
// property template (the caller makes the Python call); -1 with an error.
int max_condition_value(PyObject* prop, PyObject** out);

// property_set_slot0(prop, state, speed)'s body: the template's slot-0
// launch written into its record (TypeError for a non-template; the main-
// thread rule, THE COMPUTE TRIPWIRE). The launch cache's write
// (launch_cache.h; T20 slice 20-I2a). None (NEW), or nullptr with the error.
PyObject* set_slot0(PyObject* prop, PyObject* state, PyObject* speed);

// ── The method table's C functions (methods/property.def) ───────────────────
// Declared by the templates and functions in properties_native.cc; the .def
// names them as properties::<fn>. Calling conventions: METH_NOARGS getters
// (self, nullptr), METH_O setters (self, value), METH_FASTCALL |
// METH_KEYWORDS for several arguments (self, args, nargs, kwnames; no
// keyword is accepted).

}  // namespace dauntless::host::properties

#include "properties_native_fns.h"
