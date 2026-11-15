"""Torpedo runtime projectile + in-flight registry.

The Torpedo class is a data carrier; the SDK projectile scripts
(sdk/Build/scripts/Tactical/Projectiles/*.py) populate it via
CreateTorpedoModel + SetDamage/SetDamageRadiusFactor/SetGuidance-
Lifetime/SetMaxAngularAccel.  Engine never embeds projectile data —
it always reads from the bound script per shot.

Disruptor bolts (CreateDisruptorModel) are a different render family from
torpedoes: BC builds them as a procedural two-color tapered-tube mesh, not a
textured quad (audited weapon-firing-mechanics.md §5.5).  Torpedo stores the
authentic shell/core colors + length/width in dedicated fields; the torpedo
quad fields are left at their __init__ defaults for a disruptor bolt.

Module-level _active registry holds in-flight torpedoes; update_all steps
them through the native torpedo kernel K3 (native_combat.run_k3), which
guides, advances and hit-tests them and applies their hits itself. Its
frozen Python oracle, the former update_all body with its helpers, is
tests/helpers/oracle_k3.py (native App layer Stage 3b).
"""
import weakref

from engine.appc import proximity_cache
from engine.appc import torpedo_scan as _torpedo_scan
from engine.appc import native_combat as _nc
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass, _point_copy


class _TorpVelocity(_nc.OwnedTorpPoint):
    """`Torpedo._velocity`: owned by the K3 table row (always a TGPoint3),
    and kept in step with the incoming-torpedo scan row (torpedo_scan.py)
    while this torpedo is in the scan table. A PYTHON write (the launch, a
    fixture, the frozen oracle) updates the scan row here, at the moment
    the K3 row takes it (`_written`: off the main thread both wait for the
    drain); a velocity K3 steers is written into the scan row by the kernel
    itself, at DONE (Stage 3c §3.3; our design)."""

    __slots__ = ()

    def _written(self, obj, v) -> None:
        if obj._scan_live == _scan_gen and not _scan_dirty:
            _scan_table().set_velocity(obj.GetObjID(), v.x, v.y, v.z)


