"""The tick-queue differential harness (native App layer Stage 8d, Task 1).

``gen_ops(seed)`` builds one seeded op stream; ``run(ops, impl)`` drives it
through an implementation and returns its TRACE. ``OracleImpl`` runs the
frozen bodies (tests/helpers/tick_queue_oracle.py) over plain doubles;
``LiveImpl`` runs whatever the engine runs today, through real ships, groups,
creators and events. Two traces are compared with :func:`first_difference`.

THE OPS (spec §4, 8d; review fixes I1, I2, M1, L3):

* ``("post", kind, label[, level])``: an alert-level post (``ET_SET_ALERT_
  LEVEL`` through ``AddEvent`` to a ship whose chain passes), a group change
  (``RemoveName`` of a name the group never held: measured on the original to
  post, objects.py RemoveName), a condition change
  (``ConditionEventCreator.ConditionChanged``; creator ``C3`` has no event);
* ``("fresh", kind[, level])``: the same post on a NEW object (a ship, a
  group, a creator and its event) the harness holds only WEAKLY, so the
  queue is its only strong holder (the creator is dropped at once): its
  liveness is traced after every op (I1);
* ``("arm", target, actions)``: the NEXT delivery to `target` (a ship's
  ``SetAlertLevel``, a group's ``ET_OBJECT_GROUP_CHANGED``, a condition
  event's ``AddEvent``) runs `actions`, one-shot, in order: any op below
  but ``arm``, and a ``raise`` of ``QueueRaise(Exception)`` or
  ``QueueAbort(BaseException)``, which ends the action list;
* ``("tick",)``: GameLoop.tick's drain (``_h.tickq_drain``); ``("boundary",)``:
  effect_queue.boundary; ``("scoped_boundary",)``: a boundary inside
  ``effect_queue.scope()``, where ``deferring()`` is True (M1);
  ``("swap_sdk",)`` / ``("swap_mission",)``: the two mission-swap reset
  sites (the live side calls the real ``host_loop.reset_sdk_globals`` /
  ``reset_mission_state``), also from inside a handler mid-drain (I2);
  ``("swap_add_event",)``: replace ``App.g_kEventManager.AddEvent`` (tag
  A <-> B), also mid-drain, so a drain that caches the bound method shows
  (L3).

THE TRACE, plain values, objects by label (``S0`` ships, ``G0`` groups,
``C0`` creators, ``E0`` their events, ``F<n>.<kind>`` fresh objects), never
``id()``:

* ``("alert", ship, level, ship)`` per ``SetAlertLevel`` call;
* ``("group" | "cond", label, event type, destination, source, payload,
  AddEvent tag)`` per ``AddEvent`` of a queued event (payload: the int or
  string of a TGIntEvent / TGStringEvent, else None);
* ``("group_fail", description, event type, destination)`` per
  ``_log_broadcast_failure``; ``("cond_fail", context, exception type,
  message)`` per ``dev_mode.log_swallowed``;
* ``("react", target, actions)`` when an armed reaction runs (before its
  actions);
* ``("raised", op, exception type, message)`` when an op propagates a
  planted raise;
* after EVERY op: ``("queues", alerts, groups, conditions)``, each queue's
  contents in order, then ``("alive", fresh labels still alive)``;
* at the end, after the queues are emptied and a ``gc.collect()``:
  ``("alive_end", ...)``.

LIFETIME (I1): automatic gc is OFF for a run, so liveness is decided by
reference counts alone and is the same on every run; ``run(..., collect=
True)`` (the named lifetime cases) also runs ``gc.collect()`` before each
``alive`` row, as does the end of every run. A queue, a clear or a drain
that keeps a reference it should drop keeps a fresh object alive, and the
``alive`` rows differ.

LIVE QUEUE ACCESS: the live lists are read only by :meth:`LiveImpl.snapshot`
and :meth:`LiveImpl.clear_all`, and the live drains named only by
:meth:`LiveImpl.tick`; 8d's port changes those (to ``_h.tickq_snapshot`` /
``_h.tickq_clear`` / ``_h.tickq_drain``) and nothing else.
"""
from __future__ import annotations

