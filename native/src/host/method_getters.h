// native/src/host/method_getters.h
//
// C method descriptors for the App getters (native App layer Stage 4a;
// spec docs/superpowers/specs/2026-11-15-native-app-stage4a-getters-design.md
// §2.2-2.3). BC's SWIG layer bound each App method straight onto an Appc C
// function, so an SDK call ran no Python frame; this is that binding for our
// App classes. The install table is engine/appc/c_getters.py.
//
// install_slot_getter(cls, method_name, attr_name, doc) puts on `cls` a real
// method_descriptor (PyDescr_NewMethod, METH_NOARGS) named `method_name`.
// `obj.method_name()` takes CPython's method-descriptor call path: no Python
// frame for the method itself, no bound-method object. (The read it makes
// may still run Python: a Python data descriptor of that name, such as
// GetTarget's TruthField.__get__, a property or __getattr__ runs as it
// would under the Python body.) Its result is EXACTLY
// PyObject_GetAttr(obj, attr_name), the Python body `return self.<attr>`:
// instance dict, the type's descriptors, __getattribute__ and __getattr__,
// all as Python orders them.
//
// The one shortcut, a direct instance-dict read, is taken only where it is
// provably the same answer: the receiver's type resolves __getattribute__
// to object's and has NOTHING named attr_name anywhere on its MRO (CPython's
// LOAD_ATTR_INSTANCE_VALUE rule: a class attribute can become a data
// descriptor without the class's version changing), and every key of the
// instance dict is an exact str (so the lookup runs no Python code, and a
// miss followed by PyObject_GetAttr is unobservable). The type half is a
// fact about the type, decided once per type version (the owner's at
// install, a subclass's on its first call; a class change bumps its version
// tag and re-decides), never per call. The dict is read with the combat
// scans' helper (instance_dict.h: managed dicts on 3.11-3.14); where it
// cannot answer, the call is PyObject_GetAttr. The free-threaded build
// always calls PyObject_GetAttr (platform: the verdict cache is unlocked).
// In practice the shortcut serves only GetObjID on registered objects (its
// dict is built at registration, and nothing named _obj_id is on the MRO).
// The other Stage 4a getters take PyObject_GetAttr: their attribute is an
// owned-field descriptor on the class (GetContainingSet, GetAI, GetShields,
// GetHull, GetCloakingSubsystem, GetTarget), or the receiver's managed dict
// is never built (events, timers, fresh AI nodes). So the per-call saving
// is the descriptor call (no frame for the getter, no bound method); the
// dict shortcut is incidental, and 4b's NativeField-backed getters never
// reach it as written.
//
// It is an ordinary class attribute (the Appc contract; our design): a
// subclass's own method wins, an assignment replaces it, and nothing gates
// or re-checks it per call (no switch, no fallback; SIG-235).
//
// install_global_call(cls, method_name, globals, global_name, call_name,
// doc) is the same binding for UtopiaModule.GetGameTime: a method_descriptor
// whose call is exactly the Python body `return <global_name>.<call_name>()`
// of a function whose globals are `globals` -- the global looked up at CALL
// time (that dict, then the function's builtins; NameError as CPython's),
// then the method called as LOAD_METHOD calls it. Tests replace the global
// and its method, and both steer it.
//
// install_fixed_getter(cls, method_name, getter_id, doc) (Stage 4b; spec
// docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-design.md
// §2.1) puts on `cls` a method_descriptor bound to one C function from
// method_getters.cc's fixed table (kFixed), METH_NOARGS or METH_O (or
// METH_FASTCALL | METH_KEYWORDS for a body with optional arguments,
// PhysicsObjectClass.GetVelocity's `space`): a getter
// whose body is its own C code (a store or row read, a computation). The
// function carries no per-install state, so it is the same for every class
// it is installed on; an unknown getter_id raises KeyError. The table is
// engine/appc/c_getters.py's _fixed(). method_getters.cc builds with
// -ffp-contract=off, so its float arithmetic rounds as Python's does.
//
// Python surface (raw METH_FASTCALL):
//   install_slot_getter(cls, method_name, attr_name, doc) -> None
//   install_global_call(cls, method_name, globals, global_name, call_name,
//                       doc) -> None
//   install_fixed_getter(cls, method_name, getter_id, doc) -> None
//   slot_getter_path(obj, cls, method_name) -> "dict" | "getattr"   (tests)
//   slot_getter_pool() -> (trampolines used, capacity)              (tests)
//   method_getter_target(descr) -> None | (cls, method_name, reads)
//                                     (c_getters.install_all's check;
//                                     reads "fixed:<id>" for a fixed getter)
//   type_tag_of(cls) -> int / type_tag_probe() -> bool /
//   _type_tag_force_fail(flag)        (tests: instance_dict.h's type_tag,
//                                     Stage 4c; the last is TEST ONLY)
#pragma once

