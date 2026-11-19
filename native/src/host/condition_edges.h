// native/src/host/condition_edges.h
//
// The AI activation edges' host reads that run no Python code (native App
// layer Stage 9+10 Task B1; spec docs/superpowers/specs/
// 2026-11-19-native-app-stage9-10-design.md §5.2 B-E1/E3; our design). The
// bridge ops themselves are aitree.cc's HostBridge (`condition_activate`,
// `condition_hook`, `refresh_verdict`); `verdict_current` is answered here.
//
//  - verdict_current(h, which, on): A3 review M5. A row's cached method
//    verdict (`ain_hook`, `cond_hook`, a ConditionScript instance's Activate
//    / Deactivate flag) lets the core SKIP a Python call; it is trusted only
//    when this check, made on the classes as they are NOW with no Python
//    code run (the MRO lookups `_PyType_Lookup` makes), proves it still
//    holds: a hook verdict 0 / 1 when the class's two hook methods are
//    exactly the stock ones native_combat.freeze_stock_hooks took and its
//    `__getattribute__` is object's; a NONE instance flag when the
//    instance's class has no such method, no `__getattr__`, object's
//    `__getattribute__` and no `__bool__` / `__len__`. Anything else (a
//    method patched onto a class or a base afterwards included) answers
//    false and the core asks Python (`refresh_verdict`). Not a version-tag
//    check: `ArtificialIntelligence._allocate_id` writes the class attribute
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

// ai_walk::Verdict's values.
inline constexpr int kNodeHook = 0, kCondHook = 1, kCondInstance = 2;

bool verdict_current(std::int64_t h, int which, bool on);
PyObject* condition_instance(PyObject* cond, std::int64_t h);
// aitree_set_stock_hooks. 0 / -1.
int install(PyObject* module);

}  // namespace dauntless::host::condition_edges

namespace dauntless::host::method_getters::detail {
PyObject* cond_is_active(PyObject* self, PyObject*);
}  // namespace dauntless::host::method_getters::detail
