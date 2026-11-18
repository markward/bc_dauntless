"""The proximity pass differential harness (native App layer Stage 8, Task 8c.1).

``run(seed, impl)`` drives one seeded, re-entrant op sequence through a
proximity pass and returns its TRACE; ``run_case(name, impl)`` does the same
for a named, deterministic case (:data:`CASES`). ``impl`` names an entry of
:data:`IMPLS`:

* ``"live"``: engine/appc/proximity_table.py as it runs today, through
  ``planet.evaluate_proximity_checks`` (loop.py's call);
* ``"oracle"``: the frozen copy (tests/helpers/proximity_pass_oracle.py), its
  own epoch and table. While it runs, ``proximity_table.touch`` and
  ``retrigger`` -- the two calls the engine's ProximityCheck /
  ProximityManager / forget_deleted make into the pass -- are routed to the
  oracle's;
* ``"touching"`` (8c.2): the oracle where every SET door touches too --
  ``proximity_table.touch_sets`` (the `_SetDict` writes, the `_sets` setter,
  a set's `_proximity_manager` written) is routed to the oracle's touch, and
  a manager swap touches at a pass's start. Live must equal it row for row;
* ``"reference"``: the oracle's ``_reference_pass``, the old pass (every set,
  every registered check, its own ``Evaluate``). It has no table, so it is
  compared on the SDK-visible rows only (:func:`sdk_view`), and only in the
  ``ref_safe`` mode: a handler there never writes, in place, the set dict
  the pass began on, which the old pass (iterating that dict) cannot
  survive.

Spec: docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
proximity-design.md sections 2.4 (P1-P5), 3.3 (the doors) and 4.

THE TRACE, as plain values, never the objects themselves (objects are named
by creation order: ``M0`` / ``M1`` managers, ``S0`` sets, ``B0`` bodies,
``C0`` checks, ``H0`` event handlers, ``D0`` conditions; never ``id()``):

* ``("op", name, args...)`` for each top-level op, ``("act", name,
  args...)`` for each action a handler takes (args as labels);
* ``("tick", n)`` then ``("passed",)`` or ``("raise", type)`` per pass;
* ``("fire", check, object, event type, destination)`` for every
  ProximityEvent the engine posts (``App.g_kEventManager.AddEvent``, the
  instance-patched form today's pass already honours);
* table mechanics, from the table impls only: ``("build", levels, rows)``
  for each ``_build`` (the sets with their check counts, and every row as
  (check, object or ``WHOLE``, explicit anchor, want byte)); ``("report",
  start, rows)`` for each report (the oracle's ``_Table.report``, live's C
  pass through its observer); ``("run", check, object)`` then
  ``("ran", result)`` for each ``_run``; ``("finish", check, object)`` for
  each ``_finish_old_way``;
* ``("AUDIT", where, kind)`` when the audit (below) fails;
* after every top-level op, ``("state", current manager, managers, checks,
  bodies)``: each manager's sets in dict order with their registered
  (check, anchor) lists (a set with no manager reads as an empty list: the
  reference creates managers lazily, the table pass all at once), each
  check's radius, anchor and watch list, each body's set, delete flag and
  location;
* ``("alive", labels)`` at each ``gc`` op: after ``gc.collect()``, the
  objects the run has DROPPED that are still alive (LIFETIME: a table that
  keeps a dropped set, check or body alive longer, or frees it earlier,
  shows here);
* at the end, ``("end", labels)``: after the run deletes every set, removes
  every check, releases every body, drops the table and collects, every
  object it made that is still alive. Today: none (:data:`EMPTY_END`).

THE AUDIT (spec section 3.3, "The len part of _key"; risk 2), test-only.
Before every pass, and after every ``_run`` that may have run a handler
without moving the epoch, if the impl has a table it would reuse
(``fresh_table``: today, one ``touch`` has not dropped), the run checks
that table against the FROZEN code:

* the key: the frozen ``_key`` of the current sets (read without creating
  a manager; a missing one reads as a change) against the frozen ``_key``
  of the levels the table was built from (recorded at the build, so the
  impl's own key, or its absence after 8c.2, does not matter). ``kind`` is
  ``"len"`` when only a check list's length changed (an append that
  skipped ``touch``: today's own guard), else ``"ids"`` (a set, a list or
  the order changed);
* the content, when the key agrees: the table must equal the one the
  frozen ``_build`` makes from the same levels now (every row, slot, r2
  and want byte); else ``kind`` is ``"rows"`` (a check-list, radius or
  anchor change that skipped ``touch``, or a ``retrigger`` that did not
  patch).

A flagged kind that the impl's ``covers`` names is a failure, a door that
missed the epoch, and adds an ``("AUDIT", where, kind)`` row. The frozen
oracle covers ``("len", "rows")``: it has no set doors, and its key catches
what they would. Live and ``touching`` cover ``("len", "ids", "rows")``
(8c.2: every set door touches, and live keys nothing per tick).
``audit_covers`` overrides it for the control tests, which prove the audit
flags every set door the frozen pass leaves to its key.

8c.2'S COMPARISON (controller ruling; 8c.1 review M2). A set door that
touches mid-pass makes live finish the old way where the frozen pass
carries on from its table, so live's mechanics rows and ``alive`` rows (a
table dropped earlier frees a deleted set earlier) differ from the frozen
oracle's by design. Live is compared row for row with ``touching``, and
with the frozen oracle on :func:`sdk_view` only; ``touching`` and the frozen
oracle agree on :func:`sdk_view` (touching on a set door changes no fire).

8c.3: LIVE'S PASS IS C. The table mechanics are logged by wrapping module
attributes (``_build``, ``_run``, ``_finish_old_way``; the oracle's
``_Table.report``). Live's loop (``_h.proximity_pass``) calls the callables
registered once (``proximity_table.install_pass``), so live re-registers
them after wrapping, and logs each report through the pass's test-only
observer (``install_pass(observe=...)``); its uninstall registers the real
ones again. Live's audit reads C's held table through
``proximity_table.reusable_table()`` and the epoch through
``proximity_table.epoch()`` (both C's), and the fuzz asserts that the audit
really checked (``audit:checked`` > 0; 8c.1 review M1).

DETERMINISM (our design, so a difference is never harness noise): by
default automatic gc is off for a run (``gc.collect`` happens only at the
``gc`` op), the heap that existed before a run is frozen for its length,
and every choice, in a handler or not, draws from the seed's one RNG in
call order. THE GC MODE (``gc_mode=True``) turns automatic gc on at a low
threshold: cyclic bodies the run dropped die wherever a collection lands
(mid-pass included). Nothing the run makes has a ``__del__`` that a
collection can run (a condition's ``__del__`` runs at its drop, by
refcount), so the trace cannot depend on where collections run;
``test_gc_mode_trace_does_not_depend_on_when_collections_run`` proves it.

Every run leaves nothing behind: ``App.g_kSetManager`` (re-registered),
``AddEvent``, both modules' tables and patches, and gc's state are
restored.
"""
from __future__ import annotations

import gc
import random
import weakref
from collections import Counter

import App
from engine.appc import objects as _objects
from engine.appc import planet, proximity_table
from engine.appc.ai import ProximityCheck_Create, ProximityEvent
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass
from engine.appc.sets import (SetClass_Create, SetManager,
                              register_current_manager)
from engine.appc.ships import ShipClass
from tests.helpers import proximity_pass_oracle as oracle

_DEFAULT_OPS = 200
GC_THRESHOLD = (5, 2, 2)
_ACTION_BUDGET = 400
_MAX_DEPTH = 3
_LIMITS = {"sets": 9, "bodies": 22, "checks": 16}

EMPTY_END = ("end", ())

#: Rows the reference pass makes too (the SDK-visible ones).
SDK_KINDS = frozenset(("op", "act", "tick", "passed", "raise", "fire",
                       "state", "teardown", "end"))


#: The frozen _key and _build, captured before any run wraps the oracle's.
_FROZEN_KEY = oracle._key
_FROZEN_BUILD = oracle._build


def _rows(t, whole):
    """A table's content, comparable across the two modules' tables (their
    _WHOLE_CHECK sentinels differ). ids are fine here: both tables are
    read at the same moment, and none of this reaches the trace."""
    return (tuple((id(t.checks[k]), "W" if t.objs[k] is whole
                   else id(t.objs[k]), id(t.anchor_args[k]), t.where[k])
                  for k in range(len(t.checks))),
            tuple(t.anchors), tuple(t.objects), tuple(t.r2), bytes(t.want))


class _Boom(Exception):
    """A handler's raise."""


