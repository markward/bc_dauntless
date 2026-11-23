"""Directed AI edge and builder scenes (native App layer Stage 9+10, Task 0,
R2; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§5 and §9 R2).

Each scene is a factory ``scene(mp)`` for ``ai_walk_vectors.run_scene``:
the 7c recorder logs every Python call the walk makes (with its arguments
and result) and snapshots every node after every tick. The scenes add
their own ``mark`` entries where the order of an edge's effects is the
contract:

* ``("mark", "hook", tag, cond-or-node state...)`` from a condition
  instance's ``Activate`` / ``Deactivate`` (the condition's ``IsActive()``
  read inside the hook: ``_active`` is written BEFORE the hook) and from a
  script instance's ``GotFocus`` / ``LostFocus`` (the node's ``HasFocus()``
  and focus latch read inside the hook: LostFocus runs before the latch is
  cleared);
* ``("mark", "tick", ...)`` the scene's own end-of-tick observations
  (a ship's collision flag, which builder blocks were built).

Our design (test scenes), not SDK behaviour; the SDK idioms they follow are
named per scene. :data:`SCENES` maps case name -> (factory, ticks).
"""
import sys
import types

from tests.helpers import ai_walk_vectors as awv
from tests.helpers import contract_vectors as cv
from tests.helpers import ai_fields

US_ACTIVE = 0
US_DONE = 1
US_DORMANT = 2
PS_NORMAL = 0


def _ai():
    from engine.appc import ai
    return ai


def _ship(name):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    return ship


class Leaf:
    """A PlainAI script: ``Update`` returns US_ACTIVE until `done_after`
    calls (then US_DONE); `on_update(n)` runs inside it; focus hooks mark
    the node's focus state as they run."""

    def __init__(self, node, tag, owner, interval=0.02, done_after=None,
                 on_update=None):
        self.pCodeAI = node
        self.tag = tag
        self.owner = owner
        self.interval = interval
        self.done_after = done_after
        self.on_update = on_update
        self.n = 0

    def Update(self):
        self.n += 1
        if self.on_update is not None:
            self.on_update(self.n)
        if self.done_after is not None and self.n >= self.done_after:
            return US_DONE
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return self.interval

    def GotFocus(self):
        node = self.pCodeAI
        awv.mark(self.owner, "hook", "GotFocus", self.tag,
                 node.HasFocus(), ai_fields.attr(node, "_got_focus_called"))

    def LostFocus(self):
        node = self.pCodeAI
        awv.mark(self.owner, "hook", "LostFocus", self.tag,
                 node.HasFocus(), ai_fields.attr(node, "_got_focus_called"))


class Pre(Leaf):
    """A preprocessor instance (``PreUpdate(dt)`` -> PS_NORMAL)."""

    def PreUpdate(self, dEndTime):
        self.n += 1
        if self.on_update is not None:
            self.on_update(self.n)
        return PS_NORMAL


class CondHook:
    """A ConditionScript instance: Activate / Deactivate mark the
    condition's IsActive() as read inside the hook, and run `on` once."""

    def __init__(self, tag, owner, on_activate=None):
        self.tag = tag
        self.owner = owner
        self.cond = None
        self.on_activate = on_activate

    def Activate(self):
        awv.mark(self.owner, "hook", "Activate", self.tag,
                 self.cond.IsActive())
        if self.on_activate is not None:
            fn, self.on_activate = self.on_activate, None
            fn()

    def Deactivate(self):
        awv.mark(self.owner, "hook", "Deactivate", self.tag,
                 self.cond.IsActive())


class FalsyHook(CondHook):
    """A condition instance that is FALSE by truthiness (``__bool__``):
    ConditionScript.SetActive tests ``if self._instance``, so its hooks
    are never called (spec §4.2 A2: ASK for a class with __bool__)."""

    def __bool__(self):
        return False


class LenHook(CondHook):
    """A condition instance with ``__len__`` 0: falsy the same way."""

    def __len__(self):
        return 0


