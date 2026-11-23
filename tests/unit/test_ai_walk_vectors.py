"""The AI tree walk, held to its recorded vectors (phase 6 AI part 4,
Task 1; native App layer Stage 7c, spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10).

Each scene runs under the native walk (the roster, the walk and the
condition evaluation in aitree.cc) and is held, tick for tick, to the vector
recorded while the frozen Python walker (the walker oracle, retired at 7c's
close) agreed with it: the call log into Python and the state of every node
(``tests/fixtures/ai_walk_vectors/test_ai_walk_vectors/``), plus the
native-entry invariants. Each test's own assertions on the scene still run,
on the run's record. A moved vector is BLOCKED unless Mark rules it a
behaviour change (spec §10.1). The two scenes over the k1 fight are
``test_ai_walk_vectors_launch.py`` (launch tier); the harness's own catch
tests are ``test_ai_walk_vectors_catch.py``.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import contextlib
import gc
import sys
import types
import weakref
from collections import Counter

import pytest

import App

from tests.helpers import ai_walk_vectors as awv
from tests.helpers import ai_fields

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# The whole net needs the native module: a stale or missing build fails the
# collection loudly instead of skipping the walk's only tests.
assert _h is not None and hasattr(_h, "aitree_roster_count") and hasattr(
    _h, "combat_k1_next"), "stale build: rebuild build/ (cmake --build build -j)"


# ── synthetic trees ──────────────────────────────────────────────────────────

US_ACTIVE = 0
US_DONE = 1
US_DORMANT = 2


def _ai():
    from engine.appc import ai
    return ai


def _driver():
    from engine.appc import ai_driver
    return ai_driver


class Leaf:
    """A PlainAI script. ``done_after`` Updates it reports US_DONE;
    ``dormant`` makes it report US_DORMANT; ``on_update(n)`` is a hook."""

    def __init__(self, ai, interval=0.0, done_after=None, dormant=False,
                 on_update=None):
        self.pCodeAI = ai
        self.interval = interval
        self.done_after = done_after
        self.dormant = dormant
        self.on_update = on_update
        self.n = 0

    def Update(self):
        self.n += 1
        if self.on_update is not None:
            self.on_update(self.n)
        if self.dormant:
            return US_DORMANT
        if self.done_after is not None and self.n >= self.done_after:
            return US_DONE
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return self.interval

    def Reset(self):
        self.n = 0


class Pre:
    """A preprocessor instance: ``PreUpdate(dt)`` (arity 1, like the SDK's)."""

    def __init__(self, ai, interval=0.0, on_update=None, result=0):
        self.pCodeAI = ai
        self.interval = interval
        self.on_update = on_update
        self.result = result
        self.n = 0

    def PreUpdate(self, dEndTime):
        self.n += 1
        if self.on_update is not None:
            self.on_update(self.n)
        return self.result

    def GetNextUpdateTime(self):
        return self.interval


def _ship(name="S"):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    return ship


def _leaf(ship, name, **kw):
    node = _ai().PlainAI_Create(ship, name)
    ai_fields.set(node, "_script_instance", Leaf(node, **kw))
    return node


def _pre(ship, name, contained=None, **kw):
    node = _ai().PreprocessingAI_Create(ship, name)
    ai_fields.set(node, "_preprocessing_instance", Pre(node, **kw))
    ai_fields.set(node, "_preprocessing_method", "PreUpdate")
    if contained is not None:
        node.SetContainedAI(contained)
    return node


def _plist(ship, name, *children):
    node = _ai().PriorityListAI_Create(ship, name)
    for prio, child in children:
        node.AddAI(child, prio)
    return node


def _install(ship, root):
    ship.SetAI(root)
    return root


def _cond(status=0):
    cond = _ai().TGCondition()
    cond.SetStatus(status)
    if _COND_PROBE is not None:
        _COND_PROBE["conds"].append(cond)
    return cond


#: The live condition probe (Stage 9+10 Task B1 review M-2): while set, every
#: `_cond` of the scene is watched and its IsActive() is read before each
#: tick's walk (`_probe_tick`). IsActive is a C getter the recorder does not
#: wrap, and each read appends a cached small int to a list (no GC-tracked
#: allocation), so the vector run is unchanged.
_COND_PROBE = None


def _probe_tick():
    if _COND_PROBE is not None:
        seen = _COND_PROBE["seen"]
        for c in _COND_PROBE["conds"]:
            seen.append(c.IsActive())


@contextlib.contextmanager
def _probing_conditions():
    """Watch the scene's `_cond` conditions while a test walks its case
    inside the block (the test itself calls ``awv.walk_case``: only a test
    may walk a case, tests/tools/test_ai_walk_vectors_complete.py). Yields
    a list that, once the block ends, holds per tick: (IsActive of each
    condition, in creation order) as the tick's walk began."""
    global _COND_PROBE
    probe = _COND_PROBE = {"conds": [], "seen": []}
    states = []
    try:
        yield states
    finally:
        _COND_PROBE = None
    n, seen = len(probe["conds"]), probe["seen"]
    states.extend(tuple(seen[i:i + n]) for i in range(0, len(seen), n))


def _runs(states, k):
    """Condition `k`'s IsActive across the ticks, consecutive repeats
    dropped."""
    out = []
    for st in states:
        if not out or out[-1] != st[k]:
            out.append(st[k])
    return out


def _conditional(ship, name, cond, contained):
    node = _ai().ConditionalAI_Create(ship, name)

    def EvalFunc(bOn):
        return US_ACTIVE if bOn else US_DORMANT
    node.AddCondition(cond)
    node.SetEvaluationFunction(EvalFunc)
    node.SetContainedAI(contained)
    return node


def _scene_of(mp, ships, actions=None, **kw):
    """A synthetic scene: `actions[i]()` runs before tick i's walk."""
    actions = actions or {}

    def step(i):
        _probe_tick()
        if i in actions:
            actions[i]()
        _driver().tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, ships, step, **kw)


def _count(rec, name):
    return rec.calls()[name]


def _draws(rec):
    """A lower bound on the RandomAI picks in the run: the ticks a RandomAI
    node's ``_current_child`` changed. The pick is drawn natively from the C
    game stream (C runtime phase 2 Task 4), so no Python call marks it."""
    n, last = 0, {}
    for _log, snap in rec.ticks:
        for key, row in snap["ships"].items():
            for nid, st in row["nodes"].items():
                u = st.get("_untried")
                if not (isinstance(u, tuple) and u[:1] == ("tuple",)):
                    continue                        # not a RandomAI's list
                cur = st["_current_child"]
                if (key, nid) in last and last[(key, nid)] != cur \
                        and cur is not None:
                    n += 1
                last[(key, nid)] = cur
    return n


def _states(rec, field, node_name=None):
    """Every value `field` took across the run, by tick, for ships' nodes."""
    out = []
    for _log, snap in rec.ticks:
        for ship in snap["ships"].values():
            for st in ship["nodes"].values():
                out.append(st[field])
    return out


# ── RandomAI (NoSensorsEvasive's shape) ──────────────────────────────────────

def _random_evasive(mp):
    ship = _ship()
    leaves = [_leaf(ship, "Drift%d" % i, done_after=3, interval=0.05)
              for i in range(4)]
    rnd = _ai().RandomAI_Create(ship, "Random")
    for lf in leaves:
        rnd.AddAI(lf)
    loop = _ai().SequenceAI_Create(ship, "LoopForever")
    loop.SetLoopCount(-1)
    loop.SetSkipDormant(0)
    loop.AddAI(rnd)
    cond = _cond(0)
    gated = _conditional(ship, "SensorsDisabled", cond, loop)
    root = _plist(ship, "Root", (1, gated),
                  (2, _leaf(ship, "Idle", interval=0.1)))
    _install(ship, root)
    return _scene_of(mp, [ship], {2: lambda: cond.SetStatus(1),
                                  120: lambda: cond.SetStatus(0),
                                  170: lambda: cond.SetStatus(1)})


class _Ticks:
    """A record's `ticks` alone (for `_condition_edges` over a prefix)."""

    def __init__(self, ticks):
        self.ticks = ticks


def _condition_edges(rec, ship_name=None):
    """{"on": n, "off": n}: the condition SetActive / SetInactive calls the
    activation edges made, read from the snapshots: each on / off edge of a
    node holding conditions (a stock ConditionalAI, whose `_on_activated` /
    `_on_deactivated` loop runs natively since Stage 9+10 Task B1, so the
    recorder no longer sees those calls: ``awv.FILTERED_NAMES``), times its
    conditions. Ship `ship_name` only, or every ship."""
    want = None if ship_name is None else repr(("obj", "ShipClass", ship_name))
    edges = {"on": 0, "off": 0}
    last = {}
    for _log, snap in rec.ticks:
        for key, row in snap["ships"].items():
            if want is not None and key != want:
                continue
            for nid, st in row["nodes"].items():
                if "_condition_status" not in st:
                    continue
                v = st["_is_active_in_tree"]
                if (key, nid) in last and last[(key, nid)] != v:
                    edges["on" if v is True else "off"] += len(
                        st["_condition_status"])
                last[(key, nid)] = v
    return edges


def test_random_ai_tree_no_sensors_evasive_shape():
    with _probing_conditions() as states:
        rec = awv.walk_case(_random_evasive, 300)
    assert _draws(rec) >= 6, _draws(rec)
    assert _count(rec, "eval") > 0
    edges = _condition_edges(rec)
    assert edges["on"] >= 2 and edges["off"] >= 1, edges  # re-gated by the toggle
    # and the condition itself really was set and cleared by those edges
    assert _runs(states, 0) == [0, 1, 0, 1], _runs(states, 0)


# ── SequenceAI: skip_dormant 0 / 1, finite and endless loops ─────────────────

def _sequence(skip_dormant, loops):
    def build(mp):
        ship = _ship()
        cond = _cond(0)
        first = _leaf(ship, "A", done_after=2, interval=0.03)
        held = _conditional(ship, "Held", cond,
                            _leaf(ship, "BInner", done_after=2))
        last = _leaf(ship, "C", done_after=2, interval=0.03)
        seq = _ai().SequenceAI_Create(ship, "Seq")
        seq.SetLoopCount(loops)
        seq.SetSkipDormant(skip_dormant)
        for child in (first, held, last):
            seq.AddAI(child)
        _install(ship, seq)
        return _scene_of(mp, [ship], {40: lambda: cond.SetStatus(1),
                                      90: lambda: cond.SetStatus(0),
                                      140: lambda: cond.SetStatus(1)})
    return build


@pytest.mark.parametrize("skip_dormant", [0, 1])
@pytest.mark.parametrize("loops", [2, -1])
def test_sequence_ai_skip_dormant_and_loops(skip_dormant, loops):
    rec = awv.walk_case(_sequence(skip_dormant, loops), 360)
    indices = {s for s in _states(rec, "_current_index")
               if s != awv._ABSENT}
    assert len(indices) >= 3, indices                # walked the whole list
    remaining = {s for s in _states(rec, "_loops_remaining")
                 if s != awv._ABSENT}
    if loops == 2:
        assert ("int", 1) in remaining, remaining     # wrapped once
        assert _count(rec, "ship.ClearAI") == 1        # US_DONE tears down
        assert _count(rec, "fire_ai_done") == 1
    else:
        assert ("int", -1) in remaining
        assert _count(rec, "ship.ClearAI") == 0


# ── BuilderAI whose BuilderCreate raises (and one that builds) ───────────────

def _builder_scene(mp):
    ships = []
    made = {}

    def module(**funcs):
        mod = types.ModuleType("_awd_builder_%d" % len(made))
        for k, v in funcs.items():
            setattr(mod, k, v)
        sys.modules[mod.__name__] = mod
        mp.setitem(made, mod.__name__, mod)
        return mod.__name__

    bad = _ship("Bad")

    def Create1(pShip):
        return _leaf(pShip, "BuiltFirst")

    def Create2(pShip, dep):
        raise RuntimeError("BuilderCreate2 failed")
    bad_mod = module(BuilderCreate1=Create1, BuilderCreate2=Create2)
    b1 = _ai().BuilderAI_Create(bad, "BadBuilder", bad_mod)
    b1.AddAIBlock("one", "BuilderCreate1")
    b1.AddAIBlock("two", "BuilderCreate2")
    b1.AddDependency("two", "one")
    _install(bad, _plist(bad, "BadRoot", (1, b1),
                         (2, _leaf(bad, "Fallback", interval=0.1))))

    good = _ship("Good")

    def Make1(pShip):
        return _leaf(pShip, "G1", interval=0.05)

    def Make2(pShip, first):
        seq = _ai().SequenceAI_Create(pShip, "G2")
        seq.SetLoopCount(-1)
        seq.AddAI(first)
        return seq
    good_mod = module(BuilderCreate1=Make1, BuilderCreate2=Make2)
    b2 = _ai().BuilderAI_Create(good, "GoodBuilder", good_mod)
    b2.AddAIBlock("one", "BuilderCreate1")
    b2.AddAIBlock("two", "BuilderCreate2")
    b2.AddDependency("two", "one")
    ai_fields.set(b2, "_preprocessing_instance", Pre(b2, interval=0.1))
    ai_fields.set(b2, "_preprocessing_method", "PreUpdate")
    _install(good, b2)
    ships += [bad, good]
    return _scene_of(mp, ships)


def test_builder_ai_whose_builder_create_raises():
    rec = awv.walk_case(_builder_scene, 120)
    assert _count(rec, "builder.BuilderCreate1") == 2          # both ships
    assert _count(rec, "builder.BuilderCreate2") == 2
    failed = [s for s in _states(rec, "_activation_failed") if s is True]
    assert failed, "no BuilderAI activation failed"
    assert any(e == ("raise", "builder.BuilderCreate2", 
                     e[2], "RuntimeError")
               for e in rec.log() if e[0] == "raise")
    assert _count(rec, "script.PreUpdate") > 0


# ── re-entrancy: a callback that mutates the tree mid-walk ───────────────────

def _forceupdate_scene(mp):
    ship = _ship()
    holder = {}

    def leaf_hook(n):
        if n % 3 == 0:
            holder["pre"].ForceUpdate()          # the parent, from below

    def pre_hook(n):
        if n % 2 == 0:
            holder["leaf"].ForceUpdate()         # the child, from above
    leaf = _leaf(ship, "Leaf", interval=0.5, on_update=leaf_hook)
    pre = _pre(ship, "Pre", leaf, interval=0.2, on_update=pre_hook)
    holder.update(leaf=leaf, pre=pre)
    _install(ship, pre)
    return _scene_of(mp, [ship])


def test_script_update_calls_force_update_on_another_node():
    rec = awv.walk_case(_forceupdate_scene, 200)
    assert _count(rec, "node.ForceUpdate") >= 6, rec.calls()
    assert _count(rec, "script.Update") > 5


def _reset_scene(mp):
    ship = _ship()
    holder = {}

    def pre_hook(n):
        holder["leaf"].Reset()                   # ResetOnTargetChange's shape
    leaf = _leaf(ship, "Leaf", interval=0.5)
    pre = _pre(ship, "Pre", leaf, interval=0.1, on_update=pre_hook)
    holder["leaf"] = leaf
    _install(ship, pre)
    return _scene_of(mp, [ship])


def test_preprocessor_resets_its_contained_ai():
    rec = awv.walk_case(_reset_scene, 200)
    resets = _count(rec, "node.Reset")
    assert resets >= 15, rec.calls()
    assert _count(rec, "script.Reset") == resets     # the script heard each
    # Reset re-opened the leaf's 0.5 s gate every 0.1 s: it ran about once
    # per reset, not once per 0.5 s (which would be ~7 times in 200 ticks).
    assert _count(rec, "script.Update") >= resets - 1


def _set_ai_scene(mp):
    ship = _ship()

    def second_tree():
        return _plist(ship, "Second", (1, _leaf(
            ship, "L2", interval=0.02,
            on_update=lambda n: ship.ClearAI() if n == 6 else None)))

    clock = {"t": 0.0}

    def first_hook(n):
        if n == 5:
            new = second_tree()
            ship.SetAI(new)                      # a script replaces its own tree
            # ...and walks it at once, so the brand-new nodes run THIS tick.
            _driver().tick_ai(new, clock["t"])
    first = _plist(ship, "First", (1, _leaf(
        ship, "L1", interval=0.02, on_update=first_hook)))
    _install(ship, first)

    def step(i):
        clock["t"] = (i + 1) / 60.0
        _driver().tick_all_ai(clock["t"])
    return awv.synthetic_scene(mp, [ship], step)


def test_script_sets_and_clears_the_ai_of_its_own_ship():
    rec = awv.walk_case(_set_ai_scene, 80)
    assert _count(rec, "ship.SetAI") == 1
    assert _count(rec, "ship.ClearAI") == 1
    assert _count(rec, "fire_ai_done") == 2          # the old tree, then the new
    assert _count(rec, "script.Update") >= 10
    # The new tree's leaf ran, and was logged, in the SAME tick as the SetAI.
    tick = next(log for log, _s in rec.ticks
                if any(e[:2] == ("call", "ship.SetAI") for e in log))
    names = [e[1] for e in tick]
    after = tick[names.index("ship.SetAI"):]
    assert any(e[:2] == ("call", "script.Update") for e in after), after