def _label(o):
    if o is None:
        return None
    d = getattr(o, "__dict__", None)
    if d is not None and "_pp_label" in d:
        return d["_pp_label"]
    return "?" + type(o).__name__


class _Own(ObjectClass):
    """Answers GetWorldLocation itself (a class override): the store cannot
    test it, so its rows are _ALWAYS."""

    def __init__(self, xyz):
        super().__init__()
        self._own = list(xyz)

    def GetWorldLocation(self):
        return TGPoint3(*self._own)


class _Loc:
    """An instance-level GetWorldLocation (``"GetWorldLocation" in
    __dict__``): location_is_stored's other branch."""

    def __init__(self, xyz):
        self.xyz = list(xyz)

    def __call__(self):
        return TGPoint3(*self.xyz)


class _Handler:
    """A check's event handler (ProximityCheck_Create's second argument):
    the destination of its events."""


class _Cond:
    """ConditionInRange's lifetime pattern: holds its check and calls
    RemoveAndDelete from ``__del__``. Held only by the run, so it dies at
    its drop (refcount), never at a collection."""

    def __init__(self, check):
        self.check = check

    def __del__(self):
        self.check.RemoveAndDelete()


# -- the implementations -----------------------------------------------------

class _TableImpl:
    """A table pass: its mechanics are logged by wrapping the module's
    ``_build`` / ``_run`` / ``_finish_old_way`` and ``_Table.report``."""

    mod = None
    covers = ("len", "rows")

    @property
    def whole(self):
        return self.mod._WHOLE_CHECK

    def __init__(self, world):
        self.w = world
        self._saved = []

    def _patch(self, owner, name, value):
        self._saved.append((owner, name, owner.__dict__[name]))
        setattr(owner, name, value)

    def install(self):
        mod, w = self.mod, self.w
        real_build, real_run = mod._build, mod._run
        real_finish = mod._finish_old_way
        whole = mod._WHOLE_CHECK

        def obj_label(o):
            return "WHOLE" if o is whole else _label(o)

        def build(levels, key):
            t = real_build(levels, key)
            # The frozen key of what it was built from, for the audit (by
            # id: _Table has no weakref slot, and holding it would change
            # its lifetime; a newer table with a reused id overwrites).
            w.built_keys[id(t)] = _FROZEN_KEY(levels)
            w.row(("build",
                   tuple((_label(s), None if c is None else len(c))
                         for s, c in levels),
                   tuple((_label(t.checks[k]), obj_label(t.objs[k]),
                          _label(t.anchor_args[k]), t.want[k])
                         for k in range(len(t.checks)))))
            w.stats.hit("build")
            return t

        def log_report(start, out):
            w.row(("report", start, tuple(out)))
            if start:
                w.stats.hit("report:rerun")

        def run(t, k):
            check, o = t.checks[k], t.objs[k]
            w.row(("run", _label(check), obj_label(o)))
            if o is whole:
                w.stats.hit("run:whole")
            elif not mod.location_is_stored(o):
                w.stats.hit("run:always_object")
            epoch = self.epoch()
            r = real_run(t, k)
            w.row(("ran", bool(r)))
            # A row that ran no handler changed nothing to audit.
            if r and self.epoch() == epoch:
                w.audit("run")
            return r

        def finish(t, k):
            w.row(("finish", _label(t.checks[k]), obj_label(t.objs[k])))
            w.stats.hit("finish")
            if k + 1 < len(t.where) and t.where[k + 1] == t.where[k]:
                w.stats.hit("finish:mid_check")
            return real_finish(t, k)

        self._patch(mod, "_build", build)
        self._patch(mod, "_run", run)
        self._patch(mod, "_finish_old_way", finish)
        self._hook_reports(log_report)
        mod.reset()

    def _hook_reports(self, log):
        """Log each report: here by wrapping the oracle's ``_Table.report``
        (its pass is Python)."""
        real_report = self.mod._Table.report

        def report(t, start):
            out = real_report(t, start)
            log(start, out)
            return out
        self._patch(self.mod._Table, "report", report)

    def uninstall(self):
        while self._saved:
            owner, name, value = self._saved.pop()
            setattr(owner, name, value)
        self.mod.reset()

    def fresh_table(self):
        """The table the next pass reuses if its key agrees: today, any
        table ``touch`` has not dropped."""
        return self.mod._table

    def epoch(self):
        return self.mod._epoch


class _Live(_TableImpl):
    mod = proximity_table
    # 8c.2: every set door touches, and the pass keys nothing per tick, so
    # the audit's "ids" kind (the frozen key changed with no touch) is a
    # missed door here too.
    covers = ("len", "ids", "rows")

    def _hook_reports(self, log):
        """8c.3: the pass loop is C (``_h.proximity_pass``) and calls the
        callables registered once, so re-register them now that ``_run``
        and ``_finish_old_way`` are wrapped (``_build`` is reached through
        ``_build_pass`` -> ``_rebuild`` by name), with the reports logged
        through the C pass's test-only observer (8c.1 review M1)."""
        proximity_table.install_pass(observe=log)

    def uninstall(self):
        super().uninstall()
        proximity_table.install_pass()

    def run_pass(self):
        planet.evaluate_proximity_checks()

    def fresh_table(self):
        """The table the next pass reuses (8c.2: no door since its build,
        and the same manager set dict)."""
        return proximity_table.reusable_table()

    def epoch(self):
        return proximity_table.epoch()


class _Oracle(_TableImpl):
    mod = oracle

    def install(self):
        # The engine's calls into the pass land on the oracle's epoch/table.
        self._patch(proximity_table, "touch", oracle.touch)
        self._patch(proximity_table, "retrigger", oracle.retrigger)
        super().install()

    def uninstall(self):
        super().uninstall()
        proximity_table.reset()

    def run_pass(self):
        oracle.evaluate()


class _Touching(_Oracle):
    """The frozen oracle where every SET door touches too (8c.1 review M2):
    the `_SetDict` writes, the `_sets` setter and the `_proximity_manager`
    writes (``proximity_table.touch_sets``) and the manager swap, seen at a
    pass's start (it is not a write) as live sees it. Its key stays, so it
    rebuilds wherever the frozen pass did as well.

    It is what live should be, row for row (mechanics and lifetime
    included): a set door mid-pass makes both finish the old way where the
    frozen pass carried on from its table. Its SDK rows equal the frozen
    pass's (the M2 proof: touching on a set door changes no fire)."""

    covers = ("len", "ids", "rows")

    def install(self):
        real_touch = oracle.touch
        self.built_from = None

        def touch():
            real_touch()
            self.built_from = None
        self._touch = touch
        super().install()
        # After _Oracle's own routing, which points touch at the original.
        self._patch(proximity_table, "touch", touch)
        self._patch(proximity_table, "touch_sets", touch)
        self._patch(oracle, "touch", touch)
        logged = oracle._build

        def build(levels, key):
            t = logged(levels, key)
            # Read after _levels (inside evaluate): the dict this table is of.
            self.built_from = App.g_kSetManager._sets
            return t
        self._patch(oracle, "_build", build)

    def uninstall(self):
        super().uninstall()
        self.built_from = None

    def _swapped(self):
        return (self.built_from is not None
                and App.g_kSetManager._sets is not self.built_from)

    def run_pass(self):
        if self._swapped():
            self._touch()       # the manager swap door
        oracle.evaluate()

    def fresh_table(self):
        return None if self._swapped() else oracle._table


class _Reference:
    covers = ()
    whole = None

    def __init__(self, world):
        self.w = world

    def install(self):
        proximity_table.reset()

    def uninstall(self):
        proximity_table.reset()

    def run_pass(self):
        oracle._reference_pass()

    def fresh_table(self):
        return None

    def epoch(self):
        return 0


IMPLS = {"live": _Live, "oracle": _Oracle, "touching": _Touching,
         "reference": _Reference}


# -- coverage ----------------------------------------------------------------

class Stats:
    def __init__(self):
        self.counts = Counter()
        #: (where, kind, last op) for each audit failure.
        self.audit_failures = []

    def hit(self, key):
        self.counts[key] += 1


