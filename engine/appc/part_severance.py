"""Appendage severance — a named part shears off once it has absorbed its share.

Phase 2a of `docs/superpowers/specs/2026-09-23-ship-part-articulation-design.md`.

WHY THIS EXISTS, rather than leaving severance to voxel connectivity. Measured
live: a Bird of Prey's wing cannot be shot off. Connectivity runs on the UNION
of body and wing, and the wing root is EMBEDDED in the hull — at the wing's
narrowest slab (|x| 0.225) the body itself still reaches |x| 0.228. The first
genuinely wing-only cross-section is 39x32 model units, which needs two
maximum-size carves (30 units across) placed precisely side by side, and they
would not even merge — the merge radius is ~9 units. So the weak point is both
invisible and, in practice, unhittable.

That made the mechanic unusable: a player shoots the wing, and the wing is the
one place that can never detach it. So severance of APPENDAGES is attributed
and threshold-based here, while the HULL keeps voxel connectivity
(`hull_breakup`) for emergent chunks. Neither replaces the other.

WHAT A PART TOTAL IS. Damage attributed to a part is an ATTRIBUTION, not a
second HP pool: the hit does its normal hull damage as well. The total only
decides when the part gives way. It is cumulative and never decays — chip at a
wing across a whole battle and it still comes off.
"""

from __future__ import annotations

import engine.dev_mode as dev_mode
from engine.appc import articulation, native_combat, part_pose
from engine.core.ids import TGObject, implements


# A point inside exactly one part box resolves to that part. Otherwise the
# nearest box must be this many times closer than the runner-up, or the hit is
# unattributed (the body). Same rule and same constant the hardpoint->part
# assignment uses, so the two never disagree about what "on the wing" means.
ATTRIBUTION_MARGIN = 5.0

# ⚠️ TWO UNIT SYSTEMS MEET IN THIS MODULE. Getting them confused is not a
# hypothetical: it shipped, and attribution never fired once.
#
#   * `articulation.part_boxes_for`'s derived boxes and subsystem
#     `GetPosition()` are in SHIP units (what hardpoint files author: a BoP
#     wingtip is x = 1.008).
#   * `host_io.world_to_body` returns the body frame in MODEL units -- it
#     inverts the instance world matrix, which carries BC_MODEL_SCALE, so the
#     SAME wingtip comes back as x = 100.8.
#
# One is 100x the other. A model-units point tested against a ship-units box
# lands nowhere near it and silently attributes to nothing, which is
# indistinguishable from "the player missed".
#
# So: `part_for_point` and its posed twin `part_for_live_point` are the
# SHIP-units primitives, and `record_hit` converts on the way in. Anything
# else calling either must already hold ship units --
# `_destroy_subsystems_on_part` does, which is exactly why the subsystem half
# worked while the damage half never did.
MODEL_TO_SHIP = 0.01          # = BC_MODEL_SCALE (host_loop). Multiply a
                               # MODEL-units value by this to reach SHIP units
                               # -- record_hit does exactly that, below.


def _distance_to_box(point, box) -> float:
    """Euclidean distance from `point` to an AABB; 0.0 when inside."""
    (lo, hi) = box
    total = 0.0
    for i in range(3):
        if point[i] < lo[i]:
            d = lo[i] - point[i]
        elif point[i] > hi[i]:
            d = point[i] - hi[i]
        else:
            continue
        total += d * d
    return total ** 0.5


