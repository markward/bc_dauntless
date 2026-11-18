"""The tick-queue differential harness (native App layer Stage 8d, Task 1).

``gen_ops(seed)`` builds one seeded op stream; ``run(ops, impl)`` drives it
through an implementation and returns its TRACE. ``OracleImpl`` runs the
frozen bodies (tests/helpers/tick_queue_oracle.py) over plain doubles;
``LiveImpl`` runs whatever the engine runs today, through real ships, groups,
creators and events. Two traces are compared with :func:`first_difference`.

THE OPS (spec §4, 8d):

* ``("post", kind, label[, level])``: an alert-level post (``ET_SET_ALERT_
  LEVEL`` through ``AddEvent`` to a ship whose chain passes), a group change
  (``RemoveName`` of a name the group never held: measured on the original to
  post, objects.py RemoveName), a condition change
  (``ConditionEventCreator.ConditionChanged``; creator ``C3`` has no event);
* ``("arm", target, actions)``: the NEXT delivery to `target` (a ship's
  ``SetAlertLevel``, a group's ``ET_OBJECT_GROUP_CHANGED``, a condition
  event's ``AddEvent``) runs `actions`, one-shot, in order: more posts of
  any kind, a ``boundary`` (a mid-tick condition drain from inside a
  handler), and a ``raise`` of ``QueueRaise(Exception)`` or
  ``QueueAbort(BaseException)``, which ends the action list;
* ``("tick",)``: GameLoop.tick's three drains; ``("boundary",)``:
  effect_queue.boundary; ``("swap_sdk",)`` / ``("swap_mission",)``: the two
  mission-swap reset sites (the live side calls the real
  ``host_loop.reset_sdk_globals`` / ``reset_mission_state``).

THE TRACE, plain values, objects by label (``S0`` ships, ``G0`` groups,
``C0`` creators, ``E0`` their events), never ``id()``:

* ``("alert", ship, level, ship)`` per ``SetAlertLevel`` call;
* ``("group", group, event type, destination)`` / ``("cond", event, event
  type, destination)`` per ``AddEvent`` of a queued event;
* ``("group_fail", description, event type, destination)`` per
  ``_log_broadcast_failure``; ``("cond_fail", context, exception type,
  message)`` per ``dev_mode.log_swallowed``;
* ``("react", target, actions)`` when an armed reaction runs (before its
  actions);
* ``("raised", op, exception type, message)`` when an op propagates a
  planted raise;
* after EVERY op: ``("queues", alerts, groups, conditions)``, each queue's
  contents in order.

LIVE QUEUE ACCESS: the live lists are read only by :meth:`LiveImpl.snapshot`
and the live drains named only by :meth:`LiveImpl.tick`; 8d's port changes
those two (to ``_h.tickq_snapshot`` / ``_h.tickq_drain``) and nothing else.
"""
from __future__ import annotations

import ast
import inspect
import random
import textwrap
import types

from tests.helpers import tick_queue_oracle as oracle

SHIPS = ("S0", "S1", "S2")
GROUPS = ("G0", "G1", "G2")          # G2 is an ObjectGroupWithInfo
CREATORS = ("C0", "C1", "C2", "C3")  # C3 has no event (SetEvent never called)
EVENTS = ("E0", "E1", "E2")          # Ci's event is Ei
LEVELS = (0, 1, 2)                   # GREEN, YELLOW, RED

#: The labels a reaction can be armed on, per kind of delivery.
TARGETS = SHIPS + GROUPS + EVENTS


class QueueRaise(Exception):
    """A planted handler failure of the ordinary kind."""


class QueueAbort(BaseException):
    """A planted handler failure that is not an Exception (as
    KeyboardInterrupt / SystemExit are)."""


# -- the op stream -------------------------------------------------------------

def _gen_post(rng):
    kind = rng.choice(("alert", "group", "cond"))
    if kind == "alert":
        return ("post", "alert", rng.choice(SHIPS), rng.choice(LEVELS))
    if kind == "group":
        return ("post", "group", rng.choice(GROUPS))
    return ("post", "cond", rng.choice(CREATORS))