class AskInstance:
    """A script instance that answers its hooks through ``__getattr__``
    (the ``_AIScriptInstance`` shape: ASK, spec §4.2 A2), marking each."""

    def __init__(self, node, tag, owner):
        self.__dict__["pCodeAI"] = node
        self.__dict__["tag"] = tag
        self.__dict__["owner"] = owner

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in ("GotFocus", "LostFocus", "Activate", "Deactivate"):
            node, tag, owner = self.pCodeAI, self.tag, self.owner

            def hook(*args):
                awv.mark(owner, "hook", name, tag, node.HasFocus(),
                         ai_fields.attr(node, "_got_focus_called"))
            return hook
        if name == "Update":
            return lambda *a: US_ACTIVE
        if name == "GetNextUpdateTime":
            return lambda *a: 0.02
        return lambda *a, **k: None


def _leaf(ship, name, owner, **kw):
    node = _ai().PlainAI_Create(ship, name)
    ai_fields.set(node, "_script_instance", Leaf(node, name, owner, **kw))
    return node


def _pre(ship, name, owner, contained, **kw):
    node = _ai().PreprocessingAI_Create(ship, name)
    ai_fields.set(node, "_preprocessing_instance", Pre(node, name, owner, **kw))
    ai_fields.set(node, "_preprocessing_method", "PreUpdate")
    node.SetContainedAI(contained)
    return node


def _plist(ship, name, *children):
    node = _ai().PriorityListAI_Create(ship, name)
    for prio, child in children:
        node.AddAI(child, prio)
    return node


def _cscript(tag, owner, status=1, hook_cls=CondHook, **kw):
    cond = _ai().ConditionScript()
    hook = hook_cls(tag, owner, **kw)
    hook.cond = cond
    ai_fields.set(cond, "_instance", hook)
    cond.SetStatus(status)
    return cond


def _gate(ship, name, conds, contained, eval_fn=None):
    node = _ai().ConditionalAI_Create(ship, name)
    for c in conds:
        node.AddCondition(c)
    node.SetEvaluationFunction(eval_fn or _all_on)
    node.SetContainedAI(contained)
    return node


def _all_on(*statuses):
    return US_ACTIVE if all(statuses) else US_DORMANT


def _scene(mp, ships, actions=None, after=None):
    """`actions[i]()` before tick i's walk; `after(i)` after it."""
    actions = actions or {}

    def step(i):
        if i in actions:
            actions[i]()
        from engine.appc import ai_driver
        ai_driver.tick_all_ai((i + 1) / 60.0)
        if after is not None:
            after(i)
    return awv.synthetic_scene(mp, ships, step)


# ── E1/E3: activation order on a ConditionalAI edge ─────────────────────────

def activate_order(mp):
    """Three ConditionScripts (hooked) and a bare TGCondition on one gate:
    each edge activates them in list order, ``_active`` set before the hook
    (the hook reads IsActive()); the first Activate adds a FOURTH condition
    to the gate mid-loop (AddCondition's late activation: the running loop
    keeps the tuple it read). The gate closes (a condition drops) and
    reopens twice, and the ship's tree is finally cleared (detach)."""
    owner = awv.current()
    s = _ship("Order")
    late = []

    def add_late():
        c = _cscript("late", owner)
        late.append(c)
        gate.AddCondition(c)
    c0 = _cscript("c0", owner, on_activate=add_late)
    c1 = _cscript("c1", owner)
    bare = _ai().TGCondition()
    bare.SetStatus(1)
    c2 = _cscript("c2", owner)
    gate = _gate(s, "Gate", [c0, c1, bare, c2],
                 _leaf(s, "Inner", owner, interval=0.02))
    s.SetAI(_plist(s, "Root", (1, gate),
                   (2, _leaf(s, "Fallback", owner, interval=0.03))))
    return _scene(mp, [s], {
        6: lambda: c1.SetStatus(0), 12: lambda: c1.SetStatus(1),
        18: lambda: bare.SetStatus(0), 24: lambda: bare.SetStatus(1),
        30: lambda: s.ClearAI()})


# ── a condition shared by two nodes ─────────────────────────────────────────

