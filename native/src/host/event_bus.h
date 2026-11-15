// native/src/host/event_bus.h
//
// The event bus in C (native App layer Stage 4d; spec
// docs/superpowers/specs/2026-11-15-native-app-stage4d-event-bus-design.md).
// The handler bodies stay SDK Python; this is the machinery that walks to
// them. Task 2: the instance handler chain; Task 3: AddEvent and its
// dispatch; Task 4: handler registration and removal. The frozen Python
// bodies it replaces are
// tests/helpers/event_bus_oracle.py's, and the differential
// (tests/helpers/event_bus_diff.py) proves these against them.
//
// Each function below is a method body installed on its class as a C method
// descriptor through method_getters.cc's fixed table (kFixed; the install
// table is engine/appc/c_getters.py's _event_bus()). An ordinary class
// attribute (the Appc contract, our design): a subclass's own ProcessEvent
// wins and is called, as any Python override is.
//
// The tables are still the Python ones (C++ takes them over in Task 5, spec
// R1): an object's `_handlers` {type: [qualified name, ...]} and its
// `_dispatch_stack` list, the manager's `_broadcast_handlers` and
// `_method_handlers` (each method list a `_HandlerList` carrying its dedupe
// index), read and mutated through the generic C API exactly where the
// Python bodies did, so the frame depth stays visible there.
#pragma once

#include <Python.h>

namespace dauntless::host::event_bus {

// TGEventHandlerObject.ProcessEvent(event), METH_O. BC's chain is LIFO: the
// most recently registered handler runs first, and the next (older) one
// runs only when a handler calls pObject.CallNextHandler(pEvent); a handler
// that returns without it stops the chain (SDK-forced: E1M2's HailHandler
// returns before HelmMenuHandlers.Hail's "no response"). Exactly the body:
// `names = self._handlers.get(event.GetEventType(), [])`; nothing to run
// returns (no `_chain_passed` write); else a frame over a REVERSED SNAPSHOT
// of `names` is pushed on `self._dispatch_stack`, the first hop runs, and
// in every case the frame is popped (`self._dispatch_stack.pop()`) and
// `event._chain_passed` set to whether the walk ran past the oldest
// handler. Handler exceptions propagate (the harness's
// test_loop_fail_bad_timer; button clicks swallow and log at
// SendActivationEvent).
PyObject* process_event(PyObject* self, PyObject* event);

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
// raises RecursionError at the depth the Python one did (never a C stack
// overflow: the skips loop, holding their counts until the hop returns).
PyObject* call_next_handler(PyObject* self, PyObject* const* args,
                            Py_ssize_t nargs, PyObject* kwnames);

// TGPythonInstanceWrapper.ProcessEvent(event), METH_O: `names =
// self._method_handlers.get(event.GetEventType(), [])`; `py =
// self.GetPyWrapper()` (called: a subclass may override it); None returns;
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
//     after step 3: the same filter rule; `wrapper.GetPyWrapper()` (the
//     stock body inline, an override called; decided per type version);
//     None prunes once if the owner is gone and skips; `getattr(py, method,
//     None)` (only AttributeError suppressed) called with the event.
//  5. `finally`: `_release_id(event._obj_id)`.
// The destination is re-read for every filtered entry (spec R3): through
// the 4a slot getter's own C function when the event's type resolves
// GetDestination to it (per type version), else by calling GetDestination.
// The walk holds what the Python locals held, for as long (dest, the
// deref'd filter target, the resolved function, the owner and its bound
// method, each until the next assignment to its name); when an error
// leaves a body they stay alive with the exception's traceback, as the
// Python frame's did (a frame object named after the body, filed under
// events.py, holds them; our design). Globals
// (_freed_types, _SWEEP_SMALL, _release_id ...) are read from events'
// namespace at each use (spec R5).
PyObject* add_event(PyObject* self, PyObject* event);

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
// the duplicate check reads the list's dedupe index (`_HandlerList._dedupe`
// = [length, {(id(wrapper), method, id(target) or None): entry}, length at
// last prune]), valid only while the list keeps that length (else rebuilt
// by `_reindex`). A stale index hit (the indexed entry dead: its owner or
// filter freed, the id possibly reused) or a list doubled since its last
// prune (and at least `_PRUNE_FLOOR` long) is pruned of dead entries in
// place first (our design: amortised constant time). The event type is
// recorded in the wrapper's `_broadcast_types` (the freed-owner sweep).
PyObject* add_method_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kwnames);

// TGEventManager.RemoveBroadcastHandler(event_type, dest_or_wrapper,
// qualified_name_or_method, target=None), also installed as
// RemoveBroadcastHandlerForInstance: the FIRST func entry whose object IS
// `dest_or_wrapper` and whose name `==` the given one, else the first
// method entry with that wrapper, an `==` method name and a live filter
// that IS `target`; the scan walks the live list (an `==` may run Python).
// Identity, not ==, for the object (SDK-forced: `_Stub.__eq__` is
// type-based). A removed method entry leaves the dedupe index in step when
// it was in step.
PyObject* remove_handler(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames);

// event_bus_register(events_globals, wrapper_cls), METH_FASTCALL: hold
// engine/appc/events.py's namespace (the globals the bodies read) and
// `wrapper_cls`'s own GetPyWrapper and _owner_gone (the stock bodies that
// run inline). Called by events.py at import (c_getters.register_event_bus).
PyObject* register_bus(PyObject* module, PyObject* const* args, Py_ssize_t nargs);

}  // namespace dauntless::host::event_bus