def _add_ai_scene(mp):
    ship = _ship()
    holder = {}

    def scan_eval(bOn):
        # Called from _refresh_conditional_status while the PriorityList scan
        # is iterating its live list: AddAI appends AND sorts in place.
        holder["evals"] = holder.get("evals", 0) + 1
        if holder["evals"] == 9:
            holder["root"].AddAI(holder["extra"], 1)
        return US_DORMANT

    cond = _cond(1)
    gate = _ai().ConditionalAI_Create(ship, "Gate")
    gate.AddCondition(cond)
    gate.SetEvaluationFunction(scan_eval)
    gate.SetContainedAI(_leaf(ship, "Hidden"))

    def remove_hook(n):
        if n == 4:
            holder["root"].RemoveAI(holder["extra"])     # rebinds the list
    holder["extra"] = _leaf(ship, "Extra", interval=0.02, on_update=remove_hook)
    root = _plist(ship, "Root", (1, gate),
                  (2, _leaf(ship, "Low", interval=0.05)),
                  (3, _leaf(ship, "Lowest", interval=0.05)))
    holder["root"] = root
    _install(ship, root)
    return _scene_of(mp, [ship])


def test_add_ai_on_a_priority_list_being_scanned():
    rec = awv.walk_case(_add_ai_scene, 120)
    assert _count(rec, "eval") >= 9, rec.calls()
    sizes = [len(s) - 1 for s in _states(rec, "_ais")
             if s != awv._ABSENT]               # ('list', child, ...)
    assert max(sizes) == 4 and min(sizes) == 3, set(sizes)
    assert sizes[-1] == 3, "the extra child was never removed again"
    assert _count(rec, "script.Update") > 4
    # AddAI(priority 1) sorts the extra child behind the gate being scanned, so
    # the live scan reaches it in the same tick: its Update must be logged
    # there, after the AddAI.
    tick = next(log for log, _s in rec.ticks
                if any(e[:2] == ("call", "node.AddAI") for e in log))
    names = [e[1] for e in tick]
    added = next(e for e in tick if e[:2] == ("call", "node.AddAI"))[3][1]
    assert added[0] == "ai", added                  # the AddAI's node argument
    after = tick[names.index("node.AddAI"):]
    # The ADDED node's own script Update (a hook logs under its node's ID).
    assert any(e[:2] == ("call", "script.Update") and e[2] == ("int", added[1])
               for e in after), (added, after)


# ── escaping exceptions ──────────────────────────────────────────────────────

class _Boom(Exception):
    pass


def _escape_scene(mp):
    drv = _driver()
    ships = []

    def single(name, interval=0.0, **kw):
        ship = _ship(name)
        _install(ship, _plist(ship, name + "Root",
                              (1, _leaf(ship, name + "Leaf",
                                        interval=interval, **kw))))
        ships.append(ship)
        return ship

    # 1: GetNextUpdateTime raises on its 3rd call
    calls = {"g": 0}
    s1 = single("NextTime")
    leaf1 = ai_fields.attr(s1.GetAI(), "_ais")[0][1]

    def raising_next():
        calls["g"] += 1
        if calls["g"] == 3:
            raise _Boom("GetNextUpdateTime")
        return 0.0
    leaf1._script_instance.GetNextUpdateTime = raising_next

    # 2: int(status) raises on the 4th Update
    s2 = single("IntStatus")
    leaf2 = ai_fields.attr(s2.GetAI(), "_ais")[0][1]
    inst2 = leaf2._script_instance
    real_update = inst2.Update

    def bad_status():
        real_update()
        return "not-a-status" if inst2.n == 4 else US_ACTIVE
    inst2.Update = bad_status

    # (3, an instance-level IsInterruptable raising, is gone: since Stage 5a
    # Task 2 the walk reads `_interruptable` and never calls the method, 5a
    # spec §2 item 2. 4, the out-of-action gate raising, is gone: since Stage 5a
    # Task 1 the walk decides it in C and calls no Python for it.)

    # 5: a script Update that raises is SWALLOWED and reported once
    s5 = single("Swallowed", interval=0.0)
    inst5 = ai_fields.attr(s5.GetAI(), "_ais")[0][1]._script_instance

    def raising_update():
        raise _Boom("Update")
    inst5.Update = raising_update
    return _scene_of(mp, ships)


def test_exceptions_escaping_the_walk_and_swallowed_ones():
    rec = awv.walk_case(_escape_scene, 80)
    escaped = [e[1] for e in rec.log() if e[0] == "escaped"]
    assert sorted(escaped) == ["ValueError", "_Boom"], escaped
    assert [e[2] for e in rec.log() if e[0] == "escaped" and e[1] == "_Boom"] \
        == ["GetNextUpdateTime"]
    errors = rec.ticks[-1][1]["errors"]
    assert any(k[1] == "_Boom" for k in errors), errors      # swallowed once
    assert len([k for k in errors if k[1] == "_Boom"]) == 1
    # Stage 5a Task 4: every swallowed raise goes through the module global
    # `_report_script_error` (logged by the recorder).
    reports = {e[3] for e in rec.log()
               if e[:2] == ("call", "_report_script_error")}
    assert reports == {("tuple", "_Boom", "Update")}, reports
    assert _count(rec, "_report_script_error") > 1     # reported every tick


# ── nested root walks ────────────────────────────────────────────────────────

def _nested_scene(mp):
    drv = _driver()
    clock = {"t": 1 / 60.0}
    other = _ship("Other")
    other_root = _plist(other, "OtherRoot",
                        (1, _leaf(other, "OtherLeaf", interval=0.0)))
    _install(other, other_root)

    ship = _ship("Main")

    def got_focus_hook():
        # GotFocus runs after the outer root's depth is back to 0, so this
        # tick_ai is itself a ROOT walk (it rebinds the module walk state).
        drv.tick_ai(other_root, clock["t"])

    def update_hook(n):
        # Mid-walk (depth > 0): a nested, non-root call into another tree.
        if n % 4 == 0:
            drv.tick_ai(other_root, clock["t"])

    leaf = _leaf(ship, "Leaf", interval=0.02, on_update=update_hook)
    pre = _pre(ship, "Pre", leaf, interval=0.1)
    hooked = pre._preprocessing_instance
    hooked.GotFocus = got_focus_hook
    hooked.LostFocus = lambda: drv.tick_ai(other_root, clock["t"])
    gate = _ai().ConditionalAI_Create(ship, "Gate")
    ai_fields.set(gate, "_status", US_DORMANT)  # until tick 60 takes the path
    root = _plist(ship, "MainRoot", (1, gate), (2, pre))
    _install(ship, root)
    # the second ship runs too, so a clobbered walk state would be seen
    follower = _ship("Follower")
    _install(follower, _plist(follower, "FRoot", (1, _leaf(
        follower, "FLeaf", interval=0.0))))

    def step(i):
        clock["t"] = (i + 1) / 60.0
        if i == 60:                     # the pre drops off the path: LostFocus
            ai_fields.set(gate, "_status", US_ACTIVE)
        drv.tick_all_ai(clock["t"])
    return awv.synthetic_scene(mp, [ship, follower], step,
                               extra_ships=[other])


def test_nested_root_walk_from_focus_and_update_hooks():
    rec = awv.walk_case(_nested_scene, 120)
    assert _count(rec, "script.GotFocus") >= 1, rec.calls()
    assert _count(rec, "script.LostFocus") >= 1, rec.calls()
    assert _count(rec, "script.Update") > 10

    def nested(hook):
        """Walks of the OTHER ship's tree (its root's GetShip, the walk
        marker) recorded between a hook's call and its return."""
        depth, found = 0, 0
        for e in rec.log():
            if e[:2] == ("call", hook):
                depth += 1
            elif e[:2] in (("ret", hook), ("raise", hook)):
                depth -= 1
            elif depth and awv.is_walk_of(e, "Other"):
                found += 1
        return found
    assert nested("script.GotFocus") >= 1      # a root walk from GotFocus
    assert nested("script.LostFocus") >= 1
    assert nested("script.Update") >= 1        # a non-root walk from Update


# ── a node type outside the stock set ────────────────────────────────────────
#
# Since Stage 5a Task 6a (spec R9) a stock node type is dispatched by its
# kind and a handler in _DISPATCH_BY_TYPE for it is not looked at
# (tests/unit/test_stage5a_walk_seams.py); a foreign type still goes through
# _DISPATCH_BY_TYPE.

def _injected_scene(mp):
    drv = _driver()
    owner = awv.current()
    ArtificialIntelligence = _ai().ArtificialIntelligence

    class Gate(ArtificialIntelligence):
        """A test node type: not a subclass of any stock container."""
        def __init__(self, ship, name, child):
            super().__init__(ship, name)
            self._child = child
            ai_fields.set(self, "_contained_ai", child)  # so the harness finds the subtree

    def gate_handler(ai, game_time):
        awv.mark(owner, "gate", "Gate")           # proves it ran
        drv.tick_ai(ai._child, game_time)
        ai_fields.set(ai, "_status", ai_fields.attr(ai._child, "_status"))
        return ai_fields.attr(ai, "_status")

    mp.setitem(drv._DISPATCH_BY_TYPE, Gate, gate_handler)

    ship = _ship()
    leaf = _leaf(ship, "Leaf", interval=0.05, done_after=40)
    gate = Gate(ship, "Gate", leaf)
    _install(ship, gate)
    return _scene_of(mp, [ship])


def test_an_injected_node_type_is_honoured():
    rec = awv.walk_case(_injected_scene, 120)
    # The Gate handler marks every run.
    walks = _count(rec, "script.Update")
    assert walks >= 20, rec.calls()
    marks = Counter(_marks(rec, "gate"))
    assert marks[("Gate",)] >= walks and set(marks) == {("Gate",)}, marks


# ── the roster and its sleep scheduling (Task 2: native roster) ─────────────

def _sleeper_scene(mp):
    """A ship whose only leaf runs every 0.5 s sleeps to the 4-tick cap; an
    every-tick ship beside it is walked every tick."""
    sleeper = _ship("Sleeper")
    _install(sleeper, _plist(sleeper, "SRoot",
                             (1, _leaf(sleeper, "Slow", interval=0.5))))
    awake = _ship("Awake")
    _install(awake, _plist(awake, "ARoot", (1, _leaf(awake, "Fast"))))
    return _scene_of(mp, [sleeper, awake])


def test_scheduler_skips_a_ship_while_it_sleeps():
    rec = awv.walk_case(_sleeper_scene, 60)
    slept = awv.walked_ticks(rec, "Sleeper")
    assert 12 <= len(slept) <= 16, slept               # capped at 4 ticks
    assert awv.walked_ticks(rec, "Awake") == list(range(60))
    stamps = {s["ships"][repr(("obj", "ShipClass", "Sleeper"))]["walk_due"]
              for _l, s in rec.ticks}
    assert len(stamps) >= 12, stamps                   # stamped each walk


def _stale_stamp_scene(mp):
    """A stamp from an earlier mission (game time restarted) lies far above
    the upper bound and must not freeze the ship; one just inside the bound
    is honoured."""
    ship = _ship("Stale")
    _install(ship, _plist(ship, "Root", (1, _leaf(ship, "L", interval=0.5))))

    def stale():
        ship._ai_next_walk_due = 300.0

    def inside():
        ship._ai_next_walk_due = 31 / 60.0 + 3.5 / 60.0
    return _scene_of(mp, [ship], {0: stale, 10: stale, 30: inside})


def test_scheduler_ignores_a_stale_stamp_above_the_upper_bound():
    rec = awv.walk_case(_stale_stamp_scene, 40)
    walked = awv.walked_ticks(rec, "Stale")
    assert 0 in walked and 10 in walked, walked        # the stale stamp
    assert 30 not in walked and 31 not in walked, walked   # honoured
    assert any(t > 31 for t in walked), walked


def _set_ai_while_asleep_scene(mp):
    """SetAI on a sleeping ship: the new tree waits out the stamp (SetAI
    sends no wake), then runs."""
    ship = _ship("Swap")
    _install(ship, _plist(ship, "Old", (1, _leaf(ship, "OldLeaf",
                                                 interval=0.5))))

    def swap():
        ship.SetAI(_plist(ship, "New", (1, _leaf(ship, "NewLeaf",
                                                 interval=0.0))))
    return _scene_of(mp, [ship], {2: swap})


def test_scheduler_set_ai_on_a_sleeping_ship():
    rec = awv.walk_case(_set_ai_while_asleep_scene, 20)
    walked = awv.walked_ticks(rec, "Swap")
    assert walked[0] == 0 and 2 not in walked, walked  # asleep at the SetAI
    assert _count(rec, "ship.SetAI") == 1
    assert _count(rec, "fire_ai_done") == 1            # the old tree's
    first_new = min(t for t in walked if t > 2)
    assert first_new <= 5, walked                      # the 4-tick cap
    assert walked[walked.index(first_new):] == list(range(first_new, 20))


def _done_scene(mp):
    """Root completion: a tree that ends is torn down by ClearAI, which
    announces ET_AI_DONE once; a tree whose last Update installs a successor
    is NOT cleared (the still-installed check); a ship whose class sets
    ``ClearAI = None`` is torn down by ShipClass's C ClearAI all the same
    (Ruling OVR-1 slice 4g, consent #8: the roster's root end ignores the
    override; until then it got fire_ai_done directly). The done trees are
    asleep-capable (0.05 s)."""
    done = _ship("Done")
    seq = _ai().SequenceAI_Create(done, "Once")
    seq.SetLoopCount(1)
    seq.AddAI(_leaf(done, "Finish", done_after=3, interval=0.05))
    _install(done, seq)

    handed = _ship("Handed")

    def hand_over(n):
        if n == 2:
            handed.SetAI(_plist(handed, "Next",
                                (1, _leaf(handed, "NextLeaf", interval=0.1))))
    seq2 = _ai().SequenceAI_Create(handed, "Hands")
    seq2.SetLoopCount(1)
    seq2.AddAI(_leaf(handed, "Last", done_after=2, interval=0.05,
                     on_update=hand_over))
    _install(handed, seq2)

    from engine.appc.ships import ShipClass

    class Bare(ShipClass):
        """A ship whose class overrides ClearAI with None (not callable):
        native code calls ShipClass's C ClearAI regardless (option A). A
        ShipClass: the native roster only walks the set index's ships."""
        ClearAI = None

        def __init__(self, name):
            super().__init__()
            self.SetName(name)
    bare = Bare("Bare")
    bare_root = _ai().SequenceAI_Create(None, "BareRoot")
    bare_root.SetLoopCount(1)
    bare_root.AddAI(_leaf(None, "BareLeaf", done_after=2))
    bare._ai = bare_root
    return _scene_of(mp, [done, handed, bare])


def test_scheduler_clear_ai_fires_ai_done_once():
    rec = awv.walk_case(_done_scene, 40)
    calls = rec.log()
    clears = [e for e in calls if e[:2] == ("call", "ship.ClearAI")]
    # Bare's (its leaf ends first) and Done's: option A (slice 4g,
    # consent #8), Bare's class `ClearAI = None` is not consulted by the
    # roster's root end.
    assert [e[2] for e in clears] == [("tuple", "ship", "Bare"),
                                      ("tuple", "ship", "Done")], clears
    dones = [e[2] for e in calls if e[:2] == ("call", "fire_ai_done")]
    # Done's ClearAI, Handed's SetAI (the old tree), Bare's C ClearAI: each
    # tree announced exactly once.
    assert sorted(map(repr, dones)) == sorted(map(repr, set(dones))), dones
    assert len(dones) == 3, dones
    last = rec.ticks[-1][1]["ships"]
    assert last[repr(("obj", "ShipClass", "Done"))]["ai"] is None
    assert last[repr(("obj", "ShipClass", "Handed"))]["ai"] is not None
    assert last[repr(("obj", "Bare", "Bare"))]["ai"] is None


def _hide(ship, hiding):
    """The defensive-cloak controller's hiding flag on `ship`'s row (Stage
    4d Task 3: the row's def_hiding, which the native roster and
    defensive_cloak.is_defensive both read)."""
    import _dauntless_host as h
    h.combat_defensive_cloak_set(handle_of(ship), int(hiding), 0.0,
                                 None)


def _roster_glue_scene(mp):
    """The defensive-cloak skip (the ship row's def_hiding, which the native
    roster reads: Stage 4d Task 3), a monkeypatched sleep cap and
    tick length, and an int due time (the owned stamp is a double, so it
    reads back as a float: spec 2026-11-14 section 8 item 3)."""
    drv = _driver()
    hidden = _ship("Hidden")
    _install(hidden, _plist(hidden, "HRoot", (1, _leaf(hidden, "HL"))))
    timed = _ship("Timed")
    leaf = _leaf(timed, "TL", interval=0.5)
    _install(timed, _plist(timed, "TRoot", (1, leaf)))
    mp.setattr(drv, "AI_MAX_SLEEP_TICKS", 6)

    def step(i):
        if i == 5:
            _hide(hidden, True)
        if i == 12:
            _hide(hidden, False)
        if i == 20:
            mp.setattr(drv, "_TICK_SECONDS", 1.0 / 30.0)
        if i == 40:
            # an int due time between now and the cap: the stamp keeps it
            ai_fields.set(leaf, "_next_update_time", 1)
        drv.tick_all_ai(0.3 + (i + 1) / 60.0 if i >= 40 else (i + 1) / 60.0)
    return awv.synthetic_scene(mp, [hidden, timed], step)


