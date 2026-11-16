"""Python side of the native collision walk (native App layer, Stage 1;
spec docs/superpowers/specs/2026-11-12-native-app-stage1-collisions-design.md).

``collisions.tick_collisions`` always calls ``tick``. There is no switch:
the A/B switch ``DAUNTLESS_NATIVE_COLLISIONS`` was deleted when the stage
closed (live-verified and measured, SIG-233). The Python loop's frozen
reference copy is tests/helpers/collision_oracle.py. The counts reset per
mission (``host_loop.reset_mission_state``).

THE ROSTER (native App layer Stage 4c Task 3, spec 2026-11-15-native-app-
stage4c-rosters-design.md section 2.3; our design, order SDK-visible). The
members come from the SetIndex ``collidables`` roster
(``_dauntless_host.combat_collidables``): every ship (rocks included) and
planet (suns included) of every set, ``_sets`` order, each set in slot order
with multiplicity, kept when ``obj.GetRadius() > 0.0`` read per member at
scan time (the getter's own body where the call reaches it, else the call:
method_getters.cc, -ffp-contract=off), then the live debris chunks in
``debris_chunk._live`` order. That is the frozen walk
(tests/helpers/collision_oracle.iter_collidables) entry for entry, so the
pair order -- and with it ET_OBJECT_COLLISION / ET_PLANET_COLLISION order --
is unchanged (tests/unit/test_stage4c_collidables_roster.py). No Python walk
of set membership runs here. ``collisions.iter_collidables`` stays ONLY
for collision_avoidance's test-only driver (tick_collision_avoidance has no
engine caller, pinned by test_avoid_obstacles_engine_node.py).

THE DRIVER (``tick``). The roster (above) less its refused entries
(below) is held in a list for the whole step so no object it names is
freed mid-step. Each entry is a (kind, key) of the C++
collision store: a mirror Object handle, or a debris chunk's key (its pose
row pushed here first, so a chunk spawned after ``debris_chunk.tick`` has
one). Then the native step (native/src/combat/src/collision_step.cc):

* ``combat_coll_begin`` applies and decays every overlay, then snapshots
  the bodies of the entries whose ``_collisions_enabled`` twin holds;
* ``combat_coll_next`` walks every pair (i < k) in roster order and STOPS at
  each contact with a record (design section 3). Python performs that
  contact's side effects in ``_respond_pair``'s order and resumes the walk:
    - IMPACT: ``_emit_planet_collision``; then ``_emit_cloaked_collision``
      and ``_emit_object_collision``, both skipped when either party is a
      ``DebrisChunk``; then ``_trace_own_hull`` + ``apply_hit`` for A, then
      for B (section 4: SDK-forced events, all before the damage);
    - GRIND: the trace + ``apply_hit`` per movable side, as
      ``_grind_contact``; no event;
    - ASK: a pair a geometry twin cannot decide. Python resolves it whole
      (the mask, then ``collisions._respond_pair`` on ``_Body``s built from
      the record's snapshot), as the Python loop does. Counted; one stderr
      line per reason.
  The native step has already applied the impulse and the de-penetration
  when it returns IMPACT; it reads every later pair's live state (the
  disabled ids, positions, shields), so a handler's change is seen exactly
  as the Python loop sees it.
* A chunk's moves are written back to ``chunk._loc`` (a new ``TGPoint3``,
  as ``SetTranslateXYZ``) before each record's side effects and at the end.

A ROSTER ENTRY WITH NO KEY (neither a mirror row nor a chunk key: only a
test's forget_rows or an unregistered double since native_combat._drop
went) is a REFUSAL (native App layer Stage 3e Task 6, our design; before,
the whole frame ran the Python loop): it is left out of the frame -- no
overlay step, no pair -- counted ``refusals()["no_row"]`` and logged once;
the rest of the frame runs natively.

WHOLE-FRAME PYTHON (counted ``python_frames``): a body the native snapshot
cannot take runs the frame's pairs in Python
(``collisions.resolve_collisions``) after the native overlay step, so no
overlay is applied twice.
"""
from __future__ import annotations

import sys

from engine.appc import collision_state
from engine.systems import frames

IMPACT, GRIND, ASK = 1, 2, 3

_COUNT_KEYS = ("native_frames", "python_frames", "impacts", "grinds", "asks")
_counts: dict = {k: 0 for k in _COUNT_KEYS}
_ask_reasons: dict = {}
#: Roster entries refused, by reason (module docstring): "no_row".
_refusals: dict = {"no_row": 0}
_logged: set = set()


