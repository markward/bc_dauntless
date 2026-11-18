"""The TimeSlice differential harness (native App layer Stage 8, Task 8b.1).

``run(seed, impl)`` drives one seeded, re-entrant op sequence through a
TimeSlice implementation and returns its TRACE; ``run_case(name, impl)`` does
the same for a named, deterministic case (:data:`CASES`). ``impl`` names an
entry of :data:`IMPLS`, a function returning the module whose
``TimeSliceProcess`` / ``PythonMethodProcess`` / ``TimeSliceProcessManager`` /
``g_kAIManager`` the run uses: ``"live"`` is engine/appc/time_slice.py (the C
record and table from Task 8b.3 on), ``"oracle"`` the frozen copy
(tests/helpers/time_slice_oracle.py). Two traces are compared with
:func:`first_difference`. Spec: docs/superpowers/specs/2026-11-18-native-app-
stage8-timers-timeslice-proximity-design.md sections 2.3 and 4.

The trace, as plain values, never the objects themselves:

* ``("op", action...)`` for each top-level op, ``("act", action, target)``
  for each action an ``Update`` (or an owner method) takes, with the target
  label resolved (None when it is dead);
* ``("tick", n, game, real, order)`` then, per manager ticked,
  ``("ticked", n, manager, "ok" | "raise:<type>")``;
* ``("call", n, manager, process, dTimeAvailable)`` for every overriding
  ``Update`` the manager calls (an ``Actor``, or a ``SpyPMP`` before its
  base ``Update``); ``("own", n, manager, owner, method, dTimeAvailable)``
  for every owner method a ``PythonMethodProcess`` calls;
* ``("count", manager, n)`` for each ``count()``;
* after every top-level op, ``("state", managers, processes, forgotten,
  owners)``: each manager's ``_live()`` labels in order; each live process's
  ``(label, GetPriority(), GetDelay(), GetDelayUsesGameTime(), _next_fire,
  mark)``; ``mark`` is the dedupe mark as ``(manager, epoch since the run
  began)`` or None (:func:`_World.mark_of`, the only reader of it);
  ``forgotten`` the labels of processes the gc mode has forgotten that are
  still alive (always ``()`` with gc off); ``owners`` the labels of the
  owners still alive, dropped ones included (LIFETIME: a process or owner
  that a manager keeps alive, or frees early, shows here);
* after each ``state`` row, ``("refs", processes, owners)``: for each
  process and owner the run still holds, its ``sys.getrefcount`` minus a
  per-run baseline (:meth:`_World.refs`), so a strong reference too many or
  too few (a missing INCREF, an extra DECREF, a leak of +1 in a C table) is
  a difference at the op that made it, not a crash later. Run the
  differential once under ``PYTHONMALLOC=debug`` after a port: an over-
  DECREF that frees an object the run still holds is a use-after-free,
  which only the debug allocator makes deterministic;
* at the end of a run, ``("end", processes, owners, managers, alive
  managers)``: after the run drops everything it holds and collects, the
  process and owner labels still alive and each manager's ``_live()``
  labels; then, after the run drops managers ``A`` and ``B`` and collects
  again, those still alive. Today all are empty: the managers hold
  processes weakly, and nothing holds a manager but the run.

Objects are named by creation order (``P0`` processes, ``O0`` owners;
managers ``D`` = the impl's ``g_kAIManager``, ``A`` and ``B`` made by the
run), never ``id()``. Owners print as their label, so the one SDK path that
stringifies an instance (``SetFunction(instance, "")``) is deterministic.

Determinism (our design, so a difference is never harness noise): by
default automatic gc is off for a run, ``gc.collect`` happens only where
the sequence says (the ``gc`` action), and every choice, inside ``Update``
or not, draws from the seed's one RNG in call order. The heap that existed
before a run is frozen for its length (``gc.freeze``; unfrozen after unless
something had frozen objects already), so a collection sees only the run's
objects. ``tick`` is called with keywords, as engine/core/loop.py calls it.

THE GC MODE (``gc_mode=True``; the 8a review's lesson M1/M2): automatic gc
is ON at threshold ``GC_THRESHOLD`` for the run, so cyclic garbage (a
``cyclic`` process that references itself, a not-weakly-referenceable
owner and the process it holds) dies wherever a collection happens to run:
inside an ``Update``, between two managers' ticks, or inside today's
``_live()`` compaction, which allocates. Where that is depends on how the
implementation allocates, so a port (whose C compaction allocates nothing,
spec 3.2 "Platform") moves it. The mode is therefore built so the trace
does NOT depend on it, and compares like for like the part that must not
move: liveness after a collection.

* Anything the run drops (a process, one it never held, or an owner and
  the processes only it held) is FORGOTTEN at the drop: no later action
  finds it, no target pick sees it, and its ``Update`` (an ``Actor``'s or
  a ``SpyPMP``'s) and its owner's methods run silently (no row, no action,
  no RNG draw). So whether a collection freed it before a later tick, or
  a later manager's tick in the same op still called it, leaves the trace
  unchanged. ``test_gc_mode_trace_does_not_depend_on_when_collections_run``
  proves it: the same seed, automatic gc off and at three thresholds,
  gives one trace.
* ``state`` and ``count`` collect first, so ``_live()`` and ``count()`` are
  read with every piece of garbage gone, and ``forgotten`` lists the
  forgotten processes still alive after that collection (a leak).
* The ``missing`` method is not drawn: a forgotten process calling a
  missing method would raise only while not yet collected.

The fuzz's gc-off mode keeps every drop visible (a dropped process still
runs mid-tick, a cycle runs until the ``gc`` action); the gc mode keeps the
manager honest while collections run at points no script chose.

Beyond the rules, for the C ``Update`` of 8b.3 (review F3): an owner
method REBOUND on the instance after ``SetFunction`` (``rebind``), a
process whose ``Update`` is replaced on the instance after it was Added
(``override_update``), a non-str method name (``SetFunction`` str()s it),
and owner methods that raise.

What it covers (the rules of spec section 2.3, S1-S13): construction with
the default or an explicit manager (S1); dropping the last strong ref,
between ticks and inside ``Update``, and a ``PythonMethodProcess`` whose
owner dies or cannot be weakly referenced (S2); overriding and base
``Update``s with the delay read at the call (S3); priorities, ties among
them, floats and bools through ``int()`` (S4, S8); exact-boundary ticks at
next + 0 / 5e-7 / 1e-6 / 2e-6 (S5); first sight (S6); separate game and real
clocks and ``SetDelayUsesGameTime`` inside ``Update`` (S7); ``SetDelay``
inside ``Update``, late runs and ``delay <= 0`` one-shots (S9); ``Remove``,
drop and ``clear`` of a due process mid-tick, and creation mid-tick (S10);
raises from ``Update`` (S11); ``Remove`` on one manager and ``Add`` on
another, re-``Add`` after ``clear``, duplicates (S12). S13 (``Remove``
prunes dead entries) has no effect visible through ``_live()``: no mutation
of it can fail this differential, by construction.

Every run leaves nothing behind: ``g_kAIManager`` is cleared before and
after, the run's objects are collected, and gc's enabled state and
thresholds are restored.

RECORDED VECTORS (Task 8b.4, spec section 4 "Record"): ``python -m
tests.helpers.time_slice_diff --record PATH`` writes the ORACLE's traces of
every named case and of coverage-chosen seeds in both modes
(:func:`record_vectors`), gzipped; tests/fixtures/time_slice_vectors.json.gz
holds them and tests/unit/test_time_slice_vectors.py guards and replays them,
the live engine's pin once the oracle retires at 8.end.
"""
from __future__ import annotations

import argparse
import ast
import gc
import gzip
import json
import math
import random
import sys
import weakref
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _live_module():
    from engine.appc import time_slice
    return time_slice


def _oracle_module():
    from tests.helpers import time_slice_oracle
    return time_slice_oracle


#: Implementations a trace can be taken under: name -> module factory.
IMPLS = {
    "live": _live_module,
    "oracle": _oracle_module,
}

F = 1.0 / 60.0
MGRS = ("D", "A", "B")
_MGR_WEIGHTS = (2, 1, 1)