def test_scheduler_defensive_skip_patched_cap_and_int_due_time():
    rec = awv.walk_case(_roster_glue_scene, 60)
    hidden = awv.walked_ticks(rec, "Hidden")
    assert not set(range(5, 12)) & set(hidden), hidden
    assert set(range(0, 5)) <= set(hidden), hidden
    stamps = [s["ships"][repr(("obj", "ShipClass", "Timed"))]["walk_due"]
              for _l, s in rec.ticks]
    assert ("f", (1.0).hex()) in stamps, stamps
    assert not any(st[0] == "int" for st in stamps if st), stamps


def _min_tie_scene(mp):
    """The stamp's min() on a tie: an int due time equal to the float cap is
    kept (builtin min returns its FIRST argument unless the second is
    smaller). The owned stamp is a double since Stage 3c Task 9, so it reads
    back as 1.0."""
    drv = _driver()
    ship = _ship("Tie")
    leaf = _leaf(ship, "L", interval=0.5)
    ai_fields.set(leaf, "_next_update_time", 1)  # an int due time
    _install(ship, _plist(ship, "Root", (1, leaf)))
    mp.setattr(drv, "AI_MAX_SLEEP_TICKS", 4)
    mp.setattr(drv, "_TICK_SECONDS", 0.125)    # cap = 0.5 + 4 * 0.125 = 1.0

    def step(i):
        drv.tick_all_ai(0.5 + i)
    return awv.synthetic_scene(mp, [ship], step)


def test_scheduler_min_keeps_the_noted_due_on_a_tie():
    rec = awv.walk_case(_min_tie_scene, 2)
    stamp = rec.ticks[0][1]["ships"][repr(("obj", "ShipClass", "Tie"))]
    # Stage 3c Task 9 (spec section 8 item 3): the owned stamp is a double,
    # so the int due time reads back as a float.
    assert stamp["walk_due"] == ("f", (1.0).hex()), stamp["walk_due"]


class _GateRoot(_ai().ArtificialIntelligence):
    """A foreign root (NotStock, dispatched through `_DISPATCH_BY_TYPE`;
    Stage 5c P7) over a real tree, which its handler walks (a nested
    tick_ai) unless the scene raises first. Its `_contained_ai` is a plain
    attribute (no base-class descriptor), so the harness instruments the
    tree under it."""

    def __init__(self, contained):
        super().__init__()
        ai_fields.set(self, "_contained_ai", contained)


def _roster_escape_scene(mp):
    """Exceptions escaping the roster itself: B's root walk raising (its
    foreign handler, once), a ClearAI raising after US_DONE. Each skips the
    stamp (where reached) and every later ship for that tick. (The roster
    calls no Python is_defensive since Stage 3c Task 10, and no GetAI since
    Stage 5c Task 8 -- it reads `ai_root` -- so neither can raise there; the
    first raise was GetAI's before Task 8.)"""
    drv = _driver()
    a, b, c = _ship("A"), _ship("B"), _ship("C")
    for s in (a, c):
        _install(s, _plist(s, s.GetName() + "Root",
                           (1, _leaf(s, s.GetName() + "L", interval=0.0))))
    clock = {"i": 0}
    raised = []

    def handler(ai, game_time):
        if clock["i"] == 6 and not raised:
            raised.append(1)
            raise _Boom("walk")
        return drv.tick_ai(ai_fields.attr(ai, "_contained_ai"), game_time)
    mp.setitem(drv._DISPATCH_BY_TYPE, _GateRoot, handler)
    _install(b, _GateRoot(_plist(b, "BRoot",
                                 (1, _leaf(b, "BL", interval=0.0)))))
    seq = _ai().SequenceAI_Create(a, "AOnce")
    seq.SetLoopCount(1)
    seq.AddAI(_leaf(a, "AFinal", done_after=1))

    def clear_raises(body, *args):
        raise _Boom("ClearAI")

    def arm():
        # The roster calls ShipClass's C ClearAI (Ruling OVR-1 slice 4g,
        # consent #8): the raise is the recorder's stand-in for it, logged
        # as the call it stands in for.
        a.SetAI(seq)
        awv.clear_ai_stand_in(mp, a, clear_raises)

    def step(i):
        clock["i"] = i
        if i == 9:
            arm()
        _driver().tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, [a, b, c], step)


def test_scheduler_exceptions_escaping_the_roster():
    rec = awv.walk_case(_roster_escape_scene, 14)
    escaped = [e[2] for e in rec.log() if e[0] == "escaped"]
    assert escaped == ["walk", "ClearAI"], escaped
    c_walked = awv.walked_ticks(rec, "C")
    assert 6 not in c_walked and 9 not in c_walked
    assert 3 in c_walked and 7 in c_walked


# ── the native roster (native App layer Stage 3c Task 10, spec 5.2) ─────────
#
# The roster is read from the native set index, and the rock, defensive-cloak,
# no-AI and sleep skips are decided in C++: in the roster, a skipped ship
# costs no Python call. The tick's only Python is ai_driver's forwarder (the
# set-manager check is native too); an awake ship with an AI crosses into
# Python only where its walk has a Python arm (Stage 5c Task 8: the roster
# reads `ai_root`, no GetAI).

_FORWARDER_CALLS = {"tick_all_ai"}


def _python_calls(fn, *args):
    """The Python functions entered while `fn(*args)` runs (sys.setprofile
    "call" events, `fn` itself included), the cyclic collector held off so
    no finaliser runs inside the window."""
    calls = []

    def prof(frame, event, _arg):
        if event == "call":
            calls.append(frame.f_code.co_name)
    gc.collect()
    gc.disable()
    sys.setprofile(prof)
    try:
        fn(*args)
    finally:
        sys.setprofile(None)
        gc.enable()
    return calls


def _counting_ship(name, interval):
    ship = _ship(name)
    leaf = _leaf(ship, name + "L", interval=interval)
    _install(ship, _plist(ship, name + "Root", (1, leaf)))
    return ship, leaf._script_instance


def test_sleeping_ship_costs_no_python(monkeypatch):
    """A roster tick in which every ship sleeps makes no Python call but the
    forwarder's own: no generator step, no is_defensive, no GetAI. A rock in
    the roster is skipped from the index's rock flag, even with an AI slot
    written straight onto it (so the no-AI skip cannot stand in for it)."""
    from engine.appc.ai import PlainAI
    from engine.rocks.rock import RockClass_Create
    from tests.helpers.ai_rows import roster_sets
    drv = _driver()
    monkeypatch.setattr(drv, "AI_MAX_SLEEP_TICKS", 4)
    a, a_leaf = _counting_ship("SleepA", 0.5)
    b, b_leaf = _counting_ship("SleepB", 0.5)
    rock = RockClass_Create(1.0, name="Rock")
    rock._ai = PlainAI()                        # has_ai 1: only is_rock skips
    roster_sets(monkeypatch, [("S1", [a, rock]), ("S2", [b])])
    drv.tick_all_ai(1 / 60.0)                   # walked once: stamped
    assert (a_leaf.n, b_leaf.n) == (1, 1)
    assert a._ai_next_walk_due > 1 / 60.0 and b._ai_next_walk_due > 1 / 60.0
    calls = _python_calls(drv.tick_all_ai, 2 / 60.0)
    assert (a_leaf.n, b_leaf.n) == (1, 1)       # both slept
    assert set(calls) <= _FORWARDER_CALLS, calls


def test_ai_less_ship_skipped_natively(monkeypatch):
    """The player (no AI) is skipped from the row's has-AI flag, without a
    Python GetAI; a ship with an AI beside it is still walked."""
    from tests.helpers.ai_rows import roster_sets
    drv = _driver()
    player = _ship("Player")
    roster_sets(monkeypatch, [("S1", [player])])
    calls = _python_calls(drv.tick_all_ai, 1 / 60.0)
    assert set(calls) <= _FORWARDER_CALLS, calls
    # An overridden GetAI is ignored (the Appc contract): the flag decides.
    player.GetAI = lambda: (_ for _ in ()).throw(AssertionError("GetAI"))
    drv.tick_all_ai(2 / 60.0)


def test_defensive_ship_skipped_natively(monkeypatch):
    """A ship the defensive-cloak controller hides (its row's def_hiding) is
    skipped natively: no is_defensive call, its tree not walked;
    walked again once it leaves."""
    from tests.helpers.ai_rows import roster_sets
    drv = _driver()
    monkeypatch.setattr(drv, "AI_MAX_SLEEP_TICKS", 0)
    ship, leaf = _counting_ship("Hiding", 0.0)
    roster_sets(monkeypatch, [("S1", [ship])])
    _hide(ship, True)
    try:
        calls = _python_calls(drv.tick_all_ai, 1 / 60.0)
        assert leaf.n == 0
        assert set(calls) <= _FORWARDER_CALLS, calls
    finally:
        _hide(ship, False)
    drv.tick_all_ai(2 / 60.0)
    assert leaf.n == 1


def _mid_roster_scene(mp):
    """Spec 5.2 / recon Q5, the lazy per-set snapshot: A's Update on its third
    walk (tick 2) adds X to S2 and to S3, sets the roster has not reached, and
    removes Y from S2. X is ticked in that same tick, once per set holding it
    (multiplicity), and Y is not; a set is read when the roster reaches it.
    It also adds a whole new set S4 holding Z: the set ORDER is taken when
    the roster begins, so Z is first ticked the next tick."""
    import App
    from tests.helpers.ai_rows import roster_sets
    a, x, y, z = _ship("A"), _ship("X"), _ship("Y"), _ship("Z")
    for s in (x, y, z):
        _install(s, _plist(s, s.GetName() + "Root",
                           (1, _leaf(s, s.GetName() + "L"))))
    made = {}

    def on_update(n):
        if n == 3:
            made["S2"].AddObjectToSet(x, "X")
            made["S3"].AddObjectToSet(x, "X")
            made["S2"].RemoveObjectFromSet("Y")
            s4 = App.SetClass_Create()
            App.g_kSetManager.AddSet(s4, "S4")
            s4.AddObjectToSet(z, "Z")
    _install(a, _plist(a, "ARoot", (1, _leaf(a, "AL", on_update=on_update))))
    made.update(roster_sets(mp, [("S1", [a]), ("S2", [y]), ("S3", [])]))
    return awv.Scene([a, x, y, z])


def test_ship_added_mid_roster_ticked_this_tick():
    rec = awv.walk_case(_mid_roster_scene, 5)
    assert awv.walked_ticks(rec, "X")[:1] == [2], awv.walked_ticks(rec, "X")
    tick2 = rec.ticks[2][0]
    x_walks = [e for e in tick2 if awv.is_walk_of(e, "X")]
    assert len(x_walks) == 2, tick2              # once per set
    assert awv.walked_ticks(rec, "Y") == [0, 1], awv.walked_ticks(rec, "Y")
    assert awv.walked_ticks(rec, "Z") == [3, 4], awv.walked_ticks(rec, "Z")


def _reclassify_mid_set_scene(mp):
    """A member's class is tested when the roster REACHES that member, as the
    generator's isinstance was: A's Update on its third walk (tick 2) turns
    R, later in A's own (already snapshotted) set, into a rock with its AI
    still installed, so R is not ticked from that tick on; B after it is."""
    from tests.helpers.ai_rows import roster_sets
    a, r, b = _ship("A"), _ship("R"), _ship("B")
    for s in (r, b):
        _install(s, _plist(s, s.GetName() + "Root",
                           (1, _leaf(s, s.GetName() + "L"))))

    def on_update(n):
        if n == 3:
            _h._test_set_rock(r, True)      # the rock flag alone
    _install(a, _plist(a, "ARoot", (1, _leaf(a, "AL", on_update=on_update))))
    roster_sets(mp, [("S1", [a, r, b])])
    return awv.Scene([a, r, b])


def test_a_member_reclassified_mid_set_is_tested_when_reached():
    rec = awv.walk_case(_reclassify_mid_set_scene, 4)
    walked_r = awv.walked_ticks(rec, "R")
    assert walked_r == [0, 1], walked_r
    assert awv.walked_ticks(rec, "B") == [0, 1, 2, 3]


def test_a_replaced_set_manager_is_seen_by_the_ai_roster(monkeypatch):
    """tick_all_ai first registers a REPLACED App.g_kSetManager (a mission
    harness, a test) and pushes its set order (sets.current_manager_sync),
    so the native roster walks the new manager's sets."""
    import App
    from engine.appc.sets import SetManager
    drv = _driver()
    ship, leaf = _counting_ship("New", 0.0)
    mgr = SetManager()
    pSet = App.SetClass_Create()
    pSet.SetName("NS")
    mgr._sets["NS"] = pSet
    pSet.AddObjectToSet(ship, "New")
    monkeypatch.setattr(App, "g_kSetManager", mgr)
    drv.tick_all_ai(1 / 60.0)
    assert leaf.n == 1


# ── frame-local lifetimes: when the roster's locals let go ──────────────────
#
# The Python roster's locals (ship, due, ai, status, get_ai, clear) keep their
# objects until the NEXT assignment to the same name (STORE_FAST: the new
# value stored, then the old one released), or until the function returns.
# A finaliser (SDK conditions tear down in __del__) runs at that point, so
# the native roster must release at the same points. These probes record
# their own __del__ into the call log, and hold no reference cycle (an AI
# root lists itself in _active_nodes, but its row holds the handle and the
# keep tuple leaves the root out: Stage 5c P20).

class _Status(int):
    """A tick status that records its own release."""

    def __del__(self):
        awv.mark(self.owner, "del status", self.tag)


class _Stamp(float):
    """A sleep stamp that records its own release."""

    def __del__(self):
        awv.mark(self.owner, "del stamp", self.tag)


class _ProbeRoot(_ai().ArtificialIntelligence):
    """A cycle-free foreign root: an ArtificialIntelligence of no stock kind
    (NotStock, dispatched through `_DISPATCH_BY_TYPE`; Stage 5c P7: every
    node the walk reaches has a row). The harness's instrumenting wrappers
    are dropped; its root lists live in its row, the keep leaving the root
    itself out (Stage 5c P20), so only the roster's local, the ship and the
    driver's per-root scratch hold it."""

    def __init__(self, ident, name, script):
        # The name is the node's record member (C runtime phase 2 Task 17).
        super().__init__(None, name)
        object.__setattr__(self, "_id", ident)
        object.__setattr__(self, "_script", script)
        object.__setattr__(self, "_owner", awv.current())

    def __setattr__(self, k, v):
        if callable(v):
            return
        object.__setattr__(self, k, v)

    def __del__(self):
        awv.mark(self._owner, "del root", self.GetName())


def _lifetime_scene(mp):
    """A: its root ends (US_DONE) and the roster ClearAIs it. B: its root's
    second walk replaces it with SetAI. C: a plain follower. Every tick each
    of A and B gets a stamp in the past (so it is walked). A foreign
    handler's status is an exact int (Stage 5c plan P19: the walk's status is
    the core's int64), so no probe status rides on it; the probe roots
    record their own release."""
    drv = _driver()
    clock = {"i": 0}

    a, b, c = _ship("A"), _ship("B"), _ship("C")

    def a_script(root, n):
        return US_DONE

    def b_script(root, n):
        if n == 2:
            b.SetAI(_ProbeRoot(awv.ai_id(9_100_003), "PB2", b_script))
        return US_ACTIVE

    calls = {}

    def handler(ai, game_time):
        calls[ai._id] = calls.get(ai._id, 0) + 1
        return ai._script(ai, calls[ai._id])
    mp.setitem(drv._DISPATCH_BY_TYPE, _ProbeRoot, handler)
    a.SetAI(_ProbeRoot(awv.ai_id(9_100_001), "PA", a_script))
    b.SetAI(_ProbeRoot(awv.ai_id(9_100_002), "PB", b_script))
    _install(c, _plist(c, "CRoot", (1, _leaf(c, "CL"))))

    def stamp(ship, i):
        # A past stamp so the ship is walked. The row holds a double now
        # (Stage 3c Task 9), so no probe object can be the stamp.
        ship._ai_next_walk_due = 0.0

    def step(i):
        clock["i"] = i
        stamp(a, i)
        stamp(b, i)
        drv.tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, [a, b, c], step)


def test_roster_locals_are_released_where_python_releases_them():
    rec = awv.walk_case(_lifetime_scene, 6)
    marks = [e[1:] for e in rec.log() if e[0] == "mark" and e[1] != "root.walk"]
    kinds = {m[0] for m in marks}
    assert kinds == {"del root"}, marks
    # B's root PB is replaced (SetAI) inside its second walk, on tick 1. The
    # roster's `ai` local holds it until C's GetAI rebinds it, and the walk
    # state's reached-all list (natively: the core's list, PB pinned by the
    # foreign op, Stage 5c P3) until the next ROOT walk's start, C's: so it
    # is released after B's SetAI and before C's walk mark.
    tick1 = rec.ticks[1][0]
    b_set = next(k for k, e in enumerate(tick1)
                 if e[:3] == ("call", "ship.SetAI", ("tuple", "ship", "B")))
    del_pb = tick1.index(("mark", "del root", "PB"))
    c_walk = next(k for k, e in enumerate(tick1) if awv.is_walk_of(e, "C"))
    assert b_set < del_pb < c_walk, tick1
    assert ("del root", "PA") in marks and ("del root", "PB") in marks