def part_for_point(leaf, point, iid=None):
    """Which part a body-frame point in SHIP UNITS belongs to, or None.

    ⚠️ SHIP units, not model units -- see MODEL_TO_SHIP above. A caller holding
    a `world_to_body` result must scale it first; `record_hit` does.

    `iid` is threaded through to `articulation.part_boxes_for` for the ONE
    case that needs it: the very first time a leaf's derived boxes are asked
    for. Once cached (per leaf, not per instance -- see that function's
    docstring) every later caller, with or without an iid, gets the same
    answer, so most call sites here never pass one.

    None means "unattributed", which is the safe answer: an unattributed hit
    behaves exactly as it did before this module existed.

    Inside exactly one box wins outright. Inside SEVERAL is ambiguous and
    resolves to None -- and that case is the norm near the hull, because a BoP's
    wing boxes overlap the body box by design (the roots are embedded). Outside
    every box, the nearest wins only by a decisive margin.
    """
    boxes = articulation.part_boxes_for(leaf, iid)
    if not boxes:
        return None
    dists = sorted((_distance_to_box(point, b), n) for n, b in boxes.items())
    inside = [n for d, n in dists if d == 0.0]
    if len(inside) == 1:
        return inside[0]
    if len(inside) > 1:
        return None                      # ambiguous: overlapping boxes
    if len(dists) == 1:
        return dists[0][1]
    (best_d, best), (next_d, _next) = dists[0], dists[1]
    if best_d <= 0.0 or next_d >= best_d * ATTRIBUTION_MARGIN:
        return best
    return None


# (leaf, rounded point) -> part name, for answers the MODEL gave. Rest
# geometry never changes, so an answer holds for the process lifetime.
_mount_parts: dict = {}


def part_for_mount(leaf, point, iid=None):
    """Which part an AUTHORED point is on -- a hardpoint mount, an emitter
    light, a running light -- or None. Body frame, SHIP units, rest pose.

    THE one rule for that question: `articulation.part_transform_point`
    (where a mount is drawn and fires from), `_destroy_subsystems_on_part`
    (what a severed part takes with it) and `host_loop._part_pose_at` (both
    kinds of light) all call it, so a weapon, its glowing light and its fate
    when the part is shot off can never disagree.

    It asks the model's geometry: the part whose rest-pose triangles are
    nearest (`host_io.model_nearest_part`). `part_for_point`'s box rule
    cannot answer it -- on the LC Intrepid the hull's box spans both
    nacelles and a nacelle's box covers the hull-mounted ventral aft
    phasers. Weapon HITS keep the box rule (`part_for_point` /
    `part_for_live_point`): a hit point is arbitrary, not authored.

    Falls back to `part_for_point` until a model is known for `leaf`
    (headless, or before any instance of it has been realized) and when the
    model gives no answer; fallbacks are not cached.

    ⚠️ KNOWN LIMITATION (articulation spec OQ-13): reliable for points on a
    part's skin, a guess for INTERIOR points. On the stock Bird of Prey the
    `Impulse Engines` / `Warp Engines` SYSTEM points resolve to a wing, so
    that whole system follows the wing and dies with it. The fix is
    explicit membership: `physical_parents.part_for_property` (a subsystem's
    or light's `SetPhysicalParent`, falling back to this rule when unset).
    """
    if not leaf:
        return None
    leaf = str(leaf).lower()
    point = (float(point[0]), float(point[1]), float(point[2]))
    key = (leaf, tuple(round(v, 6) for v in point))
    cached = _mount_parts.get(key)
    if cached is not None:
        return cached
    if iid is not None:
        articulation.part_boxes_for(leaf, iid)   # records the leaf's model
    model = articulation.leaf_model(leaf)
    if model:
        from engine import host_io
        name = host_io.model_nearest_part(model, point)
        if name:
            _mount_parts[key] = name
            return name
    return part_for_point(leaf, point, iid)


