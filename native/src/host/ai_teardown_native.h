// native/src/host/ai_teardown_native.h
//
// The AI tree release's silence in C (Ruling OVR-1 slice 4e-i; lookahead
// slice4-engine.md D6/D7): the deleted engine/appc/ai_teardown.py
// `silence(owners)`, statement for statement. engine/appc/ai_teardown.py's
// `silence` is the binding `ai_teardown_silence`; its release_tree (still
// Python until slice 4e-ii) calls it.
//
// THE BODY: nothing for falsy `owners`; else `import App`, the wrapper class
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
// FREE ORDER (behaviour: SDK __del__s; pinned by
// tests/unit/test_ai_teardown_free_order.py): the `_live()` snapshot is
// released after its loop; at the return the deleted frame's locals in
// slot order: the last owner `o`, the last dict value `v`, the last wrapper
// `w`, the last process `proc` then its bound `resolve`, then the wrapper
// table (insertion order).
//
// Main thread, the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::ai_teardown {

// silence(owners): 0, or -1 with a Python error (propagated, as the body's).
int silence(PyObject* owners);

// Adds ai_teardown_silence(owners). 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::ai_teardown