def shared_condition(mp):
    """One ConditionScript on two ConditionalAIs (two ships): its Activate
    runs once per node edge (twice when both open), its Deactivate once per
    closing node."""
    owner = awv.current()
    shared = _cscript("shared", owner)
    ships, keys = [], []
    for k in range(2):
        s = _ship("Share%d" % k)
        key = _cscript("key%d" % k, owner)
        keys.append(key)
        gate = _gate(s, "G%d" % k, [shared, key],
                     _leaf(s, "In%d" % k, owner, interval=0.02))
        s.SetAI(_plist(s, "R%d" % k, (1, gate),
                       (2, _leaf(s, "Out%d" % k, owner, interval=0.03))))
        ships.append(s)
    return _scene(mp, ships, {
        5: lambda: keys[0].SetStatus(0), 9: lambda: keys[1].SetStatus(0),
        13: lambda: keys[0].SetStatus(1), 17: lambda: keys[1].SetStatus(1),
        21: lambda: shared.SetStatus(0), 25: lambda: shared.SetStatus(1)})


# ── E4: a rebind before the GotFocus flush; LostFocus then the latch ────────

def rebind_before_flush(mp):
    """A preprocessor P over a leaf L under a gate. On the walk that gives
    them focus, L's Update rebinds P's preprocessing instance AND its own
    script instance (the GotFocus flush at the root end calls the
    instances captured at queue time); the gate closes (LostFocus on the
    CURRENT instances, run while HasFocus() is still 1, then the latch
    clears) and reopens (GotFocus on the new ones)."""
    owner = awv.current()
    s = _ship("Rebind")
    holder = {}

    def rebind(n):
        if n == 1:
            p, leaf = holder["p"], holder["l"]
            ai_fields.set(p, "_preprocessing_instance", Pre(p, "P.new", owner, interval=0.05))
            ai_fields.set(leaf, "_script_instance",
                          Leaf(leaf, "L.new", owner, interval=0.02))
    leaf = _ai().PlainAI_Create(s, "L")
    ai_fields.set(leaf, "_script_instance",
                  Leaf(leaf, "L.old", owner, interval=0.02, on_update=rebind))
    p = _pre(s, "P", owner, leaf, interval=0.05)
    p._preprocessing_instance.tag = "P.old"
    holder.update(p=p, l=leaf)
    key = _cscript("key", owner)
    gate = _gate(s, "Gate", [key], p)
    s.SetAI(_plist(s, "Root", (1, gate),
                   (2, _leaf(s, "Fallback", owner, interval=0.03))))
    return _scene(mp, [s], {
        8: lambda: key.SetStatus(0), 14: lambda: key.SetStatus(1),
        20: lambda: key.SetStatus(0)})


# ── B-E5: ClearAI on a Warp leaf (collisions re-enabled) ────────────────────

def warp_clear_ai(mp):
    """The SDK ``AI.PlainAI.Warp`` script as a ship's root under a gate.
    Before tick 4 the script is put in the state its own Update leaves after
    disabling collisions (``bCollisionsDisabled = 1``,
    ``SetCollisionsOn(0)``, Warp.py's warp-blindly branch); at tick 10 the
    ship's AI is cleared: detach dispatches Warp.LostFocus, which re-enables
    collisions. Each tick marks the ship's CanCollide()."""
    from tests.helpers import sdk_ai_world
    owner = awv.current()
    sdk_ai_world.retire_previous_side()
    (ship,), _target = sdk_ai_world.world()
    warp = _ai().PlainAI_Create(ship, "WarpLeaf")
    warp.SetScriptModule("Warp")
    key = _cscript("key", owner)
    ship.SetAI(_plist(ship, "WarpRoot", (1, _gate(ship, "WarpGate", [key],
                                                  warp))))
    def disable():
        inst = warp.GetScriptInstance()
        inst.bCollisionsDisabled = 1
        ship.SetCollisionsOn(0)

    def after(i):
        awv.mark(owner, "tick", "collisions", ship.CanCollide(),
                 ship.GetAI() is not None)
    return _scene(mp, [ship], {4: disable, 10: lambda: ship.ClearAI()},
                  after)


# ── the HelmMenuHandlers graft: ClearAI(0, old) then re-activation ──────────