def part_for_live_point(ship, point, iid=None):
    """Which part a body-frame point in SHIP UNITS belongs to IN THE SHIP'S
    LIVE POSE, or None. The posed-space twin of `part_for_point`.

    `iid`, like `part_for_point`'s, only matters the very first time this
    leaf's derived boxes are needed; see that function's docstring.

    ⚠️ The derived per-part boxes are authored REST pose, but every point that arrives from
    the running game is POSED -- `host_io.world_to_body` inverts the instance
    world matrix, which carries no node override, so a hit or an emitter on a
    deflected wing comes back where the wing IS DRAWN, not where its box is.
    Measured on the real rig: a rest wingtip (-1.0, 0, -0.7) is drawn at
    (-1.2843, 0, 0.1136) with the wings down, and `part_for_point` answers
    None for that (0.2585 from the wing box vs 0.9731 from the body -- inside
    ATTRIBUTION_MARGIN). So the OUTER half of a wing attributed to nothing,
    and only inboard points, which happen to stay inside the rest box, ever
    matched.

    THE QUERY MOVES, NOT THE BOXES -- the same rule §4.3 of the spec applies
    to every other consumer of a baked rest-pose structure. For each part in
    the ship's rig the point is pulled back through THAT part's INVERSE pose
    (`part_pose.inverse_apply`, R^T.(x - t)) and re-tested. A part claims the
    point only when the pullback lands on ITS OWN box. The pose used is each
    part's CURRENT one (`articulation.pose_for_part`), not a single ship-wide
    deflection -- different parts on the same ship can be mid-transition at
    different poses at once.

    The rest-space test runs FIRST and unchanged, so a point on the body
    attributes exactly as it always did, and at the identity pose -- the pose
    the model ships in and the one combat runs in -- every pullback is
    identity and this function is byte-identical to `part_for_point`.

    Re-testing through `part_for_point` rather than a bare box containment is
    deliberate: it inherits the ambiguity and margin rules, so the two
    primitives can never disagree about what "on the wing" means, and the
    deflection-0 identity above holds by construction rather than by luck.

    ⚠️ DETACHED PARTS ARE NOT SKIPPED, unlike
    `articulation.part_transform_point`. `sever` marks the part detached
    BEFORE it silences emitters, so skipping one here would make the whole
    feature inert -- the only caller asks about the part that just came off.

    `record_hit` uses this too, as of the final review of the SPV
    part-authoring branch -- for exactly the reason above. It previously
    tested its posed point against the rest boxes and so accrued no severance
    damage on an articulated wing at all.
    """
    leaf = articulation.leaf_for(ship)
    plain = part_for_point(leaf, point, iid)
    if plain is not None:
        return plain
    # Every posable part -- the rig's, plus any the SPV has posed by name
    # (`articulation.posed_part_names`).
    for name in articulation.posed_part_names(ship):
        pose = articulation.pose_for_part(ship, name)
        if part_pose.is_identity(pose):
            continue                      # identity: `plain` already answered
        rest_point = part_pose.inverse_apply(pose, point)
        if part_for_point(leaf, rest_point, iid) == name:
            return name
    return None


def _totals(ship) -> dict:
    """The ship's per-part damage totals, created on first use."""
    t = getattr(ship, "_part_damage", None)
    if t is None:
        t = {}
        try:
            ship._part_damage = t
        except Exception:  # noqa: BLE001 - a test double may reject attribute set
            return {}
    return t


def detached_parts(ship) -> set:
    """Names of parts already shed by `ship`."""
    d = getattr(ship, "_parts_detached", None)
    if d is None:
        d = set()
        try:
            ship._parts_detached = d
        except Exception:  # noqa: BLE001
            return set()
        native_combat.push_posed_parts(ship)    # the table's detached bits
        native_combat.push_art_detached(ship)
    return d


def is_detached(ship, part_name) -> bool:
    return part_name in detached_parts(ship)


def _max_hull(ship) -> float:
    """Ship's MAX hull condition, or 0.0 when it has none."""
    getter = getattr(ship, "GetHull", None)
    hull = getter() if getter is not None else None
    if hull is None:
        return 0.0
    try:
        return float(hull.GetMaxCondition())
    except Exception:  # noqa: BLE001
        return 0.0


