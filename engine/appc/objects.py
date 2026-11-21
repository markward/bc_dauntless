"""
The ObjectClass family (C runtime phase 2 Task 8: native objects).

ObjectClass        — named, positioned, oriented, scaled game object
PhysicsObjectClass — adds velocity, mass, spin, direction-space constants
DamageableObject   — life time, dying / dead, splash, visible-damage scales
ObjectGroup        — named membership list (friendly/enemy/neutral groups)

Every App method of these classes is a C method (native/src/host/methods/
object.def) over the object's NATIVE RECORD (native/src/host/
objects_native.h): its combat-mirror Object row, or the record parked on its
native base while it has none, plus the Python-object slots in its instance
dict. The class bodies hold the constructors (the SDK-visible __init__
chain), the damage track Task 12 moves, and the module helpers (casts,
deletion bookkeeping, the SDK-forced ObjectGroup_FromModule).
"""

import weakref

from engine.appc import c_getters as _c_getters
from engine.appc import native_combat
from engine.appc.events import TGEventHandlerObject
from engine.core.ids import TGObject, implements
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.transform_store import get_store

# A plain import: c_getters (imported above) already requires the host
# extension, so an ImportError fallback here could never run (Stage 4a).
import _dauntless_host as _host_mod

def _point_copy_stale(p):
    """A binary with the host module but without `point_copy` is stale:
    CLAUDE.md's contract is an AttributeError."""
    raise AttributeError(
        "module '_dauntless_host' has no attribute 'point_copy'")


_point_copy = getattr(_host_mod, "point_copy", _point_copy_stale)

# Lifetime constants (BC DamageableObject). LIFETIME_UNSET is the "not set"
# sentinel: Effects.py:753 treats GetLifeTime() > 1e6 as unset, so the default
# sits well above that. DYING_THRESHOLD is BC's g_dyingThreshold (0x8e5c18) —
# its exact value is unrecovered, so we key it to the same 1e6 boundary: any
# finite lifetime a script sets is a countdown to death, i.e. "dying".
LIFETIME_UNSET = 1.0e30
DYING_THRESHOLD = 1.0e6


class _NodeStub:
    """Chainable stub for animation/render node — truthy, accepts any call."""
    def __getattr__(self, name):
        return self
    def __call__(self, *args, **kwargs):
        return _NodeStub()
    def __bool__(self):
        return True
    def __repr__(self):
        return "<_NodeStub>"


class _ObjectNodeRef(_NodeStub):
    """GetNode() result in the deferred-renderer model: no scene graph exists,
    so the "node" is a weak handle back to the owning object. Consumers that
    need spatial anchoring (TGSoundAction.SetNode → positional playback)
    resolve GetWorldLocation(); everything else inherits _NodeStub
    chainability. Weak so a queued sound/effect action never keeps a dead
    ship alive."""
    def __init__(self, owner):
        self._owner = weakref.ref(owner)

    def GetWorldLocation(self):
        owner = self._owner()
        return None if owner is None else owner.GetWorldLocation()

    def GetContainingSet(self):
        # Forwarded so a positional sound AttachToNode()'d to this ref (the
        # SDK's only positioning mechanism -- see attached_sources' module
        # docstring) can be tagged/positioned by its owner's real frame
        # (engine.systems.frames), not the chainable _NodeStub fallback --
        # see engine.core.ids.implements, which requires the method to be
        # defined here, not a stub.
        owner = self._owner()
        return None if owner is None else owner.GetContainingSet()

    def __repr__(self):
        owner = self._owner()
        return "<_ObjectNodeRef %r>" % (owner.GetName() if owner else None)


# IsTypeOf's per-(type, tag) cache (C's is_type_of; objects_native.cc
# holds this dict).
_ISTYPEOF_CACHE: dict = {}