import ast
import gc
import inspect
import random
import textwrap
import types
import weakref

from tests.helpers import tick_queue_oracle as oracle

SHIPS = ("S0", "S1", "S2")
GROUPS = ("G0", "G1", "G2")          # G2 is an ObjectGroupWithInfo
CREATORS = ("C0", "C1", "C2", "C3")  # C3 has no event (SetEvent never called)
EVENTS = ("E0", "E1", "E2")          # Ci's event is Ei
LEVELS = (0, 1, 2)                   # GREEN, YELLOW, RED

#: The condition events' shapes: (kind, payload, destination, source).
#: E0 a bare TGEvent, E1 a TGIntEvent with a destination and a source, E2
#: a TGStringEvent with a source (L3: the whole identity is compared).
EVENT_SHAPES = {
    "E0": ("event", None, None, None),
    "E1": ("int", 7, "S1", "G1"),
    "E2": ("string", "e2", None, "S2"),
}

#: The labels a reaction can be armed on, per kind of delivery.
TARGETS = SHIPS + GROUPS + EVENTS


class QueueRaise(Exception):
    """A planted handler failure of the ordinary kind."""


class QueueAbort(BaseException):
    """A planted handler failure that is not an Exception (as
    KeyboardInterrupt / SystemExit are)."""


def kind_of_target(label):
    return ("alert" if label in SHIPS
            else "group" if label in GROUPS else "cond")


# -- the op stream -------------------------------------------------------------

def _gen_post(rng):
    kind = rng.choice(("alert", "group", "cond"))
    if kind == "alert":
        return ("post", "alert", rng.choice(SHIPS), rng.choice(LEVELS))
    if kind == "group":
        return ("post", "group", rng.choice(GROUPS))
    return ("post", "cond", rng.choice(CREATORS))


def _gen_fresh(rng):
    kind = rng.choice(("alert", "group", "cond"))
    if kind == "alert":
        return ("fresh", "alert", rng.choice(LEVELS))
    return ("fresh", kind)


def _gen_actions(rng, serial):
    actions = []
    for _ in range(rng.randint(1, 3)):
        r = rng.random()
        if r < 0.55:
            actions.append(_gen_post(rng))
        elif r < 0.63:
            actions.append(_gen_fresh(rng))
        elif r < 0.73:
            actions.append(("boundary",))
        elif r < 0.78:
            actions.append(("scoped_boundary",))
        elif r < 0.80:
            # reset_sdk_globals is the dearest op (~1.5 ms live): rarer.
            actions.append(("swap_sdk",))
        elif r < 0.84:
            actions.append(("swap_mission",))
        elif r < 0.88:
            actions.append(("swap_add_event",))
        else:
            serial[0] += 1
            actions.append(("raise", rng.choice(("exc", "base")), serial[0]))
            break
    return tuple(actions)


def gen_ops(seed, n_ops=200):
    rng = random.Random(seed)
    serial = [0]
    ops = []
    for _ in range(n_ops):
        r = rng.random()
        if r < 0.36:
            ops.append(_gen_post(rng))
        elif r < 0.42:
            ops.append(_gen_fresh(rng))
        elif r < 0.68:
            ops.append(("arm", rng.choice(TARGETS), _gen_actions(rng, serial)))
        elif r < 0.84:
            ops.append(("tick",))
        elif r < 0.90:
            ops.append(("boundary",))
        elif r < 0.93:
            ops.append(("scoped_boundary",))
        elif r < 0.95:
            ops.append(("swap_add_event",))
        elif r < 0.9625:
            ops.append(("swap_sdk",))
        else:
            ops.append(("swap_mission",))
    return ops


# -- the driver (shared by both implementations) -------------------------------

