"""
Object class hierarchy for Phase 1 headless engine.

ObjectClass        — named, positioned, oriented, scaled game object
PhysicsObjectClass — adds velocity, mass, direction-space constants
DamageableObject   — placeholder for hull/shield state (Phase 2)
ObjectGroup        — named membership list (friendly/enemy/neutral groups)
"""

import math
import types
import weakref

from engine.appc import c_getters as _c_getters
from engine.appc import collision_state
from engine.appc import native_combat
from engine.appc.events import TGEventHandlerObject
from engine.core.ids import TGObject, implements
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.transform_store import get_store

# A plain import: c_getters (imported above) already requires the host
# extension, so an ImportError fallback here could never run (Stage 4a).
import _dauntless_host as _host_mod

#: The C game stream (native/src/host/game_rng.h; C runtime phase 2 Task 4)
#: with the two draws _random_point_on_model takes.
_GAME_STREAM = types.SimpleNamespace(randrange=_host_mod.rng_randrange,
                                     gauss=_host_mod.rng_gauss)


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


_ISTYPEOF_CACHE: dict = {}


def _is_type_of_stale(obj, cls, cache):
    raise AttributeError(
        "module '_dauntless_host' has no attribute 'is_type_of'")


_is_type_of = getattr(_host_mod, "is_type_of", _is_type_of_stale)