class ObjectClass(TGEventHandlerObject):
    """BC's ObjectClass. THE NATIVE OBJECT RECORD (C runtime phase 2 Task 8;
    native/src/host/objects_native.h): every App method is a C method
    (native/src/host/methods/object.def) over the object's record -- its
    combat-mirror Object row, or the record parked on its native base while
    it has none -- and the Python-object slots in its instance dict
    (`_name`, `_display_name`, `_script`, `_containing_set_keep`). No
    descriptor or attribute holds a family member: a reader calls the App
    method (or the `_dauntless_host.object_*` engine reads)."""

    # The hardpoint leaf (ShipClass sets it; articulation.leaf_for caches
    # it): a write marks the row for the part-slot resolution (native_combat
    # THE PENDING SET). Absent until written. Articulation's (Task 16), not
    # a family member: it holds a Python value and pushes on a write.
    _articulation_leaf = native_combat.PartLeafField()

    def __init__(self):
        super().__init__()
        # The transform slot is owned by the object's NATIVE BASE
        # (_dauntless_host.NativeBase, native/src/host/native_base.h; C
        # runtime phase 2 Task 5): given to it here, freed with it (its
        # dealloc records the free for native_combat's next drain point).
        # A SECOND __init__ on the same object (a mod class whose bases both
        # chain here) keeps its slot and its row (our design): replacing
        # them would free the live row and strand a slot the row still
        # names. Its position is not reset either; its family members are
        # (object_init), as the deleted body's assignments reset them.
        d = self.__dict__
        fresh = "_xform" not in d or _host_mod.native_xform_of(self) is None
        if fresh:
            self._xform = get_store().alloc()
            _host_mod.native_own_xform(self, *self._xform)
        _host_mod.object_init(self, "object")
        try:
            native_combat.register(self, "Object")
        except BaseException:
            # A register that raises (off the main thread) frees the slot,
            # and the row if one was made before the raise, now: the
            # half-built object may stay reachable (the id registry holds
            # it). Only for a slot made by THIS call.
            if fresh:
                _host_mod.native_release(self)
            raise


# The table's methods for ObjectClass, from the moment the class exists.
_c_getters.install(ObjectClass)


class PhysicsObjectClass(ObjectClass):
    DIRECTION_MODEL_SPACE = 0
    DIRECTION_WORLD_SPACE = 1

    # The motion law's commanded acceleration (GetAccelerationTG): a ship's
    # is owned by its row (ShipClass._acceleration); any other physics
    # object never has one, and reads this class default.
    _acceleration = None

    def __init__(self):
        super().__init__()
        _host_mod.object_init(self, "physics")


_c_getters.install(PhysicsObjectClass)


def _is_critical(subsystem) -> bool:
    """True when a subsystem carries the engine's critical flag. Guarded so
    objects/subsystems without IsCritical (Phase 1 stubs) read as False."""
    if subsystem is None or not hasattr(subsystem, "IsCritical"):
        return False
    return bool(subsystem.IsCritical())


def target_reads_dead(target) -> bool:
    """Does `target` read as dead to a weapon or Manual Aim? A TGObject
    with no IsDead of its own (a planet, a sun) does: TGObject's catch-all
    answered `hasattr(t, "IsDead") and t.IsDead()` with a truthy stub, and
    the native fire-control kernels answer the same (k1_fire_control.cc
    object_dead: a non-damageable target is dead). Kept explicitly by
    Stage 4d (R1); also the Python statement the K1-K3 oracles use."""
    if implements(target, "IsDead"):
        return bool(target.IsDead())
    if isinstance(target, TGObject):
        return True
    return bool(target.IsDead()) if hasattr(target, "IsDead") else False


def _is_targetable(subsystem) -> bool:
    """True when a subsystem is targetable. Guarded so subsystems without
    IsTargetable (fakes/stubs) read as True — preserving the historical
    behaviour where every power plant breached."""
    if subsystem is None or not hasattr(subsystem, "IsTargetable"):
        return True
    return bool(subsystem.IsTargetable())


def _route_zero_crossing(ship, subsystem, crossed_zero: bool) -> None:
    """On a subsystem crossing >0 -> 0, arm the warp-core breach (when the
    subsystem is the ship's PowerSubsystem) or schedule the hull-death cascade
    (when it is the hull). No-op otherwise. Run by the boundary death check
    (engine/appc/death_check.py), never inside the write, and only for a ship
    that is not invincible then (ruling R5).

    See docs/superpowers/specs/2026-06-20-warp-core-breach-design.md.
    """
    if not crossed_zero:
        return
    # implements: a non-ship DamageableObject has no power plant or hull
    # getter of its own. TGObject's catch-all used to answer stubs that were
    # never `subsystem`, so nothing happened, as now (Stage 4d R1).
    power = (ship.GetPowerSubsystem()
             if implements(ship, "GetPowerSubsystem") else None)
    if power is not None and subsystem is power:
        # Only a real, targetable power plant / warp core breaches. Inert
        # objects (asteroids) carry a hidden, non-targetable Power Plant
        # (SetTargetable(0)); when the death cascade zeroes it, it must NOT
        # throw a warp-core explosion with its unique VFX (shockwave + carve).
        if _is_targetable(power):
            from engine.appc import warp_core_breach
            warp_core_breach.arm(ship)
        return
    hull = ship.GetHull() if implements(ship, "GetHull") else None
    if hull is not None and subsystem is hull:
        from engine.appc import subsystem_cascade
        subsystem_cascade.schedule(ship)


def _begin_death(ship, killer=None) -> None:
    """The one death entry for a critical subsystem at 0: a rock's death
    (engine/rocks/death.py) or a ship's (ship_death.begin). Called by the
    boundary death check (engine/appc/death_check.py)."""
    from engine.rocks.rock import is_rock
    if is_rock(ship):
        from engine.rocks import death as rock_death
        rock_death.begin(ship, killer=killer)
    else:
        from engine.appc import ship_death
        ship_death.begin(ship, killer=killer)


