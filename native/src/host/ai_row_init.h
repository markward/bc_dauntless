// native/src/host/ai_row_init.h
//
// One init call per AI node / condition row (native App layer Stage 9+10
// Task A3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §4.2 A3; our design). The first statement of ArtificialIntelligence's and
// TGCondition's constructors (engine/appc/ai.py):
//
//   ai_node_init(obj, ship) -> handle    an AiNode row for `obj`
//   condition_init(obj) -> handle        a Condition row for `obj`
//
// Each, on the main thread (else native_combat.register's RuntimeError):
//   - THE TEMPLATE PATH, when the mirror is configured (native_combat
//     `_enabled is True`) and `obj.__dict__` is empty (a fresh object): the
//     type's plan (THE C PLAN CACHE below, else native_combat.row_plan(type,
//     kind), whose TypeError for a class hiding a mirrored field stores no
//     plan); the row made (Mirror::register_row); its RowToken in
//     `__dict__[ROW_TOKEN]` with its row object entry (rowobj::bind), as
//     combat_row_token(h, -1, -1, obj); `__dict__["_nslot"]`; then the
//     template's ops in order -- int / float / ref / Ids field writes, a
//     container's empty child-list rebind (Mirror::set_ai_children: a fresh
//     version), the ship ref (native_combat._handle_of's rule: None -1, a
//     row of kind Object its handle, anything else -2; the ship kept in its
//     keep unless None) -- and the template's keeps into `__dict__`. No
//     set_index_set_handle (a no-op for an AI row: no set holds one).
//   - Otherwise native_combat._init_by_assignment(obj, kind[, ship]) (the
//     old chain's register() and descriptor writes): before configure() the
//     deferred path (spec §4.2 A3), a constructor run again on an object
//     with a row, a subclass that filled its dict before super().__init__.
// condition_init then gives the condition its id (Stage 9+10 Task B6,
// ai_ids.h): `obj._obj_id = next(ids._counter)` and the object-id map's
// entry, where TGCondition.__init__'s next statements made them.
// A mirror store error is ValueError (std::invalid_argument) or
// RuntimeError (any other std::exception), as the bindings'.
//
//   ai_row_init_install(native_combat_globals)   ai.py at import: the module
//                                    dict the calls read `_enabled`,
//                                    `_MAIN_IDENT`, `row_plan` and
//                                    `_init_by_assignment` from, at call time
//   ai_row_plans_clear()             drop THE C PLAN CACHE
//                                    (native_combat.clear_row_plans)
//
// THE C PLAN CACHE: per row kind, type -> plan, the type held strongly (as
// aitree.cc's kind cache: a test's class lives until the clear), the plan's
// Python objects (keep names and values: strings) owned. A plan is shared
// (std::shared_ptr) so a clear or a nested construction while a template is
// being applied (a bind may run a collection, and so Python) never frees
// the plan in use. Python references in it are never part of a cycle
// except the type's own, which the clear lets go of (review focus 3: not
// traversed, the kind cache's precedent).
#pragma once

#include <Python.h>

namespace dauntless::host::ai_row_init {

// Add the four functions to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::ai_row_init