def counts() -> dict:
    out = dict(_counts)
    out["ask_reasons"] = dict(_ask_reasons)
    return out


def refusals() -> dict:
    """Roster entries refused since the last reset, every reason present:
    {"no_row": entries with neither a mirror row nor a chunk key, left out
    of their frame}. 0 in the stock scenes."""
    return dict(_refusals)


def reset_counts() -> None:
    for k in _COUNT_KEYS:
        _counts[k] = 0
    for k in _refusals:
        _refusals[k] = 0
    _ask_reasons.clear()


def _log_once(key, message: str) -> None:
    if key in _logged:
        return
    _logged.add(key)
    sys.stderr.write("[native-collisions] %s\n" % message)


def set_frames(sets) -> dict:
    """{set mirror handle: (system id, ax, ay, az)} for the mapped `sets`.

    A twin input of ``frames.offset_between``: both come from
    ``frames.frame_of``, so the anchor is exactly the one it subtracts. The
    system id is the index of ``frame.key`` in a per-call key list, so two sets
    share an id exactly when their frame keys are equal. An unmapped set (its own
    one-set frame), a set with no mirror handle or no frame is left out (C++ reads that as 'never interacts')."""
    keys: dict = {}
    table: dict = {}
    for s in sets:
        h = s.__dict__.get("_nslot")
        f = frames.frame_of(s)
        if h is None or f is None or f.key[0] != "system":
            continue
        sid = keys.setdefault(f.key, len(keys))
        ax, ay, az = f.anchor_gu
        table[h] = (sid, ax, ay, az)
    return table


def constants() -> dict:
    """The module constants the native collision code reads, by their Python
    names, read from their one home each time (never typed twice)."""
    from engine.appc import collisions as C
    from engine.appc.combat import SHIELD_ELLIPSOID_AXIS_SCALE
    from engine.appc.hit_feedback import SHIELD_SPLASH_REACH_PER_RADIUS
    return {
        "COLLISION_RESTITUTION": C.COLLISION_RESTITUTION,
        "COLLISION_DAMAGE_COEFF": C.COLLISION_DAMAGE_COEFF,
        "COLLISION_DECAY_TAU": C.COLLISION_DECAY_TAU,
        "COLLISION_FALLBACK_MASS": C.COLLISION_FALLBACK_MASS,
        "COLLISION_GRIND_COEFF": C.COLLISION_GRIND_COEFF,
        "kGrindMinDamageRate": C.kGrindMinDamageRate,
        "COLLISION_RADIUS_SCALE": C.COLLISION_RADIUS_SCALE,
        "SCUFF_RADIUS_MIN_GU": C.SCUFF_RADIUS_MIN_GU,
        "SCUFF_RADIUS_MAX_GU": C.SCUFF_RADIUS_MAX_GU,
        "SHIELD_ELLIPSOID_AXIS_SCALE": SHIELD_ELLIPSOID_AXIS_SCALE,
        "SHIELD_SPLASH_REACH_PER_RADIUS": SHIELD_SPLASH_REACH_PER_RADIUS,
    }


# ── The driver ───────────────────────────────────────────────────────────────

class _Ref:
    """What ``collisions._trace_own_hull`` reads of a ``_Body``: its obj."""
    __slots__ = ("obj",)

    def __init__(self, obj):
        self.obj = obj


def _write_chunks(h, chunks) -> None:
    """The native step's chunk moves into ``chunk._loc``, as
    ``DebrisChunk.SetTranslateXYZ`` writes them."""
    from engine.appc.math import TGPoint3
    for key, x, y, z in h.combat_coll_take_chunk_poses():
        c = chunks.get(key)
        if c is not None:
            c._loc = TGPoint3(x, y, z)


def _refuse(o) -> None:
    """A roster entry with no key: refused, left out of the frame (module
    docstring), counted and logged once per type."""
    _refusals["no_row"] += 1
    from engine.appc import native_combat as nc
    nc._log_once(("collisions-no-row", type(o).__name__),
                 "native collisions: refused a %s with no mirror "
                 "row or chunk key (refusals no_row): it is left "
                 "out of the frame" % type(o).__name__)


