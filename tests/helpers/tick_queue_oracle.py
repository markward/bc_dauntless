"""The frozen per-tick deferred lists: a TEST ORACLE, not engine code.

Native App layer Stage 8, sub-stage 8d (D2), Task 1 (spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
proximity-design.md §2.5 Q1-Q5, §3.4). Stage 8d moves today's three
module/class-level lists (alert levels, group changes, condition events)
into one native ``TickQueues`` and deletes the Python bodies; this file
keeps them, as they stood at 6e4659d1b, and tests/helpers/tick_queue_diff.py
proves whatever the engine runs against them.

The bodies, VERBATIM except as listed under DEPARTURES:

- ``_pending_alert_levels`` + ``apply_pending_alert_levels``
  (engine/appc/ships.py:2330-2339), and the post, the last line of
  ``ShipClass.ProcessEvent`` (ships.py:1299-1300) as :func:`post_alert`;
- ``ObjectGroup._changed`` + the queue TAIL of ``_mark_changed`` (the
  dedupe-by-identity append, objects.py:1319-1320) + ``deliver_changes``
  (objects.py:1322-1341);
- ``ConditionEventCreator.ConditionChanged`` (ai.py:1340-1351),
  ``_pending_condition_events`` + ``deliver_condition_events``
  (ai.py:1355-1369);
- ``effect_queue.boundary`` (engine/appc/effect_queue.py:528-544), the
  SECOND drain point, which drains the condition events alone;
- the drain order of ``GameLoop.tick`` (engine/core/loop.py:69-80) as
  :func:`drain_tick`;
- ``effect_queue.deferring`` (effect_queue.py:413-427), the gate
  ``boundary`` reads;
- the per-test alert clear in tests/conftest.py (1169-1175) as
  :func:`clear_at_conftest_reset`;
- the mission-swap clears: ``host_loop.reset_sdk_globals``
  (engine/host_loop.py:4464-4465) as :func:`clear_at_reset_sdk_globals`,
  ``host_loop.reset_mission_state`` (host_loop.py:7804-7807) as
  :func:`clear_at_reset_mission_state`.

DEPARTURES (our design, to keep it importing no engine code):

- The bodies' ``import App`` / ``from engine.appc.ai import ...`` lines are
  dropped; ``App``, ``dev_mode``, ``flush`` and ``deferring`` are this
  module's globals, which :func:`configure` binds to the harness's doubles.
  ``deferring`` and its three globals are effect_queue's, verbatim
  (effect_queue.py:413-427); ``scope`` is effect_queue's reduced (see its
  docstring); ``flush`` stands for effect_queue's with an EMPTY combat queue
  (the differential posts no combat effect, so the live flush delivers
  nothing SDK-visible). The harness opens scopes (``scoped_boundary``),
  never a native session.
- :func:`post_alert` takes ``(ship, level)``: the live post is the chain-
  passed tail of ``ShipClass.ProcessEvent``, whose instance chain is the
  event bus's (Stage 4d's own oracle), not this queue's.
- ``_mark_changed``'s HEAD (which names and flags post at all) stays
  Python through 8d (spec §3.4: the post is "from the last lines of
  ``ObjectGroup._mark_changed``"); only the tail is here.

EVOLUTION RULE (as tests/helpers/event_bus_oracle.py): a change to a list's
BEHAVIOUR changes this oracle in the same commit. A PORT never edits an
oracle body: when an 8d task deletes a live body, it adds the body's name to
:data:`PORTED` (so :func:`compare_with_live` stops comparing it) and leaves
the text here as it is. While a body still exists in Python and is not
PORTED, the differential's test file fails on any drift between the two.
"""
# ruff: noqa
# flake8: noqa
from __future__ import annotations

import contextlib

# -- the doubles the bodies read (bound by configure) ------------------------

#: Stands for the App module: ``g_kEventManager`` (``AddEvent``,
#: ``_log_broadcast_failure``), ``TGEvent_Create``, ``ET_OBJECT_GROUP_CHANGED``.
App = None
#: Stands for engine.dev_mode: ``log_swallowed(context, exc)``.
dev_mode = None


