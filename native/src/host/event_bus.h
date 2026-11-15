// native/src/host/event_bus.h
//
// The event bus in C (native App layer Stage 4d; spec
// docs/superpowers/specs/2026-11-15-native-app-stage4d-event-bus-design.md).
// The handler bodies stay SDK Python; this is the machinery that walks to
// them. Task 2: the instance handler chain. The frozen Python bodies it
// replaces are tests/helpers/event_bus_oracle.py's, and the differential
// (tests/helpers/event_bus_diff.py) proves these against them.
//
// Each function below is a method body installed on its class as a C method
// descriptor through method_getters.cc's fixed table (kFixed; the install
// table is engine/appc/c_getters.py's _event_bus()). An ordinary class
// attribute (the Appc contract, our design): a subclass's own ProcessEvent
// wins and is called, as any Python override is.
//
// The tables are still the Python ones in this task (C++ takes them over in
// Task 5, spec R1): an object's `_handlers` {type: [qualified name, ...]}
// and its `_dispatch_stack` list, read through PyObject_GetAttr exactly where
// the Python body read them, so the frame depth stays visible there.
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

}  // namespace dauntless::host::event_bus