def _gen_actions(rng, serial):
    actions = []
    for _ in range(rng.randint(1, 3)):
        r = rng.random()
        if r < 0.7:
            actions.append(_gen_post(rng))
        elif r < 0.82:
            actions.append(("boundary",))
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
        if r < 0.42:
            ops.append(_gen_post(rng))
        elif r < 0.70:
            ops.append(("arm", rng.choice(TARGETS), _gen_actions(rng, serial)))
        elif r < 0.88:
            ops.append(("tick",))
        elif r < 0.95:
            ops.append(("boundary",))
        elif r < 0.975:
            ops.append(("swap_sdk",))
        else:
            ops.append(("swap_mission",))
    return ops


# -- the driver (shared by both implementations) -------------------------------

class World:
    """The trace and the armed reactions; both implementations call back
    into it at each delivery."""

    def __init__(self, impl):
        self.impl = impl
        self.trace = []
        self.reactions = {}

    def delivered(self, row, target):
        self.trace.append(row)
        pending = self.reactions.get(target)
        if not pending:
            return
        actions = pending.pop(0)
        self.trace.append(("react", target, actions))
        for act in actions:
            self.do_action(act)

    def do_action(self, act):
        if act[0] == "post":
            self.impl.post(*act[1:])
        elif act[0] == "boundary":
            self.impl.boundary()
        elif act[0] == "raise":
            cls = QueueRaise if act[1] == "exc" else QueueAbort
            raise cls("planted %d" % act[2])
        else:
            raise AssertionError(act)


def run(ops, impl):
    """Drive `ops` through `impl` (already set up) and return the trace."""
    world = World(impl)
    impl.world = world
    impl.clear_all()
    for op in ops:
        name = op[0]
        try:
            if name == "post":
                impl.post(*op[1:])
            elif name == "arm":
                world.reactions.setdefault(op[1], []).append(op[2])
            elif name == "tick":
                impl.tick()
            elif name == "boundary":
                impl.boundary()
            elif name == "swap_sdk":
                impl.swap_sdk()
            elif name == "swap_mission":
                impl.swap_mission()
            else:
                raise AssertionError(op)
        except (QueueRaise, QueueAbort) as e:
            world.trace.append(("raised", name, type(e).__name__, str(e)))
        world.trace.append(("queues",) + impl.snapshot())
    impl.clear_all()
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
            kind = ("alert" if row[1] in SHIPS
                    else "group" if row[1] in GROUPS else "cond")
            for act in row[2]:
                if act[0] == "post":
                    seen.add("%s handler posts %s" % (kind, act[1]))
                elif act[0] == "boundary":
                    seen.add("%s handler runs boundary" % kind)
                else:
                    kind_of_raise["planted %d" % act[2]] = kind
    for row in trace:
        if row[0] == "group_fail":
            seen.add("group handler's QueueRaise logged")
        elif row[0] == "cond_fail":
            seen.add("cond handler's QueueRaise logged")
        elif row[0] == "raised":
            seen.add("%s handler's %s propagated out of %s"
                     % (kind_of_raise[row[3]], row[2], row[1]))
    # Per op, against the queues as the op found them.
    before = ("queues", (), (), ())
    for op, q in zip(ops, [r for r in trace if r[0] == "queues"]):
        if op[:2] == ("post", "group") and op[2] in before[2]:
            seen.add("duplicate group mark")
        if (op[:2] == ("post", "cond") and op[2] != "C3"
                and "E" + op[2][1:] in before[3]):
            seen.add("duplicate condition post")
        if op[0].startswith("swap") and any(before[1:]):
            seen.add("%s with something queued" % op[0])
        if op[0] == "boundary" and before[1] and before[3]:
            seen.add("boundary with alerts and conditions queued")
        before = q
    return seen


# -- the oracle implementation -------------------------------------------------