DELAYS = (0.0, -0.5, F, 2 * F, 3 * F, 0.05, 0.1, 0.25, 0.5, 1)
PRIOS = (2, 2, 3, 3, 1, 0, 2.7, True)
USES = (1, 1, 0, 2, False)
METHODS = ("Run", "Run2", "Run", "", "missing")
GC_METHODS = ("Run", "Run2", "Run", "")
KINDS = ("base", "actor", "actor", "cyclic", "pmp", "pmp", "spy_pmp")
#: The gc mode's automatic thresholds: a young-generation pass every couple
#: of net allocations, older ones close behind.
GC_THRESHOLD = (2, 1, 1)
GAME_STEPS = (F, F, F, F, 2 * F, 0.0, 0.204 * F, 0.5)
REAL_STEPS = (F, F, F, 2 * F, 1.01 * F, 0.0)
BOUNDARY_EPS = (0.0, 5e-7, 1e-6, 2e-6)

#: Top-level ops (between ticks) and their weights.
OUTSIDE = (
    "tick", "boundary", "create", "new_owner", "drop_owner", "remove", "add",
    "move", "clear", "drop", "set_delay", "set_priority", "set_uses",
    "set_function", "count", "gc", "rebind", "override_update",
)
_OUTSIDE_W = (30, 4, 14, 3, 2, 4, 4, 3, 1, 4, 5, 4, 2, 2, 1, 1.5, 0.7, 0.7)
#: Actions an Update (or an owner method) may take, and their weights.
INSIDE = (
    "none", "create", "new_owner", "drop_owner", "remove", "add", "move",
    "clear", "drop", "set_delay", "set_priority", "set_uses", "set_function",
    "count", "gc", "raise", "rebind", "override_update",
)
_INSIDE_W = (10, 3, 0.5, 1, 3, 2, 2, 0.4, 3, 3, 2, 1, 0.7, 0.5, 0.3, 1, 0.4,
             0.4)
#: SetFunction forms: two-arg, SetInstance + one-arg, and SetInstance +
#: one-arg with a non-str name (PythonMethodProcess.SetFunction str()s it).
SET_FUNCTION_FORMS = ("2", "1", "s")
_ACTIONS_PER_UPDATE = (0, 0, 1, 1, 1, 2)
_ACTION_BUDGET = 400
_ALIVE_CAP = 24
_DEFAULT_OPS = 200

#: Things the fuzz must reach (tests/unit/test_time_slice_differential.py).
COVERAGE_KEYS = tuple(
    ["out:" + k for k in OUTSIDE] + ["in:" + k for k in INSIDE if k != "none"]
    + ["in:remove:self", "in:drop:self", "in:set_delay:self",
       "ran_after_removed", "raise_in_update", "attr_error_in_update",
       "dup_entry", "spent_one_shot", "first_sight", "move_cross_manager",
       "add_noop", "readd_after_clear", "boundary:1e-06:held",
       "boundary:2e-06:fired", "weak_owner_died", "noweak_owner_dropped",
       "noweak_collected", "default_manager", "explicit_manager",
       "cyclic_dropped", "cyclic_collected", "rebound_called",
       "instance_update_called", "str_name"])

#: What the gc mode must reach: a forgotten process freed by an AUTOMATIC
#: collection inside a tick, and processes and owners forgotten. (Also
#: counted, not required: ``gc:auto_death_out_of_tick``, and
#: ``gc:auto_death_in_live`` for one freed inside today's Python
#: ``_live()``, which a C compaction never shows.)
GC_COVERAGE_KEYS = ("gc:auto_death_in_tick", "gc:auto_collect_in_tick",
                    "gc:forgot_proc", "gc:forgot_owner")

#: The world a run is building; module global so processes and owners
#: never hold a reference to it.
_W = None


class _Boom(Exception):
    """The exception an Update's ``raise`` action raises."""


class _Name:
    """A non-str method name: SetFunction's one-arg form str()s it."""

    def __init__(self, name):
        self.name = name

    def __str__(self):
        return self.name


def _epoch_of(mgr):
    """How many times ``mgr`` has been cleared: the oracle's ``_epoch``, or
    (Task 8b.3) its C ``_process_table``'s ``epoch``."""
    table = getattr(mgr, "_process_table", None)
    return mgr._epoch if table is None else table.epoch


def _rc(holder, key):
    """``sys.getrefcount`` of ``holder[key]``, always through this one call
    shape, so the harness's own references are the same for every object
    measured and cancel against the run's baseline probe (F1)."""
    return sys.getrefcount(holder[key])


def _rebound(owner_label, attr):
    """What the ``rebind`` action puts on an owner INSTANCE in place of its
    method ``attr``: a function (never a bound method, so no owner cycle)
    that logs ``("own", ..., "rebound:<attr>", dt)``. A PythonMethodProcess
    must look the method up on every call (F3)."""
    def rebound(dTimeAvailable):
        w = _W
        if owner_label in w.forgotten:
            return
        w.stats.note("rebound_called")
        w.row(("own", w.tick_no, w.cur_mgr, owner_label, "rebound:" + attr,
               dTimeAvailable))
        # A scripted run takes the owner's script, looked up without keeping
        # a reference to the owner: this function is not bound to it, so
        # only the caller's hold keeps it alive while it runs (8b.3 review
        # Minor 2; the case pmp_owner_held_through_an_unbound_method).
        w.run_actions(None, w.owners[owner_label].fz_script
                      if owner_label in w.owners else None)
    return rebound


def _instance_update(label):
    """What the ``override_update`` action puts on a process INSTANCE as
    ``Update``, after it was Added: logs ``("inst", ...)``. The manager must
    call ``proc.Update`` by attribute every time (F3), so this wins over the
    class's Update."""
    def Update(dTimeAvailable=0.0):
        w = _W
        if label in w.forgotten:
            return
        w.stats.note("instance_update_called")
        w.row(("inst", w.tick_no, w.cur_mgr, label, dTimeAvailable))
        w.note_ran(label)
        w.run_actions(w.proc(label), None)
    return Update


class _Life:
    """An owner's lifetime witness: weakly referenced by the run, held only
    by its owner, so it dies with the owner (a ``NoWeakOwner`` itself cannot
    be weakly referenced)."""
    __slots__ = ("__weakref__",)


class Owner:
    """A PythonMethodProcess instance that can be weakly referenced."""

    def __init__(self, label):
        self.fz_label = label
        self.procs = []
        self.fz_script = None
        self.fz_life = _Life()

    def __repr__(self):
        return "Owner(%s)" % self.fz_label

    def Run(self, dTimeAvailable):
        _W.owner_call(self, "Run", dTimeAvailable)

    def Run2(self, dTimeAvailable):
        _W.owner_call(self, "Run2", dTimeAvailable)


class NoWeakOwner:
    """An instance that cannot be weakly referenced: held strongly, so an
    owner that holds its process makes a cycle only gc.collect ends."""
    __slots__ = ("fz_label", "procs", "fz_script", "fz_life")

    def __init__(self, label):
        self.fz_label = label
        self.procs = []
        self.fz_script = None
        self.fz_life = _Life()

    def __repr__(self):
        return "NoWeakOwner(%s)" % self.fz_label

    def Run(self, dTimeAvailable):
        _W.owner_call(self, "Run", dTimeAvailable)

    def Run2(self, dTimeAvailable):
        _W.owner_call(self, "Run2", dTimeAvailable)


_CLASSES = {}


def _classes(ns):
    """The run's process classes over ``ns`` (cached per module object)."""
    got = _CLASSES.get(ns.__name__)
    if got is not None and got[0] is ns:
        return got[1]

    class Actor(ns.TimeSliceProcess):
        """An SDK-style subclass overriding Update (S3: the override wins)."""

        def Update(self, dTimeAvailable=0.0):
            _W.proc_update(self, dTimeAvailable)

    class SpyPMP(ns.PythonMethodProcess):
        """A PythonMethodProcess subclass that logs, then runs the base."""

        def Update(self, dTimeAvailable=0.0):
            if self.fz_label not in _W.forgotten:
                _W.row(("call", _W.tick_no, _W.cur_mgr, self.fz_label,
                        dTimeAvailable))
                _W.note_ran(self.fz_label)
            super().Update(dTimeAvailable)

    kinds = {
        "base": ns.TimeSliceProcess,
        "actor": Actor,
        # An Actor that references itself (create sets fz_cycle): dropped,
        # only a collection frees it.
        "cyclic": Actor,
        "pmp": ns.PythonMethodProcess,
        "spy_pmp": SpyPMP,
    }
    _CLASSES[ns.__name__] = (ns, kinds)
    return kinds


