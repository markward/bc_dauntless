"""Release an AI tree at the moment BC deletes it.

BC deletes a ship's AI tree with the ship, and deletes a replaced or cleared
tree at SetAI / ClearAI(bDelete=1) (decompile, unreviewed; ClearAI(0, pAI)
keeps it, SDK-forced: Bridge/HelmMenuHandlers.py:2323-2325). The C++ nodes
and ConditionScripts go, each releasing its Python script instance, so from
that instant none of them handles an event, fires a timer or watches a
proximity sphere, and each SDK condition's __del__ runs.

Ours used to keep all of it forever (the strong id registry held the ship),
which leaked but was at least deterministic. Freed only by the cyclic GC,
the tree would keep reacting until a collection that allocation noise can
move -- tests/integration/test_presentation_rng_falsifier.py saw an AI timer
reach a dead condition in one arm and not the other; and a replaced tree's
ConditionIncomingTorps conditions were rooted for the whole session by the
SDK's module global g_dInternalInstances. So the release is explicit, here,
at those delete points: the script instances are dropped, the wrappers
they own stop dispatching to them, their broadcast handlers are removed and
their time-slice processes stopped. What the GC later collects can no longer
do anything.
"""
from __future__ import annotations

import weakref

# The native node and condition releases (native/src/host/ai_native_objects.h;
# C runtime phase 2 Task 17: a node's instances and memos are its record's
# members and slots, written by C only).
import _dauntless_host as _h


def tear_down(ship) -> None:
    """Release `ship`'s AI tree (see the module docstring) and detach it. A
    no-op for a ship with no AI."""
    # The attribute, never __dict__: ShipClass._ai is owned by the row since
    # Stage 7c Task 3 (its write also writes has_ai, which the AI roster
    # reads).
    root = getattr(ship, "_ai", None)
    if root is None:
        return
    release_tree(root)
    ship._ai = None


def _nodes_of(root) -> list:
    try:
        return list(root.GetAllAIsInTree())
    except Exception:
        return [root]


def _reachable(root) -> set:
    """ids of every node under `root` and of their script / preprocessing
    instances: what a tree still in use reaches, so release_tree spares it.
    (Its conditions need no entry: a ConditionalAI here is a live handler
    of each, which already spares them.)"""
    out = set()
    for node in _nodes_of(root):
        out.add(id(node))
        if getattr(node, "__dict__", None) is None:
            continue
        # Both are owned (`_script_instance` since Stage 9+10 Task A2,
        # `_preprocessing_instance` since Stage 7c Task 3): the attributes.
        for inst in (getattr(node, "_script_instance", None),
                     getattr(node, "_preprocessing_instance", None)):
            if inst is not None:
                out.add(id(inst))
    return out


