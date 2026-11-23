// native/src/host/ai_native_objects.h
//
// THE NATIVE AI NODES AND CONDITIONS (C runtime phase 2 Task 17; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §5.1, §5.2, §10; recon docs/superpowers/plans/2026-11-21-c-runtime-phase2-
// recon/r3-ai.md; our design unless labelled).
//
// Every engine.appc.ai node (ArtificialIntelligence and its stock
// subclasses) and condition (TGCondition, ConditionScript) is a native
// object: its record (mirror.h THE NATIVE AI NODE OBJECT: AiNodeRow /
// ConditionRow) is made by its C __init__, bound to its shadow's native base
// and freed with the shadow (the drain). The record owns every field the
// walk or a method reads as a C++ member; the Python class is a shadow with
// the generated method table (methods/ai.def) and nothing else but its
// constants. There is no descriptor and no Python attribute for a member:
// Python reads a node through its App methods; the dev AI inspector and the
// tests read a member through `ai_node_field` (below, TEST AND DEV ONLY).
//
// THE MEMBERS BY CLASS. A member exists on a node iff its type subclasses
// the class that declares it (the isa bits, `ain_isa`): `_status`,
// `_has_focus`, `_got_focus_called`, `_next_update_time`,
// `_is_active_in_tree`, `_interruptable`, `_ship`, `_paused`, `_name`, the
// root lists and `_done_event_fired` on every node; `_ais` on PriorityListAI
// / SequenceAI / RandomAI; `_current_index`, `_loops_remaining`,
// `_skip_dormant`, `_loop_count` (and the two stored-unused flags) on
// SequenceAI; `_current_child`, `_untried` on RandomAI;
// `_last_preprocess_status`, `_contained_ai`, `_preprocess_arity_cache` on
// PreprocessingAI; `_contained_ai`, `_conditions`, `_evalfn_cache` on
// ConditionalAI; `_activated`, `_activation_failed` on BuilderAI; a
// condition's `_status` and `_active`. On any other class the name is a
// plain attribute, as it was where no class declared a descriptor for it (a
// test's foreign node type keeps a `_contained_ai` of its own).
//
// THE SLOTS (spec §5.2 "Python-object slots"; Review Focus 2: in the
// instance dict, so the collector sees every cycle). What a node or
// condition holds that is a Python object sits in its instance dict under
// its own name, written ONLY by the C methods (a plain Python assignment of
// one would leave the record's flags behind it): the script instance
// (`_script_instance`), the preprocessing instance and method
// (`_preprocessing_instance`, `_preprocessing_method`), the EvalFunc
// (`_evaluation_function`), a ConditionScript's instance (`_instance`), the
// external-function registry (`_external_functions`: the SDK's mapping
// dicts, read at call time), a condition's handler list (`_handlers`:
// weak references, a handler that cannot be weakly referenced held
// strongly), a BuilderAI's blocks and dependencies (the SDK's values), a
// ConditionScript's module / class names and arguments, the error records,
// the ids (`_id`, `_obj_id`). The record holds what C reads of each (a
// presence, an address, the method flags). The LIVENESS keeps are slots
// too: a reference member's referent (`<name>_keep`, the -2 referent read
// back), a child list's (`_ais_keep`, its unnamed members `_ais_unnamed`),
// a root list's (`<name>_keep`, the root left out), a memo's object.
//
// THREADS (Stage 11+12 AB-2, Task 7's pattern): every write is made on
// native_combat._MAIN_IDENT's thread, the check made FIRST: off it a C
// method raises RuntimeError naming the method and writes nothing (the
// descriptors used to queue it; nothing in the engine writes an AI node off
// the main thread). That covers the record writes AND the Python-object
// slot writers (review I2): a condition's AddHandler / RemoveHandler, a
// node's Register/UnregisterExternalFunction, every ConditionEventCreator
// write (its __init__, AddCondition, RemoveCondition, SetEvent,
// ConditionChanged's post) and BuilderAI's AddAIBlock / AddDependency /
// AddDependencyObject.
//
// TEST AND DEV ONLY (Python surface; no engine caller):
//   ai_node_field(obj, name)          a member's value as the deleted
//                                     descriptor read it (AttributeError:
//                                     no such member on obj's class, or an
//                                     unset root list / done flag / memo)
//   ai_node_set_field(obj, name, v)   the deleted descriptor's write
//                                     (the tests' setup and the AI
//                                     inspector's edits)
//   ai_node_fields(obj) -> dict       every member obj's class has
//
// ENGINE (ai_teardown_native.cc calls the C functions; tests/helpers/ai_fields.py):
//   condition_live_handlers(obj)      a condition's live handlers, or None
//                                     with no handler list
#pragma once

#include <Python.h>

#include <cstdint>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::ai_objects {

// ain_isa bits (mirror.h): bit k-1 for the stock handler kind k.
constexpr std::int64_t kIsaPlain = std::int64_t{1} << 0;
constexpr std::int64_t kIsaPriorityList = std::int64_t{1} << 1;
constexpr std::int64_t kIsaSequence = std::int64_t{1} << 2;
constexpr std::int64_t kIsaRandom = std::int64_t{1} << 3;
constexpr std::int64_t kIsaConditional = std::int64_t{1} << 4;
constexpr std::int64_t kIsaPreprocessing = std::int64_t{1} << 5;
constexpr std::int64_t kIsaBuilder = std::int64_t{1} << 6;
constexpr std::int64_t kIsaAis = kIsaPriorityList | kIsaSequence | kIsaRandom;
constexpr std::int64_t kIsaContained = kIsaConditional | kIsaPreprocessing;

