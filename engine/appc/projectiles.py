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

Module-level _active registry (C: native/src/host/torpedoes_native.h THE
REGISTRY) holds in-flight torpedoes; update_all steps
them through the native torpedo kernel K3 (native_combat.run_k3), which
guides, advances and hit-tests them and applies their hits itself. Its
frozen Python oracle, the former update_all body with its helpers, is
tests/helpers/oracle_k3.py (native App layer Stage 3b).
"""
from engine.appc import c_getters as _c_getters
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
    `_source_ship`). The SDK reads them through the App methods, engine
    code through those and the EXTENSION `_get_source_ship()`; tests
    through `_dauntless_host.torpedo_member`.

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
# THE REGISTRY IS C (C runtime phase 2 Task 11 fix round 1;
# native/src/host/torpedoes_native.h THE REGISTRY). `_active` is a
# `_ActiveList` (the C type TorpedoActiveList, a list): its mutators keep the
# incoming-torpedo table (engine/appc/torpedo_scan.py) and the K3 torpedo
# table in step -- an append or a removal updates one row each; anything
# that reorders the list or replaces a slice marks both tables dirty, and
# their next read rebuilds them in list order (a plain list put in its place,
# a test's monkeypatch, is rebuilt at every read). The C registry reads
# `_active` by name at call time. What stays here is name bindings.

_ActiveList = _h_objects.TorpedoActiveList
_active: list[Torpedo] = _ActiveList()

# register's `kset` default: the source ship's set, read now.
LIVE_SET = object()

# `register(t, kset=LIVE_SET)` numbers the torpedo, appends it to `_active`
# and joins it to `kset` (LIVE_SET: its source ship's set, read now) under
# the name "Torpedo <id>", posting ET_TORPEDO_ENTERED_SET; `expire(t)`
# removes it from `_active` and its set, posting ET_TORPEDO_EXITED_SET, and
# releases its ids (a second call does nothing). `forget(t)`: deleted from
# its set by someone else (Quick Battle's End), out of flight with no event.
# `reset()`: a mission swap (host_loop.reset_mission_state), every torpedo
# popped one at a time, its ids released. `get_by_id(id)` backs
# App.Torpedo_GetObjectByID (SDK PlainAI/EvadeTorps.py:110). `incoming_ids
# (observer, danger_threshold, firing_object_id, match_source)` backs
# AIScriptAssist_GetIncomingTorpIDsInSet through the incoming-torpedo table.
# `sized_torpedo_in(pSet)`: a torpedo with a radius > 0 is in the set (the
# proximity walk, planet.ProximityManager._candidates).
# The C callers (the launch, objects.forget_deleted) call register's and
# forget's C bodies directly, so a patch of these names reaches Python
# callers only (checkpoint A sweep A8a; tests/helpers/register_spy.py
# watches the launch's registrations).
_h_objects.torpedo_install(Torpedo, LIVE_SET)
register = _h_objects.torpedo_register
expire = _h_objects.torpedo_expire
forget = _h_objects.torpedo_forget
reset = _h_objects.torpedo_reset
get_by_id = _h_objects.torpedo_get_by_id
incoming_ids = _h_objects.torpedo_incoming_ids
sized_torpedo_in = _h_objects.torpedo_sized_in
# torpedo_scan.get_scan's call on a replaced store, and the tests' handles
# on the table's rebuild.
_scan_reset = _scan_mark_dirty = _h_objects.torpedo_scan_mark_dirty
_scan_rebuild = _h_objects.torpedo_scan_rebuild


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
    src = torp._get_source_ship()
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