class Torpedo(ObjectClass):
    """Runtime projectile.  Torpedo-style visual fields populated by
    CreateTorpedoModel (textured core+glow+flares quads); disruptor-style
    bolts populated by CreateDisruptorModel (authentic procedural
    tapered-tube fields — a disruptor never touches the quad fields).
    Behaviour fields set by SetDamage/SetGuidanceLifetime/SetMaxAngularAccel.

    Extends ObjectClass, NOT TGObject, since 2026-09-01 (emitter gaps #6/#7).
    A torpedo is a real set member: BC's ConditionIncomingTorps.EnteredSet
    opens with `App.ObjectClass_Cast(pEvent.GetDestination())` and bails on
    None, and `SetClass.AddObjectToSet` needs SetName/_containing_set.

    Position/rotation live in the TransformStore via the inherited
    ObjectClass accessors (GetTranslate/SetTranslateXYZ/GetWorldLocation) --
    NOT in a private `_position` field. That used to be true only by
    accident: before the store migration
    (docs/superpowers/plans/2026-09-05-native-transform-ownership.md) both
    ObjectClass and Torpedo happened to read/write the same `self._position`
    slot, so a Torpedo-local GetWorldLocation override was a harmless no-op.
    Once ObjectClass.GetTranslate moved to the store, keeping that override
    would have silently forked torpedoes onto a second, un-migrated storage
    path -- exactly the "two storage paths, a branch in every accessor" the
    migration's scope decision rejected. The per-tick motion integrator
    (update_all) now reads/writes the store directly (one GetTranslate +
    one SetTranslateXYZ per active torpedo per tick, not per access) rather
    than mutating a private field.

    `__slots__` below is now advisory rather than load-bearing: no class in
    the ObjectClass chain declares slots, so every torpedo carries a __dict__
    regardless. The fields the native K3 kernel reads (`_ttl`,
    `_guidance_*`, `_max_angular_accel`, `_target_ship`, `_target_offset`,
    `_damage`, `_damage_radius_factor`) are NOT slots:
    they are `native_combat.TorpedoField` descriptors (a slot and a
    descriptor cannot share a name), so their values live in the instance
    __dict__ and every write reaches the torpedo's table row. The fields
    the kernel WRITES (`_age`, `_velocity`, `_last_seen_target_pos`,
    `_last_target_vel`, `_mount_key`) are owned by the row while the
    torpedo has one (`native_combat.OwnedTorpFloat` / `OwnedTorpPoint` /
    `OwnedMountKey`, native App layer Stage 3c): a read is built from the
    row, and only a row-less torpedo keeps them in its __dict__. The rest
    keep
    their slots, which still bind to real descriptors and document the
    projectile's own state. If torpedo count ever becomes a memory problem,
    this is where it starts. `_position` is deliberately NOT in either list
    -- it lives in the store, not on the instance.
    """
    __slots__ = (
        "_src", "_cset", "_scan_live", "_rad",
        "_id",
        "_core_texture", "_core_color", "_core_size_a", "_core_size_b",
        "_glow_texture", "_glow_color", "_glow_size_a", "_glow_size_b", "_glow_size_c",
        "_flares_texture", "_flares_color", "_num_flares",
        "_flares_size_a", "_flares_size_b",
        "_is_disruptor", "_shell_color", "_bolt_core_color",
        "_bolt_length", "_bolt_width",
    )

    # What the native K3 kernel reads (engine/appc/native_combat.py, the
    # torpedo table): each write is pushed into the torpedo's table row while
    # it has one. Not slots: a descriptor and a slot cannot share a name.
    # `_source_ship` and `_containing_set` push from their properties below.
    # Owned by the row (Stage 3c): `_age`, `_velocity`, the guide points and
    # `_mount_key`.
    _age = _nc.OwnedTorpFloat()
    _velocity = _TorpVelocity(optional=False)
    _ttl = _nc.TorpedoField()
    _guidance_lifetime = _nc.TorpedoField()
    _guidance_initial = _nc.TorpedoField()
    _max_angular_accel = _nc.TorpedoField()
    _target_ship = _nc.TorpedoField()
    _target_offset = _nc.TorpedoField()
    _last_seen_target_pos = _nc.OwnedTorpPoint(optional=True)
    _last_target_vel = _nc.OwnedTorpPoint(optional=True)
    _mount_key = _nc.OwnedMountKey()
    # The hit K3 applies itself (native damage Task 4).
    _damage = _nc.TorpedoField()
    _damage_radius_factor = _nc.TorpedoField()

    def __init__(self):
        # Before super(): ObjectClass.__init__ assigns _containing_set, whose
        # setter below reads these.
        self._scan_live = 0
        self._cset = None
        self._src = None
        super().__init__()
        # Position/rotation come from ObjectClass.__init__ -> the
        # TransformStore (default (0, 0, 0) / identity); no local field.
        self._velocity = TGPoint3(0.0, 0.0, 0.0)
        self._age = 0.0
        self._ttl = 60.0
        self._damage = 0.0
        self._damage_radius_factor = 0.0
        self._target_ship = None
        # Target-local aim offset stamped at fire time (BC torp+0x11C..+0x124).
        # In-flight guidance STEERS at it (`_steer_point`, via
        # subsystems.target_offset_world), hull centre when None. That departs
        # from the audited §5.5 reading "Guide leads the CENTRE" on purpose:
        # 9ce63166, after a live report that torpedoes no longer homed on the
        # locked subsystem.
        self._target_offset = None
        # (target, offset x, y, z, attributed mount subsystem): _steer_point's
        # once-per-shot answer to "whose mount is the offset?".
        self._mount_key = None
        self._guidance_lifetime = 4.0
        self._guidance_initial = 4.0
        self._max_angular_accel = 0.125
        self._last_seen_target_pos = None
        self._last_target_vel = None
        self._source_ship = None
        self._id = 0
        self._core_texture   = ""
        self._core_color     = None
        self._core_size_a    = 0.0
        self._core_size_b    = 0.0
        self._glow_texture   = ""
        self._glow_color     = None
        self._glow_size_a    = 0.0
        self._glow_size_b    = 0.0
        self._glow_size_c    = 0.0
        self._flares_texture = ""
        self._flares_color   = None
        self._num_flares     = 0
        self._flares_size_a  = 0.0
        self._flares_size_b  = 0.0
        self._is_disruptor   = False
        self._shell_color    = None
        self._bolt_core_color = None
        self._bolt_length    = 0.0
        self._bolt_width     = 0.0
        # The visual record those defaults make (white, sizeless and
        # untextured: what the native torpedo feed draws for a torpedo no
        # Create*Model ran on): every torpedo has one, pushed into its table
        # row at row-add, so the native render feed always has a record to
        # draw. Create*Model replaces it.
        self.__dict__["_vis_native"] = _nc.DEFAULT_TORPEDO_VISUAL

    def CreateTorpedoModel(self,
            core_tex, core_color, core_a, core_b,
            glow_tex, glow_color, glow_a, glow_b, glow_c,
            flares_tex, flares_color, num_flares, flares_a, flares_b) -> None:
        self._core_texture   = str(core_tex)
        self._core_color     = core_color
        self._core_size_a    = float(core_a)
        self._core_size_b    = float(core_b)
        self._glow_texture   = str(glow_tex)
        self._glow_color     = glow_color
        self._glow_size_a    = float(glow_a)
        self._glow_size_b    = float(glow_b)
        self._glow_size_c    = float(glow_c)
        self._flares_texture = str(flares_tex)
        self._flares_color   = flares_color
        self._num_flares     = int(num_flares)
        self._flares_size_a  = float(flares_a)
        self._flares_size_b  = float(flares_b)
        self._is_disruptor   = False   # idempotent-safe if a script calls both
        _nc.torpedo_visual_changed(self)

    def CreateDisruptorModel(self, outer_shell_color, outer_core_color,
                             length, width) -> None:
        """Populate the bolt's render fields for a disruptor/pulse-weapon shot.

        BC builds a procedural two-color tapered-tube bolt, NOT a textured
        quad (audited weapon-firing-mechanics.md §5.5): a 12-segment
        longitudinal ring swept around the travel axis, cross-section taper
        profile {0.9927, 0.9727, 0.9273, 0.7273} x width, vertex-colored by
        the outer shell + core colors, re-oriented to velocity each frame by
        the renderer.  No texture, no light, no controller.  We store the
        authentic construction args directly; the torpedo quad fields
        (core/glow textures, sizes, flares) stay at their __init__ defaults
        — a disruptor bolt never touches them.
        """
        self._is_disruptor    = True
        self._shell_color     = outer_shell_color
        self._bolt_core_color = outer_core_color
        self._bolt_length     = float(length)
        self._bolt_width      = float(width)
        _nc.torpedo_visual_changed(self)

    def SetDamage(self, v) -> None:               self._damage = float(v)

    def GetDamage(self) -> float:
        """Payload damage. Read by `AI/Preprocessors.py:709` to total the
        damage already inbound on a target before deciding to add to it.

        Only reachable since torpedoes became set members (gaps #6/#7): that
        loop starts from `GetClassObjectList(App.CT_TORPEDO)`, which was
        permanently empty. Without this accessor the SDK would read a truthy
        `_Stub` and `fIncomingDamage + _Stub` would raise inside a preprocessor.
        """
        return self._damage

    def GetTargetID(self) -> int:
        """Object id of the ship this torpedo is homing on, or `NULL_ID`.

        `AI/Preprocessors.py:707` compares this against its candidate target's
        id to decide which in-flight torpedoes already threaten it. A
        dumbfire torpedo has no target and answers NULL_ID (0), which matches
        no real object — so it correctly contributes nothing to the estimate.

        Without this, the comparison read a truthy `_Stub`, `_Stub == id` was
        always False, and the estimate silently stayed 0.0 — the failure being
        invisible rather than loud is exactly why it survived.
        """
        target = self._target_ship
        if target is None:
            import App
            return App.NULL_ID
        return target.GetObjID()
    def SetTargetOffset(self, v) -> None:
        """SWIG `Torpedo.SetTargetOffset` (App.py:5931); MissionLib.py:3245
        passes the aimed subsystem's local position."""
        self._target_offset = (TGPoint3(v.x, v.y, v.z)
                               if isinstance(v, TGPoint3) else None)
    def GetTargetOffset(self):
        return self._target_offset

    def _set_launch_offset(self, offset) -> None:
        """SetTargetOffset at launch: `offset` a TGPoint3 copy (the
        launcher's, read at fire time) or None
        (weapon_subsystems._launch_projectile)."""
        self._target_offset = offset

    def SetDamageRadiusFactor(self, v) -> None:   self._damage_radius_factor = float(v)
    def GetDamageRadiusFactor(self) -> float:     return self._damage_radius_factor
    def SetGuidanceLifetime(self, v) -> None:
        self._guidance_lifetime = float(v)
        self._guidance_initial = float(v)
    def SetLifetime(self, v) -> None:             self._ttl = float(v)
    def SetMaxAngularAccel(self, v) -> None:      self._max_angular_accel = float(v)
    def SetNetType(self, v) -> None:              pass  # multiplayer; ignored in PR 2b

    # GetTranslate/GetWorldLocation/SetTranslateXYZ are inherited from
    # ObjectClass unmodified -- both now resolve through the TransformStore
    # slot allocated by ObjectClass.__init__. No override: see the class
    # docstring above for why a Torpedo-local shadow field was removed.

    # ── Write-through state for the incoming-torpedo table ─────────────────
    # Velocity, source and set are what a row of engine/appc/torpedo_scan.py
    # copies (position it reads live from the store), so each setter updates
    # the scan row while this torpedo is in the scan table. Every write --
    # the launch, a guide step, SetClass membership, a fixture -- is an
    # attribute assignment, so none can leave the row stale. The velocity
    # (_TorpVelocity, before the class) is owned by the K3 table row and
    # reads a fresh TGPoint3, so an in-place edit of one changes nothing.

    @property
    def _source_ship(self):
        return self._src

    @_source_ship.setter
    def _source_ship(self, src):
        self._src = src
        if self._scan_live == _scan_gen and not _scan_dirty:
            _scan_table().set_source(self.GetObjID(), *_source_key(src))
        if _nc._enabled:
            _nc.push_torpedo_field(self, "_source_ship", src)

    @property
    def _radius(self):
        return self._rad

    @_radius.setter
    def _radius(self, r):
        # Tracked so the proximity walk knows when it may skip torpedoes:
        # one with a radius occupies space (planet._is_proximity_participant).
        self._rad = r
        if r > 0.0:
            if self not in _sized:
                _sized.add(self)
                proximity_cache.bump()
        elif self in _sized:
            _sized.discard(self)
            proximity_cache.bump()

    @property
    def _containing_set(self):
        return self._cset

    @_containing_set.setter
    def _containing_set(self, pSet):
        old = self._cset
        self._cset = pSet
        if old is not pSet and self._scan_live == _scan_gen:
            # The table first, as _scan_add: a replaced store marks it dirty
            # (and empties _groups) here, before any group is joined.
            scan = _scan_table()
            if not _scan_dirty:
                _group_leave(old)
                scan.set_group(self.GetObjID(), _group_join(pSet))
        if _nc._enabled:
            _nc.push_torpedo_field(self, "_containing_set", pSet)

    def GetVelocityTG(self) -> TGPoint3:
        """Current in-flight velocity as a FRESH copy. Mirrors
        ObjectClass.GetVelocityTG() (objects.py:453). The copy is
        load-bearing: SDK EvadeTorps.UpdateTorpInfo:114-115 does
        ``vVelocity = pTorp.GetVelocityTG(); vVelocity.Subtract(pShip...)`` --
        handing back the live vector would let that in-place Subtract corrupt
        the torpedo's real velocity. (With a row the getter already builds a
        fresh point; a row-less torpedo's is its __dict__ value, so copied.)"""
        return _point_copy(self._velocity)

    def GetNode(self):
        """Weak node handle mirroring ObjectClass.GetNode(), so
        TGSound.AttachToNode(torp.GetNode()) can ride the torpedo the same
        way it rides a ship. BC does exactly this for torpedo launch sounds
        (sdk/Build/scripts/MissionLib.py:3284-3296:
        `pSound.AttachToNode(pTorp.GetNode())`). Weak so a queued launch
        sound never keeps an expired torpedo alive."""
        from engine.appc.objects import _ObjectNodeRef
        return _ObjectNodeRef(self)