class World:
    """The trace, the armed reactions and the fresh objects' weak refs;
    both implementations call back into it at each delivery."""

    def __init__(self, impl):
        self.impl = impl
        self.trace = []
        self.reactions = {}
        self.fresh = []          # (label, weakref), in creation order
        self._n_fresh = 0

    def fresh_label(self, kind):
        label = "F%d.%s" % (self._n_fresh, kind)
        self._n_fresh += 1
        return label

    def hold_weakly(self, label, obj):
        self.fresh.append((label, weakref.ref(obj)))

    def alive(self):
        self.fresh = [(lab, w) for lab, w in self.fresh if w() is not None]
        return tuple(lab for lab, _ in self.fresh)

    def delivered(self, row, target):
        self.trace.append(row)
        pending = self.reactions.get(target)
        if not pending:
            return
        actions = pending.pop(0)
        self.trace.append(("react", target, actions))
        for act in actions:
            if act[0] == "raise":
                cls = QueueRaise if act[1] == "exc" else QueueAbort
                raise cls("planted %d" % act[2])
            do_op(self.impl, act)


def do_op(impl, op):
    name = op[0]
    if name == "post":
        impl.post(*op[1:])
    elif name == "fresh":
        impl.fresh(*op[1:])
    elif name == "arm":
        impl.world.reactions.setdefault(op[1], []).append(op[2])
    elif name == "tick":
        impl.tick()
    elif name == "boundary":
        impl.boundary()
    elif name == "scoped_boundary":
        impl.scoped_boundary()
    elif name == "swap_sdk":
        impl.swap_sdk()
    elif name == "swap_mission":
        impl.swap_mission()
    elif name == "swap_add_event":
        impl.swap_add_event()
    else:
        raise AssertionError(op)


def run(ops, impl, collect=False):
    """Drive `ops` through `impl` (already set up) and return the trace.
    `collect`: a ``gc.collect()`` before every ``alive`` row."""
    world = World(impl)
    impl.world = world
    impl.clear_all()
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        for op in ops:
            try:
                do_op(impl, op)
            except (QueueRaise, QueueAbort) as e:
                world.trace.append(("raised", op[0], type(e).__name__, str(e)))
            world.trace.append(("queues",) + impl.snapshot())
            if collect:
                gc.collect()
            world.trace.append(("alive", world.alive()))
        impl.clear_all()
        if world.alive():
            gc.collect()
        world.trace.append(("alive_end", world.alive()))
    finally:
        if was_enabled:
            gc.enable()
    impl.world = None
    return world.trace


def first_difference(a, b):
    """None when the traces agree, else where and how they first differ."""
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            ctx = a[max(0, i - 4):i]
            return ("row %d differs\n  first:  %r\n  second: %r\n  after: %r"
                    % (i, x, y, ctx))
    if len(a) != len(b):
        n = min(len(a), len(b))
        return ("lengths %d vs %d; first extra row: %r"
                % (len(a), len(b), (a[n:] or b[n:])[0]))
    return None