class _Event:
    def __init__(self):
        self._type = None
        self._dest = None

    def SetEventType(self, t):
        self._type = t

    def GetEventType(self):
        return self._type

    def SetDestination(self, d):
        self._dest = d

    def GetDestination(self):
        return self._dest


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
    """The frozen bodies over plain doubles. `event_types`: the real
    ``ET_OBJECT_GROUP_CHANGED`` and the three condition events' types, so
    both sides trace the same numbers."""

    def __init__(self, et_group_changed, cond_types):
        self.world = None
        self.ships = {}
        for s in SHIPS:
            ship = _Ship(s)
            ship.impl = self
            self.ships[s] = ship
        self.groups = {g: (ObjectGroupWithInfo if g == "G2" else ObjectGroup)(g)
                       for g in GROUPS}
        self.events = {}
        for e, t in zip(EVENTS, cond_types):
            evt = _Event()
            evt.SetEventType(t)
            evt.label = e
            self.events[e] = evt
        self.creators = {}
        for c in CREATORS:
            cr = _Creator(c)
            cr._event = self.events.get("E" + c[1:])
            self.creators[c] = cr
        impl = self

        class _Manager:
            def AddEvent(self, evt):
                impl._add_event(evt)

            def _log_broadcast_failure(self, desc, evt):
                impl.world.trace.append(
                    ("group_fail", desc, evt.GetEventType(),
                     impl._label(evt.GetDestination())))

        app = types.SimpleNamespace(
            g_kEventManager=_Manager(), TGEvent_Create=_Event,
            ET_OBJECT_GROUP_CHANGED=et_group_changed)
        dev = types.SimpleNamespace(log_swallowed=self._log_swallowed)
        oracle.configure(app, dev)

    def _label(self, obj):
        return None if obj is None else obj.label

    def _log_swallowed(self, context, exc):
        self.world.trace.append(
            ("cond_fail", context, type(exc).__name__, str(exc)))

    def _add_event(self, evt):
        label = getattr(evt, "label", None)
        if label is not None:
            self.world.delivered(
                ("cond", label, evt.GetEventType(),
                 self._label(evt.GetDestination())), label)
            return
        dest = self._label(evt.GetDestination())
        self.world.delivered(("group", dest, evt.GetEventType(), dest), dest)

    def post(self, kind, label, level=None):
        if kind == "alert":
            oracle.post_alert(self.ships[label], level)
        elif kind == "group":
            oracle.mark_changed_tail(self.groups[label])
        else:
            oracle.condition_changed(self.creators[label])

    def tick(self):
        oracle.drain_tick()

    def boundary(self):
        oracle.boundary()

    def swap_sdk(self):
        oracle.clear_at_reset_sdk_globals()

    def swap_mission(self):
        oracle.clear_at_reset_mission_state()

    def snapshot(self):
        return (tuple((s.label, lv) for s, lv in oracle._pending_alert_levels),
                tuple(g.label for g in oracle.ObjectGroup._changed),
                tuple(e.label for e in oracle._pending_condition_events))

    def clear_all(self):
        oracle.reset()

    def close(self):
        pass


# -- the live implementation ---------------------------------------------------

#: The name every group post removes (never added to any group).
_ABSENT_NAME = "tick queue differential: never added"