def helm_graft(mp):
    """HelmMenuHandlers.OverrideAIInternal's idiom (SDK
    Bridge/HelmMenuHandlers.py, the fleet override): a new
    ``FleetCommandOverrideAI`` priority list takes the OLD tree at priority
    2 and the order at 1; ``ClearAI(0, old)`` detaches the old tree (not
    deleted), ``SetAI(override)`` installs. The order finishes (US_DONE) and
    the override falls back to the old tree: its gate and leaf re-activate
    and re-focus (Activate / GotFocus again). Later the override is replaced
    the same way a second time."""
    owner = awv.current()
    ai = _ai()
    s = _ship("Helm")
    key = _cscript("key", owner)
    old = _plist(s, "OldRoot", (1, _gate(s, "OldGate", [key],
                                         _leaf(s, "OldLeaf", owner))))
    s.SetAI(old)

    def override(tag):
        def go():
            p_old = s.GetAI()
            ov = ai.PriorityListAI_Create(s, "FleetCommandOverrideAI")
            ov.SetInterruptable(1)
            if p_old:
                ov.AddAI(p_old, 2)
            ov.AddAI(_leaf(s, "Order" + tag, owner, done_after=4), 1)
            s.ClearAI(0, p_old)
            s.SetAI(ov)
        return go
    return _scene(mp, [s], {6: override("A"), 22: override("B")})


# ── B-E5: a root ending US_DONE ─────────────────────────────────────────────

def root_done(mp):
    """Three roots end US_DONE: still installed (``ClearAI`` called, which
    announces ET_AI_DONE through ``fire_ai_done``); replaced by its own last
    Update (no ClearAI: not installed); a ship whose instance ``ClearAI`` is
    None (not consulted since Ruling OVR-1 slice 4g, consent #8: the root
    end calls ShipClass's C ClearAI, as for the first; until then
    ``fire_ai_done`` was called directly). Each done root's leaf has focus
    and a hooked gate, so the detach's LostFocus / Deactivate show."""
    owner = awv.current()
    ai = _ai()
    ships = []

    def done_tree(s, tag, **kw):
        key = _cscript("key" + tag, owner)
        seq = ai.SequenceAI_Create(s, "Seq" + tag)
        seq.SetLoopCount(1)
        seq.AddAI(_gate(s, "Gate" + tag, [key],
                        _leaf(s, "Leaf" + tag, owner, **kw)))
        return seq

    inst = _ship("Installed")
    inst.SetAI(done_tree(inst, "I", done_after=3))
    ships.append(inst)

    handed = _ship("Handed")

    def hand(n):
        if n == 3:
            handed.SetAI(_plist(handed, "Next", (1, _leaf(handed, "NextLeaf",
                                                         owner))))
    handed.SetAI(done_tree(handed, "H", done_after=3, on_update=hand))
    ships.append(handed)

    noclear = _ship("NoClear")
    noclear.SetAI(done_tree(noclear, "N", done_after=3))
    noclear.ClearAI = None          # not consulted: the C ClearAI runs
    ships.append(noclear)
    return _scene(mp, ships)


# ── B-builder: diamond, cycle, missing function, None root ──────────────────

def builder(mp):
    """Four BuilderAIs (one per ship) over one synthetic module: a diamond
    (A; B and C on A; D on B and C, with dependency-object kwargs; blocks
    added out of topological order), a cycle (activation fails), a block
    naming a missing function (fails), and a last block returning None
    (fails). Each tick marks every builder's activation state."""
    owner = awv.current()
    ai = _ai()
    mod = types.ModuleType("_ai_edge_builder_mod")
    built = []

    def make(tag):
        def fn(pShip, *deps, **kw):
            built.append(tag)
            awv.mark(owner, "built", tag, [d.GetName() for d in deps],
                     [[k, cv.hexify(v)] for k, v in sorted(kw.items())])
            return _leaf(pShip, "Built" + tag, owner)
        return fn
    for tag in "ABCDXYZ":
        setattr(mod, "BuilderCreate" + tag, make(tag))

    def none_root(pShip, *deps, **kw):
        awv.mark(owner, "built", "None", len(deps), sorted(kw.items()))
    mod.BuilderCreateNone = none_root
    mp.setitem(sys.modules, mod.__name__, mod)

    builders = []

    def b(name, blocks, deps, objs=()):
        s = _ship(name)
        node = ai.BuilderAI_Create(s, name + "Builder", mod.__name__)
        for blk, fn in blocks:
            node.AddAIBlock(blk, fn)
        for child, parent in deps:
            node.AddDependency(child, parent)
        for blk, attr, value in objs:
            node.AddDependencyObject(blk, attr, value)
        s.SetAI(_plist(s, name + "Root", (1, node),
                       (2, _leaf(s, name + "Fallback", owner))))
        builders.append(node)
        return s
    ships = [
        b("Diamond", [("d", "BuilderCreateD"), ("b", "BuilderCreateB"),
                      ("a", "BuilderCreateA"), ("c", "BuilderCreateC")],
          [("d", "b"), ("d", "c"), ("b", "a"), ("c", "a")],
          [("d", "fRange", 2.5), ("b", "sName", "x"), ("d", "iCount", 3)]),
        b("Cycle", [("x", "BuilderCreateX"), ("y", "BuilderCreateY")],
          [("x", "y"), ("y", "x")]),
        b("Missing", [("a", "BuilderCreateA"), ("m", "NoSuchFunction")],
          [("m", "a")]),
        b("NoneRoot", [("z", "BuilderCreateZ"), ("n", "BuilderCreateNone")],
          [("n", "z")]),
    ]

    def after(i):
        awv.mark(owner, "tick", "builders",
                 [(ai_fields.attr(n, "_activated"), ai_fields.attr(n, "_activation_failed"),
                   n.__dict__.get("_activation_error"),
                   ai_fields.attr(n, "_status")) for n in builders])
    return _scene(mp, ships, after=after)