def tick(dt: float, ship_instances=None) -> list:
    """The collision stage, natively: the same return value as the Python
    loop (``(a, b, contact, v_rel)`` per impact). See the module
    docstring."""
    from engine.appc import collisions as C
    from engine.appc import native_combat as nc
    from engine.dev_combat_cheats import (disable_collisions_active,
                                          disable_npc_shields_active)
    from engine.appc import debris_chunk
    h = nc._h
    chunks: dict = {}
    sets = list(_manager_sets())
    # The members: the Collidables roster with GetRadius() > 0.0, in the
    # frozen walk's order (module docstring, THE ROSTER).
    objects, keys, refused = h.combat_collidables()
    kinds = [0] * len(keys)
    for o in refused:
        _refuse(o)
    # The tail: the live debris chunks, in _live order, as the walk
    # appended them (not set members; at most debris_chunk's cap).
    for o in debris_chunk.live():
        d = o.__dict__
        ck = d.get("_ckey")
        if ck is not None:
            collision_state.push_chunk(o)
            chunks[ck] = o
            objects.append(o)
            kinds.append(1)
            keys.append(ck)
            s = d.get("_containing_set")
            if s is not None:
                sets.append(s)
            continue
        slot = d.get("_nslot")
        if slot is None:
            _refuse(o)
            continue
        objects.append(o)
        kinds.append(0)
        keys.append(slot)
    npc_off = bool(disable_npc_shields_active())
    player = nc._k2_player_handle() if npc_off else nc.REF_NONE
    failed = h.combat_coll_begin(
        kinds, keys, set_frames(sets), constants(), float(dt),
        not disable_collisions_active(), npc_off, player)
    try:
        if failed:
            # A body the native snapshot cannot take: the overlays are
            # applied; the pairs run in Python, on a fresh snapshot.
            _write_chunks(h, chunks)
            h.combat_coll_end()
            _counts["python_frames"] += 1
            for _i, why in failed:
                _log_once(("snapshot", why),
                          "a body the native snapshot cannot take (%s): "
                          "this frame's pairs run in Python" % why)
            return C.resolve_collisions(
                [o for o in objects if C._collisions_enabled(o)],
                ship_instances=ship_instances, dt=dt)
        _counts["native_frames"] += 1
        hits = []
        while True:
            r = h.combat_coll_next()
            if r is None:
                break
            if chunks:
                _write_chunks(h, chunks)
            kind = r["kind"]
            a, b = objects[r["i"]], objects[r["k"]]
            if kind == IMPACT:
                _counts["impacts"] += 1
                hits.append(_impact(r, a, b, ship_instances))
            elif kind == GRIND:
                _counts["grinds"] += 1
                _grind(r, a, b, ship_instances)
            else:
                hit = _ask(r, a, b, ship_instances, dt)
                if hit is not None:
                    hits.append(hit)
        return hits
    finally:
        if chunks:
            _write_chunks(h, chunks)


def _manager_sets():
    import App
    return App.g_kSetManager._sets.values()


def _points(r):
    """The record's contact, boundary and shield points as
    ``_respond_pair`` holds them, object identity included: in a bubble
    contact the ship's boundary IS the bubble point (the contact and the
    ship's shield point); B's shield point is ``shifted(bubble, -off)``."""
    from engine.appc.math import TGPoint3
    ba = TGPoint3(*r["boundary_a"])
    bb = TGPoint3(*r["boundary_b"])
    off = r["b_offset"]
    if r["bubble"]:
        if r["ship_is_a"]:
            return ba, ba, bb, ba, None
        return bb, ba, bb, None, frames.shifted(bb, off, -1.0)
    return ba, ba, bb, None, None


def _tangents(r):
    from engine.appc.math import TGPoint3
    ta = r["tan_a"]
    if ta is None:
        return None, None
    return TGPoint3(*ta), TGPoint3(*r["tan_b"])


