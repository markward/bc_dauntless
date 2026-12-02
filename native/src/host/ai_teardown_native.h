// native/src/host/ai_teardown_native.h
//
// The AI tree release in C (Ruling OVR-1 slices 4e-i and 4e-ii; lookahead
// slice4-engine.md D4/D6/D7/D8): the deleted engine/appc/ai_teardown.py
// `silence(owners)`, `release_tree(root, spare=None)` with its helpers, and
// `tear_down(ship)`, statement for statement. engine/appc/ai_teardown.py
// keeps the names as bindings (ai_teardown_silence, ai_teardown_release_tree,
// ai_teardown_tear_down) for Python callers; native callers call the C
// functions below directly (the death walk's _mark_dead, ShipClass's SetAI /
// ClearAI retirement, the delete broadcast's forget_deleted_all): a patch of
// the module attribute is never called by them (Mark's option A).
//
// RELEASE_TREE (as BC deletes a tree): `nodes` = list(root.GetAllAIsInTree())
// (the C method, method_table call_native; an Exception -> [root]); with
// `spare` not None, `keep` = the ids of every node of spare's tree and of
// their script / preprocessing instances, and the nodes it reaches leave
// `nodes` (a graft: the old tree runs on inside the new one, our design);
// `in_tree` = their ids. Per node with a __dict__: its `_script_instance`
// then `_preprocessing_instance` (attribute reads), each not None and not
// in `keep` appended to `owners`; a node with a row handle that is an
// ArtificialIntelligence is released by its record (ai_native_objects.h
// node_release; a foreign attribute of a key no member covers is set to
// None), any other node's attributes are set to None. Then per condition
// (a ConditionalAI's C GetConditions, else the node's `_conditions`
// attribute, else none; a list() snapshot): its C RemoveHandler(node) (an
// object no App class of whose declares it: the attribute, when present);
// its instance (`_instance`, None for an object with no __dict__); kept
// when a live handler outside `in_tree` still watches it (no handler list
// counts as watched), else appended to `owners` and released (a native
// condition's record, else `cond._instance = None`). Then the conditions
// a released instance watches only through its own ConditionEventCreator
// (the creators in its __dict__, directly or in a list or tuple), pass by
// pass, recursively, by the same rule against `in_tree` and the creators;
// then silence(owners).
//
// SILENCE: nothing for falsy `owners`; else `import App`, the wrapper class
// (engine.appc.events.TGPythonInstanceWrapper) and g_kAIManager
// (engine.appc.time_slice), read at each call. An owner is matched by
// identity or by its __dict__ (`owned(py)`: None is not owned; id(py) among
// the owners; else `getattr(py, "__dict__", None)`'s id among the owners'
// dicts: the native SelectTarget binding is an alias object sharing the SDK
// instance's __dict__). The wrappers: every TGPythonInstanceWrapper value
// of an owner's __dict__ (each dict's values snapshotted), in that order;
// then App.g_kEventManager's broadcast METHOD handlers are filtered in
// place through the C filter (event_bus.h remove_broadcast_methods_if; THE
// RULE: never a patch of RemoveBroadcastHandlersIf) with the deleted
// closure `teardown(w, _method)`: a known wrapper is dropped; else
// `getattr(type(w), "GetPyWrapper", None)` called on w (Python:
// events.py's), an owned answer drops it and records w (insertion order).
// Then `w.SetPyWrapper(None)` per recorded wrapper (as native code calls
// it), and per process of `g_kAIManager._live()` (the C snapshot) whose
// `_resolve_instance()` (getattr, None skipped) answers an owned instance,
// `g_kAIManager.Remove(proc)`.
//
// TEAR_DOWN: ShipClass's C GetAI (a TypeError for any other object, as the
// deleted body's captured GetAI descriptor); None -> nothing; else
// release_tree(root) then the C detach (ships_native.h detach_ai: no
// retirement, no ET_AI_DONE).
//
// FREE ORDER (behaviour: the SDK __del__s; pinned by
// tests/unit/test_ai_teardown_free_order.py and the death-schedule
// vectors' "del" rows): each body releases what it holds at its return in
// the deleted frame's slot order (Python 3.11 clears a frame's locals in
// co_varnames order). release_tree: `nodes`, then `owners` (a list: last
// appended first), then `node`, `d`, `inst` (the LAST instance it read, so
// that one dies after the list), `cond`, `remove`; its temporaries (each
// node's condition snapshot, the creators' passes) when their loop ends.
// silence: the `_live()` snapshot after its loop; then the last owner `o`,
// the last dict value `v`, the last wrapper `w`, the last process `proc`
// then its bound `resolve`, then the wrapper table (insertion order).
// tear_down: `root` after the detach. A raise releases everything at the C
// return (the deleted frame lived on in the traceback).
//
// THE TEST-ONLY OBSERVER (Ruling OVR-6's shape):
// ai_set_release_tree_observer(fn_or_None=None): with a callable, every
// release_tree (each native caller's and the binding's) calls
// fn(root, spare, body) in place of its body (`spare` None when absent);
// fn calls body(root, spare). Unset, one null check. The conftest per-test
// reset and tests/helpers/in_flight.py clear it.
//
// THREADS (Stage 11+12 AB-2; Ruling OVR-1 slice 4f): release_tree, its
// body and tear_down check the main thread FIRST; off it they raise
// RuntimeError ("ai_teardown.<name>: off the main thread; ...") before reading
// the tree or writing anything (node_release / condition_release refuse
// too, but a foreign node's own slot attribute would be written first).
// The GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::ai_teardown {

// silence(owners): 0, or -1 with a Python error (propagated, as the body's).
int silence(PyObject* owners);

// release_tree(root, spare) (`spare` Py_None: the whole tree): 0, or -1
// with a Python error.
int release_tree(PyObject* root, PyObject* spare);

// tear_down(ship): 0, or -1 with a Python error.
int tear_down(PyObject* ship);

// Adds ai_teardown_silence(owners), ai_teardown_release_tree(root,
// spare=None), ai_teardown_tear_down(ship) and
// ai_set_release_tree_observer(fn_or_None=None). 0, or -1 with a Python
// error.
int install(PyObject* module);

}  // namespace dauntless::host::ai_teardown