# ── Registry ────────────────────────────────────────────────────────────────

class _ActiveList(list):
    """The in-flight list, keeping the incoming-torpedo table in step.

    register()/expire() are the engine's only writers, but fixtures append,
    clear and slice it by hand, so every mutator is covered: an append or a
    removal updates one row; anything that reorders the list or replaces a
    slice marks the table dirty, and the next query rebuilds it in list
    order. incoming_ids also rebuilds whenever the row count and the list
    length disagree, and on every query if `_active` was replaced by a
    plain list (monkeypatch)."""

    __slots__ = ()

    def append(self, t):
        super().append(t)
        if isinstance(t, Torpedo):
            _scan_add(t)
            _nc.torpedo_row_add(t)

    def extend(self, items):
        for t in items:
            self.append(t)

    def __iadd__(self, items):
        self.extend(items)
        return self

    def remove(self, t):
        super().remove(t)
        _scan_drop(t)
        _nc.torpedo_row_drop(t)

    def pop(self, i=-1):
        t = super().pop(i)
        _scan_drop(t)
        _nc.torpedo_row_drop(t)
        return t

    def clear(self):
        super().clear()
        _list_reshaped()

    def insert(self, i, t):
        super().insert(i, t)
        _list_reshaped()

    def __setitem__(self, i, v):
        super().__setitem__(i, v)
        _list_reshaped()

    def __delitem__(self, i):
        super().__delitem__(i)
        _list_reshaped()

    def sort(self, *a, **k):
        super().sort(*a, **k)
        _list_reshaped()

    def reverse(self):
        super().reverse()
        _list_reshaped()


