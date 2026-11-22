// THE OBJECT ID REGISTRY (C runtime phase 2 Task 8 fix round 1; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §5.3 Track 1 "ids/casts"). The bodies of engine/core/ids.py, in C:
//
//   THE COUNTER       every TGObject's id, and a condition's (ai_ids.cc's
//                     condition_id_init), from one int64 counting up from
//                     1 (the deleted `itertools.count(1)`); next_id() takes
//                     one. Tests pin it with ids_set_next / ids_peek_next
//                     (tests/helpers/obj_ids.py; the deleted `_counter`
//                     seam).
//   THE STRONG TABLE  id -> object, held: TGObject.__init__ enters every
//                     object (this file's tgobject_init, installed as its
//                     `__init__`), register re-enters one, unregister and
//                     hold_weakly take one out. A C-owned dict, so its
//                     order -- the engine's scans (host_loop, warp,
//                     mission_change, the deletion bookkeeping) walk it --
//                     is the deleted `_registry`'s insertion order.
//   THE WEAK TABLE    id -> weakref, for objects held weakly (hold_weakly,
//                     hold_tree_weakly): an entry removes itself when its
//                     object is freed (a C callback, the deleted
//                     `_weak_entry`'s `_gone`), and get_object_by_id pops a
//                     dead one it finds.
//   THE FINDABLE HOOK (obj, findable) when a strongly held object leaves
//                     (unregister) or rejoins (register) the strong table:
//                     native_combat's `_obj_id_findable`
//                     (ids_set_findable_hook; the deleted `_findable_hook`).
//
// AT INTERPRETER EXIT (an atexit hook, so the interpreter is still alive)
// both tables are emptied, so what only they hold dies there, `__del__`
// included, as the deleted module global `_registry` did at module
// teardown (the proximity pass's held table does the same, 8c.3 review L1).
//
// A condition (TGCondition: not a TGObject) is in neither table: its id is
// the native object-id map's (ai_ids.h), which get_object_by_id and
// unregister fall back to, as the deleted bodies did.
//
// Main thread, GIL held. Every Python-visible function is in
// `_dauntless_host` under the `ids_` prefix; engine/core/ids.py binds the
// engine's names to them.
#pragma once

#include <Python.h>

namespace dauntless::host::object_ids {

// Add the functions to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

// next(_counter): a NEW int, or nullptr with an error.
PyObject* next_id();

// get_object_by_id(obj_id): a NEW reference (None when nothing answers), or
// nullptr with an error.
PyObject* get_object_by_id(PyObject* obj_id);

// unregister(obj_id): 0, or -1 with an error.
int unregister(PyObject* obj_id);

// The strong table's objects, a NEW list in its order (`_registry.copy()
// .values()`: the copy runs no Python), or nullptr.
PyObject* strong_objects();

// The strong table's (id, object) pairs, a NEW list in its order, or
// nullptr.
PyObject* strong_items();

}  // namespace dauntless::host::object_ids