def release_tree(root, spare=None) -> None:
    """Release the AI tree under `root`, as BC deletes it: every node drops
    its script and preprocessing instance and its two native memos, every
    ConditionalAI stops handling its conditions, and each condition no
    handler outside the released nodes still watches drops its script
    instance, and so does each condition a released instance watches only
    through its own ConditionEventCreator (_release_event_creator_children,
    our design). Then their wrappers, broadcast handlers and processes are
    silenced.

    `spare` (SetAI passes the new tree): whatever it reaches is left whole
    -- its nodes, their conditions and every script, preprocessing and
    condition instance -- and the rest of `root`'s tree is released. That is
    a graft without ClearAI(0, old) first (DauntlessWings.WrapTree(pShip,
    pShip.GetAI()), a mod's `new.AddAI(ship.GetAI(), 2)`): the old tree runs
    on inside the new one (our design; the SDK's own graft,
    HelmMenuHandlers OverrideAIInternal, detaches with ClearAI(0) and never
    reaches here). With nothing shared the release is the whole tree.

    The instances die (and run the SDK's __del__) as the list holding them
    is freed at return. Called on a ship's death or deletion (tear_down) and
    when SetAI / ClearAI replace or clear a tree (ShipClass). Releasing a
    released tree does nothing."""
    nodes = _nodes_of(root)
    if spare is not None:
        keep = _reachable(spare)
        nodes = [n for n in nodes if id(n) not in keep]
    else:
        keep = ()
    in_tree = {id(n) for n in nodes}
    owners = []
    for node in nodes:
        d = getattr(node, "__dict__", None)
        if d is None:
            continue
        release = []
        for key in ("_script_instance", "_preprocessing_instance"):
            # The node's slots (ai_native_objects.h THE SLOTS): read as
            # attributes, released by the node's record (ai_node_release),
            # which also drops the two native memos the walk keeps an
            # object alive for (each holds the node back through pCodeAI).
            inst = getattr(node, key, None)
            if inst is not None and id(inst) not in keep:
                owners.append(inst)
                release.append(key)
        if _h.handle_of(node) is not None and isinstance(node, _ai_node_class()):
            from engine.appc.ai import PlainAI, PreprocessingAI
            members = {"_script_instance": isinstance(node, PlainAI),
                       "_preprocessing_instance": isinstance(node,
                                                             PreprocessingAI)}
            _h.ai_node_release(node, "_script_instance" in release,
                               "_preprocessing_instance" in release)
            # A foreign node type's own attribute of that name (no member).
            for key in release:
                if not members[key]:
                    setattr(node, key, None)
        else:
            for key in release:
                setattr(node, key, None)
        for cond in list(_conditions_of(node)):
            # BC's ConditionalAI destructor removes itself from each
            # condition (TGConditionHandler::RemoveCondition).
            remove = getattr(cond, "RemoveHandler", None)
            if remove is not None:
                remove(node)
            inst = _condition_instance(cond)
            if inst is None:
                continue
            # A condition something outside the released nodes also watches
            # (a mission's ConditionEventCreator, a TGConditionAction,
            # another ship's tree, a ConditionalAI `spare` reaches) is not
            # this release's to delete.
            if _watched_outside(cond, in_tree):
                continue
            owners.append(inst)
            _release_condition(cond)
    _release_event_creator_children(owners, in_tree)
    silence(owners)


def _ai_node_class():
    from engine.appc.ai import ArtificialIntelligence
    return ArtificialIntelligence


def _conditions_of(node):
    """A ConditionalAI's conditions (GetConditions), any other node's
    `_conditions` attribute (a foreign test type's), else none."""
    from engine.appc.ai import ConditionalAI
    if isinstance(node, ConditionalAI):
        return node.GetConditions()
    return getattr(node, "_conditions", ())


def _condition_instance(cond):
    """`cond`'s script instance (a ConditionScript's `_instance` slot), or
    None for an object with none (a plain TGCondition, an object with no
    `__dict__`)."""
    if getattr(cond, "__dict__", None) is None:
        return None
    return getattr(cond, "_instance", None)


def _release_condition(cond) -> None:
    """`cond`'s script instance dropped: a native condition's record
    (condition_release), any other object's attribute."""
    from engine.appc.ai import TGCondition
    if isinstance(cond, TGCondition) and _h.handle_of(cond) is not None:
        _h.condition_release(cond)
    else:
        cond._instance = None


def _live_handlers(cond):
    """`cond`'s live handlers in registration order (its `_handlers` slot:
    weak references, a handler that cannot be weakly referenced held
    strongly), or None for an object with no handler list."""
    entries = getattr(cond, "_handlers", None)
    if entries is None:
        return None
    out = []
    for e in entries:
        h = e() if type(e) is weakref.ref else e
        if h is not None:
            out.append(h)
    return out


def _watched_outside(cond, *released) -> bool:
    """Whether a live handler of `cond` is in none of the `released` id
    collections. A condition with no handler list (no _live_handlers; every
    TGCondition has one) counts as watched: release_tree cannot see who
    watches it, and keeping it only leaves it to the cyclic GC, as before
    the release existed, where releasing it could silence a watcher that is
    still alive (our design)."""
    live = _live_handlers(cond)
    if live is None:
        return True
    return any(all(id(h) not in ids for ids in released) for h in live)


