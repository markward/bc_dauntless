// native/src/host/ai_ids.h
//
// The AI node and condition id lookups (native App layer Stage 9+10 Task
// B6; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §5 "B-registries"; our design). Three id -> row handle maps, read through
// THE ROW OBJECT TABLE (combat_write_apply.h, Stage 7e):
//
//   the AI map          ArtificialIntelligence_GetAIByID   (engine/appc/ai.py)
//   the script map      ConditionScript_GetByID
//   the object-id map   ids.get_object_by_id for a condition
//                       (TGObject_GetTGObjectPtr; E2M0.py:156)
//
// They replace ArtificialIntelligence._registry, ConditionScript._registry
// and ids.register_weak (dicts of weak references: a condition's ids entry
// was a weakref with a callback and its defaults, 3 collector-tracked
// objects; a dead node left its weakref in the AI dict for good). A lookup
// answers the row's object through the row's own weak reference, so it is
// found while it lives and None once it is dead at exactly the moment the
// old weak references died (one object's weak references are cleared
// together: at refcount zero after its finaliser, in a collection before
// the finalisers). The maps hold no Python object.
//
// The AI counter stays Python (ArtificialIntelligence._next_id: the call
// reads and advances it); a condition's object id is THE COUNTER's
// (object_ids.h, C runtime phase 2 Task 8).
//
//   ai_ids_install(ai_class)  ai.py at import
//   ai_id_init(node)          ArtificialIntelligence.__init__'s last
//                             statement (the old _allocate_id): node._id =
//                             ArtificialIntelligence._next_id; the class's
//                             _next_id += 1; the AI map's entry
//   condition_id_init(cond), the condition's C __init__'s step
//                             (ai_native_objects.cc; the old ids.allocate_id +
//                             ids.register_weak in TGCondition.__init__,
//                             right after the row): cond._obj_id = the
//                             next id from THE COUNTER (object_ids.h; C
//                             runtime phase 2 Task 8); the object-id map's
//                             entry
//   condition_script_id_bind(cond)  ConditionScript.__init__ (the old
//                             `_registry[self._obj_id] = weakref.ref(self)`):
//                             the script map's entry under cond._obj_id
//   ai_by_id(id) / condition_script_by_id(id) / condition_by_obj_id(id)
//                             the object or None
//   condition_obj_id_forget(id)   ids.unregister: the object-id entry gone
//   condition_obj_ids_clear()     ids.clear_weak: every object-id entry gone
//   ai_ids_sizes()            (ai, script, object id, rows): entry counts
//
// An entry names the object's record as its handle when it is made: the
// node's or condition's C __init__ makes the record first (C runtime phase 2
// Task 17), so an entry is never deferred (the A+B review M-2 deferral went
// with the deferred rows; a record-less object raises). A pickled copy never
// ran its constructor and enters nothing. A later entry under the same id
// replaces the earlier (the dicts' overwrite). An entry goes when its record
// is freed (rowobj::forget calls forget_row), or when a lookup finds it
// dead: the maps are bounded by the live records. The per-test mirror wipe
// keeps them (the records outlive it, combat_write_apply.cc clear()).
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::ai_ids {

// Add the functions to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

// condition_init's id step (the header): 0, or -1 with a Python error.
int condition_id_init(PyObject* cond);

// `condition_by_obj_id(key)` for C callers: the object-id map's answer (a
// new reference, None when absent or dead), or nullptr with a Python error.
// fire_script_bindings.cc's `object_by_id`, the C twin of
// ids.get_object_by_id, asks it where the Python one does (B6 review M1).
PyObject* object_id_lookup(PyObject* key);

// The node's AI id (ArtificialIntelligence.__init__'s last statement, the
// old _allocate_id) and the condition script map's entry
// (ConditionScript.__init__), for the C __init__s (ai_native_objects.cc);
// `ConditionScript_GetByID(key)` for C callers (a new reference). 0 / -1.
int node_id_init(PyObject* node);
int script_id_bind(PyObject* cond);
PyObject* script_by_id(PyObject* key);

// `condition_obj_id_forget(key)` / `condition_obj_ids_clear()` for C
// callers (object_ids.cc's ids.unregister / ids.clear_weak; checkpoint A
// sweep A8c-3, Ruling OVR-1 option A: a patch of the binding is seen by
// Python callers only). forget_obj_id: 0, or -1 with the key's error.
// Neither runs Python.
int forget_obj_id(PyObject* key);
void clear_obj_ids();

// Row `h` was forgotten (rowobj::forget): its entries go. Runs no Python.
void forget_row(std::int64_t h);

// Every row was forgotten (rowobj::clear): every entry goes. Runs no Python.
void clear_all();

}  // namespace dauntless::host::ai_ids