def _died(_ref):
    """Weakref callback on a forgotten process: count a death by an
    AUTOMATIC collection, in a tick or between ticks (coverage only)."""
    w = _W
    if w is None or not w.auto_gc:
        return      # a refcount death, or an explicit collection
    w.stats.note("gc:auto_death_in_tick" if w.in_tick
                 else "gc:auto_death_out_of_tick")
    f = sys._getframe(1)
    while f is not None:
        if f.f_code.co_name == "_live":
            w.stats.note("gc:auto_death_in_live")
            break
        f = f.f_back
    f = None


def _gc_callback(phase, info):
    """``gc.callbacks`` hook for the gc mode: mark an automatic collection
    while it runs, and count those that freed something inside a tick
    (coverage only)."""
    w = _W
    if w is None:
        return
    if phase == "start":
        w.auto_gc = not w.collecting
        return
    if info.get("collected") and w.in_tick and w.auto_gc:
        w.stats.note("gc:auto_collect_in_tick")
    w.auto_gc = False


class Stats:
    """What a run reached (coverage), counted across runs."""

    def __init__(self):
        self.counts = Counter()

    def note(self, key):
        self.counts[key] += 1


class _NullStats:
    def note(self, key):
        pass


class _World:
    def __init__(self, ns, rng, scripted, stats, gc_mode=False):
        self.ns = ns
        self.rng = rng
        self.scripted = scripted
        self.gc_mode = gc_mode
        self.methods = GC_METHODS if gc_mode else METHODS
        self.forgotten = set()      # labels; only the gc mode forgets
        self.owner_life = []        # [(label, weakref to its _Life)]
        self.collecting = False     # inside an explicit gc.collect
        self.auto_gc = False        # inside an automatic collection
        self.watch = []             # weakrefs (with _died) to forgotten
        self.cyclic_dropped = []    # weakrefs to dropped cyclic processes
        self.rc_probe = {"probe": object()}   # the refcount baseline (F1)
        self.stats = stats if stats is not None else _NullStats()
        self.kinds = _classes(ns)
        self.trace = []
        ns.g_kAIManager.clear()
        self.mgrs = {"D": ns.g_kAIManager,
                     "A": ns.TimeSliceProcessManager(),
                     "B": ns.TimeSliceProcessManager()}
        self.base_epoch = {k: _epoch_of(m) for k, m in self.mgrs.items()}
        self.procs = []         # [(label, weakref)] in creation order
        self.strong = {}        # label -> process the world holds
        self.owners = {}        # label -> owner the world holds
        self.n_owners = 0
        self.noweak_dropped = []   # weakrefs to dropped NoWeak owners' procs
        self.clock = {"game": 0.0, "real": 0.0}
        self.tick_no = 0
        self.cur_mgr = None
        self.in_tick = False
        self.touched = set()
        self.budget = _ACTION_BUDGET
        self.prev_next = {}

    # -- trace -----------------------------------------------------------
    def row(self, r):
        self.trace.append(r)

    def note_ran(self, label):
        if label in self.touched:
            self.stats.note("ran_after_removed")

    def mark_of(self, proc):
        """The dedupe mark (S12) as (manager label, epoch since the run
        began). The only reader of the mark: the oracle's ``_manager``
        ``(manager, epoch)``, or (Task 8b.3) the C record's ``mark``
        ``(table serial, epoch)``, whose manager is the one whose
        ``_process_table`` has that serial."""
        if "_process_record" in getattr(proc, "__dict__", ()):
            mark = proc.__dict__["_process_record"].mark
            if mark is None:
                return None
            serial, epoch = mark
            for k, m in self.mgrs.items():
                if m._process_table.serial == serial:
                    return (k, epoch - self.base_epoch[k])
            return ("?", epoch)
        mark = getattr(proc, "_manager", None)
        if mark is None:
            return None
        mgr, epoch = mark
        for k, m in self.mgrs.items():
            if m is mgr:
                return (k, epoch - self.base_epoch[k])
        return ("?", epoch)

    def collect(self):
        """An explicit collection (the gc callback and the weakref
        callbacks tell it from an automatic one)."""
        self.collecting = True
        try:
            gc.collect()
        finally:
            self.collecting = False

    def live_labels(self, k):
        return tuple(getattr(p, "fz_label", "?") for p in self.mgrs[k]._live())

    def owners_alive(self):
        return tuple(label for label, life in self.owner_life
                     if life() is not None)

    def state(self):
        if self.gc_mode:
            self.collect()
        mgrs = []
        for k in MGRS:
            labels = self.live_labels(k)
            if len(set(labels)) != len(labels):
                self.stats.note("dup_entry")
            mgrs.append((k, labels))
        procs = []
        forgotten = []
        for label, ref in self.procs:
            p = ref()
            if p is None:
                continue
            if label in self.forgotten:
                forgotten.append(label)
                del p
                continue
            nf = p._next_fire
            if nf == float("inf"):
                self.stats.note("spent_one_shot")
            if self.prev_next.get(label, 0) is None and nf is not None:
                self.stats.note("first_sight")
            self.prev_next[label] = nf
            procs.append((label, p.GetPriority(), p.GetDelay(),
                          p.GetDelayUsesGameTime(), nf, self.mark_of(p)))
            del p
        for ref in self.noweak_dropped:
            if ref() is None:
                self.stats.note("noweak_collected")
        self.noweak_dropped = [r for r in self.noweak_dropped
                               if r() is not None]
        for ref in self.cyclic_dropped:
            if ref() is None:
                self.stats.note("cyclic_collected")
        self.cyclic_dropped = [r for r in self.cyclic_dropped
                               if r() is not None]
        self.row(("state", tuple(mgrs), tuple(procs), tuple(forgotten),
                  self.owners_alive()))
        self.row(self.refs())

    def refs(self):
        """F1: ``("refs", processes, owners)``, each the run's HELD objects
        in creation order with ``sys.getrefcount`` minus the baseline (an
        object held only by one dict entry, measured the same way), so 0 =
        nothing but the run's own hold. A manager or record that takes a
        strong reference it should not (or drops one it should hold) moves
        a count here at once, before any lifetime row can show it."""
        base = _rc(self.rc_probe, "probe")
        procs = tuple((label, _rc(self.strong, label) - base)
                      for label, _ref in self.procs if label in self.strong)
        owners = tuple((label, _rc(self.owners, label) - base)
                       for label, _life in self.owner_life
                       if label in self.owners)
        return ("refs", procs, owners)

    def finish(self):
        """The run's closing LIFETIME row: drop everything the run holds,
        collect, and record what is still alive. A manager that held a
        process strongly (or a record that kept one in a cycle the
        collector cannot see) leaves it here; so does a manager ``A`` or
        ``B`` that something (a record's mark, a registry) keeps alive."""
        self.forgotten.update(self.strong)
        self.forgotten.update(self.owners)
        self.strong.clear()
        self.owners.clear()
        self.collect()
        procs = tuple(label for label, ref in self.procs if ref() is not None)
        live = tuple((k, self.live_labels(k)) for k in MGRS)
        # F2: the run's own managers die with the run (D is the module's).
        mgr_refs = [(k, weakref.ref(self.mgrs.pop(k))) for k in ("A", "B")]
        self.collect()
        mgrs = tuple(k for k, ref in mgr_refs if ref() is not None)
        self.row(("end", procs, self.owners_alive(), live, mgrs))

    def forget(self, label, proc_or_owner, what):
        """Gc mode: the run drops ``label``; from now on nothing in the run
        sees it (module docstring). The weakref callback counts a death by
        an automatic collection (coverage only, never the trace)."""
        if not self.gc_mode or label in self.forgotten:
            return
        self.forgotten.add(label)
        self.stats.note("gc:forgot_" + what)
        if what == "proc":
            self.watch.append(weakref.ref(proc_or_owner, _died))

    # -- hooks the run's objects call --------------------------------------
    def proc_update(self, proc, dt):
        if proc.fz_label in self.forgotten:
            return
        self.row(("call", self.tick_no, self.cur_mgr, proc.fz_label, dt))
        self.note_ran(proc.fz_label)
        self.run_actions(proc, proc.fz_script)

    def owner_call(self, owner, method, dt):
        if owner.fz_label in self.forgotten:
            return
        self.row(("own", self.tick_no, self.cur_mgr, owner.fz_label, method,
                  dt))
        target = owner.procs[0] if owner.procs else None
        self.run_actions(target, owner.fz_script)

    def run_actions(self, self_proc, script):
        if self.scripted:
            for a in (script.pop(0) if script else ()):
                self.do(a, self_proc)
            return
        n = self.rng.choice(_ACTIONS_PER_UPDATE)
        for _ in range(n):
            if self.budget <= 0:
                return
            self.budget -= 1
            self.do(self.draw(True, self_proc), self_proc)

    # -- lookups -----------------------------------------------------------
    def proc(self, label, self_proc=None):
        if label == "self":
            return self_proc
        if label in self.forgotten:
            return None
        for lab, ref in self.procs:
            if lab == label:
                return ref()
        return None

    def alive_labels(self):
        return [lab for lab, ref in self.procs
                if lab not in self.forgotten and ref() is not None]

    # -- actions -----------------------------------------------------------
    def do(self, action, self_proc=None):
        kind = action[0]
        where = "in" if self.in_tick else "out"
        self.stats.note("%s:%s" % (where, kind))
        if kind in ("remove", "drop", "set_delay") and len(action) > 1 \
                and action[1] == "self" and self.in_tick:
            self.stats.note("in:%s:self" % kind)
        if kind == "tick":
            return self.tick(*action[1:])
        if kind == "boundary":
            return self.boundary(*action[1:])
        if kind == "create":
            self.row(("act",) + (action[:8],))
            return self.create(*action[1:])
        if kind == "new_owner":
            label = "O%d" % self.n_owners
            self.n_owners += 1
            self.row(("act", action[:2], label))
            owner = (Owner if action[1] else NoWeakOwner)(label)
            owner.fz_script = action[2] if len(action) > 2 else None
            self.owners[label] = owner
            self.owner_life.append((label, weakref.ref(owner.fz_life)))
            return None
        if kind == "drop_owner":
            self.row(("act", action, action[1] in self.owners))
            owner = self.owners.pop(action[1], None)
            if owner is None:
                return None
            self.forget(owner.fz_label, owner, "owner")
            for held in owner.procs:
                if held.fz_label not in self.strong:
                    self.forget(held.fz_label, held, "proc")
            held = None
            if isinstance(owner, Owner):
                ref = weakref.ref(owner)
                del owner
                if ref() is None:
                    self.stats.note("weak_owner_died")
            else:
                self.stats.note("noweak_owner_dropped")
                self.noweak_dropped.extend(weakref.ref(p) for p in owner.procs)
                del owner
            return None
        if kind == "clear":
            self.row(("act", action))
            if self.in_tick:
                self.touched.update(self.alive_labels())
            self.mgrs[action[1]].clear()
            return None
        if kind == "count":
            if self.gc_mode:
                self.collect()
            n = self.mgrs[action[1]].count()
            self.row(("count", action[1], n))
            return None
        if kind == "gc":
            self.row(("act", action))
            gc.collect()
            return None
        if kind == "raise":
            self.row(("act", action))
            raise _Boom("raise action")
        if kind == "none":
            return None
        if kind == "alive":
            # Scripted only (never drawn): the owners alive right now, by
            # their lifetime witnesses, so a case can show an owner kept
            # alive (or freed) INSIDE a call.
            self.row(("act", action, self.owners_alive()))
            return None
        if kind == "rebind":
            owner = self.owners.get(action[1])
            ok = owner is not None
            if ok:
                try:
                    setattr(owner, action[2], _rebound(action[1], action[2]))
                except AttributeError:      # NoWeakOwner: __slots__
                    ok = "slots"
            self.row(("act", action, ok))
            del owner
            return None
        # The rest act on one process.
        p = self.proc(action[1], self_proc)
        self.row(("act", action, None if p is None else p.fz_label))
        if p is None:
            return None
        label = p.fz_label
        if kind == "remove":
            self.mgrs[action[2]].Remove(p)
            if self.in_tick:
                self.touched.add(label)
        elif kind == "add":
            mgr = self.mgrs[action[2]]
            mark = self.mark_of(p)
            cur = (action[2], _epoch_of(mgr) - self.base_epoch[action[2]])
            if mark == cur:
                self.stats.note("add_noop")
            elif mark is not None and mark[0] == action[2]:
                self.stats.note("readd_after_clear")
            mgr.Add(p)
        elif kind == "move":
            if action[2] != action[3]:
                self.stats.note("move_cross_manager")
            self.mgrs[action[2]].Remove(p)
            self.mgrs[action[3]].Add(p)
            if self.in_tick:
                self.touched.add(label)
        elif kind == "drop":
            if getattr(p, "fz_cycle", None) is not None:
                self.stats.note("cyclic_dropped")
                self.cyclic_dropped.append(weakref.ref(p))
            self.forget(label, p, "proc")
            del p
            self.strong.pop(label, None)
            if self.in_tick:
                self.touched.add(label)
        elif kind == "set_delay":
            p.SetDelay(action[2])
        elif kind == "set_priority":
            p.SetPriority(action[2])
        elif kind == "set_uses":
            p.SetDelayUsesGameTime(action[2])
        elif kind == "set_function":
            if isinstance(p, self.ns.PythonMethodProcess):
                self.set_function(p, *action[2:])
        elif kind == "override_update":
            p.Update = _instance_update(label)
        else:
            raise AssertionError(action)
        return None

    def set_function(self, p, owner_label, method, form):
        owner = self.owners.get(owner_label)
        if form == "2":
            p.SetFunction(owner, method)
        elif form == "s":
            self.stats.note("str_name")
            p.SetInstance(owner)
            p.SetFunction(_Name(method))
        else:
            p.SetInstance(owner)
            p.SetFunction(method)

    def create(self, kind, mgr, delay, prio, uses, hold, pmp, script=None):
        label = "P%d" % len(self.procs)
        cls = self.kinds[kind]
        if mgr is None:
            self.stats.note("default_manager")
            proc = cls()
        else:
            self.stats.note("explicit_manager")
            proc = cls(self.mgrs[mgr])
        proc.fz_label = label
        proc.fz_script = script
        if kind == "cyclic":
            proc.fz_cycle = proc
        if delay is not None:
            proc.SetDelay(delay)
        if prio is not None:
            proc.SetPriority(prio)
        if uses is not None:
            proc.SetDelayUsesGameTime(uses)
        if pmp is not None and isinstance(proc, self.ns.PythonMethodProcess):
            owner_label, form, method, owner_holds = pmp
            self.set_function(proc, owner_label, method, form)
            owner = self.owners.get(owner_label)
            if owner_holds and owner is not None:
                owner.procs.append(proc)
            del owner
        self.procs.append((label, weakref.ref(proc)))
        if hold:
            self.strong[label] = proc
        else:
            self.forget(label, proc, "proc")    # dropped at birth
        del proc

    def tick(self, dg, dr, order):
        self.clock["game"] += dg
        self.clock["real"] += dr
        self.tick_now(order)

    def tick_now(self, order):
        """Tick each manager of ``order`` at the clocks as they stand."""
        self.tick_no += 1
        self.touched = set()
        self.row(("tick", self.tick_no, self.clock["game"],
                  self.clock["real"], tuple(order)))
        for m in order:
            self.cur_mgr = m
            self.in_tick = True
            try:
                self.mgrs[m].tick(game_time=self.clock["game"],
                                  real_time=self.clock["real"])
                res = "ok"
            except Exception as e:      # noqa: BLE001 - recorded, compared
                res = "raise:" + type(e).__name__
                if isinstance(e, _Boom):
                    self.stats.note("raise_in_update")
                elif isinstance(e, AttributeError):
                    self.stats.note("attr_error_in_update")
            finally:
                self.in_tick = False
                self.cur_mgr = None
            self.row(("ticked", self.tick_no, m, res))

    def boundary(self, label, eps, order):
        """Tick with the target's clock set to exactly next + eps (S5) and
        the other clock a frame on. A target with no finite next, or a time
        not ahead of its clock, makes this a plain frame."""
        p = self.proc(label)
        nf = None if p is None else p._next_fire
        key = None
        if nf is not None and nf != float("inf"):
            key = "game" if p.GetDelayUsesGameTime() else "real"
            if not nf + eps > self.clock[key]:
                key = None
        del p
        self.row(("boundary", label, eps, key))
        if key is None:
            return self.tick(F, F, order)
        other = "real" if key == "game" else "game"
        self.clock[key] = nf + eps
        self.clock[other] += F
        self.tick_now(order)
        p = self.proc(label)
        if p is not None and self.mgrs and key:
            self.stats.note("boundary:%r:%s" % (
                eps, "fired" if p._next_fire != nf else "held"))
        return None

    # -- the fuzzer --------------------------------------------------------
    def pick_mgr(self):
        return self.rng.choices(MGRS, _MGR_WEIGHTS)[0]

    def pick_target(self, inside):
        rng = self.rng
        if inside and rng.random() < 0.4:
            return "self"
        alive = self.alive_labels()
        if not alive:
            return "self" if inside else None
        return rng.choice(alive)

    def pick_order(self):
        rng = self.rng
        order = [m for m, p in zip(MGRS, (0.9, 0.6, 0.5)) if rng.random() < p]
        rng.shuffle(order)
        return tuple(order)

    def draw(self, inside, self_proc=None):
        rng = self.rng
        kinds, weights = (INSIDE, _INSIDE_W) if inside else (OUTSIDE,
                                                              _OUTSIDE_W)
        kind = rng.choices(kinds, weights)[0]
        if kind == "tick":
            return ("tick", rng.choice(GAME_STEPS), rng.choice(REAL_STEPS),
                    self.pick_order())
        if kind == "boundary":
            alive = self.alive_labels()
            if not alive:
                return ("tick", F, F, self.pick_order())
            return ("boundary", rng.choice(alive), rng.choice(BOUNDARY_EPS),
                    self.pick_order())
        if kind == "create":
            if len(self.alive_labels()) >= _ALIVE_CAP:
                return ("none",)
            k = rng.choice(KINDS)
            pmp = None
            if k in ("pmp", "spy_pmp"):
                owners = sorted(self.owners)
                owner = rng.choice(owners) if owners and rng.random() < 0.9 \
                    else None
                pmp = (owner, rng.choice(SET_FUNCTION_FORMS),
                       rng.choice(self.methods),
                       rng.random() < 0.6)
            return ("create", k, rng.choice((None, None, "D", "A", "B")),
                    rng.choice(DELAYS) if rng.random() < 0.85 else None,
                    rng.choice(PRIOS) if rng.random() < 0.6 else None,
                    rng.choice(USES) if rng.random() < 0.4 else None,
                    rng.random() < 0.8, pmp)
        if kind == "new_owner":
            return ("new_owner", rng.random() < 0.6)
        if kind == "drop_owner":
            owners = sorted(self.owners)
            return ("drop_owner", rng.choice(owners)) if owners else ("none",)
        if kind == "rebind":
            owners = sorted(self.owners)
            if not owners:
                return ("none",)
            return ("rebind", rng.choice(owners), rng.choice(("Run", "Run2")))
        if kind in ("clear", "count"):
            return (kind, self.pick_mgr())
        if kind in ("gc", "raise", "none"):
            return (kind,)
        target = self.pick_target(inside)
        if target is None:
            return ("none",)
        if kind in ("remove", "add"):
            return (kind, target, self.pick_mgr())
        if kind == "move":
            return (kind, target, self.pick_mgr(), self.pick_mgr())
        if kind == "drop":
            return (kind, target)
        if kind == "set_delay":
            return (kind, target, rng.choice(DELAYS))
        if kind == "set_priority":
            return (kind, target, rng.choice(PRIOS))
        if kind == "set_uses":
            return (kind, target, rng.choice(USES))
        if kind == "set_function":
            owners = sorted(self.owners)
            owner = rng.choice(owners) if owners and rng.random() < 0.9 \
                else None
            return (kind, target, owner, rng.choice(self.methods),
                    rng.choice(SET_FUNCTION_FORMS))
        if kind == "override_update":
            return (kind, target)
        raise AssertionError(kind)

    # -- one top-level op ----------------------------------------------------
    def op(self, action):
        self.row(("op",) + tuple(a for a in action[:8]))
        try:
            self.do(action)
        except Exception as e:      # noqa: BLE001 - recorded, compared
            self.row(("op_raise", type(e).__name__))
        self.state()