class ObjectClass(TGEventHandlerObject):
    # OWNED by the C++ mirror row (native App layer Stage 7b Task 3, spec
    # 2026-11-18 §4; our design): the row is the only copy; a read is the
    # row's float / bool (an int radius reads a float), a value the row
    # cannot hold (a numeric string) raises TypeError at the assignment,
    # counted (native_combat.setter_refusals). The setters coerce as before.
    _radius = native_combat.OwnedScalar(float)
    _scale = native_combat.OwnedScalar(float)
    _hidden = native_combat.OwnedScalar(bool)
    # OWNED by the row (native App layer Stage 7d Task 5; spec 2026-11-18-
    # native-app-stage7d-set-membership-design.md section 2.5): the Set's
    # handle, -1 for None, -2 for a referent the mirror cannot name (read
    # back from `_containing_set_keep`). The set doors write it.
    _containing_set = native_combat.OwnedRef("Set")
    # The hardpoint leaf (ShipClass sets it; articulation.leaf_for caches
    # it): a write marks the row for the part-slot resolution (native_combat
    # THE PENDING SET). Absent until written.
    _articulation_leaf = native_combat.PartLeafField()

    def __init__(self):
        super().__init__()
        self._name: str = ""
        # Localized display name, distinct from the internal _name. BC keeps
        # these separate: _name is the identity key (set membership / group
        # AddName / mission GetName() checks / target selection) while the
        # display name is the localized label shown in the Hail menu and target
        # list. MUST NOT alias _name — writing the display name onto _name
        # reclassifies the object (breaks friendly/enemy grouping and target
        # selection) and breaks mission logic that matches GetName().
        self._display_name: str = ""
        self._script: str = ""
        self._radius: float = 0.0
        self._scale: float = 1.0
        self._hidden: bool = False
        # Transform lives in the TransformStore, not on the instance. The
        # handle is (index, generation); the generation makes a stale handle
        # fail loudly instead of reading whatever object recycled the index.
        # The slot and the native combat mirror row (engine/appc/
        # native_combat.py) are owned by the object's NATIVE BASE
        # (_dauntless_host.NativeBase, native/src/host/native_base.h; C
        # runtime phase 2 Task 5): the slot is given to it here, and the
        # row's registration (now, or at configure() for an object built
        # before it) sets its handle. When the object dies -- by refcount or
        # by a collection of the cycles these objects sit in (event handlers
        # the event manager refers back to) -- the base's dealloc records
        # both, as one entry, for native_combat's next drain point (a kernel
        # may be computing on them: spec 2026-11-03-kernels-off-the-lock,
        # ruling R2). No Python runs there. At interpreter shutdown deallocs
        # still record, but nothing drains them: the process is ending.
        #
        # A SECOND __init__ on the same object (a mod class whose bases both
        # chain here) keeps the object's slot and row (our design):
        # replacing them would free the live row and leak or strand a slot
        # the row still names. Its position is not reset either.
        d = self.__dict__
        fresh = "_xform" not in d or _host_mod.native_xform_of(self) is None
        if fresh:
            self._xform = get_store().alloc()
            _host_mod.native_own_xform(self, *self._xform)
        try:
            native_combat.register(self, "Object")
        except BaseException:
            # A register that raises (a class hiding a mirrored field; off
            # the main thread) frees the slot, and the row if one was made
            # before the raise, now: the half-built object may stay
            # reachable (the id registry holds it), so its death may never
            # come. native_release records the free and leaves the object
            # with neither. Only for a slot made by THIS call: a second
            # __init__'s raise leaves the first one's row alone.
            if fresh:
                _host_mod.native_release(self)
            raise
        self._containing_set = None
        # Set via SetDeleteMe(1); the host loop removes flagged objects from
        # their set each tick (BC's engine deletes delete-me-flagged objects).
        # Eager init so the host's __dict__-based read always finds a real
        # bool.
        self._delete_me: bool = False
        # Whether the bridge "Hail" menu offers this object as a target. Eager
        # init (a real bool) so IsHailable / the change-guard read
        # a real bool. See SetHailable for the ET_HAILABLE_CHANGE broadcast.
        self._hailable: bool = False
        # Whether the Science station's "Scan Object"/"Scan Target" menus offer
        # this object. Defaults True (unlike _hailable): across the SDK,
        # SetScannable(FALSE) is used ~9 times total, always paired with
        # SetTargetable(FALSE)/SetHailable(FALSE) to narratively hide a specific
        # ship until a reveal beat (Maelstrom/Episode6/E6M4's cloaked Kessok +
        # derelict, Episode6/E6M2's escape pods, Episode3/E3M1's Amagon
        # asteroid, Episode3/E3M2's invisible Kessok) — the SAME ships are then
        # SetScannable(TRUE)'d back on reveal. The vast majority of ships in the
        # SDK never touch SetScannable at all, which only makes sense if the
        # engine default is scannable=True (matching _targetable's default of
        # 1 in properties.py/subsystems.py) — otherwise Science's core "scan
        # any nearby ship" feature would be silently dead for every mission
        # that doesn't opt in. Eager init so IsScannable / the change-guard
        # read a real bool. See SetScannable for the ET_SCANNABLE_CHANGE
        # broadcast.
        self._scannable: bool = True
        # Whether this object may be targeted at all. Default True: across the
        # SDK, SetTargetable(0) is only ever used to narratively hide a specific
        # ship until a reveal beat (E3M1's Amagon, E3M2's Warbird + Kessok,
        # E6M4's Kessok + Keldon, E6M2's probe, E5M2's outpost, E3M5's Gon
        # device, and several asteroid fields), and the same ships are
        # SetTargetable(1)'d back on reveal. The overwhelming majority of ships
        # never touch it, which only makes sense if the engine default is
        # targetable — the same argument that settled _scannable above. Eager
        # init so IsTargetable reads a real bool rather than a _Stub.
        self._targetable: bool = True

    # ── Identity ──────────────────────────────────────────────────────────────

    def IsTypeOf(self, cls) -> int:
        # SDK runtime class check: pObject.IsTypeOf(CT_X). CT_ constants are
        # BC's int type tags; engine.appc.object_types maps one back to the
        # class this isinstance test needs (CT_PLANET->Planet, CT_SUN->Sun).
        # A class is still accepted directly — for engine callers, and
        # permanently for un-pickled pre-flip saves (see
        # object_types.resolve_class). `cls` may be
        # a fall-through _NamedStub for an undefined CT_, or an int tag with
        # no registered class — resolve_class returns None for both and the
        # isinstance(..., type) guard turns that into 0.
        # Sun(Planet): a Sun IsTypeOf CT_PLANET and CT_SUN; a plain Planet
        # IsTypeOf CT_SUN is 0 — this is what filters suns out of the orbit menu.
        return _is_type_of(self, cls, _ISTYPEOF_CACHE)

    def GetName(self) -> str:
        return self._name

    def SetName(self, name: str) -> None:
        """Set the object's name, announcing a genuine RENAME.

        Bridge/ScienceMenuHandlers.py:272 (PropertyChange) is a broadcast
        handler that casts GetSource() to ObjectClass and re-runs
        ExitedSet/ShipIdentified bookkeeping so a renamed ship's target-list
        row picks up the new name.

        Guarded on the OLD name being non-empty, not merely on the name
        differing: this is also the spawn-time setter — backdrops, planets,
        asteroid fields, placements, lights, sets.py and ships.py all call it
        at construction, as do 114 SDK files — so a bare `name != self._name`
        guard would still fire for every object as it is built, running that
        bookkeeping before the object is necessarily in a set.  In BC the
        initial name is set inside Appc at construction rather than through a
        broadcasting script call, so rename-only is the faithful reading as
        well as the quiet one.  See docs/reference/engine/event-emitter-gaps.md #3.
        """
        old = self._name
        self._name = name
        if old and name != old:
            import App
            evt = App.TGEvent_Create()
            evt.SetEventType(App.ET_NAME_CHANGE)
            evt.SetSource(self)
            evt.SetDestination(self)
            App.g_kEventManager.AddEvent(evt)

    def GetScript(self) -> str:
        return self._script

    def SetScript(self, script: str) -> None:
        self._script = script

    # GetRadius is a C method descriptor (its docstring is there):
    # engine/appc/c_getters.py.

    def GetBaseRadius(self) -> float:
        """The unscaled radius that SetRadius() sets. Engine surface, not SDK:
        BC has no such call. Readers that apply GetScale() themselves read
        this, so they never double-scale. On a ProximityCheck, which overrides
        GetRadius/SetRadius with its trigger radius, the inherited
        GetBaseRadius returns the check's unused ``_radius`` (0.0)."""
        return self._radius

    def SetRadius(self, r: float) -> None:
        """Sets the UNSCALED base radius; GetRadius() then returns base x
        GetScale(). BC has no ObjectClass.SetRadius: this is engine surface
        (the host calls it from the model, hardpoints may author it)."""
        self._radius = float(r)

    def GetScale(self) -> float:
        return self._scale

    def SetScale(self, s: float) -> None:
        self._scale = float(s)

    def IsHidden(self) -> bool:
        return self._hidden

    def SetHidden(self, hidden: bool) -> None:
        self._hidden = bool(hidden)

    def GetDisplayName(self) -> str:
        # Falls back to the internal name when no display name has been set —
        # matching Appc, where an object's display name defaults to its name.
        return self._display_name if self._display_name else self._name

    def SetDisplayName(self, name: str) -> None:
        self._display_name = str(name)

    # ── Hailable state ────────────────────────────────────────────────────────
    # BC's C++ ObjectClass::SetHailable fires ET_HAILABLE_CHANGE, which the SDK
    # bridge relies on: Bridge/HelmMenuHandlers.HailableChange adds (bool=1) or
    # removes (bool=0) the object's per-target button under the Helm "Hail"
    # menu. Mission scripts toggle this at runtime (E1M2 FirstHavenHail makes
    # the Haven colony hailable only after the asteroids are cleared), so the
    # broadcast — not just the flag — is what makes the hail button appear.
    def SetHailable(self, value) -> None:
        new_value = bool(value)
        if new_value == self._hailable:
            return
        self._hailable = new_value
        try:
            import App
            evt = App.TGBoolEvent_Create()
            evt.SetEventType(App.ET_HAILABLE_CHANGE)
            evt.SetSource(self)
            evt.SetBool(1 if new_value else 0)
            App.g_kEventManager.AddEvent(evt)
        except Exception as _e:
            import engine.dev_mode as dev_mode
            dev_mode.log_swallowed("SetHailable broadcast", _e)

    def IsHailable(self) -> int:
        return 1 if self._hailable else 0

    # ── Scannable state ───────────────────────────────────────────────────────
    # BC's C++ ObjectClass::SetScannable fires ET_SCANNABLE_CHANGE, which
    # Bridge/ScienceMenuHandlers.PropertyChange consumes (broadcast handler
    # registered in CreateMenus) to refresh the object's Scan Object button.
    # Default True — see the _scannable comment in __init__ for the evidence.
    def SetScannable(self, value) -> None:
        new_value = bool(value)
        if new_value == self._scannable:
            return
        self._scannable = new_value
        # NOT wrapped in try/except. Removing the swallow allows event construction
        # and dispatch infrastructure errors to surface. Handler body exceptions are
        # caught and logged by design (see events.py:501-506, the broadcast path guard),
        # matching original BC's behavior of printing tracebacks while the loop continues.
        # The benefit: event setup errors in never-before-run code now propagate instead
        # of vanishing. Matches ShipClass.SetTarget's AddEvent.
        import App
        evt = App.TGBoolEvent_Create()
        evt.SetEventType(App.ET_SCANNABLE_CHANGE)
        evt.SetSource(self)
        evt.SetBool(1 if new_value else 0)
        App.g_kEventManager.AddEvent(evt)

    def IsScannable(self) -> int:
        return 1 if self._scannable else 0

    # ── Targetable state ──────────────────────────────────────────────────────
    # BC's ObjectClass::IsTargetable / ShipClass::IsTargetable are real published
    # surface (sdk/Build/scripts/App.py:3924, :5480). Unlike hailable/scannable
    # there is NO ET_TARGETABLE_CHANGE in BC: the Hail and Science menus are
    # imperatively maintained button lists that need a rebuild signal, whereas
    # the target list is engine-built and re-reads the flag. Ours is derived for
    # the same reason, so a reveal is picked up by the next query.
    def SetTargetable(self, value) -> None:
        self._targetable = bool(value)

    def IsTargetable(self) -> int:
        return 1 if self._targetable else 0

    def ReplaceTexture(self, new_texture_path: str, old_texture_name: str) -> None:
        """BC ObjectClass::ReplaceTexture — swap a texture on this object's model.

        Used pervasively to render a Federation hull's registry / ship name
        ("Dauntless", "Sovereign", ...): `old_texture_name` ("ID") is matched
        against the NIF's embedded texture basenames and replaced with the TGA at
        `new_texture_path` (game/-relative). Because our renderer bakes the swap
        into the Model at load time (a per-registry cache variant), the request
        is QUEUED here and consumed when the ship's render instance is built — see
        engine.appc.registry_texture and the two ship-build loops in
        engine.host_loop. It therefore takes effect the next time the instance is
        (re)built; every SDK caller (mission Initialize, the MissionLib
        ship-change path, QuickBattle setup) issues it before realization, so the
        named hull shows on first appearance. Was previously a silent __getattr__
        `_Stub` no-op (why every Federation hull rendered as the default
        Enterprise registry)."""
        from engine.appc import registry_texture
        registry_texture.queue_replace(self, new_texture_path, old_texture_name)

    # ── Set membership ────────────────────────────────────────────────────────

    # GetContainingSet is a C method descriptor: engine/appc/c_getters.py.

    # ── Translation ───────────────────────────────────────────────────────────

    def SetTranslateXYZ(self, x: float, y: float, z: float) -> None:
        get_store().set_position(*self._xform, float(x), float(y), float(z))

    def SetTranslate(self, point: TGPoint3) -> None:
        get_store().set_position(*self._xform,
                                 float(point.x), float(point.y), float(point.z))

    def SetWorldLocation(self, pos) -> None:
        """Test/host-side helper to position an object via (x, y, z) tuple
        or TGPoint3. Not part of the SDK API surface — SDK scripts use
        SetTranslate(TGPoint3) or SetTranslateXYZ. Do not call from
        engine code that simulates SDK behavior.
        """
        if hasattr(pos, 'x'):
            get_store().set_position(*self._xform,
                                     float(pos.x), float(pos.y), float(pos.z))
        else:
            get_store().set_position(*self._xform,
                                     float(pos[0]), float(pos[1]), float(pos[2]))

    # GetTranslate and GetWorldLocation are C method descriptors reading the
    # native transform store: engine/appc/c_getters.py (Stage 4b).

    def GetRandomPointOnModel(self) -> TGPoint3:
        """BC ObjectClass::GetRandomPointOnModel — random world-space point on
        this object's model surface. The SDK's death-effect scatter primitive:
        Effects.py seeds each debris explosion / spark burst and the death
        AddDamage at a fresh sample (E1M2 asteroids, E7M1 freighter, E3M2
        probe), so repeated calls must vary. Was previously a silent
        __getattr__ `_Stub` no-op, so death debris emitted from a bogus
        position instead of the hull.

        Prefers the render instance's baked hull surface points (already
        world-transformed, reported in view coordinates and moved back into
        this object's set — the same sample the nebula hull discharges use);
        headless or instance-less objects fall back to a uniform random point
        on the bounding sphere (GetRadius() is already world-scale), and a
        radius-less object degrades to its world location.

        The draw comes from the C game stream (gameplay: a death blast's
        damage point; native/src/host/game_rng.h), or from the presentation
        generator while a presentation scope is open (a death script's
        debris, a blast that only shows): engine/appc/presentation_rng.py."""
        from engine.appc import presentation_rng
        rng = presentation_rng if presentation_rng.in_scope() else _GAME_STREAM
        return self._random_point_on_model(rng)

    def _random_point_on_model(self, rng) -> TGPoint3:
        """GetRandomPointOnModel drawing from `rng` (anything with
        ``randrange`` and ``gauss``: the game stream or presentation_rng)."""
        from engine.appc import render_instances
        iid = render_instances.instance_for(self)
        if iid is not None:
            try:
                from engine import renderer
                pts = renderer.instance_surface_points(iid)
            except Exception:
                pts = []
            if pts:
                # The renderer reports VIEW coordinates; BC gets the point in
                # this object's own set (Plan 2's rule).
                from engine.systems import frames
                x, y, z = pts[rng.randrange(len(pts))]
                return frames.shifted(
                    TGPoint3(float(x), float(y), float(z)),
                    frames.view_offset(frames.containing_set(self)), -1.0)
        center = self.GetWorldLocation()
        radius = self.GetRadius()
        if radius <= 0.0:
            return center
        dx = rng.gauss(0.0, 1.0)
        dy = rng.gauss(0.0, 1.0)
        dz = rng.gauss(0.0, 1.0)
        norm = math.sqrt(dx * dx + dy * dy + dz * dz)
        if norm < 1e-12:
            return center
        k = radius / norm
        return TGPoint3(center.x + dx * k, center.y + dy * k, center.z + dz * k)

    # ── Rotation ──────────────────────────────────────────────────────────────

    def SetMatrixRotation(self, matrix: TGMatrix3) -> None:
        """Set this object's rotation.

        NOTE the matrix is COPIED into the transform store. This differs from
        the pre-store behaviour, which kept the caller's matrix by reference so
        later mutations of it silently re-oriented the object. Pinned by
        tests/unit/test_object_transform_slots.py.
        """
        get_store().set_rotation(*self._xform, matrix.as_tuple())

    def RandomOrientation(self) -> None:
        """SDK ObjectClass_RandomOrientation (Multi1.py places every asteroid
        with it). A uniform random rotation (Shoemake's quaternion method)
        drawn from the C GetRandomNumber (the game stream, game_rng.h), so a
        mission that seeds the wrapper (Multi1: SetRandomSeed(42)) gets the
        same field every run. The draw sequence is ours, not BC's."""
        import math
        n = 1 << 24
        rnd = _host_mod.rng_get_random_number
        u1, u2, u3 = rnd(n) / n, rnd(n) / n, rnd(n) / n
        a, b = math.sqrt(1.0 - u1), math.sqrt(u1)
        x, y = a * math.sin(2 * math.pi * u2), a * math.cos(2 * math.pi * u2)
        z, w = b * math.sin(2 * math.pi * u3), b * math.cos(2 * math.pi * u3)
        m = TGMatrix3()
        m.set_from_tuple((
            1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
            2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
            2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))
        self.SetMatrixRotation(m)

    # GetRotation and GetWorldRotation are C method descriptors reading the
    # native transform store: engine/appc/c_getters.py (Stage 4b).

    def SetAngleAxisRotation(self, angle: float, axis: TGPoint3) -> None:
        m = TGMatrix3()
        m.MakeRotation(angle, axis)
        get_store().set_rotation(*self._xform, m.as_tuple())

    def AlignToVectors(self, forward: TGPoint3, up: TGPoint3) -> None:
        """Build an orthonormal rotation matrix from forward and up vectors.

        Column-vector convention (see CLAUDE.md ↦ "Rotation matrix
        convention"): col 0 = right, col 1 = forward, col 2 = up. A
        body vector v_body maps to world via R · v_body; e.g.
        v_body = model_forward = (0, 1, 0) selects column 1, the
        world-forward axis.

        `right = forward × up` is a RIGHT-HANDED basis (det = +1) in BC's
        Z-up / Y-forward coordinate system, so `GetCol(0)` is the true
        starboard axis. The renderer draws this rotation directly with no
        reflection (`engine/host_loop.py:_world_matrix_from` no longer negates
        X; `pipeline.cc` uses `glFrontFace(GL_CCW)`). This was converted from
        the historical left-handed (`up × forward`, det = -1) convention on
        2026-06-18 — see docs/superpowers/plans/2026-06-18-render-handedness-
        unmirror.md. Do not reorder the cross back without restoring that flip
        and the GL front-face state.
        """
        fwd = TGPoint3(forward.x, forward.y, forward.z)
        fwd.Unitize()
        u = TGPoint3(up.x, up.y, up.z)
        # Orthogonalize up against forward
        dot = fwd.Dot(u)
        u = TGPoint3(u.x - dot * fwd.x, u.y - dot * fwd.y, u.z - dot * fwd.z)
        u.Unitize()
        right = fwd.Cross(u)
        right.Unitize()
        m = TGMatrix3()
        m.SetCol(0, right)
        m.SetCol(1, fwd)
        m.SetCol(2, u)
        get_store().set_rotation(*self._xform, m.as_tuple())

    def Rotate(self, *args) -> None:
        pass

    # ── Placement ─────────────────────────────────────────────────────────────

    def PlaceObjectByName(self, name: str) -> None:
        """Copy position and rotation from a named waypoint — MY SET'S copy.

        Marker names are not unique across sets, and are not remotely close to
        unique: the SDK defines "Player Start" in 104 files, "Sun" in 85,
        "Planet Location" in 57, and each of the 16 bridges defines its own
        "View" / "Player Cam" / "Kiska Head". `placement._waypoint_registry` is
        keyed by the BARE NAME, so every `LoadPlacements` overwrites the
        previous set's entry and a global lookup answers "whichever set loaded
        last", not "mine".

        That shipped as a live bug: warping into E3M2's Vesuvi4 dropped the
        player inside the dust cloud taking immediate hull damage, because the
        marker resolved to another set's. Vesuvi4's real "Player Start" is
        ~336 GU OUTSIDE that nebula (centre (0,1500,0), radius 1500), so
        arriving inside it was proof the wrong marker won. E3M2 alone runs four
        `LoadPlacements` calls before the player warps — including loading the
        Vesuvi4 placements a second time into a DeepSpace temp set — and the
        registry is only cleared on mission swap, never per set.

        The set lookup TYPE-CHECKS: `SetClass._objects` is name-keyed too, so a
        ship could legitimately share a marker's name, and placing an object
        onto a ship would be the same bug wearing different clothes.

        The global registry stays as a FALLBACK rather than being replaced: a
        waypoint whose set did not exist at `Waypoint_Create` time was never
        added to any set, and it is the only way to reach one.
        """
        from engine.appc.placement import _waypoint_registry, Waypoint
        wp = None
        pSet = self.GetContainingSet()
        if pSet is not None:
            candidate = pSet.GetObject(name)
            if isinstance(candidate, Waypoint):
                wp = candidate
        if wp is None:
            wp = _waypoint_registry.get(name)
        if wp is not None:
            self.SetTranslate(wp.GetWorldLocation())
            self.SetMatrixRotation(wp.GetWorldRotation())

    # ── Scene-graph stubs ─────────────────────────────────────────────────────

    def UpdateNodeOnly(self) -> None:
        pass

    def Update(self, *args) -> None:
        pass

    def AttachObject(self, *args) -> None:
        # SDK ConditionInRange.SetupProximitySphere calls
        # pObject1.AttachObject(self.pProx) so the proximity check is
        # parented to the anchor object's transform. Phase 1 has no
        # scene graph, but we do need the anchor reference so the
        # per-tick proximity evaluator can center the radius correctly.
        if args:
            obj = args[0]
            # Late import: ai → planet → ai cycles otherwise.
            from engine.appc.ai import ProximityCheck
            if isinstance(obj, ProximityCheck):
                obj._anchor = self

    def DetachObject(self, *args) -> None:
        pass

    def SetDeleteMe(self, flag=1) -> None:
        # QuickBattle.EndSimulation flags every non-player ship (and torpedoes)
        # with SetDeleteMe(1) to clear the battle; the host loop removes flagged
        # objects from their set each tick.
        self._delete_me = bool(flag)
        # The native DeleteMe roster's flag (Stage 4c; set_index.py).
        from engine.appc import set_index
        set_index.on_delete_me(self)

    def IsDeleteMe(self) -> int:
        return 1 if self._delete_me else 0

    def GetDeleteMe(self) -> int:
        return self.IsDeleteMe()

    def GetNode(self):
        # Deferred renderer: no scene-graph node to hand out. Return a weak
        # handle to self so SDK patterns like pSound.SetNode(pObj.GetNode())
        # can resolve a world position for positional playback.
        return _ObjectNodeRef(self)

    def GetAnimNode(self) -> "_NodeStub":
        return _NodeStub()

    # GetWorldForwardTG and its five siblings (Backward, Up, Down, Right,
    # Left: column 1, 2 or 0 of R, negated for the opposite direction) are C
    # method descriptors reading the native transform store:
    # engine/appc/c_getters.py (Stage 4b). They must exist (not be stubs
    # answering a truthy _Stub): QuickBattle.GenerateShips does
    # pShip.AlignToVectors(player.GetWorldBackwardTG(), player.GetWorldUpTG()),
    # and stub "vectors" build a degenerate rotation.

    def GetContainingSetName(self) -> str:
        if self._containing_set is not None:
            return self._containing_set.GetName()
        return ""


