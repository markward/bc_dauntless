// native/src/host/method_table.h
//
// The generated per-family App method tables (C runtime phase 2 Task 6;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.2 "The method table", §10 "Method table source").
//
// ONE C declaration per family, an X-macro file
// native/src/host/methods/<family>.def, generates the registry here; every
// later task adds its methods only through its family's `.def`
// (methods/families.inc lists the families, in registry order). Entry form:
//
//   METHOD(Class, Name, c_function, flags)
//       `Class.Name` is bound to `c_function`, a C function of the flags'
//       calling convention (METH_NOARGS, METH_O, or METH_FASTCALL |
//       METH_KEYWORDS; any signature, cast here). It runs inside its
//       cxx_errors::guarded trampoline (cxx_errors.h THE GUARD; the macro
//       in method_table.cc wraps every row, keyed by the function, so
//       `Entry::impl.fn` is the trampoline everywhere it is read). Name
//       the function itself: no cast, no lambda
//       (tests/unit/test_raw_entry_guard.py). Two more forms of
//       `c_function` keep the Stage 4a bindings:
//         SLOT(attr)               exactly `return self.<attr>`
//                                  (method_getters.h, install_slot_getter)
//         GLOBAL_CALL(global, call) exactly `return <global>.<call>()`, the
//                                  global looked up at call time in the
//                                  class's defining module
//                                  (method_getters.h, install_global_call)
//       A template argument list holds a comma: parenthesise the function,
//       `(store_column<1, false>)`.
//   DOC(Class, Name, "text")
//       The descriptor's __doc__ (none without one).
//   ENGINE(Class, Name, "Tnn: why")
//       Marks an entry whose name is NOT on its class's BC surface
//       (engine/appc/app_surface_generated.py) with the task that removes
//       it. Ruling: allowed only with a removal track, and the END state of
//       the programme has none (tests/unit/test_method_table.py). No entry
//       is ENGINE since T20 slice 20-L: the form, its expansion
//       (method_table.cc) and the `.def` headers' mention of it are kept as
//       documented machinery (T20 slice 20-Z decision).
//   EXTENSION(Class, Name, "why")
//       Marks an entry whose name is NOT on its class's BC surface but is a
//       permanent Dauntless extension of it the engine relies on (C runtime
//       phase 2 Task 7: the property family's hoisted accessors -- an icon
//       setter on SubsystemProperty where BC has it on WeaponProperty, the
//       physical-parents spec's SetPhysicalParent, ...). Not removed: the
//       set is pinned by tests/unit/test_method_table.py (EXTENSIONS), so
//       adding one is deliberate. An entry is never both ENGINE and
//       EXTENSION.
//
// The Python side (engine/appc/c_getters.py) asks this registry for a
// class's entries and installs each as an ordinary class attribute; there
// is no Python twin of the table.
//
// THE RULE (the phase 2 TARGET; programme spec §3.2, spec §10 "Native
// callers of a patched or subclass-overridden App method"): a patch or
// subclass override changes Python callers only; native code calls the C
// function (`entries()[i].impl.fn`, or the body it names directly), never
// the class attribute. Task 6 introduced the registry and the rule, and
// every task since removed a reader that honoured a patch, an override or
// an instance attribute (the notes below). One is kept by ruling: not an
// honour owed to a task but a Python-implemented App method, which native
// code must call by attribute or the engine's own classes would stop
// working. These existing native readers still honour one, by calling the
// name outright:
//   event_bus.cc     ProcessEvent on the destination (the dispatch's
//                    destination step): a Python-implemented App method
//                    (engine TGAction / TGSequence / TGActionManager /
//                    CharacterClass / _STStylizedWindow / STWarpButton
//                    implement it in Python over the C chain), kept by
//                    Ruling T20-25 L-3 (a) (Mark, 2026-11-24)
// (T20 slice 20-L, commit L-A-C2, removed the event bus's other honours
// under Ruling T20-25 L-3 (a): an event's GetEventType / GetDestination are
// the SLOT getters' C functions the App class declaring them installed
// (resolve_slot below; event_bus.cc event_getters), and a
// TGPythonInstanceWrapper's GetPyWrapper / _owner_gone the stock bodies
// inline, a subclass's override never called; only an event or wrapper no
// App class declares the name on -- a duck -- is asked by attribute.)
// (T20 slice 20-L, commit L-A-C1, removed the target menu fallback's
// `cand.GetName()` attribute call: a candidate ship's GetName is
// ObjectClass's C function through call_native, ships_native.cc
// target_from_menu; only an object no App class declares it on is asked by
// attribute.)
// (T19b part B slice S5 removed the contact refresh's GetTranslate honour:
// an ObjectClass observer's position is the transform store's, GetTranslate's
// C body; contacts_refresh.cc observer_position.)
// (Ruling OVR-1 slice 4g removed the root-done op's `ship.ClearAI()`
// attribute call, under Mark's consent #8 (it moved the AI vectors whose
// scenes give ships ClearAI overrides): ShipClass's C ClearAI through
// call_native, seen by the AI walk recorder at the App-call observer.)
// (Ruling OVR-1 slice 3e removed the native target rating's and
// TestCourseOverride's `self.pCodeAI.GetShip()` attribute call: the AI
// node's C GetShip, ai_native_objects.h sdk_get_ship; the AI walk recorder
// sees it through that function's TEST-ONLY observer.)
// (Ruling OVR-1 slice 2b removed every native post's attribute call:
// AddEvent is TGEventManager's C function, event_bus.h post. A manager no
// App class declares it on -- a test's stand-in -- is refused, TypeError,
// nothing posted (CPA-80, T20 slice 20-Z2; a FloatRangeWatcher's crossing
// too). Tests observe posts through the TEST-ONLY post observer or a real
// manager, tests/helpers/event_posts.py recording_manager.)
// (Ruling OVR-1 removed the tick queues' alert drain's attribute call: a
// queued level is applied by ShipClass's C SetAlertLevel (call_native).)
// (Ruling OVR-1 removed THE BLOCKER's planet rows' override arms
// (getters_rosters.cc, objects::is_stock_method): a planet that is an
// ObjectClass is read through its C functions; k2_planets_vectors was
// re-recorded once under the rule.)
// (Task 8 removed the collision roster's radius filter (getters_rosters.cc)
// and the frames table's (frames_rows.cc) reads: an ObjectClass is read
// through its C functions on its native record, objects_native.h; only an
// object that is no ObjectClass -- a debris chunk, a test double -- is
// asked by attribute.)
// (Task 7 removed GetMaxCondition's `prop.GetMaxCondition()`: a property
// template's value is read by its C function, properties_native.h
// max_condition_value; only a `_property` that is no property template --
// a test double -- is still asked by attribute.)
// (Task 9 removed GetConditionPercentage's `self.GetMaxCondition()`,
// ShipClass.IsCloaked's `cloak.IsCloaked()` and
// GetCombinedConditionPercentage's `self.GetConditionPercentage()`: a
// subsystem's methods are its C functions over its native record,
// subsystems_native.h; the getters a subsystem asks of its property or
// its children -- its SetProperty copy, the power plant's limits, the
// repair bay's values, the WeaponSystem aggregates, GetChildSubsystem by
// name -- are the C function this table installed on the first App class
// of the object's MRO (resolve_fixed below, keyed by the class object), so
// a patch of the DECLARING class is never called either (Task 9 fix round
// 1, review I2). Only an object no App class on whose MRO declares the
// name -- a test double, a template's data bag -- is asked by attribute.)
// (Task 13 removed GetRelativePositionInfo's GetWorldLocation /
// GetWorldRotation: the store getters' C functions are read, always. The
// ship family's own C methods (ships_native.h) call each other's C functions
// and, on another App object, the C function resolve_fixed finds -- a
// weapon's too since Task 11c, which removed the weapon join.)
// (Task 18 removed the native target rating's attribute calls: the ship's
// GetTarget / GetShields / GetHull / Start/Next/EndGetSubsystemMatch /
// GetContainingSet, the objects' GetName, the shield's GetShieldPercentage
// and the systems' GetCombinedConditionPercentage are the C functions
// call_native resolves; the native TestCourseOverride's App calls are made
// the same way from the start.)
// (Ruling OVR-1 unified every native read of GetObjID -- a SLOT getter, no
// fixed entry -- on ONE C function, object_ids.h obj_id: an App object's
// `_obj_id`, a debris chunk's record, TGCondition's C function; only an
// object that is no App object is asked by attribute.)
// (Task 11 removed Torpedo.GetTargetID's `target.GetObjID()` and StartFiring's
// stock-descriptor capture of the weapon systems' owned fields: the
// target's C function is called, and the engage's writes are the weapon
// family's C functions, weapons_native.h.)
// (Checkpoint A sweep A8c-4 removed the native callers' remaining attribute
// calls of C App methods (plan M1-M21 and the guard's findings): the
// torpedo registry, the launch, the weapons' and the repair add's ncall
// helpers (call_native, every calling convention), the sets' GetObject
// (objects_native.h set_object_named: only the null set, BC's NULL pSet,
// keeps its engine search by attribute), the group and delete broadcasts'
// GetName, PlaceObjectByName, the rating's ObjectGroupWithInfo_Cast,
// AddCondition's RegisterExternalFunctions, the audio and scene reconciles'
// owner / player sets, the AI walk's HasFocus and GetScriptInstance, the
// internal blast, the severance, a hull chunk's parent and the rock ghosts'
// row-less ObjectClass peers (tests/unit/test_checkpoint_a_c_lookups_
// a8c4.py). An object no App class declares the name on is still asked by
// attribute; tests/unit/test_native_lookup_guard.py keeps the inventory.)
// A new native reader follows the rule from the start (no new entry here).
//
// Python surface (raw METH_FASTCALL):
//   method_table(class_name) -> ((name, id), ...)   in .def order; () when
//                                                    the class has none
//   method_table_classes() -> (class_name, ...)      registry order
//   method_table_families() -> (family, ...)         registry order
//   method_table_info(id) -> {class, name, id, family, kind, reads, flags,
//                             engine, extension, doc, fn}
//                                                    (tests, install_all)
//   install_method(cls, id, globals) -> None         c_getters.install
//   method_table_call(id, obj, *args)                TEST ONLY: the entry's
//                                                    C function called as
//                                                    native code calls it
#pragma once