def _list_reshaped() -> None:
    """`_active` was reordered or a slice replaced: both tables rebuild from
    it (the incoming-torpedo scan and native_combat's K3 torpedo table)."""
    _scan_mark_dirty()
    _nc.torpedo_table_mark_dirty()


_active: list[Torpedo] = _ActiveList()
_next_id: int = 1

# Torpedoes with a radius > 0, anywhere (weak: a dead one drops out).
_sized = weakref.WeakSet()


def sized_torpedo_in(pSet) -> bool:
    """True while a torpedo in `pSet` occupies space -- the proximity walk
    must then step through that set's members in full
    (planet.ProximityManager._candidates). Nothing in the engine gives a
    torpedo a radius, so `_sized` is normally empty and this is free."""
    for t in _sized:
        if t._cset is pSet:
            return True
    return False


# ── Incoming-torpedo table sync (engine/appc/torpedo_scan.py) ───────────────
# A torpedo is in the table iff its `_scan_live` equals `_scan_gen`; a rebuild
# bumps the generation, so every torpedo added before it goes stale at once
# without being touched. While `_scan_dirty`, writers skip the table (the
# rebuild will see their change) and only incoming_ids rebuilds.
#
# `_groups` is the set behind each live row's group id (id(set), 0 = no set)
# and how many rows hold it: incoming_ids turns it into one offset per set.
# It holds its sets strongly, so it is emptied the moment the table goes
# dirty (_scan_mark_dirty), not at the next rebuild.