def write_condition(ship, subsystem, value: float, killer=None) -> None:
    """THE condition write with the critical-at-0 path (rulings M3, M5):
    write `value`, then note the write for the boundary death check, which
    routes a zero crossing and begins a death there. A real ShipSubsystem
    does both in its own _set_condition (so SetCondition from a script is the
    same write); a subsystem without one (a fake) is written through its
    SetCondition and noted here. `ship` is who the write is charged to (the
    DamageSystem receiver), `killer` the firing ship."""
    # Looked up on the TYPE: a TGObject answers any instance attribute with a
    # truthy _Stub, which would swallow the write.
    if callable(getattr(type(subsystem), "_set_condition", None)):
        subsystem._set_condition(value, killer=killer, ship=ship)
        return
    from engine.appc import death_check
    before = subsystem.GetCondition()
    subsystem.SetCondition(value)
    death_check.note_write(ship, subsystem, before, killer)


class DamageableObject(PhysicsObjectClass):
    """BC's DamageableObject: the life time, dying and dead state, the death
    splash and the visible-damage scales are its native record's (C runtime
    phase 2 Task 8, objects_native.h). Owns a ``TGModelPropertySet``
    populated by hardpoint scripts via ``mod.LoadPropertySet(
    pShip.GetPropertySet())`` (SDK loadspacehelper.py:87); ``SetupProperties``
    then walks it. AddDamage, DamageSystem and DestroySystem stay Python
    until the damage track (Task 12)."""

    def __init__(self):
        super().__init__()
        from engine.appc.properties import TGModelPropertySet
        self._property_set = TGModelPropertySet()
        _host_mod.object_init(self, "damageable")

    def AddDamage(self, pEmitPos, fRadius, fDamage) -> None:
        """SDK ``DamageableObject_AddDamage(pEmitPos, fRadius, fDamage)`` — the
        explosion / collision damage primitive (Effects.DeathExplosionDamage,
        mission ``*.AddDamage(...)``). Two faithful effects:

        1. Leaves the visible hole: an Internal hull-damage record at
           `pEmitPos` (a world-space point, e.g. GetRandomPointOnModel).
        2. Deals GAMEPLAY damage to hull/subsystems BYPASSING shields —
           verified by dev-console probe q02 (hull dropped, faces untouched),
           unlike normal weapon fire which strict-cascades through shields.

        The gameplay half runs only for full ships (``ShipClass`` carries the
        hull/shield/subsystem surface ``apply_hit`` needs); bare damageable
        props (wrecks, debris) just take the visible hole.
        """
        from engine.appc import visible_damage
        visible_damage.queue_world_hole(self, pEmitPos, fRadius, fDamage)
        from engine.appc.ships import ShipClass
        if isinstance(self, ShipClass) and all(
                hasattr(pEmitPos, ax) for ax in ("x", "y", "z")):
            from engine.appc import combat
            combat.apply_hit(self, float(fDamage), pEmitPos, source=None,
                             splash_radius=float(fRadius), bypass_shields=True)

    def DamageSystem(self, subsystem, amount: float, source=None) -> None:
        """Apply damage to a subsystem, flooring condition at zero, through
        the one condition write (write_condition). A critical subsystem left
        at zero kills the ship (hull AND warp core via SetCritical(1)), and a
        >0 -> 0 crossing arms the warp-core breach / schedules the hull
        cascade -- both at the tick boundary, unless the ship is invincible
        by then (engine/appc/death_check.py, rulings M3, M5, R5).

        `source` (SDK-compatible optional 3rd arg — real callers pass 2) is the
        firing ship; combat.apply_hit threads it in so a fatal blow attributes
        the kill on the ET_OBJECT_EXPLODING event (friendly-fire detection)."""
        if subsystem is None:
            return
        amt = float(amount)
        if amt <= 0.0:
            return
        # The native DamageSystem stands in (native damage Task 3); a call it
        # refuses (a representability case) runs the body below, so an SDK
        # DamageSystem never becomes a silent no-op (Stage 3b spec §4.5).
        if native_combat.damage_system(self, subsystem, amt, source):
            return
        cur = subsystem.GetCondition()
        write_condition(self, subsystem, max(0.0, cur - amt), killer=source)

    def DestroySystem(self, subsystem) -> None:
        """Force a subsystem to zero condition (mirrors SDK
        pShip.DestroySystem) through the one condition write. Ship death is a
        side effect only when the subsystem is critical; DestroySystem(pSensors)
        just zeroes sensors. Death and the zero crossing run at the tick
        boundary (engine/appc/death_check.py)."""
        if subsystem is None:
            return
        write_condition(self, subsystem, 0.0)
        if hasattr(subsystem, "SetDestroyed"):
            subsystem.SetDestroyed(True)


