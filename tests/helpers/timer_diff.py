"""The timer differential harness (native App layer Stage 8, Task 8a.1).

``run(seed, impl)`` drives one seeded, re-entrant op sequence through the two
timer managers (game and real time) and returns its TRACE; ``impl`` is
``"live"`` (whatever engine/appc/timers.py and engine/host_loop.py's
``_reset_timers`` run: Python today, C++ from 8a.2 on) or ``"oracle"`` (the
frozen copies, tests/helpers/timer_oracle.py). Two traces are compared with
:func:`first_difference`. Spec docs/superpowers/specs/2026-11-18-native-app-
stage8-timers-timeslice-proximity-design.md §2.2 (the quirks T1-T12, kept
like for like) and §4.

A run installs two FRESH managers of the impl's class as
``App.g_kTimerManager`` / ``App.g_kRealtimeTimerManager`` (so
``_reset_timers`` and ``UtopiaModule.GetGameTime``, which look them up at
use, see them) and puts the originals back after. Each manager gets its own
stand-in event manager whose ``AddEvent`` is an INSTANCE attribute (T10: the
walk looks it up per fire, so a mid-walk swap must be seen); the walk calls
nothing else on it. That ``AddEvent`` is the timer's whole SDK-visible
effect, so it is the trace's delivery row and the place the handler actions
run.

The trace, as plain values (objects by label, never ``id()``):

* ``("op", name, args...)`` for what the fuzzer did between ticks, and
  ``("act", name, args...)`` for what a handler did mid-walk;
* ``("fire", tick, manager, variant, event, event type, destination,
  GetGameTime())`` for every ``AddEvent`` a walk makes, in order;
* ``("result", value)`` for ``AddTimer``'s return (the timer's label when it
  is the timer's id, else the raw value);
* ``("raise", exception type)`` when a tick op ended in a handler's raise;
* ``("del", deleter, timer)`` for each GC-driven ``__del__`` (SDK
  ConditionTimer's shape: ``DeleteTimer`` from ``__del__``); those of one
  ``gc.collect()`` are sorted, as the collector's finaliser order is the
  collector's, not the managers';
* ``("act", "probe", alive, registered, events alive, events registered,
  holders alive)`` from inside a handler: the same membership, mid-walk
  (T11);
* after every op ``("state", game ids, real ids, fields, clocks, alive,
  registered, events alive, events registered, holders alive)``: each
  manager's timer ids in order, every live timer's ``(label, start, delay,
  duration, next_fire, done, event)``, both ``_time``s, and which timers,
  events and holders are alive and in the id registry, read once any
  traceback is gone (and, under gc_auto, after a collect).

Determinism (so a difference is never harness noise): automatic gc is off
for a run (``gc.collect`` happens only where the sequence says), every choice
draws from the seed's one RNG in a fixed order, and choices pick from lists
in creation order. Timers are held by the run strongly (``held``, like an
SDK condition's ``pTimer``) or only weakly, so a timer the managers drop can
die, and when it dies is compared.

FIELD ACCESS: a timer's fields are read ONLY by :func:`timer_fields`, a
manager's id order ONLY by :func:`timer_ids` (cleared only by
:func:`clear_timers`), and its clock ONLY by :func:`clock` /
:func:`set_clock`: the later tasks that move them into C++
change those functions, nothing else.

LIFETIMES (review M2): events are labelled by their ``SetCString`` and held
by the run only sometimes, so most live only through their timer. Some form
cycles, timer -> event -> timer (``SetSource``) and timer -> event ->
holder -> timer (a destination holding its timer, a condition's shape), which
only the cyclic collector frees. The state row compares which timers, events
and holders are alive and in the id registry, so a timer record that keeps
its event where the collector cannot see it (or an extra strong reference
outside the cycle) shows as a timer or event that never dies.

MODES (``run(..., mode=)``), both sides always under the same one:

* ``"plain"``: automatic gc off; ``gc.collect`` only where the sequence
  says.
* ``"gc_auto"`` (review M1): automatic gc ON at threshold (1, 1, 1), so any
  GC-tracked allocation may collect, a walk's included. The ``armed_tick``
  op drops a ``_Deleter`` (SDK ConditionTimer's ``__del__`` ->
  ``DeleteTimer``) for a due timer as the last thing before the manager's
  ``tick``, so it is garbage when the walk starts: today's walk takes its
  snapshot with the collector paused, so the timer is in the snapshot and
  fires; a walk that let the collector run while it took the snapshot would
  skip it. So the trace does not depend on WHERE a correct walk lets the
  collector run, the run itself collects at fixed points (each delivery,
  after each handler action and op, after a walk), ``del`` rows are buffered
  and flushed sorted at those points, and nothing reads the tables between.
* ``"real_bus"`` (review L1): each manager's event manager is a real
  ``TGEventManager`` delivering through its class ``AddEvent`` (the native
  bus) to a broadcast func handler; ``repatch`` toggles an instance
  ``AddEvent`` over it and back. A handler's ``Exception`` is the bus's
  log-and-continue (stderr is captured); a ``BaseException`` still aborts
  the walk.

``python -m tests.helpers.timer_diff --record PATH`` writes the oracle's
traces as vectors (Task 8a.4: tests/fixtures/timer_vectors.json.gz, the live
engine's pin once the oracle retires at 8.end; :func:`record_vectors`).
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import gzip
import io
import json
import random
import sys
import weakref

from tests.helpers import timer_oracle as _oracle

TICK = 1.0 / 60.0
DEFAULT_OPS = 200

_EVENT_TYPES = (5001, 5002, 5003)
_N_DESTS = 4
_MAX_ALIVE = 48
_ACTION_BUDGET = 400

MODES = ("plain", "gc_auto", "real_bus")
#: The real bus's handler module (resolved by name at every dispatch).
_HANDLER_MODULE = "_fz_timer_h"

#: Top-level ops: name -> weight.
OPS = {
    "loop_tick": 26, "tick_one": 6, "jump": 3, "pause": 2,
    "new": 16, "add": 5, "remove_int": 2, "remove_obj": 2,
    "delete_int": 2, "delete_float": 1, "delete_none": 0.5,
    "set_start": 3, "set_delay": 2, "set_duration": 2, "set_event": 1.5,
    "rearm": 3, "readd": 2, "deleter": 2, "collect": 2, "reset": 0.7,
    "time_write": 0.7, "drop": 3, "get_time": 0.5, "armed_tick": 3,
}

#: Handler actions (mid-walk): name -> weight. ``self_*`` act on a timer
#: whose event is the one being delivered; ``later_*`` on a timer after it in
#: its manager's order.
ACTIONS = {
    "none": 30, "new": 6, "add": 3, "other_manager": 2,
    "remove_int": 1.5, "remove_obj": 1.5, "delete_int": 1.5,
    "delete_float": 0.7, "delete_none": 0.3,
    "set_start": 1.5, "set_delay": 1, "set_duration": 1, "set_event": 0.7,
    "self_remove": 2, "self_delete": 2, "self_readd": 2, "self_rearm": 2,
    "self_set_start": 1.5, "self_set_delay": 1.5, "self_set_duration": 1.5,
    "self_set_event": 0.7,
    "later_rearm": 2, "later_set_start": 2, "later_delete": 2,
    "raise": 1.2, "raise_base": 0.5, "collect": 1.5, "deleter": 1.5,
    "reset": 0.4, "time_write": 0.5, "repatch": 1, "probe": 2,
    "drop": 2, "get_time": 0.5,
}

#: The world a run is building; module global so deleters and event
#: managers never hold a reference to it.
_W = None


class HandlerError(Exception):
    """A handler's ordinary raise."""


