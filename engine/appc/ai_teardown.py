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


def tear_down(ship) -> None:
    """Release `ship`'s AI tree (see the module docstring) and detach it. A
    no-op for a ship with no AI."""
    root = ship.__dict__.get("_ai")
    if root is None:
        return
    release_tree(root)
    # The attribute, not __dict__: ShipClass._ai pushes the row's has_ai
    # (native App layer Stage 3c Task 10), which the AI roster reads.
    ship._ai = None


# The node memos the native walk keeps an object alive for (Stage 5c Task 4):
# a PreprocessingAI's preprocessing instance, a ConditionalAI's EvalFunc.
# Both hold the node back (pCodeAI), so a kept entry keeps the tree in a loop.
_MEMOS = ("_preprocess_arity_cache", "_evalfn_cache")


def release_tree(root) -> None:
    """Release the AI tree under `root`, as BC deletes it: every node drops
    its script and preprocessing instance and its two native memos, every
    ConditionalAI stops handling its conditions, and each condition no
    handler outside the tree still watches drops its script instance. Then
    their wrappers, broadcast handlers and processes are silenced.

    The instances die (and run the SDK's __del__) as the list holding them
    is freed at return. Called on a ship's death or deletion (tear_down) and
    when SetAI / ClearAI replace or clear a tree (ShipClass). Releasing a
    released tree does nothing.

    Assumption (no check, by design): no node of the released tree is still
    in use elsewhere. For SetAI that means the old tree is not reachable from
    the new one unless the caller detached it with ClearAI(0, old) first --
    which the SDK's only graft does (Bridge/HelmMenuHandlers.py
    OverrideAIInternal: AddAI(pOldAI, 2), ClearAI(0, pOldAI), SetAI). A
    graft WITHOUT that ClearAI(0) (say a mod's `new.AddAI(ship.GetAI(), 2);
    ship.SetAI(new)`) releases a subtree that is still live: its nodes keep
    running as no-op data-bag scripts and the ship silently stops acting on
    it. BC deletes the old tree there too (decompile, unreviewed)."""
    try:
        nodes = list(root.GetAllAIsInTree())
    except Exception:
        nodes = [root]
    in_tree = {id(n) for n in nodes}
    owners = []
    for node in nodes:
        d = getattr(node, "__dict__", None)
        if d is None:
            continue
        for key in ("_script_instance", "_preprocessing_instance"):
            inst = d.get(key)
            if inst is not None:
                owners.append(inst)
                if key == "_script_instance":
                    d[key] = None           # plain: no row field
                else:
                    # Mirrored into the node's row (Stage 5c Task 3): the
                    # attribute, so the row drops it too.
                    setattr(node, key, None)
        for memo in _MEMOS:
            if (memo in d or memo + "_keep" in d) and \
                    getattr(type(node), memo, None) is not None:
                # Through the descriptor: a value it stores no entry for
                # clears the row's entry and pops the _keep.
                setattr(node, memo, (None, None, 0))
        for cond in list(d.get("_conditions", ())):
            # BC's ConditionalAI destructor removes itself from each
            # condition (TGConditionHandler::RemoveCondition).
            remove = getattr(cond, "RemoveHandler", None)
            if remove is not None:
                remove(node)
            cd = getattr(cond, "__dict__", None)
            inst = cd.get("_instance") if cd is not None else None
            if inst is None:
                continue
            # A condition something outside this tree also watches (a
            # mission's ConditionEventCreator, a TGConditionAction, another
            # ship's tree) is not this tree's to delete.
            live = getattr(cond, "_live_handlers", None)
            if live is not None and any(id(h) not in in_tree for h in live()):
                continue
            owners.append(inst)
            cd["_instance"] = None
    silence(owners)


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