#: What the default fuzz must reach a few times (test_seeded_fuzz_covers_...).
COVERAGE_KEYS = (
    "op:pass", "op:new_set", "op:del_set", "op:dict_write", "op:assign_sets",
    "op:swap_mgr", "op:first_pm", "op:new_body", "op:move_body",
    "op:move_set", "op:delete_body", "op:forget_deleted", "op:delete_me",
    "op:new_check", "op:watch_add", "op:watch_remove", "op:radius",
    "op:anchor", "op:rearm", "op:register", "op:remove_delete",
    "op:check_proximity", "op:drop", "op:gc",
    "act:new_set", "act:del_set", "act:dict_write", "act:assign_sets",
    "act:swap_mgr", "act:first_pm", "act:new_body", "act:move_body",
    "act:move_set", "act:delete_body", "act:forget_deleted",
    "act:delete_me", "act:new_check", "act:watch_add", "act:watch_remove",
    "act:radius", "act:anchor", "act:rearm", "act:register",
    "act:remove_delete", "act:check_proximity", "act:drop", "act:gc",
    "act:raise", "act:handler_rearm",
    "fire", "fire:nested", "raise:pass", "build", "report:rerun", "finish",
    "finish:mid_check", "run:whole", "run:always_object", "audit:checked",
    "audit:checked_mid_pass", "audit:rows_checked", "drop:cond_mid_pass",
    "dict:__setitem__", "dict:__delitem__", "dict:pop", "dict:popitem", "dict:clear",
    "dict:update", "dict:setdefault", "dict:__ior__", "set:DeleteSet",
    "set:RemoveSet", "set:overwrite", "alive:dropped_still_alive",
)

GC_COVERAGE_KEYS = ("gc:auto_collect_in_pass",)


# -- the world ---------------------------------------------------------------