#include <Python.h>

#include <cstddef>
#include <initializer_list>
#include <span>

namespace dauntless::host::method_table {

enum class Kind : unsigned char { kFixed, kSlot, kGlobal };

// What METHOD's `c_function` names.
struct Impl {
    Kind kind = Kind::kFixed;
    PyCFunction fn = nullptr;  // kFixed
    const char* a = nullptr;   // kSlot: the attribute; kGlobal: the global
    const char* b = nullptr;   // kGlobal: the method called on it
};

struct SlotRead {
    const char* attr;
};
struct GlobalCall {
    const char* global;
    const char* call;
};

// Any C function pointer, as the PyCFunction a PyMethodDef holds (the
// flags say how CPython calls it).
template <class F>
Impl impl(F* f) {
    return Impl{Kind::kFixed, reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(f)),
                nullptr, nullptr};
}
inline Impl impl(SlotRead s) { return Impl{Kind::kSlot, nullptr, s.attr, nullptr}; }
inline Impl impl(GlobalCall g) { return Impl{Kind::kGlobal, nullptr, g.global, g.call}; }

struct Entry {
    const char* family;
    const char* cls;
    const char* name;
    const char* id;  // "Class.Name": a fixed getter's id (method_getter_target)
    Impl impl;
    int flags;
    const char* doc;     // DOC's text, or nullptr
    const char* engine;  // ENGINE's removal track, or nullptr
    const char* extension;  // EXTENSION's reason, or nullptr
};