def record_hit(ship, iid, body_point_model, absorbed_hull: float):
    """Attribute `absorbed_hull` to whichever part the hit landed on.

    `body_point_model` is a `host_io.world_to_body` result: body frame, MODEL
    units. It is converted to ship units here -- see MODEL_TO_SHIP. Taking the
    raw conversion output (rather than asking callers to scale) keeps the unit
    knowledge in the one module that owns the boxes.

    `iid` is the ship's render instance, passed in rather than looked up — the
    same shape `hull_breakup.after_wear` uses. None is fine (headless): the
    sim-side detach still happens, only the visuals are skipped.

    Returns the part name that just SHEARED OFF, or None. Callers that do not
    care about the return value can ignore it; the detach itself is applied by
    `sever`, which this calls.

    Attribution goes through `part_for_live_point`, NOT `part_for_point`:
    `body_point_model` comes from `host_io.world_to_body`, which inverts the
    instance world matrix and so carries no node override -- the hit arrives
    where the wing is DRAWN, while the derived boxes are baked at rest. That
    mismatch was survivable against the old hand-drawn boxes, which
    deliberately swallowed the body box at the wing roots; it is not
    survivable against the tighter derived ones. A Bird of Prey at cruise
    (wings at 45 degrees) taking sustained wing fire attributed every hit to
    None and never shed a wing, while the same ship at red alert shed
    normally. At angle 0 the live query is identical to the rest one by
    construction, so combat in the model's shipped pose is unchanged.

    Cheap for the overwhelming majority of ships: a hull with no authored
    detachable parts returns on a dict lookup before any geometry is touched.
    """
    if absorbed_hull <= 0.0:
        return None
    leaf = articulation.leaf_for(ship)
    thresholds = articulation.detachable_for(leaf)
    if not thresholds:
        return None
    point = tuple(c * MODEL_TO_SHIP for c in body_point_model)
    part = part_for_live_point(ship, point, iid)
    if part is None or part not in thresholds:
        return None
    if is_detached(ship, part):
        return None
    totals = _totals(ship)
    totals[part] = totals.get(part, 0.0) + float(absorbed_hull)
    limit = _max_hull(ship) * float(thresholds[part])
    _report_progress(ship, part, totals[part], limit)
    if limit > 0.0 and totals[part] >= limit:
        return sever(ship, iid, part)
    return None


# Quarters already announced, per (ship, part). Attribution is invisible from
# the outside -- a wing that never accumulates looks exactly like a player who
# keeps missing -- and that ambiguity cost two live sessions. So under
# --developer it says so, at 25% steps rather than per hit.
_announced: dict = {}


def _report_progress(ship, part, total: float, limit: float) -> None:
    if limit <= 0.0 or not dev_mode.is_enabled():
        return
    quarter = int(min(4.0, (total / limit) * 4.0))
    if quarter <= 0:
        return
    key = (id(ship), part)
    if _announced.get(key, 0) >= quarter:
        return
    _announced[key] = quarter
    print("[severance] %s: %.0f/%.0f (%d%%)"
          % (part, total, limit, int(total / limit * 100)))


def damage_on(ship, part_name) -> float:
    """Damage attributed to `part_name` so far."""
    return float(_totals(ship).get(part_name, 0.0))


def _silence_emitters_on(ship, part_name, killed, iid=None) -> None:
    """Stop every particle controller that is either emitting FROM one of
    `killed`, or emitting from `ship` at a body-frame point that attributes
    to `part_name`.

    Two matches, because identity alone never fires in production:

      1. Identity on `_emit_from`. Two ships in one battle carry identically
         named subsystems, and `_emit_from` holds the object itself, so this
         is never name-matched. Covers any future emitter genuinely attached
         to a subsystem object. Pinned by
         tests/unit/test_part_severance_emitters.py::
         test_silencing_matches_by_IDENTITY_not_by_name.

      2. Position on `_emit_pos`. Every real emitter in this engine is
         attached to the SHIP, not a subsystem: `Effects.CreateSmokeHigh`
         (SDK) and `hull_hit_smoke._emit_smoke` both call
         `SetEmitFromObject(ship)` and carry the actual impact location
         separately via `SetEmitPositionAndDirection`. Match 1 alone would
         never silence a real hull-hit smoke puff on a severed wing — this
         leg is what actually does it.

    `_emit_pos` is body-frame MODEL units (`host_io.world_to_body`'s native
    output, exactly like the value `record_hit` receives) and
    `part_for_live_point` is SHIP units -- see MODEL_TO_SHIP at the top of
    this module. Convert before calling it, precisely as `record_hit` does;
    this exact confusion has already shipped inert once.

    Best-effort: a VFX failure must never abort a severance that has already
    happened to the hull.
    """
    try:
        from engine.appc import particles
        live = particles.active()
    except Exception as _e:  # noqa: BLE001
        dev_mode.log_swallowed("severed part emitter silence", _e)
        return
    if not live:
        return
    dead = {id(s) for s in (killed or [])}
    for c in list(live):
        try:
            emit_from = getattr(c, "_emit_from", None)
            if id(emit_from) in dead:
                c.stop_emitting()
                continue
            if emit_from is ship and _emit_pos_on_part(c, ship, part_name, iid):
                c.stop_emitting()
        except Exception as _e:  # noqa: BLE001
            dev_mode.log_swallowed("severed part emitter silence", _e)


