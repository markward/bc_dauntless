// native/src/host/ai_mutators.h
//
// The AI tree mutators as single host calls, and the BuilderAI activation
// in C (native App layer Stage 9+10 Task B5; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
// B-construction and B-builder; our design unless labelled).
//
// THE MUTATORS. Each is the owned-field write of one engine/appc/ai.py
// method, which keeps every SDK-visible statement around it in Python and
// in order (SetScriptModule's import and class call, SetPreprocessingMethod's
// optimized_version_of / pCodeAI / CodeAISet, AddCondition's AddHandler /
// RegisterExternalFunctions / late SetActive, RandomAI's `_untried`):
//
//   ai_add_child(node, child[, priority])   PriorityListAI.AddAI (with a
//        priority: `int(priority)`, appended, stable-sorted by priority) /
//        SequenceAI.AddAI / RandomAI.AddAI (without): an EDIT of the owned
//        `_ais` (the version kept), as `type(self)._ais.edit(self, ...)`.
//        A third argument, None included, is a priority (`int(None)`
//        raises TypeError, as before).
//   ai_set_contained(node, child)           `self._contained_ai = child`
//   ai_add_condition(node, cond)            `self._conditions =
//                                            tuple(self._conditions) + (cond,)`
//   ai_set_script_instance(node, inst)      `self._script_instance = inst`
//   ai_set_preprocessing(node, method)      the one-argument form:
//        `self._preprocessing_method = method`, then
//        `self._preprocessing_instance = _AIScriptInstance(self)`
//   ai_set_preprocessing(node, method, inst)  the two-argument form:
//        `self._preprocessing_instance = inst`, then the method
//
// Each write is made in C, by its descriptor's main-thread rule (the row
// writes, then the `__dict__` name popped, the side list and the keep), ONLY
// when every condition that rule tests holds and is proven with no Python
// code run: the node's metatype is `type`, the attribute resolves (MRO) to
// the STOCK descriptor taken at install (an identity check: a subclass's own
// descriptor is its own), the node sets (and for `_ais`, gets) attributes
// generically, its instance dict is built and it carries a handle (native_base.h) naming
// a live AiNode row, this is native_combat's `_MAIN_IDENT` thread, and every
// member's handle is answered by `_handle_of`'s rule (a member whose
// `__dict__` is not a dict is not). Anything else -- no row, off the main
// thread (the descriptors queue the write: the B1 review M-3 pattern), a
// stale row, a class with its own `__setattr__` or descriptor, a node
// declaring both focus fields, a priority past int64 (the descriptor's
// refusal), a mirror refusal -- is the old statement through the
// attributes, so the descriptor runs as it always did. No switch: one body,
// whose stores the descriptors make when C cannot prove its own.
//
// The method flags a kept instance write records (`_method_flag`,
// `_damage_event_flag`: native_combat's R14 rule) are computed in C by the
// same MRO reads (`_PyType_Lookup`), for classes whose metatype is `type`;
// any other class asks native_combat's Python function (exact). The
// method-name table (`_method_ids` / `_method_names`) is native_combat's
// own, appended in C as `_method_id` appends it.
//
// ASSUMED STOCK (our design; B5 review L3, L5). The identity proof above
// is of the descriptor INSTANCE only. On the C path these are taken to be
// the engine's own and are not consulted, so a spy or patch of one is not
// seen there (engine-internal surface, not SDK or mod surface):
//   * the stock descriptor CLASSES' methods (OwnedChildList.__get__ / edit /
//     _set, OwnedRefList._write, OwnedKept._write,
//     OwnedKeptInstance._row_write, OwnedKeptMethod.__set__ /
//     _row_write, OwnedRef._write, OwnedScalar.__set__): C does what each
//     does on the main thread with a row; only the paths C hands back (no
//     row, off main, a stale handle) call them;
//   * native_combat's helpers `_handle_of`, `_method_flag`, `_method_id`,
//     `_write_focus_flags` and `_get_ident`: C applies their rules itself,
//     and compares the thread with `_MAIN_IDENT` (a `_get_ident` patch,
//     which some owned-field tests use, is invisible here);
//   * ai.py's `_AIScriptInstance`, captured BY VALUE at install
//     (`ai_mutators_install`): the one-argument SetPreprocessingMethod
//     builds the instance from the captured class, so rebinding the module
//     global later is not seen, where SetScriptModule's fallback (ai.py,
//     Python) still reads the global at its call.
// A future test that spies one of these for the AI fields must go through
// a path C hands back, or patch the descriptor instance.
// SetPreprocessingMethod on a node whose handle C cannot prove (stale, of
// another kind, not an exact int) on the main thread is the descriptor's
// `__set__` past its truth test: `_row_write(h, value, truth)` with the
// truth C already took, so the method's truth test runs ONCE (B5 review
// L2); with no handle or off the main thread, the descriptor's `_store`.
//
// THE BUILDER. `aitree_activate_builder(ai)` (the walk's `activate_builder`
// op calls `activate_builder` directly; ai_driver._activate_builder is a
// forwarder, so a patch of the name is not seen by the walk, as B3's
// `_memoisable_evalfunc`): `import sys` FIRST and outside the error capture,
// as the old body's first statement was outside its `try:` (B5 review L1:
// a patched `__import__` sees 'sys' before anything else on every path,
// and an error importing it propagates), then the old body's statements
// in order, over the same Python containers (a dict of dependency lists, a dict of dependency
// objects; `in`, `==` and hashing as Python's): `list(ai._blocks.keys())`,
// `dict(ai._blocks)`, the dependency and dependency-object loops (an exact
// tuple / list of the right size unpacked in C, anything else by a compiled
// Python helper, so a malformed entry raises this interpreter's own
// message), the Kahn sort (`block_names` order, FIFO queue, a child's
// in-degree decremented once per parent built whose list holds it),
// `sys.modules.get(name)` else `__import__(name)` (the name looked up as the
// body's LOAD_GLOBAL: ai_driver's globals, then its builtins; `import sys`
// as the body's IMPORT_NAME: the builtins' `__import__`), each builder looked
// up per block at its call (`getattr(mod, func_name, None)`), the SDK call
// `fn(ai._ship, *dep_args, **kwargs)` with a fresh kwargs dict (the body's
// DICT_MERGE), the root write (`_contained_ai`, `_activated` as the
// mutators: C where proven, else the attribute), then
// `gc_freeze.note_growth()` by name. The error capture is the old `except
// Exception as e`: `_activation_failed`, `(type(e).__name__, str(e))`,
// `_status = US_DONE` (by name), each through the attribute, run as an
// except block (the captured error is the handled exception, so an error
// raised in it chains to it and `sys.exc_info()` names it); a BaseException
// that is not an Exception propagates with nothing set. The error messages
// are the old f-strings'. The other builtins the old body called (list,
// dict, len, getattr, type, str) are the interpreter's own: a patch of one
// is not seen (our design).
#pragma once

#include <Python.h>

namespace dauntless::host::ai_mutators {

// The walk's op body (aitree.cc HostBridge::activate_builder): `ai`'s
// activation with `driver_globals` as ai_driver's module dict. 0, or -1 with
// a Python error set (a BaseException, or an error in the capture itself).
int activate_builder(PyObject* ai, PyObject* driver_globals);

// Add the bindings to `module`: the mutators above, aitree_activate_builder,
// ai_mutators_install(stock, native_combat_globals) (engine.appc.ai at
// import: the stock descriptors and _AIScriptInstance by name) and
// aitree_builder_install(driver_globals) (engine.appc.ai_driver at import).
// 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::ai_mutators