# effect_queue.py:413-415, the deferral state deferring() reads (the
# harness opens scopes; it never opens a native session).
_depth = 0              # open scopes
_sessions = 0           # open native-session deferrals (session())
_draining = False       # a flush is delivering: producers act at once


def deferring() -> bool:
    """Whether a producer must append (post) rather than act: inside an
    open native session (even mid-delivery), or the scope while it is not
    draining."""
    return _sessions > 0 or (_depth > 0 and not _draining)


def flush() -> None:
    """effect_queue.flush with an empty combat queue: no entry, so nothing
    is delivered; ``_draining`` is True only inside it (effect_queue.py
    flush), which nothing can observe with nothing to deliver."""


@contextlib.contextmanager
def scope():
    """effect_queue.scope (effect_queue.py:430-455), REDUCED (our design):
    open the deferral scope; the outermost exit flushes. Left out: the
    frame-profiler row, the reset() epoch (the harness never resets
    effect_queue inside a scope) and the exit-flush error notes (an empty
    flush raises nothing)."""
    global _depth
    _depth += 1
    try:
        yield
    finally:
        _depth -= 1
        if _depth == 0:
            flush()


def configure(app, dev_mode_ns) -> None:
    """Bind the doubles the bodies read, and empty the three lists."""
    global App, dev_mode
    App = app
    dev_mode = dev_mode_ns
    reset()


def reset() -> None:
    """Empty the three lists and close any scope (between seeds; not an
    engine site)."""
    global _depth
    _depth = 0
    del _pending_alert_levels[:]
    ObjectGroup._changed = []
    del _pending_condition_events[:]


# -- Q1. alert levels: engine/appc/ships.py ----------------------------------

def post_alert(ship, level) -> None:
    """ships.py:1299-1300, the chain-passed tail of ShipClass.ProcessEvent
    (``_pending_alert_levels.append((self, int(event.GetInt())))``)."""
    _pending_alert_levels.append((ship, int(level)))


# ships.py:2328-2339, verbatim.
# (ship, level) from ET_SET_ALERT_LEVEL events whose chain passed, in posting
# order. See ShipClass.ProcessEvent.
_pending_alert_levels: list = []


def apply_pending_alert_levels() -> None:
    """Apply the queued ET_SET_ALERT_LEVEL levels. GameLoop.tick calls this
    once per tick, after the AI window, where BC drained its event queue."""
    pending = list(_pending_alert_levels)
    del _pending_alert_levels[:]
    for ship, level in pending:
        ship.SetAlertLevel(level)


# -- Q2. group changes: engine/appc/objects.py -------------------------------

class ObjectGroup:
    """Holder for objects.py's ObjectGroup queue members. Never instantiated
    by the harness: the bodies run with ``self`` / ``cls`` the harness's
    group doubles, and ``ObjectGroup._changed`` is this class's."""

    # ── ET_OBJECT_GROUP_CHANGED ──────────────────────────────────────────────
    # Groups changed since the last tick boundary, in first-change order.
    _changed: "list" = []

    def _mark_changed_tail(self) -> None:
        """objects.py:1319-1320, the tail of ObjectGroup._mark_changed (its
        head, which decides whether this name posts, stays Python)."""
        if not any(g is self for g in ObjectGroup._changed):
            ObjectGroup._changed.append(self)

    @classmethod
    def deliver_changes(cls) -> None:
        """Post one ET_OBJECT_GROUP_CHANGED per group changed since the last
        call (GameLoop.tick, after the AI window, where BC drained its event
        queue). Destination = the group, as broadcast_membership. A handler's
        own edits queue for the next boundary. Each post is isolated: a
        handler failure must not stop the next group's event."""
        if not cls._changed:
            return
        groups, cls._changed = cls._changed, []
        for group in groups:
            evt = App.TGEvent_Create()
            evt.SetEventType(App.ET_OBJECT_GROUP_CHANGED)
            evt.SetDestination(group)
            try:
                App.g_kEventManager.AddEvent(evt)
            except Exception:
                App.g_kEventManager._log_broadcast_failure(
                    "ObjectGroup changed -> %s" % type(group).__name__, evt)


def mark_changed_tail(group) -> None:
    """Run the tail with ``self`` = `group` (the live method is called on
    the group, so ``ObjectGroup`` in its body is objects.py's class)."""
    ObjectGroup._mark_changed_tail(group)


