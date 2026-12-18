// native/src/host/evalfunc_verdict.h
//
// The ConditionalAI EvalFunc memo's verdict (native App layer Stage 9+10
// Task B3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-
// design.md §5.2 B-memo; our design). The former Python body of
// `ai_driver._memoisable_evalfunc`, which now forwards here (test callers):
// true when `fn` provably depends only on its arguments (and App).
//
//  - memoisable(fn): 1 / 0, -1 with an error. The Python body's reads in
//    its order, every one through the attribute / mapping protocol, never a
//    function fast path (the vector recorder's `_EvalWrap` exposes
//    `__code__` / `__globals__` as properties; review M4): `__code__`
//    (absent, i.e. AttributeError, or None -> 0), `__globals__` (likewise),
//    `g.get("App")`, then a stack of code objects from `__code__`, popped
//    last first: `co_freevars` true -> 0; each `co_names` entry `in g` and
//    `g[name] is not app` -> 0; the `co_consts` that are code objects
//    (`isinstance`) pushed in order. An exact dict `g` is read with the
//    dict calls (no Python can run there; the observable reads are the
//    same).
//  - install: aitree_memoisable(fn) -> bool.
//
// Where the verdict is kept (the AiNode row's ain_memo_verdict_fn_addr +
// ain_memo_verdict, the node's own kept EvalFunc only) is aitree.cc's
// eval_impl; ai_native_objects.cc kept_callable_write (the deleted
// native_combat.OwnedKeptCallable's rule) drops it when the EvalFunc is
// rebound to another object.
#pragma once

#include <Python.h>

namespace dauntless::host::evalfunc_verdict {

int memoisable(PyObject* fn);

int install(PyObject* module);

}  // namespace dauntless::host::evalfunc_verdict
