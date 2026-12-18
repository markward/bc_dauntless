"""The C runtime phase 2 AI node behaviour contract's recorder (phase 2,
Task 3: r3 §6 A1-A8, A10; plan docs/superpowers/plans/2026-11-21-c-
runtime-phase2-native-objects.md). One fixture,
``tests/fixtures/p2_ai_node_behaviour_vectors.json.gz``, recorded by
``python -m tests.helpers.p2_ai_scenes --record``.

It REPLACES ``ai_row_init_vectors`` (a representation contract: rows and
``__dict__`` keys; spec §10, Mark "Yes, both") with behaviour at the App
level:

* ``fresh`` (A8): a fresh object of every stock AI / condition class
  (the retired ai_row_dump's twelve), built through App (``App.*_Create`` where the
  App binds a factory, else ``App.<Class>``), each through its App getters
  (name, ship, focus, active, paused, interruptable, contained AI, loop
  count, the tree, the nodes of it with focus; a condition's status and
  active), and the ``GetID`` / ``GetObjID`` sequence as offsets from the
  case's first.
* ``build_fedattack`` / ``build_nonfedattack`` (A8): a stock compound's
  ``CreateAI`` on tests/helpers/sdk_ai_world's ship, installed by
  ``SetAI`` and walked by one game-loop tick (the BuilderAI builds its
  blocks at its first walk): every node in ``GetAllAIsInTree`` order with
  its SDK class (``isinstance`` on App's classes), name, ID offset from the
  root and getters; each ConditionalAI's conditions (state probe
  ``_conditions``) with ObjID offset, status, active; every node's
  external-function registry (state probe ``_external_functions``; a
  CodeID as the condition it names).
* Directed scenes on ships in one set (``App.ShipClass_Create``), ticked
  by the game's loop (``GameLoop.tick``: the AI walk), every script an
  SDK-shaped module (``AI.PlainAI.P2Leaf`` through
  ``PlainAI.SetScriptModule``; the ``P2Cond`` ConditionScript through
  ``ConditionScript_Create``; a preprocessor through
  ``SetPreprocessingMethod(instance, name)``), every hook logging, in call
  order, what it reads through the App surface inside the hook
  (``HasFocus``, ``IsActive``, ``GetStatus``, its PS_* return). Per tick:
  the hooks that ran, the tree (every node's ``IsActive`` / ``HasFocus`` /
  ``IsPaused``, every condition's ``GetStatus`` / ``IsActive``), the
  ship's ``GetAI``, and the events posted (ET_AI_CONDITION_CHANGED with
  its int, ET_AI_DONE with the AI it names). Scenes:

  - ``activation`` (A2, A3): a gate of two hooked ConditionScripts and a
    bare TGCondition over a preprocessor over a leaf, a fallback leaf; the
    gate's conditions toggled; a condition added mid-walk; ClearAI.
  - ``external_functions`` (A1): RegisterExternalFunctions through
    AddCondition (CodeID mappings), BaseAI's ``{"Name": ...}``,
    duplicates, ``CallExternalFunction`` over ``GetAllAIsInTree()[1:]``
    (the SelectTarget idiom), a missing function and a missing method,
    Unregister by key and by None: pinned by the hook log alone (which
    script methods each call reached, in order).
  - ``handlers`` (A2): a TGCondition's AddHandler (dedupe), SetStatus
    inactive / active, a bool, a float, the same status, RemoveHandler
    (first match), a handler freed mid-list, a ConditionEventCreator's
    event at the tick queue's drain.
  - ``preprocessor_statuses``: a preprocessor returning PS_NORMAL,
    PS_SKIP_ACTIVE, PS_SKIP_DORMANT, PS_NORMAL, then PS_DONE (lethal) under
    a priority list with a fallback, and one heading a ship's tree.
  - ``sequence_random_reset`` (A4, A10): a looping SequenceAI, a RandomAI
    (its pick from the RNG), AddAI mid-cycle, Pause / Unpause, Reset,
    ForceUpdate.
  - ``teardown`` (A5, A7): SetAI replacing a tree, the HelmMenuHandlers
    graft (``ClearAI(0, old)`` + an override holding the old tree), a root
    ending US_DONE, ClearAI.

SEAMS -- BINDING:

* Task 17: the scripts are reached the SDK's way only (``SetScriptModule``
  imports ``AI.PlainAI.<name>`` from ``sys.modules``;
  ``ConditionScript_Create`` imports its module by name; the preprocessor
  is passed to ``SetPreprocessingMethod``), and each hook is called by
  name as today (spec §3); the walk is ``GameLoop.tick``; the builds use
  tests/helpers/sdk_ai_world; ``App.ArtificialIntelligence``,
  ``App.TGCondition`` and ``App.ConditionEventCreator`` stay constructible
  from Python (no App factory binds them); the state probe entries
  ``_conditions`` and ``_external_functions`` are repointed by Task 17.
* Task 5 (and 8, 17): ID offsets. ``GetID`` / ``GetObjID`` are recorded as
  offsets within a case, so the contract pins the ALLOCATION ORDER of
  AI ids (one counter for nodes) and object ids (one counter shared by
  TGObjects and conditions): a native factory must hand out the next id
  in the same order (r1 §7 trap 7), or the fresh / build cases move.
* Tasks 8, 9, 10, 11, 12, 14, 15, 16, 17 and 19 (every task whose code
  posts an event this fixture observes): every event is observed by the
  ``App.g_kEventManager.AddEvent`` spy (tests/helpers/p2_surface.Events,
  installed on the manager by attribute). Native code that posts (a
  callout included) must post through ``App.g_kEventManager.AddEvent``,
  looked up at call time, or the task repoints the spy in the same
  commit, with the vectors unmoved.

RNG: ``sequence_random_reset``'s RandomAI pick (the C game stream since
Task 4; ``random.choice`` before) is RNG-dependent: measured, the replay
seeded 7 instead of SEED moves ``sequence_random_reset`` and nothing else
(the stock builds' records are seed-independent since fix round 1, which
dropped the registry-table and focus-list reads). Task 4's switch did NOT
move it: SEED seeds both, and the C pick is CPython's ``choice``. Labels: nodes and conditions by
their SDK names (unique per scene), ships by name. A moved vector is
BLOCKED (spec §10): diagnose, then Mark rules; never re-record it.
"""
from __future__ import annotations