def coverage(ops, trace):
    """What a stream exercised (to assert the seeds reach every rule)."""
    seen = set()
    kind_of_raise = {}
    for row in trace:
        if row[0] == "react":       # a reaction that actually ran
            kind = kind_of_target(row[1])
            for act in row[2]:
                if act[0] in ("post", "fresh"):
                    seen.add("%s handler %ss %s" % (kind, act[0], act[1]))
                elif act[0] == "raise":
                    kind_of_raise["planted %d" % act[2]] = kind
                else:
                    seen.add("%s handler runs %s" % (kind, act[0]))
        elif row[0] == "group_fail":
            seen.add("group handler's QueueRaise logged")
        elif row[0] == "cond_fail":
            seen.add("cond handler's QueueRaise logged")
        elif row[0] == "raised":
            seen.add("%s handler's %s propagated out of %s"
                     % (kind_of_raise[row[3]], row[2], row[1]))
        elif row[0] in ("group", "cond") and row[6] == "B":
            seen.add("%s delivered through a swapped AddEvent" % row[0])
    # Per op: its rows, against the queues and liveness as it found them.
    before_q = ("queues", (), (), ())
    before_alive = ()
    i = 0
    for op in ops:
        raised = False
        while trace[i][0] != "queues":
            raised = raised or trace[i][0] == "raised"
            i += 1
        q, alive = trace[i], trace[i + 1][1]
        i += 2
        if op[:2] == ("post", "group") and op[2] in before_q[2]:
            seen.add("duplicate group mark")
        if (op[:2] == ("post", "cond") and op[2] != "C3"
                and "E" + op[2][1:] in before_q[3]):
            seen.add("duplicate condition post")
        if op[0].startswith("swap_") and op[0] != "swap_add_event" \
                and any(before_q[1:]):
            seen.add("%s with something queued" % op[0])
        if op[0] == "boundary" and before_q[1] and before_q[3]:
            seen.add("boundary with alerts and conditions queued")
        if op[0] == "scoped_boundary" and before_q[3]:
            seen.add("scoped_boundary with conditions queued")
        queued = {lab for lab, _ in q[1]} | set(q[2]) | set(q[3])
        for lab in alive:
            if lab in queued:
                seen.add("fresh %s alive while queued" % lab.split(".")[1])
        for lab in set(before_alive) - set(alive):
            seen.add("fresh %s freed by %s%s" % (
                lab.split(".")[1], "a raising " if raised else "", op[0]))
        before_q, before_alive = q, alive
    return seen


# -- the oracle implementation -------------------------------------------------

class _Event:
    def __init__(self, payload=None):
        self._type = None
        self._dest = None
        self._source = None
        self.payload = payload

    def SetEventType(self, t):
        self._type = t

    def GetEventType(self):
        return self._type

    def SetDestination(self, d):
        self._dest = d

    def GetDestination(self):
        return self._dest

    def SetSource(self, s):
        self._source = s

    def GetSource(self):
        return self._source


class _Labelled:
    def __init__(self, label):
        self.label = label


class _Ship(_Labelled):
    def SetAlertLevel(self, level):
        self.impl.world.delivered(("alert", self.label, level, self.label),
                                  self.label)


#: The doubles' class names are the live classes' (deliver_changes logs
#: ``type(group).__name__``).
ObjectGroup = type("ObjectGroup", (_Labelled,), {})
ObjectGroupWithInfo = type("ObjectGroupWithInfo", (ObjectGroup,), {})


class _Creator(_Labelled):
    pass


