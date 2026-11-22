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

from engine.appc import c_getters as _c_getters
from engine.appc import proximity_cache
from engine.appc import torpedo_scan as _torpedo_scan
from engine.appc import native_combat as _nc
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass, _point_copy
import _dauntless_host as _h_objects


class Torpedo(ObjectClass):
    """Runtime projectile. THE TORPEDO IS A NATIVE KIND (C runtime phase 2
    Task 11c; native/src/host/torpedoes_native.h): every App method is a C
    method (native/src/host/methods/projectile.def) over the torpedo's
    record -- its K3 table row while it is in flight with the mirror live,
    else the record parked on its native base -- and no descriptor or
    attribute holds a member (`_age`, `_velocity`, `_ttl`, `_guidance_*`,
    `_max_angular_accel`, `_target_ship`, `_target_offset`, the guide
    points, `_mount_key`, `_damage`, `_damage_radius_factor`,
    `_source_ship`). Engine code and tests read them through
    `_dauntless_host.torpedo_member`; the SDK through the App methods.

    Torpedo-style visual fields are populated by CreateTorpedoModel
    (textured core+glow+flares quads); disruptor-style bolts by
    CreateDisruptorModel (authentic procedural tapered-tube fields -- a
    disruptor never touches the quad fields). They, the id and the scan's
    generation are Python-object slots (below); the C methods write them.

    Extends ObjectClass, NOT TGObject, since 2026-09-01 (emitter gaps #6/#7):
    a torpedo is a real set member (BC's ConditionIncomingTorps.EnteredSet
    opens with `App.ObjectClass_Cast(pEvent.GetDestination())`). Its
    position and rotation live in the TransformStore (the inherited
    ObjectClass accessors); its containing set is the ObjectClass record's
    (the set doors' write follows into its table row and scan group:
    objects_native.cc set_containing_set).
    """
    __slots__ = (
        "_scan_live", "_id",
        "_core_texture", "_core_color", "_core_size_a", "_core_size_b",
        "_glow_texture", "_glow_color", "_glow_size_a", "_glow_size_b", "_glow_size_c",
        "_flares_texture", "_flares_color", "_num_flares",
        "_flares_size_a", "_flares_size_b",
        "_is_disruptor", "_shell_color", "_bolt_core_color",
        "_bolt_length", "_bolt_width",
    )

    def __init__(self):
        super().__init__()
        # The record's defaults (the parked record) and the Python-object
        # slots: torpedoes_native.cc torpedo_init.
        _h_objects.torpedo_init(self)


_c_getters.install(Torpedo)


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

# Torpedoes with a radius > 0, anywhere (weak: a dead one drops out).
_sized = weakref.WeakSet()


def _radius_set(t, r: float) -> None:
    """Torpedo.SetRadius's follow-up (the C method, after the record's
    write): tracked so the proximity walk knows when it may skip torpedoes
    -- one with a radius occupies space (planet._is_proximity_participant)."""
    if r > 0.0:
        if t not in _sized:
            _sized.add(t)
            proximity_cache.bump()
    elif t in _sized:
        _sized.discard(t)
        proximity_cache.bump()


def sized_torpedo_in(pSet) -> bool:
    """True while a torpedo in `pSet` occupies space -- the proximity walk
    must then step through that set's members in full
    (planet.ProximityManager._candidates). Nothing in the engine gives a
    torpedo a radius, so `_sized` is normally empty and this is free."""
    for t in _sized:
        if _h_objects.object_containing_set(t) is pSet:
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
    v = _h_objects.torpedo_member(t, "_velocity")
    scan.add(t.GetObjID(), t._xform[0], t._xform[1], v.x, v.y, v.z,
             *_source_key(_h_objects.torpedo_member(t, "_source_ship")),
             _group_join(_h_objects.object_containing_set(t)))
    t._scan_live = _scan_gen


def _scan_follow(t, name: str) -> None:
    """A torpedo's `_velocity` or `_source_ship` was written (the C record
    writers call this for a torpedo ever in the table): its scan row
    follows while it is in the table (a K3-steered velocity the kernel
    writes there itself)."""
    if t._scan_live != _scan_gen or _scan_dirty:
        return
    if name == "_velocity":
        v = _h_objects.torpedo_member(t, "_velocity")
        _scan_table().set_velocity(t.GetObjID(), v.x, v.y, v.z)
    else:
        _scan_table().set_source(
            t.GetObjID(),
            *_source_key(_h_objects.torpedo_member(t, "_source_ship")))


def _scan_regroup(t, old, new) -> None:
    """The set doors moved torpedo `t` from set `old` to `new` (the C
    write, objects_native.cc set_containing_set): its scan row's group
    follows while it is in the table."""
    if t._scan_live != _scan_gen:
        return
    # The table first, as _scan_add: a replaced store marks it dirty (and
    # empties _groups) here, before any group is joined.
    scan = _scan_table()
    if not _scan_dirty:
        _group_leave(old)
        scan.set_group(t.GetObjID(), _group_join(new))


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
    _group_leave(_h_objects.object_containing_set(t))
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


# The registration and the set join, and the torpedo's way out of flight,
# are C (C runtime phase 2 Task 11c; torpedoes_native.h): `register(t,
# kset=LIVE_SET)` numbers the torpedo, appends it to `_active` and joins it
# to `kset` (LIVE_SET: its source ship's set, read now) under the name
# "Torpedo <id>", posting ET_TORPEDO_ENTERED_SET; `expire(t)` removes it
# from `_active` and its set, posting ET_TORPEDO_EXITED_SET, and releases
# its ids (a second call does nothing).
_h_objects.torpedo_install(Torpedo, LIVE_SET)
register = _h_objects.torpedo_register
expire = _h_objects.torpedo_expire


def forget(torpedo) -> None:
    """`torpedo` was deleted from its set by someone else (Quick Battle's End
    flags every torpedo SetDeleteMe; the sweep removes and deletes it): stop
    flying it. Left in `_active`, it stayed in flight, out of any set, for
    the session, holding its target ship."""
    try:
        _active.remove(torpedo)
    except ValueError:
        pass


def reset() -> None:
    """A mission swap: every set goes (the dev swap deletes them all), so
    every torpedo in flight goes with it, its id released. (A campaign
    change's DeleteSet releases the deleted sets' torpedoes with their other
    objects: objects.forget_deleted_with_sets.) Called from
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
    src = _h_objects.torpedo_member(torp, "_source_ship")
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
    join their source's set at launch (register), and _closing_time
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
