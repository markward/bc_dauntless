import re
import sys
from functools import lru_cache

import _dauntless_host as _h

import engine.dev_mode as dev_mode
from engine.appc import c_getters as _c_getters
from engine.appc import proximity_cache
from engine.appc import proximity_table
from engine.appc import native_combat
from engine.appc.events import TGEventHandlerObject
from engine.core.ids import TGObject, implements


def _store_containing_set(obj, pset) -> None:
    """THE SET DOORS' write of `obj`'s containing set. An ObjectClass's is a
    member of its native record (objects_native.h; C runtime phase 2 Task
    8: the Set row's handle, -2 for a set with no row, and the kept
    referent; a torpedo's table row and scan group follow it in the same C
    write, C runtime phase 2 Task 11c). A class with a `_containing_set` of
    its own is assigned it too; a debris chunk's is its native record's
    (the same C write, C runtime phase 2 Task 12); any other object only if
    it has the attribute (a test double)."""
    from engine.appc.objects import ObjectClass
    is_object = isinstance(obj, ObjectClass)
    if is_object or isinstance(obj, _h.DebrisChunkBase):
        _h.object_set_containing_set(obj, pset)
    elif hasattr(obj, "_containing_set"):
        obj._containing_set = pset
    if is_object and hasattr(type(obj), "_containing_set"):
        obj._containing_set = pset


def _containing_set_of(obj):
    """`obj`'s containing set as the doors read it (an ObjectClass's
    GetContainingSet; any other object's `_containing_set`), None without
    one."""
    try:
        return _h.object_containing_set(obj)
    except AttributeError:
        return None


@lru_cache(maxsize=1)
def _systems_tgl():
    """The Systems.TGL localization database (system + region display names),
    or None if it can't be loaded (e.g. game/ not installed). Cached."""
    try:
        from engine.appc.localization import TGLocalizationManager
        return TGLocalizationManager().Load("data/TGL/Systems.TGL")
    except Exception:
        return None


def SetClass_MakeDisplayName(set_name):
    """App.SetClass_MakeDisplayName — human-readable label for a set/region
    name. Mirrors real Appc: look the set name up in Systems.TGL (e.g.
    'Vesuvi4' -> 'Vesuvi Dust Cloud', 'Multi1' -> 'Asteroids'); fall back to
    inserting a space before a trailing digit run ('Albirea1' -> 'Albirea 1')
    for the planet regions that have no localized name. Always a real str (never
    a _NamedStub), so the baked catalog and the live SDK menu produce identical
    labels for the same set."""
    name = str(set_name)
    db = _systems_tgl()
    if db is not None and db.HasString(name):
        return str(db.GetString(name))
    return re.sub(r"(?<=\D)(\d+)$", r" \1", name)


class _RendererStub:
    """Returned by SetClass's stubs for its BC renderer-only methods not
    needed yet (CreateCamera, DeleteLightFromSet, GetBackdropRoot, ...).

    Chainable: pSet.GetLight("x").AddIlluminatedObject(y) succeeds silently.
    Truthy: SDK guards like `if pCamera:` don't short-circuit.
    """
    def __getattr__(self, name: str):
        return self
    def __call__(self, *args, **kwargs):
        return _RendererStub()
    def __bool__(self):
        return True
    def __repr__(self):
        return "<_RendererStub>"


class SetEffectRoot:
    """The set's effect-attach node — returned by SetClass.GetEffectRoot().

    SDK contract (all 9 call sites, e.g. Effects.py:616/784, E1M2.py:3111):
    only ever passed to a particle controller's AttachEffect(root); no method
    is ever called ON it. Controllers store it in _attach_node, which the
    renderer does not read — this object exists for identity/fidelity (one
    stable handle per set, mirroring the NiNodePtr the real engine returns)
    and as the hook for future set-scoped effect lifetime. Deliberately NOT
    a scene-graph node, and deliberately has NO __getattr__ fallback (a
    permissive fallback is how this was silently broken before).
    """
    __slots__ = ("_set",)

    def __init__(self, owner_set):
        self._set = owner_set

    def GetSet(self):
        return self._set

    def __repr__(self):
        return "<SetEffectRoot %r>" % (self._set.GetName(),)


# A removal door's pop default: tells "absent" from a member stored as None.
_ABSENT = object()

# engine.appc.set_index, fetched on GetClassObjectList's first call (the AI's
# hot path) rather than imported per call. Not a top-level import: the
# facade imports App and ships at load, which cycles back through this module.
_set_index = None


def _load_set_index():
    global _set_index
    from engine.appc import set_index
    _set_index = set_index
    return set_index


_RENDERER_STUBS: dict = {}


def _renderer_stub_method(name: str):
    """SetClass's stub for BC method `name` (installed by
    engine/core/app_surface.py for every BC name the class does not
    implement): a fresh truthy, chainable _RendererStub, as SetClass's old
    catch-all __getattr__ answered (Stage 4d removed it; a name BC's
    SetClass never had raises AttributeError, as in BC)."""
    fn = _RENDERER_STUBS.get(name)
    if fn is not None:
        return fn
    from engine.core import app_surface
    from engine.core import stub_telemetry

    def fn(self, *args, **kwargs):
        if stub_telemetry.ENABLED:
            stub_telemetry.record_attr(type(self).__name__, name)
        return _RendererStub()
    fn = _RENDERER_STUBS[name] = app_surface.mark(fn, name, "a _RendererStub")
    return fn