_c_getters.install(DamageableObject)


class ObjectGroup(TGEventHandlerObject):
    """BC's ObjectGroup: every App method is a C method over the group's
    Python-object slots (`_names`, `_event_flags`, `_default_flags`: the
    SDK's own values) and THE GROUP REGISTRY (C runtime phase 2 Task 8,
    native/src/host/objects_native.h): every live group in CREATION order,
    each listed or not, and the name index. Membership is delivered in
    creation order (spec §10; tests/fixtures/
    p2_group_membership_multi_vectors.json.gz)."""

    # Per-name event flags -- stored as SET MEMBERS (self._event_flags is a
    # dict[str, set[int]]), never OR'd into a bitmask, so distinctness is all
    # that matters. Values are BC's measured ones (q13 dump,
    # CLASS_CONSTANTS["ObjectGroup"] in engine/appc/constants_generated.py).
    # ObjectGroupWithInfo inherits these; it never defines its own copy.
    GROUP_CHANGED = 1
    ENTERED_SET = 2
    EXITED_SET = 4
    DESTROYED = 8

    def __init__(self):
        super().__init__()
        self._names: list[str] = []
        # Per-name event flags (SetEventFlag/ClearEventFlag/IsEventFlagSet).
        self._event_flags: dict[str, set[int]] = {}
        # Group-level defaults from the single-arg SetEventFlag(flag) form,
        # applied to names added AFTER the call too.
        self._default_flags: set[int] = set()
        _host_mod.object_group_register(self)
        # Not kept alive by the id registry: a dropped group must go, and
        # the handlers filtered on it with it.
        from engine.core import ids as _ids
        _ids.hold_weakly(self)

    # ET_OBJECT_GROUP_OBJECT_{ENTERED,EXITED}_SET to every listed group
    # watching obj's name with the flag, in creation order (the set doors,
    # engine/appc/sets.py, call it): C.
    broadcast_membership = staticmethod(
        _host_mod.object_group_broadcast_membership)
    # One changed group's ET_OBJECT_GROUP_CHANGED: the native tick queue's
    # drain body (tick_queues.cc; installed by engine/appc/ai.py): C.
    _post_changed = staticmethod(_host_mod.object_group_post_changed)


_c_getters.install(ObjectGroup)


class ObjectGroupWithInfo(ObjectGroup):
    """ObjectGroup with per-name metadata (`_info`, a Python-object slot).

    FixApp.py wires `__getitem__/__setitem__/__delitem__` onto this class
    so SDK callers can use dict-syntax (``group[name] = info``): they stay
    plain Python attributes the SDK may assign (SDK-forced shape), each a
    call of the C method it aliases.
    """
    def __init__(self):
        super().__init__()
        self._info: dict[str, object] = {}

    def __getitem__(self, name: str) -> dict:
        """Per-name info dict, or empty dict for unknown names (SDK
        SelectTarget's `.has_key("Priority")` pattern)."""
        return self._info.get(name, {})

    def __setitem__(self, name: str, info) -> None:
        self.AddNameAndInfo(name, info)

    def __delitem__(self, name: str) -> None:
        self.RemoveName(name)


_c_getters.install(ObjectGroupWithInfo)
_host_mod.object_install(ObjectClass, DamageableObject, ObjectGroup)


# ── Module-level helpers ──────────────────────────────────────────────────────

def ObjectGroup_ForceToGroup(arg) -> ObjectGroup:
    """Coerce a name list / single name / existing ObjectGroup to an ObjectGroup.

    SDK call sites (E1M2.py:3363, AI/Compound/CloakAttack.py:16, AI/PlainAI/
    Flee.py:33, etc.) pass either a list of object names or an already-built
    ObjectGroup; the helper hands back a usable ObjectGroup either way.

    Also unwrap an ObjectGroup nested at *any* depth inside tuples/lists —
    `AI.Preprocessors.SelectTarget.__init__` collects its arg via
    `*pTargetGroup` and then forwards the resulting tuple here. The real
    SDK helper unwraps that wrapping so the ObjectGroupWithInfo identity (and
    its priority dict) is preserved. Without this unwrap the priority/info
    factor in `GetTargetRating` always reads as 0.

    Name lists are flattened to arbitrary depth. SDK compound AIs splat the
    targets positional through `*lpTargets` once per routing hop, so the
    nesting depth depends on the path: a direct
    ``BasicAttack.CreateAI(pShip, ["Galaxy 2"])`` arrives as
    ``(["Galaxy 2"],)``, but the cloak path
    (``BasicAttack → CloakAttackWrapper → BasicAttack → CloakAttack``) wraps it
    deeper. Recursing instead of flattening exactly one level turns every leaf
    into an individual name rather than stringifying an inner list into a bogus
    name like ``"['Galaxy 2']"`` (which the AI never resolves to a real object,
    leaving its target group empty).
    """
    if isinstance(arg, ObjectGroup):
        return arg
    nested_group = _find_nested_group(arg)
    if nested_group is not None:
        return nested_group
    group = ObjectGroup()
    _add_leaf_names(group, arg)
    return group


