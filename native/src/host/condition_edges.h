// native/src/host/condition_edges.h
//
// The AI activation edges' host reads that run no Python code (native App
// layer Stage 9+10 Task B1; spec docs/superpowers/specs/
// 2026-11-19-native-app-stage9-10-design.md §5.2 B-E1/E3; our design). The
// bridge op itself is aitree.cc's HostBridge (`condition_hook`);
// `verdict_state` is answered here.
//
//  - verdict_state(h, which, on): A3 review M5, B1 review I-1 and M-1. A
//    row's cached verdict on an SDK object (a ConditionScript instance's
//    Activate / Deactivate flag; kFocus, focus_edges) lets the core SKIP a
//    Python call; it is trusted only when this check, made on the classes
//    as they are NOW with no Python code run (the MRO lookups
//    `_PyType_Lookup` makes), proves it still holds: a NONE instance flag
//    when the instance's class has no such method, no `__getattr__`,
//    object's `__getattribute__` and no `__bool__` / `__len__`. Anything
//    else answers Stale; an attribute of the hook's name on the instance
//    itself answers Override. Either sends the core to the Python path (the
//    op makes Python's own lookup). Not a version-tag check: an SDK class's
//    tag moves for reasons that are no hook. The node's and the condition's
//    OWN hooks (`_on_activated`, SetActive, ConditionScript's super()) are
//    no verdict since Ruling OVR-1: the C bodies of the row's kind run
//    (ai_walk.h THE PATCH RULE). Never leaves an error set.
//  - condition_instance(cond, h): a ConditionScript's `_instance` slot
//    (ai_native_objects.h THE SLOTS; the deleted OwnedKeptInstance
//    descriptor's read), with no Python run where the row proves it (the
//    row's `cond_inst_set` 0 -> None, 1 -> `__dict__["_instance"]`), else
//    the attribute. Owned, or nullptr with an error.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::condition_edges {

// ai_walk::Verdict's and ai_walk::VerdictState's values.
inline constexpr int kCondInstance = 2, kFocus = 4;
inline constexpr int kCurrent = 0, kStale = 1, kOverride = 2;

// kFocus is focus_edges::verdict_state's (Stage 9+10 Task B2).
int verdict_state(std::int64_t h, int which, bool on);

// The reads the focus edges share (focus_edges.cc; none runs Python code
// or leaves an error set). `class_attr`: the MRO lookup, borrowed or
// nullptr. `row_object`: row `h`'s object, borrowed or nullptr.
// `own_dict_has`: `o`'s pre-built instance dict has `name`.
// `instance_method_state`: kCurrent when `inst` provably has no `name` to
// call (its class: none, no `__getattr__`, object's `__getattribute__`, no
// `__bool__` / `__len__`; itself: no attribute of that name), kOverride
// when the class has none but the instance does, else kStale.
PyObject* class_attr(PyTypeObject* t, PyObject* name);
PyObject* row_object(std::int64_t h);
bool own_dict_has(PyObject* o, PyObject* name);
int instance_method_state(PyObject* inst, PyObject* name);
PyObject* condition_instance(PyObject* cond, std::int64_t h);

}  // namespace dauntless::host::condition_edges