class SetClass(TGEventHandlerObject):
    # Renderer stubs for every BC name the class does not implement.
    _app_stub_factory = staticmethod(_renderer_stub_method)

    def __init__(self):
        # THE MAIN THREAD FIRST, before the id registry's strong entry
        # (TGObject's C __init__): a refused create leaves nothing behind
        # (hygiene 5.1; register's refusal below came too late).
        if not _h.is_main_thread():
            raise RuntimeError(
                "%s.__init__: off the main thread (the main thread only); "
                "nothing was written" % type(self).__name__)
        super().__init__()
        self._name: str = ""
        # The members, {identifier: object} in slot order: a read-only
        # dict (`_h.SetMembers`), written with the native set index by the
        # three membership doors below and nothing else (native App layer
        # Stage 7d). Never rebound: a door refuses anything but a SetMembers.
        self._objects: dict[str, object] = _h.SetMembers()
        # `_objects` minus torpedoes, in the same order: the proximity walk's
        # candidates (planet.ProximityManager._candidates). A fight keeps
        # ~1,500 torpedoes in its set, none occupying space, and walking them
        # per AvoidObstacles query was a quarter of all AI time at 64 ships.
        # Written by the same doors, in the same calls.
        self._non_torpedo: dict[str, object] = _h.SetMembers()
        # Camera registry — driven by AddCameraToSet / SetActiveCamera.
        # CutsceneCameraBegin (sdk/.../Actions/CameraScriptActions.py) checks
        # `if not pSet.GetCamera(sCamera):` to decide whether to add a new
        # cutscene camera, so GetCamera must return None until something is
        # actually added.  Returning a truthy renderer stub triggers the
        # "already been called" KeyError on first invocation.
        self._cameras: dict[str, object] = {}
        self._active_camera_name: "str | None" = None
        # Lights — populated by App.LightPlacement_Create + Config*Light or by
        # the pSet.Create*Light shortcut methods below. _lights_by_name is the
        # GetLight index; _lights preserves insertion order for aggregation.
        # Forward-quoted to avoid an import cycle (engine.appc.lights imports
        # from engine.appc.placement which imports from engine.appc.objects).
        self._lights: 'list["Light"]' = []
        self._lights_by_name: 'dict[str, "Light"]' = {}
        # Backdrops — populated by pSet.AddBackdropToSet(). Ordered list
        # (insertion order = draw order); names aren't indexed because BC
        # scripts only ever pass them positionally to AddBackdropToSet,
        # never look them up later.
        self._backdrops: 'list["Backdrop"]' = []
        # Lens flares — populated by App.LensFlare_Create(pSet). Stored in
        # insertion order; the renderer aggregator walks this list.
        self._lens_flares: 'list["LensFlare"]' = []
        # Subscriber list for add/remove notifications. See subscribe().
        self._subscribers: list = []
        # Lazily-created SetEffectRoot handle. See GetEffectRoot().
        self._effect_root: "SetEffectRoot | None" = None
        # The native combat mirror row (engine/appc/native_combat.py): the
        # set's ordered ship/nebula lists and its resolved profile frame.
        # Last, so the first push sees a complete set.
        native_combat.register(self, "Set")

    def subscribe(self, callback) -> None:
        """Register a callback notified on every AddObjectToSet /
        RemoveObjectFromSet / DeleteObjectFromSet. Callback signature:
        ``callback(event: str, obj, identifier: str)`` where event is
        ``"added"`` or ``"removed"``.

        Used by the target-menu layer to track ship comings-and-goings
        without polling.
        """
        if callback not in self._subscribers:
            self._subscribers.append(callback)

    def unsubscribe(self, callback) -> None:
        """Remove a previously-subscribed callback.

        Silent if the callback isn't currently subscribed.
        """
        if callback in self._subscribers:
            self._subscribers.remove(callback)

    def _fire(self, event: str, obj, identifier: str) -> None:
        # Snapshot the subscriber list so a callback that unsubscribes
        # during dispatch doesn't disturb the iteration.
        for cb in list(self._subscribers):
            try:
                cb(event, obj, identifier)
            except Exception:
                # One broken subscriber must not break the chain. Real
                # production reporting could log this; for the headless
                # shim we swallow and continue.
                pass

    def GetName(self) -> str:
        return self._name

    def SetName(self, name: str) -> None:
        self._name = name
        # The profile frame is resolved from the name (QuickBattle renames a
        # set in place, which unmaps it): push the resolved frame.
        native_combat.push_set_frame(self)

    def GetDisplayName(self, out_string=None):
        """SDK out-param idiom: ``kName = App.TGString();
        pSet.GetDisplayName(kName)`` (HelmMenuHandlers.py:405 "Entering
        <system>" banner, BridgeHandlers.py:1403 helm tooltip). Derived from
        the set name via SetClass_MakeDisplayName (Systems.TGL lookup, digit
        fallback), matching real Appc. Previously fell through __getattr__ to
        a _RendererStub, which silently left the out-param untouched."""
        from engine.appc.localization import TGString
        name = SetClass_MakeDisplayName(self._name)
        if out_string is not None:
            out_string.SetString(name)
            return out_string
        return TGString(name)

    def GetEffectRoot(self) -> SetEffectRoot:
        """SDK SetClass_GetEffectRoot (App.py:3536) — the node transient VFX
        (debris, explosions, sparks) are parented to. Lazy, cached: one stable
        SetEffectRoot per set for the set's lifetime (NiNodePtr semantics —
        the same handle every call). Previously fell through __getattr__ to a
        fresh _RendererStub per call."""
        if self._effect_root is None:
            self._effect_root = SetEffectRoot(self)
        return self._effect_root

    def SetRegionModule(self, module_name: str) -> None:
        self._region_module = module_name

    def GetRegionModule(self):
        return getattr(self, "_region_module", None)

    def SetProximityManagerActive(self, active: int) -> None:
        pass

    def AddObjectToSet(self, obj, identifier: str) -> bool:
        # The SDK always names a member with a string. Anything else is
        # refused before any state changes: the native set index keys
        # entries by string, so a non-str key in `_objects` would put the
        # dict and the index out of step.
        if not isinstance(identifier, str):
            raise TypeError(
                f"AddObjectToSet: identifier must be a str, not "
                f"{type(identifier).__name__}")
        # The door writes the object's record (the containing set): THE
        # MAIN-THREAD RULE refuses it off the main thread before any effect
        # (objects_native.h; C runtime phase 2 Task 8 fix round 1).
        _h.object_main_only(obj, "AddObjectToSet")
        # A TGObject with no SetName of its own is not renamed (TGObject's
        # catch-all used to answer a no-op stub: Stage 4d R1).
        if (implements(obj, "SetName") if isinstance(obj, TGObject)
                else hasattr(obj, "SetName")):
            obj.SetName(identifier)
        _store_containing_set(obj, self)
        # One native call writes `_objects`, `_non_torpedo`, the set index
        # and (when the contact view changed) the Set row (Stage 7d spec
        # sections 2.2-2.3); then its follow-ups, in the order the Python
        # doors ran them (the phase 2 door contract,
        # p2_set_doors_behaviour, pins it): the contact view's (an off-main door's
        # queued row push, the mark), then the proximity bump.
        set_index = _set_index or _load_set_index()
        # Held to the end, as before the door moved native: an overwritten
        # member is released after this add's broadcasts (Task 2 review M2).
        previous = self._objects.get(identifier)  # noqa: F841
        flags = _h.set_door_add(self, identifier, obj,
                                set_index.record_args(obj))
        set_index._follow(self, flags)
        if flags & set_index.NT_CHANGED:
            # Only when `_non_torpedo` changed: torpedoes are not candidates,
            # and a sized one is covered by the projectiles `_radius` setter
            # bump.
            proximity_cache.bump()
        from engine.appc.ships import ShipClass
        from engine.appc import ship_lifecycle
        if isinstance(obj, ShipClass):
            ship_lifecycle.publish_added(obj)
            self._resolve_player_identity_before_broadcast(obj, identifier)
        self._fire("added", obj, identifier)
        # BC broadcasts ET_ENTERED_SET whenever a ship is added to a set. Mission
        # region state machines (E2M2.EnterSet -> TrackPlayer, etc.) hang off it;
        # without it every set-transition-gated beat and viewscreen cutscene stays
        # dead. _containing_set is already set above so EnterSet's
        # GetContainingSet().GetName() resolves. See _broadcast_set_transition.
        self._broadcast_set_transition(obj, entered=True)
        from engine.appc.objects import ObjectGroup
        ObjectGroup.broadcast_membership(obj, entered=True)
        return True

    @staticmethod
    def _resolve_player_identity_before_broadcast(obj, identifier: str) -> None:
        """MissionLib.CreatePlayerShip (SDK, unchanged) always does
        ``loadspacehelper.CreateShip(...)`` — which lands here via
        ``AddObjectToSet`` — *before* calling ``pGame.SetPlayer(pPlayer)``.
        Every SDK call site creates the player's ship with the identifier
        literally ``"player"`` (or ``"Player"`` in QuickBattle.py:2888) —
        confirmed by grepping every ``CreatePlayerShip(`` call in the SDK.

        Region scripts that auto-configure on the player's *initial* set
        entry (e.g. Systems/Starbase12/Starbase12_S.py:EnterSet, which
        enables Bridge's Dock button once Graff's control room is built)
        read ``App.Game_GetCurrentPlayer()`` to confirm the entering ship is
        the player. Because our event dispatch is synchronous (ET_ENTERED_SET
        fires inline, not queued), that read happens *before* the SDK's own
        SetPlayer call — so GetPlayer() is still None, the identity check
        raises AttributeError, and EnterSet bails out silently, leaving the
        Dock button permanently disabled (E6M2 Starbase 12 repro).

        Resolve the player identity here, before the broadcast, so it's
        already correct when EnterSet-style handlers read it. The SDK's own
        later SetPlayer(pPlayer) call becomes a harmless re-assignment to the
        same object (already a tolerated pattern — HelmMenuHandlers.SetPlayer
        already runs once from CreateMenus() and again from ET_SET_PLAYER)."""
        if identifier.lower() != "player":
            return
        import App
        pGame = App.Game_GetCurrentGame()
        if pGame is not None and pGame.GetPlayer() is not obj:
            pGame.SetPlayer(obj)

    # GetObject(name) is a C fixed getter (`self._objects.get(name)`;
    # engine/appc/c_getters.py, Stage 7d Task 4).

    def RemoveObjectFromSet(self, name: str):
        set_index = _set_index or _load_set_index()
        obj = self._objects.get(name)
        if obj is not None:
            _h.object_main_only(obj, "RemoveObjectFromSet")  # before any effect
            # The entry leaves the contact view before the handlers; it stays
            # in `_objects` (and the class lists) until the pop below.
            set_index._follow(self, _h.set_door_leaving(self, name))
            self._fire("removed", obj, name)
            self._broadcast_set_transition(obj, entered=False)
            from engine.appc import sensor_contacts
            try:
                sensor_contacts.on_exited_set(self, obj)
            except Exception as _e:
                dev_mode.log_swallowed("sensor_contacts.on_exited_set", _e)
            from engine.appc.objects import ObjectGroup
            ObjectGroup.broadcast_membership(obj, entered=False)
            self._clear_containing_set(obj)
        return self._pop_member(set_index, name)

    def _pop_member(self, set_index, name):
        """A removal door's pop, after its handlers: one native call pops
        `_non_torpedo` and `_objects` and removes the index entry; then its
        follow-ups, in the Python doors' order. The removed object, or None
        for an absent (or non-str) name."""
        removed, flags = _h.set_door_pop(self, name, _ABSENT)
        if flags & set_index.NT_CHANGED:
            proximity_cache.bump()  # after the handlers, at the index pop
        if removed is _ABSENT:
            return None
        from engine.audio import hum_allocator
        hum_allocator.mark_dirty()  # flag write only: a removed ship stops humming
        set_index._follow(self, flags)
        self._forget_in_proximity(removed)
        return removed

    def DeleteObjectFromSet(self, name: str) -> None:
        set_index = _set_index or _load_set_index()
        obj = self._objects.get(name)
        if obj is not None:
            _h.object_main_only(obj, "DeleteObjectFromSet")  # before any effect
            set_index._follow(self, _h.set_door_leaving(self, name))
            self._fire("removed", obj, name)
            self._broadcast_set_transition(obj, entered=False)
            from engine.appc import sensor_contacts
            try:
                sensor_contacts.on_exited_set(self, obj)
            except Exception as _e:
                dev_mode.log_swallowed("sensor_contacts.on_exited_set", _e)
            from engine.appc.objects import ObjectGroup, broadcast_object_deleted
            ObjectGroup.broadcast_membership(obj, entered=False)
            broadcast_object_deleted(obj)
            self._clear_containing_set(obj)
        self._pop_member(set_index, name)

    def _forget_in_proximity(self, obj) -> None:
        """An object that left this set leaves its manager list too (ruling
        6): Quick Battle UpdateObject's every ship in and never RemoveObject's
        one, so an evicted hulk, a ship deleted at End Combat or one that
        warped away was still returned by AvoidObstacles' queries. Not while
        it is still a member under another name (including one a handler on
        the removal broadcast re-added it under)."""
        pm = self.__dict__.get("_proximity_manager")
        if obj is None or pm is None or not pm._holds(obj):
            return
        if _h.set_index_holds(self, obj):  # any entry, LEAVING included
            return
        pm._forget(obj)

    def _clear_containing_set(self, obj) -> None:
        """Stop `obj` reporting THIS set once it has left it, so
        engine.systems.frames gives it no frame (never a stale one) --
        Plan 2's frame equality would otherwise let a removed object keep
        interacting with everything still in this set.

        Checked, not unconditional: a synchronous handler on the removal
        broadcast above (subscribe callback, ET_EXITED_SET handler, ...) may
        already have re-added `obj` to a DIFFERENT set before we get here --
        that new containing set must win, not be stomped back to None."""
        if _containing_set_of(obj) is self:
            _store_containing_set(obj, None)

    def _broadcast_set_transition(self, obj, *, entered: bool) -> None:
        """Post ET_ENTERED_SET / ET_EXITED_SET for a ship joining/leaving this
        set, mirroring BC's set-membership broadcasts that drive mission region
        state machines.

        Only ShipClass objects broadcast (BC's ET_*_SET handlers all cast the
        destination via ShipClass_Cast and bail on None — grids, waypoints, and
        characters never trigger region logic). The exit event carries this set's
        name as a CString because ExitSet reads pEvent.GetCString() (the object's
        containing-set may already point at its next set by dispatch time).

        The warp transit set ("warp") is BC's own persistent set, not an
        engine-only artifact (spec §1b) — entering/leaving it broadcasts like
        any other set so missions' PlayerEntersWarpSet (ET_ENTERED_SET)
        handlers run.
        """
        from engine.appc.ships import ShipClass
        if not isinstance(obj, ShipClass):
            return
        import App
        if entered:
            event = App.TGEvent_Create()
            event.SetEventType(App.ET_ENTERED_SET)
        else:
            event = App.TGStringEvent_Create()
            event.SetEventType(App.ET_EXITED_SET)
            event.SetString(self._name)
        event.SetDestination(obj)
        App.g_kEventManager.AddEvent(event)

    def IsLocationEmptyTG(self, point, radius: float, flag: int = 1) -> int:
        """Phase 1 stub — always reports the location as empty."""
        return 1

    # ── Object iteration ─────────────────────────────────────────────────────
    # SDK pattern (MissionLib.HideCharacters):
    #   pObject = pSet.GetFirstObject()
    #   pFirstObject = pObject
    #   while not App.IsNull(pObject):
    #       pObject = pSet.GetNextObject(pObject.GetObjID())
    #       if (pObject.GetObjID() == pFirstObject.GetObjID()):
    #           pObject = App.CharacterClass_CreateNull()  # exit
    # Real iteration must terminate — empty sets return None, populated sets
    # walk and wrap so the wrap-detection branch fires.
    #
    # GetFirstObject and GetNextObject are C fixed getters (c_getters.py,
    # native/src/host/set_iteration.h; Stage 7d Task 4). GetNextObject with
    # an exact int asks the set index's `by_id`; any other argument runs
    # this body, kept verbatim (argument-shape dispatch, not an override
    # gate; spec 2026-11-18-native-app-stage7d-set-membership section 2.4).

    def _get_next_object_py(self, obj_id):
        # Iterate _objects in insertion order, find the one whose GetObjID()
        # matches obj_id, and return the next one (wrapping to first).
        items = list(self._objects.values())
        for i, obj in enumerate(items):
            if hasattr(obj, "GetObjID") and obj.GetObjID() == int(obj_id):
                # Wrap to the head — caller's wrap-detection branch will fire.
                return items[(i + 1) % len(items)]
        return None

    # ── Proximity manager ───────────────────────────────────────────────────
    # SDK pattern (E6M4): pSet.GetProximityManager().AddObject(pProbe).
    # Lazy-create a single per-set instance so AddObject calls accumulate
    # rather than dropping into fresh stubs each call.
    def GetProximityManager(self):
        if self.__dict__.get("_proximity_manager") is None:
            # Lazy import can raise at interpreter shutdown: GC'd SDK
            # conditions (ConditionInRange.__del__) call RemoveAndDelete →
            # GetProximityManager after sys.meta_path is torn down
            # ("ImportError: sys.meta_path is None"). Degrade to None —
            # the shutdown-time caller (ai.py RemoveAndDelete) null-checks.
            try:
                from engine.appc.planet import ProximityManager
            except ImportError:
                return None
            self._proximity_manager = ProximityManager(self)
        return self.__dict__["_proximity_manager"]

    # A set's manager is a proximity door (ii): the pass's table holds each
    # set's check list, so any write of it -- GetProximityManager's lazy
    # creation, or a direct assignment -- moves the proximity epoch
    # (proximity_table.touch_sets; spec 2026-11-18-native-app-stage8-timers-
    # timeslice-proximity section 3.3; our design). Stored in the instance
    # dict under its own name, so `__dict__.get("_proximity_manager")`
    # reads (no creation) are unchanged. Writing the manager a set already
    # has changes nothing, so it does not touch (ProximityCheck._anchor's
    # rule).
    @property
    def _proximity_manager(self):
        return self.__dict__.get("_proximity_manager")

    @_proximity_manager.setter
    def _proximity_manager(self, value) -> None:
        if value is not self.__dict__.get("_proximity_manager"):
            proximity_table.touch_sets()
        self.__dict__["_proximity_manager"] = value

    # ── Cameras ──────────────────────────────────────────────────────────────
    # Mirror sdk/.../App.py:3548-3555.  CutsceneCameraBegin/End rely on the
    # presence/absence semantics; mission scripts also call GetActiveCamera
    # to copy its position when adding a new cutscene camera.

    def GetCamera(self, name: str):
        return self._cameras.get(name)

    def AddCameraToSet(self, camera, name: str) -> None:
        self._cameras[name] = camera

    def RemoveCameraFromSet(self, name: str) -> None:
        self._cameras.pop(name, None)
        if self._active_camera_name == name:
            self._active_camera_name = None

    def DeleteCameraFromSet(self, name: str) -> None:
        # Real SDK wires this onto the base SetClass, not just BridgeSet
        # (sdk/Build/scripts/App.py:3598: SetClass.DeleteCameraFromSet =
        # Appc.SetClass_DeleteCameraFromSet). CutsceneCameraEnd calls it on
        # arbitrary space sets, not only the bridge set.
        self.RemoveCameraFromSet(name)

    def GetActiveCamera(self):
        if self._active_camera_name is None:
            return None
        return self._cameras.get(self._active_camera_name)

    def SetActiveCamera(self, name: str) -> None:
        self._active_camera_name = name

    # ── Lights ──────────────────────────────────────────────────────────────
    # Two SDK call paths populate _lights:
    #   1. App.LightPlacement_Create + kThis.Config*Light (engine/appc/lights.py)
    #   2. pSet.Create*Light (these methods, the shortcut form)
    # GetLight returns the named Light or None — must be None (not a stub) so
    # that scripts using `if pLight: ...` short-circuit for misses.

    def SetBackgroundModel(self, nif, x=0.0, y=0.0, z=0.0):
        # SDK: comm/bridge sets declare their room geometry here. Recorded so
        # the host's realize_set can load + render it. (Was a _RendererStub no-op.)
        self._background_model = (str(nif), (float(x), float(y), float(z)))

    def GetBackgroundModelNIF(self):
        bm = getattr(self, "_background_model", None)
        return bm[0] if bm else None

    def CreateAmbientLight(self, r, g, b, dimmer, name):
        """SDK signature: pSet.CreateAmbientLight(r, g, b, range_or_dimmer, name).

        The 4th arg is "range" in some calls (MissionLib bridge: 19.0) and
        "dimmer" in others (LoadBridge: 0.7). For ambient light, range is
        meaningless (no falloff), so we treat it as dimmer uniformly,
        clamped to [0, 1]. The clamp protects against MissionLib's
        outlier 19.0 — a literal 19× color multiply would blow the bridge
        out to pure white; saturating at 1× is the most visually sensible
        interpretation absent better evidence. (Decision documented during
        the 2026-05-15 bridge-lighting work; see
        docs/superpowers/specs/2026-05-15-bridge-lighting-materials-design.md
        deferred-work item #9 — the true semantics of the 4th arg are
        still unconfirmed.)
        """
        from engine.appc.lights import Light
        clamped_dimmer = min(max(float(dimmer), 0.0), 1.0)
        self._ambient = (float(r), float(g), float(b), clamped_dimmer)
        light = Light(Light.KIND_AMBIENT, name, r, g, b, clamped_dimmer)
        self._lights.append(light)
        self._lights_by_name[name] = light
        return light

    def GetAmbient(self):
        return getattr(self, "_ambient", None)

    def CreateDirectionalLight(self, r, g, b, dimmer, dx, dy, dz, name):
        """SDK signature observed in DeepSpace.py:
            pSet.CreateDirectionalLight(1, 1, 1, 1, 1, 0, 0, "light1")
        i.e. (r, g, b, dimmer, dx, dy, dz, name).
        """
        from engine.appc.lights import Light
        light = Light(Light.KIND_DIRECTIONAL, name, r, g, b, dimmer)
        light._direction_world = (float(dx), float(dy), float(dz))
        self._lights.append(light)
        self._lights_by_name[name] = light
        return light

    def GetLight(self, name):
        return self._lights_by_name.get(name)

    # ── Backdrops ──────────────────────────────────────────────────────────
    # SDK signature: pSet.AddBackdropToSet(obj, name).
    # Insertion order is draw order: StarSphere first, nebula overlays
    # alpha-blended on top in registration order.

    def AddBackdropToSet(self, backdrop, name):
        if hasattr(backdrop, "SetName"):
            backdrop.SetName(name)
        self._backdrops.append(backdrop)
        return None

    # ── Class-typed object queries ──────────────────────────────────────────
    # SDK pattern (AI/Preprocessors.SelectTarget.GetTargetRating, line ~1577):
    #   lpShips = pSet.GetClassObjectList(App.CT_SHIP)
    #   for pShip in lpShips: ...
    # In the original engine, CT_SHIP is an integer type tag and
    # GetClassObjectList returns C++ ObjectClass pointers filtered by that
    # tag. App.CT_* carries those measured ints; engine.appc.object_types maps
    # a tag back to the class this isinstance filter needs. CT_SHIP maps to
    # ShipProperty (the property template, used for the property-set lookup
    # path) but the object-iteration path wants live ShipClass instances, so
    # that one pair is translated on the fly before filtering _objects.
    #
    # The `return []` below is why this resolution is load-bearing: an
    # unresolvable argument produces an EMPTY list, not an exception. Handing
    # this an int tag without the registry would silently drop every nebula,
    # planet and sun out of the renderer's scene push with nothing to notice.
    def GetClassObjectList(self, class_type):
        # Lazy import — engine.appc.sets is imported very early and we want
        # to avoid an import cycle through ships/properties at module load.
        from engine.appc import object_types
        from engine.appc.properties import ShipProperty
        from engine.appc.ships import ShipClass
        # BC passes an int CT_ tag; engine code may still pass a class, and
        # so does any un-pickled pre-flip save (see
        # object_types.resolve_class — that branch is not deletable).
        class_type = object_types.resolve_class(class_type)
        # CT_SHIP maps to ShipProperty (the property template) but the SDK's
        # object-iteration sites want live ShipClass instances. Translate.
        if class_type is ShipProperty:
            class_type = ShipClass
        if not isinstance(class_type, type):
            return []
        # Answered by the native set index (engine/appc/set_index.py), which
        # the three membership doors write together with `_objects`.
        set_index = _set_index or _load_set_index()
        return set_index.class_objects(self, class_type)

    def GetNebula(self):
        """First CT_NEBULA object in this set, or None (SDK SetClass_GetNebula)."""
        from App import Nebula
        for obj in self._objects.values():
            if isinstance(obj, Nebula):
                return obj
        return None

    def GetObjectList(self):
        """Return all objects in this set as a list.

        Engine-internal helper used by bulk-rebuild paths (e.g.
        STTargetMenu.RebuildShipMenus). The SDK does not expose this on the
        SWIG surface; use GetFirstObject/GetNextObject for SDK-visible
        iteration.
        """
        return list(self._objects.values())

    def GetNavPoints(self):
        """Nav points defined in this set (SDK ``SetClass_GetNavPoints``), as a
        real, ITERABLE list.

        Consumed by ``Bridge/HelmMenuHandlers.SetupNavPointsMenuFromSet``:1096,
        which turns each entry into an ``STButton`` under Helm > Nav Points and
        then enables the row iff at least one came back::

            if bOpenable: SetOpenable(); SetEnabled()
            else:         SetNotOpenable(); SetDisabled()

        So this list IS that menu's enabled state. It used to be a hardcoded
        ``return []`` from the era when the headless model carried no
        nav-point objects; that shipped a live E1M1 defect — after warping to
        Starbase 12 the mission tells you to approach via a nav point, and the
        row is permanently greyed and un-openable. The objects have existed for
        a while: E1M1.py:654 calls ``E1M1_Starbase12_P.LoadPlacements``, which
        creates waypoint "Starbase Nav" with ``SetNavPoint(1)``, and
        ``Waypoint_Create`` adds it straight to the named set.

        The flag is asked via ``engine.core.ids.implements`` rather than
        hasattr/getattr-with-default, which cannot answer it on a ``TGObject``
        (an unimplemented BC method is an explicit stub handing back a truthy
        ``_Stub``, so every ship in the set would read as a nav point). Unlike
        ``GetTargetableObjects`` below, an object that does not implement
        ``IsNavPoint`` is EXCLUDED, not kept: nav-pointness is opt-in state
        that only a ``PlacementObject`` carries, and BC's own default is
        ``SetNavPoint(0)`` — every generated ``*_P.py`` sets it explicitly.

        Must not be a stub: SetClass's stub vends a non-iterable
        ``_RendererStub``, which crashes the SDK's ``for pNavPoint in
        lNavPoints`` loop — the original reason this method exists.
        """
        from engine.core.ids import implements

        return [
            obj
            for obj in self._objects.values()
            if implements(obj, "IsNavPoint") and obj.IsNavPoint()
        ]

    def GetTargetableObjects(self, pSkipObject=None, bMustBeAlive=0):
        """Objects in this set that may be targeted (SDK
        ``SetClass_GetTargetableObjects``), as a real, ITERABLE list.

        Consumed by CinematicInterfaceHandlers.CameraTarget:356 — F3 in
        cinematic mode — which immediately does ``range(len(lSources))`` and
        ``lSources[i]``. Must not be a stub: SetClass's stub vends a truthy,
        non-iterable ``_RendererStub``, which sails past the SDK's
        ``if lSources:`` guard and then raises
        ``TypeError: object of type '_RendererStub' has no len()``. Same bug
        class, and the same fix, as GetNavPoints just above.

        ``pSkipObject`` is excluded from the result (CameraTarget passes the
        player: you cannot reverse-target yourself). ``bMustBeAlive`` drops
        dying/dead objects; CameraTarget passes 0 with the comment "Sources
        don't need to be alive...".

        Both filters ask the MRO via engine.core.ids.implements rather than
        hasattr/getattr-with-default, which cannot answer the question on a
        TGObject (an unimplemented BC method is an explicit stub handing back
        a truthy ``_Stub``, so hasattr is True and every object would look
        both targetable and dying). An object that does not implement the call
        at all is kept: IsTargetable's property default is permissive
        (properties.py:260), and an object with no IsDying plainly is alive —
        the same treatment camera_modes._target_alive gives a missing IsDying.

        Waypoints and placements ARE excluded, but by their own flag, not by a
        special case here: PlacementObject sets _targetable False (you cannot
        target a nav marker in BC), because otherwise F3's source cycle — this
        method's only SDK caller — attached the cinematic camera to them.
        """
        from engine.core.ids import implements

        results = []
        for obj in self._objects.values():
            if pSkipObject is not None and obj is pSkipObject:
                continue
            if implements(obj, "IsTargetable") and not obj.IsTargetable():
                continue
            if bMustBeAlive and implements(obj, "IsDying") and obj.IsDying():
                continue
            results.append(obj)
        return results