def _run(impl, ops_fn, scripted, stats, gc_mode=False,
         gc_threshold=GC_THRESHOLD):
    """Run ``ops_fn(world)``, then the world's closing lifetime row, with
    the heap that existed before frozen (platform: CPython's ``gc.freeze``),
    so the ``gc`` action and the closing collection scan only the run's own
    objects: a full collection of the test process's heap costs far more
    than a run. Automatic gc is off, or on at ``GC_THRESHOLD`` in the gc
    mode (module docstring); ``gc_threshold=None`` runs the gc mode with
    automatic gc off, the control that shows its trace does not depend on
    when collections run."""
    global _W
    ns = IMPLS[impl]()
    _classes(ns)
    was_enabled = gc.isenabled()
    threshold = gc.get_threshold()
    frozen_before = gc.get_freeze_count()
    gc.disable()
    gc.freeze()
    if gc_mode:
        gc.callbacks.append(_gc_callback)
    try:
        _W = _World(ns, None, scripted, stats, gc_mode)
        if gc_mode and gc_threshold is not None:
            gc.set_threshold(*gc_threshold)
            gc.enable()
        ops_fn(_W)
        _W.finish()
        trace = _W.trace
    finally:
        gc.disable()
        gc.set_threshold(*threshold)
        while _gc_callback in gc.callbacks:
            gc.callbacks.remove(_gc_callback)
        _W = None
        ns.g_kAIManager.clear()
        gc.collect()
        if frozen_before == 0:
            gc.unfreeze()
        if was_enabled:
            gc.enable()
    return trace