class LiveImpl:
    """Today's engine: real ShipClass / ObjectGroup / ConditionEventCreator /
    TGEvent objects, the real drains and reset sites. AddEvent,
    ``_log_broadcast_failure`` and ``dev_mode.log_swallowed`` are wrapped
    (through `monkeypatch`) to trace; an ``ET_SET_ALERT_LEVEL`` post goes on
    to the real AddEvent, so it reaches ShipClass.ProcessEvent's queue."""

    def __init__(self, monkeypatch):
        import App
        from engine import dev_mode as _dev
        from engine.appc.ships import ShipClass
        self.world = None
        impl = self
        self._labels = {}

        class _QShip(ShipClass):
            def SetAlertLevel(self, level):
                lab = impl._labels[id(self)]
                impl.world.delivered(("alert", lab, level, lab), lab)

        self.ships = {}
        for s in SHIPS:
            ship = _QShip()
            self.ships[s] = ship
            self._labels[id(ship)] = s
        self.groups = {}
        for g in GROUPS:
            grp = App.ObjectGroupWithInfo() if g == "G2" else App.ObjectGroup()
            grp.SetEventFlag(App.ObjectGroup.GROUP_CHANGED)
            self.groups[g] = grp
            self._labels[id(grp)] = g
        self.cond_types = tuple(App.Mission_GetNextEventType() for _ in EVENTS)
        self.et_group_changed = App.ET_OBJECT_GROUP_CHANGED
        self._et_alert = App.ET_SET_ALERT_LEVEL
        self.events = {}
        for e, t in zip(EVENTS, self.cond_types):
            evt = App.TGEvent_Create()
            evt.SetEventType(t)
            self.events[e] = evt
            self._labels[id(evt)] = e
        self.creators = {}
        for c in CREATORS:
            cr = App.ConditionEventCreator()
            if c != "C3":
                cr.SetEvent(self.events["E" + c[1:]])
            self.creators[c] = cr
        self._cond = App.TGCondition()
        mgr = App.g_kEventManager
        self._real_add_event = mgr.AddEvent
        monkeypatch.setattr(mgr, "AddEvent", self._add_event)
        monkeypatch.setattr(mgr, "_log_broadcast_failure",
                            self._log_broadcast_failure)
        monkeypatch.setattr(_dev, "log_swallowed", self._log_swallowed)
        self._App = App

    def _label(self, obj):
        return None if obj is None else self._labels[id(obj)]

    def _log_broadcast_failure(self, desc, evt):
        self.world.trace.append(
            ("group_fail", desc, evt.GetEventType(),
             self._label(evt.GetDestination())))

    def _log_swallowed(self, context, exc):
        self.world.trace.append(
            ("cond_fail", context, type(exc).__name__, str(exc)))

    def _add_event(self, evt):
        et = evt.GetEventType()
        if et == self._et_alert:
            return self._real_add_event(evt)
        label = self._labels.get(id(evt))
        if label is not None and self.events.get(label) is evt:
            self.world.delivered(
                ("cond", label, et, self._label(evt.GetDestination())), label)
            return
        if et == self.et_group_changed:
            dest = self._label(evt.GetDestination())
            self.world.delivered(("group", dest, et, dest), dest)
            return
        # Anything else (an engine-internal post) goes on untouched.
        return self._real_add_event(evt)

    def post(self, kind, label, level=None):
        App = self._App
        if kind == "alert":
            evt = App.TGIntEvent_Create()
            evt.SetDestination(self.ships[label])
            evt.SetEventType(App.ET_SET_ALERT_LEVEL)
            evt.SetInt(level)
            App.g_kEventManager.AddEvent(evt)
        elif kind == "group":
            self.groups[label].RemoveName(_ABSENT_NAME)
        else:
            self.creators[label].ConditionChanged(self._cond)

    def tick(self):
        # engine/core/loop.py:69-80's three drains, in its order (the
        # differential's test file pins that order against loop.py).
        from engine.appc.ships import apply_pending_alert_levels
        apply_pending_alert_levels()
        from engine.appc.objects import ObjectGroup
        ObjectGroup.deliver_changes()
        from engine.appc.ai import deliver_condition_events
        deliver_condition_events()

    def boundary(self):
        from engine.appc import effect_queue
        effect_queue.boundary()

    def swap_sdk(self):
        from engine import host_loop
        host_loop.reset_sdk_globals()

    def swap_mission(self):
        from engine import host_loop
        host_loop.reset_mission_state(None)

    def snapshot(self):
        from engine.appc import ai, ships
        from engine.appc.objects import ObjectGroup
        return (tuple((self._label(s), lv)
                      for s, lv in ships._pending_alert_levels),
                tuple(self._label(g) for g in ObjectGroup._changed),
                tuple(self._label(e) for e in ai._pending_condition_events))

    def clear_all(self):
        from engine.appc import ai, ships
        from engine.appc.objects import ObjectGroup
        del ships._pending_alert_levels[:]
        ObjectGroup._changed = []
        del ai._pending_condition_events[:]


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
    from engine.appc import ai, effect_queue, ships
    from engine.appc.objects import ObjectGroup as LiveGroup
    o = oracle
    pairs = [
        ("apply_pending_alert_levels", o.apply_pending_alert_levels,
         ships.apply_pending_alert_levels),
        ("ObjectGroup.deliver_changes", o.ObjectGroup.deliver_changes,
         LiveGroup.deliver_changes),
        ("ConditionEventCreator.ConditionChanged",
         o.ConditionEventCreator.ConditionChanged,
         ai.ConditionEventCreator.ConditionChanged),
        ("deliver_condition_events", o.deliver_condition_events,
         ai.deliver_condition_events),
        ("effect_queue.boundary", o.boundary, effect_queue.boundary),
    ]
    out = [(n, _strip(_fn_node(a)), _strip(_fn_node(b))) for n, a, b in pairs]
    # The tail: the oracle's whole body vs the live method's last statement.
    out.append(("ObjectGroup._mark_changed(tail)",
                _strip(_fn_node(o.ObjectGroup._mark_changed_tail)),
                _strip(_fn_node(LiveGroup._mark_changed))[-1:]))
    return out


def compare_with_live():
    """(checked, mismatched names) over the oracle bodies not PORTED."""
    checked, mismatched = 0, []
    for name, mine, live in _live_pairs():
        if name in oracle.PORTED:
            continue
        checked += 1
        if mine != live:
            mismatched.append(name)
    return checked, mismatched