def _find_nested_group(arg):
    """Return the first ObjectGroup reachable through nested tuples/lists, else None."""
    if isinstance(arg, ObjectGroup):
        return arg
    if isinstance(arg, (tuple, list)):
        for item in arg:
            found = _find_nested_group(item)
            if found is not None:
                return found
    return None


def _add_leaf_names(group: "ObjectGroup", arg) -> None:
    """Recursively AddName(str(leaf)) for every scalar leaf in a nested name list."""
    if arg is None:
        return
    if isinstance(arg, str):
        group.AddName(arg)
    elif isinstance(arg, (tuple, list)):
        for item in arg:
            _add_leaf_names(group, item)
    else:
        group.AddName(str(arg))


def ObjectGroup_FromModule(module_name: str, attr_name: str) -> ObjectGroup:
    """Re-fetch ``module.attr_name`` and coerce it to an ObjectGroup.

    SDK pattern used by AI templates: each AI invocation re-imports the
    mission module and reads ``pEnemies`` / ``pFriendlies`` etc., letting
    those lists change at runtime as ships join or die.
    """
    import importlib
    try:
        mod = importlib.import_module(module_name)
    except ImportError:
        return ObjectGroup()
    arg = getattr(mod, attr_name, None)
    return ObjectGroup_ForceToGroup(arg) if arg is not None else ObjectGroup()


def ObjectGroupWithInfo_Cast(obj):
    return obj if isinstance(obj, ObjectGroupWithInfo) else None


# ── ObjectClass module-level helpers ──────────────────────────────────────────

def _mark_deleted(obj) -> None:
    """Mark `obj` gone from the world (THE GONE-OBJECT RULE: an effect-queue
    entry naming it is skipped at delivery). An ObjectClass's mark is its
    native record's `obj_deleted` (C runtime phase 2 Task 8,
    objects_native.h: the row, or the parked record), which the effect
    drain (native/src/host/effect_drain.cc) and warp read; any other object
    keeps `__dict__["_deleted"] = True` (one with no `__dict__` is left
    alone)."""
    if _host_mod.object_mark_deleted(obj):
        return
    d = getattr(obj, "__dict__", None)
    if d is not None:
        d["_deleted"] = True


def broadcast_object_deleted(obj) -> None:
    """Post ET_DELETE_OBJECT_PUBLIC (source == destination == obj) — BC's
    "this object is leaving the world" notice. 14 SDK files subscribe with
    target = the object (ConditionExists.py:39, MissionLib.py:2488).
    Call ONLY where an object is actually destroyed: an explicit
    DeleteObjectFromSet, the end of ship_death's linger, and the SetDeleteMe
    sweep. RemoveObjectFromSet is also how warp MOVES a ship between sets,
    so it must not post this.

    The destination (obj itself) is a TGEventHandlerObject, so
    TGEventManager.AddEvent reaches it through the deliberately UNguarded
    destination-dispatch path (dest.ProcessEvent(event)) — an SDK instance
    handler (ConditionExists.Deleted) can raise. Guarded here, once, so
    every caller is a single plain call: matching BC's own policy of
    reporting a Python handler exception and continuing, the same ruling as
    ObjectGroup.broadcast_membership above."""
    # Gone from the world: an effect-queue entry naming it is skipped at
    # delivery (native damage, THE GONE-OBJECT RULE in
    # engine/appc/effect_queue.py).
    _mark_deleted(obj)
    import App
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_DELETE_OBJECT_PUBLIC)
    evt.SetSource(obj)
    evt.SetDestination(obj)
    try:
        App.g_kEventManager.AddEvent(evt)
    except Exception:
        App.g_kEventManager._log_broadcast_failure(
            "ET_DELETE_OBJECT_PUBLIC -> %s" % (
                obj.GetName() if hasattr(obj, "GetName") else obj), evt)
    forget_deleted(obj)


def forget_deleted(obj) -> None:
    """Drop every engine-side reference that would outlive a destroyed
    object, as BC's delete does. Called once the delete notice has been
    dispatched. Without it, Quick Battle's End freed nothing: every later
    battle carried each earlier one's ships, AI trees, conditions, event
    handlers, proximity checks, native combat rows and transform slots."""
    forget_deleted_all((obj,))