def _release_at_clear(mp, ship, owner):
    """`ship`'s ClearAI also drops the side's walk state (marked with what
    it dropped), so a cleared root is held by the roster alone. The roster
    calls ShipClass's C ClearAI (Ruling OVR-1 slice 4g), so the drop rides
    on it as the recorder's stand-in (awv.clear_ai_stand_in), not an
    instance attribute."""
    def clear_ai(body, *args):
        body(*args)
        awv.mark(owner, "release", awv.release_walk_state())
    awv.clear_ai_stand_in(mp, ship, clear_ai)


def _root_lifetime_scene(mp):
    """A cleared or replaced root's release. The probe roots are a foreign
    type whose _DISPATCH_BY_TYPE handler ends them at once (Stage 5a Task
    6a: neither roster looks tick_ai up, so the roots are walked). A: its
    root ends and is ClearAI'd. B: its root ends after installing a
    successor (the not-still-installed path). C: a real tree after both.
    A root walk keeps the root in the walk state (`_reached_this_tick_all`)
    until the next root walk rebinds it, which would mask the roster's `ai`
    local release, so A's ClearAI (the roster calls it at depth 0, between
    root walks) also drops the walk state (`awv.release_walk_state`:
    Stage 5a Task 6b). A's root is then held only by the roster's `ai`
    local, which lets it go at B's root read (the `ai_root` row, Stage 5c
    Task 8: the native roster calls no GetAI)."""
    drv = _driver()
    a, b, c = _ship("A"), _ship("B"), _ship("C")
    made = {"n": 0}
    owner = awv.current()
    _release_at_clear(mp, a, owner)

    def handler(ai, game_time):
        awv.mark(owner, "walk", ai_fields.attr(ai, "_name"))
        if ai_fields.attr(ai, "_name").startswith("PB"):
            made["n"] += 1
            b.SetAI(_ProbeRoot(awv.ai_id(9_200_010 + made["n"]),
                               "PB%d" % made["n"], None))
        return US_DONE
    mp.setitem(drv._DISPATCH_BY_TYPE, _ProbeRoot, handler)
    a.SetAI(_ProbeRoot(awv.ai_id(9_200_001), "PA", None))
    b.SetAI(_ProbeRoot(awv.ai_id(9_200_002), "PB0", None))
    _install(c, _plist(c, "CRoot", (1, _leaf(c, "CL"))))
    return _scene_of(mp, [a, b, c])


def test_roster_releases_a_cleared_or_replaced_root_where_python_does():
    rec = awv.walk_case(_root_lifetime_scene, 4)
    tick0 = rec.ticks[0][0]
    del_pa = tick0.index(("mark", "del root", "PA"))
    # A's ClearAI dropped the walk state (it held A's root), so Python's
    # `ai` local alone lets the root go, at B's GetAI statement: after A's
    # ClearAI returned, before B's root is walked.
    assert ("mark", "release", True) in tick0, tick0
    a_clear = tick0.index(("ret", "ship.ClearAI", ("tuple", "ship", "A"),
                           None))
    b_walk = tick0.index(("mark", "walk", "PB0"))
    b_set = next(k for k, e in enumerate(tick0)
                 if e[:3] == ("call", "ship.SetAI", ("tuple", "ship", "B")))
    assert a_clear < del_pa < b_walk < b_set, tick0
    marks = [e[1:] for e in rec.log() if e[0] == "mark"]
    assert ("del root", "PB0") in marks, marks


def _ai_less_lifetime_scene(mp):
    """The release of a root ClearAI'd before an AI-less ship. A: its probe
    root (a foreign type whose _DISPATCH_BY_TYPE handler ends it at once:
    Stage 5a Task 6a, neither roster looks tick_ai up) ends and is
    ClearAI'd. B: no AI at all (the player's case), skipped by the native
    roster from its `ai_root` row with no GetAI call (Stage 3c Task 10;
    Stage 5c Task 8). C: a real tree. A's root walk left the root in the
    walk state (`_reached_this_tick_all`), which would hold it until C's
    root walk, so A's ClearAI also drops the walk state (as in
    `_root_lifetime_scene`). The roster's `ai` local alone then lets A's
    root go at B (Python rebinds it to B's GetAI(), None; the native skip
    rebinds it too): before C's root walk. (Before Stage 5c Task 8 C's GetAI
    marked itself, pinning the release before C's GetAI call; the native
    roster calls none now, and nothing either roster logs lies between B's
    statement and C's walk.)"""
    drv = _driver()
    a, b, c = _ship("A"), _ship("B"), _ship("C")
    owner = awv.current()
    _release_at_clear(mp, a, owner)

    def handler(ai, game_time):
        return US_DONE
    mp.setitem(drv._DISPATCH_BY_TYPE, _ProbeRoot, handler)
    a.SetAI(_ProbeRoot(awv.ai_id(9_300_001), "PA", None))
    _install(c, _plist(c, "CRoot", (1, _leaf(c, "CL"))))
    return _scene_of(mp, [a, b, c])


def test_roster_releases_the_ai_local_at_an_ai_less_ship():
    rec = awv.walk_case(_ai_less_lifetime_scene, 2)
    tick0 = rec.ticks[0][0]
    del_pa = tick0.index(("mark", "del root", "PA"))
    c_walk = next(k for k, e in enumerate(tick0) if awv.is_walk_of(e, "C"))
    a_clear = tick0.index(("ret", "ship.ClearAI", ("tuple", "ship", "A"),
                           None))
    # The roster's `ai` local, rebound at the AI-less B (the docstring).
    assert ("mark", "release", True) in tick0, tick0
    assert a_clear < del_pa < c_walk, tick0


# ── a finaliser run mid-walk (Stage 5c Task 5; spec R6, Review Focus 2) ─────

def _finaliser_drop_scene(mp):
    """A due PlainAI step's script removes a branch from its ship's root
    PriorityList while the list is being walked. The branch, `Gated`, is a
    ConditionalAI holding the scene's only reference to a TGCondition whose
    `__del__` marks the log. Both refuse the harness's instance wrappers
    (which would make each a reference cycle), so they die by refcount
    alone: when the priority list's loop lets the OLD child list go
    (RemoveAI rebinds it), right after the step. A second branch, `Other`,
    was on the path until this tick, so the root end deactivates it: its
    condition's SetInactive (logged) comes after the finaliser."""
    ai = _ai()
    owner = awv.current()
    ship = _ship("F")

    def refuse_wrappers(self, k, v):
        if callable(v) and not k.startswith("_"):
            return                     # an instance wrapper: refused
        object.__setattr__(self, k, v)

    class DroppedCond(ai.TGCondition):
        __setattr__ = refuse_wrappers

        def __del__(self):
            awv.mark(owner, "cond del")

    class Gated(ai.ConditionalAI):
        __setattr__ = refuse_wrappers

    cond = DroppedCond()
    cond.SetStatus(1)
    gated = Gated(ship, "Gated")
    gated.AddCondition(cond)
    gated.SetEvaluationFunction(
        lambda a: US_ACTIVE if a else US_DORMANT)
    del cond
    gone = weakref.ref(gated)
    holder = {}

    def remove(n):
        if n == 1:
            holder["root"].RemoveAI(gone())

    other_cond = _cond(1)
    other = _conditional(ship, "Other", other_cond,
                         _leaf(ship, "OtherLeaf", interval=0.0))
    holder["root"] = _plist(
        ship, "Root", (0, other),
        (1, _leaf(ship, "Remover", interval=0.0, on_update=remove)),
        (2, gated))
    del gated
    _install(ship, holder["root"])

    def step(i):
        _probe_tick()
        if i == 5:
            other_cond.SetStatus(0)    # the Remover takes the path
        _driver().tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, [ship], step)


def test_a_finaliser_dropped_mid_walk_runs_where_python_runs_it():
    """The vector holds the call log entry by entry, so the mark's index
    is held too; here it is pinned after the removing script's return, and
    the root end's condition SetInactive (Other's gate departing) happens in
    the same tick. That SetInactive was a logged call until Stage 9+10 Task
    B1 made the edge native (its lines are filtered, awv.FILTERED_NAMES):
    the root end is now seen in the snapshot, Other's gate leaving the
    tree."""
    with _probing_conditions() as states:
        rec = awv.walk_case(_finaliser_drop_scene, 8)
    t = next(k for k, (log, _snap) in enumerate(rec.ticks)
             if ("mark", "cond del") in log)
    assert t == 5, t
    log = rec.ticks[t][0]
    at = log.index(("mark", "cond del"))
    script_ret = max(k for k, e in enumerate(log[:at])
                     if e[:2] == ("ret", "script.Update"))
    assert script_ret < at, log
    assert not any(e[1:2] == ("cond.SetInactive",) for e in log), log
    before = _condition_edges(_Ticks(rec.ticks[:t]), "F")
    upto = _condition_edges(_Ticks(rec.ticks[:t + 1]), "F")
    assert upto["off"] == before["off"] + 1, (before, upto)
    # Other's condition (the scene's one `_cond`) was cleared at that tick's
    # root end; the finaliser-before-SetInactive order itself is pinned
    # live in tests/unit/test_stage910_edges.py
    assert states[t][0] == 1 and states[t + 1][0] == 0, states


# ── a script edits the tree mid-loop (Stage 5c Task 7; spec R7, Review
#    Focus 1) ────────────────────────────────────────────────────────────────

PS_SKIP_DORMANT = 2
#: The scene's node keys by name (``awv.node_key``: the id offset from the
#: side's base, as the logs name nodes), written by each side's build.
_MID_IDS = {}


def _mid_loop_edit_scene(mp):
    """A due, dormant preprocessor at the head of its ship's root
    PriorityList is probed (it is reached only when due) and its script
    edits the root's child list from inside the loop, then answers
    PS_SKIP_DORMANT, so the probe is rejected and the loop goes on. Ship M:
    the script AddAIs a new leaf at priority 3, which appends and sorts the
    list IN PLACE: the loop's next item is the new leaf. Ship R: the script
    RemoveAIs `Other` (priority 2), which REBINDS the list: the loop goes
    on over the old list, so `Other` is still walked this tick, and not the
    next. The probes run at ticks 0 and 5 (interval 0.075 s); each edits
    the list at its second run (tick 5)."""
    holder = {}

    def add(n):
        if n == 2:
            new = _leaf(holder["m"], "NewLeaf")
            _MID_IDS["NewLeaf"] = awv.node_key(new)
            holder["mroot"].AddAI(new, 3)

    def remove(n):
        if n == 2:
            holder["rroot"].RemoveAI(holder.pop("other"))

    m = _ship("M")
    holder["m"] = m
    holder["mroot"] = _plist(
        m, "MRoot",
        (1, _pre(m, "MProbe", interval=0.075, result=PS_SKIP_DORMANT,
                 on_update=add)),
        (5, _leaf(m, "MFallback")))
    _install(m, holder["mroot"])
    r = _ship("R")
    other = _leaf(r, "Other")
    _MID_IDS["Other"] = awv.node_key(other)
    holder["other"] = other
    holder["rroot"] = _plist(
        r, "RRoot",
        (1, _pre(r, "RProbe", interval=0.075, result=PS_SKIP_DORMANT,
                 on_update=remove)),
        (2, other),
        (5, _leaf(r, "RFallback")))
    _install(r, holder["rroot"])
    del other
    return _scene_of(mp, [m, r])


def test_a_script_editing_the_list_mid_loop_is_seen_as_python_sees_it():
    """Review Focus 1 (spec R7): the walk iterates a child list as Python's
    list iterator does. The vector holds every tick's call log and node
    states; here the scene's claims are pinned on the log."""
    _MID_IDS.clear()
    rec = awv.walk_case(_mid_loop_edit_scene, 8)

    def updated(tick):
        return {e[2] for e in rec.ticks[tick][0]
                if e[:2] == ("call", "script.Update")}

    probes = [k for k, (log, _snap) in enumerate(rec.ticks)
              if any(e[:2] == ("call", "script.PreUpdate") for e in log)]
    assert probes == [0, 5], probes
    new = ("int", _MID_IDS["NewLeaf"])
    other = ("int", _MID_IDS["Other"])
    assert new in updated(5)                 # reached in the same loop
    assert other in updated(4)               # on the path before the edit
    assert other in updated(5)               # the old list, after RemoveAI
    assert other not in updated(6)


# ── R7: more mid-loop edits of a child list (Stage 7c Task 1, spec §5.5) ────
#
# Recorded under the live oracle before Stage 7c replaces the list object's
# identity with a row version: every way a script can edit or rebind a child
# list while a walk loop is reading it.

#: Node keys by name, written by each run's build (``awv.node_key``).
_R7 = {}


def _who(name):
    return ("int", _R7[name])


def _r7(node):
    _R7[node.GetName()] = awv.node_key(node)
    return node


def _updated(rec, tick):
    return {e[2] for e in rec.ticks[tick][0]
            if e[:2] == ("call", "script.Update")}


def _ais_sizes(rec):
    return [len(s) - 1 for s in _states(rec, "_ais") if s != awv._ABSENT]


def _seq_remove_scene(mp):
    """A Sequence child's script RemoveAIs, in place, first an EARLIER
    member (the list shifts under the sequence's index) and later itself."""
    s = _ship("SR")
    seq = _r7(_ai().SequenceAI_Create(s, "Seq"))
    seq.SetLoopCount(-1)
    holder = {}

    def remove(n):
        if n == 1:
            seq.RemoveAI(holder["a"])
        if n == 2:
            seq.RemoveAI(holder["b"])
    holder["a"] = _r7(_leaf(s, "A", done_after=1))
    holder["b"] = _r7(_leaf(s, "B", done_after=2, on_update=remove))
    for child in (holder["a"], holder["b"], _r7(_leaf(s, "C", done_after=1)),
                  _r7(_leaf(s, "D", done_after=1))):
        seq.AddAI(child)
    _install(s, seq)
    return _scene_of(mp, [s])


def test_r7_sequence_remove_ai_mid_loop():
    _R7.clear()
    rec = awv.walk_case(_seq_remove_scene, 40)
    sizes = _ais_sizes(rec)
    assert sizes[0] == 4 and 2 in sizes, sizes
    assert sizes[-1] == 2, sizes
    assert any(_who("D") in _updated(rec, t) for t in range(20, 40))


def _seq_remove_by_index_scene(mp):
    """A Sequence scan's refresh calls an EvalFunc that RemoveAIByIndex-es a
    member AFTER the gate, then one BEFORE it (the list shifts under the
    scan), then an out-of-range index (a no-op)."""
    s = _ship("SI")
    seq = _r7(_ai().SequenceAI_Create(s, "Seq"))
    seq.SetLoopCount(-1)
    seq.SetSkipDormant(1)
    holder = {"k": 0}

    def eval_fn(bOn):
        holder["k"] += 1
        k = holder["k"]
        if k == 2:
            seq.RemoveAIByIndex(2)
        if k == 4:
            seq.RemoveAIByIndex(0)
        if k == 6:
            seq.RemoveAIByIndex(9)
        return US_ACTIVE if k % 3 == 0 else US_DORMANT
    gate = _r7(_ai().ConditionalAI_Create(s, "Gate"))
    gate.AddCondition(_cond(1))
    gate.SetEvaluationFunction(eval_fn)
    gate.SetContainedAI(_r7(_leaf(s, "Gated", done_after=1)))
    for child in (_r7(_leaf(s, "L1", done_after=1)), gate,
                  _r7(_leaf(s, "L2", done_after=1)),
                  _r7(_leaf(s, "L3", done_after=1))):
        seq.AddAI(child)
    _install(s, seq)
    return _scene_of(mp, [s])


def test_r7_remove_ai_by_index_mid_loop():
    _R7.clear()
    rec = awv.walk_case(_seq_remove_by_index_scene, 40)
    sizes = _ais_sizes(rec)
    assert {4, 3, 2} <= set(sizes), sizes
    assert _count(rec, "eval") >= 6, rec.calls()


def _probe_root(s, name, probes, rest):
    """A PriorityList whose first children are dormant, due preprocessor
    probes (`probes`: (priority, name, on_update)), probed at ticks 0 and 5
    (interval 0.075 s) and rejected (PS_SKIP_DORMANT), then `rest`."""
    children = [(prio, _r7(_pre(s, pname, interval=0.075,
                                result=PS_SKIP_DORMANT, on_update=hook)))
                for prio, pname, hook in probes]
    return _r7(_plist(s, name, *(children + list(rest))))


def _remove_by_priority_scene(mp):
    """A probe RemoveAIByPriority-s `Other` (priority 2): a REBIND, so the
    loop goes on over the old list and still walks `Other` that tick."""
    holder = {}

    def remove(n):
        if n == 2:
            holder["root"].RemoveAIByPriority(2)
    s = _ship("RP")
    other = _r7(_leaf(s, "Other"))
    holder["root"] = _probe_root(s, "Root", [(1, "Probe", remove)],
                                 [(2, other), (5, _r7(_leaf(s, "Fallback")))])
    del other
    _install(s, holder["root"])
    return _scene_of(mp, [s])


