// native/src/host/event_bus.h
//
// The event bus in C (native App layer Stage 4d; spec
// docs/superpowers/specs/2026-11-15-native-app-stage4d-event-bus-design.md).
// The handler bodies stay SDK Python; this is the machinery that walks to
// them. Task 2: the instance handler chain; Task 3: AddEvent and its
// dispatch; Task 4: handler registration and removal. The frozen Python
// bodies it replaced are recorded vectors
// (tests/fixtures/event_bus_vectors.json.gz), and the differential
// (tests/unit/test_event_bus_differential.py) holds these to them.
//
// Each function below is a method body installed on its class as a C method
// descriptor through the generated method table (its entry in
// methods/event.def; method_table.h). An ordinary class
// attribute (the Appc contract, our design): a subclass's own ProcessEvent
// wins and is called, as any Python override is -- the destination step
// calls ProcessEvent by attribute, the one App method the bus still asks
// that way (engine TGAction / TGSequence / ... implement it in Python;
// method_table.h's list, Ruling T20-25 L-3 (a)). The event getters and the
// wrapper's GetPyWrapper / _owner_gone are never asked by attribute of an
// App object (T20 slice 20-L): see AddEvent below.
//
// The handler tables are C++'s (Task 5, spec R1; Mark 2026-11-15: the
// engine reaching into Python dicts was a migration hangover): an object's
// instance handlers {type: [qualified name, ...]} and its in-flight
// dispatch frames, a wrapper's instance method handlers {type: [method
// name, ...]}, and the manager's func and method broadcast handlers {type:
// [(object, name, filter), ...]}, each method list carrying its dedupe
// index. They hang off the object as an opaque `_event_tables` (the
// classes' default None: nothing is allocated until a first registration),
// are visible to the cyclic GC, and are reached from Python only through
// the public calls at the end of this file (and the registrations above
// them). Inside they are the same dicts and lists the Python bodies
// mutated, so ordering, snapshot, dedupe and prune semantics are unchanged
// (our design; the differential proves it).
//
// Known differences from the Python bodies (our design, accepted): to keep
// the locals of an escaping error alive as long as Python's traceback does,
// the C walk links a synthetic frame (file events.py, line 0, function
// _dispatch) into the traceback. (1) frame.clear() on it does not release
// those locals, as it would on a real frame; (2) the traceback logged for
// such an error lacks the _dispatch frame lines Python's would show.
#pragma once

#include <Python.h>