# The table's getters for ObjectClass, from the moment the class exists (Stage 4a).
_c_getters.install(ObjectClass)


class PhysicsObjectClass(ObjectClass):
    DIRECTION_MODEL_SPACE = 0
    DIRECTION_WORLD_SPACE = 1

    # OWNED by the C++ mirror row (native App layer Stage 3c, spec
    # 2026-11-14 section 4.1; our design): kernel M writes it there, a read
    # is a fresh TGPoint3 built from the row, and a write (SetVelocity) is a
    # whole TGPoint3 (anything else raises TypeError at the setter). With no
    # row it is a plain attribute (native_combat.OwnedPoint).
    _velocity = native_combat.OwnedPoint()
    # The motion law's commanded acceleration (GetAccelerationTG): a ship's
    # is owned by its row (ShipClass._acceleration); any other physics
    # object never has one, and reads this class default.
    _acceleration = None
    # GetMass: the native tractor force's input (tractor_force.h). Owned
    # by the row (Stage 7b Task 3), as SetStatic's flag below.
    _mass = native_combat.OwnedScalar(float)
    # The native motion kernel's inputs (native motion phase 2): the
    # scripted spin a drifter flies (rebound by SetAngularVelocity), the
    # frame it was set in (absent until then: the row's default is
    # DIRECTION_WORLD_SPACE, getattr's default in the drift step) and
    # SetStatic's flag. The spin and its frame are OWNED by the row since
    # native App layer Stage 4d Task 4 (our design: the native warp-state
    # step writes them, no write-back): a read of the spin is a fresh
    # TGPoint3 or None, a write a whole TGPoint3 or None (OwnedPoint); the
    # frame is an owned int that keeps its absent state (AngularSpaceField).
    _angular_velocity = native_combat.OwnedPoint(optional=True)
    _angular_space = native_combat.AngularSpaceField()
    _static = native_combat.OwnedScalar(bool)

    def __init__(self):
        super().__init__()
        self._velocity: TGPoint3 = TGPoint3(0.0, 0.0, 0.0)
        self._angular_velocity: TGPoint3 = TGPoint3(0.0, 0.0, 0.0)
        self._mass: float = 0.0
        self._rotational_inertia: float = 0.0
        self._static: bool = False
        self._use_physics: bool = False

    # ── Velocity ──────────────────────────────────────────────────────────────

    def SetVelocity(self, v: TGPoint3) -> None:
        self._velocity = TGPoint3(v.x, v.y, v.z)

    def _publish_velocity(self, v: TGPoint3) -> None:
        """The ENGINE's own velocity publish: writes ``_velocity`` and
        nothing else (kernel M's native write, done from Python). Every
        engine path that moves a ship itself (the helm, warp flights, dashes,
        warp ends and arrivals, rock pieces) publishes through this, never
        through the SDK's ``SetVelocity``: on a ship that is a hard set of
        the motion law's vector too (ShipClass.SetVelocity), and those
        paths keep the law's state on purpose (our design)."""
        self._velocity = TGPoint3(v.x, v.y, v.z)

    # GetVelocity, GetVelocityTG and GetAccelerationTG are C method
    # descriptors (their docstrings are there): engine/appc/c_getters.py.

    def SetAngularVelocity(self, v: TGPoint3, space: int = DIRECTION_WORLD_SPACE) -> None:
        self._angular_velocity = TGPoint3(v.x, v.y, v.z)
        # Recorded so a setpoint-less drifter (kernel M's drift step) spins
        # about the axis in the FRAME it was actually set in -- E8M2 sends
        # the disabled Matan spinning with DIRECTION_MODEL_SPACE.
        self._angular_space = int(space)

    def GetAngularVelocity(self, space: int = DIRECTION_WORLD_SPACE) -> TGPoint3:
        # One read: the owned spin is a native read and a fresh TGPoint3.
        w = self._angular_velocity
        return TGPoint3(w.x, w.y, w.z)

    def GetAngularVelocityTG(self) -> TGPoint3:
        w = self._angular_velocity
        return TGPoint3(w.x, w.y, w.z)

    # ── Mass / inertia ────────────────────────────────────────────────────────

    def GetMass(self) -> float:
        return self._mass

    def SetMass(self, m: float) -> None:
        self._mass = float(m)

    def GetRotationalInertia(self) -> float:
        return self._rotational_inertia

    def SetRotationalInertia(self, i: float) -> None:
        self._rotational_inertia = float(i)

    # ── Force / acceleration (Phase 1 no-ops) ────────────────────────────────

    def ApplyForce(self, *args) -> None:
        pass

    def SetAcceleration(self, *args) -> None:
        pass

    def SetAngularAcceleration(self, *args) -> None:
        pass

    def SetAngularAccelerationLinear(self, *args) -> None:
        pass

    def TurnTowardOrientation(self, *args) -> None:
        pass

    def SetAngularDirectionType(self, *args) -> None:
        pass

    def GetAngularDirectionType(self) -> int:
        return 0

    # ── Physics flags ─────────────────────────────────────────────────────────

    def SetStatic(self, static: bool) -> None:
        self._static = bool(static)

    def IsStatic(self) -> bool:
        return self._static

    def SetUsePhysics(self, use: bool) -> None:
        self._use_physics = bool(use)

    def IsUsingPhysics(self) -> bool:
        return self._use_physics

    # ── Net type ──────────────────────────────────────────────────────────────

    def SetNetType(self, *args) -> None:
        pass

    def GetNetType(self) -> int:
        return 0

    def SetDoNetUpdate(self, *args) -> None:
        pass

    def IsDoingNetUpdate(self) -> bool:
        return False

    # ── AI (Phase 1 stubs) ────────────────────────────────────────────────────

    def SetAI(self, *args) -> None:
        pass

    def ClearAI(self) -> None:
        pass

    def HasBuildingAIs(self) -> bool:
        return False

    def SetupModel(self, *args) -> None:
        pass

    # ── Geometry ──────────────────────────────────────────────────────────────

    def LineCollides(self, p1, p2) -> int:
        """1 if the segment p1->p2 intersects this object as a SOLID ball (the
        closest point on the segment is within GetRadius() of the centre), else 0.
        A segment lying wholly inside the object counts as a collision — it is
        inside the object's volume. Sphere fidelity matches the rest of the
        collision layer; full mesh collision is out of scope.

        Backs AI.Compound.DockWithStarbase.IsInViewOfInsidePoints, which asks "is
        this interior point visible to the ship" (`not LineCollides(interiorPt,
        ship)`). A starbase's bounding sphere is large (~150) and its docking bay
        is concave: a ship that is OUTSIDE the hull but still within the bounding
        sphere — E6M2 starts right beside Starbase 12 — must NOT read as a clear
        line of sight to the interior, or the fly-in is skipped and the ship jumps
        straight to the docked state. Solid-ball semantics deliver that: interior
        points are inside the ball, so the segment to them always collides -> not
        visible -> fly in. (The earlier shell/'crosses-the-surface' model wrongly
        reported both-endpoints-inside as clear, which is exactly that bug.)

        An unknown/degenerate extent (r <= 0.0, e.g. an un-realized object whose
        radius is only seeded by the renderer) fails safe to "collides": a segment
        can never be proven clear of an object whose size is unknown."""
        c = self.GetWorldLocation()
        r = self.GetRadius()
        if r <= 0.0:
            return 1
        ax, ay, az = p1.x - c.x, p1.y - c.y, p1.z - c.z
        bx, by, bz = p2.x - c.x, p2.y - c.y, p2.z - c.z
        r2 = r * r
        # Closest point on the segment to the centre; within r -> the segment
        # enters the ball -> collides.
        dx, dy, dz = bx - ax, by - ay, bz - az
        seg2 = dx * dx + dy * dy + dz * dz
        if seg2 <= 1e-12:
            # Degenerate segment (a point): collides iff the point is in the ball.
            return 1 if (ax * ax + ay * ay + az * az) <= r2 else 0
        t = -(ax * dx + ay * dy + az * dz) / seg2
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        cx, cy, cz = ax + dx * t, ay + dy * t, az + dz * t
        closest2 = cx * cx + cy * cy + cz * cz
        return 1 if closest2 <= r2 else 0