class _World:
    def __init__(self, impl_name, rng, stats, ref_safe=False,
                 audit_covers=None):
        self.rng = rng
        self.stats = stats
        self.ref_safe = ref_safe
        self.trace = []
        self.impl = IMPLS[impl_name](self)
        self.covers = (self.impl.covers if audit_covers is None
                       else tuple(audit_covers))
        self.mgrs, self.sets, self.bodies = [], [], []
        self.checks, self.conds = [], []
        self.made = []          # (label, weakref) for everything made
        self.dropped = []       # (label, weakref) for what the run let go
        self.counters = Counter()
        self.depth = 0
        self.in_pass = False
        self.budget = _ACTION_BUDGET
        self.tick_n = 0
        self.top_ops, self.inside_ops = _TOP, _INSIDE
        self.handlers = []
        self.on_fire = None     # a named case's own handler
        self.audit_failures = []
        self.built_keys = {}
        self.last_op = None
        self.pass_dict = None

    # -- rows and labels ---------------------------------------------------
    def row(self, r):
        self.trace.append(r)

    def name(self, o, prefix):
        n = self.counters[prefix]
        self.counters[prefix] += 1
        lab = "%s%d" % (prefix, n)
        o.__dict__["_pp_label"] = lab
        self.made.append((lab, weakref.ref(o)))
        return o

    # -- the audit ---------------------------------------------------------
    def peek_levels(self):
        """Today's _levels over the current sets, WITHOUT creating a
        manager: None when one is missing (the pass would create it, so
        the key changes)."""
        out = []
        for s in list(App.g_kSetManager._sets.values()):
            if hasattr(s, "GetProximityManager"):
                pm = s.__dict__.get("_proximity_manager")
                if pm is None:
                    return None
                out.append((s, getattr(pm, "_proximity_checks", ())))
            else:
                out.append((s, None))
        return out

    def audit(self, where):
        """The key audit, then (key unchanged) the content audit: the table
        the pass reuses must be the table the frozen _build makes now."""
        t = self.impl.fresh_table()
        if t is None:
            return
        self.stats.hit("audit:checked")
        if self.in_pass:
            self.stats.hit("audit:checked_mid_pass")
        levels = self.peek_levels()
        old = self.built_keys[id(t)]
        new = None if levels is None else _FROZEN_KEY(levels)
        if new != old:
            if new is not None and len(new) == len(old) and all(
                    a[0] == b[0] and a[1] == b[1] for a, b in zip(old, new)):
                kind = "len"
            else:
                kind = "ids"
        else:
            self.stats.hit("audit:rows_checked")
            fresh = _FROZEN_BUILD(levels, old)
            if _rows(t, self.impl.whole) == _rows(fresh, oracle._WHOLE_CHECK):
                return
            kind = "rows"
        if kind in self.covers:
            self.row(("AUDIT", where, kind))
            self.audit_failures.append((where, kind, self.last_op))

    # -- live views --------------------------------------------------------
    def current(self):
        return App.g_kSetManager

    def live_bodies(self):
        return [b for b in self.bodies if not b.__dict__.get("_deleted")]

    def set_names(self, m):
        return list(m._sets)

    def pick(self, seq):
        return seq[self.rng.randrange(len(seq))] if seq else None

    def xyz(self, near=None):
        rng = self.rng
        if near is not None and rng.random() < 0.6:
            p = near.GetWorldLocation()
            return tuple(c + rng.uniform(-25, 25) for c in (p.x, p.y, p.z))
        return tuple(rng.uniform(-35, 35) for _ in range(3))

    # -- the event manager -------------------------------------------------
    def add_event(self, evt):
        if not isinstance(evt, ProximityEvent):
            return          # set broadcasts: not this differential's
        c, o = evt.GetProximityCheck(), evt.GetObject()
        self.row(("fire", _label(c), _label(o), evt.GetEventType(),
                  _label(evt.GetDestination())))
        self.stats.hit("fire")
        if self.depth:
            self.stats.hit("fire:nested")
        if self.on_fire is not None:
            self.on_fire(self, c, o)
            return
        if self.budget <= 0 or self.depth >= _MAX_DEPTH:
            return
        self.depth += 1
        try:
            rng = self.rng
            tt = c.GetTriggerType(o)
            if tt in (0, 1) and rng.random() < 0.5:
                # ConditionInRange.ProximityEvent's re-arm.
                self.row(("act", "handler_rearm", _label(c), _label(o),
                          1 - tt))
                self.stats.hit("act:handler_rearm")
                c.SetTriggerType(o, 1 - tt)
            for _ in range(rng.choice((0, 1, 1, 1, 2, 2))):
                if self.budget <= 0:
                    break
                self.budget -= 1
                self.do(self.inside_ops, inside=True)
        finally:
            self.depth -= 1

    # -- ops ---------------------------------------------------------------
    def do(self, table, inside):
        names, weights = table
        name = self.rng.choices(names, weights)[0]
        self.last_op = name
        if inside:
            getattr(self, "op_" + name)(inside)
            return
        try:
            getattr(self, "op_" + name)(inside)
        except _Boom:
            # A handler a top-level op ran (CheckProximity) raised.
            self.row(("raise", "_Boom"))
            self.stats.hit("raise:op")

    def log(self, inside, name, *args):
        self.row(("act" if inside else "op", name) + args)
        self.stats.hit(("act:" if inside else "op:") + name)

    def _writes_current_dict(self, inside, m):
        """ref_safe: the old pass iterates the dict that was current when
        it began, so a handler must not write that dict in place (a swap
        or an assignment since does not make it safe)."""
        return self.ref_safe and inside and self.in_pass \
            and m._sets is self.pass_dict

    def op_pass(self, inside):
        rng = self.rng
        for b in self.live_bodies():
            if rng.random() < 0.3:
                self.move(b, self.xyz(near=b))
        self.tick_n += 1
        self.row(("tick", self.tick_n))
        self.stats.hit("op:pass")
        self.audit("pre")
        self.pass_dict = self.current()._sets
        self.in_pass = True
        try:
            self.impl.run_pass()
            self.row(("passed",))
        except Exception as e:      # noqa: BLE001 -- a handler's raise
            self.row(("raise", type(e).__name__))
            self.stats.hit("raise:pass")
        finally:
            self.in_pass = False
            self.pass_dict = None

    def op_new_set(self, inside):
        if len(self.sets) >= _LIMITS["sets"]:
            return
        m = self.pick(self.mgrs)
        if self._writes_current_dict(inside, m):
            return
        names = self.set_names(m)
        if names and self.rng.random() < 0.2:
            name = self.pick(names)
            self.stats.hit("set:overwrite")
        else:
            name = "N%d" % self.counters["name"]
            self.counters["name"] += 1
        s = self.name(SetClass_Create(), "S")
        self.sets.append(s)
        self.log(inside, "new_set", _label(m), name, _label(s))
        m.AddSet(s, name)

    def op_del_set(self, inside):
        m = self.pick(self.mgrs)
        names = self.set_names(m)
        if not names or self._writes_current_dict(inside, m):
            return
        name = self.pick(names)
        how = self.rng.choice(("DeleteSet", "RemoveSet"))
        self.log(inside, "del_set", _label(m), name, how)
        self.stats.hit("set:" + how)
        getattr(m, how)(name)

    def op_dict_write(self, inside):
        """Every _SetDict write (spec 3.3 door i), on either manager."""
        rng = self.rng
        m = self.pick(self.mgrs)
        if self._writes_current_dict(inside, m):
            return
        d = m._sets
        names = list(d)
        sets = self.sets
        how = rng.choice(("__setitem__", "__delitem__", "pop", "popitem",
                          "clear", "update", "setdefault", "__ior__"))
        if how in ("__delitem__", "pop", "popitem") and not names:
            return
        if how == "clear" and rng.random() < 0.7:
            return          # rare: it empties a whole manager
        if how in ("__setitem__", "update", "setdefault", "__ior__") \
                and not sets:
            return
        new = "N%d" % self.counters["name"]
        self.counters["name"] += 1
        key = self.pick(names) if names and rng.random() < 0.3 else new
        s = self.pick(sets) if sets else None
        self.log(inside, "dict_write", _label(m), how, key, _label(s))
        self.stats.hit("dict:" + how)
        if how == "__setitem__":
            d[key] = s
        elif how == "__delitem__":
            del d[self.pick(names)]
        elif how == "pop":
            d.pop(self.pick(names))
        elif how == "popitem":
            d.popitem()
        elif how == "clear":
            d.clear()
        elif how == "update":
            d.update({key: s})
        elif how == "setdefault":
            d.setdefault(key, s)
        else:
            d |= {key: s}

    def op_assign_sets(self, inside):
        """The SetManager._sets setter: a whole new dict, reordered."""
        rng = self.rng
        m = self.pick(self.mgrs)
        items = list(m._sets.items())
        rng.shuffle(items)
        if items and rng.random() < 0.3:
            items.pop()
        self.log(inside, "assign_sets", _label(m),
                 tuple((k, _label(v)) for k, v in items))
        m._sets = dict(items)

    def op_swap_mgr(self, inside):
        """App.g_kSetManager replaced (a reset, a test)."""
        cur = self.current()
        other = self.mgrs[1] if cur is self.mgrs[0] else self.mgrs[0]
        self.log(inside, "swap_mgr", _label(other))
        App.g_kSetManager = other

    def op_first_pm(self, inside):
        """A set's first GetProximityManager (door ii). Only a set outside
        the current dict: the reference pass creates those lazily."""
        cur = set(map(id, self.current()._sets.values()))
        cands = [s for s in self.sets if id(s) not in cur
                 and s.__dict__.get("_proximity_manager") is None]
        s = self.pick(cands)
        if s is None:
            return
        self.log(inside, "first_pm", _label(s))
        s.GetProximityManager()

    def new_body_in(self, s, kind, xyz):
        if kind == "own":
            b = _Own(xyz)
        elif kind == "ship":
            b = ShipClass()
            b.SetTranslateXYZ(*xyz)
        else:
            b = ObjectClass()
            b.SetTranslateXYZ(*xyz)
            if kind == "inst":
                b.GetWorldLocation = _Loc(xyz)
            elif kind == "cyclic":
                b.__dict__["_pp_cycle"] = b
        self.name(b, "B")
        b.__dict__["_pp_kind"] = kind
        self.bodies.append(b)
        if s is not None:
            s.AddObjectToSet(b, _label(b))
        return b

    def op_new_body(self, inside):
        if len(self.bodies) >= _LIMITS["bodies"]:
            return
        rng = self.rng
        kind = rng.choice(("stored", "stored", "stored", "stored", "own",
                           "inst", "cyclic", "ship"))
        s = self.pick(self.sets) if rng.random() < 0.9 else None
        xyz = self.xyz(near=self.pick(self.live_bodies()))
        self.log(inside, "new_body", kind, _label(s), xyz)
        self.new_body_in(s, kind, xyz)

    def move(self, b, xyz):
        if isinstance(b, _Own):
            b._own = list(xyz)
        elif "GetWorldLocation" in b.__dict__:
            b.GetWorldLocation.xyz = list(xyz)
        else:
            b.SetTranslateXYZ(*xyz)

    def op_move_body(self, inside):
        b = self.pick(self.live_bodies())
        if b is None:
            return
        near = self.pick([c for c in self.checks if c._anchor is not None])
        xyz = self.xyz(near=near._anchor if near is not None
                       and hasattr(near._anchor, "GetWorldLocation") else b)
        self.log(inside, "move_body", _label(b), xyz)
        self.move(b, xyz)

    def op_move_set(self, inside):
        """Out of its set, and into another or none (the same-set gate)."""
        b = self.pick([b for b in self.live_bodies()
                       if b.GetContainingSet() is not None])
        if b is None:
            return
        to = self.pick(self.sets) if self.rng.random() < 0.8 else None
        self.log(inside, "move_set", _label(b), _label(to))
        b.GetContainingSet().RemoveObjectFromSet(_label(b))
        if to is not None:
            to.AddObjectToSet(b, _label(b))

    def op_delete_body(self, inside):
        b = self.pick([b for b in self.live_bodies()
                       if b.GetContainingSet() is not None])
        if b is None:
            return
        self.log(inside, "delete_body", _label(b))
        b.GetContainingSet().DeleteObjectFromSet(_label(b))

    def op_forget_deleted(self, inside):
        b = self.pick(self.live_bodies())
        if b is None:
            return
        self.log(inside, "forget_deleted", _label(b))
        planet.forget_deleted(b)

    def op_delete_me(self, inside):
        b = self.pick(self.live_bodies())
        if b is None:
            return
        flag = self.rng.choice((1, 1, 0))
        self.log(inside, "delete_me", _label(b), flag)
        b.SetDeleteMe(flag)

    def _watch(self, c, b, tt):
        if tt is None:
            c.AddObjectToCheckList(b)
        else:
            c.AddObjectToCheckList(b, tt)

    def op_new_check(self, inside):
        if len(self.checks) >= _LIMITS["checks"]:
            return
        rng = self.rng
        s = self.pick(self.sets)
        if s is None:
            return
        etype = 700 + self.counters["C"]
        handler = None
        if rng.random() < 0.2:
            handler = self.name(_Handler(), "H")
            self.handlers.append(handler)   # the run holds its handlers
        c = self.name(ProximityCheck_Create(etype, handler), "C")
        radius = rng.uniform(5.0, 60.0)
        way = rng.choice(("attach", "attach", "attach", "anchorless",
                          "explicit", "explicit_none"))
        mine = [b for b in self.live_bodies() if b.GetContainingSet() is s]
        anchor = self.pick(mine) if mine and rng.random() < 0.85 \
            else self.pick(self.live_bodies())
        if anchor is None and way in ("attach", "explicit"):
            way = "anchorless"
        watched = []
        for _ in range(rng.randint(1, 3)):
            b = self.near_body(s)
            if b is not None:
                watched.append((b, rng.choice((0, 0, 1, 1, 5, None))))
        cond = rng.random() < 0.3
        self.log(inside, "new_check", _label(c), _label(s), way,
                 _label(anchor), radius,
                 tuple((_label(b), tt) for b, tt in watched), cond)
        self.checks.append(c)
        c.SetRadius(radius)
        pm = s.GetProximityManager()
        if way == "anchorless":
            c.SetTranslateXYZ(*self.xyz(near=anchor))
            pm.AddObject(c)
        elif way == "explicit":
            pm.AddProximityCheck(c, anchor)
        elif way == "explicit_none":
            pm.AddProximityCheck(c, None)
        else:
            pm.AddObject(c)
            anchor.AttachObject(c)
        for b, tt in watched:
            self._watch(c, b, tt)
        if cond:
            self.conds.append(self.name(_Cond(c), "D"))

    def check_set(self, c):
        a = c._anchor
        if a is not None and hasattr(a, "GetContainingSet"):
            return a.GetContainingSet()
        return c.__dict__.get("_manager_set")

    def near_body(self, s):
        """A body, usually one in set `s` (so the same-set gate passes)."""
        mine = [b for b in self.live_bodies() if s is not None
                and b.GetContainingSet() is s]
        if mine and self.rng.random() < 0.75:
            return self.pick(mine)
        return self.pick(self.live_bodies())

    def op_watch_add(self, inside):
        rng = self.rng
        c = self.pick(self.checks)
        if c is None:
            return
        b = self.near_body(self.check_set(c))
        if b is None:
            return
        if rng.random() < 0.2:
            b2 = self.near_body(self.check_set(c))
            tt = rng.choice((0, 1, None))
            self.log(inside, "watch_add", _label(c), "list",
                     (_label(b), _label(b2)), tt)
            if tt is None:
                c.AddObjectListToCheckList([b, b2])
            else:
                c.AddObjectListToCheckList([b, b2], tt)
            return
        tt = rng.choice((0, 0, 1, 1, 5, None))
        self.log(inside, "watch_add", _label(c), _label(b), tt)
        self._watch(c, b, tt)

    def op_watch_remove(self, inside):
        c = self.pick([c for c in self.checks if c._check_objects])
        if c is None:
            return
        b = self.pick(c._check_objects)[0]
        self.log(inside, "watch_remove", _label(c), _label(b))
        c.RemoveObjectFromCheckList(b)

    def op_radius(self, inside):
        c = self.pick(self.checks)
        if c is None:
            return
        r = self.rng.uniform(5.0, 60.0)
        self.log(inside, "radius", _label(c), r)
        c.SetRadius(r)

    def op_anchor(self, inside):
        rng = self.rng
        c = self.pick(self.checks)
        if c is None:
            return
        how = rng.choice(("attach", "attach", "clear", "same"))
        b = self.pick(self.live_bodies()) if how == "attach" else None
        if how == "attach" and b is None:
            return
        self.log(inside, "anchor", _label(c), how, _label(b))
        if how == "attach":
            b.AttachObject(c)
        elif how == "clear":
            c._anchor = None
        else:
            c._anchor = c._anchor

    def op_rearm(self, inside):
        rng = self.rng
        c = self.pick(self.checks)
        if c is None:
            return
        tt = rng.choice((0, 1, 1, 0, 5))
        if rng.random() < 0.15:
            self.log(inside, "rearm", _label(c), "default", tt)
            c.SetTriggerType(tt)
            return
        b = (self.pick(c._check_objects)[0]
             if c._check_objects and rng.random() < 0.8
             else self.pick(self.live_bodies()))
        if b is None:
            return
        self.log(inside, "rearm", _label(c), _label(b), tt)
        c.SetTriggerType(b, tt)

    def op_register(self, inside):
        """A check registered (again) with a set's manager."""
        rng = self.rng
        c, s = self.pick(self.checks), self.pick(self.sets)
        if c is None or s is None:
            return
        explicit = rng.random() < 0.3
        a = self.pick(self.live_bodies()) if explicit else None
        self.log(inside, "register", _label(c), _label(s), explicit,
                 _label(a))
        pm = s.GetProximityManager()
        if explicit:
            pm.AddProximityCheck(c, a)
        else:
            pm.AddObject(c)

    def op_remove_delete(self, inside):
        c = self.pick(self.checks)
        if c is None:
            return
        self.log(inside, "remove_delete", _label(c))
        c.RemoveAndDelete()

    def op_check_proximity(self, inside):
        c = self.pick(self.checks)
        b = self.pick(c._check_objects)[0] if c is not None \
            and c._check_objects else None
        if b is None:
            return
        self.log(inside, "check_proximity", _label(c), _label(b))
        self.depth += 1
        try:
            c.CheckProximity(b)
        finally:
            self.depth -= 1

    def op_drop(self, inside):
        """The run lets go of something (lifetime)."""
        rng = self.rng
        pools = [p for p in (self.bodies, self.checks, self.conds, self.sets)
                 if p]
        if not pools:
            return
        pool = rng.choice(pools)
        o = pool.pop(rng.randrange(len(pool)))
        lab = _label(o)
        self.log(inside, "drop", lab)
        if isinstance(o, _Cond) and self.in_pass:
            self.stats.hit("drop:cond_mid_pass")
        self.dropped.append((lab, weakref.ref(o)))
        del o           # a condition's __del__ runs here

    def op_gc(self, inside):
        self.log(inside, "gc")
        gc.collect()
        alive = tuple(lab for lab, r in self.dropped if r() is not None)
        self.row(("alive", alive))
        if alive:
            self.stats.hit("alive:dropped_still_alive")

    def op_raise(self, inside):
        self.log(inside, "raise")
        raise _Boom()

    # -- state ---------------------------------------------------------------
    def state(self):
        def checks_of(s):
            pm = s.__dict__.get("_proximity_manager")
            if pm is None:
                return ()
            return tuple((_label(c), _label(a))
                         for c, a in pm._proximity_checks)
        mgrs = tuple(
            (_label(m), tuple((k, _label(s), checks_of(s))
                              for k, s in m._sets.items()))
            for m in self.mgrs)
        checks = tuple(
            (_label(c), c._proximity_radius, _label(c._anchor),
             tuple((_label(o), t) for o, t in c._check_objects))
            for c in self.checks)
        bodies = []
        for b in self.bodies:
            if b.__dict__.get("_deleted"):
                bodies.append((_label(b), "deleted"))
                continue
            p = b.GetWorldLocation()
            bodies.append((_label(b), _label(b.GetContainingSet()),
                           bool(b.__dict__.get("_delete_me")),
                           (p.x, p.y, p.z)))
        self.row(("state", _label(self.current()), mgrs, checks,
                  tuple(bodies)))

    # -- set-up and tear-down ------------------------------------------------
    def setup(self, n_sets=3, n_bodies=10, n_checks=6):
        rng = self.rng
        m0 = self.name(SetManager(), "M")
        m1 = self.name(SetManager(), "M")
        self.mgrs = [m0, m1]
        App.g_kSetManager = m0
        register_current_manager(m0)
        for i in range(n_sets):
            s = self.name(SetClass_Create(), "S")
            self.sets.append(s)
            self.mgrs[0 if i < n_sets - 1 else 1].AddSet(s, "N%d" % i)
        self.counters["name"] = n_sets
        for _ in range(n_bodies):
            kind = rng.choice(("stored", "stored", "stored", "own", "inst",
                               "ship"))
            self.new_body_in(self.pick(self.sets), kind, self.xyz())
        for _ in range(n_checks):
            self.op_new_check(False)

    def teardown(self):
        """Delete every set (each made set, through M0), remove every check
        and release every body the run made, dropped ones included."""
        self.row(("teardown",))
        m0 = self.mgrs[0]
        App.g_kSetManager = m0
        for m in self.mgrs:
            m._sets = {}
        for lab, r in self.made:
            o = r()
            if o is not None and lab.startswith("S"):
                m0._sets[lab] = o
            del o
        m0.DeleteAllSets()
        for lab, r in self.made:
            o = r()
            if o is not None and lab.startswith("C"):
                o.RemoveAndDelete()
            elif o is not None and lab.startswith("B") \
                    and not o.__dict__.get("_deleted"):
                _objects.forget_deleted(o)
            del o