def _emit_pos_on_part(controller, ship, part_name, iid=None) -> bool:
    """Whether `controller._emit_pos` (body-frame MODEL units, or None/an
    unreadable shape) attributes to `part_name` on `ship`.

    Attributed through `part_for_live_point`, not `part_for_point`:
    `_emit_pos` is a POSED body point, so against the rest boxes a plume on
    the outer half of a deflected wing attributed to nothing and was never
    silenced.

    None, or anything not a `TGPoint3`-shaped object / 3-tuple, is "does not
    match" -- never treated as a coordinate (e.g. the origin), which would
    otherwise silently attribute to whatever part contains (0, 0, 0). Mirrors
    the same `hasattr(p, "x")` / tuple-or-list shape check
    `particles._vec3` already uses, minus its None->(0,0,0) default (which
    would be a false match here).
    """
    pos = getattr(controller, "_emit_pos", None)
    if pos is None:
        return False
    if hasattr(pos, "x"):
        point = (pos.x, pos.y, pos.z)
    elif isinstance(pos, (tuple, list)) and len(pos) == 3:
        point = tuple(pos)
    else:
        return False
    ship_point = tuple(v * MODEL_TO_SHIP for v in point)
    return part_for_live_point(ship, ship_point, iid) == part_name


def sever(ship, iid, part_name):
    """Detach `part_name` from `ship`. Returns the part name, or None if it
    was already gone.

    Ordering matters and is deliberate:
      1. mark detached FIRST, so anything re-entrant (a subsystem destruction
         event that lands another hit) cannot sever the same part twice;
      2. destroy its subsystems -- the cannon on a wing dies with the wing;
      3. silence any particle controller still emitting from one of those
         subsystems -- cast light already died with the destroyed condition,
         but particles have no such gate of their own;
      4. hand off to the renderer, which hides the part and spawns the chunk.

    Step 4 is best-effort: a headless run has no renderer, and a part that is
    gone from the sim but still drawn is a far better failure than an exception
    unwinding through combat.
    """
    if is_detached(ship, part_name):
        return None
    detached_parts(ship).add(part_name)
    # The native pose table's detached bit, synchronously: a mount on this
    # part reads its REST point on the very next query (MAP R6).
    native_combat.push_posed_parts(ship)
    # ... and the row's severed names, whatever its posed flag (the native
    # articulation step's input; Stage 3c Task 11).
    native_combat.push_art_detached(ship)
    # ...and the severed part's hull pieces leave the native collision store
    # (the table may be empty, with no detached bit to carry it).
    from engine.appc import hull_bounds
    hull_bounds.push_native_pieces(ship)
    _silence_emitters_on(ship, part_name,
                         _destroy_subsystems_on_part(ship, part_name, iid), iid)
    try:
        from engine.appc import part_detach_render
        part_detach_render.detach(ship, iid, part_name)
    except Exception as _e:  # noqa: BLE001
        dev_mode.log_swallowed("part detach render", _e)
    return part_name