class OracleImpl:
    """The frozen bodies over plain doubles. `et_group_changed` /
    `cond_types`: the real ``ET_OBJECT_GROUP_CHANGED`` and the three
    condition events' types, so both sides trace the same numbers."""

    def __init__(self, et_group_changed, cond_types):
        self.world = None
        self.cond_types = cond_types
        self.ships = {}
        for s in SHIPS:
            self.ships[s] = self._ship(s)
        self.groups = {g: (ObjectGroupWithInfo if g == "G2" else ObjectGroup)(g)
                       for g in GROUPS}
        self.events = {}
        for e, t in zip(EVENTS, cond_types):
            _, payload, dest, source = EVENT_SHAPES[e]
            evt = _Event(payload)
            evt.SetEventType(t)
            evt.SetDestination(self._obj(dest))
            evt.SetSource(self._obj(source))
            evt.label = e
            self.events[e] = evt
        self.creators = {}
        for c in CREATORS:
            cr = _Creator(c)
            cr._event = self.events.get("E" + c[1:])
            self.creators[c] = cr
        impl = self

        class _Manager:
            def _log_broadcast_failure(self, desc, evt):
                impl.world.trace.append(
                    ("group_fail", desc, evt.GetEventType(),
                     impl._label(evt.GetDestination())))

        self._mgr = _Manager()
        self._dispatch = {tag: self._make_dispatch(tag) for tag in "AB"}
        self._tag = "A"
        self._mgr.AddEvent = self._dispatch["A"]
        app = types.SimpleNamespace(
            g_kEventManager=self._mgr, TGEvent_Create=_Event,
            ET_OBJECT_GROUP_CHANGED=et_group_changed)
        dev = types.SimpleNamespace(log_swallowed=self._log_swallowed)
        oracle.configure(app, dev)

    def _ship(self, label):
        ship = _Ship(label)
        ship.impl = self
        return ship

    def _obj(self, label):
        if label is None:
            return None
        return self.ships.get(label) or self.groups[label]

    def _label(self, obj):
        return None if obj is None else obj.label

    def _log_swallowed(self, context, exc):
        self.world.trace.append(
            ("cond_fail", context, type(exc).__name__, str(exc)))

    def _make_dispatch(self, tag):
        def AddEvent(evt):
            self._add_event(evt, tag)
        return AddEvent

    def _add_event(self, evt, tag):
        label = getattr(evt, "label", None)
        kind = "cond"
        if label is None:
            kind, label = "group", self._label(evt.GetDestination())
        self.world.delivered(
            (kind, label, evt.GetEventType(),
             self._label(evt.GetDestination()),
             self._label(evt.GetSource()), evt.payload, tag), label)

    def post(self, kind, label, level=None):
        if kind == "alert":
            oracle.post_alert(self.ships[label], level)
        elif kind == "group":
            oracle.mark_changed_tail(self.groups[label])
        else:
            oracle.condition_changed(self.creators[label])

    def fresh(self, kind, level=None):
        label = self.world.fresh_label(kind)
        if kind == "alert":
            ship = self._ship(label)
            self.world.hold_weakly(label, ship)
            oracle.post_alert(ship, level)
        elif kind == "group":
            group = ObjectGroup(label)
            self.world.hold_weakly(label, group)
            oracle.mark_changed_tail(group)
        else:
            evt = _Event(int(label[1:].split(".")[0]))
            evt.SetEventType(self.cond_types[0])
            evt.label = label
            creator = _Creator(label)
            creator._event = evt
            self.world.hold_weakly(label, evt)
            oracle.condition_changed(creator)

    def tick(self):
        oracle.drain_tick()

    def boundary(self):
        oracle.boundary()

    def scoped_boundary(self):
        with oracle.scope():
            oracle.boundary()

    def swap_sdk(self):
        oracle.clear_at_reset_sdk_globals()

    def swap_mission(self):
        oracle.clear_at_reset_mission_state()

    def swap_add_event(self):
        self._tag = "B" if self._tag == "A" else "A"
        self._mgr.AddEvent = self._dispatch[self._tag]

    def snapshot(self):
        return (tuple((s.label, lv) for s, lv in oracle._pending_alert_levels),
                tuple(g.label for g in oracle.ObjectGroup._changed),
                tuple(e.label for e in oracle._pending_condition_events))

    def clear_all(self):
        oracle.reset()
        self._tag = "A"
        self._mgr.AddEvent = self._dispatch["A"]


# -- the live implementation ---------------------------------------------------

#: The name every group post removes (never added to any group).
_ABSENT_NAME = "tick queue differential: never added"


