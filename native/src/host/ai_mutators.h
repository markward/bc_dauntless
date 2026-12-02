// native/src/host/ai_mutators.h
//
// The AI tree mutators as single host calls, and the BuilderAI activation
// in C (native App layer Stage 9+10 Task B5; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §5.2
// B-construction and B-builder; our design unless labelled).
//
// THE MUTATORS moved into the node methods (C runtime phase 2 Task 17:
// ai_native_objects.h); this file keeps the method flags (the R14 rule, in
// C, below), the method-name table and the BuilderAI activation.
//
// THE BUILDER. `aitree_activate_builder(ai)` (the walk's `activate_builder`
// op calls `activate_builder` directly; ai_driver has no Python name for
// it since hygiene Task 5): `import sys` FIRST and outside the error capture,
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
// holds one, else the attribute), then `gc_freeze.note_growth()` by name
// through callout.h (the module sys.modules holds at the call; hygiene
// Task 5 slice 5J). The error capture is the old `except Exception as e`:
// `_activation_failed` and `_status = US_DONE` (ai_driver's US_DONE, read
// from its globals at the first capture and held: nothing rebinds it) by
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

// The method flags and the method-name table for the node methods (C
// runtime phase 2 Task 20 slice 20-B1, Ruling T20-1 D9; our design),
// ported from the deleted Python `_method_flag(value, name)`,
// `_damage_event_flag(value)` and `_method_id(value)` (their answers are
// recorded test vectors, tests/fixtures/class_fact_vectors.json.gz):
// TWINS, see the .cc. The flags read no engine Python: a class whose
// metatype is not `type` takes the Python's statements in C (its metaclass
// hooks run, as there).
// 0, or -1 with a Python error.
int method_flag_of(PyObject* value, const char* name, std::int64_t* out);
int damage_event_flag_of(PyObject* value, std::int64_t* out);
// `value`'s id (an exact str; -1 for anything else), the name appended to
// the process-global, append-only table first if it is new: id = the
// table's size then. Main thread only (every caller refuses off it first).
int method_id_of(PyObject* value, std::int64_t* out);
// The table's name at `id` (`_method_names[id]`: a negative id counts from
// the end, out of range is IndexError), a new reference; nullptr with the
// error.
PyObject* method_name_of(std::int64_t id);

// THREADS (AB-2; checkpoint A sweep A10, tracks56 M-5): the binding
// aitree_activate_builder refuses off the main thread FIRST, before any
// block is read or builder called: RuntimeError "aitree_activate_builder:
// off the main thread (the main thread); nothing was run". The
// walk's op calls activate_builder only on the main thread. The install
// (aitree_builder_install) refuses off it first too, before the held
// globals are replaced (A10 fix round 1 m2).
//
// THE INSTALL'S PYTHON, CLASSIFIED (Ruling OVR-12; checkpoint A sweep):
//   aitree_builder_install(ai_driver's module dict). The activation looks
//       up, as the old body's globals: `__import__` (the builtins') and
//       the block builders it then calls. KEEP, SDK-forced: a BuilderAI's
//       blocks are functions of the SDK script module named at its
//       creation. Also read there: `US_DONE` (a constant, read once at
//       the first capture and held; an install drops it). And
//       `engine.core.gc_freeze.note_growth()` is called by name through
//       callout.h, not through these globals (our own Python, not
//       SDK-forced, with no C entry; hygiene Task 5 slice 5J).
//   (ai_mutators_install, which handed C native_combat's module dict for
//   the table and the Python flag rules, is gone with them: Task 20 slice
//   20-B1.)
//
// Add the bindings to `module`: aitree_activate_builder,
// aitree_builder_install(driver_globals) (engine.appc.ai_driver at import)
// and the TEST-ONLY _test_method_flags / _test_method_id /
// _test_method_name; make the module state (object's `__getattribute__`,
// the unpack helpers). 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::ai_mutators