namespace dauntless::host::event_bus {

// Intern every name the bus reads and look up object.__getattribute__: 0,
// or -1 with a Python error. host_bindings.cc calls it at module init,
// before adding the bus's functions, so a failure fails the import (the
// convention of method_getters::init_names; final review M-4).
int init_names();

// TGEventHandlerObject.ProcessEvent(event), METH_O. BC's chain is LIFO: the
// most recently registered handler runs first, and the next (older) one
// runs only when a handler calls pObject.CallNextHandler(pEvent); a handler
// that returns without it stops the chain (SDK-forced: E1M2's HailHandler
// returns before HelmMenuHandlers.Hail's "no response"). Exactly the body:
// `names = self._handlers.get(event.GetEventType(), [])` (the type through
// TGEvent's C getter, as AddEvent's step 2 reads the destination); nothing to run
// returns (no `_chain_passed` write); else a frame over a REVERSED SNAPSHOT
// of `names` is pushed on `self._dispatch_stack`, the first hop runs, and
// in every case the frame is popped (`self._dispatch_stack.pop()`) and
// `event._chain_passed` set to whether the walk ran past the oldest
// handler. Handler exceptions propagate (the harness's
// test_loop_fail_bad_timer; button clicks swallow and log at
// SendActivationEvent).
PyObject* process_event(PyObject* self, PyObject* event);

// `event.GetEventType()` as the bus reads it (T20 slice 20-Xa; Ruling
// T20-25 L-3 (a)): the SLOT getter's C function the App class declaring it
// installed (method_table.h resolve_slot, remembered per type version); a
// patch, a subclass's override or an instance attribute is never asked; a
// duck (no App class declares it) by attribute. A new reference, or
// nullptr. ShipClass.ProcessEvent's alert test reads it here, so the ship
// and the bus never take two branches for one event.
PyObject* event_type_of(PyObject* event);

// A TGPythonInstanceWrapper's owner as the bus reads it (T20 slice 20-Xa;
// L-3 (a)): for one (its REAL type's MRO) the stock GetPyWrapper body
// inline, `ref = self._py_ref`, `ref()` when not None, else
// `self._py_wrapper` -- a subclass's override never asked -- *out NEW, 1;
// 0 for anything else (*out nullptr: the caller asks its own way); -1 with
// a Python error.
int stock_py_wrapper(PyObject* w, PyObject** out);

// TGEventHandlerObject.CallNextHandler(event=None), METH_FASTCALL |
// METH_KEYWORDS: run the next hop of the chain dispatching on THIS object
// (the top frame of `self._dispatch_stack`); the argument is not read. A
// no-op outside a dispatch (SDK handlers call it defensively; it ends the
// chain at the oldest handler). Installed on TGPythonInstanceWrapper too,
// where it is a no-op in practice (the wrapper's ProcessEvent pushes no
// frame; the SDK's 26 `self.pEventHandler.CallNextHandler` sites).
//
// A hop: past the oldest name the frame is marked passed; else the name is
// resolved at that moment, never cached (spec R4: mods and our guards rebind
// module attributes): rsplit on the last '.', sys.modules.get(module),
// getattr(module, function, None). An unresolvable name (or one resolving
// to None) is skipped to the next. The handler is called as fn(self, event).
// Every hop, and every skipped name, takes one Py_EnterRecursiveCall, where
// the Python body took one frame of _invoke_next_handler, so a deep chain
// raises RecursionError within the same depth class as the Python one
// (measured at the final review: CallNextHandler chains 1.25x the oracle's
// depth, 74 vs 59; unresolvable-name skips and nested AddEvent posts equal),
// never a C stack overflow: the skips loop, holding their counts until the
// hop returns.
PyObject* call_next_handler(PyObject* self, PyObject* const* args,
                            Py_ssize_t nargs, PyObject* kwnames);

// TGPythonInstanceWrapper.ProcessEvent(event), METH_O: `names =
// self._method_handlers.get(event.GetEventType(), [])`; `py =
// self.GetPyWrapper()` (the stock body inline, whatever a subclass
// defines: T20 slice 20-L); None returns;
// else for each name of the LIVE list (a handler that appends extends the
// walk), `getattr(py, name, None)` (only AttributeError suppressed) and, if
// not None, called with the event. No frame is pushed.
PyObject* wrapper_process_event(PyObject* self, PyObject* event);

// TGEventManager.AddEvent(event), METH_O (Task 3): dispatch `event` now,
// synchronously, then release it from the id registry. Exactly the body
// and the ones it ran (_dispatch, _sweep_freed_owners,
// _drop_dead_method_handlers), in order:
//  1. `if _freed_types:` the freed-owner sweep: per pending type, a method
//     list of at most _SWEEP_SMALL entries, or one at least half dead, is
//     pruned of dead entries; the rest waits in _freed_carry (our design).
//  2. `dest = event.GetDestination()`; a TGEventHandlerObject destination's
//     ProcessEvent is CALLED (an override wins), unguarded: its exception
//     propagates and no broadcast runs.
//  3. Func broadcasts over a snapshot of `_broadcast_handlers[type]`, oldest
//     first: a weak filter whose object is gone prunes the live list once
//     and skips; a filtered entry runs only while the event's destination
//     IS the filter object; the name is resolved at that moment (spec R4)
//     and called fn(dest, event); an Exception is logged through
//     `self._log_broadcast_failure` (today's stderr text) and the walk goes
//     on, anything else propagates.
//  4. Method broadcasts over a snapshot of `_method_handlers[type]`, taken
//     after step 3: the same filter rule; `wrapper.GetPyWrapper()` (for a
//     TGPythonInstanceWrapper the stock body inline, a subclass's override
//     never called: T20 slice 20-L; a duck wrapper by attribute);
//     None prunes once if the owner is gone and skips; `getattr(py, method,
//     None)` (only AttributeError suppressed) called with the event.
//  5. `finally`: `_release_id(event._obj_id)`.
// The destination is re-read for every filtered entry (spec R3). The
// event's GetDestination and GetEventType are the 4a slot getters' C
// functions the App class declaring them installed (TGEvent, App's
// _TGTypedEvent: method_table.h resolve_slot, per type version), a patch or
// a subclass's Python getter never consulted (T20 slice 20-L, Ruling T20-25
// L-3 (a)); only an event no App class declares them on (a duck) is asked
// by attribute.
// The walk holds what the Python locals held, for as long (dest, the
// deref'd filter target, the resolved function, the owner and its bound
// method, each until the next assignment to its name); when an error
// leaves a body they stay alive with the exception's traceback, as the
// Python frame's did (a frame object named after the body, filed under
// events.py, holds them; our design). Globals
// (_freed_types, _SWEEP_SMALL, _release_id ...) are read from events'
// namespace at each use (spec R5).
// Native posts call this directly (Ruling OVR-1, slice 2b): a patch or an
// instance attribute of AddEvent is seen by Python callers only. With the
// TEST-ONLY post observer set (`event_set_post_observer`, Ruling OVR-5),
// every post, native or Python, is handed to observer(manager, event, body)
// before anything above runs, and the observer calls body(manager, event);
// unset, one null check.
PyObject* add_event(PyObject* self, PyObject* event);

// `em.AddEvent(evt)` AS NATIVE CODE POSTS (Ruling OVR-1, slice 2b): on a
// TGEventManager the C AddEvent above, through method_table::call_native (a
// patch of the class or an instance attribute is not consulted); a manager
// no App class declares AddEvent on is a TypeError and nothing is posted
// (CPA-80, T20 slice 20-Z2: the stand-in arm, which asked such a manager by
// attribute, is gone). NEW, or nullptr.
PyObject* post(PyObject* em, PyObject* evt);

// event_set_post_observer(fn_or_None), METH_FASTCALL: TEST-ONLY (Ruling
// OVR-5; tests/helpers/event_posts.py). The conftest per-test reset clears
// it.
PyObject* set_post_observer(PyObject* module, PyObject* const* args, Py_ssize_t nargs);

// Registration (Task 4), each METH_FASTCALL | METH_KEYWORDS with the
// Python signature, statement for statement the bodies they replaced:
//
// TGEventManager.AddBroadcastPythonFuncHandler(event_type, dest,
// qualified_name, *extra): `_validate_event_type` (Python: its records are
// unchanged), then `(dest, qualified_name, filter)` appended to
// `_broadcast_handlers.setdefault(event_type, [])`; no dedupe. `extra[0]`
// is the destination filter, held weakly where it can be (a weakref.ref,
// else the object; our design: a handler filtered on a freed object can
// never run).
PyObject* add_func_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames);