_c_getters.install(SetClass)


# The manager whose dict feeds the native set order (our design): the
# module's own g_kSetManager from import, and whatever `current_manager_sync`
# last found App.g_kSetManager to be.
_current_manager = None


def register_current_manager(mgr) -> None:
    """Make `mgr` the manager whose _sets pushes the native set order, and
    push its order now."""
    global _current_manager
    _current_manager = mgr
    if mgr is not None:
        mgr._sets._push()


def current_manager_sync() -> None:
    """If App.g_kSetManager was REPLACED (a test's monkeypatch, a mission
    harness), register the new one and push its order whole. A module
    attribute's assignment cannot be hooked, so the native rosters check the
    identity themselves at the start of every stage (motion, rock drift,
    tractors, publish, the AI roster) and call this only on a mismatch."""
    app = sys.modules.get("App")
    mgr = getattr(app, "g_kSetManager", None)
    if mgr is not None and mgr is not _current_manager \
            and isinstance(mgr, SetManager):
        register_current_manager(mgr)


class _SetDict(dict):
    """``SetManager._sets``: a dict whose every write pushes the set order
    (its values in slot order, with multiplicity) to the native rosters
    (set_index.push_set_order; native App layer Stage 3c, spec 2026-11-14
    section 4.5), so the motion walk, the tractor step and the publish walk
    the sets in iter_ships' order with no Python generator (our design).
    Only the CURRENT manager's dict pushes (``App.g_kSetManager``; a test's
    own SetManager does not), and the dict is never swapped unseen:
    ``SetManager._sets`` assignments wrap a plain dict in one and push.
    Writes are rare (a set added or removed), so the whole list is pushed.
    Every write, on any owner, is also a proximity door (``_written``)."""

    __slots__ = ("_owner",)

    def __init__(self, owner, *args) -> None:
        super().__init__(*args)
        self._owner = owner

    def _push(self) -> None:
        # The REGISTERED manager (_current_manager), not a lookup of
        # App.g_kSetManager: this also runs while App.py is being imported,
        # and while sys.modules["App"] is swapped (hardpoint_override_writer
        # records against a stand-in), when a lookup would answer wrongly.
        mgr = _current_manager
        if mgr is self._owner and mgr.__dict__.get("_set_dict") is self:
            from engine.appc import set_index
            set_index.push_set_order(list(dict.values(self)))

    def _written(self) -> None:
        """Every write: a proximity door (i), on ANY owner (the pass's table
        holds the current dict's sets; touching on every owner needs no
        "which manager is current" question; spec 2026-11-18-native-app-
        stage8-timers-timeslice-proximity section 3.3, our design), then the
        native set order."""
        proximity_table.touch_sets()
        self._push()

    def __setitem__(self, key, value) -> None:
        super().__setitem__(key, value)
        self._written()

    def __delitem__(self, key) -> None:
        super().__delitem__(key)
        self._written()

    def pop(self, *args):
        out = super().pop(*args)
        self._written()
        return out

    def popitem(self):
        out = super().popitem()
        self._written()
        return out

    def clear(self) -> None:
        super().clear()
        self._written()

    def update(self, *args, **kwargs) -> None:
        super().update(*args, **kwargs)
        self._written()

    def setdefault(self, key, default=None):
        out = super().setdefault(key, default)
        self._written()
        return out

    def __ior__(self, other):
        super().__ior__(other)
        self._written()
        return self