def _impact(r, a, b, ship_instances):
    """``_respond_pair``'s side effects after its impulse and
    de-penetration (the native step's): the events, then the damage."""
    from engine.appc import collisions as C
    from engine.appc.debris_chunk import DebrisChunk
    from engine.appc.math import TGPoint3
    contact, boundary_a, boundary_b, spa, spb = _points(r)
    off = r["b_offset"]
    C._emit_planet_collision(a, b)
    if not (isinstance(a, DebrisChunk) or isinstance(b, DebrisChunk)):
        C._emit_cloaked_collision(a, b)
        C._emit_object_collision(a, b, contact, abs(r["j"]), off)
    from engine.appc.combat import apply_hit
    damage = r["damage"]
    flash_r = r["flash_r"]
    scuff_r = r["scuff_r"]
    reach = r["reach"]
    nx, ny, nz = r["normal"]
    tan_a, tan_b = _tangents(r)
    n_ab = TGPoint3(nx, ny, nz)
    n_ba = TGPoint3(-nx, -ny, -nz)
    if r["movable_a"]:
        pt_a, n_a = C._trace_own_hull(ship_instances, _Ref(a), boundary_a,
                                      n_ab, reach)
        apply_hit(a, damage, pt_a, source=b, normal=n_a,
                  ship_instances=ship_instances, weapon_type="collision",
                  hit_tangent=tan_a, decal_radius=scuff_r, decal_dent=1.0,
                  bypass_shields=not r["shielded_a"], shield_point=spa,
                  single_impact=True, shield_radius=flash_r)
    if r["movable_b"]:
        pt_b, n_b = C._trace_own_hull(ship_instances, _Ref(b),
                                      frames.shifted(boundary_b, off, -1.0),
                                      n_ba, reach)
        apply_hit(b, damage, pt_b, source=a, normal=n_b,
                  ship_instances=ship_instances, weapon_type="collision",
                  hit_tangent=tan_b, decal_radius=scuff_r, decal_dent=1.0,
                  bypass_shields=not r["shielded_b"], shield_point=spb,
                  single_impact=True, shield_radius=flash_r)
    return (a, b, contact, r["v_rel"])


def _grind(r, a, b, ship_instances) -> None:
    """``_grind_contact``'s side effects (its damage passed the rate)."""
    from engine.appc import collisions as C
    from engine.appc.math import TGPoint3
    _contact, _ba, boundary_b, spa, spb = _points(r)
    cx, cy, cz = r["boundary_a"]
    nx, ny, nz = r["normal"]
    off = r["b_offset"]
    from engine.appc.combat import apply_hit
    damage = r["damage"]
    scuff_r = r["scuff_r"]
    reach = r["reach"]
    tan_a, tan_b = _tangents(r)
    contact = TGPoint3(cx, cy, cz)
    n_ab = TGPoint3(nx, ny, nz)
    n_ba = TGPoint3(-nx, -ny, -nz)
    if r["movable_a"]:
        pt_a, n_a = C._trace_own_hull(ship_instances, _Ref(a), contact, n_ab,
                                      reach)
        apply_hit(a, damage, pt_a, source=b, normal=n_a,
                  ship_instances=ship_instances, weapon_type="collision",
                  hit_tangent=tan_a, decal_radius=scuff_r, decal_dent=0.0,
                  bypass_shields=not r["shielded_a"], shield_point=spa)
    if r["movable_b"]:
        pt_b, n_b = C._trace_own_hull(ship_instances, _Ref(b),
                                      frames.shifted(boundary_b, off, -1.0),
                                      n_ba, reach)
        apply_hit(b, damage, pt_b, source=a, normal=n_b,
                  ship_instances=ship_instances, weapon_type="collision",
                  hit_tangent=tan_b, decal_radius=scuff_r, decal_dent=0.0,
                  bypass_shields=not r["shielded_b"], shield_point=spb)


def _body(obj, row):
    from engine.appc import collisions as C
    from engine.appc.math import TGPoint3
    center, radius, inv_mass, movable, vel, ang, shrink = row
    return C._Body(obj, TGPoint3(*center), radius, inv_mass, movable,
                   TGPoint3(*vel), TGPoint3(*ang), shrink)


def _ask(r, a, b, ship_instances, dt):
    """A pair the native geometry cannot decide: the Python loop's per-pair
    body (the mask, then ``_respond_pair``) on the step's snapshot."""
    from engine.appc import collisions as C
    why = r["why"]
    _counts["asks"] += 1
    _ask_reasons[why] = _ask_reasons.get(why, 0) + 1
    _log_once(("ask", why), "a pair resolved in Python (%s)" % why)
    if (b.GetObjID() in C._collision_disabled_ids(a)
            or a.GetObjID() in C._collision_disabled_ids(b)):
        return None
    hit = C._respond_pair(_body(a, r["body_a"]), _body(b, r["body_b"]),
                          ship_instances, dt, b_offset=r["b_offset"])
    _repush_chunks((a, b))
    return hit


def _repush_chunks(objs) -> None:
    """A chunk Python moved (an ASK): its row must say so before the walk
    resumes. Only a chunk still live: one released meanwhile (evicted,
    cleared) has had its row forgotten, and a push would leave an orphan."""
    from engine.appc import debris_chunk
    from engine.appc.debris_chunk import DebrisChunk
    for o in objs:
        if (isinstance(o, DebrisChunk)
                and any(c is o for c in debris_chunk._live)):
            collision_state.push_chunk(o)
