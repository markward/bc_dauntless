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
* ``("act", "probe", alive, registered)`` from inside a handler: which of
  the run's timers are alive and which are in the id registry, mid-walk
  (T11);
* after every op ``("state", game ids, real ids, fields, clocks, alive,
  registered)``: each manager's timer ids in order, every live timer's
  ``(label, start, delay, duration, next_fire, done, event)``, both
  ``_time``s, and the registry membership, read once any traceback is gone.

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

``python -m tests.helpers.timer_diff --record PATH`` writes oracle traces as
vectors (unused until Task 8a.4).
"""
from __future__ import annotations

import argparse
import contextlib
import gc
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

#: Top-level ops: name -> weight.
OPS = {
    "loop_tick": 26, "tick_one": 6, "jump": 3, "pause": 2,
    "new": 16, "add": 5, "remove_int": 2, "remove_obj": 2,
    "delete_int": 2, "delete_float": 1, "delete_none": 0.5,
    "set_start": 3, "set_delay": 2, "set_duration": 2, "set_event": 1.5,
    "rearm": 3, "readd": 2, "deleter": 2, "collect": 2, "reset": 0.7,
    "time_write": 0.7, "drop": 3, "get_time": 0.5,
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
def _installed(game, real):
    """`game` / `real` as App's managers, automatic gc off, the run's gc
    scans limited to its own objects; everything put back after."""
    import App
    saved = (App.g_kTimerManager, App.g_kRealtimeTimerManager)
    gc_was = gc.isenabled()
    gc.collect()
    gc.disable()
    freeze = gc.get_freeze_count() == 0
    if freeze:
        gc.freeze()
    App.g_kTimerManager, App.g_kRealtimeTimerManager = game, real
    try:
        yield
    finally:
        App.g_kTimerManager, App.g_kRealtimeTimerManager = saved
        if freeze:
            gc.unfreeze()
        if gc_was:
            gc.enable()


class World:
    """One run: the managers, the run's objects by label, the trace."""

    def __init__(self, seed, impl):
        self.rng = random.Random(seed)
        self.create, manager_cls, self.reset_timers = _impl(impl)
        self.ems = {"G": _EventManager("G"), "R": _EventManager("R")}
        self.mgrs = {k: manager_cls(em) for k, em in self.ems.items()}
        for k in self.ems:
            self._patch(k, "a")
        self.trace = []
        self.tick_no = 0
        self.closed = False
        self.budget = _ACTION_BUDGET
        self.in_walk = 0
        self.timers = []            # [(label, weakref)] in creation order
        self.held = {}              # label -> timer (strong)
        self.label_of = {}          # obj id -> label
        self.oid_of = {}            # label -> obj id
        self.events = []            # strong: their ids stay unique
        self.ev_label = {}          # id(event) -> label
        self.dests = [_Dest("D%d" % i) for i in range(_N_DESTS)]
        self.deleters = {}          # label -> _Deleter, until dropped
        self.n_deleters = 0
        self.collecting = None      # the "del" rows of a collect in progress
        self.reach = {}

    # -- recording --------------------------------------------------------

    def _count(self, key):
        self.reach[key] = self.reach.get(key, 0) + 1

    def _label(self, obj):
        if obj is None:
            return None
        if isinstance(obj, _Dest):
            return obj.label
        return self.ev_label.get(id(obj), "?")

    def _alive(self):
        """The run's live timers, ``[(label, timer)]`` in creation order."""
        out = []
        for label, ref in self.timers:
            t = ref()
            if t is not None:
                out.append((label, t))
        return out

    def _membership(self):
        alive = [label for label, _t in self._alive()]
        reg = [label for label, _r in self.timers
               if _registered(self.oid_of[label])]
        return alive, reg

    def state(self):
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
            alive, reg))
        g, r = set(timer_ids(self.mgrs["G"])), set(timer_ids(self.mgrs["R"]))
        if g & r:
            self._count("timer_in_both_managers")

    def _patch(self, key, variant):
        em = self.ems[key]
        em.variant = variant
        em.AddEvent = lambda ev, key=key, variant=variant: _W.fire(
            key, variant, ev)

    def fire(self, key, variant, ev):
        import App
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
        if self.collecting is not None:
            self.collecting.append(row)
        else:
            self.trace.append(row)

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

    def _new_event(self):
        ev = _events().TGEvent_Create()
        ev.SetEventType(self.rng.choice(_EVENT_TYPES))
        d = self.rng.randrange(0, _N_DESTS + 1)
        ev.SetDestination(self.dests[d] if d < _N_DESTS else None)
        label = "E%d" % len(self.events)
        self.events.append(ev)
        self.ev_label[id(ev)] = label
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
            t.SetEvent(self._new_event())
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
            if r < 0.5:
                ev = self._new_event()
            elif r < 0.85 and self.events:
                ev = self.rng.choice(self.events)
            else:
                ev = None
            t.SetEvent(ev)
            v = self._label(ev)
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
        self.collecting = rows = []
        try:
            gc.collect()
        finally:
            self.collecting = None
        self.trace.extend(sorted(rows, key=repr))

    def p_reset(self, kind):
        if self.rng.random() < 0.3:
            keep, labels = None, None
        else:
            chosen = [d for d in self.dests if self.rng.random() < 0.5]
            keep = {id(d) for d in chosen}
            labels = [d.label for d in chosen]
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
        if not self.held:
            return
        label = self.rng.choice(sorted(self.held, key=lambda s: int(s[1:])))
        del self.held[label]
        self._rec(kind, "drop", label)

    def p_get_time(self, kind):
        import App
        self._rec(kind, "get_time", App.g_kUtopiaModule.GetGameTime())

    def p_probe(self, kind):
        self._rec(kind, "probe", *self._membership())

    def p_repatch(self, kind, key):
        variant = "b" if self.ems[key].variant == "a" else "a"
        self._rec(kind, "repatch", key, variant)
        self._patch(key, variant)

    # -- ticks --------------------------------------------------------------

    def _tick(self, keys, delta):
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
        self.in_walk += 1
        try:
            for k in keys:
                self.mgrs[k].tick(delta)
        except (HandlerError, HandlerAbort) as e:
            self._rec("raise", type(e).__name__)
        finally:
            self.in_walk -= 1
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
        self.deleters.clear()
        for k in self.mgrs:
            clear_timers(self.mgrs[k])
        gc.collect()


def _events():
    from engine.appc import events
    return events


def run(seed, impl, n_ops=DEFAULT_OPS, reach=None):
    """The trace of fuzz sequence `seed` under `impl` (``"live"`` or
    ``"oracle"``). `reach`, a dict, accumulates the run's coverage counts."""
    global _W
    w = World(seed, impl)
    with _installed(w.mgrs["G"], w.mgrs["R"]):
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


def record(path, seeds, n_ops=DEFAULT_OPS):
    """Write the oracle's traces for `seeds` to `path` as JSON vectors
    (Task 8a.4 records and guards them; unused until then)."""
    doc = {"n_ops": n_ops,
           "seeds": {str(s): run(s, "oracle", n_ops) for s in seeds}}
    with open(path, "w") as f:
        json.dump(doc, f, sort_keys=True, indent=0)
        f.write("\n")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--record", metavar="PATH", required=True)
    p.add_argument("--seeds", type=int, default=200)
    p.add_argument("--ops", type=int, default=DEFAULT_OPS)
    a = p.parse_args(argv)
    record(a.record, range(a.seeds), a.ops)
    return 0


if __name__ == "__main__":
    sys.exit(main())