class SetManager:
    def __init__(self):
        self._sets: dict[str, SetClass] = {}
        self._rendered_set_name: "str | None" = None

    @property
    def _sets(self) -> "_SetDict":
        return self.__dict__["_set_dict"]

    @_sets.setter
    def _sets(self, value) -> None:
        """Any dict assigned (a test's monkeypatch included) becomes this
        manager's _SetDict, and the native set order follows it."""
        if not (isinstance(value, _SetDict) and value._owner is self):
            value = _SetDict(self, value)
        self.__dict__["_set_dict"] = value
        value._written()

    def AddSet(self, pSet: SetClass, name: str) -> None:
        pSet.SetName(name)
        self._sets[name] = pSet

    def GetSet(self, name: str) -> "SetClass | None":
        return self._sets.get(name)

    def RemoveSet(self, name: str) -> None:
        self._sets.pop(name, None)

    def DeleteSet(self, name: str) -> None:
        """Delete the set and every object in it, as BC does: each is
        released as DeleteObjectFromSet releases it (objects.
        forget_deleted_with_sets; no events), except a ship still in
        transit on a playing warp (E8M2.py:1613 deletes sets mid-mission).
        Before, only the set was dropped, and its ships stayed in the id
        registry with their AI for the session -- a mission swap's among
        them (Stage 4c fixes Task 4)."""
        self.delete_sets((name,), spare_in_transit=True)

    def DeleteAllSets(self) -> None:
        """Every set and its objects (SDK Maelstrom.Terminate, the game's
        end; the dev mission swap, engine.host_loop.reset_sdk_globals, which
        has already stopped every warp): nothing is spared."""
        self.delete_sets(tuple(self._sets), spare_in_transit=False)

    def delete_sets(self, names, spare_in_transit) -> None:
        """Engine-internal (not SWIG surface): delete the named sets in one
        batch -- one id-registry scan for all their objects. A campaign
        mission change passes spare_in_transit=False (mission_change: it
        stops every warp but the player's, in the kept "warp" set). Off
        the main thread it refuses first, before any set is dropped (the
        release, objects.forget_deleted_with_sets, is the main thread's)."""
        if not _h.is_main_thread():
            raise RuntimeError(
                "SetManager.delete_sets: off the main thread (the main thread)")
        gone = []
        for name in names:
            pSet = self._sets.pop(name, None)
            if pSet is not None:
                gone.append(pSet)
        if gone:
            from engine.appc.objects import forget_deleted_with_sets
            forget_deleted_with_sets(gone, spare_in_transit)

    def GetNumSets(self) -> int:
        return len(self._sets)

    def GetAllSets(self) -> list:
        """Every registered set (SWIG surface). SDK MissionLib.SetDisplayNames
        and other campaign-wide passes iterate this."""
        return list(self._sets.values())

    def iter_sets(self):
        """(name, SetClass) pairs for every registered set.

        Engine-internal accessor (not on the SWIG surface) used by the host's
        realize_all_sets to enumerate every SDK-created set after mission load.
        """
        return self._sets.items()

    def GetRenderedSet(self) -> "SetClass | None":
        # BC semantics (SDK-facing): while the bridge is visible the bridge
        # IS the rendered set — MissionLib.EndCutscene compares
        # str(GetSet("bridge")) against str(GetRenderedSet()) to decide
        # whether to restore bridge or tactical view (MissionLib.py:790),
        # and E1M1 relies on the same comparison. Engine-internal code that
        # needs the explicit MakeRenderedSet target (exterior lighting,
        # in-space cutscene camera, warp guards) must use
        # get_explicit_rendered_set() instead.
        #
        # EXCEPT during a cutscene (StartCutscene..EndCutscene): the true
        # on-screen target is whatever MakeRenderedSet last set (the space set
        # for a docking cutscene), even with the bridge-visible flag up. The
        # SDK reads this getter mid-cutscene — Bridge/HelmMenuHandlers.
        # DockStarbase12 captures `sOldSet = GetRenderedSet().GetName()` to
        # restore after the Graff greeting. On a BRIDGE-start dock the bridge
        # shortcut made that capture "bridge", so the delayed
        # ChangeRenderedSet(sOldSet) was a no-op and the undock exterior camera
        # never re-engaged (it looks up get_explicit_rendered_set(), which
        # stayed "bridge"). Suppressing the shortcut during a cutscene mirrors
        # the authority _active_cutscene_camera() already trusts.
        # MissionLib.EndCutscene clears cutscene mode (TopWindow.EndCutscene)
        # BEFORE its own GetRenderedSet() comparison, so that path is unchanged.
        from engine.appc.top_window import bridge_flag, TopWindow_GetTopWindow
        if bridge_flag() and not TopWindow_GetTopWindow().IsCutsceneMode():
            bridge = self._sets.get("bridge")
            if bridge is not None:
                return bridge
        return self.get_explicit_rendered_set()

    def get_explicit_rendered_set(self) -> "SetClass | None":
        """Raw MakeRenderedSet-name lookup, ignoring the bridge-visible
        flag. Engine-internal surface — not part of the SDK App API."""
        if self._rendered_set_name is None:
            return None
        return self._sets.get(self._rendered_set_name)

    def ClearRenderedSet(self) -> None:
        # SDK QuickBattleGame.Initialize calls this before loading the initial
        # episode to drop whatever set was on the viewscreen (e.g. the main
        # menu). Headless: just clear the rendered-set focus; GetRenderedSet
        # then returns None until the next MakeRenderedSet.
        self._rendered_set_name = None

    def MakeRenderedSet(self, name: str) -> None:
        # Switches the camera/render focus to the named set.  Phase 1 has no
        # renderer, but the SDK CameraScriptActions.ChangeRenderedSet calls
        # this during cinematic transitions and the lookup result is fed
        # back through GetRenderedSet — so we record the name for round-trip.
        self._rendered_set_name = name


class _NullSet(SetClass):
    """Searches all registered sets when GetObject is called.

    Mirrors the real engine's SetClass_GetNull() behaviour — the null set
    is a global search handle, not a real set with objects in it.
    """
    def GetObject(self, name: str):
        sm = _get_set_manager()
        if sm is None:
            return None
        for pSet in sm._sets.values():
            obj = pSet._objects.get(name)
            if obj is not None:
                return obj
        return None


def _get_set_manager():
    """Late-binding accessor so sets.py doesn't import App at module load time."""
    try:
        import App
        return App.g_kSetManager
    except ImportError:
        return None


_null_set = _NullSet()


def SetClass_GetNull() -> "_NullSet":
    return _null_set


def SetClass_Create() -> SetClass:
    return SetClass()