// The AiNode handle `o` carries, or -1 (none; no error).
std::int64_t node_handle(PyObject* o);
// `o`'s record, or nullptr with TypeError naming its type ("has no AI node
// record").
dauntless::combat::AiNodeRow* node_record(PyObject* o);
std::int64_t condition_handle(PyObject* o);
dauntless::combat::ConditionRow* condition_record(PyObject* o);

// The member `name` (an interned str) of `o`: 1 with a new reference in
// *out; 0 when `o`'s class has no such member (the name is a plain
// attribute of it); -1 with a Python error (an unset root list, done flag
// or memo is AttributeError). Runs no Python but a referent lookup.
int member_get(PyObject* o, PyObject* name, PyObject** out);
// The member's write, as the deleted descriptor wrote it (its coercion,
// refusals, keeps and version rule; `_ais` a REBIND). 1 written, 0 not a
// member of `o`'s class, -1 with an error. Main thread only.
int member_set(PyObject* o, PyObject* name, PyObject* value);

// A RandomAI's draw (the walk's random_draw op): `if not ai._untried:
// ai._untried = list(ai._ais)`, CPython's `random.choice` index from the
// one game stream, the first equal entry removed, `child._status =
// US_ACTIVE`, `ai._current_child = child`. *child the drawn node's handle.
// 0, or -1 with a Python error (IndexError on an empty list, TypeError for
// a drawn member with no AI node record).
int random_draw(PyObject* ai, std::int64_t* child);

// `_ais` as the deleted descriptor read it: a fresh tuple (priority pairs
// for a PriorityListAI). New reference, or nullptr with an error.
PyObject* ais_tuple(PyObject* ai);

// ET_AI_DONE for `ai` on `ship` (ai_driver.fire_ai_done's body): 0, or -1
// with an error the body did not swallow. Native callers call this directly
// (Ruling OVR-1: a patched `ai_driver.fire_ai_done` is not consulted). With
// the TEST-ONLY observer set (`_dauntless_host.ai_set_fire_ai_done_observer`,
// Ruling OVR-5) every call, native or Python, is handed to
// observer(ship, ai, body) in place of the body; unset, one null check.
int fire_ai_done(PyObject* ship, PyObject* ai);

// `_ensure_select_target_initialized(inst)`'s body: 0 / -1. The walk's
// SelectTarget gate calls it directly (Ruling OVR-1: a patched
// `ai_driver._ensure_select_target_initialized` is not consulted). With the
// TEST-ONLY observer set (`_dauntless_host.ai_set_ensure_select_observer`,
// fire_ai_done's seam) every call, native or Python, is handed to
// observer(inst, body) in place of the body; unset, one null check.
int ensure_select_target_initialized(PyObject* inst);

// The SDK's `self.pCodeAI.GetShip()` as a native stand-in of an SDK body
// makes it (the target rating, TestCourseOverride): NEW reference, or
// nullptr with an error. With the TEST-ONLY observer set
// (`_dauntless_host.ai_set_get_ship_observer`, fire_ai_done's seam) it is
// handed to observer(code_ai, body) in place of the body; unset, one null
// check.
PyObject* sdk_get_ship(PyObject* code_ai);

// THE TEARDOWN's record writes (ai_teardown_native.h release_tree; Python:
// ai_node_release, condition_live_handlers, condition_release):
// node_release drops a node's script instance (`script`, a PlainAI's) and
// preprocessing instance (`pre`, a PreprocessingAI's) and clears its two
// native memos; condition_release drops a ConditionScript's instance
// (nothing for a plain TGCondition). Both main thread only (RuntimeError
// otherwise, nothing written); 0, or -1 with an error (TypeError for an
// object with no record). condition_live_handlers: the condition's live
// handlers in registration order, NEW; None (NEW) for an object with no
// `_handlers`; nullptr with an error.
int node_release(PyObject* node, bool script, bool pre);
PyObject* condition_live_handlers(PyObject* obj);
int condition_release(PyObject* cond);

// The record's class facts for `type` (ain_kind, ain_isa, ain_hook: 1 for
// the ConditionalAI kind, else 0), decided at construction. 0 / -1.
int class_facts(PyTypeObject* type, std::int64_t* kind, std::int64_t* isa,
                std::int64_t* hook);

// The methods (methods/ai.def), the __init__s and the module functions.
int install(PyObject* module);

}  // namespace dauntless::host::ai_objects

// The method table's C functions (methods/ai.def), by class.
namespace dauntless::host::ai_objects::methods {
#define AI_FN(name) PyObject* name(PyObject* self, PyObject* const* args, Py_ssize_t nargs);
#define AI_FN0(name) PyObject* name(PyObject* self, PyObject*);
#define AI_FNO(name) PyObject* name(PyObject* self, PyObject* arg);
#define AI_FNK(name) \
    PyObject* name(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
#include "ai_native_fns.inc"
#undef AI_FN
#undef AI_FN0
#undef AI_FNO
#undef AI_FNK
}  // namespace dauntless::host::ai_objects::methods

// method_table.cc's expansion reads `detail` (methods/ai.def spells the
// functions unqualified).
namespace dauntless::host::method_getters::detail {
using namespace ::dauntless::host::ai_objects::methods;
}  // namespace dauntless::host::method_getters::detail