_scan_gen: int = 1
_scan_dirty: bool = True
_groups: dict = {}


def _scan_table():
    return _torpedo_scan.get_scan()


def _scan_reset() -> None:
    """The table was replaced (torpedo_scan.get_scan, on a store change)."""
    _scan_mark_dirty()


def _scan_mark_dirty() -> None:
    """The table waits for its rebuild, which redoes every group: `_groups`
    goes now. Kept, it held each set strongly until the next incoming-
    torpedo query -- after a mission swap, the old mission's sets, ships and
    AI trees for as long as the new one's AI asked nothing (our design;
    Stage 4c fixes task 3). Nothing reads it while dirty: incoming_ids
    rebuilds first and every writer checks `_scan_dirty`."""
    global _scan_dirty
    _scan_dirty = True
    _groups.clear()


def _source_key(src):
    """(has_source, source id) for a row. A source with no GetObjID (the bare
    fakes some fixtures fire from) can never match an armed filter."""
    from engine.core.ids import implements
    if src is None or not implements(src, "GetObjID"):
        return False, 0
    return True, src.GetObjID()


def _group_join(pSet) -> int:
    if pSet is None:
        return 0
    gid = id(pSet)
    entry = _groups.get(gid)
    if entry is None:
        _groups[gid] = [pSet, 1]
    else:
        entry[1] += 1
    return gid


def _group_leave(pSet) -> None:
    if pSet is None:
        return
    entry = _groups.get(id(pSet))
    if entry is not None:
        entry[1] -= 1
        if entry[1] <= 0:
            del _groups[id(pSet)]


def _scan_put(scan, t) -> None:
    v = t._velocity
    scan.add(t.GetObjID(), t._xform[0], t._xform[1], v.x, v.y, v.z,
             *_source_key(t._src), _group_join(t._cset))
    t._scan_live = _scan_gen


def _scan_add(t) -> None:
    scan = _scan_table()
    if _scan_dirty:
        return                      # the rebuild will include it
    if t._scan_live == _scan_gen:   # already in (appended twice)
        _scan_mark_dirty()
        return
    _scan_put(scan, t)


def _scan_drop(t) -> None:
    if not isinstance(t, Torpedo) or t._scan_live != _scan_gen or _scan_dirty:
        return
    _scan_table().remove(t.GetObjID())
    _group_leave(t._cset)
    t._scan_live = 0