// TGEventManager.AddBroadcastPythonMethodHandler(event_type, wrapper,
// method_name, target=None): an identical registration (same wrapper and
// target by identity, same method) is kept ONCE (SDK-forced:
// ConditionInRange.SetObjects re-registers on every run), in constant time:
// the duplicate check reads the list's dedupe index (carried by the list:
// [length, {(id(wrapper), method, id(target) or None): entry}, length at
// last prune]), valid only while the list keeps that length (else rebuilt
// from the list, the first occurrence of each key kept). A stale index hit (the indexed entry dead: its owner or
// filter freed, the id possibly reused) or a list doubled since its last
// prune (and at least `_PRUNE_FLOOR` long) is pruned of dead entries in
// place first (our design: amortised constant time). The event type is
// recorded in the wrapper's `_broadcast_types` (the freed-owner sweep).
PyObject* add_method_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kwnames);

// TGEventManager.RemoveBroadcastHandler(event_type, dest_or_wrapper,
// qualified_name_or_method, target=None) (T20 slice 20-L deleted its
// RemoveBroadcastHandlerForInstance alias, decision L-5): the FIRST func
// entry whose object IS `dest_or_wrapper` and whose name `==` the given
// one, else the first method entry with that wrapper, an `==` method name
// and a live filter that IS `target`; the scan walks the live list (an
// `==` may run Python).
// Identity, not ==, for the object (SDK-forced: `_Stub.__eq__` is
// type-based). A removed method entry leaves the dedupe index in step when
// it was in step.
PyObject* remove_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames);

// ── The tables' public calls (Task 5) ──────────────────────────────────────
// Every engine site and test reaches the tables through these. Each is the
// in-place mutation of the old Python table it replaced, statement for
// statement; the listings return copies (new dicts and lists; the stored
// entry tuples themselves, which are immutable).
//
// TGEventHandlerObject.AddPythonFuncHandlerForInstance(event_type,
// qualified_name): `_validate_event_type` (Python), then the name appended
// to the type's list (registration order; the chain runs it first).
PyObject* add_instance_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames);

// TGEventHandlerObject.RemoveHandlerForInstance(event_type,
// qualified_name): the first `==` name of the type's list goes (list's own
// `in` and `remove`); the type stays, its list possibly empty.
PyObject* remove_instance_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames);

// TGEventHandlerObject.RemoveAllInstanceHandlers(), METH_NOARGS: every
// type's handlers go (the table cleared in place).
PyObject* remove_all_instance_handlers(PyObject* self, PyObject*);

// TGEventHandlerObject.AddOldestPythonFuncHandlerForInstance(event_type,
// qualified_name): make the name the OLDEST handler of the type (index 0:
// the LIFO chain runs it last), moving an earlier registration of it there
// (warp_button.ensure_engine_step: the engine's warp step stays at the
// bottom of the button's chain, under every mission handler). Not
// validated, as the in-place insert it replaced was not.
PyObject* add_oldest_instance_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                      PyObject* kwnames);