class HandlerAbort(BaseException):
    """A handler's non-Exception raise."""


class _EventManager:
    """The walk's event manager: it only ever calls ``AddEvent``, which is
    set per instance (T10) by the world."""

    def __init__(self, label):
        self.label = label


class _Dest:
    """An event destination; ``_reset_timers(keep)`` keys on its ``id``."""
    __slots__ = ("label", "__weakref__")

    def __init__(self, label):
        self.label = label


class _Holder:
    """A destination that holds its timer (a condition / wrapper's shape):
    timer -> event -> holder -> timer is a cycle."""

    def __init__(self, label, timer):
        self.label = label
        self.timer = timer


class _Deleter:
    """SDK ConditionTimer's shape (Conditions/ConditionTimer.py): holds its
    TGTimer and deletes it from its manager in ``__del__``. It is in a
    reference cycle, so only ``gc.collect()`` frees it."""

    def __init__(self, label, manager, timer):
        self.label = label
        self.manager = manager
        self.timer = timer
        self.cycle = self

    def __del__(self):
        w = _W
        if w is not None and not w.closed:
            w.deleted(self.label, self.timer)
        self.manager.DeleteTimer(self.timer.GetObjID())


# -- the one place each piece of timer state is read --------------------------

def timer_fields(t):
    """``(start, delay, duration, next_fire, done, event)``."""
    return (t.GetTimerStart(), t.GetDelay(), t.GetDuration(), t._next_fire,
            t._done, t.GetEvent())


def timer_ids(mgr):
    """The manager's timer ids, in walk order."""
    return list(mgr._timers)


def clear_timers(mgr):
    """Drop every timer the manager holds (the run's teardown)."""
    mgr._timers.clear()


def clock(mgr):
    return mgr._time


def set_clock(mgr, value):
    mgr._time = value