import gc
import sys
import types

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw

FORMAT = 1
SEED = 20261121

US_ACTIVE = 0
US_DONE = 1
US_DORMANT = 2

#: The hook log of the running scene: [tag, hook, reads...].
LOG = []
#: Leaf name -> Update calls after which it returns US_DONE.
DONE_AFTER = {}


def _ai():
    """The App namespace: every node, condition and ship is built through
    App's factories and App's classes (App.*_Create, App.<Class>), never
    engine.appc.ai directly."""
    return App


# ── SDK-shaped scripts ──────────────────────────────────────────────────────

class P2Leaf:
    """A PlainAI script (BaseAI's shape): Update returns US_ACTIVE until its
    leaf's DONE_AFTER count; focus hooks log the node's focus as read
    inside them; SetTarget is its external function."""

    def __init__(self, pCodeAI):
        self.pCodeAI = pCodeAI
        self.n = 0
        self.pCodeAI.RegisterExternalFunction("SetTarget",
                                              {"Name": "SetTarget"})

    def _tag(self):
        return self.pCodeAI.GetName()

    def Update(self):
        self.n += 1
        LOG.append([self._tag(), "Update", self.n])
        after = DONE_AFTER.get(self._tag())
        if after is not None and self.n >= after:
            return US_DONE
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return 0.05

    def GotFocus(self):
        LOG.append([self._tag(), "GotFocus", self.pCodeAI.HasFocus()])

    def LostFocus(self):
        LOG.append([self._tag(), "LostFocus", self.pCodeAI.HasFocus()])

    def Activate(self):
        LOG.append([self._tag(), "Activate", self.pCodeAI.IsActive()])

    def Reset(self):
        LOG.append([self._tag(), "Reset"])
        self.n = 0

    def SetTarget(self, *args):
        LOG.append([self._tag(), "SetTarget", list(args)])