def _scan_rebuild(scan) -> None:
    global _scan_gen, _scan_dirty
    _scan_gen += 1
    _scan_dirty = False
    scan.clear()
    _groups.clear()
    for t in _active:
        if isinstance(t, Torpedo) and t._scan_live != _scan_gen:
            _scan_put(scan, t)


# register's `kset` default: the source ship's set, read now.
LIVE_SET = object()


def source_set(source):
    """The set _join_source_set joins a torpedo from `source` to, now: its
    containing set, or None (no source, a source in no set or without
    GetContainingSet)."""
    from engine.core.ids import implements
    if source is None or not implements(source, "GetContainingSet"):
        return None
    return source.GetContainingSet()


def register(torpedo: Torpedo, kset=LIVE_SET) -> None:
    """Number `torpedo`, put it in flight and join it to a set. `kset`: the
    set to join (None: none), read at fire time for a launch K1 deferred to
    the tick boundary (weapon_subsystems.spawn_launch); LIVE_SET (default)
    reads the source ship's containing set now (_join_source_set)."""
    global _next_id
    torpedo._id = _next_id
    _next_id += 1
    _active.append(torpedo)
    _join_source_set(torpedo, kset)


def _join_source_set(torpedo: Torpedo, kset=LIVE_SET) -> None:
    """Add *torpedo* to its firing ship's set and post ET_TORPEDO_ENTERED_SET.

    Emitter gaps #6/#7. Torpedoes used to live only in `_active`, so
    `pSet.GetClassObjectList(App.CT_TORPEDO)` was permanently `[]` — which
    silently zeroed `AI/Preprocessors.py:705`'s incoming-damage estimate and
    left `ConditionIncomingTorps` (both its event path and its PeriodicCheck)
    with nothing to see.

    The name is assigned HERE and nowhere else. `SetClass._objects` is keyed
    by name, so a shared name would make one torpedo silently replace another;
    and `ObjectClass.SetName` posts ET_NAME_CHANGE on any rename with a
    non-empty old name, so naming twice would broadcast once per torpedo per
    spawn. `_id` is already unique and monotonic, so it is the key.

    No source ship, or a source ship in no set (headless fixtures, and a ship
    mid-warp in the transit set): the torpedo still flies — `_active` is what
    drives motion — it simply joins no set and posts nothing. Posting an
    "entered set" for a set it is not in would make ConditionIncomingTorps
    track a torpedo its PeriodicCheck can never find.
    """
    if kset is LIVE_SET:
        # `implements`, not hasattr (source_set): on a TGObject __getattr__
        # hands back a truthy _Stub for any unknown name, so hasattr would
        # be vacuously True and we would call a stub and get a _Stub "set"
        # back. This also covers the legitimate case of a source that is not
        # an ObjectClass at all — the projectile-motion fixtures fire from
        # bare fakes, and BC-side a torpedo can outlive its shooter. Same
        # degradation as "source is in no set".
        kset = source_set(torpedo._source_ship)
    if kset is None:
        return
    kset.AddObjectToSet(torpedo, "Torpedo %d" % torpedo._id)
    _post_set_transition(torpedo, entered=True)


def _post_set_transition(torpedo: Torpedo, *, entered: bool) -> None:
    """Post the torpedo's own set-transition event.

    Deliberately separate from `sets._broadcast_set_transition`, which keeps
    its `ShipClass` filter: BC has distinct constants for torpedoes, and
    `Conditions/ConditionIncomingTorps.py:180-183` registers for BOTH the
    torpedo pair and the ship pair against the same two methods. Folding
    torpedoes into the ship events would make it count every torpedo twice.

    Destination is the torpedo — `EnteredSet`/`ExitedSet` both read
    `pEvent.GetDestination()` and cast it.
    """
    import App
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_TORPEDO_ENTERED_SET if entered
                     else App.ET_TORPEDO_EXITED_SET)
    evt.SetSource(torpedo)
    evt.SetDestination(torpedo)
    App.g_kEventManager.AddEvent(evt)


def expire(torpedo: Torpedo) -> None:
    try:
        _active.remove(torpedo)
    except ValueError:
        # Already gone. Return WITHOUT touching the set or posting: `expire`
        # is called defensively from several paths (collision, TTL, mission
        # teardown) and a second call must not double-post the exit event.
        return
    kset = torpedo.GetContainingSet()
    if kset is not None:
        kset.RemoveObjectFromSet(torpedo.GetName())
        _post_set_transition(torpedo, entered=False)
    # Gone from the world: its id stops resolving, as in BC, and the strong
    # id registry no longer keeps it (and its native row) alive for good.
    # (Not objects.forget_deleted: a torpedo is in no proximity check or
    # target list, and this runs on every hit.)
    from engine.appc.objects import release_ids
    release_ids(torpedo)