def _impl(impl):
    """``(TGTimer_Create, TGTimerManager, _reset_timers)`` for `impl`."""
    if impl == "live":
        from engine.appc import timers
        from engine.host_loop import _reset_timers
        return timers.TGTimer_Create, timers.TGTimerManager, _reset_timers
    if impl == "oracle":
        return (_oracle.TGTimer_Create, _oracle.TGTimerManager,
                _oracle._reset_timers)
    raise ValueError(impl)


def _registered(obj_id, _ids=[]):
    if not _ids:
        from engine.core import ids
        _ids.append(ids)
    ids = _ids[0]
    return obj_id in ids._registry or obj_id in ids._weak_registry


@contextlib.contextmanager
def _installed(game, real, mode):
    """`game` / `real` as App's managers, automatic gc off (on at threshold
    1 under ``gc_auto``), the run's gc scans limited to its own objects,
    stderr captured under ``real_bus``; everything put back after."""
    import App
    saved = (App.g_kTimerManager, App.g_kRealtimeTimerManager)
    gc_was = gc.isenabled()
    threshold = gc.get_threshold()
    err = sys.stderr
    gc.collect()
    gc.disable()
    freeze = gc.get_freeze_count() == 0
    if freeze:
        gc.freeze()
    App.g_kTimerManager, App.g_kRealtimeTimerManager = game, real
    if mode == "real_bus":
        sys.stderr = io.StringIO()
    try:
        if mode == "gc_auto":
            gc.set_threshold(1, 1, 1)
            gc.enable()
        yield
    finally:
        gc.disable()
        gc.set_threshold(*threshold)
        sys.stderr = err
        App.g_kTimerManager, App.g_kRealtimeTimerManager = saved
        if freeze:
            gc.unfreeze()
        if gc_was:
            gc.enable()