# -- op tables (name, weight) ---------------------------------------------------

def _table(pairs):
    return (tuple(n for n, _w in pairs), tuple(w for _n, w in pairs))


_TOP = _table((
    ("pass", 30), ("new_set", 2), ("del_set", 1.5), ("dict_write", 2),
    ("assign_sets", 1.5), ("swap_mgr", 1), ("first_pm", 1),
    ("new_body", 3), ("move_body", 8), ("move_set", 2), ("delete_body", 1),
    ("forget_deleted", 1), ("delete_me", 1), ("new_check", 3),
    ("watch_add", 3), ("watch_remove", 2), ("radius", 2), ("anchor", 2),
    ("rearm", 3), ("register", 1.5), ("remove_delete", 1.5),
    ("check_proximity", 1), ("drop", 2), ("gc", 1.5),
))

_INSIDE = _table((
    ("new_set", 1), ("del_set", 1), ("dict_write", 1.5),
    ("assign_sets", 1), ("swap_mgr", 0.7), ("first_pm", 0.7),
    ("new_body", 1.5), ("move_body", 6), ("move_set", 1.5),
    ("delete_body", 1), ("forget_deleted", 1), ("delete_me", 1),
    ("new_check", 1.5), ("watch_add", 3), ("watch_remove", 2),
    ("radius", 2), ("anchor", 1.5), ("rearm", 3), ("register", 1),
    ("remove_delete", 1.5), ("check_proximity", 1), ("drop", 2.5),
    ("gc", 0.7), ("raise", 1),
))


# -- running -----------------------------------------------------------------