def forget_deleted_all(objs) -> None:
    """forget_deleted for each of `objs`, with ONE id-registry scan for what
    is attached to them (release_ids' scan, per object, copies the whole
    registry: a mission swap deleting a set of a hundred objects would copy
    it a hundred times). Each is marked gone first (THE GONE-OBJECT RULE:
    an effect-queue entry naming it is skipped at delivery, the C drain's
    gone rule, effect_drain.h) -- broadcast_object_deleted marks it before
    its notice too; a set deletion posts none."""
    from engine.appc.projectiles import Torpedo, forget as _forget_torpedo
    attached = []
    for obj in objs:
        _mark_deleted(obj)
        if isinstance(obj, Torpedo):
            _forget_torpedo(obj)
        else:
            from engine.appc import ai_teardown, planet, registry_texture
            from engine.appc import ship_lifecycle, target_menu
            from engine.appc.ships import ShipClass
            if isinstance(obj, ShipClass):
                ai_teardown.tear_down(obj)
            planet.forget_deleted(obj)
            ship_lifecycle.forget(obj)
            registry_texture.forget(obj)
            target_menu.forget_ship(obj)
            attached.append(obj)
        _release_own_ids(obj)
    _release_attached_ids(attached)


def forget_deleted_with_sets(sets, spare_in_transit) -> None:
    """`sets` were deleted, and every object in them with them (SetManager.
    DeleteSet / DeleteAllSets / delete_sets: a mission swap's sets, a
    system's Terminate, E8M2's "we won't be returning"). Each is released as
    DeleteObjectFromSet releases it (forget_deleted), without its delete
    notice or set-exit broadcasts: no event was ever posted for these, and
    a swap runs this while the old mission's handlers are still registered
    (our design; what BC posts here is unknown). Unlike DeleteObjectFromSet
    it stays listed in the dead set, with that set as its containing set: a
    deleted set keeps answering like its dict (ruling: tests/unit/
    test_set_index.py, test_a_set_deleted_by_a_mission_change_still_answers
    _like_its_dict) and `_objects` has one writer, the three doors
    (test_objects_dict_has_one_writer). Not released:
      - an object whose containing set is another set (moved out under a
        stale name): not these sets' to delete;
      - with `spare_in_transit`, a ship a playing WarpSequence holds
        (warp.ships_in_transit): its sequence owns it and carries it on to
        its destination, AI and id intact, as before (ruling, Stage 4c
        fixes Task 4). A swap passes False: it stops every warp but the
        player's, whose ship is in the kept "warp" set.
    Each set's own id goes too. One id-registry scan for all of them."""
    transit = ()
    if spare_in_transit:
        from engine.appc import warp
        transit = warp.ships_in_transit()
    objs = []
    for pSet in sets:
        for obj in list(pSet._objects.values()):
            try:
                cset = _host_mod.object_containing_set(obj)
            except AttributeError:
                cset = pSet
            if cset is not pSet:
                continue
            if id(obj) in transit:
                continue
            objs.append(obj)
    if objs:
        forget_deleted_all(objs)
    for pSet in sets:
        _release_own_ids(pSet)


def release_ids(obj) -> None:
    """Take a destroyed object, and its subsystems, out of the id registry.

    BC deletes the object here, so its id stops resolving: SDK scripts that
    kept an id (Actions/ShipScriptActions.py, EffectScriptActions.py) get
    None from TGObject_GetTGObjectPtr and guard for it. Held in the strong
    registry instead, a destroyed ship lived for the rest of the session
    with its AI tree, conditions, handlers, native combat row and transform
    slot: a Quick Battle's End freed nothing, and every battle after the
    first ran with all earlier ones still attached. Called AFTER the
    delete notice, whose handlers receive the object."""
    from engine.appc.projectiles import Torpedo
    _release_own_ids(obj)
    # One registry scan per deletion -- never for a torpedo, which has
    # nothing attached and is released on every hit.
    if not isinstance(obj, Torpedo):
        _release_attached_ids((obj,))


def _release_own_ids(obj) -> None:
    """The object's own id and its subsystems'."""
    from engine.core.ids import unregister
    obj_id = getattr(obj, "_obj_id", None)
    if obj_id is None:
        return
    unregister(obj_id)
    from engine.appc.ships import ShipClass
    if isinstance(obj, ShipClass):
        from engine.appc.subsystems import iter_subsystems
        for sub in iter_subsystems(obj):
            sub_id = getattr(sub, "_obj_id", None)
            if sub_id is not None:
                unregister(sub_id)