class World:
    """One run: the managers, the run's objects by label, the trace."""

    def __init__(self, seed, impl, mode="plain"):
        assert mode in MODES, mode
        self.mode = mode
        self.auto = mode == "gc_auto"
        self.rng = random.Random(seed)
        self.create, manager_cls, self.reset_timers = _impl(impl)
        if mode == "real_bus":
            self.ems = {k: _events().TGEventManager() for k in ("G", "R")}
            for k, em in self.ems.items():
                for et in _EVENT_TYPES:
                    em.AddBroadcastPythonFuncHandler(
                        et, None, "%s.on_%s" % (_HANDLER_MODULE, k))
        else:
            self.ems = {"G": _EventManager("G"), "R": _EventManager("R")}
        self.mgrs = {k: manager_cls(em) for k, em in self.ems.items()}
        for k in self.ems:
            self._patch(k, "bus" if mode == "real_bus" else "a")
        self.trace = []
        self.tick_no = 0
        self.closed = False
        self.budget = _ACTION_BUDGET
        self.in_walk = 0
        self.timers = []            # [(label, weakref)] in creation order
        self.held = {}              # label -> timer (strong)
        self.label_of = {}          # obj id -> label
        self.oid_of = {}            # label -> obj id
        self.events = []            # [(label, weakref, obj id)]
        self.held_events = {}       # label -> event (strong), some only
        self.holders = []           # [(label, weakref)]
        self.cyclic = set()         # timer labels a cycle was built through
        self.prev_alive = set()
        self.prev_events = set()
        self.dests = [_Dest("D%d" % i) for i in range(_N_DESTS)]
        self.deleters = {}          # label -> _Deleter, until dropped
        self.n_deleters = 0
        self.armed = None           # the armed_tick deleter's label
        self.pending_del = []       # "del" rows not yet flushed
        self.reach = {}

    # -- recording --------------------------------------------------------

    def _count(self, key):
        self.reach[key] = self.reach.get(key, 0) + 1

    def _label(self, obj):
        if obj is None:
            return None
        if isinstance(obj, (_Dest, _Holder)):
            return obj.label
        return obj.GetCString()

    def _alive(self):
        """The run's live timers, ``[(label, timer)]`` in creation order."""
        out = []
        for label, ref in self.timers:
            t = ref()
            if t is not None:
                out.append((label, t))
        return out

    def _alive_events(self):
        out = []
        for label, ref, _oid in self.events:
            ev = ref()
            if ev is not None:
                out.append((label, ev))
        return out

    def _membership(self):
        alive = [label for label, _t in self._alive()]
        reg = [label for label, _r in self.timers
               if _registered(self.oid_of[label])]
        return alive, reg

    def _event_membership(self):
        alive = [label for label, ref, _oid in self.events
                 if ref() is not None]
        reg = [label for label, _ref, oid in self.events if _registered(oid)]
        holders = [label for label, ref in self.holders if ref() is not None]
        return alive, reg, holders

    def settle(self):
        """Under gc_auto, collect now and flush the buffered ``del`` rows
        (sorted): a fixed point the run's trace does not depend on how many
        allocations an implementation made before it."""
        if self.auto:
            gc.collect()
        self.flush()

    def flush(self):
        rows, self.pending_del = self.pending_del, []
        self.trace.extend(sorted(rows, key=repr))

    def state(self):
        self.settle()
        fields = []
        for label, t in self._alive():
            f = timer_fields(t)
            fields.append((label,) + f[:5] + (self._label(f[5]),))
        alive, reg = self._membership()
        self.trace.append((
            "state",
            [self.label_of.get(i, i) for i in timer_ids(self.mgrs["G"])],
            [self.label_of.get(i, i) for i in timer_ids(self.mgrs["R"])],
            fields,
            (clock(self.mgrs["G"]), clock(self.mgrs["R"])),
            alive, reg) + self._event_membership())
        g, r = set(timer_ids(self.mgrs["G"])), set(timer_ids(self.mgrs["R"]))
        if g & r:
            self._count("timer_in_both_managers")
        now = set(alive)
        for label in self.prev_alive - now:
            if label in self.cyclic:
                self._count("cyclic_timer_died")
        self.prev_alive = now
        events = set(self._event_membership()[0])
        if self.prev_events - events:
            self._count("event_died")
        self.prev_events = events

    def _patch(self, key, variant):
        em = self.ems[key]
        em.__dict__["variant"] = variant
        if variant == "bus":
            em.__dict__.pop("AddEvent", None)   # the class's (native) AddEvent
            return
        em.AddEvent = lambda ev, key=key, variant=variant: _W.fire(
            key, variant, ev)

    def fire(self, key, variant, ev):
        import App
        self.settle()
        self.trace.append((
            "fire", self.tick_no, key, variant, self._label(ev),
            ev.GetEventType(), self._label(ev.GetDestination()),
            App.g_kUtopiaModule.GetGameTime()))
        owners = [(l, t) for l, t in self._alive() if t.GetEvent() is ev]
        table = set(timer_ids(self.mgrs[key]))
        if owners and all(self.oid_of[l] not in table for l, _t in owners):
            self._count("fired_after_leaving_the_table")
        self._handler(key, ev, owners)

    def deleted(self, label, timer):
        row = ("del", label, self.label_of.get(timer.GetObjID()))
        if self.in_walk:
            self._count("gc_delete_mid_walk")
            if label == self.armed:
                self._count("armed_delete_mid_walk")
        self.pending_del.append(row)

    # -- choices ----------------------------------------------------------

    def _pick_mgr(self):
        return self.rng.choice(("G", "G", "R"))

    def _pick_timer(self):
        alive = self._alive()
        if not alive:
            return None, None
        return self.rng.choice(alive)

    def _boundary(self, now, k):
        s = now
        for _ in range(k):
            s += TICK
        return s

    def _draw_start(self, key):
        now = clock(self.mgrs[key])
        r = self.rng.random()
        if r < 0.35:
            return self._boundary(now, self.rng.randrange(0, 7))
        if r < 0.5:
            return now - self.rng.random()
        if r < 0.8:
            return now + self.rng.random() * 0.5
        if r < 0.9:
            return 0.0
        return now + self.rng.uniform(1.0, 5.0)

    def _draw_delay(self):
        r = self.rng.random()
        if r < 0.25:
            return 0.0
        if r < 0.35:
            return -1.0
        if r < 0.55:
            return TICK
        if r < 0.65:
            return 2 * TICK
        if r < 0.8:
            return self.rng.uniform(0.001, 0.03)   # several periods a tick
        return self.rng.uniform(0.05, 0.5)

    def _draw_duration(self, key, start):
        now = clock(self.mgrs[key])
        r = self.rng.random()
        if r < 0.45:
            return -1.0
        if r < 0.5:
            return 0.0
        if r < 0.7:
            return now + self.rng.uniform(0.0, 0.5)   # absolute
        if r < 0.85:
            return self.rng.uniform(0.0, 0.4)         # small: < start often
        return start + self.rng.uniform(0.0, 0.3)

    def _new_event(self, t=None, t_label=None):
        """A new event, labelled by its CString. For timer `t` it may close
        a cycle: its source is `t`, or its destination a holder of `t`."""
        ev = _events().TGEvent_Create()
        label = "E%d" % len(self.events)
        ev.SetCString(label)
        ev.SetEventType(self.rng.choice(_EVENT_TYPES))
        d = self.rng.randrange(0, _N_DESTS + 1)
        if t is not None and self.rng.random() < 0.15:
            h = _Holder("H%d" % len(self.holders), t)
            self.holders.append((h.label, weakref.ref(h)))
            ev.SetDestination(h)
            self.cyclic.add(t_label)
        else:
            ev.SetDestination(self.dests[d] if d < _N_DESTS else None)
        if t is not None and self.rng.random() < 0.3:
            ev.SetSource(t)
            self.cyclic.add(t_label)
        self.events.append((label, weakref.ref(ev), ev.GetObjID()))
        if self.rng.random() < 0.2:
            self.held_events[label] = ev
        return ev

    # -- primitives (shared by ops and actions) ----------------------------

    def _rec(self, kind, *row):
        self.trace.append((kind,) + row)

    def p_new(self, kind):
        if len(self._alive()) >= _MAX_ALIVE:
            return self.p_drop(kind)
        key = self._pick_mgr()
        t = self.create()
        label = "T%d" % len(self.timers)
        oid = t.GetObjID()
        self.timers.append((label, weakref.ref(t)))
        self.label_of[oid] = label
        self.oid_of[label] = oid
        start = self._draw_start(key)
        delay = self._draw_delay()
        duration = self._draw_duration(key, start)
        t.SetTimerStart(start)
        t.SetDelay(delay)
        t.SetDuration(duration)
        if self.rng.random() < 0.95:
            t.SetEvent(self._new_event(t, label))
        hold = self.rng.random() < 0.5
        if hold:
            self.held[label] = t
        add = self.rng.random() < 0.95
        self._rec(kind, "new", label, key, start, delay, duration,
                  self._label(t.GetEvent()), hold, add)
        if add:
            self._add(t, key)

    def _add(self, t, key):
        if timer_fields(t)[4]:
            self._count("add_of_a_done_timer")
        ret = self.mgrs[key].AddTimer(t)
        self._rec("result", self.label_of.get(ret, ret)
                  if isinstance(ret, int) else ret)

    def p_add(self, kind, label=None, t=None, key=None):
        if t is None:
            label, t = self._pick_timer()
            if t is None:
                return
        key = key or self._pick_mgr()
        self._rec(kind, "add", label, key)
        self._add(t, key)

    def p_remove(self, kind, by, label=None, t=None):
        if t is None:
            label, t = self._pick_timer()
            if t is None:
                return
        key = self._pick_mgr()
        self._rec(kind, "remove_" + by, label, key)
        self.mgrs[key].RemoveTimer(t.GetObjID() if by == "int" else t)

    def p_delete(self, kind, how, label=None, t=None):
        if t is None and how != "none":
            label, t = self._pick_timer()
            if t is None:
                return
        key = self._pick_mgr()
        self._rec(kind, "delete_" + how, label, key)
        arg = (None if how == "none" else
               float(t.GetObjID()) if how == "float" else t.GetObjID())
        self.mgrs[key].DeleteTimer(arg)

    def p_set(self, kind, field, label=None, t=None, key=None):
        if t is None:
            label, t = self._pick_timer()
            if t is None:
                return
        key = key or self._pick_mgr()
        if field == "start":
            v = self._draw_start(key)
            t.SetTimerStart(v)
        elif field == "delay":
            v = self._draw_delay()
            t.SetDelay(v)
        elif field == "duration":
            v = self._draw_duration(key, t.GetTimerStart())
            t.SetDuration(v)
        else:
            r = self.rng.random()
            events = self._alive_events()
            if r < 0.5:
                ev = self._new_event(t, label)
            elif r < 0.85 and events:
                ev = self.rng.choice(events)[1]
            else:
                ev = None
            del events
            t.SetEvent(ev)
            v = self._label(ev)
            ev = None
        self._rec(kind, "set_" + field, label, v)

    def p_rearm(self, kind, label=None, t=None, key=None):
        """ConditionTimer.Activate's shape (SDK ConditionTimer.py:62-76):
        RemoveTimer(id), SetTimerStart, AddTimer, on the same object."""
        if t is None:
            label, t = self._pick_timer()
            if t is None:
                return
        key = key or self._pick_mgr()
        start = self._draw_start(key)
        self._rec(kind, "rearm", label, key, start)
        self.mgrs[key].RemoveTimer(t.GetObjID())
        t.SetTimerStart(start)
        self._add(t, key)

    def p_readd(self, kind, label=None, t=None, key=None):
        if t is None:
            label, t = self._pick_timer()
            if t is None:
                return
        key = key or self._pick_mgr()
        self._rec(kind, "readd", label, key)
        self.mgrs[key].RemoveTimer(t)
        self._add(t, key)

    def p_deleter(self, kind):
        label, t = self._pick_timer()
        if t is None:
            return
        key = self._pick_mgr()
        name = "C%d" % self.n_deleters
        self.n_deleters += 1
        self.deleters[name] = _Deleter(name, self.mgrs[key], t)
        drop = self.rng.random() < 0.7
        if drop:
            del self.deleters[name]
            self.held.pop(label, None)
        self._rec(kind, "deleter", name, label, key, drop)

    def p_collect(self, kind):
        if self.deleters and self.rng.random() < 0.5:
            name = self.rng.choice(sorted(self.deleters))
            del self.deleters[name]
            self._rec(kind, "collect", name)
        else:
            self._rec(kind, "collect", None)
        gc.collect()
        self.flush()

    def p_reset(self, kind):
        if self.rng.random() < 0.3:
            keep, labels = None, None
        else:
            pool = list(self.dests) + [h for _l, r in self.holders
                                       if (h := r()) is not None]
            chosen = [d for d in pool if self.rng.random() < 0.5]
            keep = {id(d) for d in chosen}
            labels = [d.label for d in chosen]
            del pool, chosen
        self._rec(kind, "reset", labels)
        before = len(timer_ids(self.mgrs["G"])) + len(timer_ids(
            self.mgrs["R"]))
        self.reset_timers(keep)
        after = len(timer_ids(self.mgrs["G"])) + len(timer_ids(
            self.mgrs["R"]))
        if keep is not None and 0 < after < before:
            self._count("reset_kept_some")

    def p_time_write(self, kind):
        key = self._pick_mgr()
        now = clock(self.mgrs[key])
        r = self.rng.random()
        v = (0.0 if r < 0.3 else now - self.rng.random() if r < 0.6
             else self._boundary(now, self.rng.randrange(1, 4)))
        self._rec(kind, "time_write", key, v)
        set_clock(self.mgrs[key], v)

    def p_drop(self, kind):
        pool = self.held if (self.rng.random() < 0.7 or not self.held_events
                             ) else self.held_events
        if not pool:
            return
        label = self.rng.choice(sorted(pool, key=lambda s: int(s[1:])))
        del pool[label]
        self._rec(kind, "drop", label)

    def p_get_time(self, kind):
        import App
        self._rec(kind, "get_time", App.g_kUtopiaModule.GetGameTime())

    def p_probe(self, kind):
        self._rec(kind, "probe", *(self._membership()
                                   + self._event_membership()))

    def p_repatch(self, kind, key):
        cur = self.ems[key].__dict__["variant"]
        if self.mode == "real_bus":
            variant = "a" if cur == "bus" else "bus"
        else:
            variant = "b" if cur == "a" else "a"
        self._rec(kind, "repatch", key, variant)
        self._patch(key, variant)

    # -- ticks --------------------------------------------------------------

    def p_armed_tick(self, kind):
        """A ``_Deleter`` for a due timer of one manager, dropped as the
        last thing before that manager's walk (see MODES, gc_auto)."""
        key = self._pick_mgr()
        mgr = self.mgrs[key]
        table = set(timer_ids(mgr))
        horizon = clock(mgr) + TICK
        cands = [(l, t) for l, t in self._alive() if self.oid_of[l] in table]
        due = [(l, t) for l, t in cands
               if not timer_fields(t)[4] and timer_fields(t)[3] <= horizon]
        pick = due or cands
        if not pick:
            self._rec(kind, "armed_tick", key, None)
            return self._tick((key,), TICK)
        label, t = self.rng.choice(pick)
        del cands, due, pick
        name = "C%d" % self.n_deleters
        self.n_deleters += 1
        self.deleters[name] = _Deleter(name, mgr, t)
        self.held.pop(label, None)
        t = None
        self._rec(kind, "armed_tick", key, label, name)
        self.armed = name
        self._tick((key,), TICK, arm=name)

    def _tick(self, keys, delta, arm=None):
        self.tick_no += 1
        # Labels and numbers only: a strong reference here would keep a
        # timer the walk drops alive past the walk (T11 is compared).
        alive = dict(self._alive())
        before = {}
        for k in keys:
            for i in timer_ids(self.mgrs[k]):
                label = self.label_of.get(i)
                t = alive.get(label)
                if t is not None and t.GetDelay() > 0:
                    before[label] = timer_fields(t)[3]
        t = None
        del alive
        raised = None
        self.in_walk += 1
        try:
            if arm is not None:
                del self.deleters[arm]     # garbage from here: no allocation
            for k in keys:                 # before the walk's snapshot
                self.mgrs[k].tick(delta)
        except (HandlerError, HandlerAbort) as e:
            raised = type(e).__name__
        finally:
            self.in_walk -= 1
        self.armed = None
        self.settle()
        if raised is not None:
            self._rec("raise", raised)
        for label, t in self._alive():
            nf = before.get(label)
            if nf is not None and (
                    timer_fields(t)[3] - nf >= 2 * t.GetDelay() > 0):
                self._count("several_periods_one_tick")

    # -- the handler ----------------------------------------------------------

    def _handler(self, key, ev, owners):
        if self.budget <= 0:
            return
        n = self.rng.choices((0, 1, 2), (5, 3, 1))[0]
        names = list(ACTIONS)
        weights = list(ACTIONS.values())
        for _ in range(n):
            self.budget -= 1
            act = self.rng.choices(names, weights)[0]
            self._count("act:" + act)
            self._act(act, key, ev, owners)
            self.settle()

    def _act(self, act, key, ev, owners):
        own_label, own = (self.rng.choice(owners) if owners
                          else (None, None))
        if act == "none":
            return
        if act.startswith("self_") and own is None:
            self._rec("act", act, None)
            return
        if act == "raise":
            self._rec("act", "raise")
            raise HandlerError(act)
        if act == "raise_base":
            self._rec("act", "raise_base")
            raise HandlerAbort(act)
        if act in ("new", "add", "deleter", "collect", "reset", "time_write",
                   "drop", "get_time", "probe"):
            return getattr(self, "p_" + act)("act")
        if act in ("remove_int", "remove_obj"):
            return self.p_remove("act", act[7:])
        if act.startswith("delete_"):
            return self.p_delete("act", act[7:])
        if act.startswith("set_"):
            return self.p_set("act", act[4:])
        if act == "other_manager":
            if own is None:
                return
            return self.p_add("act", own_label, own,
                              "R" if key == "G" else "G")
        if act == "self_remove":
            return self.p_remove("act", self.rng.choice(("int", "obj")),
                                 own_label, own)
        if act == "self_delete":
            return self.p_delete("act", self.rng.choice(("int", "float")),
                                 own_label, own)
        if act == "self_readd":
            self._count("re_add_mid_walk")
            return self.p_readd("act", own_label, own, key)
        if act == "self_rearm":
            self._count("re_arm_mid_walk")
            return self.p_rearm("act", own_label, own, key)
        if act.startswith("self_set_"):
            return self.p_set("act", act[9:], own_label, own, key)
        if act == "repatch":
            return self.p_repatch("act", key)
        if act.startswith("later_"):
            order = timer_ids(self.mgrs[key])
            pos = (order.index(self.oid_of[own_label])
                   if own is not None and self.oid_of[own_label] in order
                   else -1)
            later = set(order[pos + 1:])
            cands = [(l, t) for l, t in self._alive()
                     if self.oid_of[l] in later]
            if not cands:
                self._rec("act", act, None)
                return
            label, t = self.rng.choice(cands)
            self._count("act_on_a_later_timer")
            if act == "later_rearm":
                return self.p_rearm("act", label, t, key)
            if act == "later_set_start":
                return self.p_set("act", "start", label, t, key)
            return self.p_delete("act", "int", label, t)
        raise AssertionError(act)

    # -- the op loop --------------------------------------------------------

    def op(self, name):
        if name == "loop_tick":
            self._rec("op", "loop_tick")
            self._tick(("G", "R"), TICK)        # GameLoop.tick: game, real
        elif name == "tick_one":
            key = self._pick_mgr()
            self._rec("op", "tick_one", key)
            self._tick((key,), TICK)
        elif name == "jump":
            key = self._pick_mgr()
            delta = (self.rng.randrange(3, 30) * TICK
                     if self.rng.random() < 0.5
                     else self.rng.uniform(0.1, 1.0))
            self._rec("op", "jump", key, delta)
            self._tick((key,), delta)
        elif name == "armed_tick":
            self.p_armed_tick("op")
        elif name == "pause":
            self._rec("op", "pause")            # a paused frame: no tick
        elif name in ("remove_int", "remove_obj"):
            self.p_remove("op", name[7:])
        elif name.startswith("delete_"):
            self.p_delete("op", name[7:])
        elif name.startswith("set_"):
            self.p_set("op", name[4:])
        else:
            getattr(self, "p_" + name)("op")
        self._count("op:" + name)
        self.state()

    def fuzz(self, n_ops):
        names = list(OPS)
        weights = list(OPS.values())
        for _ in range(n_ops):
            self.op(self.rng.choices(names, weights)[0])

    def close(self):
        """Drop every reference the run holds, then collect: a deleter
        collected now records nothing."""
        self.closed = True
        self.held.clear()
        self.held_events.clear()
        self.deleters.clear()
        for k in self.mgrs:
            clear_timers(self.mgrs[k])
        if self.mode == "real_bus":
            from engine.core import ids
            for em in self.ems.values():
                ids.unregister(em.GetObjID())
        gc.collect()