def forget(torpedo) -> None:
    """`torpedo` was deleted from its set by someone else (Quick Battle's End
    flags every torpedo SetDeleteMe; the sweep removes and deletes it): stop
    flying it. Left in `_active`, it stayed in flight, out of any set, for
    the session, holding its target ship."""
    try:
        _active.remove(torpedo)
    except ValueError:
        pass


def forget_in_set(pSet) -> None:
    """`pSet` was deleted with everything in it (a campaign mission change
    DeleteSets every set it does not carry over): its torpedoes stop flying
    and their ids stop resolving, as a deleted object's do. Left in
    `_active`, each flew on into the next mission for up to its TTL (60 s
    default), holding its source and target ships, and its expire() would
    post ET_TORPEDO_EXITED_SET there (read from the code, not seen live). No
    event is posted here: the set and its objects are gone (our design)."""
    from engine.appc.objects import release_ids
    for t in [t for t in _active
              if isinstance(t, Torpedo) and t._cset is pSet]:
        forget(t)
        release_ids(t)


def reset() -> None:
    """A mission swap: every set goes (the dev swap clears the set manager),
    so every torpedo in flight goes with it, as forget_in_set. Called from
    engine.host_loop.reset_mission_state. One at a time: pop drops each
    torpedo's K3 row (native_combat.torpedo_row_drop), where clear() only
    marks the table dirty and its rows keep their torpedoes -- and so the
    old mission -- until a K3 step, which needs a torpedo in flight."""
    from engine.appc.objects import release_ids
    while _active:
        release_ids(_active.pop())


def get_by_id(obj_id):
    """The in-flight torpedo whose GetObjID() matches, or None.

    Backs App.Torpedo_GetObjectByID (SDK PlainAI/EvadeTorps.py:110 looks up
    each incoming id this way). Tolerates a None id, matching
    ObjectClass_GetObjectByID (see tests/unit/test_object_get_by_id_null.py)."""
    if obj_id is None:
        return None
    for t in _active:
        if t.GetObjID() == obj_id:
            return t
    return None


# ── Incoming-torpedo detection (AIScriptAssist_* backing) ─────────────────────
# Backs the two AIScriptAssist entry points the SDK torpedo-evasion code calls
# (App.AIScriptAssist_TorpIsIncoming / _GetIncomingTorpIDsInSet). The RE'd
# symbol table gives their SIGNATURES but no body:
#   0x006063d0  TorpIsIncoming(PyObject*, float, long, int)  argfmt 'OOfli'
#   0x00473830  GetIncomingTorpIDsInSet(PyObject*, float, int, int)  'OOfii'
# so the metric below is derived from the SDK, not read off the binary --
# flagged inline where it is inference.

def _closing_time(observer, torp):
    """Estimated seconds until `torp` reaches `observer`, or None if it is not
    closing (moving away / parallel).

    INFERENCE (not from the binary): the caller passes a threshold named
    ``fDangerTimeThreshold`` in SECONDS (18.0 in ConditionIncomingTorps,
    3600.0 in PlainAI/EvadeTorps), and the SDK computes exactly this quantity
    downstream -- ``fIncomingSpeed = -relVel . dirToTorp; t = distance /
    fIncomingSpeed`` (AI/PlainAI/EvadeTorps.py:113-120). We reproduce that
    closing-time. The exact formula BC's engine used is unknown; this is the
    only dimensionally-consistent reading of a 'danger *time*' from the
    position + velocity state both entry points are handed.

    The torpedo is read in the OBSERVER's set-local coordinates
    (frames.local_in): a torpedo in another region of the same star system
    is measured at its system position, and one in another frame -- or an
    observer or torpedo in no set -- is never closing (None). Velocities are
    directions and take no offset."""
    from engine.systems import frames
    p = frames.local_in(frames.containing_set(observer), torp)
    if p is None:
        return None
    o = observer.GetWorldLocation()
    d = TGPoint3(p[0] - o.x, p[1] - o.y, p[2] - o.z)
    dist = d.Length()
    if dist < 1e-6:
        return 0.0                       # already on top of us
    rel = torp.GetVelocityTG()
    ov = observer.GetVelocityTG()
    rel = TGPoint3(rel.x - ov.x, rel.y - ov.y, rel.z - ov.z)
    inv = 1.0 / dist
    to_torp = TGPoint3(d.x * inv, d.y * inv, d.z * inv)
    closing = -rel.Dot(to_torp)          # >0 iff the torp is approaching
    if closing <= 1e-6:
        return None
    return dist / closing


