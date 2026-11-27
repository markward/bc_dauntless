"""THE FROZEN ORACLES of the host loop's per-frame deletion pass and active
set (native App layer Stage 4c Task 6; spec docs/superpowers/specs/
2026-11-15-native-app-stage4c-rosters-design.md R1, R4).

Verbatim copies, as they stood when Stage 4c moved their membership reads
onto the set index, of ``engine.host_loop._process_object_deletions`` (every
member of every set every frame, reading ``__dict__["_delete_me"]``) and
``engine.host_loop._resolve_active_set`` (``any(o is player ...)`` over each
set's members). What they call stays live in the engine (our design):
``warp._silence_ship_weapons``, ``objects.broadcast_object_deleted``, the
set doors, ``SetManager.get_explicit_rendered_set``.

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference tests/unit/test_stage4c_host_walks.py compares the index reads
against. A change to either function's behaviour changes this oracle IN THE
SAME COMMIT, or the differential no longer proves anything.
"""
from tests.helpers import state_probe


def process_object_deletions() -> None:
    """Remove objects flagged via SetDeleteMe(1) from their set.

    BC's engine deletes delete-me-flagged objects every tick. QuickBattle's
    EndSimulation ("End Combat") flags every non-player ship + torpedo this way
    to clear the battle; without this they linger in the set and on screen.
    After removal the per-tick reconciliation tears down their render instances.
    Reads the flag via __dict__ (not getattr) so a TGObject __getattr__ _Stub
    can never masquerade as a truthy flag and delete live objects."""
    import App
    sets = state_probe.read(App.g_kSetManager, "_sets", None)
    if not sets:
        return
    for pSet in list(sets.values()):
        objs = state_probe.read(pSet, "_objects", None)
        if not objs:
            continue
        doomed = [name for name, obj in list(objs.items())
                  if state_probe.read(obj, "_delete_me", False)]
        for name in doomed:
            obj = objs.get(name)
            # A flagged ship can still fire before this sweep removes it
            # (after EndSimulation's loop sweep); once out of its set nothing
            # stops its banks, so a loop started now would play forever.
            if obj is not None:
                from engine.appc import warp as _warp
                _warp._silence_ship_weapons(obj)
            # Remove from the set (posts EXITED_SET) BEFORE broadcasting the
            # delete, matching DeleteObjectFromSet / ship_death._remove — an
            # object "leaves the set" before it "leaves the world" (M5,
            # 2026-09-19 NPC AI contract review fix wave). obj stays a valid
            # reference after the pop; only the set's own name->obj entry is
            # gone. broadcast_object_deleted guards its own dispatch, so this
            # is one plain call.
            pSet.RemoveObjectFromSet(name)
            if obj is not None:
                from engine.appc.objects import broadcast_object_deleted
                broadcast_object_deleted(obj)


def resolve_active_set(player):
    """Return the SetClass whose lights & backdrops apply to the rendered
    scene. Order:
      1. g_kSetManager.get_explicit_rendered_set() — set explicitly via
         MissionLib.MakeRenderedSet during scene transitions.
      2. The set containing the player ship — Phase 1 fallback.
      3. None — caller falls through to per-system defaults
         (lighting only; backdrops simply absent).

    Considers both _lights and _backdrops when deciding whether a set
    is 'live' so backdrop-only sets (rare but legal) are picked up.

    The bridge set is never the answer: this is the EXTERIOR view's set, and
    the bridge's own lighting has its own path (_aggregate_bridge_lights).
    Cutscenes end with ChangeRenderedSet("bridge") (E2M0.py:1924); the bridge
    has a light but no backdrops, so honouring it blanked the space sky and
    lit the ship with the bridge light until the next warp.
    """
    import App
    from engine.appc.bridge_set import BridgeSet
    rendered = App.g_kSetManager.get_explicit_rendered_set()
    if rendered is not None and (
        isinstance(rendered, BridgeSet) or rendered.GetName() == "bridge"
    ):
        rendered = None
    if rendered is not None and (
        state_probe.read(rendered, "_lights", None) or
        state_probe.read(rendered, "_backdrops", None)
    ):
        return rendered
    if player is not None:
        for s in state_probe.read(App.g_kSetManager, "_sets").values():
            if any(o is player
                   for o in state_probe.read(s, "_objects", {}).values()):
                if (state_probe.read(s, "_lights", None) or
                    state_probe.read(s, "_backdrops", None)):
                    return s
    return None
