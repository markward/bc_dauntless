"""Python side of the native collision walk (native App layer, Stage 1;
spec docs/superpowers/specs/2026-11-12-native-app-stage1-collisions-design.md).

``collisions.tick_collisions`` always calls ``tick``. There is no switch:
the A/B switch ``DAUNTLESS_NATIVE_COLLISIONS`` was deleted when the stage
closed (live-verified and measured, SIG-233). The Python loop's frozen
oracle was retired with Stage 11+12 Task C4 (ruling 24); the contract is
the recorded vectors, tests/unit/test_collision_vectors.py (R2). The counts
reset per mission (``host_loop.reset_mission_state``).

THE ROSTER (native App layer Stage 4c Task 3, spec 2026-11-15-native-app-
stage4c-rosters-design.md section 2.3; our design, order SDK-visible). The
members come from the SetIndex ``collidables`` roster
(``_dauntless_host.combat_collidables``): every ship (rocks included) and
planet (suns included) of every set, ``_sets`` order, each set in slot order
with multiplicity, kept when ``obj.GetRadius() > 0.0`` read per member at
scan time (the getter's own body where the call reaches it, else the call:
method_getters.cc, -ffp-contract=off), then the live debris chunks in
their live order (``debris_chunk.live()``, the native chunk table's). That
is the frozen walk
(tests/helpers/collision_diff.iter_collidables) entry for entry, so the
pair order -- and with it ET_OBJECT_COLLISION / ET_PLANET_COLLISION order --
is unchanged (tests/unit/test_stage4c_collidables_roster.py). No Python walk
of set membership runs here. ``collisions.iter_collidables`` stays ONLY
for collision_avoidance's test-only driver (tick_collision_avoidance has no
engine caller, pinned by test_avoid_obstacles_engine_node.py).

THE DRIVER (``tick``). The roster (above) less its refused entries
(below) is held in a list for the whole step so no object it names is
freed mid-step. Each entry is a (kind, key) of the C++
collision store: a mirror Object handle, or a debris chunk's key (its
record IS its pose row since native App layer Stage 11+12 Task C2, so a
chunk spawned after the chunk tick has one). Since Stage 11+12 Task C1
(spec 2026-11-20 §6.2 C1) the roster is read natively
(``combat_coll_roster``, the chunk tail from the chunk table's live order)
and held there for ``combat_coll_begin``, which takes no Python inputs but
its scalars: the frames are the Set rows' (Task A3) and the constants the
table ``push_constants`` pushed at import (never per frame). ``begin``'s
library call and each ``combat_coll_next`` run with the GIL released
(ComputeSite::Collisions; the ``collisions.compute`` profiler row under
``sim.collisions``): one release per segment of the walk between stops,
never across one (ruling 5), so a stop's synchronous SDK events run with
the GIL held and every later pair reads what they changed. Then the
native step (native/src/combat/src/collision_step.cc):

* ``combat_coll_begin`` applies and decays every overlay, then snapshots
  the bodies of the entries whose ``_collisions_enabled`` twin holds;
* ``_dauntless_host.collisions_run(dt, ship_instances, objects)`` (Stage
  11+12 Task C4, the stage's cut line; native/src/host/collision_stops.h)
  walks every pair (i < k) in roster order, segment by segment
  (``combat_coll_next``'s step), and at each contact with a record performs
  its side effects in ``_respond_pair``'s order, in C, then resumes:
    - IMPACT: the callouts, each looked up by name on ``collisions`` at its
      call (SDK-forced posts whose handlers run synchronously; ruling 4):
      ``_emit_planet_collision``; then ``_emit_cloaked_collision`` and
      ``_emit_object_collision``, both skipped when either party is a
      ``DebrisChunk``; then for A, then for B, the hull trace on the SIM
      pose and the native damage entry (``combat.apply_hit``'s, natively;
      ``combat._apply_hit`` by name only on a refusal) -- all the events
      before the damage;
    - GRIND: the trace + damage entry per movable side, as
      ``_grind_contact``; no event;
    - ASK: a pair a geometry twin cannot decide: ``_ask`` below (Python,
      unchanged; ruling 23) with the record as ``combat_coll_next``'s dict.
      Counted; one stderr line per reason.
  The native step has already applied the impulse and the de-penetration
  when it stops at an IMPACT; it reads every later pair's live state (the
  disabled ids, positions, shields), so a handler's change is seen exactly
  as the Python loop saw it. ``_damage_observer`` (TEST ONLY, None in play)
  is called with each native damage entry's ``(args, kwargs)``, exactly as
  ``combat.apply_hit`` was called before C4.
* A chunk's moves land in its record, which its getters read: nothing is
  written back (Stage 11+12 Task C2; before, ``chunk._loc`` was rewritten
  before each record's side effects and at the end).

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


def frame_skips() -> int:
    """Sets the native step's frames table left out since the last reset
    because their row frame is UNRESOLVED (``frames.frame_of`` raised at
    the set's door; logged there once): such a set never interacts across
    sets, as before, now counted once per step (Track A+B fix round 1,
    ruling AB-3). 0 in the stock scenes."""
    from engine.appc import native_combat as nc
    return nc._h.combat_coll_frame_skips()


def stop_counts() -> dict:
    """The native stop loop's Python reads since the last reset (Stage 11+12
    Task C4, collision_stops.h): {"python_entry": damage entries run as
    native_combat.apply_hit's Python (off the main thread, or a handle the
    fast read cannot decide), "python_view": view offsets read through
    frames.py (a row-less object, a frame the rows cannot answer)}. 0 in
    the stock scenes."""
    from engine.appc import native_combat as nc
    return dict(nc._h.collisions_stop_counts())


def reset_counts() -> None:
    for k in _COUNT_KEYS:
        _counts[k] = 0
    for k in _refusals:
        _refusals[k] = 0
    _ask_reasons.clear()
    from engine.appc import native_combat as nc
    nc._h.combat_coll_reset_frame_skips()
    nc._h.collisions_reset_stop_counts()


def _log_once(key, message: str) -> None:
    if key in _logged:
        return
    _logged.add(key)
    sys.stderr.write("[native-collisions] %s\n" % message)


def constants() -> dict:
    """The module constants the native collision code reads, by their Python
    names, read from their one home each time (never typed twice). The step
    reads them from the table ``push_constants`` pushes, not from here."""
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


def push_constants() -> None:
    """Push ``constants()`` to the native step's table
    (``_dauntless_host.coll_push_constants``; native App layer Stage 11+12
    Task C1, our design). Called once at this module's import and by every
    setter of one of those constants -- the engine has none (they are
    module constants); a test that patches one pushes after its patch and
    again after restoring it -- never per frame. Main thread only: the
    released collision walk reads the table (the binding raises off it)."""
    from engine.appc import native_combat as nc
    nc._h.coll_push_constants(constants())


# ── The driver ───────────────────────────────────────────────────────────────

#: TEST ONLY (None in play): called by the native stop loop with each damage
#: entry's ``(args, kwargs)`` -- ``(ship, damage, hit_point)`` and the
#: keywords -- exactly as ``combat.apply_hit`` was called before Stage 11+12
#: Task C4 (tests/helpers/collision_diff.observe_damage, R2). Read by C at
#: each entry.
_damage_observer = None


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
    h = nc._h
    # The members (the Collidables roster with GetRadius() > 0.0, in the
    # frozen walk's order; module docstring, THE ROSTER), then the live
    # debris chunks in their live order: read natively and held for begin
    # (Stage 11+12 Task C1). `objects` holds them all for the whole step.
    objects, refused = h.combat_coll_roster()
    for o in refused:
        _refuse(o)
    npc_off = bool(disable_npc_shields_active())
    player = nc._k2_player_handle() if npc_off else nc.REF_NONE
    try:
        # The frames are the Set rows', the constants the pushed table's
        # (push_constants); begin and each segment of the walk run with
        # the GIL released (ComputeSite::Collisions), one release each.
        failed = h.combat_coll_begin(
            float(dt), not disable_collisions_active(), npc_off, player)
        if failed:
            # A body the native snapshot cannot take: the overlays are
            # applied; the pairs run in Python, on a fresh snapshot.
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
        # The stops, natively (Stage 11+12 Task C4): each segment released,
        # each stop's callouts, traces and damage entries in C.
        return h.collisions_run(dt, ship_instances, objects)
    finally:
        # The released compute's time, every segment of this step, to the
        # profiler's collisions.compute row under sim.collisions (one take
        # at the stage's end: its calls count the segments).
        nc.site_compute_taken(nc.TIMER_COLLISIONS)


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
    # A chunk Python moved here (SetTranslateXYZ) moved its record, which
    # the walk reads when it resumes (Stage 11+12 Task C2: no re-push).
    return C._respond_pair(_body(a, r["body_a"]), _body(b, r["body_b"]),
                           ship_instances, dt, b_offset=r["b_offset"])


# The native step's constants table, pushed once (Stage 11+12 Task C1).
push_constants()