// TGEventHandlerObject.GetInstanceHandlers(event_type), METH_O: a new list
// of the type's handler names, oldest first ([] for none).
PyObject* get_instance_handlers(PyObject* self, PyObject* event_type);

// TGEventHandlerObject.GetAllInstanceHandlers(), METH_NOARGS: {type: [name,
// ...]}, a new dict of new lists, in the table's order.
PyObject* get_all_instance_handlers(PyObject* self, PyObject*);

// TGEventHandlerObject.GetDispatchDepth(), METH_NOARGS: how many
// ProcessEvent dispatches are in flight on this object (nested ones count).
PyObject* get_dispatch_depth(PyObject* self, PyObject*);

// TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance(event_type,
// method_name): `_validate_event_type`, then the method name appended to
// the wrapper's own table (ProcessEvent walks it live).
PyObject* add_wrapper_method_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                     PyObject* kwnames);

// TGPythonInstanceWrapper.GetAllInstanceMethodHandlers(), METH_NOARGS:
// {type: [method name, ...]}, a copy.
PyObject* get_all_wrapper_method_handlers(PyObject* self, PyObject*);

// TGEventManager.GetBroadcastHandlers(), METH_NOARGS: the func broadcast
// table copied, {type: [(dest, qualified_name, filter), ...]}; `filter` is
// None, a weakref.ref to the filter object, or the object itself when it
// cannot be weakly referenced.
PyObject* get_broadcast_handlers(PyObject* self, PyObject*);

// TGEventManager.GetBroadcastMethodHandlers(), METH_NOARGS: the method
// broadcast table copied, {type: [(wrapper, method_name, filter), ...]}.
PyObject* get_broadcast_method_handlers(PyObject* self, PyObject*);

// TGEventManager.GetBroadcastMethodIndex(event_type), METH_O: the type's
// dedupe index, `(length, {key: entry}, length at last prune)` (the dict
// copied), or None when the type has no list or no index yet. For tests
// and the differential: the index is valid only while the list's length is
// `length` (AddBroadcastPythonMethodHandler above).
PyObject* get_broadcast_method_index(PyObject* self, PyObject* event_type);

// TGEventManager.RemoveAllBroadcastHandlers(*event_types, funcs=True,
// methods=True): with no type, every broadcast handler goes (each table
// cleared in place: the mission swap, reset_mission_state, the test
// resets); with types, those types' lists go (`.pop(type, None)`, so a
// type absent is fine). `funcs=False` / `methods=False` leaves that table
// alone (the gameloop harness clears only the func table, as it always
// did).
PyObject* remove_all_broadcast_handlers(PyObject* self, PyObject* const* args,
                                        Py_ssize_t nargs, PyObject* kwnames);

// TGEventManager.RemoveBroadcastHandlersIf(funcs=None, methods=None): drop
// every func handler for which `funcs(dest, qualified_name)` is true and
// every method handler for which `methods(wrapper, method_name)` is true
// (None: that table untouched). Per list of a snapshot of the table's
// lists, `handlers[:] = [h for h in handlers if not test(h[0], h[1])]`:
// in place, so a dispatch in progress keeps its snapshot; an error from
// the test leaves that list as it was and propagates. A method list's
// dedupe index is left as it is (out of step with the shorter list), and
// the next registration rebuilds it, exactly as after the old outside
// filter (mission_change._drop_event_handlers, ai_teardown).
PyObject* remove_broadcast_handlers_if(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                       PyObject* kwnames);

// RemoveBroadcastHandlersIf(methods=...) with a C test (Ruling OVR-1 slice
// 4e-i: ai_teardown_native.h silence's predicate, no Python callable): the
// same filter step over `manager`'s method handlers, `test(ctx, wrapper,
// method_name)` answering 1 (drop) / 0 (keep) / -1 with an error. 0, or -1
// with an error.
int remove_broadcast_methods_if(PyObject* manager, int (*test)(void*, PyObject*, PyObject*),
                                void* ctx);

// event_bus_register(events_globals, wrapper_cls), METH_FASTCALL: hold
// engine/appc/events.py's namespace (the globals the bodies read) and
// `wrapper_cls`, TGPythonInstanceWrapper: for any instance of it the stock
// GetPyWrapper and _owner_gone bodies run inline (it must have both).
// Called by events.py at import (c_getters.register_event_bus).
PyObject* register_bus(PyObject* module, PyObject* const* args, Py_ssize_t nargs);

}  // namespace dauntless::host::event_bus