class LiveImpl:
    """The engine: real ShipClass / ObjectGroup / ConditionEventCreator /
    TGEvent objects, the real drains and reset sites (since Stage 8d.2 the
    native TickQueues, native/src/host/tick_queues.cc). AddEvent,
    ``_log_broadcast_failure`` and ``dev_mode.log_swallowed`` are wrapped
    (through `monkeypatch`) to trace; an ``ET_SET_ALERT_LEVEL`` post goes on
    to the real AddEvent, so it reaches ShipClass.ProcessEvent's queue.
    Objects carry their label as ``_tq_label`` (never an id map: a fresh
    object's id is reused once it is freed)."""

    def __init__(self, monkeypatch):
        import App
        from engine import dev_mode as _dev
        from engine.appc.ships import ShipClass
        from engine.core import ids as _ids
        self.world = None
        self._App = App
        self._ids = _ids
        impl = self

        class _QShip(ShipClass):
            def SetAlertLevel(self, level):
                lab = self._tq_label
                impl.world.delivered(("alert", lab, level, lab), lab)

        self._ship_cls = _QShip
        self.ships = {}
        for s in SHIPS:
            ship = _QShip()
            ship._tq_label = s
            self.ships[s] = ship
        self.groups = {}
        for g in GROUPS:
            grp = App.ObjectGroupWithInfo() if g == "G2" else App.ObjectGroup()
            grp.SetEventFlag(App.ObjectGroup.GROUP_CHANGED)
            grp._tq_label = g
            self.groups[g] = grp
        self.cond_types = tuple(App.Mission_GetNextEventType() for _ in EVENTS)
        self.et_group_changed = App.ET_OBJECT_GROUP_CHANGED
        self._et_alert = App.ET_SET_ALERT_LEVEL
        self._int_cls = type(App.TGIntEvent_Create())
        self._str_cls = type(App.TGStringEvent_Create())
        self.events = {}
        for e, t in zip(EVENTS, self.cond_types):
            kind, payload, dest, source = EVENT_SHAPES[e]
            evt = self._make_event(kind, payload)
            evt.SetEventType(t)
            if dest is not None:
                evt.SetDestination(self._obj(dest))
            if source is not None:
                evt.SetSource(self._obj(source))
            evt._tq_label = e
            self.events[e] = evt
        self.creators = {}
        for c in CREATORS:
            cr = App.ConditionEventCreator()
            if c != "C3":
                cr.SetEvent(self.events["E" + c[1:]])
            self.creators[c] = cr
        self._cond = App.TGCondition()
        self._mgr = mgr = App.g_kEventManager
        self._real_add_event = mgr.AddEvent
        self._dispatch = {tag: self._make_dispatch(tag) for tag in "AB"}
        self._tag = "A"
        monkeypatch.setattr(mgr, "AddEvent", self._dispatch["A"])
        monkeypatch.setattr(mgr, "_log_broadcast_failure",
                            self._log_broadcast_failure)
        monkeypatch.setattr(_dev, "log_swallowed", self._log_swallowed)

    def _make_event(self, kind, payload):
        App = self._App
        if kind == "int":
            evt = App.TGIntEvent_Create()
            evt.SetInt(payload)
        elif kind == "string":
            evt = App.TGStringEvent_Create()
            evt.SetString(payload)
        else:
            evt = App.TGEvent_Create()
        return evt

    def _obj(self, label):
        return self.ships.get(label) or self.groups[label]

    @staticmethod
    def _label(obj):
        return None if obj is None else obj._tq_label

    def _payload(self, evt):
        """The int of a TGIntEvent, the string of a TGStringEvent, else
        None (by class: the base TGEvent answers GetCString too)."""
        if isinstance(evt, self._int_cls):
            return evt.GetInt()
        if isinstance(evt, self._str_cls):
            return evt.GetCString()
        return None

    def _log_broadcast_failure(self, desc, evt):
        self.world.trace.append(
            ("group_fail", desc, evt.GetEventType(),
             self._label(evt.GetDestination())))

    def _log_swallowed(self, context, exc):
        self.world.trace.append(
            ("cond_fail", context, type(exc).__name__, str(exc)))

    def _make_dispatch(self, tag):
        def AddEvent(evt):
            return self._add_event(evt, tag)
        return AddEvent

    def _add_event(self, evt, tag):
        et = evt.GetEventType()
        if et == self._et_alert:
            return self._real_add_event(evt)
        label = getattr(evt, "_tq_label", None)
        kind = "cond"
        if label is None and et == self.et_group_changed:
            kind, label = "group", self._label(evt.GetDestination())
        if label is None:
            # Anything else (an engine-internal post) goes on untouched.
            return self._real_add_event(evt)
        self.world.delivered(
            (kind, label, et, self._label(evt.GetDestination()),
             self._label(evt.GetSource()), self._payload(evt), tag), label)

    def _post_alert(self, ship, level):
        App = self._App
        evt = App.TGIntEvent_Create()
        evt.SetDestination(ship)
        evt.SetEventType(App.ET_SET_ALERT_LEVEL)
        evt.SetInt(level)
        App.g_kEventManager.AddEvent(evt)

    def post(self, kind, label, level=None):
        if kind == "alert":
            self._post_alert(self.ships[label], level)
        elif kind == "group":
            self.groups[label].RemoveName(_ABSENT_NAME)
        else:
            self.creators[label].ConditionChanged(self._cond)

    def fresh(self, kind, level=None):
        App = self._App
        label = self.world.fresh_label(kind)
        if kind == "alert":
            ship = self._ship_cls()
            # Out of the strong id registry, as ObjectGroup / TGEvent hold
            # themselves (engine/core/ids.py): the queue is its only holder.
            self._ids.hold_weakly(ship)
            ship._tq_label = label
            self.world.hold_weakly(label, ship)
            self._post_alert(ship, level)
        elif kind == "group":
            group = App.ObjectGroup()
            group.SetEventFlag(App.ObjectGroup.GROUP_CHANGED)
            group._tq_label = label
            self.world.hold_weakly(label, group)
            group.RemoveName(_ABSENT_NAME)
        else:
            evt = self._make_event("int", int(label[1:].split(".")[0]))
            evt.SetEventType(self.cond_types[0])
            evt._tq_label = label
            creator = App.ConditionEventCreator()
            creator.SetEvent(evt)
            self.world.hold_weakly(label, evt)
            creator.ConditionChanged(self._cond)

    def tick(self):
        # engine/core/loop.py's one drain (Stage 8d.2: the native TickQueues
        # drain alerts, then groups, then conditions; the differential's test
        # file pins its position in loop.py).
        import _dauntless_host as _h
        _h.tickq_drain()

    def boundary(self):
        from engine.appc import effect_queue
        effect_queue.boundary()

    def scoped_boundary(self):
        from engine.appc import effect_queue
        with effect_queue.scope():
            effect_queue.boundary()

    def swap_sdk(self):
        from engine import host_loop
        host_loop.reset_sdk_globals()

    def swap_mission(self):
        from engine import host_loop
        host_loop.reset_mission_state(None)

    def swap_add_event(self):
        self._tag = "B" if self._tag == "A" else "A"
        self._mgr.AddEvent = self._dispatch[self._tag]

    def snapshot(self):
        import _dauntless_host as _h
        return (tuple((self._label(s), lv)
                      for s, lv in _h.tickq_snapshot("alerts")),
                tuple(self._label(g) for g in _h.tickq_snapshot("groups")),
                tuple(self._label(e)
                      for e in _h.tickq_snapshot("conditions")))

    def clear_all(self):
        import _dauntless_host as _h
        for kind in ("alerts", "groups", "conditions"):
            _h.tickq_clear(kind)
        self._tag = "A"
        self._mgr.AddEvent = self._dispatch["A"]