def test_r7_remove_ai_by_priority_mid_loop():
    _R7.clear()
    rec = awv.walk_case(_remove_by_priority_scene, 8)
    assert _who("Other") in _updated(rec, 4)
    assert _who("Other") in _updated(rec, 5)          # the old list
    assert _who("Other") not in _updated(rec, 6)
    assert _who("Fallback") in _updated(rec, 6)


def _two_rebinds_scene(mp):
    """Two REBINDS in one loop: a probe RemoveAIByPriority-s `Y` (list L0
    becomes L1) and arms the gate behind it, whose EvalFunc (the loop's
    refresh of that child) RemoveAIByPriority-s `Z` (L1 becomes L2). The
    loop goes on over the ORIGINAL list L0, so `Y` is still walked that
    tick (over L1 it would be `Z`, over L2 `F`)."""
    holder = {"armed": False}

    def remove_y(n):
        if n == 2:
            holder["armed"] = True
            holder["root"].RemoveAIByPriority(5)

    def eval_fn(bOn):
        if holder["armed"]:
            holder["armed"] = False
            holder["root"].RemoveAIByPriority(6)
        return US_DORMANT
    s = _ship("TR")
    gate = _r7(_ai().ConditionalAI_Create(s, "Gate"))
    gate.AddCondition(_cond(1))
    gate.SetEvaluationFunction(eval_fn)
    gate.SetContainedAI(_r7(_leaf(s, "Hidden")))
    holder["root"] = _probe_root(
        s, "Root", [(1, "P1", remove_y)],
        [(2, gate), (5, _r7(_leaf(s, "Y"))), (6, _r7(_leaf(s, "Z"))),
         (7, _r7(_leaf(s, "F")))])
    _install(s, holder["root"])
    return _scene_of(mp, [s])


def test_r7_two_rebinds_in_one_loop():
    _R7.clear()
    rec = awv.walk_case(_two_rebinds_scene, 8)
    assert _who("Y") in _updated(rec, 4)
    assert _updated(rec, 5) & {_who("Y"), _who("Z"), _who("F")} == {
        _who("Y")}                                    # the original list
    assert _who("F") in _updated(rec, 6)
    sizes = _ais_sizes(rec)
    assert sizes[4] == 5 and sizes[5] == 3, sizes


def _rebind_drop_scene(mp):
    """A probe RemoveAIByPriority-s `Gated`, a ConditionalAI whose only
    reference is the list and whose condition marks the log when it is
    finalised (both refuse the harness's instance wrappers, which would make
    each a reference cycle). The loop goes on over the old list, walks
    `Gated`, and the old list's release drops it: the mark lands where
    Python releases it."""
    ai = _ai()
    owner = awv.current()
    holder = {}

    def refuse_wrappers(self, k, v):
        if callable(v) and not k.startswith("_"):
            return
        object.__setattr__(self, k, v)

    class DroppedCond(ai.TGCondition):
        __setattr__ = refuse_wrappers

        def __del__(self):
            awv.mark(owner, "cond del")

    class Gated(ai.ConditionalAI):
        __setattr__ = refuse_wrappers

    def remove(n):
        if n == 2:
            holder["root"].RemoveAIByPriority(3)
    s = _ship("RD")
    cond = DroppedCond()
    cond.SetStatus(1)
    gated = _r7(Gated(s, "Gated"))
    gated.AddCondition(cond)
    gated.SetEvaluationFunction(lambda a: US_ACTIVE if a else US_DORMANT)
    del cond
    holder["root"] = _probe_root(
        s, "Root", [(1, "Probe", remove)],
        [(2, _r7(_leaf(s, "X", dormant=True))), (3, gated),
         (4, _r7(_leaf(s, "F")))])
    del gated
    _install(s, holder["root"])
    return _scene_of(mp, [s])


def test_r7_a_rebind_drops_the_last_reference_to_a_member():
    _R7.clear()
    rec = awv.walk_case(_rebind_drop_scene, 8)
    t = next(k for k, (log, _snap) in enumerate(rec.ticks)
             if ("mark", "cond del") in log)
    assert t >= 5, t
    log = rec.ticks[5][0]
    probe = next(k for k, e in enumerate(log)
                 if e[:2] == ("ret", "script.PreUpdate"))
    evals = [k for k, e in enumerate(log) if e[:2] == ("call", "eval")]
    assert any(k > probe for k in evals), log    # walked from the old list
    assert _who("F") in _updated(rec, 6)


def _random_add_scene(mp):
    """A RandomAI's picked child AddAIs a new child to it from its Update,
    while the walk is on the RandomAI (after the draw, which is atomic in C
    since C runtime phase 2 Task 4: no Python runs inside it any more): the
    next draw sees it (AddAI appends to the same ``_untried`` list)."""
    s = _ship("RA")
    rand = _r7(_ai().RandomAI_Create(s, "Rand"))
    count = {"n": 0}

    def on_update(_n):
        count["n"] += 1
        if count["n"] in (3, 6):
            rand.AddAI(_r7(_leaf(s, "New%d" % count["n"], done_after=1,
                                 on_update=on_update)))
    for name in ("R1", "R2"):
        rand.AddAI(_r7(_leaf(s, name, done_after=1, on_update=on_update)))
    _install(s, rand)
    return _scene_of(mp, [s])


def test_r7_random_add_ai_from_the_picked_child():
    _R7.clear()
    rec = awv.walk_case(_random_add_scene, 40)
    assert _draws(rec) >= 6, _draws(rec)
    assert {2, 3, 4} <= set(_ais_sizes(rec)), set(_ais_sizes(rec))
    assert any(_who("New3") in _updated(rec, t) for t in range(40))


def _all_done_scene(mp):
    """The edits made just before a PriorityList's ``all(...)`` generator:
    no Python code runs INSIDE the generator in either walker (it reads each
    child's status), so the closest reachable edit is the last probe's,
    after which the loop ends and the generator reads the list. Ship AE:
    the probe AddAIs a DONE child in place ahead of itself (the generator
    reads the edited list). Ship RE: the probe REBINDS the list without
    itself, leaving only DONE children: the generator reads the NEW list,
    so the root latches US_DONE (over the old list it would not)."""
    holder = {}

    def done_leaf(s, name):
        leaf = _r7(_leaf(s, name))
        ai_fields.set(leaf, "_status", US_DONE)
        return leaf

    def add(n):
        if n == 2:
            holder["aroot"].AddAI(done_leaf(holder["a"], "AddedDone"), 3)

    def rebind(n):
        if n == 2:
            holder["rroot"].RemoveAIByPriority(9)
    a = _ship("AE")
    holder["a"] = a
    holder["aroot"] = _r7(_plist(
        a, "ARoot", (1, done_leaf(a, "ADone")),
        (9, _r7(_pre(a, "AProbe", interval=0.075, result=PS_SKIP_DORMANT,
                     on_update=add)))))
    _install(a, holder["aroot"])
    r = _ship("RE")
    holder["rroot"] = _r7(_plist(
        r, "RRoot", (1, done_leaf(r, "RDone")),
        (9, _r7(_pre(r, "RProbe", interval=0.075, result=PS_SKIP_DORMANT,
                     on_update=rebind)))))
    _install(r, holder["rroot"])
    return _scene_of(mp, [a, r])


def test_r7_edits_just_before_all_done():
    _R7.clear()
    rec = awv.walk_case(_all_done_scene, 8)
    snap = rec.ticks[5][1]
    rows = {name: row for name, row in snap["ships"].items()}
    (rrow,) = [row for name, row in rows.items() if "'RE'" in name]
    (arow,) = [row for name, row in rows.items() if "'AE'" in name]
    # RE: the generator read the rebound list, all DONE: the root latched
    # US_DONE and the roster cleared the ship's AI (fire_ai_done).
    assert rrow["ai"] is None and rec.ticks[4][1]["ships"][
        repr(("obj", "ShipClass", "RE"))]["ai"] == ("ai", _R7["RRoot"])
    assert any(e[:2] == ("call", "fire_ai_done") for e in rec.ticks[5][0])
    # AE: the generator read the in-place edit and stopped at the probe.
    aroot = arow["nodes"][_R7["ARoot"]]
    assert aroot["_status"] != ("int", US_DONE)
    assert len(aroot["_ais"]) - 1 == 3


def _nested_diverged_scene(mp):
    """While the outer loop has DIVERGED (P1 rebound the list without `X`
    and armed the gate behind it), the gate's EvalFunc, reached on the old
    list, starts a nested walk of the SAME root: it walks the NEW list (P1
    probed again, the gate dormant, then `F`), and the outer loop then goes
    on over the old list and walks `X`."""
    drv = _driver()
    clock = {"t": 1 / 60.0}
    holder = {"armed": False}

    def remove_x(n):
        if n == 2:
            holder["armed"] = True
            holder["root"].RemoveAI(holder.pop("x"))

    def eval_fn(bOn):
        if holder["armed"]:
            holder["armed"] = False
            drv.tick_ai(holder["root"], clock["t"])
        return US_DORMANT
    s = _ship("ND")
    gate = _r7(_ai().ConditionalAI_Create(s, "Gate"))
    gate.AddCondition(_cond(1))
    gate.SetEvaluationFunction(eval_fn)
    gate.SetContainedAI(_r7(_leaf(s, "Hidden")))
    holder["x"] = _r7(_leaf(s, "X"))
    holder["root"] = _probe_root(
        s, "Root", [(1, "P1", remove_x)],
        [(2, gate), (3, holder["x"]), (5, _r7(_leaf(s, "F")))])
    _install(s, holder["root"])

    def step(i):
        clock["t"] = (i + 1) / 60.0
        drv.tick_all_ai(clock["t"])
    return awv.synthetic_scene(mp, [s], step)


def test_r7_a_nested_walk_over_the_same_list_while_diverged():
    _R7.clear()
    rec = awv.walk_case(_nested_diverged_scene, 8)
    log5 = rec.ticks[5][0]
    walks = [k for k, e in enumerate(log5) if awv.is_walk_of(e, "ND")]
    assert len(walks) >= 2, log5                    # the nested walk
    assert _who("F") in _updated(rec, 5)            # the new list, nested
    assert _who("X") in _updated(rec, 5)            # the old list, outer
    nested_f = next(k for k, e in enumerate(log5)
                    if e[:2] == ("call", "script.Update")
                    and e[2] == _who("F"))
    outer_x = next(k for k, e in enumerate(log5)
                   if e[:2] == ("call", "script.Update")
                   and e[2] == _who("X"))
    assert nested_f < outer_x, log5
    assert _who("X") not in _updated(rec, 6)

# ── condition evaluation (S2) ────────────────────────────────────────────────
#
# Conditions are evaluated natively from Task 3 on: the priority list's and
# the sequence's refresh, _tick_conditional's status reads and
# _eval_conditional (memo included). The vector check proves the run ran it
# (aitree_conditional_counts).

def _s2_scene_of(mp, ships, actions=None):
    actions = actions or {}

    def step(i):
        if i in actions:
            actions[i]()
        _driver().tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, ships, step)


def _gated(ship, name, conds, fn, contained):
    node = _ai().ConditionalAI_Create(ship, name)
    for c in conds:
        node.AddCondition(c)
    if fn is not None:
        node.SetEvaluationFunction(fn)
    if contained is not None:
        node.SetContainedAI(contained)
    return node


def _raising_eval_scene(mp):
    """EvalFuncs that raise. Transient: memoisable (defaults, no globals), so
    the retry after a raise is what the memo must not hide; an exception maps
    to US_DORMANT and is never cached. Alternating: declined by the gate,
    raises every other call. A second ship's EvalFunc returns a value int()
    rejects, which is OUTSIDE the try and escapes the walk."""
    ship = _ship()
    c1, c2 = _cond(1), _cond(1)

    def Transient(b, n=[0], ACTIVE=US_ACTIVE, Boom=_Boom):
        n[0] += 1
        if n[0] in (2, 3, 7):
            raise Boom("transient")
        return ACTIVE

    def Alternating(b, n=[0]):
        n[0] += 1
        if n[0] % 2:
            raise KeyError("alternating")
        return US_ACTIVE if b else US_DORMANT

    root = _plist(ship, "Root",
                  (1, _gated(ship, "T", [c1], Transient,
                             _leaf(ship, "TL"))),
                  (2, _gated(ship, "A", [c2], Alternating,
                             _leaf(ship, "AL"))),
                  (3, _leaf(ship, "Idle")))
    _install(ship, root)

    bad = _ship("Bad")
    cb = _cond(1)

    seen = {"n": 0}

    def Unparseable(b):                 # a closure: declined, so re-run
        seen["n"] += 1
        return "not-a-status" if seen["n"] == 4 else 0
    _install(bad, _plist(bad, "BadRoot", (1, _gated(
        bad, "B", [cb], Unparseable, _leaf(bad, "BL")))))
    # Every flip of c1 is a memo miss for Transient (a fresh key), so it is
    # called, and raises on its 2nd, 3rd and 7th calls; the dormant ticks
    # that follow a raise let the scan reach Alternating.
    actions = {i: (lambda v=i % 2: c1.SetStatus(v)) for i in range(2, 30, 3)}
    actions[31] = lambda: c2.SetStatus(0)
    return _s2_scene_of(mp, [ship, bad], actions)


def test_conditional_an_evalfunc_that_raises():
    rec = awv.walk_case(_raising_eval_scene, 40)
    raised = [e for e in rec.log() if e[0] == "raise" and e[1] == "eval"]
    assert [e[3] for e in raised].count("_Boom") == 3, raised
    assert [e[3] for e in raised].count("KeyError") >= 2, raised
    escaped = [e[1] for e in rec.log() if e[0] == "escaped"]
    assert escaped == ["ValueError"], escaped
    assert rec.entries["native_s2"] > 0, rec.entries


