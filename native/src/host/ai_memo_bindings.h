// native/src/host/ai_memo_bindings.h
//
// THE AI MEMO FAMILY (ai_memo_bindings.cc; C runtime phase 2 hygiene, Task
// 3 slice 3.5): the AI memos' version guard and switch (`aimemo`), the
// stock verdict's memo (`stockmemo`) and the surface memo (`surfacememo`).
// typefacts.h, avoid.h and rating.h declare the family's other namespaces.
// Declarations only.
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

// What another file's family calls (Ruling H-30: this family owns it):
// FireScript's Update (`fire`), its C callable (`fireupd`) and the
// GetTargetRating / TestCourseOverride C callables (`ppentry`).
// File-private in host_bindings.cc until the Task 3 split; external since,
// on purpose: another file uses each name declared here (Task 5 slice 5O
// made the family's other names file-private).
namespace aimemo {
// Whether the memos may answer. The first call runs the self-test, which
// allocates: never first from a stretch that must not run Python.
bool on();
}  // namespace aimemo

namespace stockmemo {
// ai_stock_check(inst, name, methods) -> True / False / None (ask Python).
PyObject* check(PyObject*, PyObject* const* args, Py_ssize_t nargs);
}  // namespace stockmemo

namespace surfacememo {
// ai_memo_get(key, miss): the answer stored under `key` while the tags it
// was stored with hold; `miss` otherwise.
PyObject* get(PyObject*, PyObject* const* args, Py_ssize_t nargs);
}  // namespace surfacememo

// The family's module-body blocks, each called at its old place in
// PYBIND11_MODULE (host_bindings.cc). A global namespace, not
// dauntless::host:: (Ruling H-32).
namespace ai_memo_bindings {
// combat_ai_target_rating; the stock verdict's memo (ai_stock_check,
// ai_stock_tag, ai_stock_remember), the surface memo (ai_memo_tags,
// ai_memo_get, ai_memo_put) and the memos' version guard and switch
// (ai_memo_status, ai_memo_force_off).
void install_memos(pybind11::module_& m);
// combat_ai_read_velocity and combat_ai_avoid_scan.
void install_avoid(pybind11::module_& m);
}  // namespace ai_memo_bindings
