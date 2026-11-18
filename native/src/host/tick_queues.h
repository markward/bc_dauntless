// native/src/host/tick_queues.h
//
// The tick queues in C (native App layer Stage 8d, D2; spec
// docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
// §2.5 Q1-Q5, §3.4). Three per-tick deferred lists, each of owned
// references, that the GameLoop drains after the AI window (where BC
// drained its event queue: SDK-visible, so kept like for like):
//
//   alerts      (ship, level): ET_SET_ALERT_LEVEL levels whose ship chain
//               passed (ShipClass.ProcessEvent). Drained by taking the
//               batch, then ship.SetAlertLevel(level) for each; no try: an
//               exception drops the rest of the batch and propagates (Q1).
//   groups      ObjectGroups changed since the last drain, deduplicated by
//               identity, in first-mark order (ObjectGroup._mark_changed).
//               Drained by taking the batch, then the Python body
//               ObjectGroup._post_changed(group) for each (it builds the
//               event, posts it and logs an Exception itself); anything
//               escaping it drops the rest and propagates (Q2).
//   conditions  ConditionEventCreator events, no dedupe. Drained by popping
//               the head until empty (an event queued meanwhile goes out in
//               the same drain), App.g_kEventManager.AddEvent(evt) looked
//               up per event; an Exception goes to the Python
//               ai._log_condition_event_failure(e), anything else
//               propagates and the rest stay queued (Q3).
//
// tickq_drain() drains alerts, groups, conditions (GameLoop.tick);
// tickq_drain_conditions() the conditions alone (effect_queue.boundary,
// Q4); tickq_clear(kind) is the reset sites' clear (Q5). With all three
// empty a drain runs no Python. Every call into Python a drain makes runs
// under the "delivery" native context (native_context.h), for the Stage 4
// exit check's attribution.
//
// GC (our design): the lists hold strong references, as the module-level
// Python lists they replace did; those were GC roots and so are these (a
// reference the collector cannot see keeps its object reachable), so
// nothing gains or loses collectability. The store is never destroyed (no
// decref after the interpreter ends).
#pragma once

#include <Python.h>

namespace dauntless::host::tickq {

// Add the tickq_* functions to `module`: 0, or -1 with a Python error.
// host_bindings.cc calls it once at module init.
int install(PyObject* module);

}  // namespace dauntless::host::tickq