class P2Cond:
    """A ConditionScript instance (Conditions/*.py's shape): Activate /
    Deactivate log IsActive() as read inside them; it registers SetTarget
    as a CodeID external function on the AI that adds it."""

    def __init__(self, pCodeCondition, tag):
        self.pCodeCondition = pCodeCondition
        self.tag = tag

    def Activate(self):
        LOG.append([self.tag, "Activate", self.pCodeCondition.IsActive()])

    def Deactivate(self):
        LOG.append([self.tag, "Deactivate",
                    self.pCodeCondition.IsActive()])

    def RegisterExternalFunctions(self, pAI):
        pAI.RegisterExternalFunction("SetTarget", {
            "CodeID": self.pCodeCondition.GetObjID(),
            "FunctionName": "SetTarget"})

    def SetTarget(self, *args):
        LOG.append([self.tag, "SetTarget", list(args)])


#: Preprocessor tag -> the PS_* statuses its PreUpdate returns in turn
#: (the last repeats); absent: PS_NORMAL.
PRE_STATUSES = {}


class P2Pre:
    """A preprocessor instance: PreUpdate logs and returns its scripted
    status (PRE_STATUSES), PS_NORMAL by default."""

    def __init__(self, tag):
        self.tag = tag
        self.pCodeAI = None
        self.n = 0

    def PreUpdate(self, dEndTime):
        script = PRE_STATUSES.get(self.tag) or (0,)
        status = script[min(self.n, len(script) - 1)]
        self.n += 1
        LOG.append([self.tag, "PreUpdate", status])
        return status

    def GetNextUpdateTime(self):
        return 0.05

    def GotFocus(self):
        LOG.append([self.tag, "GotFocus", self.pCodeAI.HasFocus()])

    def LostFocus(self):
        LOG.append([self.tag, "LostFocus", self.pCodeAI.HasFocus()])

    def Reset(self):
        LOG.append([self.tag, "Reset"])


class P2Handler:
    """A TGConditionHandler: ConditionChanged logs the status it reads."""

    def __init__(self, tag):
        self.tag = tag

    def ConditionChanged(self, cond):
        LOG.append([self.tag, "ConditionChanged", cond.GetStatus()])


def _install_modules(mp):
    import AI.PlainAI  # noqa: F401  the package the SDK loader serves
    leaf = types.ModuleType("AI.PlainAI.P2Leaf")
    leaf.P2Leaf = P2Leaf
    mp.setitem(sys.modules, "AI.PlainAI.P2Leaf", leaf)
    cond = types.ModuleType("P2Cond")
    cond.P2Cond = P2Cond
    mp.setitem(sys.modules, "P2Cond", cond)


# ── the scene ───────────────────────────────────────────────────────────────