// Every entry, in registry order (families in families.inc order, each in
// .def order). EMPTY when the declaration is inconsistent
// (method_table_link.h): an inconsistent table is refused, never half-used.
std::span<const Entry> entries();

// 0 when the declaration is consistent, else -1 with SystemError naming
// every problem. host_bindings.cc calls it at module init, so an
// inconsistent table fails the import.
int check();

// The fixed entry whose id is `id`, or nullptr.
const Entry* find_fixed(const char* id);

// THE NATIVE CALL (THE RULE below): the fixed entry install_method put on
// `cls` under `name`, or nullptr. Keyed by the class object, never its name,
// so a same-named class of a mod or a test is not an App class.
const Entry* installed_fixed(PyTypeObject* cls, const char* name);
// The C function `obj.<name>` resolves to as native code calls it: the
// installed entry of the first class on `obj`'s MRO that has one, or
// nullptr (no App class on the MRO declares `name`: a test double, a
// template's data bag). A patch of that class's attribute, a subclass's
// Python override and an instance attribute are never consulted.
const Entry* resolve_fixed(PyObject* obj, const char* name);
// THE NATIVE READ OF A SLOT ENTRY (T20 slice 20-L): the C function of the
// SLOT entry install_method put on the first class of `t`'s MRO that has one
// for `name` -- the slot getter's trampoline, called as fn(obj, nullptr) --
// or nullptr (no App class on the MRO declares it: a duck). A patch, a
// subclass's Python override and an instance attribute are never consulted,
// as resolve_fixed. Keyed by the class object. A SLOT entry is no fixed
// entry: resolve_fixed and call_native never find one (their callers' SLOT
// names keep their own readers: object_ids.h obj_id, event_bus.cc).
PyCFunction resolve_slot(PyTypeObject* t, const char* name);
// resolve_fixed's answer as call_native remembers it: per (type, name)
// under the type's version tag, so a class moved onto (or off) an App class
// renews it. The same entry resolve_fixed finds, or nullptr.
const Entry* resolve_native(PyObject* obj, const char* name);
// `e`'s C function called with no arguments on `obj` (NEW, or nullptr).
PyObject* call_fixed0(const Entry& e, PyObject* obj);
// `e`'s C function called on `obj` with the `nargs` positional `args`, as
// CPython calls the descriptor (its flags' convention; METH_NOARGS / METH_O
// refuse a wrong count with the descriptor's TypeError). NEW, or nullptr.
PyObject* call_fixed(const Entry& e, PyObject* obj, PyObject* const* args, Py_ssize_t nargs);
// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (THE RULE): resolve_fixed's
// C function; only when no App class on obj's MRO declares `name` (a test
// double, an SDK object, an App method no family has made C yet) the
// attribute, called. `pyname` is `name` as a str (the attribute's key).
// NEW, or nullptr.
PyObject* call_native(PyObject* obj, const char* name, PyObject* pyname, PyObject* const* args,
                      Py_ssize_t nargs);
// call_native with `name` interned here (and released after the call): the
// families' one `ncall` (C runtime phase 2 hygiene, Task 5 slice 5G; Ruling
// H-30: method_table owns it, as it owns call_native). NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args);

// The TEST-ONLY App-call observer (OVR-1 slice 3e; the AddEvent seam's
// shape, Ruling OVR-6): with `fn` set, every call_native call is handed to
// fn(obj, name, args, body) in place of its body (`args` a tuple) and fn
// calls body(obj, *args); nullptr clears it (one null check). Its scope,
// both ways: it is PROCESS-WIDE while set (every call_native of every
// family: the death walk, the tick queues, breakup, rocks, the event bus),
// and it sees ONLY call_native: a C function called directly (call_fixed /
// call_fixed0, a family's own C entry) never reaches it. Python:
// method_table_set_call_observer(fn_or_None); the conftest per-test reset
// clears it.
void set_call_observer(PyObject* fn);

// The functions above, for host_bindings.cc to add to the module.
std::span<PyMethodDef> method_defs();

}  // namespace dauntless::host::method_table
