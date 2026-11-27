"""FROZEN ORACLE: the deleted Python incoming-torpedo test (C runtime phase 2
T20 slice 20-Xb, X-1a).

projectiles._closing_time / _matches_source / is_incoming, copied verbatim
from engine/appc/projectiles.py at the commit that deleted them. Their one
engine caller was the App shim's AIScriptAssist_TorpIsIncoming (SDK
ConditionIncomingTorps), now the C torpedo_is_incoming
(native/src/host/torpedoes_native.cc); GetIncomingTorpIDsInSet answers from
the C incoming table (native/src/transforms/src/torpedo_scan.cc,
`incoming`, behind projectiles.incoming_ids). This copy is the REFERENCE the conformance tests
compare that table with (tests/unit/test_torpedo_scan_conformance.py,
tests/unit/test_incoming_torps.py). Never edit it to match the C; the C
changes to match this.
"""
from engine.appc.math import TGPoint3
from engine.appc.projectiles import Torpedo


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