# The table's getters for PhysicsObjectClass (Stage 4b), from the moment the
# class exists.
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
    """Placeholder — hull/shield damage state lives here in Phase 2.

    Owns a ``TGModelPropertySet`` populated by hardpoint scripts via
    ``mod.LoadPropertySet(pShip.GetPropertySet())`` (see SDK
    loadspacehelper.py:87).  ``SetupProperties()`` then walks the set to
    plumb template values onto the live ship + subsystem instances.
    """

    # The death family: owned by the C++ mirror row (native App layer Stage
    # 4b, the Stage 3d `_condition` pattern; our design). While the object
    # has a row and the mirror is on, the row is the only copy, so the C++
    # readers (fire_gates ship_dead, the kernels, the render feed) see a
    # write the same tick. Writers stay attribute writes. Accepted [ours]:
    # `_dead` / `_dying` read back as a bool; a value the row cannot hold (a
    # string life time) raises TypeError at the assignment.
    _dying = native_combat.OwnedScalar(bool)
    _dead = native_combat.OwnedScalar(bool)
    _life_time = native_combat.OwnedScalar(float)

    # The death splash (SetSplashDamage), with the hit's other inputs
    # (native damage Task 4); ship_death reads it at delivery, in Python.
    # Owned by the row (Stage 7b Task 3).
    _splash_damage = native_combat.OwnedScalar(float)
    _splash_damage_radius = native_combat.OwnedScalar(float)

    def __init__(self):
        super().__init__()
        from engine.appc.properties import TGModelPropertySet
        self._property_set = TGModelPropertySet()
        # Per-ship visible-damage scale (SetVisibleDamage*Modifier, from
        # loadspacehelper hardpoint stats). Radius mod is applied to emitted
        # carves now; strength mod is stored-only until Gap 2 plumbs strength.
        self._vis_dmg_radius_mod: float = 1.0
        self._vis_dmg_strength_mod: float = 1.0
        # Death-explosion splash (BC m_splashDamage +0x154 / m_splashDamageRadius
        # +0x158). Set on every ship by loadspacehelper.py:100
        # (MaxCondition*0.1 at radius*2) and by mission scripts; applied as
        # collateral damage to nearby objects when THIS object explodes (see
        # engine.appc.splash_damage, fired from ship_death.begin). Default 0 ->
        # a bare damageable prop does no splash.
        self._splash_damage: float = 0.0
        self._splash_damage_radius: float = 0.0
        # Lifecycle flags. BC declares IsDying/IsDead/SetDead on
        # DamageableObject (sdk/Build/scripts/App.py:5363-5365), not on
        # ShipClass — and the death guards below (`... and not self.IsDying()`)
        # are written against `self` as a DamageableObject. Defining them any
        # lower left those guards reading a truthy _Stub on any non-ship
        # DamageableObject, i.e. permanently False. Fresh objects are alive.
        self._dying = False
        self._dead = False
        # Lifetime countdown (BC m_lifeTime +0x14c). Default is the "not set"
        # sentinel (> Effects.py's 1e6 boundary) so a fresh object is not dying.
        # A finite SetLifeTime(N) marks the object for timed removal in N
        # seconds and makes IsDying() read true; engine.appc.object_lifetime
        # ticks it down and retires it at zero.
        self._life_time = LIFETIME_UNSET

    def GetPropertySet(self):
        return self._property_set

    # ── Lifecycle state (App.py:5363-5365) ───────────────────────────────────
    # IsDying, GetLifeTime and IsDead are C method descriptors (Stage 4b):
    # engine/appc/c_getters.py's _fixed() table.

    def SetLifeTime(self, value) -> None:
        """SDK ``DamageableObject_SetLifeTime`` (App.py). Sets the lifetime
        countdown; a finite value registers the object for timed removal.
        Missions use it for self-destruct timing (E7M1 doomed freighter = 4.0);
        Effects.DeathExplosion reads it back to size the explosion sequence."""
        try:
            v = float(value)
        except (TypeError, ValueError):
            return
        was_dying = self.IsDying()
        self._life_time = v
        if v < DYING_THRESHOLD:
            from engine.appc import object_lifetime
            object_lifetime.register(self)
        self._note_dying_edge(was_dying)

    def SetDying(self, v) -> None:
        was_dying = self.IsDying()
        self._dying = bool(v)
        self._note_dying_edge(was_dying)

    def _note_dying_edge(self, was_dying) -> None:
        """IsDying() flipped: the object went out of action (or back), which
        changes its `targetable` verdict (perception.perceived_by), so the
        player's contact list is re-derived on the next frame
        (engine.appc.contact_refresh). SetDying and SetLifeTime are the only
        crossings: object_lifetime counts down only objects already below
        DYING_THRESHOLD, and native code never writes these fields."""
        if self.IsDying() != was_dying:
            from engine.appc import contact_refresh
            contact_refresh.mark_dirty("dying")

    def SetDead(self, v=True) -> None:
        # Single-arg form (truthy) and zero-arg form (sets dead) both used.
        new_dead = bool(v) if v is not True else True
        was_dead = self._dead
        self._dead = new_dead
        if new_dead and not was_dead:
            from engine.appc import ship_lifecycle
            ship_lifecycle.publish_destroyed(self)

    # ── Death-explosion splash (App.py:5359-5361) ────────────────────────────
    def SetSplashDamage(self, amount, radius) -> None:
        """SDK ``DamageableObject_SetSplashDamage(fAmount, fRadius)``: the
        collateral damage this object deals to everything within `radius` game
        units when it explodes. Set on every ship at load
        (loadspacehelper.py:100) and overridden by missions (E7M1 freighters,
        E3M2 probe). Applied by ``engine.appc.splash_damage`` at death."""
        try:
            self._splash_damage = float(amount)
            self._splash_damage_radius = float(radius)
        except (TypeError, ValueError):
            pass

    def GetSplashDamage(self) -> float:
        return self._splash_damage

    def GetSplashDamageRadius(self) -> float:
        return self._splash_damage_radius

    def HasClonedModel(self) -> int:
        """Whether this object has a cloned model carrying a separate
        warp-stretch radius override.

        Consumed by ``sdk/Build/scripts/Conditions/ConditionInRange.py``
        (warp branch, ~lines 211-212): it only consults
        ``GetClonedModelRadius()`` when this returns truthy, otherwise it
        keeps the value from ``GetRadius()``. Dauntless has no cloned-model
        warp-radius override yet, so this returns 0 and callers fall back to
        ``GetRadius()`` — the correct behaviour for normal play and warp
        alike until cloned-model support lands.
        """
        return 0

    def GetClonedModelRadius(self) -> float:
        """The cloned-model (unstretched) warp radius.

        Faithful placeholder for the same ConditionInRange consumer: since
        ``HasClonedModel()`` returns 0 this is never reached via that gate,
        but it must exist and return a sane radius so any caller that invokes
        it directly does not error. Mirrors ``GetRadius()``.
        """
        return self.GetRadius()

    def SetCollisionsOn(self, bOn) -> None:
        """SDK ``DamageableObject_SetCollisionsOn`` (App.py:5356): toggle this
        object's participation in collision detection. Missions disable it on
        dying/cutscene/warping objects (e.g. the E1M2 exploding asteroid,
        Warp.py warp-out) and re-enable afterwards. Honoured by
        ``engine.appc.collisions.tick_collisions``.
        """
        collision_state.set_collisions_on(self, bOn)

    def CanCollide(self) -> int:
        """SDK ``DamageableObject_CanCollide`` (App.py:5354): whether this
        object currently participates in collisions. Default TRUE."""
        return 1 if collision_state.collisions_on(self) else 0

    def EnableCollisionsWith(self, pOther, bOn) -> None:
        """SDK ``DamageableObject_EnableCollisionsWith`` (App.py:5355): toggle
        collision detection between THIS object and one specific other object,
        independent of the global SetCollisionsOn flag. E1M1 uses it to stop
        the docked player colliding with its drydock
        (``pDryDock.EnableCollisionsWith(pPlayer, 0)``), re-enabling after the
        undock cutscene. Stores the peer's stable ObjID; honoured by
        ``engine.appc.collisions.resolve_collisions`` (symmetric skip).
        """
        collision_state.set_collision_with(self, pOther.GetObjID(), bOn)

    # ── Visible (geometry) damage ───────────────────────────────────────────────
    # BC's DamageTool authored hull wrecks as body-frame damage spheres. These
    # methods route authored + runtime visible damage into Internal hull-damage
    # records via engine.appc.visible_damage (deferred until the ship's render
    # instance is realized). See
    # docs/reference/engine/damagetool-and-hull-damage-gaps.md.

    def AddObjectDamageVolume(self, x, y, z, influRad, strength) -> None:
        """Authored body-frame damage sphere (SDK pre-wreck Damage*.py scripts)."""
        from engine.appc import visible_damage
        visible_damage.queue_body_volume(self, x, y, z, influRad, strength)

    def DisableGlowAlphaMaps(self) -> None:
        """Stock surface (SDK App.py:5353; E4M5 calls it on its Kessok ships):
        this object's self-illumination and running lights go dark until
        global glow maps are switched back on. Spec 2026-10-16 §6.2."""
        from engine.appc import glow_maps
        glow_maps.disable_object(self)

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

    def DamageRefresh(self, *args) -> None:
        """Re-polygonize authored damage. No-op: the plating renders its
        damage records every frame, so they are already live."""
        return None

    def RemoveVisibleDamage(self) -> None:
        """Clear visible damage (Actions/ShipScriptActions.py). Drops PENDING
        volumes only; clearing already-emitted records needs a native
        HullDamageStore clear binding (not yet implemented)."""
        from engine.appc import visible_damage
        visible_damage.clear_for(self)

    def SetVisibleDamageRadiusModifier(self, value) -> None:
        """Per-ship visible-damage radius scale (loadspacehelper hardpoint stats)."""
        try:
            self._vis_dmg_radius_mod = float(value)
        except (TypeError, ValueError):
            pass

    def SetVisibleDamageStrengthModifier(self, value) -> None:
        """Per-ship visible-damage strength scale (loadspacehelper hardpoint
        stats). Stored only: nothing reads it since the voxel carve was
        deleted (layered hull damage phase 4) -- a hole's wear comes from the
        layered damage dials, and only the RADIUS modifier is applied
        (the native visible-damage advance, native/src/host/damage_queues.cc
        radius_mod)."""
        try:
            self._vis_dmg_strength_mod = float(value)
        except (TypeError, ValueError):
            pass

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
    # Per-name event flags -- stored as SET MEMBERS (self._event_flags is a
    # dict[str, set[int]]), never OR'd into a bitmask, so distinctness is all
    # that matters. Values are BC's measured ones (q13 dump,
    # CLASS_CONSTANTS["ObjectGroup"] in engine/appc/constants_generated.py).
    # ObjectGroupWithInfo inherits these; it never defines its own copy.
    GROUP_CHANGED = 1
    ENTERED_SET = 2
    EXITED_SET = 4
    DESTROYED = 8

    # Every live group, so a set add/remove can find the groups watching the
    # object's name. Weak: a mission's condition drops its group when the
    # condition dies, and the registry must not keep it (or its handlers) alive.
    _live: "weakref.WeakSet" = weakref.WeakSet()
    # name -> the groups that may hold it (a superset: every group whose
    # AddName added it and whose RemoveName / RemoveAllNames has not dropped
    # it since). Weak, like _live: a dead group leaves by itself.
    # broadcast_membership reads it to skip the scan of `_live` when no
    # live group can watch the name (phase 6 A3: every expiring torpedo's).
    # `_names` is written ONLY by AddName, RemoveName and RemoveAllNames;
    # a new writer must keep this index too.
    _by_name: "dict[str, weakref.WeakSet]" = {}

    def __init__(self):
        super().__init__()
        self._names: list[str] = []
        # Per-name event flags (SetEventFlag/ClearEventFlag/IsEventFlagSet).
        # SDK uses these to mark group-membership events as already-handled.
        self._event_flags: dict[str, set[int]] = {}
        # Group-level defaults from the single-arg SetEventFlag(flag) form,
        # applied to names added AFTER the call too (ConditionExists.SetTarget
        # does RemoveAllNames(); AddName(sTarget) post-construction).
        self._default_flags: set[int] = set()
        ObjectGroup._live.add(self)
        # Not kept alive by the id registry, for the same reason as _live:
        # a dropped group must go, and the handlers filtered on it with it.
        from engine.core import ids as _ids
        _ids.hold_weakly(self)

    def AddName(self, name: str) -> None:
        added = name not in self._names
        if added:
            self._names.append(name)
            groups = ObjectGroup._by_name.get(name)
            if groups is None:
                groups = ObjectGroup._by_name[name] = weakref.WeakSet()
            groups.add(self)
        self._event_flags.setdefault(name, set()).update(self._default_flags)
        if added:
            self._mark_changed(name)

    def RemoveName(self, name: str) -> None:
        if name in self._names:
            self._names.remove(name)
            _unindex_name(name, self)
        flags = self._event_flags.pop(name, None)
        # Measured on the original: a remove posts even for a name that was
        # not in the group (stbc-oracle music probe, ev_removename_absent).
        self._mark_changed(name, flags)

    def RemoveAllNames(self) -> None:
        for name in self._names:
            _unindex_name(name, self)
        old = self._event_flags
        self._names.clear()
        self._event_flags = {}
        self._mark_changed(None, set().union(*old.values()) if old else None)

    # ── ET_OBJECT_GROUP_CHANGED ──────────────────────────────────────────────
    # Groups changed since the last tick boundary are queued, once each in
    # first-change order, in the native tick queues
    # (native/src/host/tick_queues.cc, Stage 8d); GameLoop.tick's drain
    # posts each through _post_changed.

    def _mark_changed(self, name, flags=None) -> None:
        """Queue this group's ET_OBJECT_GROUP_CHANGED for the tick boundary
        when GROUP_CHANGED is set for the name or group-wide.

        Measured on the original (stbc-oracle music probe, Windows): the event
        reaches a handler after the edit returns, not inside it; two AddName
        calls in one frame post ONE event; adding a name already in the group
        posts nothing; a group without GROUP_CHANGED posts nothing. The SDK's
        range, set and existence conditions arm it and rebuild what they watch
        on it (Conditions/ConditionInRange.py GroupChanged): without it,
        enemies added after DynamicMusic's "enemies within 400" condition was
        built (Quick Battle late groups, stations turned hostile, campaign
        spawns) never brought in the combat music."""
        if flags is None:
            flags = self._event_flags.get(name, ()) if name is not None else ()
        if self.GROUP_CHANGED not in flags and self.GROUP_CHANGED not in self._default_flags:
            return
        _host_mod.tickq_post_group(self)

    @staticmethod
    def _post_changed(group) -> None:
        """Post one changed group's ET_OBJECT_GROUP_CHANGED: the per-group
        body of the native drain (tick_queues.cc), which calls it for each
        group changed since the last drain (GameLoop.tick, after the AI
        window, where BC drained its event queue). Destination = the group,
        as broadcast_membership. A handler's own edits queue for the next
        drain. Each post is isolated: a handler failure must not stop the
        next group's event."""
        import App
        evt = App.TGEvent_Create()
        evt.SetEventType(App.ET_OBJECT_GROUP_CHANGED)
        evt.SetDestination(group)
        try:
            App.g_kEventManager.AddEvent(evt)
        except Exception:
            App.g_kEventManager._log_broadcast_failure(
                "ObjectGroup changed -> %s" % type(group).__name__, evt)

    def IsNameInGroup(self, name: str) -> int:
        return 1 if name in self._names else 0

    def GetNumActiveObjects(self) -> int:
        return len(self._names)

    # ── Name iteration ───────────────────────────────────────────────────────
    def GetNameTuple(self) -> tuple:
        # Returned to SDK callers like MissionLib.SetupWeaponHitHandlers which
        # expect to call ``list(group.GetNameTuple())``.
        return tuple(self._names)

    # ── Active-object lookup against a SetClass ──────────────────────────────
    def GetActiveObjectTupleInSet(self, pSet) -> tuple:
        """Return live ObjectClass instances from pSet whose name is in this group.

        Mirrors sdk/.../App.py:ObjectGroup_GetActiveObjectTupleInSet.  Callers:
        E1M2.py:3364 (proximity check), TacticalInterfaceHandlers.py (target
        list), MissionLib.py:4132 (player containing-set scan).
        """
        if pSet is None:
            return ()
        result = []
        for name in self._names:
            obj = pSet.GetObject(name) if hasattr(pSet, "GetObject") else None
            if obj is not None:
                result.append(obj)
        return tuple(result)

    def GetActiveObjectTuple(self) -> tuple:
        """No-arg variant: walk every live set in g_kSetManager looking for
        any object whose name matches one of our watched names. SDK
        conditions use this when they don't know which set their target
        lives in yet."""
        try:
            import App
        except ImportError:
            return ()
        result = []
        for pSet in App.g_kSetManager._sets.values():
            for name in self._names:
                obj = pSet.GetObject(name) if hasattr(pSet, "GetObject") else None
                if obj is not None and obj not in result:
                    result.append(obj)
        return tuple(result)

    # ── Event flags ──────────────────────────────────────────────────────────
    def SetEventFlag(self, *args) -> None:
        """Two forms:
            SetEventFlag(name, flag)  → per-name flag (legacy callers)
            SetEventFlag(flag)        → group-level: apply to all watched names
        SDK conditions use the single-arg form to mark "I want enter/exit
        events for everything in my group."

        Self-healing membership in `_live`: a group that (re-)arms its event
        flags is re-registered for `broadcast_membership` regardless of
        whether `_live` was cleared out from under it (e.g. by a mission
        swap). `WeakSet.add` is idempotent, so this is free for the common
        case where the group is already registered. This mirrors the SDK's
        own pattern -- `AddFleetCommandHandlers` sets flags when it
        registers handlers, i.e. flag-arming and "wants events" are the same
        act.
        """
        ObjectGroup._live.add(self)
        if len(args) == 1:
            flag = int(args[0])
            self._default_flags.add(flag)
            for name in self._names:
                self._event_flags.setdefault(name, set()).add(flag)
        elif len(args) == 2:
            name, flag = args
            self._event_flags.setdefault(name, set()).add(int(flag))

    def ClearEventFlag(self, name: str, flag: int) -> None:
        flags = self._event_flags.get(name)
        if flags is not None:
            flags.discard(int(flag))

    def IsEventFlagSet(self, name: str, flag: int) -> int:
        return 1 if int(flag) in self._event_flags.get(name, set()) else 0

    # ── Membership event broadcast ──────────────────────────────────────────
    @classmethod
    def broadcast_membership(cls, obj, *, entered: bool) -> None:
        """Post ET_OBJECT_GROUP_OBJECT_{ENTERED,EXITED}_SET to every group
        watching obj's name with the matching flag. Payload per the SDK
        consumers (ConditionAllInSameSet.py:83-110, ConditionExists.py:84-90):
        TGObjPtrEvent, GetObjPtr() = the object, destination = the group.
        Called from SetClass after the object's containing-set is updated,
        because EnteredSet reads GetContainingSet().GetName() off the object.
        The warp-transit set is NOT suppressed here, unlike
        _broadcast_set_transition in sets.py: BC has a real "warp" set
        (FollowThroughWarp.py:119), so a transiting ship's group membership
        genuinely enters and exits it. The EXIT from the real source set is
        a separate broadcast from a separate RemoveObjectFromSet call and
        fires regardless of this set's suppression state -- one does not
        gate the other (see plan Task 11).

        Each dispatch is isolated in try/except: the destination (the group
        itself) is a TGEventHandlerObject, so TGEventManager.AddEvent reaches
        it through the deliberately UNguarded destination-dispatch path
        (dest.ProcessEvent(event)) -- an SDK instance handler registered
        there (e.g. HelmMenuHandlers.FriendlyEnteredSet, wired by
        AddFleetCommandHandlers) can raise. BC's own event dispatch reports a
        Python handler exception and keeps the engine ticking; a set add is
        engine state and must never be unwound by a downstream handler
        failing -- the same ruling as Task 12's DeleteObjectFromSet
        broadcast. A failure in one group's handler must not stop the next
        group in the loop from hearing the event either."""
        # A TGObject with no GetName of its own has no name a group could
        # hold (TGObject's catch-all used to answer a stub no group held:
        # Stage 4d R1).
        if isinstance(obj, TGObject):
            name = obj.GetName() if implements(obj, "GetName") else None
        else:
            name = obj.GetName() if hasattr(obj, "GetName") else None
        if not name:
            return
        flag = cls.ENTERED_SET if entered else cls.EXITED_SET
        # The name index (_by_name): when no live group holding the name has
        # the flag, the scan below would post nothing (and no handler could
        # run to change that), so it is skipped. Otherwise the scan runs
        # exactly as before, over `_live` in its own order: the delivery
        # order, and a handler's mid-broadcast AddName / RemoveName on a
        # later group, are what they were.
        groups = ObjectGroup._by_name.get(name)
        if not groups:
            if groups is not None:      # every group holding it died
                del ObjectGroup._by_name[name]
            return
        live = cls._live
        for group in list(groups):
            if (group in live and name in group._names
                    and flag in group._event_flags.get(name, ())):
                break
        else:
            return
        import App
        et = (App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET if entered
              else App.ET_OBJECT_GROUP_OBJECT_EXITED_SET)
        for group in list(cls._live):
            if name not in group._names:
                continue
            if flag not in group._event_flags.get(name, ()):
                continue
            evt = App.TGObjPtrEvent_Create()
            evt.SetEventType(et)
            evt.SetObjPtr(obj)
            evt.SetSource(obj)
            evt.SetDestination(group)
            try:
                App.g_kEventManager.AddEvent(evt)
            except Exception:
                App.g_kEventManager._log_broadcast_failure(
                    "ObjectGroup membership -> %s" % type(group).__name__, evt)