# -- the drift check: oracle bodies vs the Python still in the engine ---------

def _strip(node):
    """A function's statements as AST dumps, minus its docstring and its
    import statements at any depth (the oracle drops the bodies' imports)."""
    class _NoImports(ast.NodeTransformer):
        def visit_Import(self, n):
            return None

        visit_ImportFrom = visit_Import

    body = list(node.body)
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]
    body = [_NoImports().visit(s) for s in body]
    return [ast.dump(s) for s in body if s is not None]


def _fn_node(obj):
    return ast.parse(textwrap.dedent(inspect.getsource(obj))).body[0]


def _live_pairs():
    """(name, oracle body, a resolver of the live body's statements). The
    live side is resolved only for a name not PORTED: a ported body may no
    longer exist."""
    from engine.appc import ai, effect_queue, ships
    from engine.appc.objects import ObjectGroup as LiveGroup
    o = oracle

    def body(get):
        return lambda: _strip(_fn_node(get()))
    pairs = [
        ("apply_pending_alert_levels", o.apply_pending_alert_levels,
         body(lambda: ships.apply_pending_alert_levels)),
        ("ObjectGroup.deliver_changes", o.ObjectGroup.deliver_changes,
         body(lambda: LiveGroup.deliver_changes)),
        ("ConditionEventCreator.ConditionChanged",
         o.ConditionEventCreator.ConditionChanged,
         body(lambda: ai.ConditionEventCreator.ConditionChanged)),
        ("deliver_condition_events", o.deliver_condition_events,
         body(lambda: ai.deliver_condition_events)),
        ("effect_queue.boundary", o.boundary,
         body(lambda: effect_queue.boundary)),
        ("effect_queue.deferring", o.deferring,
         body(lambda: effect_queue.deferring)),
        # The tail: the oracle's whole body vs the live method's last
        # statement.
        ("ObjectGroup._mark_changed(tail)", o.ObjectGroup._mark_changed_tail,
         lambda: _strip(_fn_node(LiveGroup._mark_changed))[-1:]),
    ]
    return [(n, _strip(_fn_node(a)), live) for n, a, live in pairs]