#include <Python.h>

#include <span>
#include <vector>

namespace dauntless::host::method_getters {

// The functions above, for host_bindings.cc to add to the module.
std::span<PyMethodDef> method_defs();

// native_combat._enabled as `if _enabled:` reads it: 1 true, 0 false, -1
// with a Python error set. One exact-str lookup in native_combat's module
// dict, held from the first call (imported then); no Python runs unless the
// value is not exactly True/False (then its truthiness, as Python's) or the
// first call imports. Never a C copy of the flag (spec 4b §2.1): a
// monkeypatch steers it. Every owned-field read in a C getter tests it
// first, as the descriptors' __get__ does (pre-configure mode stays).
int combat_enabled();

// Intern the names the getters read inside type verdicts (which cannot
// report an error) and look up object.__getattribute__: 0, or -1 with a
// Python error. host_bindings.cc calls it at module init, before adding
// these functions, so a failure fails the import (final review M-4).
int init_names();

// `self._velocity` (PhysicsObjectClass's OwnedPoint) and `self._acceleration`
// (ShipClass's OwnedOptTuple), read exactly as the field's descriptor reads
// it: the owned-read helpers the C getters use (spec 4b §2.2), so
// `native_combat._enabled` is tested first and, with the mirror off and a
// live row, a value written while off (in the dict) wins over the row. For
// the native AI readers in host_bindings.cc (avoid::read_velocity,
// fire::read_acceleration). 1: the row's value (three doubles in xyz; the
// tuple's floats in *vals, non-empty); 0: the value the read gave, a new
// reference in *obj (None, the dict's value, or what PyObject_GetAttr
// returned where the fast replica does not apply); -1 with a Python error
// (the read raised).
int read_velocity_field(PyObject* self, double xyz[3], PyObject** obj);
int read_acceleration_field(PyObject* self, std::vector<double>* vals, PyObject** obj);

// `obj.GetRadius() > 0.0` as Python evaluates it (Stage 4c Task 3, the
// collision roster's radius filter): 1 true, 0 false, -1 with a Python error
// (GetRadius or the comparison raised). The body is method_getters.cc's
// ObjectClass.GetRadius where the call would reach it (decided per type
// version), else the method call; float maths in that file (R6). GIL held.
int radius_positive(PyObject* obj);

// THE BLOCKER's per-planet reads (Stage 4c Task 4; combat_k2_planets in
// host_bindings.cc), each exactly the frozen walk's
// (tests/helpers/oracle_k2_planets._k2_planet_rows), in its order:
//   k2_planet_contained   `frames.containing_set(obj) is pset`: 1 / 0 / -1
//   k2_planet_location    `c = obj.GetWorldLocation()`, then c.x, c.y, c.z
//                         as new references in xyz[]: 0 / -1
//   k2_planet_world_radius  `float(obj.GetRadius())` (collisions.
//                         world_radius of an ObjectClass): new ref / nullptr
//   k2_planet_hidden      `bool(obj.IsHidden())`: 1 / 0 / -1
// A body this file holds (GetWorldLocation, GetRadius, and IsHidden's
// `return self._hidden`) runs here where the call would reach it (per type
// version, and the instance names no such attribute); anything else is the
// call. -1 / nullptr with a Python error. GIL held.
int k2_planet_contained(PyObject* obj, PyObject* pset);
int k2_planet_location(PyObject* obj, PyObject* xyz[3]);
PyObject* k2_planet_world_radius(PyObject* obj);
int k2_planet_hidden(PyObject* obj);

// The C function of `descr` when it is a slot getter's method descriptor
// (made by install_slot_getter: a method_descriptor bound to one of the
// slot trampolines), else nullptr. Calling it as fn(obj, nullptr) is
// exactly the call `obj.<method>()` makes through that descriptor (minus
// the descriptor's receiver check and recursion count). No error set, no
// Python run. The event bus reads an event's destination with it (event_bus.h,
// spec 4d R3).
PyCFunction slot_getter_function(PyObject* descr);

}  // namespace dauntless::host::method_getters