def _run(impl, script, stats, gc_mode=False, gc_threshold=GC_THRESHOLD,
         ref_safe=False, audit_covers=None, rng=None):
    stats = stats if stats is not None else Stats()
    old_mgr = App.g_kSetManager
    em = App.g_kEventManager
    had_add = "AddEvent" in em.__dict__
    old_add = em.__dict__.get("AddEvent")
    was_enabled, was_threshold = gc.isenabled(), gc.get_threshold()
    # The heap from before the run is frozen for its length: a collection
    # (the gc op, the gc mode's automatic ones, the end) sees only the
    # run's objects.
    froze = gc.get_freeze_count() == 0
    gc.freeze()
    try:
        # Made after the freeze: the world and its cycles are the run's.
        w = _World(impl, rng or random.Random(0), stats, ref_safe=ref_safe,
                   audit_covers=audit_covers)
        collections = []

        def on_gc(phase, _info):
            if phase == "start" and w.in_pass:
                collections.append(1)
        if gc_mode and gc_threshold is not None:
            gc.set_threshold(*gc_threshold)
            gc.enable()
            gc.callbacks.append(on_gc)
        else:
            gc.disable()
        w.impl.install()
        em.AddEvent = w.add_event
        try:
            script(w)
            w.teardown()
        finally:
            if had_add:
                em.AddEvent = old_add
            else:
                em.__dict__.pop("AddEvent", None)
            w.impl.uninstall()
            App.g_kSetManager = old_mgr
            register_current_manager(old_mgr)
            if on_gc in gc.callbacks:
                gc.callbacks.remove(on_gc)
            gc.set_threshold(*was_threshold)
            if was_enabled:
                gc.enable()
            else:
                gc.disable()
        if collections:
            stats.hit("gc:auto_collect_in_pass")
        made, trace = w.made, w.trace
        stats.audit_failures.extend(w.audit_failures)
        del w, on_gc
        gc.collect()
        trace.append(("end", tuple(lab for lab, r in made
                                   if r() is not None)))
    finally:
        if froze:
            gc.unfreeze()
    return trace


class _Fuzz:
    def __init__(self, n_ops):
        self.n_ops = n_ops

    def __call__(self, w):
        w.setup()
        w.state()
        for _ in range(self.n_ops):
            w.do(w.top_ops, inside=False)
            w.state()
        w.op_pass(False)


def run(seed, impl, n_ops=_DEFAULT_OPS, stats=None, gc_mode=False,
        gc_threshold=GC_THRESHOLD, ref_safe=False, audit_covers=None):
    return _run(impl, _Fuzz(n_ops), stats, gc_mode=gc_mode,
                gc_threshold=gc_threshold, ref_safe=ref_safe,
                audit_covers=audit_covers, rng=random.Random(seed))


def run_case(name, impl, audit_covers=None, stats=None):
    return _run(impl, CASES[name]["script"], stats,
                audit_covers=audit_covers)


def sdk_view(trace):
    """The rows the old pass makes too: no table mechanics, no audit, no
    lifetime-of-the-table rows."""
    return [r for r in trace if r[0] in SDK_KINDS]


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
    (an ordered subsequence check; a row given as a tuple of a kind and a
    predicate matches any row the predicate accepts), else None."""
    i = 0
    for r in rows:
        while i < len(trace) and not _matches(trace[i], r):
            i += 1
        if i == len(trace):
            return r
        i += 1
    return None


def _matches(row, want):
    if callable(want):
        return want(row)
    return row == want


class Window:
    """A ``must_not`` entry: no row ``bad`` accepts (a row or a predicate)
    between the first ``start`` row and the next ``end`` row."""

    def __init__(self, start, end, bad):
        self.start, self.end, self.bad = start, end, bad

    def offending(self, trace):
        """The first offending row, else None. A trace that never reaches
        ``start`` or ``end`` offends with that marker."""
        i = next((i for i, r in enumerate(trace)
                  if _matches(r, self.start)), None)
        if i is None:
            return ("missing", self.start)
        for r in trace[i + 1:]:
            if _matches(r, self.end):
                return None
            if _matches(r, self.bad):
                return r
        return ("missing", self.end)


def violated(trace, must_not):
    """The first ``must_not`` entry ``trace`` breaks, else None: a row that
    must appear nowhere, or a :class:`Window`."""
    for entry in must_not:
        if isinstance(entry, Window):
            r = entry.offending(trace)
            if r is not None:
                return (entry.start, entry.end, r)
        elif entry in trace:
            return entry
    return None


# -- named cases -----------------------------------------------------------------
#
# Each builds its scene by hand (no RNG), passes once to build the table,
# makes ONE change (between passes, or inside a handler), and passes again.

def _noop(w, c, o):
    """A named case's handler between its scripted ones: no action."""


def _scene(w, n_sets=2):
    """Sets N0..N(n-1) in M0 (current), M1 empty; per set two stored bodies
    100 apart along x (b0 at 0)."""
    w.on_fire = _noop
    m0 = w.name(SetManager(), "M")
    m1 = w.name(SetManager(), "M")
    w.mgrs = [m0, m1]
    App.g_kSetManager = m0
    register_current_manager(m0)
    for i in range(n_sets):
        s = w.name(SetClass_Create(), "S")
        w.sets.append(s)
        m0.AddSet(s, "N%d" % i)
    for s in w.sets:
        w.new_body_in(s, "stored", (0.0, 0.0, 0.0))
        w.new_body_in(s, "stored", (100.0, 0.0, 0.0))
    return m0, m1


def _check(w, s, anchor, watched, radius, tt=0, etype=900, explicit=False):
    c = w.name(ProximityCheck_Create(etype), "C")
    w.checks.append(c)
    c.SetRadius(radius)
    pm = s.GetProximityManager()
    if explicit:
        pm.AddProximityCheck(c, anchor)
    else:
        pm.AddObject(c)
        anchor.AttachObject(c)
    for b in watched:
        c.AddObjectToCheckList(b, tt)
    return c


def _pass(w):
    w.op_pass(False)
    w.state()


def _is_build(r):
    return r[0] == "build"


def _is_fire(check, obj):
    return lambda r: r[0] == "fire" and r[1] == check and r[2] == obj


def _door_case(change, mid=False):
    """A set door: S0's check fires every pass (b0 anchors, b1 at 100 inside
    150). `change(w)` is the door; after it the second pass must rebuild
    (the frozen pass through its key, live through the door's touch or, for
    the swap, its set-dict check) and still fire. With `mid`, the change
    runs in
    the first fire's handler of the second pass."""
    def script(w):
        _scene(w)
        s0 = w.sets[0]
        _check(w, s0, w.bodies[0], [w.bodies[1]], 150.0)
        _pass(w)
        if mid:
            done = []

            def on_fire(w, c, o):
                if not done:
                    done.append(1)
                    w.row(("act", "door"))
                    change(w)
            w.on_fire = on_fire
        else:
            w.row(("op", "door"))
            change(w)
        w.state()
        _pass(w)
        w.on_fire = _noop
        _pass(w)
    return script


def _new_set(w):
    s = w.name(SetClass_Create(), "S")
    w.sets.append(s)
    return s


def _ds_setitem(w):
    w.mgrs[0]._sets["X"] = _new_set(w)


def _ds_overwrite(w):
    w.mgrs[0]._sets["N1"] = _new_set(w)


def _ds_delitem(w):
    del w.mgrs[0]._sets["N1"]


def _ds_pop(w):
    w.mgrs[0]._sets.pop("N1")


def _ds_popitem(w):
    w.mgrs[0]._sets.popitem()


def _ds_clear(w):
    w.mgrs[0]._sets.clear()


def _ds_update(w):
    w.mgrs[0]._sets.update({"X": _new_set(w)})


def _ds_setdefault(w):
    w.mgrs[0]._sets.setdefault("X", _new_set(w))


def _ds_ior(w):
    d = w.mgrs[0]._sets
    d |= {"X": _new_set(w)}


def _ds_assign(w):
    m = w.mgrs[0]
    m._sets = dict(reversed(list(m._sets.items())))


def _ds_addset(w):
    w.mgrs[0].AddSet(_new_set(w), "X")


def _ds_deleteset(w):
    w.mgrs[0].DeleteSet("N1")


def _ds_removeset(w):
    w.mgrs[0].RemoveSet("N1")


def _ds_swap(w):
    m1 = w.mgrs[1]
    m1.AddSet(w.sets[0], "N0")      # the same set, under another manager
    App.g_kSetManager = m1


def _ds_pm_recreated(w):
    s = w.sets[1]
    s._proximity_manager = None
    s.GetProximityManager()


def _ds_pm_raw(w):
    """A raw write of a set's manager (8c.1 review L2; no engine writer):
    the same property as the lazy creation, so a door (8c.2)."""
    s = w.sets[1]
    s._proximity_manager = planet.ProximityManager(s)