def _events():
    from engine.appc import events
    return events


def _on(key):
    def handler(_obj, ev):
        w = _W
        if w is not None and not w.closed:
            w.fire(key, w.ems[key].__dict__["variant"], ev)
    handler.__name__ = "on_" + key
    return handler


@contextlib.contextmanager
def _handler_module():
    import types
    mod = types.ModuleType(_HANDLER_MODULE)
    mod.on_G, mod.on_R = _on("G"), _on("R")
    old = sys.modules.get(_HANDLER_MODULE)
    sys.modules[_HANDLER_MODULE] = mod
    try:
        yield
    finally:
        if old is None:
            sys.modules.pop(_HANDLER_MODULE, None)
        else:
            sys.modules[_HANDLER_MODULE] = old


def run(seed, impl, n_ops=DEFAULT_OPS, reach=None, mode="plain"):
    """The trace of fuzz sequence `seed` under `impl` (``"live"`` or
    ``"oracle"``) in `mode` (:data:`MODES`). `reach`, a dict, accumulates
    the run's coverage counts."""
    global _W
    with _handler_module():
        w = World(seed, impl, mode)
        with _installed(w.mgrs["G"], w.mgrs["R"], mode):
            _W = w
            try:
                w.fuzz(n_ops)
            finally:
                w.close()
                _W = None
    if reach is not None:
        for k, v in w.reach.items():
            reach[k] = reach.get(k, 0) + v
    return w.trace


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