class _Fuzz:
    def __init__(self, seed, n_ops):
        self.rng = random.Random(seed)
        self.n_ops = n_ops

    def __call__(self, world):
        world.rng = self.rng
        for _ in range(self.n_ops):
            world.op(world.draw(False))
        self.rng = None


def run(seed, impl, n_ops=_DEFAULT_OPS, stats=None, gc_mode=False,
        gc_threshold=GC_THRESHOLD):
    """The trace of seed ``seed``'s op sequence under ``impl`` (in the gc
    mode when ``gc_mode``, at automatic threshold ``gc_threshold``, None =
    automatic gc off; module docstring)."""
    return _run(impl, _Fuzz(seed, n_ops), False, stats, gc_mode,
                gc_threshold)


def run_case(name, impl):
    """The trace of named case ``name`` under ``impl``."""
    import copy
    ops = copy.deepcopy(CASES[name]["ops"])

    def play(world):
        for action in ops:
            world.op(action)
    return _run(impl, play, True, None, CASES[name].get("gc_mode", False))


def first_difference(a, b):
    """None when the traces agree, else where and how they first differ."""
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            ctx = a[max(0, i - 6):i]
            return ("row %d differs\n  first:  %r\n  second: %r\n  after: %r"
                    % (i, x, y, ctx))
    if len(a) != len(b):
        n = min(len(a), len(b))
        return ("lengths %d vs %d; first extra row: %r"
                % (len(a), len(b), (a[n:] or b[n:])[0]))
    return None