# -- Q3. condition events: engine/appc/ai.py ---------------------------------

class ConditionEventCreator:
    """Holder for ConditionEventCreator.ConditionChanged. The harness's
    creator doubles carry ``_event`` (None = SetEvent never called)."""

    def ConditionChanged(self, cond) -> None:
        # Queue the stored event; deliver_condition_events posts it at the
        # tick boundary. BC's event queue delivers it after the code that
        # changed the condition has finished, so a handler reads the status
        # that code left, not a passing one. ConditionInRange.SetObjects
        # (run on every ET_OBJECT_GROUP_CHANGED of its group) sets its status
        # to 0, then back to 1 for each object already in range. Posted at
        # once, DynamicMusic read the 0 and switched to Starting Ambient
        # mid-fight, then back to a new combat track.
        if self._event is None:
            return
        _pending_condition_events.append(self._event)


def condition_changed(creator, cond=None) -> None:
    ConditionEventCreator.ConditionChanged(creator, cond)


# Events queued by ConditionEventCreator.ConditionChanged, oldest first.
_pending_condition_events: list = []


def deliver_condition_events() -> None:
    """Post every queued condition event, in order. GameLoop.tick calls it
    right after ObjectGroup.deliver_changes, whose handlers are the usual
    source of a passing status. An event queued while these are delivered
    goes out in the same call, as a queue drained to empty would."""
    while _pending_condition_events:
        evt = _pending_condition_events.pop(0)
        try:
            App.g_kEventManager.AddEvent(evt)
        except Exception as _e:
            dev_mode.log_swallowed("AI add activation event", _e)


# -- Q4. the two drain points ------------------------------------------------

def boundary() -> None:
    """THE TICK BOUNDARY (native damage, rulings M5, R8): deliver every
    queued entry, the damage kinds held since the last boundary included,
    unless something still defers (the tick's scope then delivers at its
    exit, which is the boundary). host_loop calls it after each tick's
    combat step (_combat_tick_boundary, both switch states) and once more
    after the frame's post-step pass (radiation, collisions, scenery,
    hull_breakup); a GameLoop the host does not drive, at the end of its
    tick. Inside a delivery: what is queued now is delivered there.

    Condition events a delivery queued (a watcher crossing flips a
    ConditionScript; ai.ConditionEventCreator) go out here too, after it,
    so the handler reads the status the boundary left."""
    if not deferring():
        flush()
        deliver_condition_events()


def drain_tick() -> None:
    """engine/core/loop.py:69-80: GameLoop.tick's three drains, after the AI
    window, in this order (the surrounding comments there)."""
    apply_pending_alert_levels()
    ObjectGroup.deliver_changes()
    deliver_condition_events()


# -- Q5. the mission-swap clears ---------------------------------------------

def clear_at_reset_sdk_globals() -> None:
    """engine/host_loop.py:4463-4465 (reset_sdk_globals)."""
    # Queued ET_SET_ALERT_LEVEL levels belong to the outgoing mission's ships.
    del _pending_alert_levels[:]


def clear_at_conftest_reset() -> None:
    """tests/conftest.py:1169-1175, the per-test autouse reset: the alerts
    only (a THIRD clear site, test-only; 8d.2 must migrate it, and its
    ``except Exception: pass`` would hide a deleted list)."""
    del _pending_alert_levels[:]


def clear_at_reset_mission_state() -> None:
    """engine/host_loop.py:7800-7807 (reset_mission_state)."""
    ObjectGroup._changed = []
    _pending_condition_events.clear()


# -- the drift check's bookkeeping -------------------------------------------

#: Oracle bodies whose live Python body an 8d task has deleted (see the
#: evolution rule). The check itself is tick_queue_diff.compare_with_live
#: (it imports the engine; this file never does). Stage 8d.2 (the native
#: TickQueues): the three drains are deleted, and the three posts and the
#: boundary now call the native queue, so only ``deferring`` stays Python.
PORTED: "set[str]" = {
    "apply_pending_alert_levels",
    "ObjectGroup.deliver_changes",
    "ConditionEventCreator.ConditionChanged",
    "deliver_condition_events",
    "effect_queue.boundary",
    "ObjectGroup._mark_changed(tail)",
}