#: Door name -> (change, does the CURRENT dict or manager change?).
DOORS = {
    "setitem": _ds_setitem, "overwrite": _ds_overwrite,
    "delitem": _ds_delitem, "pop": _ds_pop, "popitem": _ds_popitem,
    "clear": _ds_clear, "update": _ds_update, "setdefault": _ds_setdefault,
    "ior": _ds_ior, "assign": _ds_assign, "AddSet": _ds_addset,
    "DeleteSet": _ds_deleteset, "RemoveSet": _ds_removeset,
    "swap": _ds_swap, "pm_recreated": _ds_pm_recreated,
    "pm_raw": _ds_pm_raw,
}


def _case_build_creates_managers_once(w):
    """P5 / spec 3.3: the build creates the missing managers (S1 has none)
    and only then keys its table; the next pass reuses it."""
    _scene(w)
    _check(w, w.sets[0], w.bodies[0], [w.bodies[1]], 50.0)
    assert w.sets[1].__dict__.get("_proximity_manager") is None
    _pass(w)
    _pass(w)
    _pass(w)


def _case_quiet_passes_reuse_the_table(w):
    _scene(w)
    _check(w, w.sets[0], w.bodies[0], [w.bodies[1]], 50.0)
    _check(w, w.sets[1], w.bodies[2], [w.bodies[3]], 50.0)
    for _ in range(3):
        _pass(w)


def _case_move_fires_later_pair(w):
    """P3: a handler moves a later pair's object inside: re-reported from
    k + 1, fired in the same pass."""
    _scene(w)
    b = w.bodies
    first = _check(w, w.sets[0], b[0], [b[1]], 150.0)
    _check(w, w.sets[1], b[2], [b[3]], 10.0)
    _pass(w)

    def on_fire(w, c, o):
        if c is first:
            w.row(("act", "move", "B3"))
            b[3].SetTranslateXYZ(5.0, 0.0, 0.0)
    w.on_fire = on_fire
    _pass(w)


def _case_rearm_in_place(w):
    """P3 retrigger: a handler re-arms a later pair; the want byte is
    patched, no rebuild, and the pair fires as re-armed."""
    _scene(w)
    b = w.bodies
    first = _check(w, w.sets[0], b[0], [b[1]], 150.0)
    second = _check(w, w.sets[1], b[2], [b[3]], 10.0)
    _pass(w)

    def on_fire(w, c, o):
        if c is first:
            w.row(("act", "rearm"))
            second.SetTriggerType(b[3], 1)
    w.on_fire = on_fire
    _pass(w)
    w.on_fire = _noop
    _pass(w)


def _case_finish_old_way_mid_check(w):
    """P3: a handler touches on the FIRST of a check's three watched rows:
    the rest of that check's snapshot, the rest of its manager's list and
    the later sets run the old way."""
    _scene(w)
    b = w.bodies
    extra = w.new_body_in(w.sets[0], "stored", (20.0, 0.0, 0.0))
    first = _check(w, w.sets[0], b[0], [b[1], extra, b[1]], 150.0)
    _check(w, w.sets[0], b[1], [b[0]], 150.0)
    _check(w, w.sets[1], b[2], [b[3]], 150.0)
    _pass(w)
    done = []

    def on_fire(w, c, o):
        if c is first and not done:
            done.append(1)
            w.row(("act", "radius"))
            first.SetRadius(160.0)
    w.on_fire = on_fire
    _pass(w)


def _case_new_check_in_handler(w):
    """A check a handler registers in a later set runs in the same pass."""
    _scene(w)
    b = w.bodies
    _check(w, w.sets[0], b[0], [b[1]], 150.0)
    _pass(w)
    made = []

    def on_fire(w, c, o):
        if not made:
            w.row(("act", "new_check"))
            made.append(_check(w, w.sets[1], b[2], [b[3]], 150.0, etype=901))
    w.on_fire = on_fire
    _pass(w)


def _case_remove_and_delete_in_handler(w):
    """ConditionInRange's one-shot: RemoveAndDelete as the handler's first
    act, mid-list. The in-place removal shifts the list under the running
    index, so the old pass (a for loop over the list) and _finish_old_way
    both SKIP the next check this pass (C1 fires again only on tick 3)."""
    _scene(w)
    b = w.bodies
    first = _check(w, w.sets[0], b[0], [b[1]], 150.0)
    _check(w, w.sets[0], b[1], [b[0]], 150.0, etype=901)
    _pass(w)

    def on_fire(w, c, o):
        if c is first:
            w.row(("act", "remove_delete"))
            first.RemoveAndDelete()
    w.on_fire = on_fire
    _pass(w)
    _pass(w)


def _case_condition_dies_in_handler(w):
    """A condition dropped in a handler: its __del__ RemoveAndDeletes its
    check mid-pass."""
    _scene(w)
    b = w.bodies
    c0 = _check(w, w.sets[0], b[0], [b[1]], 150.0)
    c1 = _check(w, w.sets[0], b[1], [b[0]], 150.0, etype=901)
    w.conds.append(w.name(_Cond(c1), "D"))
    _pass(w)

    def on_fire(w, c, o):
        if c is c0 and w.conds:
            w.row(("act", "drop", "D0"))
            w.conds.pop()
    w.on_fire = on_fire
    _pass(w)
    w.op_gc(False)


def _case_always_rows(w):
    """P4: an object with its own GetWorldLocation (class and instance) and
    an explicit-anchor check run Python every pass."""
    _scene(w)
    s = w.sets[0]
    own = w.new_body_in(s, "own", (10.0, 0.0, 0.0))
    inst = w.new_body_in(s, "inst", (20.0, 0.0, 0.0))
    _check(w, s, w.bodies[0], [own, inst, w.bodies[1]], 50.0)
    _check(w, s, w.bodies[0], [own], 50.0, etype=901, explicit=True)
    _pass(w)
    w.row(("op", "move"))
    own._own = [500.0, 0.0, 0.0]
    inst.GetWorldLocation.xyz = [30.0, 0.0, 0.0]
    _pass(w)


def _case_raise_in_handler(w):
    """A handler raises: the pass stops there; the next pass is whole."""
    _scene(w)
    b = w.bodies
    _check(w, w.sets[0], b[0], [b[1]], 150.0)
    _check(w, w.sets[1], b[2], [b[3]], 150.0, etype=901)
    _pass(w)

    def on_fire(w, c, o):
        if c.GetEventType() == 900:
            w.row(("act", "raise"))
            raise _Boom()
    w.on_fire = on_fire
    _pass(w)
    w.on_fire = _noop
    _pass(w)


def _case_forget_deleted_in_handler(w):
    _scene(w)
    b = w.bodies
    first = _check(w, w.sets[0], b[0], [b[1]], 150.0)
    _check(w, w.sets[1], b[2], [b[3], b[1]], 150.0, etype=901)
    _pass(w)

    def on_fire(w, c, o):
        if c is first:
            w.row(("act", "forget_deleted", "B1"))
            planet.forget_deleted(b[1])
    w.on_fire = on_fire
    _pass(w)


def _case_dropped_set_lifetime(w):
    """A deleted set the run lets go of: alive while the table's levels
    hold it (no check list changed, so nothing touched), freed once the next
    pass rebuilds. Its bodies stay with it (a deleted set keeps listing
    them, and they keep it as their containing set)."""
    _scene(w)
    b = w.bodies
    c = _check(w, w.sets[1], b[2], [b[3]], 150.0)
    _pass(w)
    w.row(("op", "remove_delete", "C0"))
    c.RemoveAndDelete()
    del c
    _pass(w)
    w.row(("op", "delete_and_drop", "S1"))
    w.mgrs[0].DeleteSet("N1")
    gone = [w.sets.pop(1), b.pop(3), b.pop(2), w.checks.pop()]
    for o in gone:
        w.dropped.append((_label(o), weakref.ref(o)))
    del gone, o
    w.op_gc(False)
    _pass(w)
    w.op_gc(False)


def _unregistered_check(w):
    """C1, configured (each of those calls touches) but not registered."""
    c = w.name(ProximityCheck_Create(950), "C")
    w.checks.append(c)
    c.SetRadius(150.0)
    w.bodies[0].AttachObject(c)
    c.AddObjectToCheckList(w.bodies[1], 0)
    return c


def _append_skipping_touch(w, c):
    """A raw registration append, NOT through AddObject /
    AddProximityCheck: the path a deleted door touch would take."""
    w.sets[0].GetProximityManager()._proximity_checks.append((c, None))


def _case_append_skips_touch(w):
    """The audit's own positive control (today's covers, "len")."""
    _scene(w)
    _check(w, w.sets[0], w.bodies[0], [w.bodies[1]], 150.0)
    c = _unregistered_check(w)
    _pass(w)
    w.row(("op", "raw_append"))
    _append_skipping_touch(w, c)
    _pass(w)