class Scene:
    def __init__(self, mp):
        self.w = pw.World(mp, "P2AI")
        self.labels = self.w.labels
        self.rows = []
        self.roots = []
        self.conds = []
        self.ships = []
        mp.setattr(self.w.events, "extra", self._extra)
        del LOG[:]
        DONE_AFTER.clear()
        PRE_STATUSES.clear()

    def _extra(self, evt):
        out = pw.payload(evt, self.labels)
        if int(evt.GetEventType()) == App.ET_AI_DONE:
            node = App.ArtificialIntelligence_GetAIByID(evt.GetInt())
            out.append(["ai", ps.enc(node, self.labels)])
        return out

    def ship(self, name):
        s = App.ShipClass_Create(name)
        self.w.set.AddObjectToSet(s, name)
        self.labels.name(s, name)
        self.ships.append(s)
        return s

    def leaf(self, ship, name, done_after=None):
        node = _ai().PlainAI_Create(ship, name)
        node.SetScriptModule("P2Leaf")
        self.labels.name(node, name)
        if done_after is not None:
            DONE_AFTER[name] = done_after
        return node

    def pre(self, ship, name, contained):
        node = _ai().PreprocessingAI_Create(ship, name)
        inst = P2Pre(name)
        node.SetPreprocessingMethod(inst, "PreUpdate")
        node.SetContainedAI(contained)
        self.labels.name(node, name)
        return node

    def cond(self, tag, status=1):
        c = _ai().ConditionScript_Create("P2Cond", "P2Cond", tag)
        self.labels.name(c, tag)
        c.SetStatus(status)
        self.conds.append(c)
        return c

    def bare(self, tag, status=1):
        c = App.TGCondition()
        self.labels.name(c, tag)
        c.SetStatus(status)
        self.conds.append(c)
        return c

    def gate(self, ship, name, conds, contained):
        node = _ai().ConditionalAI_Create(ship, name)
        for c in conds:
            node.AddCondition(c)
        node.SetEvaluationFunction(_all_on)
        node.SetContainedAI(contained)
        self.labels.name(node, name)
        return node

    def plist(self, ship, name, *children):
        node = _ai().PriorityListAI_Create(ship, name)
        for prio, child in children:
            node.AddAI(child, prio)
        self.labels.name(node, name)
        return node

    def tree(self):
        out = []
        for s in self.ships:
            root = s.GetAI()
            nodes = [] if root is None else root.GetAllAIsInTree()
            out.append([ps.enc(s, self.labels), ps.enc(root, self.labels),
                        [[ps.enc(n, self.labels), ps.call(n, "IsActive"),
                          ps.call(n, "HasFocus"), ps.call(n, "IsPaused")]
                         for n in nodes]])
        out.append([[ps.enc(c, self.labels), ps.call(c, "GetStatus"),
                     ps.call(c, "IsActive")] for c in self.conds])
        return out

    def note(self, tag, value=None):
        self.rows.append(["op", tag, ps.enc(value, self.labels),
                          _take_log(), self.w.take()])

    def run(self, n, actions=None):
        actions = actions or {}
        for k in range(n):
            if k in actions:
                actions[k]()
                self.note("action@%d" % k)
            self.w.tick()
            self.rows.append(["tick", k, _take_log(), self.tree(),
                              self.w.take()])


def _take_log():
    out = list(LOG)
    del LOG[:]
    return cv.hexify(out)


def _all_on(*statuses):
    return US_ACTIVE if all(statuses) else US_DORMANT


def _activation(mp):
    sc = Scene(mp)
    s = sc.ship("Order")
    c0, c1 = sc.cond("c0"), sc.cond("c1")
    bare = sc.bare("bare")
    inner = sc.leaf(s, "Inner")
    pre = sc.pre(s, "Pre", inner)
    gate = sc.gate(s, "Gate", [c0, c1, bare], pre)
    root = sc.plist(s, "Root", (1, gate), (2, sc.leaf(s, "Fallback")))
    s.SetAI(root)
    sc.note("SetAI")

    def add_late():
        gate.AddCondition(sc.cond("late"))
    sc.run(40, {4: lambda: c1.SetStatus(0), 9: lambda: c1.SetStatus(1),
                14: lambda: bare.SetStatus(0), 18: add_late,
                22: lambda: bare.SetStatus(1),
                27: lambda: sc.conds[-1].SetStatus(0),
                31: lambda: sc.conds[-1].SetStatus(1),
                35: lambda: s.ClearAI()})
    return sc.rows