# -- recorded vectors (spec §4: oracle -> vectors; the oracle retires at 8.end)

VECTORS_FORMAT = 1
#: Ops per recorded vector: shorter than the fuzz's (a state row lists every
#: live timer, so a trace grows faster than its op count), long enough for
#: the situations test_timer_differential.py's _REACH_FLOORS and
#: _GC_AUTO_FLOORS name to happen.
VECTOR_N_OPS = 80
#: Seeds a mode's coverage is measured over (the first `n`).
VECTOR_SEED_LIMIT = 60
#: Seeds recorded after a mode's coverage is complete (the first seeds after
#: its last pick), so a stream with nothing new still has company.
VECTOR_TAIL = 2


def _listify(x):
    """A trace's JSON shape (tuples become lists)."""
    if isinstance(x, (tuple, list)):
        return [_listify(i) for i in x]
    return x


def vector_seeds(mode, n_ops=VECTOR_N_OPS, limit=VECTOR_SEED_LIMIT,
                 tail=VECTOR_TAIL):
    """The seeds to record for `mode`: each, in order, whose oracle run
    reaches a situation (a ``reach`` key: every op, every handler action,
    every rule the fuzz counts) no earlier pick did, until every key the
    first `limit` seeds reach is covered; then `tail` more. Deterministic."""
    reaches = []
    for seed in range(limit):
        reach = {}
        run(seed, "oracle", n_ops, reach=reach, mode=mode)
        reaches.append(set(reach))
    want = set().union(*reaches)
    picked, seen = [], set()
    for seed, got in enumerate(reaches):
        if seen >= want:
            break
        if got - seen:
            picked.append(seed)
            seen |= got
    last = picked[-1] if picked else -1
    picked.extend(range(last + 1, last + 1 + tail))
    return picked