def _chainfollow_scene(mp):
    """ChainFollow's EvalFunc shape: it reads a module global (iIndex), so the
    memo gate declines it and it runs on every refresh; the scene moves the
    global with the conditions held steady. A memoisable sibling is cached."""
    ship = _ship()
    ns = {}
    exec(compile("iIndex = 0\n"
                 "def EvalFunc(bShipExists):\n"
                 "    if (iIndex <= 7) or not bShipExists:\n"
                 "        return 2\n"
                 "    return 0\n", "<chainfollow-like>", "exec"), ns)
    cond, steady = _cond(1), _cond(1)

    def Pure(b, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        return ACTIVE if b else DORMANT

    root = _plist(ship, "Root",
                  (1, _gated(ship, "Chain", [cond], ns["EvalFunc"],
                             _leaf(ship, "Follow"))),
                  (2, _gated(ship, "Pure", [steady], Pure,
                             _leaf(ship, "PureLeaf", interval=0.05))))
    _install(ship, root)

    def move(v):
        ns["iIndex"] = v
    return _s2_scene_of(mp, [ship], {6: lambda: move(9), 12: lambda: move(3),
                                     18: lambda: move(8)})


def test_conditional_a_non_memoisable_evalfunc():
    rec = awv.walk_case(_chainfollow_scene, 30)
    assert _count(rec, "eval") >= 30, rec.calls()
    caches = [st["_evalfn_cache"] for _log, snap in rec.ticks
              for ship in snap["ships"].values()
              for st in ship["nodes"].values() if st["type"] == "ConditionalAI"]
    assert any(c != awv._ABSENT for c in caches)        # Pure is cached
    statuses = _states(rec, "_status")
    assert ("int", US_DORMANT) in statuses and ("int", US_ACTIVE) in statuses


def _direct_status_scene(mp):
    """Stock conditions whose `_status` a test writes directly (no SetStatus,
    so no handler and no event): the refresh must still see each write. Covers
    the no-EvalFunc rule (any condition non-zero: ACTIVE, else DORMANT; no
    conditions: status untouched) on both the refresh and _tick_conditional,
    a condition-less conditional, the contained-DONE fold under a memo hit,
    a sequence's refresh, and a ConditionScript (stock GetStatus)."""
    ai = _ai()
    ship = _ship()
    a, b, c, d = _cond(0), _cond(0), _cond(1), _cond(0)
    script = ai.ConditionScript()            # no module: a stock data bag

    def Pure(x, ACTIVE=US_ACTIVE, DORMANT=US_DORMANT):
        return ACTIVE if x else DORMANT

    seq = ai.SequenceAI_Create(ship, "Seq")
    seq.SetSkipDormant(1)
    seq.SetLoopCount(-1)
    seq.AddAI(_gated(ship, "SeqGate", [d], None, _leaf(ship, "SeqLeaf",
                                                         done_after=2)))
    seq.AddAI(_leaf(ship, "SeqTail", done_after=1))
    root = _plist(ship, "Root",
                  (1, _gated(ship, "AnyRule", [a, b], None,
                             _leaf(ship, "AnyLeaf", done_after=4))),
                  (2, _gated(ship, "Folded", [c], Pure,
                             _leaf(ship, "FoldLeaf", done_after=3))),
                  (3, _gated(ship, "Script", [script], Pure,
                             _leaf(ship, "ScriptLeaf"))),
                  (4, _gated(ship, "Empty", [], None, _leaf(ship, "E"))),
                  (5, seq))
    _install(ship, root)
    lone = _ship("Lone")
    _install(lone, _gated(lone, "LoneRoot", [_cond(0)], None,
                          _leaf(lone, "LoneLeaf")))
    lone_cond = ai_fields.attr(lone.GetAI(), "_conditions")[0]

    def write(cond, v):
        ai_fields.set(cond, "_status", v)
    return _s2_scene_of(mp, [ship, lone], {
        3: lambda: write(b, 5),
        6: lambda: write(b, 0),
        7: lambda: write(script, 1),
        9: lambda: write(a, -1),
        12: lambda: write(c, 0),
        13: lambda: write(c, 1),
        15: lambda: write(a, 0),
        16: lambda: write(d, 1),
        18: lambda: write(lone_cond, 1),
        24: lambda: write(lone_cond, 0)})


def test_conditional_status_written_directly_by_a_test():
    rec = awv.walk_case(_direct_status_scene, 40)
    statuses = _states(rec, "_status")
    assert ("int", US_DONE) in statuses          # the fold, and leaves ending
    assert _count(rec, "eval") > 0


def _s2_lifetime_scene(mp):
    """When the condition evaluation lets go of what it read: an EvalFunc
    returning _Status objects (an int subclass, so never a memo key, and
    `int(status)` makes a new int) is released at `status = int(status)`,
    inside _eval_conditional, before the gated leaf's Update. The
    conditions are TGConditions driven by SetStatus (Stage 5c Task 7, plan
    P7, pre-flight PF1): the walk reads their rows, and since the
    `GetStatus` probes a non-TGCondition double carried could no longer be
    walked (it has no row: TypeError), the status objects' own release
    points (the `c*` probes, which pinned the `args` lists' lifetime) are
    gone from this scene."""
    ai = _ai()
    owner = awv.current()
    made = {"n": 0}

    def status(v, tag):
        s = _Status(v)
        s.owner, s.tag = owner, tag
        return s

    class Marked(ai.TGCondition):
        """A stock condition: its status is written by SetStatus and read
        from its row (no GetStatus override, which the walk never calls)."""

    ship = _ship()
    m1, m2 = Marked(), Marked()
    m1.SetStatus(1)
    m2.SetStatus(1)
    lone = Marked()
    lone.SetStatus(1)

    def Eval(a, b):
        made["n"] += 1
        return status(US_ACTIVE if (a and b) else US_DORMANT,
                      "e%d" % made["n"])

    root = _plist(ship, "Root",
                  (1, _gated(ship, "Marked", [m1, m2], Eval,
                             _leaf(ship, "MarkedLeaf"))),
                  (2, _gated(ship, "NoEval", [lone], None,
                             _leaf(ship, "NoEvalLeaf"))))
    _install(ship, root)
    return _s2_scene_of(mp, [ship], {3: lambda: m2.SetStatus(0)})


def test_conditional_locals_are_released_where_python_releases_them():
    rec = awv.walk_case(_s2_lifetime_scene, 6)
    marks = [e for e in rec.log() if e[0] == "mark"]
    assert len(marks) >= 6, marks
    tick0 = rec.ticks[0][0]
    names = [e[:2] for e in tick0]
    # The priority list's refresh evaluates first (e1), then the gate's own
    # tick (e2); each EvalFunc result dies at `int(status)`, before the
    # gated leaf's Update runs inside _tick_conditional.
    upd = names.index(("call", "script.Update"))
    assert tick0.index(("mark", "del status", "e1")) < upd, tick0
    assert tick0.index(("mark", "del status", "e2")) < upd, tick0


# ── the walk (Task 4: S4 native) ─────────────────────────────────────────────
#
# From Task 4 the walk is native: tick_ai, _dispatch_ai and every stock
# _tick_* handler (aitree_tick). The vector check proves the run entered the
# native walk; tests/unit/test_ai_no_python_walker.py pins the Python bodies'
# absence. The scenes below pin each Review Focus item of the plan on a tree
# built for it.

class ScriptedLeaf(Leaf):
    """A PlainAI script whose Update returns `results[n % len]` and marks
    whether its node held focus while it ran; with focus hooks."""

    def __init__(self, ai, results, owner, interval=0.0, on_update=None):
        super().__init__(ai, interval=interval, on_update=on_update)
        self.results = list(results)
        self.owner = owner

    def Update(self):
        self.n += 1
        awv.mark(self.owner, "focus in Update", self.pCodeAI.GetName(),
                 self.pCodeAI.HasFocus())
        if self.on_update is not None:
            self.on_update(self.n)
        return self.results[(self.n - 1) % len(self.results)]

    def GotFocus(self):
        return None

    def LostFocus(self):
        return None


class ScriptedPre(Pre):
    """A preprocessor whose PreUpdate returns `results[n % len]` (a PS_*, or
    anything else), marking whether its node held focus; with focus hooks."""

    def __init__(self, ai, results, owner, interval=0.0, on_update=None):
        super().__init__(ai, interval=interval, on_update=on_update)
        self.results = list(results)
        self.owner = owner

    def PreUpdate(self, dEndTime):
        self.n += 1
        awv.mark(self.owner, "focus in PreUpdate", self.pCodeAI.GetName(),
                 self.pCodeAI.HasFocus())
        if self.on_update is not None:
            self.on_update(self.n)
        return self.results[(self.n - 1) % len(self.results)]

    def GotFocus(self):
        return None

    def LostFocus(self):
        return None


class SelectShapedPre(ScriptedPre):
    """A ScriptedPre that is SelectTarget-shaped by its CLASS: a callable
    DamageEvent (and the bound pCodeAI every Pre has). Stage 5c Task 4
    (spec R14): the walk decides the SelectTarget gate's first test from
    the instance's class when the instance is bound, so an instance-level
    DamageEvent assigned after the bind is not seen (the accepted
    divergence, pinned in tests/unit/test_ai_node_memos.py)."""

    def DamageEvent(self, pEvent):
        return None


def _sleaf(ship, name, results=(US_ACTIVE,), owner=None, **kw):
    node = _ai().PlainAI_Create(ship, name)
    ai_fields.set(node, "_script_instance", ScriptedLeaf(node, results, owner, **kw))
    return node


def _spre(ship, name, results, contained=None, owner=None, cls=None, **kw):
    node = _ai().PreprocessingAI_Create(ship, name)
    ai_fields.set(node, "_preprocessing_instance",
                  (cls or ScriptedPre)(node, results, owner, **kw))
    ai_fields.set(node, "_preprocessing_method", "PreUpdate")
    if contained is not None:
        node.SetContainedAI(contained)
    return node


def _marks(rec, kind):
    return [e[2:] for e in rec.log() if e[0] == "mark" and e[1] == kind]


def _rollback_scene(mp):
    """Review Focus 3 and the priority list's rules.

    A: a dormant preprocessing child, probed whenever it is due (its own
    cadence, or a ForceUpdate from the fallback), rejected while it reports
    SKIP_DORMANT and accepted when it reports NORMAL: a rejected probe's
    focus records and queued GotFocus roll back, though its script saw
    HasFocus() == 1 during its own PreUpdate. B: an active child whose own
    Update turns it DORMANT, then (after a Reset) DONE: rolled back, and the
    list still stops at it that tick. C: every child DONE, so the list is
    DONE. D: a dormant ConditionalAI and a dormant PlainAI child are skipped
    without a dispatch."""
    owner = awv.current()
    holder = {}
    a = _ship("A")
    probe = _spre(a, "AProbe", [US_DORMANT] * 3 + [0] * 4 + [US_DORMANT] * 2,
                  _sleaf(a, "AInner", owner=owner, interval=0.02),
                  owner=owner, interval=0.1)

    def fallback_hook(n):
        if n % 7 == 0:
            holder["probe"].ForceUpdate()
    holder["probe"] = probe
    _install(a, _plist(a, "ARoot", (1, probe),
                       (2, _sleaf(a, "AFallback", owner=owner, interval=0.03,
                                  on_update=fallback_hook))))

    b = _ship("B")

    def b2_hook(n):
        if n in (4, 12):
            holder["b1"].Reset()
    b1 = _sleaf(b, "B1", [US_ACTIVE, US_ACTIVE, US_DORMANT, US_ACTIVE,
                          US_DONE], owner=owner, interval=0.02)
    holder["b1"] = b1
    _install(b, _plist(b, "BRoot", (1, b1),
                       (2, _sleaf(b, "B2", owner=owner, interval=0.02,
                                  on_update=b2_hook))))

    c = _ship("C")
    _install(c, _plist(c, "CRoot", (1, _leaf(c, "C1", done_after=2)),
                       (2, _leaf(c, "C2", done_after=3))))

    d = _ship("D")
    gate = _ai().ConditionalAI_Create(d, "DGate")
    ai_fields.set(gate, "_status", US_DORMANT)
    sleeper = _leaf(d, "DSleeper")
    ai_fields.set(sleeper, "_status", US_DORMANT)
    _install(d, _plist(d, "DRoot", (1, gate), (2, sleeper),
                       (3, _sleaf(d, "DLeaf", owner=owner, interval=0.05))))
    return _scene_of(mp, [a, b, c, d])


def test_priority_child_rollback_and_the_priority_rules():
    rec = awv.walk_case(_rollback_scene, 150)
    pre = _marks(rec, "focus in PreUpdate")
    assert ("AProbe", 1) in pre and ("AProbe", 0) not in pre, pre
    assert _count(rec, "script.PreUpdate") >= 8, rec.calls()
    assert _count(rec, "script.GotFocus") >= 3, rec.calls()
    assert _count(rec, "script.LostFocus") >= 2, rec.calls()
    assert _count(rec, "node.ForceUpdate") >= 2, rec.calls()
    assert _count(rec, "node.Reset") == 2
    assert _count(rec, "ship.ClearAI") == 1           # C's list ends DONE
    statuses = {s for s in _states(rec, "_status")}
    assert ("int", US_DORMANT) in statuses and ("int", US_DONE) in statuses


def _bypass_scene(mp):
    """The non-interruptable bypass: while the contained node is ACTIVE and
    not interruptable, the preprocessor is not consulted at all (neither
    arm); the contained node's hook toggles SetInterruptable, and its DONE
    ends the bypass and folds into the preprocessor."""
    owner = awv.current()
    holder = {}
    s = _ship("S")

    def inner_hook(n):
        if n == 10:
            holder["inner"].SetInterruptable(1)
        if n == 25:
            holder["inner"].SetInterruptable(0)
    inner = _sleaf(s, "Inner", [US_ACTIVE] * 40 + [US_DONE], owner=owner,
                   interval=0.02, on_update=inner_hook)
    inner.SetInterruptable(0)
    holder["inner"] = inner
    pre = _spre(s, "Pre", [0, 0, US_DORMANT, 0], inner, owner=owner,
                interval=0.05)
    _install(s, _plist(s, "Root", (1, pre),
                       (2, _sleaf(s, "Low", owner=owner, interval=0.04))))
    return _scene_of(mp, [s])


def test_the_non_interruptable_bypass():
    rec = awv.walk_case(_bypass_scene, 160)
    # The flag took both values (the walk reads `_interruptable` itself since
    # Stage 5a Task 2; compared in the node state every tick).
    assert len(set(_states(rec, "_interruptable"))) == 2, \
        set(_states(rec, "_interruptable"))
    # ... and the bypass decision was taken on many ticks: the node was
    # non-interruptable in at least 20 of the compared snapshots.
    held = [v for v in _states(rec, "_interruptable") if not v]
    assert len(held) >= 20, len(held)
    assert _count(rec, "script.PreUpdate") >= 3, rec.calls()
    updates = [m for m in _marks(rec, "focus in Update") if m[0] == "Inner"]
    assert len(updates) >= 30, updates


_PS_VALUES = (0, 1, 2, 3, 4, None, 7, -1, 1.0, True, "x")


def _ps_scene(mp):
    """Every PS_* value (and some that are none of them) from a preprocessor,
    in the due arm and, from `_last_preprocess_status`, the not-due arm:
    PS_NORMAL replaces None, and the stored value is an exact int 0-4 (the
    row owns it since Stage 5c: plan P17, any other result is stored as the
    PS_* it equals, else PS_INVALID, which gives the same decision)."""
    owner = awv.current()
    ships = []
    for k, value in enumerate(_PS_VALUES):
        s = _ship("PS%d" % k)
        pre = _spre(s, "Pre%d" % k, [0, value, value, 0], _sleaf(
            s, "Inner%d" % k, owner=owner, interval=0.02), owner=owner,
            interval=0.05)
        _install(s, _plist(s, "Root%d" % k, (1, pre),
                           (2, _sleaf(s, "Low%d" % k, owner=owner,
                                      interval=0.03))))
        ships.append(s)
    return _scene_of(mp, ships)


def test_ps_status_mapping_in_both_arms():
    import _dauntless_host as _h
    before = _h.ai_member_counts()["last_status_coerced"]
    rec = awv.walk_case(_ps_scene, 90)
    seen = set(_states(rec, "_last_preprocess_status"))
    # Only exact ints 0-4 are ever stored (P17): 7, -1, 1.0, True and "x"
    # were stored as the PS_* they equal, else PS_INVALID ...
    assert seen - {awv._ABSENT} == {("int", k) for k in range(5)}, seen
    # ... and coercions were counted: at least ten over the run.
    coerced = _h.ai_member_counts()["last_status_coerced"] - before
    assert coerced >= 2 * 5, coerced
    assert _count(rec, "ship.ClearAI") == 0


def _retain_scene(mp):
    """PS_SKIP_ACTIVE: the suppressed subtree keeps its focus (no LostFocus
    on the way in, no second GotFocus on the way out), found through a
    PriorityList's (priority, node) tuples, a Sequence's plain list and a
    preprocessor's contained node; a node without focus is not re-recorded."""
    owner = awv.current()
    s = _ship("R")
    deep = _sleaf(s, "Deep", owner=owner, interval=0.02)
    inner_pre = _spre(s, "InnerPre", [0], deep, owner=owner, interval=0.04)
    seq = _ai().SequenceAI_Create(s, "Seq")
    seq.SetLoopCount(-1)
    seq.AddAI(_sleaf(s, "SeqLeaf", owner=owner, interval=0.03))
    inner = _plist(s, "Inner", (1, inner_pre), (2, seq))
    top = _spre(s, "Top", [0] * 3 + [1] * 5 + [0] * 2 + [1] * 2, inner,
                owner=owner, interval=0.05)
    _install(s, top)
    other = _ship("R2")
    lone = _spre(other, "Lone", [1, 1, 0], None, owner=owner, interval=0.05)
    _install(other, lone)
    return _scene_of(mp, [s, other])


def test_skip_active_retains_the_subtree_focus():
    rec = awv.walk_case(_retain_scene, 150)
    assert ("int", 1) in set(_states(rec, "_last_preprocess_status"))
    assert _count(rec, "script.GotFocus") >= 2, rec.calls()
    assert _count(rec, "script.LostFocus") == 0, rec.calls()


def _sequence_live_scene(mp):
    """A sequence takes `n = len(_ais)` once per tick and reads `_ais[idx]`
    live: an EvalFunc (reached by the scan's refresh) appends a child (not
    reached before the wrap that tick), removes one (the list shifts under
    the scan), and finally removes two at once so `_ais[idx]` raises
    IndexError, which escapes."""
    s = _ship("Q")
    seq = _ai().SequenceAI_Create(s, "Seq")
    seq.SetLoopCount(-1)
    seq.SetSkipDormant(1)
    holder = {"k": 0}
    first = _leaf(s, "First", done_after=1)
    late = _leaf(s, "Late", done_after=1)
    extra = _leaf(s, "Extra", done_after=1)

    def eval_fn(bOn):
        holder["k"] += 1
        k = holder["k"]
        if k == 3:
            seq.AddAI(late)
        if k == 6:
            seq.RemoveAI(first)
        if k == 9:
            seq.AddAI(extra)
        if k == 12:
            seq.RemoveAI(late)
            seq.RemoveAI(extra)
        return US_ACTIVE if k % 4 == 0 else US_DORMANT
    gate = _ai().ConditionalAI_Create(s, "Gate")
    gate.AddCondition(_cond(1))
    gate.SetEvaluationFunction(eval_fn)
    gate.SetContainedAI(_leaf(s, "Gated", done_after=1))
    for child in (first, gate, _leaf(s, "Last", done_after=1)):
        seq.AddAI(child)
    _install(s, seq)
    return _scene_of(mp, [s])


def test_sequence_takes_n_once_and_reads_its_list_live():
    rec = awv.walk_case(_sequence_live_scene, 60)
    sizes = {len(st) - 1 for st in _states(rec, "_ais") if st != awv._ABSENT}
    assert {3, 4} <= sizes, sizes
    assert _count(rec, "eval") >= 12, rec.calls()


#: The tick Y starts dying in `_ooa_scene` (X lives until tick 40).
_OOA_Y_DIES = 20


def _ooa_scene(mp):
    """The one-slot out-of-action cache: X's preprocessor walks Y's tree mid-walk (a
    nested, non-root tick_ai), which moves the slot to Y, so X's next node
    re-decides; the hook also asks for the walk state's release, which the
    walk refuses inside a walk (False, nothing dropped). Y dies
    (SetDying) at tick _OOA_Y_DIES while X lives, so from then on the slot
    holds (Y, dead) when X's contained nodes are dispatched: a walk serving
    Y's verdict to them would leave XLeaf unrun. X dies at tick 40. Since
    Stage 5a Task 1 the walk decides the fact in C, so it is compared by its
    effect: which leaves ran (marked per tick), the walks, and the ClearAI
    that follows X's root US_DONE."""
    drv = _driver()
    owner = awv.current()
    clock = {"i": 0}
    x, y = _ship("X"), _ship("Y")
    y_root = _plist(y, "YRoot", (1, _leaf(
        y, "YLeaf", on_update=lambda n: awv.mark(owner, "yleaf", clock["i"]))))
    _install(y, y_root)

    def x_hook(n):
        if n % 3 == 0:
            drv.tick_ai(y_root, (clock["i"] + 1) / 60.0)
        if n % 5 == 0:
            awv.mark(owner, "release", awv.release_walk_state())

    # The hook runs in the preprocessor, so X's contained nodes are still
    # dispatched after the slot has moved (and re-decide).
    _install(x, _plist(x, "XRoot", (1, _pre(x, "XPre", _plist(
        x, "XInner", (1, _leaf(
            x, "XLeaf",
            on_update=lambda n: awv.mark(owner, "xleaf", clock["i"])))),
        on_update=x_hook))))

    def step(i):
        clock["i"] = i
        if i == _OOA_Y_DIES:
            y.SetDying(1)
        if i == 40:
            x.SetDying(1)
        drv.tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, [x], step, extra_ships=[y])