def _external(mp):
    """External functions through the hook log only: what each
    CallExternalFunction reached, in order (no registry read)."""
    sc = Scene(mp)
    s = sc.ship("Ext")
    c0, c1 = sc.cond("x0"), sc.cond("x1")
    leaf = sc.leaf(s, "XLeaf")
    gate = sc.gate(s, "XGate", [c0, c1], leaf)
    root = sc.plist(s, "XRoot", (1, gate), (2, sc.leaf(s, "XOther")))
    s.SetAI(root)
    sc.run(3)
    nodes = root.GetAllAIsInTree()

    def call_all(tag):
        for n in nodes[1:]:
            n.CallExternalFunction("SetTarget", tag)
        sc.note("CallExternalFunction SetTarget %s over [1:]" % tag)
    call_all("Target")
    for n in nodes[1:]:
        n.CallExternalFunction("NoSuchFunction", 1)
    sc.note("CallExternalFunction NoSuchFunction")
    gate.RegisterExternalFunction("SetTarget", {
        "CodeID": c0.GetObjID(), "FunctionName": "SetTarget"})
    leaf.RegisterExternalFunction("SetTarget", {"Name": "SetTarget"})
    sc.note("duplicate registrations")
    call_all("after_duplicates")
    leaf.RegisterExternalFunction("Missing", {"Name": "NoSuchMethod"})
    leaf.CallExternalFunction("Missing")
    sc.note("a mapping naming a missing method")
    gate.UnregisterExternalFunction("SetTarget", {
        "CodeID": c1.GetObjID(), "FunctionName": "SetTarget"})
    call_all("after_unregister_key")
    leaf.UnregisterExternalFunction("SetTarget", None)
    call_all("after_unregister_none")
    sc.run(3)
    return sc.rows


def _handlers(mp):
    sc = Scene(mp)
    c = sc.bare("h")
    h1, h2, h3 = P2Handler("h1"), P2Handler("h2"), P2Handler("h3")
    ops = [
        ("AddHandler h1", lambda: c.AddHandler(h1)),
        ("AddHandler h1 again", lambda: c.AddHandler(h1)),
        ("AddHandler h2", lambda: c.AddHandler(h2)),
        ("AddHandler h3", lambda: c.AddHandler(h3)),
        ("SetStatus 0 inactive", lambda: c.SetStatus(0)),
        ("SetActive", lambda: c.SetActive()),
        ("SetStatus True", lambda: c.SetStatus(True)),
        ("SetStatus 1 same", lambda: c.SetStatus(1)),
        ("SetStatus 2", lambda: c.SetStatus(2)),
        ("SetStatus 2.7", lambda: c.SetStatus(2.7)),
        ("RemoveHandler h2", lambda: c.RemoveHandler(h2)),
        ("RemoveHandler h2 again", lambda: c.RemoveHandler(h2)),
        ("SetStatus 0", lambda: c.SetStatus(0)),
        ("SetInactive", lambda: c.SetInactive()),
        ("SetStatus 1 inactive", lambda: c.SetStatus(1)),
        ("SetActive again", lambda: c.SetActive()),
    ]
    for tag, fn in ops:
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        sc.note(tag, res)
    del h1
    gc.collect()
    c.SetStatus(0)
    sc.note("h1 freed, SetStatus 0")
    creator = App.ConditionEventCreator()
    evt = App.TGIntEvent_Create()
    evt.SetEventType(App.ET_AI_CONDITION_CHANGED)
    evt.SetInt(77)
    evt.SetSource(c)
    evt.SetDestination(c)
    creator.SetEvent(evt)
    c2 = sc.bare("ec")
    c2.SetStatus(0)
    creator.AddCondition(c2)
    sc.note("ConditionEventCreator.AddCondition", c2.IsActive())
    c2.SetStatus(1)
    sc.note("SetStatus 1 (queued)")
    sc.run(2)
    creator.RemoveCondition(c2)
    c2.SetStatus(0)
    sc.note("RemoveCondition, SetStatus 0")
    sc.run(2)
    return sc.rows


def _sequence(mp):
    sc = Scene(mp)
    s = sc.ship("Seq")
    seq = _ai().SequenceAI_Create(s, "Sequence")
    sc.labels.name(seq, "Sequence")
    seq.SetLoopCount(2)
    for i in range(3):
        seq.AddAI(sc.leaf(s, "S%d" % i, done_after=2))
    rnd = _ai().RandomAI_Create(s, "Random")
    sc.labels.name(rnd, "Random")
    for i in range(3):
        rnd.AddAI(sc.leaf(s, "R%d" % i, done_after=3))
    root = sc.plist(s, "SRoot", (1, seq), (2, rnd))
    s.SetAI(root)
    sc.note("SetAI", [seq.GetLoopCount(), seq.GetAI(1)])
    leaf_s1 = seq.GetAI(1)
    sc.run(60, {
        8: lambda: leaf_s1.Pause(),
        14: lambda: leaf_s1.Unpause(),
        30: lambda: rnd.AddAI(sc.leaf(s, "R3", done_after=2)),
        38: lambda: seq.Reset(),
        44: lambda: (leaf_s1.Reset(), leaf_s1.ForceUpdate()),
        50: lambda: root.Reset()})
    return sc.rows