def _event_creators_of(inst) -> list:
    """The ConditionEventCreators `inst` holds in an attribute, directly
    (ConditionCriticalSystemBelow.pConditionEventCreator,
    ConditionShipDisabled.pConditionHandler) or in a list or tuple
    (ChainFollowThroughWarp's ChooseFollowTarget.lConditionEventCreators)."""
    from engine.appc.ai import ConditionEventCreator
    d = getattr(inst, "__dict__", None)
    if not d:
        return []
    out = []
    for v in list(d.values()):
        if isinstance(v, ConditionEventCreator):
            out.append(v)
        elif isinstance(v, (list, tuple)):
            out.extend(c for c in v if isinstance(c, ConditionEventCreator))
    return out


def _release_event_creator_children(owners, in_tree) -> None:
    """Release the conditions a released instance made for itself and
    watches only through its own ConditionEventCreator: SDK
    ConditionCriticalSystemBelow's ConditionSystemBelow children,
    ConditionShipDisabled's ConditionSystemDisabled ones,
    ChooseFollowTarget's. No tree node handles them, so the node walk above
    never reaches them; left alone each is a cycle (instance <->
    pCodeCondition) whose SDK __del__ (ConditionSystemBelow.RemoveWatchers)
    waits for a gen-2 pass. Appended to `owners`, recursively (a child's own
    creators too).

    Our design; BC's handling of these children is unknown (no evidence
    either way). The rule is release_tree's (_watched_outside): a child any
    live handler other than a released instance's creator or a released node
    still watches (a mission's ConditionEventCreator, another ship's tree)
    is kept. Only released owners are scanned, so what the graft guard
    (`spare`) keeps keeps its children too. A creator held somewhere besides
    its released owner is not detected."""
    creators = {}
    scanned = 0
    while scanned < len(owners):
        for inst in owners[scanned:]:
            for c in _event_creators_of(inst):
                creators[id(c)] = c
        scanned = len(owners)
        # Each child is decided against every released creator known so
        # far; what that releases is scanned on the next pass.
        for creator in list(creators.values()):
            for cond in list(getattr(creator, "_conditions", ())):
                inst = _condition_instance(cond)
                if inst is None:
                    continue
                if _watched_outside(cond, in_tree, creators):
                    continue
                owners.append(inst)
                _release_condition(cond)


def silence(owners) -> None:
    """Stop every wrapper, broadcast handler and time-slice process that
    belongs to one of `owners`. An owner is matched by identity or by its
    __dict__ (the native SelectTarget binding is an alias object sharing the
    SDK instance's __dict__)."""
    if not owners:
        return
    import App
    from engine.appc.events import TGPythonInstanceWrapper
    from engine.appc.time_slice import g_kAIManager

    owner_ids = {id(o) for o in owners}
    owner_dicts = {id(o.__dict__) for o in owners
                   if getattr(o, "__dict__", None) is not None}

    def owned(py) -> bool:
        if py is None:
            return False
        if id(py) in owner_ids:
            return True
        d = getattr(py, "__dict__", None)
        return d is not None and id(d) in owner_dicts

    wrappers = {}
    for o in owners:
        for v in list(getattr(o, "__dict__", {}).values()):
            if isinstance(v, TGPythonInstanceWrapper):
                wrappers[id(v)] = v
    def teardown(w, _method) -> bool:
        if id(w) in wrappers:
            return True
        get = getattr(type(w), "GetPyWrapper", None)
        if get is not None and owned(get(w)):
            wrappers[id(w)] = w
            return True
        return False

    # In place: a dispatch in progress iterates a snapshot.
    App.g_kEventManager.RemoveBroadcastHandlersIf(methods=teardown)
    for w in wrappers.values():
        # Events addressed to the wrapper (an AI timer's) now reach nobody.
        w.SetPyWrapper(None)
    for proc in g_kAIManager._live():
        resolve = getattr(proc, "_resolve_instance", None)
        if resolve is not None and owned(resolve()):
            g_kAIManager.Remove(proc)