def record_vectors(n_ops=VECTOR_N_OPS):
    """The vectors, recorded from the ORACLE side: [{mode, seed, trace}],
    each mode's seeds by :func:`vector_seeds`."""
    out = []
    for mode in MODES:
        for seed in vector_seeds(mode, n_ops):
            out.append({"mode": mode, "seed": seed,
                        "trace": _listify(run(seed, "oracle", n_ops,
                                              mode=mode))})
    return {"format": VECTORS_FORMAT, "n_ops": n_ops, "vectors": out}


def dump_vectors(doc):
    """The file's bytes: compact JSON, keys sorted, gzipped with mtime 0 and
    no file name (controller ruling, 8a.4 review), so a recording is
    byte-for-byte repeatable."""
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"),
                      allow_nan=False) + "\n"
    assert json.loads(text) == doc, "a trace value does not survive JSON"
    return gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0)


def load_vectors(path):
    """The vectors :func:`record` wrote to `path`."""
    with open(path, "rb") as f:
        return json.loads(gzip.decompress(f.read()).decode("utf-8"))


def replay_vector(vec, n_ops, impl="live"):
    """Run a recorded vector's seed through `impl` (the live engine, once
    the oracle is gone); (expected, actual) traces in their JSON shape."""
    actual = run(vec["seed"], impl, n_ops, mode=vec["mode"])
    return vec["trace"], _listify(actual)


def record(path, n_ops=VECTOR_N_OPS):
    """Write :func:`record_vectors` to `path` (tests/fixtures/
    timer_vectors.json.gz; test_timer_differential.py guards it)."""
    with open(path, "wb") as f:
        f.write(dump_vectors(record_vectors(n_ops)))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--record", metavar="PATH", required=True)
    p.add_argument("--ops", type=int, default=VECTOR_N_OPS)
    a = p.parse_args(argv)
    record(a.record, a.ops)
    return 0


if __name__ == "__main__":
    sys.exit(main())