def test_the_out_of_action_slot():
    rec = awv.walk_case(_ooa_scene, 50)
    walked = awv.walked_ticks(rec, "X")
    # Walked every tick up to its death: at tick 40 the root is US_DONE, the
    # roster clears the AI, and nothing is walked after.
    assert walked == list(range(41)), walked
    assert _count(rec, "ship.ClearAI") == 1             # X died at tick 40
    # Y's tree was walked (nested, from X's hook) while it was dying, so the
    # slot held (Y, dead) before X's contained nodes ran on those ticks...
    y_dying_walks = [t for t in awv.walked_ticks(rec, "Y")
                     if _OOA_Y_DIES <= t < 40]
    assert len(y_dying_walks) >= 5, awv.walked_ticks(rec, "Y")
    marks = [e[1:] for e in rec.log() if e[0] == "mark"]
    assert sorted({t for k, t in marks if k == "yleaf"}) \
        == list(range(2, _OOA_Y_DIES, 3)), marks        # Y ran until dying
    # ... and X's leaf still ran on every tick X lived, those included.
    assert sorted(t for k, t in marks if k == "xleaf") == list(range(40)), \
        marks
    # Asked inside the walk, the release drops nothing.
    releases = [t for k, t in marks if k == "release"]
    assert len(releases) >= 8 and set(releases) == {False}, marks


class _StampLeaf(Leaf):
    """Update returns a probe status and GetNextUpdateTime a probe interval,
    each marking its release."""

    def __init__(self, ai, owner, interval):
        super().__init__(ai, interval=interval)
        self.owner = owner

    def Update(self):
        self.n += 1
        st = _Status(US_ACTIVE)
        st.owner, st.tag = self.owner, "plain status %d" % self.n
        return st

    def GetNextUpdateTime(self):
        st = _Stamp(self.interval)
        st.owner, st.tag = self.owner, "plain next %d" % self.n
        return st


class _StampPre(Pre):
    def __init__(self, ai, owner, interval):
        super().__init__(ai, interval=interval)
        self.owner = owner

    def GetNextUpdateTime(self):
        st = _Stamp(self.interval)
        st.owner, st.tag = self.owner, "pre next %d" % self.n
        return st


def _walk_lifetime_scene(mp):
    """The walk's frame locals are released where Python releases them:
    _tick_plain's `status` and `next_update`, _tick_preprocessing's `nxt`.
    And two probes written over owned fields before each tick, a `had_focus`
    probe over the preprocessor's `_has_focus` and an `idx` probe over the
    sequence's `_current_index`: since Stage 5c the rows own those fields
    and store an int (plan P9), so no walk local can hold the probe (the
    `had_focus` / `idx` locals read the row) and it is released at its
    write."""
    drv = _driver()
    owner = awv.current()
    s = _ship("L")
    leaf = _ai().PlainAI_Create(s, "StampLeaf")
    ai_fields.set(leaf, "_script_instance", _StampLeaf(leaf, owner, 0.02))
    seq = _ai().SequenceAI_Create(s, "Seq")
    seq.SetLoopCount(-1)
    seq.AddAI(leaf)
    pre = _ai().PreprocessingAI_Create(s, "StampPre")
    ai_fields.set(pre, "_preprocessing_instance", _StampPre(pre, owner, 0.03))
    ai_fields.set(pre, "_preprocessing_method", "PreUpdate")
    pre.SetContainedAI(seq)
    child = _leaf(s, "Second", interval=0.05)
    root = _plist(s, "Root", (1, pre), (2, child))
    _install(s, root)

    def step(i):
        # Each row stores the probe's value (0) and nothing keeps the probe:
        # the scene keeps no reference to either, so each is released at
        # its write, before the walk.
        ai_fields.set(pre, "_has_focus", _probe(_Status(0), owner, "had_focus %d" % i))
        ai_fields.set(seq, "_current_index", _probe(_Status(0), owner, "idx %d" % i))
        drv.tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, [s], step)


def _probe(value, owner, tag):
    value.owner, value.tag = owner, tag
    return value


def test_walk_locals_are_released_where_python_releases_them():
    rec = awv.walk_case(_walk_lifetime_scene, 12)
    tags = [m[0].split()[0] for m in _marks(rec, "del status")]
    tags += [m[0].split()[0] for m in _marks(rec, "del stamp")]
    for kind in ("plain", "pre", "had_focus", "idx"):
        assert kind in tags, (kind, tags)
    # The rows hold ints, so the had_focus and idx probes are released AT
    # their writes: before that tick's first script call (the vector holds
    # the log call for call).
    scripted = 0
    for t, (log, _snap) in enumerate(rec.ticks):
        first = next((k for k, e in enumerate(log)
                      if e[0] == "call" and e[1].startswith("script.")),
                     len(log))
        scripted += first < len(log)
        for tag in ("had_focus %d" % t, "idx %d" % t):
            assert log.index(("mark", "del status", tag)) < first, (t, log)
    assert scripted >= 6, scripted


# ── a driver function patched (Review Focus 5), one at a time ────────────────

def _sink_scene(patched=None, breakdown=False, keep=None):
    """One tree per stock handler path: a priority list with a dormant
    preprocessing probe (rollback) over a gated sequence holding a random
    node; a builder; a SKIP_ACTIVE preprocessor; a condition-only gate. With
    `patched`, that ai_driver global is replaced by a pass-through that marks
    each call (a mark shows where the walk called the name). `keep`, a
    list, receives the SelectTarget-shaped preprocessor instance."""
    def build(mp):
        drv = _driver()
        owner = awv.current()
        if breakdown:
            mp.setattr(drv, "_AI_BREAKDOWN", {})
        if patched is not None:
            orig = getattr(drv, patched)

            def through(*a, _orig=orig, _name=patched):
                if awv.glue_gate(_name, a):
                    awv.mark(owner, "patched", _name)
                return _orig(*a)
            mp.setattr(drv, patched, through)
        s1 = _ship("P")
        cond = _cond(1)
        rnd = _ai().RandomAI_Create(s1, "Rnd")
        for k in range(3):
            rnd.AddAI(_leaf(s1, "R%d" % k, done_after=2, interval=0.02))
        seq = _ai().SequenceAI_Create(s1, "Seq")
        seq.SetLoopCount(-1)
        seq.AddAI(_leaf(s1, "SeqHead", done_after=1))
        seq.AddAI(rnd)
        gated = _conditional(s1, "Gated", cond, seq)
        probe = _spre(s1, "Probe", [US_DORMANT, US_DORMANT, 0, 0],
                      _sleaf(s1, "ProbeInner", owner=owner, interval=0.02),
                      owner=owner, interval=0.05)
        _install(s1, _plist(s1, "P1Root", (1, probe), (2, gated)))

        s2 = _ship("B")
        mod = types.ModuleType("_awd_sink_builder")
        mod.BuilderCreate1 = lambda pShip: _leaf(pShip, "Built", interval=0.04)
        mp.setitem(sys.modules, mod.__name__, mod)
        builder = _ai().BuilderAI_Create(s2, "Builder", mod.__name__)
        builder.AddAIBlock("one", "BuilderCreate1")
        ai_fields.set(builder, "_preprocessing_instance", Pre(builder, interval=0.1))
        ai_fields.set(builder, "_preprocessing_method", "PreUpdate")
        _install(s2, builder)

        s3 = _ship("K")
        # SelectTarget-shaped by its class (a callable DamageEvent, a bound
        # pCodeAI), so _ensure_select_target_initialized is called.
        skip = _spre(s3, "Skip", [0, 1, 1, 0], _plist(s3, "SkipInner", (
            1, _sleaf(s3, "SkipLeaf", owner=owner, interval=0.03))),
            owner=owner, interval=0.04, cls=SelectShapedPre)
        if keep is not None:
            keep.append(ai_fields.attr(skip, "_preprocessing_instance"))
        _install(s3, _plist(s3, "KRoot", (1, skip)))

        s4 = _ship("N")
        bare = _ai().ConditionalAI_Create(s4, "Bare")
        bare.AddCondition(_cond(1))
        bare.SetContainedAI(_leaf(s4, "BareLeaf", interval=0.03))
        _install(s4, bare)
        return _scene_of(mp, [s1, s2, s3, s4], {
            30: lambda: cond.SetStatus(0), 45: lambda: cond.SetStatus(1)})
    return build


def test_every_stock_handler_runs_natively():
    rec = awv.walk_case(_sink_scene(), 90)
    kinds = rec.entries["native_handlers"]
    assert len(kinds) == 7 and all(k > 0 for k in kinds), kinds
    assert _draws(rec) >= 2 and _count(rec, "eval") > 0


#: The ai_driver glue names whose body is C and which the walk once called
#: by their module-global name (spec R8 class ii). Ruling OVR-1 (Mark's
#: option A, 2026-11-22): the walk calls the C body directly, so a patch of
#: the name is never called by the walk; a Python caller of the name still
#: reaches it. The forwarders whose body is the native walk (class i:
#: tick_ai, the `_tick_*` handlers, the focus helpers, the reconcilers, the
#: S2 names, `_note_due` / `_note_due_ret`) are not looked up by the walk
#: since Stage 5a Task 6a (tests/unit/test_stage5a_walk_seams.py);
#: `_resolve_dispatch` is class ii but this scene's node types are all
#: stock, which the native walk dispatches by kind without it
#: (test_ai_scheduler_invariants.py patches it for a foreign type).
#: `_memoisable_evalfunc` (Stage 9+10 Task B3, test_evalfunc_verdict_
#: native.py) and `_activate_builder` (Task B5, test_stage910_mutators.py
#: test_the_walk_runs_the_builder_body_directly) went the same way earlier.
_PATCHABLE = ("_ensure_select_target_initialized",)


@pytest.mark.parametrize("name", _PATCHABLE)
def test_a_patched_driver_function_is_not_called_by_the_walk(name):
    keep = []
    rec = awv.walk_case(_sink_scene(name, keep=keep), 90)
    assert ("patched", name) not in {e[1:3] for e in rec.log()
                                     if e[0] == "mark"}, name
    # The walk reached the glue: its C body initialised the instance.
    assert keep and isinstance(keep[0].__dict__.get("dDamageReceived"), dict)


@pytest.mark.parametrize("name", _PATCHABLE)
def test_a_patched_driver_function_still_reaches_python_callers(monkeypatch, name):
    drv = _driver()
    seen = []
    monkeypatch.setattr(drv, name, lambda *a: seen.append(a))
    getattr(drv, name)("inst")
    assert seen == [("inst",)]


def test_a_stock_walk_never_enters_a_forwarder():
    """A forwarder (ai_driver's `_tick_plain`, `tick_ai`, ...) runs the
    native body through its binding, so a walk that fell back to calling one
    would pass every differential and silently give back SIG-208's gain. A
    stock walk must run them all natively. Counted with sys.setprofile on
    the kept forwarders' code objects (the seven `_tick_*`,
    `_dispatch_lost_focus`, `tick_ai` and the two S2 entry points)."""
    drv = _driver()
    names = [n for n, v in vars(drv).items()
             if isinstance(v, types.FunctionType)
             and v.__code__.co_names[:1] == ("_aitree_run",)] + [
        "tick_ai", "_refresh_conditional_status", "_eval_conditional"]
    codes = {getattr(drv, n).__code__: n for n in names}
    assert len(codes) == 11, sorted(codes.values())
    entered = Counter()

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code in codes:
            entered[codes[frame.f_code]] += 1

    sys.setprofile(prof)
    try:
        rec = awv.run_scene(_sink_scene(), 90)
    finally:
        sys.setprofile(None)
    handlers = rec.entries["native_handlers"]
    assert len(handlers) == 7 and all(k > 0 for k in handlers), handlers
    assert rec.entries["native_reconcile"][0] > 0, rec.entries
    assert not entered, dict(entered)


def test_the_ai_breakdown_path_dispatches_through_timed_dispatch():
    rec = awv.walk_case(_sink_scene("_timed_dispatch", breakdown=True), 60)
    assert any(e[:3] == ("mark", "patched", "_timed_dispatch")
               for e in rec.log())


# ── focus and activation bookkeeping (Task 5: S3 native) ─────────────────────
#
# From Task 5 the root end of a native walk is native too: _reconcile_focus
# (with _dispatch_lost_focus), _flush_pending_got_focus and _reconcile_active.
# The vector check proves the run ran them natively. Since Stage 5a Task
# 6c an ArtificialIntelligence's SetActive / SetInactive edge is native too
# (the edge test, the store and, on an edge, _on_activated / _on_deactivated;
# the methods are never called), so the recorder does not wrap them: the
# reconciliation is held through `_is_active_in_tree` and the node states;
# the conditions' SetActive / SetInactive (made by ConditionalAI's hooks)
# were logged calls until Stage 9+10 Task B1 made that loop native too
# (their lines are filtered, awv.FILTERED_NAMES; `_condition_edges` reads
# them from the snapshots).

def _node_ids(snap, ship_name):
    for key, row in snap["ships"].items():
        if "'%s')" % ship_name in key:
            return set(row["nodes"])
    raise KeyError(ship_name)


def _phase_positions(rec, tick, ship_name):
    """Positions, in tick `tick`'s call log, of ship `ship_name`'s LostFocus
    and GotFocus calls (by node). (The condition SetInactive / SetActive
    calls its ConditionalAIs' edges make are native since Stage 9+10 Task
    B1: `_condition_edges`; their order after the flush is pinned by the
    gtest AiWalk.LostFocusThenFlushThenActivationInPythonsOrder and by the
    vectors.)"""
    log, snap = rec.ticks[tick]
    ids = {("int", i) for i in _node_ids(snap, ship_name)}
    out = {"script.LostFocus": [], "script.GotFocus": []}
    for k, e in enumerate(log):
        if e[0] != "call" or e[1] not in out:
            continue
        if e[2] in ids:
            out[e[1]].append(k)
    return out


def _handover_scene(latch=False):
    """Two branches of one priority list hand the path to each other: a
    gated preprocessing branch A (gate open at ticks 20-39 and 60+) over the
    always-ready branch B. Each handover is LostFocus of the leaving nodes,
    GotFocus of the arriving ones, SetInactive of the leaving nodes (B's gate
    conditions are deactivated through the ConditionalAI's own SetInactive),
    SetActive of the reached ones. A second ship's root keeps its own lists.

    `latch`: APre's GotFocus latches ALeaf (queued after it) by hand, so the
    flush must skip ALeaf's GotFocus at that arrival."""
    def build(mp):
        owner = awv.current()
        s = _ship("H")
        cond = _cond(0)
        a_leaf = _sleaf(s, "ALeaf", owner=owner, interval=0.02)
        a = _spre(s, "APre", [0], a_leaf, owner=owner, interval=0.05)
        gate = _conditional(s, "AGate", cond, a)
        b_cond = _cond(1)
        b_leaf = _sleaf(s, "BLeaf", owner=owner, interval=0.03)
        b = _conditional(s, "BGate", b_cond, _spre(
            s, "BPre", [0], b_leaf, owner=owner, interval=0.04))
        _install(s, _plist(s, "HRoot", (1, gate), (2, b)))
        if latch:
            def got_focus():
                awv.mark(owner, "APre GotFocus")
                ai_fields.set(a_leaf, "_got_focus_called", True)
            a._preprocessing_instance.GotFocus = got_focus
            a_leaf._script_instance.GotFocus = lambda: awv.mark(
                owner, "ALeaf GotFocus")
        t = _ship("T")
        t_cond = _cond(1)
        _install(t, _plist(t, "TRoot", (1, _conditional(
            t, "TGate", t_cond, _sleaf(t, "TLeaf", owner=owner,
                                       interval=0.02))),
            (2, _sleaf(t, "TFallback", owner=owner, interval=0.05))))
        return _scene_of(mp, [s, t], {
            20: lambda: cond.SetStatus(1), 40: lambda: cond.SetStatus(0),
            50: lambda: t_cond.SetStatus(0), 60: lambda: cond.SetStatus(1),
            70: lambda: t_cond.SetStatus(1)})
    return build