def _case_append_skips_touch_mid_pass(w):
    _scene(w)
    _check(w, w.sets[0], w.bodies[0], [w.bodies[1]], 150.0)
    late = _unregistered_check(w)
    _pass(w)
    done = []

    def on_fire(w, c, o):
        if not done:
            done.append(1)
            w.row(("act", "raw_append"))
            _append_skipping_touch(w, late)
    w.on_fire = on_fire
    _pass(w)


def _case_radius_skips_touch(w):
    """The content audit's positive control: a radius written behind
    SetRadius's back leaves the table's r2 stale ("rows")."""
    _scene(w)
    c = _check(w, w.sets[0], w.bodies[0], [w.bodies[1]], 50.0)
    _pass(w)
    w.row(("op", "raw_radius"))
    c._proximity_radius = 150.0
    _pass(w)


def _pm_swap_with_check(w, mid):
    """A raw write of S1's manager to one that already holds a firing check
    (C1: B2 anchors, B3 inside), between passes or in C0's first handler.
    The old pass asks each set for its manager as it reaches it, so C1
    fires on the pass after the write, or on the same pass when the write
    is mid-pass."""
    _scene(w)
    b = w.bodies
    _check(w, w.sets[0], b[0], [b[1]], 150.0)
    s1 = w.sets[1]
    other = planet.ProximityManager(s1)
    c1 = w.name(ProximityCheck_Create(901), "C")
    w.checks.append(c1)
    c1.SetRadius(150.0)
    other.AddObject(c1)
    b[2].AttachObject(c1)
    c1.AddObjectToCheckList(b[3], 0)
    _pass(w)

    def swap(w):
        s1._proximity_manager = other
    if mid:
        done = []

        def on_fire(w, c, o):
            if not done:
                done.append(1)
                w.row(("act", "pm_raw"))
                swap(w)
        w.on_fire = on_fire
    else:
        w.row(("op", "pm_raw"))
        swap(w)
    _pass(w)
    w.on_fire = _noop
    _pass(w)


def _case_pm_raw_swap_with_check(w):
    _pm_swap_with_check(w, mid=False)


def _case_pm_raw_swap_with_check_mid_pass(w):
    _pm_swap_with_check(w, mid=True)


def _case(script, must, must_not=(), ref=True, planted=False,
          frozen_stale=False, must_live=()):
    """``ref``: the old pass can run the case, and its SDK-visible rows must
    agree (False where a handler writes the dict the old pass iterates, or
    where the case plants a path that skips the epoch). ``must`` and
    ``must_not`` are the FROZEN oracle's expectations; ``must_live`` live's
    own (8c.2 on). ``planted``: the case writes behind every door (a raw
    append, a raw radius), an audit control live is not expected to agree
    with anyone on. ``frozen_stale``: a door 8c.2 added changes what fires
    against the frozen pass, which missed it (the old pass agrees with
    live)."""
    return {"script": script, "must": must, "must_not": must_not,
            "ref": ref, "planted": planted, "frozen_stale": frozen_stale,
            "must_live": must_live}


CASES = {
    "build_creates_managers_once": _case(
        _case_build_creates_managers_once,
        must=[_is_build, ("tick", 2), ("passed",), ("tick", 3)],
        must_not=[]),
    "quiet_passes_reuse_the_table": _case(
        _case_quiet_passes_reuse_the_table,
        must=[_is_build, ("tick", 2), ("report", 0, ()), ("passed",)]),
    "move_fires_later_pair": _case(
        _case_move_fires_later_pair,
        must=[("tick", 2), _is_fire("C0", "B1"), ("act", "move", "B3"),
              lambda r: r[0] == "report" and r[1] == 1,
              _is_fire("C1", "B3")]),
    "rearm_in_place": _case(
        _case_rearm_in_place,
        must=[("tick", 2), _is_fire("C0", "B1"), ("act", "rearm"),
              _is_fire("C1", "B3"), ("tick", 3)]),
    "finish_old_way_mid_check": _case(
        _case_finish_old_way_mid_check,
        must=[("tick", 2), _is_fire("C0", "B1"), ("act", "radius"),
              ("finish", "C0", "B1"), _is_fire("C0", "B4"),
              _is_fire("C0", "B1"), _is_fire("C1", "B0"),
              _is_fire("C2", "B3")]),
    "new_check_in_handler": _case(
        _case_new_check_in_handler,
        must=[("tick", 2), ("act", "new_check"), ("finish", "C0", "B1"),
              _is_fire("C1", "B3")]),
    "remove_and_delete_in_handler": _case(
        _case_remove_and_delete_in_handler,
        must=[("tick", 2), ("act", "remove_delete"), ("finish", "C0", "B1"),
              ("passed",), ("tick", 3), _is_build, _is_fire("C1", "B0")],
        # The quirk itself (8c.1 review L1): C1 is skipped on tick 2.
        must_not=[Window(("tick", 2), ("tick", 3), _is_fire("C1", "B0"))]),
    "condition_dies_in_handler": _case(
        _case_condition_dies_in_handler,
        must=[("tick", 2), ("act", "drop", "D0"), ("finish", "C0", "B1"),
              ("passed",), ("alive", ())],
        must_not=[]),
    "always_rows": _case(
        _case_always_rows,
        must=[("tick", 1), ("run", "C0", "B4"), ("run", "C0", "B5"),
              ("run", "C1", "WHOLE"), ("tick", 2), ("run", "C0", "B4")]),
    "raise_in_handler": _case(
        _case_raise_in_handler,
        must=[("tick", 2), ("act", "raise"), ("raise", "_Boom"),
              ("tick", 3), _is_fire("C0", "B1"), _is_fire("C1", "B3"),
              ("passed",)]),
    "forget_deleted_in_handler": _case(
        _case_forget_deleted_in_handler,
        must=[("tick", 2), ("act", "forget_deleted", "B1"),
              ("finish", "C0", "B1"), _is_fire("C1", "B3"), ("passed",)]),
    "append_skips_touch": _case(
        _case_append_skips_touch,
        must=[("op", "raw_append"), ("tick", 2), _is_build,
              _is_fire("C1", "B1")], planted=True),
    "append_skips_touch_mid_pass": _case(
        _case_append_skips_touch_mid_pass,
        must=[("tick", 2), ("act", "raw_append"), ("passed",)], ref=False,
        planted=True),
    "radius_skips_touch": _case(
        _case_radius_skips_touch,
        must=[("op", "raw_radius"), ("tick", 2), ("passed",)], ref=False,
        planted=True),
    "pm_raw_swap_with_check": _case(
        _case_pm_raw_swap_with_check,
        must=[("op", "pm_raw"), ("tick", 2), _is_build,
              _is_fire("C1", "B3")],
        must_live=[("op", "pm_raw"), ("tick", 2), _is_build,
                   _is_fire("C1", "B3")]),
    "pm_raw_swap_with_check_mid_pass": _case(
        _case_pm_raw_swap_with_check_mid_pass,
        # The frozen pass carries on from its table: C1 only on tick 3.
        must=[("tick", 2), ("act", "pm_raw"), ("passed",), ("tick", 3),
              _is_build, _is_fire("C1", "B3")],
        must_not=[Window(("tick", 2), ("tick", 3), _is_fire("C1", "B3"))],
        must_live=[("tick", 2), ("act", "pm_raw"), ("finish", "C0", "B1"),
                   _is_fire("C1", "B3"), ("passed",), ("tick", 3)],
        frozen_stale=True),
    "dropped_set_lifetime": _case(
        _case_dropped_set_lifetime,
        must=[("op", "delete_and_drop", "S1"), ("alive", ("S1", "B3", "B2")),
              ("tick", 3), _is_build, ("alive", ())]),
}

for _door, _change in DOORS.items():
    CASES["door_%s" % _door] = _case(
        _door_case(_change),
        must=[_is_build, ("op", "door"), ("tick", 2), _is_build])
    CASES["door_%s_mid_pass" % _door] = _case(
        _door_case(_change, mid=True),
        must=[_is_build, ("tick", 2), ("act", "door"), ("tick", 3),
              _is_build],
        # 8c.2: a set door touches, so live finishes the old way (the swap
        # is no write: live carries on from its table, as the frozen pass).
        must_live=([] if _door == "swap" else
                   [("tick", 2), ("act", "door"), ("finish", "C0", "B1")]),
        ref=_door in ("assign", "swap", "pm_recreated", "pm_raw"))