def _unindex_name(name, group) -> None:
    """`group` no longer holds `name`: drop it from ObjectGroup._by_name
    (and the name's entry once no group is left in it)."""
    groups = ObjectGroup._by_name.get(name)
    if groups is not None:
        groups.discard(group)
        if not groups:
            del ObjectGroup._by_name[name]


class ObjectGroupWithInfo(ObjectGroup):
    """ObjectGroup with per-name metadata.

    FixApp.py wires `__getitem__/__setitem__/__delitem__` onto this class
    so SDK callers can use dict-syntax (``group[name] = info``) — but the
    underlying named methods (``GetInfo`` / ``AddNameAndInfo`` / ``RemoveName``)
    are what FixApp aliases.
    """
    def __init__(self):
        super().__init__()
        self._info: dict[str, object] = {}

    def AddNameAndInfo(self, name: str, info) -> None:
        # Info first: a GROUP_CHANGED handler may read it.
        self._info[name] = info
        self.AddName(name)

    def GetInfo(self, name: str):
        return self._info.get(name)

    def RemoveName(self, name: str) -> None:
        super().RemoveName(name)
        self._info.pop(name, None)

    def __getitem__(self, name: str) -> dict:
        """Per-name info dict, or empty dict for unknown names.

        SDK SelectTarget rating reads pGroupWithInfo[sTarget]["Priority"]
        then chains `.has_key("Priority")` — the empty-dict fallback
        keeps that pattern safe for targets without recorded info.
        """
        return self._info.get(name, {})

    def __setitem__(self, name: str, info) -> None:
        self.AddNameAndInfo(name, info)

    def __delitem__(self, name: str) -> None:
        self.RemoveName(name)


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
    entry naming it is skipped at delivery). The one marker (native App
    layer Stage 9+10 Task A1, spec 2026-11-19 §4.2 A1; our design):
    `__dict__["_deleted"] = True`, kept for warp's Python read and for the
    effect drain's gone rule (native/src/host/effect_drain.h: the row flag,
    else this key, for a row-less object or a row made after the mark), and
    the Object row's `obj_deleted` when `obj` has one. A row-less object (a
    torpedo) keeps only the `__dict__` key, which native code reads through
    the C-API; an object with no `__dict__` is left alone."""
    d = getattr(obj, "__dict__", None)
    if d is None:
        return
    d["_deleted"] = True
    from engine.appc import native_combat
    h = native_combat.slot(obj)
    if h is not None:
        native_combat._h.combat_set_i(h, native_combat._fid("obj_deleted"), 1)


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
            if getattr(obj, "_containing_set", pSet) is not pSet:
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