# ── A2: a condition instance false by truthiness; an ASK focus instance ─────

def falsy_condition(mp):
    """Conditions whose instances are falsy (``__bool__`` / ``__len__``)
    beside a truthy one: ConditionScript.SetActive tests the instance by
    truthiness, so only the truthy one's Activate runs; the gate opens and
    closes twice."""
    owner = awv.current()
    s = _ship("Falsy")
    fb = _cscript("bool", owner, hook_cls=FalsyHook)
    fl = _cscript("len", owner, hook_cls=LenHook)
    ok = _cscript("ok", owner)
    gate = _gate(s, "Gate", [fb, fl, ok], _leaf(s, "Inner", owner))
    s.SetAI(_plist(s, "Root", (1, gate), (2, _leaf(s, "Fb", owner))))
    return _scene(mp, [s], {6: lambda: ok.SetStatus(0),
                            12: lambda: ok.SetStatus(1),
                            18: lambda: ok.SetStatus(0)})


def ask_focus(mp):
    """Focus on nodes whose instances answer through ``__getattr__``: the
    stock ``_AIScriptInstance`` data bag (its hooks are no-op lambdas; its
    ``_data`` shows in no log) and an :class:`AskInstance` that marks each
    hook; a ConditionScript whose instance is an AskInstance (Activate /
    Deactivate answered through __getattr__). The gate closes and reopens,
    then the AI is cleared."""
    owner = awv.current()
    ai = _ai()
    s = _ship("Ask")
    bag = ai.PlainAI_Create(s, "Bag")
    bag.GetScriptInstance()                 # the stock data bag
    ask = ai.PlainAI_Create(s, "AskLeaf")
    ai_fields.set(ask, "_script_instance", AskInstance(ask, "leaf", owner))
    pre = ai.PreprocessingAI_Create(s, "AskPre")
    ai_fields.set(pre, "_preprocessing_instance", Pre(pre, "pre", owner, interval=0.05))
    ai_fields.set(pre, "_preprocessing_method", "PreUpdate")
    pre.SetContainedAI(ask)
    cond = ai.ConditionScript()
    ai_fields.set(cond, "_instance", AskInstance(None, "cond", owner))
    cond._instance.__dict__["pCodeAI"] = bag
    cond.SetStatus(1)
    seq = ai.SequenceAI_Create(s, "Both")
    seq.SetLoopCount(-1)
    seq.AddAI(_gate(s, "Gate", [cond], pre))
    s.SetAI(_plist(s, "Root", (1, seq), (2, bag)))
    return _scene(mp, [s], {6: lambda: cond.SetStatus(0),
                            12: lambda: cond.SetStatus(1),
                            20: lambda: s.ClearAI()})


#: case name -> (scene factory, ticks).
SCENES = {
    "activate_order": (activate_order, 36),
    "shared_condition": (shared_condition, 30),
    "rebind_before_flush": (rebind_before_flush, 26),
    "warp_clear_ai": (warp_clear_ai, 16),
    "helm_graft": (helm_graft, 40),
    "root_done": (root_done, 12),
    "builder": (builder, 6),
    "falsy_condition": (falsy_condition, 24),
    "ask_focus": (ask_focus, 26),
}