def _preprocessor_statuses(mp):
    """A preprocessor cycling every PS_* status through the walk: NORMAL
    (the contained AI runs), SKIP_ACTIVE, SKIP_DORMANT (the fallback takes
    focus), NORMAL again, then DONE (lethal: the preprocessor ends, and
    with it the tree it heads); a second ship whose preprocessor is the
    ROOT ends DONE at once."""
    PS = App.PreprocessingAI
    sc = Scene(mp)
    s = sc.ship("PreShip")
    PRE_STATUSES["Pre"] = ((PS.PS_NORMAL,) * 4 + (PS.PS_SKIP_ACTIVE,) * 4
                           + (PS.PS_SKIP_DORMANT,) * 4 + (PS.PS_NORMAL,) * 4
                           + (PS.PS_DONE,))
    pre = sc.pre(s, "Pre", sc.leaf(s, "PreLeaf"))
    s.SetAI(sc.plist(s, "PreRoot", (1, pre), (2, sc.leaf(s, "PreFallback"))))
    r = sc.ship("RootPreShip")
    PRE_STATUSES["RootPre"] = (PS.PS_NORMAL, PS.PS_NORMAL, PS.PS_DONE)
    r.SetAI(sc.pre(r, "RootPre", sc.leaf(r, "RootPreLeaf")))
    sc.note("SetAI")
    sc.run(60)
    return sc.rows


def _teardown(mp):
    sc = Scene(mp)
    s = sc.ship("Tear")
    key = sc.cond("key")
    old = sc.plist(s, "OldRoot", (1, sc.gate(s, "OldGate", [key],
                                             sc.leaf(s, "OldLeaf"))))
    s.SetAI(old)
    sc.note("SetAI old")
    sc.run(5)
    ai = App

    def graft():
        p_old = s.GetAI()
        ov = ai.PriorityListAI_Create(s, "FleetCommandOverrideAI")
        sc.labels.name(ov, "FleetCommandOverrideAI")
        ov.SetInterruptable(1)
        ov.AddAI(p_old, 2)
        ov.AddAI(sc.leaf(s, "Order", done_after=4), 1)
        s.ClearAI(0, p_old)
        s.SetAI(ov)
    sc.run(20, {2: graft})
    new = sc.plist(s, "NewRoot", (1, sc.leaf(s, "NewLeaf")))
    s.SetAI(new)
    sc.note("SetAI replace")
    sc.run(4)
    seq = ai.SequenceAI_Create(s, "DoneSeq")
    sc.labels.name(seq, "DoneSeq")
    seq.SetLoopCount(1)
    seq.AddAI(sc.leaf(s, "DoneLeaf", done_after=3))
    s.SetAI(seq)
    sc.note("SetAI done tree")
    sc.run(10)
    s.SetAI(sc.plist(s, "Last", (1, sc.leaf(s, "LastLeaf"))))
    sc.run(2)
    s.ClearAI()
    sc.note("ClearAI")
    sc.run(2)
    return sc.rows


# ── fresh objects and stock builds (A8) ─────────────────────────────────────

_FRESH = ("ArtificialIntelligence", "ArtificialIntelligence(no ship)",
          "PlainAI", "PriorityListAI", "SequenceAI", "RandomAI",
          "PreprocessingAI", "ConditionalAI", "BuilderAI", "TGCondition",
          "ConditionScript", "ConditionScript(unimportable)")