def compare_with_live():
    """(checked, mismatched names) over the oracle bodies not PORTED."""
    checked, mismatched = 0, []
    for name, mine, live in _live_pairs():
        if name in oracle.PORTED:
            continue
        checked += 1
        if mine != live():
            mismatched.append(name)
    return checked, mismatched


# -- recorded vectors (spec §4: oracle -> vectors; retired with the oracle) -----

VECTORS_FORMAT = 1
VECTOR_N_OPS = 200


def _listify(x):
    """The JSON shape of a trace or op list (tuples become lists)."""
    if isinstance(x, (tuple, list)):
        return [_listify(i) for i in x]
    return x


def _tuplify(x):
    if isinstance(x, list):
        return tuple(_tuplify(i) for i in x)
    return x


def vector_seeds(orc, required, limit=400):
    """The seeds to record: each (in order) that reaches a coverage item no
    earlier one did, until `required` is covered, then a fixed tail of 8 more
    (the first seeds after the last pick) so a stream with no new item still
    has company. Deterministic."""
    picked, seen, tail = [], set(), 0
    for seed in range(limit):
        ops = gen_ops(seed, VECTOR_N_OPS)
        got = coverage(ops, run(ops, orc))
        if not (got - seen):
            if required <= seen and tail < 8:
                picked.append(seed)
                tail += 1
            if required <= seen and tail >= 8:
                break
            continue
        seen |= got
        picked.append(seed)
    assert required <= seen, sorted(required - seen)
    return picked


def record_vectors(orc, required):
    """The vectors, recorded from the ORACLE side: [{seed, ops, trace}]."""
    out = []
    for seed in vector_seeds(orc, required):
        ops = gen_ops(seed, VECTOR_N_OPS)
        out.append({"seed": seed, "ops": _listify(ops),
                    "trace": _listify(run(ops, orc))})
    return {"format": VECTORS_FORMAT, "n_ops": VECTOR_N_OPS, "vectors": out}


def dump_vectors(doc):
    import json
    return json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n"


def replay_vector(vec, impl):
    """Run a recorded vector's ops through `impl`; (expected, actual) traces
    in their JSON shape."""
    ops = [_tuplify(o) for o in vec["ops"]]
    return vec["trace"], _listify(run(ops, impl))
