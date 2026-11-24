// native/src/host/ai_mutators.h
//
// The AI tree mutators as single host calls, and the BuilderAI activation
// in C (native App layer Stage 9+10 Task B5; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
// B-construction and B-builder; our design unless labelled).
//
// THE MUTATORS moved into the node methods (C runtime phase 2 Task 17:
// ai_native_objects.h); this file keeps the method flags (native_combat's
// R14 rule, in C, below) and the BuilderAI activation.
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
// DICT_MERGE), the root write (`_contained_ai`, `_activated`: member_write,
// the node's C member (ai_native_objects.h member_set) where its class
// holds one, else the attribute), then `gc_freeze.note_growth()` by name.
// The error capture is the old `except Exception as e`:
// `_activation_failed` and `_status = US_DONE` (US_DONE read by name) by
// member_write as the root write, `_activation_error = (type(e).__name__,
// str(e))` through the attribute, run as an except block (the captured
// error is the handled exception, so an error raised in it chains to it
// and `sys.exc_info()` names it); a BaseException
// that is not an Exception propagates with nothing set. The error messages
// are the old f-strings'. The other builtins the old body called (list,
// dict, len, getattr, type, str) are the interpreter's own: a patch of one
// is not seen (our design).
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::ai_mutators {

// The walk's op body (aitree.cc HostBridge::activate_builder): `ai`'s
// activation with `driver_globals` as ai_driver's module dict. 0, or -1 with
// a Python error set (a BaseException, or an error in the capture itself).
int activate_builder(PyObject* ai, PyObject* driver_globals);

// The method flags (native_combat's `_method_flag(value, name)`,
// `_damage_event_flag(value)`, `_method_id(value)`: TWINS, see the .cc) for
// the node methods: 0, or -1 with a Python error.
int method_flag_of(PyObject* value, const char* name, std::int64_t* out);
int damage_event_flag_of(PyObject* value, std::int64_t* out);
int method_id_of(PyObject* value, std::int64_t* out);

// THREADS (AB-2; checkpoint A sweep A10, tracks56 M-5): the binding
// aitree_activate_builder refuses off the main thread FIRST, before any
// block is read or builder called: RuntimeError "aitree_activate_builder:
// off the main thread (native_combat._MAIN_IDENT); nothing was run". The
// walk's op calls activate_builder only on the main thread. The two
// installs (ai_mutators_install, aitree_builder_install) refuse off it
// first too, before the held globals are replaced (A10 fix round 1 m2).
//
// THE TWO INSTALLS' PYTHON, CLASSIFIED (Ruling OVR-12; checkpoint A sweep):
//   ai_mutators_install(native_combat's module dict). Read from it: the
//       method-name table (`_method_ids`, `_method_names`: data, written
//       in place by method_id_of) and the two flag rules `_method_flag` /
//       `_damage_event_flag`, CALLED only for a value the C twins cannot
//       decide (a class, or an attribute's class, whose metatype is not
//       `type`). All of it is our own rule, NOT SDK-forced: to RETIRE.
//       It is a Task 20 blocker (the table and the rules move to C before
//       Task 20 deletes the native_combat names read here).
//   aitree_builder_install(ai_driver's module dict). The activation looks
//       up, as the old body's globals: `__import__` (the builtins') and
//       the block builders it then calls. KEEP, SDK-forced: a BuilderAI's
//       blocks are functions of the SDK script module named at its
//       creation. Also read by name there: `US_DONE` (a constant) and
//       `gc_freeze`, whose `note_growth()` is called (our own Python, not
//       SDK-forced: it could become a C constant and a C call; optional,
//       not done).
//
// Add the bindings to `module`: aitree_activate_builder,
// ai_mutators_install(native_combat_globals) (engine.appc.ai at import) and
// aitree_builder_install(driver_globals) (engine.appc.ai_driver at import).
// 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::ai_mutators