#: App getters asked of an AI node (each called only where the SDK's
#: App.py binds it for the node's class or a base; else not asked).
_AI_GETTERS = ("GetName", "GetShip", "GetObject", "HasFocus", "IsActive",
               "IsPaused", "IsInterruptable")
_KIND_GETTERS = {
    "SequenceAI": ("GetLoopCount",),
    "PreprocessingAI": ("GetContainedAI",),
    "ConditionalAI": ("GetContainedAI",),
    "BuilderAI": ("GetContainedAI",),
}
_COND_GETTERS = ("GetStatus", "IsActive")


def _kind(obj):
    """The object's SDK class, by App's classes (most derived first)."""
    for name in ("BuilderAI", "PreprocessingAI", "ConditionalAI",
                 "PriorityListAI", "SequenceAI", "RandomAI", "PlainAI",
                 "ConditionScript", "TGCondition", "ArtificialIntelligence"):
        if isinstance(obj, ps.public(App, name)):
            return name
    return None


def _node_answers(n, labels, base_id):
    kind = _kind(n)
    out = [kind, ps.call(n, "GetName"), n.GetID() - base_id]
    out += [[g, ps.call(n, g, (), labels)] for g in _AI_GETTERS]
    out += [[g, ps.call(n, g, (), labels)] for g in _KIND_GETTERS.get(kind,
                                                                     ())]
    tree = n.GetAllAIsInTree()
    out.append(["tree", [ps.enc(x, labels) for x in tree]])
    out.append(["focus", [ps.enc(x, labels) for x in tree
                          if x.HasFocus()]])
    return out


def _cond_answers(c, labels, base_obj):
    out = [_kind(c), c.GetObjID() - base_obj]
    out += [[g, ps.call(c, g, (), labels)] for g in _COND_GETTERS]
    return out


def _fresh(mp):
    """A fresh object of every stock class, built through App (factories
    where the App binds one, else App's class)."""
    labels = cv.Labels()
    ship = App.ShipClass_Create("Fresh")
    labels.name(ship, "Fresh")
    makers = {
        "ArtificialIntelligence": lambda: App.ArtificialIntelligence(
            ship, "Base"),
        "ArtificialIntelligence(no ship)": lambda: App.ArtificialIntelligence(),
        "PlainAI": lambda: App.PlainAI_Create(ship, "Plain"),
        "PriorityListAI": lambda: App.PriorityListAI_Create(ship, "PL"),
        "SequenceAI": lambda: App.SequenceAI_Create(ship, "Seq"),
        "RandomAI": lambda: App.RandomAI_Create(ship, "Rnd"),
        "PreprocessingAI": lambda: App.PreprocessingAI_Create(ship, "Pre"),
        "ConditionalAI": lambda: App.ConditionalAI_Create(ship, "Cnd"),
        "BuilderAI": lambda: App.BuilderAI_Create(ship, "Bld", "Mod"),
        "TGCondition": lambda: App.TGCondition(),
        "ConditionScript": lambda: App.ConditionScript_Create("", ""),
        "ConditionScript(unimportable)": lambda: App.ConditionScript_Create(
            "No.Such.Module", "Nothing", 1, 2.5),
    }
    made = [(name, makers[name]()) for name in _FRESH]
    nodes = [o for _n, o in made if _kind(o) not in ("ConditionScript",
                                                     "TGCondition")]
    conds = [o for _n, o in made if all(o is not x for x in nodes)]
    base_id = nodes[0].GetID()
    base_obj = conds[0].GetObjID()
    out = []
    for name, obj in made:
        labels.name(obj, name)
        if any(obj is x for x in nodes):
            out.append([name, _node_answers(obj, labels, base_id)])
        else:
            out.append([name, _cond_answers(obj, labels, base_obj)])
    return out


def _ext_probe(node, labels, by_objid):
    """A node's external-function registry, through the state probe (no
    App getter; Task 17 repoints the probe entry): name -> mappings, a
    CodeID as the condition it names."""
    from tests.helpers import state_probe
    table = state_probe.read(node, "_external_functions", None) or {}
    out = []
    for name in sorted(table):
        out.append([name, [[by_objid.get(m.get("CodeID"), m.get("CodeID")
                                         is not None and "unknown"),
                            m.get("FunctionName"), m.get("Name")]
                           for m in table[name]]])
    return out


