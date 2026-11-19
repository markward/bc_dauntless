// native/src/host/condition_edges.h
//
// The AI activation edges' host reads that run no Python code (native App
// layer Stage 9+10 Task B1; spec docs/superpowers/specs/
// 2026-11-19-native-app-stage9-10-design.md §5.2 B-E1/E3; our design). The
// bridge ops themselves are aitree.cc's HostBridge (`condition_activate`,
// `condition_hook`, `refresh_verdict`); `verdict_current` is answered here.
//
//  - verdict_state(h, which, on): A3 review M5, B1 review I-1 and M-1. A row's cached method
//    verdict (`ain_hook`, `cond_hook`, a ConditionScript instance's Activate
//    / Deactivate flag) lets the core SKIP a Python call; it is trusted only
//    when this check, made on the classes as they are NOW with no Python
//    code run (the MRO lookups `_PyType_Lookup` makes), proves it still
//    holds: a hook verdict 0 / 1 when the class's two hook methods are
//    exactly the stock ones native_combat.freeze_stock_hooks took and its
//    `__getattribute__` is object's; a NONE instance flag when the
//    instance's class has no such method, no `__getattr__`, object's
//    `__getattribute__` and no `__bool__` / `__len__`; for ConditionScript's
//    hook 1 also its super() target for both names (the next definer after
//    ConditionScript in the MRO) is TGCondition with the frozen methods
//    (CondSuper asks that alone, for body 1's `_active` write). Anything
//    else (a method patched onto a class or a base afterwards included)
//    answers Stale and the core asks Python (`refresh_verdict`, or for
//    CondSuper the `condition_super` op). An instance-dict entry of the
//    hook's name on the object (the node, the condition, the script
//    instance) answers Override: the Python path for that object. Not a version-tag
//    check: the AI id step (ai_ids.cc's `ai_id_init`, once _allocate_id) writes the class attribute
//    `_next_id` on every node built, which moves every AI class's tag, so a
//    tag would send every edge after any construction to Python. Never
//    leaves an error set.
//  - condition_instance(cond, h): `cond._instance` as its OwnedKeptInstance
//    descriptor reads it, with no Python run where the row proves it (the
//    row's `cond_inst_set` 0 -> None, 1 -> `__dict__["_instance_keep"]`),
//    else the attribute. Owned, or nullptr with an error.
//  - cond_is_active: TGCondition.IsActive, its deleted body `1 if
//    self._active else 0` (an owned scalar read, one truth test); installed
//    through method_getters.cc's fixed table.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::condition_edges {

// ai_walk::Verdict's and ai_walk::VerdictState's values.
inline constexpr int kNodeHook = 0, kCondHook = 1, kCondInstance = 2, kCondSuper = 3,
                     kFocus = 4;
inline constexpr int kCurrent = 0, kStale = 1, kOverride = 2;

// kFocus is focus_edges::verdict_state's (Stage 9+10 Task B2).
int verdict_state(std::int64_t h, int which, bool on);

// The reads the focus edges share (focus_edges.cc; none runs Python code
// or leaves an error set). `class_attr`: the MRO lookup, borrowed or
// nullptr. `row_object`: row `h`'s object, borrowed or nullptr.
// `own_dict_has`: `o`'s pre-built instance dict has `name`.
// `getattribute_is_objects`: `t`'s `__getattribute__` is object's.
// `instance_method_state`: kCurrent when `inst` provably has no `name` to
// call (its class: none, no `__getattr__`, object's `__getattribute__`, no
// `__bool__` / `__len__`; itself: no attribute of that name), kOverride
// when the class has none but the instance does, else kStale.
PyObject* class_attr(PyTypeObject* t, PyObject* name);
PyObject* row_object(std::int64_t h);
bool own_dict_has(PyObject* o, PyObject* name);
bool getattribute_is_objects(PyTypeObject* t);
int instance_method_state(PyObject* inst, PyObject* name);
// ConditionScript as defined (aitree_set_stock_hooks), borrowed, or nullptr.
PyObject* condition_script_type();
PyObject* condition_instance(PyObject* cond, std::int64_t h);
// aitree_set_stock_hooks. 0 / -1.
int install(PyObject* module);

}  // namespace dauntless::host::condition_edges

namespace dauntless::host::method_getters::detail {
PyObject* cond_is_active(PyObject* self, PyObject*);
}  // namespace dauntless::host::method_getters::detail