def _matches_source(torp, firing_object_id, match_source) -> bool:
    """Firing-object match filter (param 4 / param 5).

    param 5 (``match_source``) = "is the source filter armed"
    (== ``self.sFiringObject is not None``). When it is NOT armed, every torp
    passes. When it IS armed, only torps fired by the object whose id is
    ``firing_object_id`` pass -- the module is "True if a given object has
    incoming torps FROM the specified firing object"
    (ConditionIncomingTorps.py:3-5), and Defense.py:34 passes the ship's
    attack target as that source.

    An armed filter with an unresolved id (== NULL_ID -- a named source that
    has not spawned yet, ConditionIncomingTorps.py:84) matches nothing:
    SetupInitialState:162 declines to count torps in exactly that case."""
    if not match_source:
        return True
    src = torp._source_ship
    if src is None:
        return False
    return src.GetObjID() == firing_object_id


def is_incoming(observer, torp, danger_threshold, firing_object_id,
                match_source) -> bool:
    """True iff `torp` passes the source filter AND will reach `observer`
    within `danger_threshold` seconds. Backs AIScriptAssist_TorpIsIncoming."""
    if not isinstance(torp, Torpedo):
        return False
    if not _matches_source(torp, firing_object_id, match_source):
        return False
    t = _closing_time(observer, torp)
    return t is not None and t <= danger_threshold


def incoming_ids(observer, danger_threshold, firing_object_id, match_source):
    """Object ids of every in-flight torpedo incoming on `observer`, applying
    the source filter. Backs AIScriptAssist_GetIncomingTorpIDsInSet.

    Asks the incoming-torpedo table (engine/appc/torpedo_scan.py) -- the
    answer of is_incoming per torpedo in `_active` order, without a Python
    step per torpedo: that walk was over half of all AI time at 64 ships.
    Each set the table's torpedoes are in gets ONE frames.offset_between
    from the observer's set; a set with none is another frame, never
    incoming. `_active` replaced by a plain list (a test's monkeypatch):
    nothing keeps the table in step, so it is rebuilt for every query, as
    K3's torpedo table is (our design, native App layer Stage 3c §3.4: the
    Python walk that answered instead is gone).

    Scope note: BC scopes this to the ship's containing SetClass. Torpedoes
    join their source's set at launch (_join_source_set), and _closing_time
    returns None across frames, so iterating _active directly is safe: a
    torpedo in another frame is never incoming, and one in another region of
    the same star system is judged at its system position."""
    if type(_active) is not _ActiveList:
        _scan_mark_dirty()      # our design: rebuilt per query (above)
    if match_source and firing_object_id is None:
        return []
    scan = _scan_table()
    if _scan_dirty or scan.size() != len(_active):
        _scan_rebuild(scan)
    if not _groups:
        return []
    from engine.systems import frames
    obs_set = frames.containing_set(observer)
    offsets = []
    for gid, (pSet, _n) in _groups.items():
        off = frames.offset_between(obs_set, pSet)
        if off is not None:
            offsets.append((gid, off[0], off[1], off[2]))
    if not offsets:
        return []
    o = observer.GetWorldLocation()
    ov = observer.GetVelocityTG()
    return scan.incoming((o.x, o.y, o.z), (ov.x, ov.y, ov.z),
                         danger_threshold, match_source,
                         firing_object_id if match_source else 0, offsets)


def update_all(dt: float, all_ships, *, ship_instances=None) -> list:
    """Advance every active torpedo by dt through K3 (native_combat.run_k3):
    it decides the steering, the advance and the hits over the torpedo
    table and this step's scan, applies the hits itself after its expiries
    (native damage Task 4) and returns none, so this returns []. What it
    cannot decide is a counted refusal (counts()["k3_refusals"]); there is
    no Python step (Stage 3b spec 2026-11-13 §4.1, §5).

    `ship_instances` reaches the hits' mesh trace (host_io)."""
    # Nothing in flight: no session at all.
    if not _active:
        return []
    return _nc.run_k3(dt, all_ships, ship_instances)


# K3's second-order lead term (BC _DAT_008887A8 ≈ 0.5), sent to the kernel
# with its constants (native_combat's K3 globals).
_LEAD_ACCEL_K = 0.5