def _build(module):
    def case(mp):
        import importlib
        from tests.helpers import sdk_ai_world, state_probe
        sdk_ai_world.retire_previous_side()
        (ours,), target = sdk_ai_world.world()
        labels = cv.Labels()
        labels.name(ours, "Ours")
        labels.name(target, "Target")
        tree = importlib.import_module(module).CreateAI(ours, "Target")
        ours.SetAI(tree)
        w = pw.World(mp, None)
        w.tick(1)
        nodes = tree.GetAllAIsInTree()
        for n in nodes:
            if labels.get(n, False) is False:
                labels.name(n, "%s:%s" % (_kind(n), n.GetName()))
        base_id = tree.GetID()
        conds = []
        for n in nodes:
            # A ConditionalAI's conditions: no App getter (Task 17
            # repoints the probe entry).
            for c in (state_probe.read(n, "_conditions", ())
                      if _kind(n) == "ConditionalAI" else ()):
                if all(c is not x for x in conds):
                    conds.append(c)
        base_obj = min(c.GetObjID() for c in conds) if conds else 0
        by_objid = {}
        for c in conds:
            label = "cond%d" % (c.GetObjID() - base_obj)
            labels.name(c, label)
            by_objid[c.GetObjID()] = label
        out = {"nodes": [[ps.enc(n, labels), _node_answers(n, labels,
                                                           base_id),
                          _ext_probe(n, labels, by_objid)] for n in nodes],
               "conditions": [[ps.enc(c, labels),
                               _cond_answers(c, labels, base_obj)]
                              for c in conds]}
        ours.ClearAI()
        sdk_ai_world.retire_previous_side()
        return out
    return case


AI_CASES = {"fresh": _fresh,
            "build_fedattack": _build("AI.Compound.FedAttack"),
            "build_nonfedattack": _build("AI.Compound.NonFedAttack"),
            "activation": _activation,
            "external_functions": _external,
            "handlers": _handlers,
            "preprocessor_statuses": _preprocessor_statuses,
            "sequence_random_reset": _sequence,
            "teardown": _teardown}

FIXTURES = {"p2_ai_node_behaviour_vectors.json.gz": AI_CASES}


def run(mp, case):
    ps.seed(SEED)
    _install_modules(mp)
    try:
        return case(mp)
    finally:
        del LOG[:]
        DONE_AFTER.clear()
        PRE_STATUSES.clear()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        from engine.core.game import _set_current_game
        _set_current_game(None)


def check_p2_ai_node_behaviour(doc):
    cases = doc["cases"]
    assert [r[0] for r in cases["fresh"]] == list(_FRESH)
    for name in ("build_fedattack", "build_nonfedattack"):
        b = cases[name]
        kinds = {n[1][0] for n in b["nodes"]}
        assert {"PriorityListAI", "ConditionalAI"} <= kinds, (name, kinds)
        assert b["conditions"], name
    hooks = {e[1] for rows in cases.values() if isinstance(rows, list)
             for r in rows if isinstance(r, list) and r[:1] in (["tick"],
                                                                ["op"])
             for e in (r[2] if r[0] == "tick" else r[3])}
    for hook in ("GotFocus", "LostFocus", "Activate", "Deactivate",
                 "Update", "PreUpdate", "SetTarget", "ConditionChanged",
                 "Reset"):
        assert hook in hooks, hook
    PS = App.PreprocessingAI
    pre = {e[2] for r in cases["preprocessor_statuses"] if r[0] == "tick"
           for e in r[2] if e[1] == "PreUpdate"}
    assert pre == {PS.PS_NORMAL, PS.PS_SKIP_ACTIVE, PS.PS_SKIP_DORMANT,
                   PS.PS_DONE}, pre
    done = App.ET_AI_DONE
    assert any(e[0] == done for r in cases["teardown"]
               for e in r[-1]), "no ET_AI_DONE"


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))