def missing_in_order(trace, rows):
    """The first of ``rows`` not found in ``trace`` after the previous one
    (an ordered subsequence check), else None."""
    i = 0
    for r in rows:
        while i < len(trace) and trace[i] != r:
            i += 1
        if i == len(trace):
            return r
        i += 1
    return None


def alive_fuzz_objects():
    """Objects a run made that are still alive (0 after a run)."""
    n = 0
    for o in gc.get_objects():
        if isinstance(o, (Owner, NoWeakOwner)):
            n += 1
        elif not isinstance(o, type) \
                and "fz_label" in getattr(o, "__dict__", ()):
            n += 1
    return n


def compare_with_live():
    """(checked, mismatched): every oracle FROZEN name not PORTED against
    engine/appc/time_slice.py's definition of it, as ASTs."""
    from tests.helpers import time_slice_oracle as orc

    def defs(src):
        out = {}
        for node in ast.parse(src).body:
            if isinstance(node, ast.ClassDef):
                out[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (node.targets if isinstance(node, ast.Assign)
                           else [node.target])
                for t in targets:
                    if isinstance(t, ast.Name):
                        out[t.id] = node
        return out

    live = defs((_ROOT / "engine" / "appc" / "time_slice.py").read_text())
    frozen = defs(Path(orc.__file__).read_text())
    checked, mismatched = 0, []
    for name in orc.FROZEN:
        if name in orc.PORTED:
            continue
        checked += 1
        if name not in live or ast.dump(live[name]) != ast.dump(frozen[name]):
            mismatched.append(name)
    return checked, mismatched


# -- recorded vectors (spec section 4: oracle -> vectors; retired at 8.end) ----

VECTORS_FORMAT = 1
#: Ops per recorded vector: the fuzz's own length.
VECTOR_N_OPS = _DEFAULT_OPS
#: The modes a vector is recorded in: gc off, and the gc mode.
VECTOR_MODES = ("plain", "gc")
#: Seeds a mode's coverage is measured over (the first `n`).
VECTOR_SEED_LIMIT = 300
#: Seeds recorded after a mode's coverage is complete (the first seeds after
#: its last pick), so a stream with nothing new still has company.
VECTOR_TAIL = 2
#: Seeds recorded besides the coverage picks: ones on which the fuzz showed
#: a port mutation the picks miss (Task 8b.4 probe, over plain seeds 0-1499
#: and gc seeds 0-299). plain 15: a due process given back right after its
#: run instead of at the end of the tick (the 8b.3 core fix; the probe's
#: first such seed); plain 119 and gc 39: count() without compaction (the
#: first seed of each mode to show it); gc 73: the early give-back again, in
#: the gc mode.
VECTOR_PINNED_SEEDS = {"plain": (15, 119), "gc": (39, 73)}


def canonical(x):
    """A trace's JSON shape: tuples become lists, and a float JSON cannot
    carry (a spent one-shot's inf) becomes ``{"float": repr}``. Ints, floats
    and bools keep their JSON types, so ``2`` and ``2.0`` stay apart."""
    if isinstance(x, (tuple, list)):
        return [canonical(i) for i in x]
    if isinstance(x, float) and not math.isfinite(x):
        return {"float": repr(x)}
    return x


def reach_of(seed, mode, n_ops=VECTOR_N_OPS):
    """What the oracle's run of `seed` in `mode` reaches (its Stats keys),
    minus the ``gc:auto_*`` keys: where an automatic collection lands
    depends on the process's allocations, so those keys could pick
    different seeds in another process (the trace itself does not depend on
    it: test_gc_mode_trace_does_not_depend_on_when_collections_run)."""
    stats = Stats()
    run(seed, "oracle", n_ops, stats=stats, gc_mode=mode == "gc")
    return {k for k in stats.counts if not k.startswith("gc:auto")}


def vector_seeds(mode, n_ops=VECTOR_N_OPS, limit=VECTOR_SEED_LIMIT,
                 tail=VECTOR_TAIL):
    """The seeds to record for `mode`: each, in order, whose oracle run
    reaches a key (:func:`reach_of`) no earlier pick did, until every key
    the first `limit` seeds reach is covered; then `tail` more; then the
    mode's :data:`VECTOR_PINNED_SEEDS`. Sorted, no repeats; deterministic."""
    reaches = [reach_of(seed, mode, n_ops) for seed in range(limit)]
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
    return sorted(set(picked) | set(VECTOR_PINNED_SEEDS.get(mode, ())))


def record_vectors(n_ops=VECTOR_N_OPS):
    """The vectors, recorded from the ORACLE side: every named case's
    trace, and [{mode, seed, trace}] over :func:`vector_seeds` per mode."""
    cases = {name: canonical(run_case(name, "oracle")) for name in CASES}
    out = []
    for mode in VECTOR_MODES:
        for seed in vector_seeds(mode, n_ops):
            out.append({"mode": mode, "seed": seed,
                        "trace": canonical(run(seed, "oracle", n_ops,
                                               gc_mode=mode == "gc"))})
    return {"format": VECTORS_FORMAT, "n_ops": n_ops, "cases": cases,
            "vectors": out}


def dump_vectors(doc):
    """The file's text: compact, keys sorted, no NaN or inf, so a recording
    is byte-for-byte repeatable."""
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"),
                      allow_nan=False) + "\n"
    assert json.loads(text) == doc, "a trace value does not survive JSON"
    return text


def write_vectors(path, text):
    """Write `text` to `path` gzipped (no name, mtime 0: no time stored)."""
    with open(path, "wb") as f:
        f.write(gzip.compress(text.encode("utf-8"), compresslevel=9,
                              mtime=0))


def read_vectors_text(path):
    with open(path, "rb") as f:
        return gzip.decompress(f.read()).decode("utf-8")


def replay_case(name, impl="live"):
    """Named case `name` under `impl`, in its JSON shape."""
    return canonical(run_case(name, impl))


def replay_vector(vec, n_ops, impl="live"):
    """Run a recorded vector's seed through `impl` (the live engine, once
    the oracle is gone); (expected, actual) traces in their JSON shape."""
    actual = run(vec["seed"], impl, n_ops, gc_mode=vec["mode"] == "gc")
    return vec["trace"], canonical(actual)