def _mounted_subsystems(ship, keep_raising=False):
    """(subsystem, body-frame mount point) for every subsystem of `ship` that
    has an authored position (`combat._iter_subsystems`: hull excluded).

    `keep_raising`: a subsystem whose GetPosition() raises is kept, in its
    place, as (subsystem, None) -- combat._apply_hit calls it unguarded, so
    the native hit's walk (native_combat._mount_order) must hand such a hit
    back rather than skip it. One with no GetPosition at all (hasattr false)
    is skipped either way, as _apply_hit skips it."""
    it = getattr(ship, "_iter_subsystems", None)
    try:
        if it is None:
            from engine.appc.combat import _iter_subsystems as it_fn
            subs = it_fn(ship)
        else:
            subs = it()
        subs = list(subs or [])
    except Exception:  # noqa: BLE001 - a target with no subsystems (a planet)
        return []
    out = []
    for sub in subs:
        if isinstance(sub, TGObject) and not implements(sub, "GetPosition"):
            # Not a subsystem (only a test plants one: a ship in a
            # subsystem slot): no mount. TGObject's catch-all used to make
            # it a "mount" at stub coordinates; Stage 4d skips it, as the
            # docstring always said (our design).
            continue
        try:
            get = sub.GetPosition
        except AttributeError:
            continue
        except Exception:  # noqa: BLE001 - hasattr would raise it too
            if keep_raising:
                out.append((sub, None))
            continue
        try:
            pos = get()
        except Exception:  # noqa: BLE001 - not a mounted subsystem
            if keep_raising:
                out.append((sub, None))
            continue
        try:
            out.append((sub, (pos.GetX(), pos.GetY(), pos.GetZ())))
        except Exception:  # noqa: BLE001 - not a mounted subsystem
            continue
    return out


def authored_mount_subsystem(ship, point, eps=1e-5):
    """The subsystem whose authored mount is body-frame `point`, or None.

    How `subsystems.target_offset_world` tells a subsystem LOCK's offset (the
    SDK's `SetTargetOffset(pSubsystem.GetPosition())`, the AI's
    `GetPositionTG()` -- an authored point, posed with its part) from an
    arbitrary one (a Manual Aim pick, a random point on the model -- a
    plain body point). Aiming then poses only a point that is bit for bit
    the mount's own (M8.5)."""
    for _sub, mount in _mounted_subsystems(ship):
        if (abs(mount[0] - point[0]) <= eps and abs(mount[1] - point[1]) <= eps
                and abs(mount[2] - point[2]) <= eps):
            return _sub
    return None


def is_authored_mount(ship, point, eps=1e-5) -> bool:
    """Is body-frame `point` one of `ship`'s authored subsystem mounts?"""
    return authored_mount_subsystem(ship, point, eps) is not None


def _destroy_subsystems_on_part(ship, part_name, iid=None) -> list:
    """Destroy every subsystem whose mount lies on `part_name`, and return
    them.

    Mirrors `hull_breakup._destroy_subsystems_inside`: condition straight to
    zero through the normal subsystem-damage path, so the usual events fire. A
    disruptor cannon that has physically left the ship cannot keep firing.

    The returned list is what `sever` uses to silence particle emitters
    attached to those subsystems. Cast LIGHT needs no such step — emitter
    intensity is gated on the parent's glow state, which the zero condition
    already flips to DESTROYED.
    """
    leaf = articulation.leaf_for(ship)
    killed = []
    from engine.appc import physical_parents   # lazy: it imports us lazily too
    for sub, point in _mounted_subsystems(ship):
        if physical_parents.part_for_property(
                leaf, physical_parents.property_of(sub), point,
                iid) != part_name:
            continue
        try:
            sub.SetCondition(0.0)
            killed.append(sub)
        except Exception as _e:  # noqa: BLE001
            dev_mode.log_swallowed("severed part subsystem destroy", _e)
    return killed


def reset_ship(ship) -> None:
    """Forget a ship's part damage and detachments (mission swap / respawn)."""
    _announced.pop((id(ship), None), None)
    for key in [k for k in _announced if k[0] == id(ship)]:
        _announced.pop(key, None)
    for attr in ("_part_damage", "_parts_detached"):
        try:
            setattr(ship, attr, None)
        except Exception:  # noqa: BLE001
            pass
    from engine.appc import hull_bounds
    hull_bounds.push_native_pieces(ship)        # severed pieces return
    native_combat.push_posed_parts(ship)        # the table's detached bits
    native_combat.push_art_detached(ship)