def _release_attached_ids(objs) -> None:
    """What is part of one of `objs` and goes with it in BC, but is
    registered on its own: subsystems a re-run of the ship's setup replaced
    (no longer reachable from the ship, still pointing at it through
    _parent_ship), and proximity checks attached to it (ProximityCheck.
    _anchor, stored as _anchor_obj). One registry scan for all of them."""
    gone = {id(o) for o in objs if getattr(o, "_obj_id", None) is not None}
    if not gone:
        return
    from engine.core import ids
    from engine.core.ids import unregister
    # dict.copy(), not list(items()): that allocated a tuple per entry, any
    # of which could start a collection whose finalizers (SDK conditions
    # tear down in __del__) register or unregister ids mid-copy, and the
    # snapshot raised "dictionary changed size during iteration". The copy
    # runs in C with no per-entry allocation, so no Python code runs in it.
    from engine.appc.subsystems import ShipSubsystem
    for oid, o in ids._registry.copy().items():
        d = getattr(o, "__dict__", None)
        if d is None:
            continue
        # A subsystem's `_parent_ship` is row-owned (Stage 7b Task 2): not
        # in the dict while the row lives, so read through the descriptor
        # (None when never set). Anything else that names a ship there
        # (ObjectEmitterProperty) keeps a plain attribute.
        owner = (getattr(o, "_parent_ship", None)
                 if isinstance(o, ShipSubsystem) else d.get("_parent_ship"))
        if id(owner) in gone or id(d.get("_anchor_obj")) in gone:
            unregister(oid)


def ObjectClass_Cast(obj) -> "ObjectClass | None":
    """Return obj if it is an ObjectClass, else None.

    SDK callers (Effects.py:555, MissionLib.py:1516/3919) chain
    ``App.ObjectClass_Cast(pUnknown).GetName()`` after a downcast — in
    Phase 1 the cast is a runtime isinstance check.  Returns None for
    non-ObjectClass inputs so SDK guards (`if pObject:`) short-circuit
    correctly.
    """
    return obj if isinstance(obj, ObjectClass) else None


def PhysicsObjectClass_Cast(obj) -> "PhysicsObjectClass | None":
    """Return obj if it is a PhysicsObjectClass, else None.

    SDK pattern (AI/PlainAI/Intercept.py): cast a generic target to its
    physics-object form before reading velocity/acceleration. Targets
    that are bare ObjectClass / PlacementObject have no velocity, so
    callers fall back to current position when this returns None.
    """
    return obj if isinstance(obj, PhysicsObjectClass) else None


def DamageableObject_Cast(obj) -> "DamageableObject | None":
    """Return obj if it is a DamageableObject, else None.

    SDK pattern (AI/Preprocessors.py:1438 — SelectTarget.FindGoodTarget):
    ``pDam = App.DamageableObject_Cast(pOldTarget)`` then guard with
    ``if pDam:`` before checking ``pDam.IsDead()`` / ``pDam.IsDying()``.
    None for non-damageable targets keeps the SDK's truthiness guards
    correct (the dead/dying skip only applies when the cast succeeds).
    """
    return obj if isinstance(obj, DamageableObject) else None


def ObjectClass_GetObject(pSet, name) -> "ObjectClass | None":
    """Look up an object by name within a SetClass.

    SDK pattern: ``App.ObjectClass_GetObject(pSet, sObjectName)`` (Camera.py:374).
    Mirrors the per-class GetObject helpers (ShipClass_GetObject, CharacterClass_GetObject)
    but without the type filter — returns whatever is registered under the name.
    """
    if pSet is None:
        from engine.appc.sets import SetClass_GetNull
        pSet = SetClass_GetNull()
    if not hasattr(pSet, "GetObject"):
        return None
    obj = pSet.GetObject(str(name))
    return obj if isinstance(obj, ObjectClass) else None


def PhysicsObjectClass_GetObject(pSet, name) -> "PhysicsObjectClass | None":
    """Look up a PHYSICS object by name within a SetClass.

    SDK signature: ``App.PhysicsObjectClass_GetObject(pSet, sName)`` — used by
    AI.PlainAI.FollowWaypoints.Update (sdk/.../FollowWaypoints.py:132) to resolve
    its destination before falling back to PlacementObject_GetObject. Mirrors
    ShipClass_GetObject's type-filtered lookup: returns the object only when it is
    a PhysicsObjectClass (ships, debris, physics props), else None so the SDK's
    placement fallback runs for pure Waypoint/PlacementObject targets. Without
    this the name fell through App.__getattr__ to a truthy _NamedStub, the SDK's
    `pObject == None` guard never matched, and the destination collapsed."""
    if pSet is None or not hasattr(pSet, "GetObject"):
        return None
    obj = pSet.GetObject(str(name))
    if isinstance(obj, PhysicsObjectClass):
        return obj
    return None


