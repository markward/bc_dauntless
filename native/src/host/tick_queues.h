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
//               batch, then ship.SetAlertLevel(level) for each through
//               call_native: the C function (Ruling OVR-1: an override or
//               patch is not called), the attribute only for an object no
//               App class declares it on; no try: an exception drops the
//               rest of the batch and propagates (Q1).
//   groups      ObjectGroups changed since the last drain, deduplicated by
//               identity, in first-mark order (ObjectGroup._mark_changed).
//               Drained by taking the batch, then the C body
//               objects::group_post_changed(group) for each, called
//               directly (it builds the event, posts it and logs an
//               Exception itself; checkpoint A sweep A8c-3, H15: no
//               installed or patched Python object); anything escaping it
//               drops the rest and propagates (Q2).
//   conditions  ConditionEventCreator events, no dedupe. Drained by popping
//               the head until empty (an event queued meanwhile goes out in
//               the same drain), App.g_kEventManager read per event and
//               posted through the C AddEvent (event_bus.h post; Ruling
//               OVR-1); an Exception goes to the installed
//               ai._log_condition_event_failure(e), anything else
//               propagates and the rest stay queued (Q3).
//
// tickq_drain() drains alerts, groups, conditions (GameLoop.tick);
// tickq_drain_conditions() the conditions alone (effect_queue.boundary,
// Q4); tickq_clear(kind) is the reset sites' clear (Q5). With all three
// empty a drain runs no Python. The drains push NO native context
// (native_context.h; controller ruling, 8d.2 review I-1): the Python drains
// they replace were never Stage 4 exit DRIVERS, so the frames they enter
// stay attributed as before ("plain" unless a driver is above), and
// "delivery" stays the timers' and processes' (8a, 8b).
//
// THE PYTHON CALLOUTS, CLASSIFIED (Ruling OVR-12; checkpoint A sweep).
// tickq_install registers ONE callable:
//   ai._log_condition_event_failure(e)   the condition drain's `except
//            Exception` arm. Our own glue, NOT SDK-forced: a
//            functools.partial of the C swallow log's binding
//            (dev_log_swallowed, "AI add activation event"), so the arm
//            enters no Python frame (hygiene T5-31, H4 A10). As every
//            native swallow, the observer sees it and a patch of
//            dev_mode.log_swallowed does not (Ruling OVR-1 slice 4f).
// Nothing else is installed: the alert drain calls SetAlertLevel through
// method_table::call_native (ShipClass's C function; the attribute only for
// an object no App class declares it on, a test double), the group drain
// the C objects::group_post_changed, the condition drain the C AddEvent.
// `App.g_kEventManager` is read by
// attribute per event (an SDK-visible global, a read, not a callback). The
// handlers a posted event reaches are SDK script code and run as Python by
// their nature.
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

// tickq_drain_conditions()'s body, for a C caller (effect_drain.cc's
// boundary, Stage 9+10 D4): 0, or -1 with a Python error.
int drain_condition_events();

// `tickq_post_group(group)` for C callers (ObjectGroup._mark_changed,
// objects_native.cc; checkpoint A sweep A8c-3, H2): the group queued once
// (identity), in first-mark order. 0.
int post_group(PyObject* group);

// `tickq_post_condition(evt)` for C callers (ConditionEventCreator's
// ConditionChanged, ai_native_objects.cc): the event queued. 0.
int post_condition_event(PyObject* evt);

// `tickq_post_alert(ship, level)` for a C caller (ShipClass.ProcessEvent's
// alert step, ships_native.cc): `ship.SetAlertLevel(level)` queued for the
// next drain. 0.
int post_alert_level(PyObject* ship, PyObject* level);

}  // namespace dauntless::host::tickq