def record(path, n_ops=VECTOR_N_OPS):
    """Write :func:`record_vectors` to `path` (tests/fixtures/
    time_slice_vectors.json.gz; test_time_slice_vectors.py guards it)."""
    write_vectors(path, dump_vectors(record_vectors(n_ops)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--record", metavar="PATH", required=True)
    ap.add_argument("--ops", type=int, default=VECTOR_N_OPS)
    a = ap.parse_args(argv)
    record(a.record, a.ops)
    return 0


# -- named cases --------------------------------------------------------------
# Ops: ("create", kind, mgr, delay, prio, uses, hold, pmp, script) where pmp is
# (owner, form "2"|"1", method, owner_holds) and script is a list, one entry
# per Update call, of the actions that call takes. Ticks: ("tick", dg, dr,
# managers in order). Each case's "must" rows appear in the oracle's trace in
# that order; its "must_not" rows never appear.

def _t(dg=F, dr=F, order=("D",)):
    return ("tick", dg, dr, order)


#: A delay of half a frame: at F steps such a process runs every frame from
#: tick 2 (first sight at tick 1).
H = F / 2


def _actor(mgr="D", delay=H, prio=None, uses=None, script=None, hold=True):
    return ("create", "actor", mgr, delay, prio, uses, hold, None,
            script or [])


def _call(n, label, dt, mgr="D"):
    return ("call", n, mgr, label, float(dt))


def _state(mgrs, procs, forgotten=(), owners=()):
    return ("state", mgrs, procs, forgotten, owners)


#: The closing lifetime row of a run that leaked nothing.
EMPTY_END = ("end", (), (), (("D", ()), ("A", ()), ("B", ())), ())


CASES = {
    "first_sight_then_exceeds": {
        "ops": [_actor(delay=3 * F), _t(), _t(), _t(), _t(), _t()],
        "must": [_call(5, "P0", 3 * F)],
        "must_not": [_call(1, "P0", 3 * F), _call(4, "P0", 3 * F)],
    },
    "boundary_on_the_delay_is_not_due": {
        "ops": [_actor(delay=1.0), _t(),
                ("boundary", "P0", 1e-6, ("D",)),
                ("boundary", "P0", 2e-6, ("D",))],
        "must": [("boundary", "P0", 1e-6, "game"),
                 ("boundary", "P0", 2e-6, "game"), _call(3, "P0", 1.0)],
        "must_not": [_call(2, "P0", 1.0)],
    },
    "priority_ties_keep_registration_order": {
        "ops": [_actor(prio=3), _actor(prio=2), _actor(prio=3), _actor(prio=2),
                _t(), _t()],
        "must": [_call(2, "P1", H), _call(2, "P3", H), _call(2, "P0", H),
                 _call(2, "P2", H)],
    },
    "removed_mid_tick_still_runs": {
        "ops": [_actor(prio=2, script=[[("remove", "self", "D"),
                                        ("remove", "P1", "D")]]),
                _actor(prio=3), _t(), _t(), _t()],
        "must": [_call(2, "P0", H), _call(2, "P1", H)],
        "must_not": [_call(3, "P0", H), _call(3, "P1", H)],
    },
    "dropped_mid_tick_still_runs": {
        "ops": [_actor(prio=2, script=[[("drop", "P1"), ("drop", "self")]]),
                _actor(prio=3), _t(), _t(), _t()],
        "must": [_call(2, "P0", H), _call(2, "P1", H),
                 _state((("D", ()), ("A", ()), ("B", ())), ())],
        "must_not": [_call(3, "P0", H), _call(3, "P1", H)],
    },
    "cleared_mid_tick_still_runs": {
        "ops": [_actor(prio=2, script=[[("clear", "D")]]), _actor(prio=3),
                _t(), _t(), _t()],
        "must": [_call(2, "P0", H), _call(2, "P1", H)],
        "must_not": [_call(3, "P0", H), _call(3, "P1", H)],
    },
    "remove_then_add_on_another_manager": {
        "ops": [_actor(script=[[("move", "self", "D", "A")]]),
                _t(order=("D", "A")), _t(order=("D", "A")),
                _t(order=("D", "A"))],
        "must": [_call(2, "P0", H), _call(3, "P0", H, mgr="A")],
        "must_not": [_call(2, "P0", H, mgr="A"), _call(3, "P0", H)],
    },
    "add_elsewhere_then_back_duplicates": {
        "ops": [_actor(), ("add", "P0", "A"), ("add", "P0", "D"), _t(), _t()],
        "must": [_state((("D", ("P0", "P0")), ("A", ("P0",)), ("B", ())),
                  (("P0", 2, H, 1, None, ("D", 0)),)),
                 _call(2, "P0", H), _call(2, "P0", H)],
    },
    "remove_on_another_manager_clears_the_mark": {
        "ops": [_actor(), ("remove", "P0", "B"), ("add", "P0", "D"), _t(),
                _t()],
        "must": [_state((("D", ("P0", "P0")), ("A", ()), ("B", ())),
                  (("P0", 2, H, 1, None, ("D", 0)),)),
                 _call(2, "P0", H), _call(2, "P0", H)],
    },
    "readd_same_manager_is_a_no_op": {
        "ops": [_actor(), ("add", "P0", "D"), ("add", "P0", "D"), _t(), _t()],
        "must": [_state((("D", ("P0",)), ("A", ()), ("B", ())),
                  (("P0", 2, H, 1, None, ("D", 0)),)),
                 _call(2, "P0", H)],
    },
    "clear_and_readd_keeps_next_fire": {
        "ops": [_actor(delay=0.5), _t(), ("clear", "D"), ("add", "P0", "D"),
                ("boundary", "P0", 2e-6, ("D",))],
        "must": [_state((("D", ("P0",)), ("A", ()), ("B", ())),
                  (("P0", 2, 0.5, 1, F + 0.5, ("D", 1)),)),
                 _call(2, "P0", 0.5)],
    },
    "restamp_reads_the_delay_after_update": {
        "ops": [_actor(script=[[("set_delay", "self", 0.5)], []]), _t(), _t(),
                _t(), ("boundary", "P0", 2e-6, ("D",))],
        "must": [_call(2, "P0", H), _call(4, "P0", 0.5)],
        "must_not": [_call(3, "P0", H), _call(3, "P0", 0.5)],
    },
    "restamp_from_the_run_not_the_grid": {
        "ops": [_actor(delay=3 * F), _t(), _t(dg=0.5), _t(), _t()],
        "must": [_call(2, "P0", 3 * F)],
        "must_not": [_call(3, "P0", 3 * F), _call(4, "P0", 3 * F)],
    },
    "delay_read_at_the_call": {
        "ops": [_actor(prio=2, script=[[("set_delay", "P1", 0.25)]]),
                _actor(prio=3), _t(), _t()],
        "must": [_call(2, "P0", H), _call(2, "P1", 0.25)],
    },
    "one_shots_are_spent": {
        "ops": [_actor(delay=0.0), _actor(delay=-0.5), _t(), _t(),
                ("set_delay", "P0", H), _t(), _t()],
        "must": [_call(2, "P0", 0.0), _call(2, "P1", -0.5)],
        "must_not": [_call(1, "P1", -0.5), _call(3, "P0", H),
                     _call(4, "P0", H), _call(3, "P1", -0.5)],
    },
    "raise_aborts_and_skips_the_restamp": {
        "ops": [_actor(prio=1, script=[[("raise",)], []]),
                _actor(prio=2, script=[[], []]), _t(), _t(), _t()],
        "must": [_call(2, "P0", H), ("ticked", 2, "D", "raise:_Boom"),
                 _call(3, "P0", H), _call(3, "P1", H)],
        "must_not": [_call(2, "P1", H)],
    },
    "created_mid_tick_first_seen_next_tick": {
        "ops": [_actor(script=[[("create", "actor", "D", 0.0, None, None,
                                 True, None, [[]])]]),
                _t(), _t(), _t(), _t()],
        "must": [_call(4, "P1", 0.0)],
        "must_not": [_call(2, "P1", 0.0), _call(3, "P1", 0.0)],
    },
    "priority_and_clock_changed_mid_tick_read_at_collection": {
        "ops": [_actor(prio=2, script=[[("set_priority", "P1", 0),
                                        ("set_uses", "P1", 0)]]),
                _actor(prio=3), _t(dr=2 * F), _t(dr=2 * F), _t(dr=2 * F)],
        "must": [_call(2, "P0", H), _call(2, "P1", H), _call(3, "P1", H),
                 _call(3, "P0", H)],
    },
    "default_and_explicit_managers": {
        "ops": [("create", "base", None, F, None, None, True, None, None),
                ("create", "base", "A", F, None, None, True, None, None),
                ("create", "base", "D", F, None, None, True, None, None),
                _t(order=("D", "A")), _t(order=("D", "A"))],
        "must": [_state((("D", ("P0", "P2")), ("A", ("P1",)), ("B", ())),
                  (("P0", 2, F, 1, F + F, ("D", 0)),
                   ("P1", 2, F, 1, F + F, ("A", 0)),
                   ("P2", 2, F, 1, F + F, ("D", 0))))],
    },
    "pmp_owner_dies": {
        "ops": [("new_owner", True),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "2", "Run", False), None),
                _t(), _t(), ("drop_owner", "O0"), _t(), _t()],
        "must": [("own", 2, "D", "O0", "Run", H)],
        "must_not": [("own", 3, "D", "O0", "Run", H),
                     ("own", 4, "D", "O0", "Run", H)],
    },
    "pmp_owner_holds_its_process": {
        "ops": [("new_owner", True),
                ("create", "spy_pmp", None, H, None, None, False,
                 ("O0", "1", "Run2", True), None),
                _t(), _t(), ("drop_owner", "O0"), _t()],
        "must": [_call(2, "P0", H), ("own", 2, "D", "O0", "Run2", H),
                 _state((("D", ()), ("A", ()), ("B", ())), ())],
        "must_not": [_call(3, "P0", H)],
    },
    "pmp_owner_not_weakly_referenceable": {
        "ops": [("new_owner", False),
                ("create", "pmp", None, H, None, None, False,
                 ("O0", "1", "Run", True), None),
                _t(), _t(), ("drop_owner", "O0"), _t(), ("gc",), _t()],
        "must": [("own", 2, "D", "O0", "Run", H),
                 ("own", 3, "D", "O0", "Run", H)],
        "must_not": [("own", 4, "D", "O0", "Run", H)],
    },
    "pmp_empty_and_missing_methods": {
        "ops": [("new_owner", True),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "1", "", False), None),
                ("create", "pmp", None, H, None, None, True,
                 (None, "2", "Run", False), None),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "2", "missing", False), None),
                _t(), _t(), ("set_function", "P2", "O0", "", "2"), _t(),
                ("set_function", "P2", "O0", "Run", "2"), _t()],
        "must": [("ticked", 2, "D", "raise:AttributeError"),
                 ("ticked", 3, "D", "raise:AttributeError"),
                 ("own", 4, "D", "O0", "Run", H)],
    },
    "dropped_cycle_runs_until_collected": {
        "ops": [("create", "cyclic", None, H, None, None, True, None,
                 [[], [], []]),
                _t(), _t(), ("drop", "P0"), _t(), ("gc",), _t()],
        "must": [_call(2, "P0", H),
                 _state((("D", ("P0",)), ("A", ()), ("B", ())),
                        (("P0", 2, H, 1, 2 * F + H, ("D", 0)),)),
                 _call(3, "P0", H),
                 _state((("D", ()), ("A", ()), ("B", ())), ())],
        "must_not": [_call(4, "P0", H)],
    },
    "noweak_owner_cycle_lives_until_collected": {
        "ops": [("new_owner", False),
                ("create", "pmp", None, H, None, None, False,
                 ("O0", "2", "Run", True), None),
                _t(), _t(), ("drop_owner", "O0"), ("gc",), _t()],
        "must": [("own", 2, "D", "O0", "Run", H),
                 _state((("D", ("P0",)), ("A", ()), ("B", ())),
                        (("P0", 2, H, 1, 2 * F + H, ("D", 0)),),
                        (), ("O0",)),
                 _state((("D", ()), ("A", ()), ("B", ())), ())],
        "must_not": [("own", 3, "D", "O0", "Run", H)],
    },
    "gc_mode_forgets_a_dropped_cycle": {
        "gc_mode": True,
        "ops": [_actor(prio=2, script=[[("drop", "P1")], [], []]),
                ("create", "cyclic", None, H, 3, None, True, None,
                 [[], [], []]),
                _t(), _t(), _t()],
        "must": [_call(2, "P0", H),
                 ("act", ("drop", "P1"), "P1"),
                 _state((("D", ("P0",)), ("A", ()), ("B", ())),
                        (("P0", 2, H, 1, 2 * F + H, ("D", 0)),)),
                 _call(3, "P0", H)],
        # Dropped by P0 at tick 2, P1 still runs that tick (S10), silently:
        # the gc mode forgets what the run drops.
        "must_not": [_call(2, "P1", H), _call(3, "P1", H)],
    },
    "pmp_method_rebound_after_set_function": {
        # F3: PythonMethodProcess.Update looks the method up at each call,
        # so a method replaced on the instance after SetFunction is the one
        # called (a C Update caching the bound method would still call Run).
        "ops": [("new_owner", True),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "2", "Run", False), None),
                _t(), _t(), ("rebind", "O0", "Run"), _t()],
        "must": [("own", 2, "D", "O0", "Run", H),
                 ("act", ("rebind", "O0", "Run"), True),
                 ("own", 3, "D", "O0", "rebound:Run", H)],
        "must_not": [("own", 3, "D", "O0", "Run", H)],
    },
    "update_overridden_on_the_instance_after_add": {
        # F3: the manager calls proc.Update by attribute each time, so an
        # Update put on the instance after Add wins over the class's (an
        # Actor's override and a PythonMethodProcess's C Update alike).
        "ops": [_actor(script=[[], []]),
                ("new_owner", True),
                ("create", "pmp", None, H, 3, None, True,
                 ("O0", "2", "Run", False), None),
                _t(), _t(), ("override_update", "P0"),
                ("override_update", "P1"), _t()],
        "must": [_call(2, "P0", H), ("own", 2, "D", "O0", "Run", H),
                 ("inst", 3, "D", "P0", H), ("inst", 3, "D", "P1", H)],
        "must_not": [_call(3, "P0", H), ("own", 3, "D", "O0", "Run", H)],
    },
    "owner_method_raises": {
        # F3 / S11: an owner method's exception leaves PythonMethodProcess.
        # Update and the tick; the rest of the tick is skipped and the
        # raiser, not restamped, runs again next tick.
        "ops": [("new_owner", True, [[("raise",)], []]),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "2", "Run", False), None),
                _actor(prio=3), _t(), _t(), _t()],
        "must": [("own", 2, "D", "O0", "Run", H),
                 ("ticked", 2, "D", "raise:_Boom"),
                 ("own", 3, "D", "O0", "Run", H), _call(3, "P1", H),
                 ("ticked", 3, "D", "ok")],
        "must_not": [_call(2, "P1", H)],
    },
    "set_function_name_through_str": {
        # F3: the one-arg SetFunction str()s a non-str name.
        "ops": [("new_owner", True),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "s", "Run2", False), None),
                _t(), _t()],
        "must": [("own", 2, "D", "O0", "Run2", H)],
    },
    "refcounts_count_only_the_runs_holds": {
        # F1: after each op, a held object's references beyond the run's
        # own hold: P0 is also in its owner's list, P1 refers to itself,
        # O0 is held strongly by P0 (it cannot be weakly referenced), P2 is
        # held by nothing else, though two managers list it. The managers
        # add nothing: their entries are weak.
        "ops": [("new_owner", False),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "2", "Run", True), None),
                ("create", "cyclic", "A", H, None, None, True, None,
                 [[], []]),
                _actor(mgr="B", script=[[], []]), ("add", "P2", "D"),
                _t(order=("D", "A", "B")), _t(order=("D", "A", "B"))],
        "must": [("refs", (("P0", 1), ("P1", 1), ("P2", 0)), (("O0", 1),)),
                 ("own", 2, "D", "O0", "Run", H), ("call", 2, "D", "P2", H),
                 ("call", 2, "A", "P1", H),
                 ("refs", (("P0", 1), ("P1", 1), ("P2", 0)), (("O0", 1),))],
        # P2 is in D and B with ONE _next_fire (S12): D's run restamps it,
        # so B's tick, right after, does not find it due.
        "must_not": [("call", 2, "B", "P2", H)],
    },
    "pmp_owner_held_through_an_unbound_method": {
        # 8b.3 review Minor 2: PythonMethodProcess.Update holds the resolved
        # owner for the whole call (the Python body's `instance` local). The
        # rebound Run is a plain function on the instance, which does not
        # hold the owner; it drops the run's (last strong) hold on O0, and
        # O0 is still alive until it returns, then freed.
        "ops": [("new_owner", True, [[("drop_owner", "O0"), ("alive",)]]),
                ("create", "pmp", None, H, None, None, True,
                 ("O0", "2", "Run", False), None),
                ("rebind", "O0", "Run"), _t(), _t()],
        "must": [("own", 2, "D", "O0", "rebound:Run", H),
                 ("act", ("drop_owner", "O0"), True),
                 ("act", ("alive",), ("O0",)),
                 _state((("D", ("P0",)), ("A", ()), ("B", ())),
                        (("P0", 2, H, 1, 2 * F + H, ("D", 0)),), (), ())],
    },
    "owner_method_acts_mid_tick": {
        "ops": [("new_owner", True, [[("remove", "P1", "D"),
                                      ("set_delay", "self", 0.25)]]),
                ("create", "pmp", None, H, 2, None, True,
                 ("O0", "2", "Run", True), None),
                _actor(prio=3), _t(), _t(), _t()],
        "must": [("own", 2, "D", "O0", "Run", H), _call(2, "P1", H)],
        "must_not": [_call(3, "P1", H)],
    },
}


if __name__ == "__main__":
    sys.exit(main())