def ObjectClass_GetObjectByID(pSet, obj_id) -> "ObjectClass | None":
    """Look up an object by integer ID, scoped to pSet (or globally if None).

    SDK pattern (MissionLib.py:3219): ``App.ObjectClass_GetObjectByID(
    App.SetClass_GetNull(), idTarget)`` — a None pSet means "search the
    null set", which in Appc semantics scans the global object table.
    Phase 1 routes through ``engine.core.ids.get_object_by_id``.

    A None obj_id yields None (no object), matching real Appc's null-id
    semantics. SDK callers pass None for an unset target — e.g.
    Conditions/ConditionIncomingTorps.CheckTorpedo queries an as-yet-unset
    iTargetID and relies on a falsy return — so this must not raise.
    """
    if obj_id is None:
        return None
    from engine.core.ids import get_object_by_id
    obj = get_object_by_id(int(obj_id))
    return obj if isinstance(obj, ObjectClass) else None


def DamageableObject_GetObjectByID(pSet, obj_id) -> "DamageableObject | None":
    """Look up a DamageableObject by integer ID, scoped to pSet (globally if None).

    The damageable sibling of ObjectClass_GetObjectByID. SDK caller:
    ``Effects.DeathExplosionDamage`` (Effects.py:689), the action BC's death
    cascade schedules for ~30% of its explosions::

        pObject = App.DamageableObject_GetObjectByID(None, iObjectID)
        if (pObject):
            pObject.AddDamage(pEmitPos, fRadius, fDamage)

    Undefined, this resolved to a truthy App._NamedStub: the `if (pObject)`
    guard passed and every death-cascade hull carve was swallowed by the stub.

    Narrows to DamageableObject deliberately — the caller goes straight to
    AddDamage, which a non-damageable ObjectClass (Waypoint, LightPlacement)
    cannot service. A None obj_id yields None, matching the ObjectClass form.
    """
    if obj_id is None:
        return None
    from engine.core.ids import get_object_by_id
    obj = get_object_by_id(int(obj_id))
    return obj if isinstance(obj, DamageableObject) else None


# ── IsNull ────────────────────────────────────────────────────────────────────

def IsNull(obj) -> int:
    """Return 1 when obj is the null sentinel, 0 otherwise.

    SDK iteration pattern (MissionLib.HideCharacters, CharacterMenuInterface):

        pObject = pSet.GetFirstObject()
        while not App.IsNull(pObject):
            ...
            pObject = pSet.GetNextObject(pObject.GetObjID())
            if (pObject.GetObjID() == pFirstObject.GetObjID()):
                pObject = App.CharacterClass_CreateNull()   # null sentinel

    Considers as "null":
    * Python None
    * Any object marked with ``_is_null = True`` (CharacterClass_CreateNull
      sets this flag so the iteration loop exits cleanly)
    * App._NamedStub fall-through stubs — these represent unimplemented
      engine calls.  Treating them as null lets iteration loops over not-yet-
      implemented set methods (GetFirstObject / GetNextObject) terminate
      after the first iteration instead of looping forever.

    Note: inspect the instance dict directly, not ``getattr(obj, "_is_null",
    False)``, so a duck-typed object or stub answering any name cannot read
    as null (TGObject itself has no catch-all since Stage 4d).
    """
    if obj is None:
        return 1
    # Detect stub-class instances by class name (avoids importing App at
    # module load time and the resulting circular dependency).  All three
    # stub families represent "no real implementation" — for the SDK iteration
    # patterns IsNull guards, treating them as null lets the loop exit.
    cls_name = type(obj).__name__
    if cls_name in ("_NamedStub", "_Stub", "_RendererStub", "_NodeStub"):
        return 1
    try:
        if obj.__dict__.get("_is_null", False):
            return 1
    except AttributeError:
        pass
    return 0


# --- BC's damage-geometry switches (App-module functions, not methods) ------
# App.py binds these at module level (App.py:11251-11261), not on the class.
# They were truthy _NamedStubs; E3M1 stores their results and writes them back.
# Import placed here, next to the one function group that uses it, rather
# than with the file's top-of-file dependency imports (TGEventHandlerObject,
# TGPoint3/TGMatrix3, get_store) that the rest of this module actually needs
# at load time. Confirmed cycle-free: engine.appc.damage_geometry does not
# import this module, directly or transitively.
from engine.appc import damage_geometry as _damage_geometry


def DamageableObject_SetDamageGeometryEnabled(value) -> None:
    _damage_geometry.set_damage_geometry_enabled(value)


def DamageableObject_IsDamageGeometryEnabled() -> int:
    return _damage_geometry.is_damage_geometry_enabled()


def DamageableObject_SetVolumeDamageGeometryEnabled(value) -> None:
    _damage_geometry.set_volume_damage_geometry_enabled(value)


def DamageableObject_IsVolumeDamageGeometryEnabled() -> int:
    return _damage_geometry.is_volume_damage_geometry_enabled()


def DamageableObject_SetBreakableComponentsEnabled(value) -> None:
    _damage_geometry.set_breakable_components_enabled(value)


def DamageableObject_IsBreakableComponentsEnabled() -> int:
    return _damage_geometry.is_breakable_components_enabled()