def _handover_ticks(rec):
    return [t for t, (log, _s) in enumerate(rec.ticks)
            if any(e[:2] == ("call", "script.LostFocus") for e in log)
            and any(e[:2] == ("call", "script.GotFocus") for e in log)]


def test_the_root_end_runs_its_four_phases_natively_in_order():
    with _probing_conditions() as states:
        rec = awv.walk_case(_handover_scene(), 90)
    assert all(rec.entries["native_reconcile"]), rec.entries
    checked = 0
    for t in _handover_ticks(rec):
        pos = _phase_positions(rec, t, "H")
        lost, got = pos["script.LostFocus"], pos["script.GotFocus"]
        if not lost:
            continue                   # ship T's handover
        assert len(lost) >= 2 and len(got) >= 2, (t, pos)
        assert max(lost) < min(got), (t, pos)
        # and a gate left and one arrived in this tick's activation phase
        before = _condition_edges(_Ticks(rec.ticks[:t]), "H")
        upto = _condition_edges(_Ticks(rec.ticks[:t + 1]), "H")
        assert upto["off"] > before["off"] and upto["on"] > before["on"], \
            (t, before, upto)
        checked += 1
    assert checked >= 3, checked
    # B's gate condition was deactivated and re-activated by the edges
    edges = _condition_edges(rec, "H")
    assert edges["off"] >= 2 and edges["on"] >= 2, edges
    # live: the conditions themselves (A's gate `cond`, B's `b_cond`, T's
    # `t_cond`, in creation order) were set and cleared by those edges; the
    # departures-before-arrivals-after-the-flush order is pinned live in
    # tests/unit/test_stage910_edges.py
    assert _runs(states, 0) == [0, 1, 0, 1], _runs(states, 0)
    assert _runs(states, 1)[:4] == [0, 1, 0, 1], _runs(states, 1)
    assert _runs(states, 2) == [0, 1, 0, 1], _runs(states, 2)


def test_a_got_focus_latched_before_the_flush_is_skipped():
    rec = awv.walk_case(_handover_scene(latch=True), 90)
    assert len(_marks(rec, "APre GotFocus")) >= 2
    # ALeaf arrives with APre each time, queued after it; APre's GotFocus
    # latches it first, so the flush skips it
    assert not _marks(rec, "ALeaf GotFocus")
    assert rec.calls()["script.GotFocus"] >= 4


def test_stock_node_activation_tests_with_no_edge_are_counted_natively():
    rec = awv.walk_case(_handover_scene(), 90)
    edges = _condition_edges(rec, "H")
    assert edges["off"] >= 2 and edges["on"] >= 2, edges
    assert rec.entries["activation_skips"] > 50, rec.entries


def _patched_activation_scene(mp):
    """The native activation edge reads and writes `_is_active_in_tree` as
    the stock body does (the harness wraps no node's SetActive /
    SetInactive; the native side never calls them, Stage 5a Task 6c). Since
    Stage 5c the node's row owns the flag (a subclass may not shadow it,
    pre-flight PF2, and the row holds a bool, plan P9), so what the vector
    holds is the row, compared in the snapshot every tick: a
    sequence moving along (Plain, Truthy) and a gate (`cond`) that closes
    and reopens over Falsy, so edges happen both ways; the flag is also
    written from outside the walk (Truthy's True at tick 5, Falsy's False at
    tick 12, as its gate closes), which the edge tests then read."""
    owner = awv.current()
    s = _ship("P")
    steps = (US_ACTIVE, US_DONE)            # so the sequence moves along
    plain = _sleaf(s, "Plain", steps, owner=owner, interval=0.03)
    truthy = _sleaf(s, "Truthy", steps, owner=owner, interval=0.02)
    falsy = _sleaf(_ship("G0"), "Falsy", owner=owner, interval=0.02)
    cond = _cond(1)
    seq = _ai().SequenceAI_Create(s, "Seq")
    seq.SetLoopCount(-1)
    for n in (plain, truthy):
        seq.AddAI(n)
    _install(s, _plist(s, "PRoot", (1, seq)))
    g = _ship("G")
    gated = _conditional(g, "Gated", cond, falsy)
    _install(g, _plist(g, "GRoot", (1, gated), (2, _sleaf(
        g, "GFallback", owner=owner, interval=0.03))))

    def falsy_leaves():
        ai_fields.set(falsy, "_is_active_in_tree", False)
        cond.SetStatus(0)

    def truthy_set():
        ai_fields.set(truthy, "_is_active_in_tree", True)

    actions = {
        5: truthy_set,
        12: falsy_leaves,
        20: lambda: cond.SetStatus(1),
    }
    return _scene_of(mp, [s, g], actions)


def _activation_edges(rec, ship_name):
    """{"on": n, "off": n}: how often a node of ship `ship_name` turned its
    `_is_active_in_tree` on / off from one tick's snapshot to the next."""
    key = repr(("obj", "ShipClass", ship_name))
    edges = {"on": 0, "off": 0}
    last = {}
    for _log, snap in rec.ticks:
        for nid, st in snap["ships"][key]["nodes"].items():
            v = st["_is_active_in_tree"]
            if nid in last and last[nid] != v:
                edges["on" if v is True else "off"] += 1
            last[nid] = v
    return edges


def test_the_activation_edge_reads_and_writes_like_the_stock_body():
    with _probing_conditions() as states:
        rec = awv.walk_case(_patched_activation_scene, 90)
    p = _activation_edges(rec, "P")
    assert p["on"] >= 10 and p["off"] >= 10, p     # the sequence moves along
    g = _activation_edges(rec, "G")
    assert g["off"] >= 2 and g["on"] >= 2, g       # the gate closes, reopens
    edges = _condition_edges(rec, "G")
    assert edges["off"] >= 1 and edges["on"] >= 1, edges
    assert _runs(states, 0) == [0, 1, 0, 1], _runs(states, 0)   # live
    assert rec.entries["activation_skips"] > 0, rec.entries


def _raising_activate_scene(mp):
    """A ConditionalAI whose ConditionScripts' Activate / Deactivate raise:
    swallowed inside ConditionScript.SetActive / SetInactive (as today), so
    the reconciliation goes on to the next node."""
    owner = awv.current()
    ai = _ai()

    class Raising:
        def Activate(self):
            raise _Boom("Activate")

        def Deactivate(self):
            raise _Boom("Deactivate")

    s = _ship("R")
    conds = []
    for k in range(2):
        c = ai.ConditionScript()
        ai_fields.set(c, "_instance", Raising())
        c.SetStatus(1)
        conds.append(c)
    gate = _gated(s, "RGate", conds, lambda a, b: US_ACTIVE if a else
                  US_DORMANT, _sleaf(s, "RLeaf", owner=owner, interval=0.02))
    _install(s, _plist(s, "RRoot", (1, gate),
                       (2, _sleaf(s, "RFallback", owner=owner,
                                  interval=0.03))))
    return _scene_of(mp, [s], {
        10: lambda: conds[0].SetStatus(0), 20: lambda: conds[0].SetStatus(1),
        30: lambda: conds[0].SetStatus(0), 40: lambda: conds[0].SetStatus(1)})


def test_a_condition_activate_that_raises_is_swallowed():
    rec = awv.walk_case(_raising_activate_scene, 50)
    log = rec.log()
    assert not [e for e in log if e[0] == "escaped"]
    raised = Counter(e[1] for e in log if e[0] == "raise")
    assert raised["cond.Activate"] >= 4 and raised["cond.Deactivate"] >= 4, \
        raised


def _nested_reconcile_scene(mp):
    """Hooks that start a nested ROOT walk from inside the root end: a
    condition's Activate (during _reconcile_active) walks another ship and,
    once, its own ship; GotFocus (during the flush) and LostFocus (during
    _reconcile_focus) each walk the own ship once. A nested root walk rebinds
    the module walk state and rewrites the root's own lists under the outer
    reconciliation."""
    drv = _driver()
    ai = _ai()
    clock = {"t": 1 / 60.0}
    once = set()
    other = _ship("Other")
    other_root = _plist(other, "OtherRoot",
                        (1, _leaf(other, "OtherLeaf", interval=0.0)))
    _install(other, other_root)
    s = _ship("Main")
    holder = {}

    def walk_own(tag):
        if tag not in once:
            once.add(tag)
            drv.tick_ai(holder["root"], clock["t"])

    class Hook:
        def Activate(self):
            drv.tick_ai(other_root, clock["t"])
            walk_own("activate")

        def Deactivate(self):
            drv.tick_ai(other_root, clock["t"])
    c = ai.ConditionScript()
    ai_fields.set(c, "_instance", Hook())
    c.SetStatus(1)
    owner = awv.current()
    leaf = _sleaf(s, "Leaf", owner=owner, interval=0.02)
    pre = _spre(s, "Pre", [0], leaf, owner=owner, interval=0.05)
    pre._preprocessing_instance.GotFocus = lambda: walk_own("got")
    pre._preprocessing_instance.LostFocus = lambda: walk_own("lost")
    gate = _gated(s, "Gate", [c], lambda a: US_ACTIVE if a else US_DORMANT,
                  pre)
    holder["root"] = _plist(s, "MainRoot", (1, gate),
                            (2, _sleaf(s, "Fallback", owner=owner,
                                       interval=0.03)))
    _install(s, holder["root"])

    def step(i):
        clock["t"] = (i + 1) / 60.0
        if i == 20:
            c.SetStatus(0)
        if i == 40:
            c.SetStatus(1)
        drv.tick_all_ai(clock["t"])
    return awv.synthetic_scene(mp, [s], step, extra_ships=[other])


def test_a_nested_root_walk_from_the_root_end():
    rec = awv.walk_case(_nested_reconcile_scene, 60)
    calls = rec.calls()
    assert calls["cond.Activate"] >= 2 and calls["cond.Deactivate"] >= 1
    assert calls["script.GotFocus"] >= 1 and calls["script.LostFocus"] >= 1

    def nested_walks(hook, ship):
        depth, found = 0, 0
        for e in rec.log():
            if e[:2] == ("call", hook):
                depth += 1
            elif e[:2] in (("ret", hook), ("raise", hook)):
                depth -= 1
            elif depth and awv.is_walk_of(e, ship):
                found += 1
        return found
    assert nested_walks("cond.Activate", "Other") >= 1
    assert nested_walks("cond.Activate", "Main") >= 1
    assert nested_walks("script.GotFocus", "Main") >= 1
    assert nested_walks("script.LostFocus", "Main") >= 1


# ── the preprocessor arity cache (Task 4 review) ─────────────────────────────

class _BadSig:
    """A callable whose inspect.signature raises TypeError (a bad
    __signature__): the arity probe's `except (TypeError, ValueError)`."""
    __signature__ = "not a signature"

    def __init__(self, inst):
        self.inst = inst

    def __call__(self, *a):
        awv.mark(self.inst.owner, "arity", "Weird", len(a))
        return 0


class _Multi:
    def __init__(self, ai, owner):
        self.pCodeAI = ai
        self.owner = owner
        self.Weird = _BadSig(self)

    def One(self, dEndTime):
        awv.mark(self.owner, "arity", "One", 1)
        return 0

    def Zero(self):
        awv.mark(self.owner, "arity", "Zero", 0)
        return 0

    def GetNextUpdateTime(self):
        return 0.03


def _arity_scene(mp):
    """The arity cache's paths: a 1-arg method, a 0-arg one (a miss on the
    method name), a stale entry (the 0-arg method replaced by a 1-arg one on
    the same instance under the same name: the cached 0 is used, the call
    raises TypeError and is swallowed), a callable whose signature cannot be
    taken (assumed 0-arg), the stale method named again after another (a
    miss: re-probed, 1), and a new instance under the same method name whose
    method takes no argument (a miss on the instance alone: 0)."""
    owner = awv.current()
    s = _ship("A")
    pre = _ai().PreprocessingAI_Create(s, "Pre")
    inst = _Multi(pre, owner)
    ai_fields.set(pre, "_preprocessing_instance", inst)
    ai_fields.set(pre, "_preprocessing_method", "One")
    pre.SetContainedAI(_leaf(s, "L", interval=0.02))
    _install(s, _plist(s, "Root", (1, pre)))

    def swap_zero():
        ai_fields.set(pre, "_preprocessing_method", "Zero")

    def stale():
        def zero_now_one(dEndTime):
            awv.mark(owner, "arity", "Stale", 1)
            return 0
        inst.Zero = zero_now_one

    def weird():
        ai_fields.set(pre, "_preprocessing_method", "Weird")

    def new_inst():
        ai_fields.set(pre, "_preprocessing_instance", _Multi(pre, owner))
    return _scene_of(mp, [s], {10: swap_zero, 20: stale, 30: weird,
                               35: swap_zero, 40: new_inst})


def test_the_preprocessor_arity_cache_paths():
    rec = awv.walk_case(_arity_scene, 60)
    by_tick = [(t, e[2:]) for t, (log, _s) in enumerate(rec.ticks)
               for e in log if e[:2] == ("mark", "arity")]
    for lo, hi, want in ((0, 10, ("One", 1)), (10, 20, ("Zero", 0)),
                         (20, 30, None), (30, 35, ("Weird", 0)),
                         (35, 40, ("Stale", 1)), (40, 60, ("Zero", 0))):
        got = {m for t, m in by_tick if lo <= t < hi}
        assert got == ({want} if want else set()), (lo, hi, got)
    errors = rec.ticks[-1][1]["errors"]
    assert any(k[1] == "TypeError" for k in errors), errors


# ── engine glue raising out of the walk (Task 4 review) ──────────────────────

class _SelectLike(Pre):
    """A SelectTarget-shaped preprocessor: a callable DamageEvent and a bound
    pCodeAI, so _tick_preprocessing calls _ensure_select_target_initialized.
    Uninitialised (the sentinel is never set: the scene's flaky stand-in
    does not call the real one), so the walk calls it every visit; also
    FireScript-shaped (`lWeapons`, `idTargetedSubsystem` in its own
    __dict__), so `_sync_fire_script_target_subsystem` is called too."""

    def __init__(self, ai, **kw):
        super().__init__(ai, **kw)
        self.lWeapons = []
        self.__dict__["idTargetedSubsystem"] = None

    def DamageEvent(self, pEvent):
        return None


def _glue_escape_scene(mp):
    """_sync_fire_script_target_subsystem and
    _ensure_select_target_initialized each raise once: the exception escapes
    the walk (and the roster) at the point Python's does. (A condition's
    status read was a third leg until Stage 5c Task 7: a condition is a
    TGCondition read from its row, which cannot raise; pre-flight PF1.)"""
    drv = _driver()
    counts = Counter()
    ships = []

    def flaky(name, nth, glue, orig):
        # Counts and raises only for a call the native walk would make
        # (awv.glue_gate). `_ensure`'s stand-in never calls the real one,
        # so the sentinel stays unset and the walk calls it every visit.
        def fn(*a):
            if not awv.glue_gate(glue, a):
                return orig(*a)
            counts[name] += 1
            if counts[name] == nth:
                raise _Boom(name)
            return None if orig is None else orig(*a)
        return fn
    # The walk calls both C bodies directly (Ruling OVR-1; the sync since
    # slice 3e): each stand-in runs in its place through the recorder's C
    # observer.
    awv.sync_stand_in(mp, lambda inst, body: flaky(
        "_sync_fire", 5, "_sync_fire_script_target_subsystem", body)(inst))
    ensure = flaky("_ensure_select", 9, "_ensure_select_target_initialized",
                   None)
    awv.select_stand_in(mp, lambda inst, body: ensure(inst))
    s1 = _ship("Sel")
    pre = _ai().PreprocessingAI_Create(s1, "SelPre")
    ai_fields.set(pre, "_preprocessing_instance", _SelectLike(pre, interval=0.05))
    ai_fields.set(pre, "_preprocessing_method", "PreUpdate")
    pre.SetContainedAI(_leaf(s1, "SelLeaf", interval=0.02))
    _install(s1, _plist(s1, "SelRoot", (1, pre)))
    ships.append(s1)

    class RaisingCond(_ai().TGCondition):
        """Was a non-TGCondition double whose GetStatus raised once; since
        Stage 5c Task 7 (plan P7, pre-flight PF1) every condition the walk
        reads is a TGCondition read from its row, which cannot raise, so
        this one only gates its ship's leaf."""

        def __init__(self):
            super().__init__()
            self.SetStatus(1)

    s2 = _ship("Cond")
    _install(s2, _plist(s2, "CondRoot",
                        (1, _gated(s2, "CondGate", [RaisingCond()], None,
                                   _leaf(s2, "CondLeaf")))))
    ships.append(s2)

    s3 = _ship("After")
    _install(s3, _plist(s3, "AfterRoot", (1, _leaf(s3, "AfterLeaf"))))
    ships.append(s3)
    return _scene_of(mp, ships)


def test_engine_glue_raising_escapes_the_walk():
    rec = awv.walk_case(_glue_escape_scene, 40)
    escaped = sorted(e[2] for e in rec.log() if e[0] == "escaped")
    assert escaped == ["_ensure_select", "_sync_fire"], escaped
