"""Per-frame collision detection + response for ships and space bodies.

A sphere-overlap contact (per hull piece where both sides have them), KE
impact damage (A) and a mass-weighted impulse into a decaying per-object
knockback overlay (B). No rigid-body physics engine -- the kinematic
integrators are untouched; the overlay is applied and decayed once per
render frame for every collidable.

The stage is NATIVE (``tick_collisions`` -> engine/appc/native_collisions.py
-> native/src/combat/src/collision_step.cc and native/src/host/
collision_stops.h). The Python pair loop (``resolve_collisions`` /
``_respond_pair`` and their helpers) was deleted by T20 slice 20-J (spec §10
ruling 23 "Delete it"); a case the native step cannot decide is a counted
refusal. Its pair geometry's answers are recorded test vectors
(tests/fixtures/collision_geometry_vectors.json.gz). What stays here: the
tuning constants
(the native step's table, native_collisions.constants), the snapshot body,
radii, bubble and hull trace (scenery contacts, combat, debris chunks and
the C twins' differential read them), the SDK event posts the C stop loop
calls back by name, and the stage's entry.

Spec: docs/superpowers/specs/2026-06-11-collision-response-design.md
"""
import math
from dataclasses import dataclass

import _dauntless_host as _h

from engine.appc import collision_state
from engine.appc.math import TGPoint3
from engine.systems.frames import shifted as _shifted
from engine.appc.warp_state import is_ship_warping

# -- Tuning constants (single home; see spec §9) --
COLLISION_RESTITUTION = 0.2      # bounciness e; mostly inelastic crunch
COLLISION_DAMAGE_COEFF = 5.0     # KE -> hull-damage-points; calibrated against
                                 # Galaxy (mass 120, hull 15000, impulse 6.3 GU/s):
                                 # full-impulse planet ram ~79% hull (near-fatal),
                                 # head-on both-full ram >100% (kill), dock-bump
                                 # trivial. Tune in-engine by feel. See spec §9.
COLLISION_DECAY_TAU = 0.5        # collision-velocity overlay decay time constant (s)
COLLISION_FALLBACK_MASS = 1.0e4  # nominal mass for a ship reporting GetMass()==0
COLLISION_GRIND_COEFF = 2.5      # sustained-contact (abrasion) damage, in hull
                                 # points per (reduced-mass unit x GU of slip).
                                 # Calibrated so a Galaxy-class pair (mu = 60)
                                 # grinding at 0.5 GU/s of contact slip crosses
                                 # scenegraph::kHullCarveStrengthIso (150 --
                                 # the first visible hole) after ~2 s, and a
                                 # docking nudge at 0.05 GU/s takes ~20 s to do
                                 # the same. Distinct from COLLISION_DAMAGE_
                                 # COEFF because this is a work RATE (linear in
                                 # slip speed, scaled by dt), not the quadratic
                                 # kinetic energy of an impact.
kGrindMinDamageRate = 1.0        # hull pts/s: a grind whose damage / dt is
                                 # below this applies NOTHING (no apply_hit, so
                                 # no hit VFX, smoke, decal or carve). Kills the
                                 # float-noise grinds (~1e-10 pts/s) a rock
                                 # breakup's overlapping pieces produced every
                                 # frame (3,520 hit-VFX spawns in 10 s, live
                                 # test 2026-10-01). A RATE, not a per-call
                                 # amount: tick_collisions runs per render
                                 # frame, and a per-call cutoff would drop the
                                 # calibrated grinds above (0.52/frame at
                                 # 144 Hz) and the docking nudge (7.5 pts/s).
                                 # Mass-dependent (damage scales with reduced
                                 # mass): low-mass bodies' slow slips fall under.
COLLISION_RADIUS_SCALE = 0.8     # effective collision boundary as a fraction of
                                 # rA+rB: objects close 20% of the bounding-
                                 # sphere gap before a hit registers, compensating
                                 # for hulls sitting well inside their generous
                                 # bounding spheres (e.g. Galaxy saucer+nacelles)

# Scuff decal size band (GU). The decal radius is the contact chord
# sqrt(2 * R_small * pen) clamped to this band; it is VISUAL ONLY and never
# feeds apply_hit's splash radius (which sets the subsystem catchment).
# Spec: docs/superpowers/specs/2026-09-20-collision-scuff-normal-decals-design.md §3
# Band tightened after the 2026-09-20 live pass: [0.5, 4.0] read as a stamp
# bigger than a saucer (a Galaxy is ~±1.8 GU long) and, since ship-piece
# contacts chord to ~0.1-0.3 GU, the old minimum clamped every real hit UP.
SCUFF_RADIUS_MIN_GU = 0.1
SCUFF_RADIUS_MAX_GU = 0.5


def scuff_radius_gu(r_small: float, pen: float) -> float:
    """Chord of two overlapping spheres, from the smaller radius and the
    overlap depth, clamped to [SCUFF_RADIUS_MIN_GU, SCUFF_RADIUS_MAX_GU]."""
    chord = math.sqrt(max(0.0, 2.0 * r_small * pen))
    return min(SCUFF_RADIUS_MAX_GU, max(SCUFF_RADIUS_MIN_GU, chord))


# How far OUTSIDE a ship's contact boundary the hull trace starts (GU). Piece
# spheres sit at most a fraction of a GU outside the true hull, so 1 GU is
# safely clear of the mesh while staying far inside the other ship's reach.
SCUFF_TRACE_STANDOFF_GU = 1.0


def _trace_own_hull(ship_instances, body: "_Body", boundary, n_out, reach: float):
    """Refine a collision contact onto `body`'s OWN mesh. Returns (point, normal).

    `boundary` is this body's contact-boundary point facing the other ship
    (its piece surface, within piece slack of the real hull) and `n_out` the
    unit contact normal pointing OUT of this body. The ray starts
    SCUFF_TRACE_STANDOFF_GU outside the boundary and runs back INTO the body
    for `reach`, so it crosses the hull where the pieces actually touch.

    Live 2026-09-21: the trace used to start at the OTHER ship's body centre
    along the piece normal. A wing-tip-vs-saucer contact then traced from the
    warbird's centre, hundreds of model units from that wing, missed, and fell
    through to _resolve_hit_point's whole-body sphere entry -- ~1 GU off the
    hull on a 2x-inflated root sphere -- so a ship-sized scuff touched no
    fragment. A miss now anchors at the boundary itself (sphere_fallback off).
    """
    from engine.appc.combat import _resolve_hit_point
    s = SCUFF_TRACE_STANDOFF_GU
    origin = TGPoint3(boundary.x + n_out.x * s,
                      boundary.y + n_out.y * s,
                      boundary.z + n_out.z * s)
    into = TGPoint3(-n_out.x, -n_out.y, -n_out.z)
    pt, mesh_n = _resolve_hit_point(ship_instances, body.obj, origin, into,
                                    s + reach, boundary, sphere_fallback=False)
    return pt, (mesh_n if mesh_n is not None else n_out)


def world_radius(obj) -> float:
    """An object's bounding radius as DRAWN, in GU.

    For an ObjectClass this IS GetRadius(), which is the base radius times
    the guarded scale (a non-positive or non-finite scale counts as 1) -- the
    same quantity every ship and planet draws at (_ship_world_matrix /
    _apply_live_world_transform). E1M2 scales its asteroids 3-8.5x, so a raw
    base-radius collision let the player fly most of the way into a rock.
    An object that overrides GetRadius (a ProximityCheck's trigger radius) is
    honoured.

    A DebrisChunk is the exception: its GetRadius() is already its world size,
    and its GetScale() is the render scale of a SHARED model, not a size
    factor. Other duck-typed objects get radius x scale, the scale read
    through the class (a BC method we have not implemented is a truthy
    explicit stub; Stage 4d), with the same guard."""
    from engine.appc.debris_chunk import DebrisChunk
    from engine.appc.objects import ObjectClass
    if isinstance(obj, ObjectClass):
        return float(obj.GetRadius())
    r = float(obj.GetRadius())
    if isinstance(obj, DebrisChunk):
        return r
    fn = getattr(type(obj), "GetScale", None)
    if fn is None:
        return r
    try:
        s = float(fn(obj))
    except (TypeError, ValueError):
        return r
    return r * s if s > 0.0 and math.isfinite(s) else r


def _boundary_shrink(obj) -> float:
    """COLLISION_RADIUS_SCALE for anything shaped like a ship -- its hull sits
    well inside the bounding sphere -- and 1.0 for a rock, whose sphere IS
    its surface (rock-class final review)."""
    from engine.rocks.rock import is_rock
    return 1.0 if is_rock(obj) else COLLISION_RADIUS_SCALE


def contact_radius(obj) -> float:
    """The radius a collision actually registers at: world_radius x the
    object's boundary shrink. What the collision step's sphere test reads."""
    return world_radius(obj) * _boundary_shrink(obj)


@dataclass
class _Body:
    obj: object
    center: TGPoint3
    radius: float        # world_radius: the drawn radius. The
                         # broadphase buckets on this (never smaller than
                         # the contact radius, so it stays conservative).
    inv_mass: float
    is_movable: bool
    velocity: TGPoint3   # world thrust velocity + current overlay
    angular: TGPoint3    # WORLD-frame angular velocity (rad/s); zero for
                         # immovables. Body-frame at rest in ShipClass -- see
                         # _resolve_body for the rotation into world space.
    shrink: float = COLLISION_RADIUS_SCALE   # see _boundary_shrink

    @property
    def contact(self) -> float:
        """The contact radius: radius x shrink."""
        return self.radius * self.shrink


# b_offset for a pair in ONE set: B is already in A's coordinates.
_NO_OFFSET = (0.0, 0.0, 0.0)


# A pair across two regions of one star system (system-frames spec §1) is
# compared in A's set-local coordinates: B's positions are read with sign=+1
# (B-local -> A-local, frames.offset_between's convention), and a point handed
# back to B's own side -- a ray trace against B's mesh, a hit point on B's
# hull, A's location queried against B's pieces -- with sign=-1. A zero offset
# returns the point itself, so a same-set pair runs exactly today's arithmetic.
# The helper is frames.shifted, imported above as _shifted.


def _overlay_vec(obj):
    """Read-only: the object's collision overlay, or None if never collided.

    The overlay is owned by collision_state (a mirror-row field, or the
    chunk's store entry); it is not an instance attribute, so a write to
    __dict__ is never seen. Go through collision_state.
    """
    return collision_state.overlay(obj)


def _collisions_enabled(obj):
    """Whether this object takes part in collision resolution.

    Two independent gates, which COMPOSE (neither overrides the other):

    1. The SDK's per-object DamageableObject.SetCollisionsOn flag; default True.
       Read through collision_state.collisions_on, which owns the flag
       (default True, also for objects that never had it set, e.g. Planet).

    2. Engine warp suppression: a ship in warp is non-collidable. Our flythrough
       flies the ship through populated sets at 100x max speed, where a contact
       is instantly lethal (_ke_damage is quadratic in closing speed) and the
       sphere broadphase can tunnel clean through a hull. BC never had this
       problem — it teleports the warping ship into an isolated warp set — so
       suppression restores BC's outcome, not a new behaviour.
       warp_state.is_ship_warping is isinstance(ShipClass)-guarded: do not
       inline it as a getattr probe, or every planet becomes non-collidable.
    """
    if not collision_state.collisions_on(obj):
        return False
    return not is_ship_warping(obj)


def _resolve_body(obj, position: TGPoint3 = None) -> "_Body":
    """Snapshot an object into a _Body. Ships are movable (inverse mass from
    GetMass, fallback when zero); planets/moons/suns are immovable. Velocity
    is the world thrust velocity plus any active collision overlay.

    `position`, when given, is a pre-fetched world location. Defaults to
    obj.GetWorldLocation()."""
    from engine.appc.ships import ShipClass
    from engine.appc.debris_chunk import DebrisChunk
    center = position if position is not None else obj.GetWorldLocation()
    radius = world_radius(obj)
    if isinstance(obj, (ShipClass, DebrisChunk)) and not obj.IsImmobile():
        m = obj.GetMass()
        if m <= 0.0:
            m = COLLISION_FALLBACK_MASS
        inv_mass = 1.0 / m
        movable = True
        v = obj.GetVelocity()
        # Contact-point velocity is v_cm + omega x r, and omega was missing
        # entirely: a ship spinning against another hull reported (0, 0, 0)
        # and never registered a collision at all. `_current_angular_velocity`
        # is BODY frame -- kernel M's rotation integration post-multiplies the
        # delta (R . D), per CLAUDE.md's rotation convention -- so it has to be
        # rotated into world space before it can be crossed with a world-space
        # contact arm. A ship's is its native record's (T20 slice 20-M2:
        # motion_body_rate, None when unset); a DebrisChunk's is its own
        # native record's (C runtime phase 2 Task 12).
        if isinstance(obj, DebrisChunk):
            ang = _h.chunk_row(obj)[3]
        else:
            ang = _h.motion_body_rate(obj)
        cav = None if ang is None else TGPoint3(*ang)
        if cav is not None and (cav.x or cav.y or cav.z):
            w = TGPoint3(cav.x, cav.y, cav.z)
            w.MultMatrixLeft(obj.GetWorldRotation())
        else:
            w = TGPoint3(0.0, 0.0, 0.0)
    else:
        # Planets/moons/suns AND immobile ships (SetStatic / SetStationary):
        # fixed anchors. inv_mass 0 + zero velocity means the mover takes the
        # full de-penetration and impulse, exactly as it does against a planet.
        inv_mass = 0.0
        movable = False
        v = TGPoint3(0.0, 0.0, 0.0)
        w = TGPoint3(0.0, 0.0, 0.0)
    cv = _overlay_vec(obj)
    if cv is not None:
        v = v + cv
    return _Body(obj, center, radius, inv_mass, movable, v, w,
                 _boundary_shrink(obj))


def _ke_damage(inv_sum: float, v_rel: float) -> float:
    """KE-of-closing-speed damage: COEFF * 0.5 * mu * v_rel**2, mu = 1/inv_sum.

    Precondition: inv_sum > 0 (at least one body must be movable). The
    native step refuses a NaN sum and skips two immovables before this
    arithmetic (collision_step.cc).
    """
    assert inv_sum > 0.0, "inv_sum must be > 0; two immovable bodies cannot collide"
    mu = 1.0 / inv_sum
    return COLLISION_DAMAGE_COEFF * 0.5 * mu * v_rel * v_rel


# Rocks vs raised shields (rock-class spec, "Rocks vs shields"): a rock
# meeting a non-rock ship whose shields are up meets the ship's shield BUBBLE
# -- the ellipsoid shield_bubble_entry detonates torpedoes on -- and the
# ship's share of the damage cascades through the facing. Ship<->ship ramming
# keeps bypassing shields (confirmed for ships, commit 4d999a50).
_BUBBLE_MISS = object()   # shield regime, rock not touching the bubble


def _closest_on_ellipsoid(e, y):
    """Closest point on the axis-aligned ellipsoid with semi-axes `e` to a
    point `y` OUTSIDE it (both relative to the centre).

    The closest point x satisfies x_i = e_i^2 y_i / (e_i^2 + t) for the
    unique t > 0 with sum (e_i y_i / (e_i^2 + t))^2 = 1 (Lagrange condition:
    y - x parallel to the surface normal). That sum falls monotonically from
    > 1 at t = 0 (y is outside) to < 1 at t = e_max |y|, so bisection on
    [0, e_max |y|] converges to it."""
    hi = max(e) * math.sqrt(y[0] * y[0] + y[1] * y[1] + y[2] * y[2])
    lo = 0.0
    for _ in range(64):
        t = 0.5 * (lo + hi)
        # Plain left-to-right adds from 0, not sum(): sum() is compensated
        # (Neumaier) from Python 3.12, which the C++ twin does not emulate.
        f = 0
        for i in range(3):
            f = f + (e[i] * y[i] / (e[i] * e[i] + t)) ** 2
        if f > 1.0:
            lo = t
        else:
            hi = t
    t = 0.5 * (lo + hi)
    return tuple(e[i] * e[i] * y[i] / (e[i] * e[i] + t) for i in range(3))


def _bubble_contact(ship: "_Body", rock: "_Body"):
    """Rock sphere vs the ship's shield bubble, in the pair's (A) frame.

    Returns None for "use the hull contact" -- no cached hull box (no bubble
    geometry, as shield_bubble_entry), or the rock's centre already inside
    the bubble (it arrived while the shields were down; a weapon fired from
    inside the bubble meets the hull too). _BUBBLE_MISS when outside and not
    touching. Else (point, normal, pen): the closest bubble point, the
    bubble's outward surface normal there (ship -> rock), and the rock's
    penetration past the bubble -- exact, not an inflated-ellipsoid
    approximation (the offset surface of an ellipsoid is not an ellipsoid)."""
    from engine.appc.combat import _hull_box_for, SHIELD_ELLIPSOID_AXIS_SCALE
    box = _hull_box_for(ship.obj)
    if box is None:
        return None
    (cx, cy, cz), half = box
    e = tuple(h * SHIELD_ELLIPSOID_AXIS_SCALE for h in half)
    R = ship.obj.GetWorldRotation()
    cols = (R.GetCol(0), R.GetCol(1), R.GetCol(2))
    dx = rock.center.x - ship.center.x
    dy = rock.center.y - ship.center.y
    dz = rock.center.z - ship.center.z
    # World -> body (project on R's columns), relative to the bubble centre.
    y = tuple(dx * c.x + dy * c.y + dz * c.z for c in cols)
    y = (y[0] - cx, y[1] - cy, y[2] - cz)
    if (y[0] / e[0]) ** 2 + (y[1] / e[1]) ** 2 + (y[2] / e[2]) ** 2 <= 1.0:
        return None
    r = rock.contact
    if math.sqrt(y[0] * y[0] + y[1] * y[1] + y[2] * y[2]) >= max(e) + r:
        return _BUBBLE_MISS          # bubble lies inside the e_max sphere
    x = _closest_on_ellipsoid(e, y)
    v = (y[0] - x[0], y[1] - x[1], y[2] - x[2])
    d = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if d >= r:
        return _BUBBLE_MISS
    if d > 1e-12:
        n = (v[0] / d, v[1] / d, v[2] / d)
    else:                            # centre on the surface: gradient
        g = (x[0] / e[0] ** 2, x[1] / e[1] ** 2, x[2] / e[2] ** 2)
        gl = math.sqrt(g[0] * g[0] + g[1] * g[1] + g[2] * g[2])
        n = (g[0] / gl, g[1] / gl, g[2] / gl)
    # Body -> world: v_world = R . v_body.
    def to_world(p):
        return (p[0] * cols[0].x + p[1] * cols[1].x + p[2] * cols[2].x,
                p[0] * cols[0].y + p[1] * cols[1].y + p[2] * cols[2].y,
                p[0] * cols[0].z + p[1] * cols[1].z + p[2] * cols[2].z)
    pw = to_world((x[0] + cx, x[1] + cy, x[2] + cz))
    nw = to_world(n)
    point = TGPoint3(ship.center.x + pw[0], ship.center.y + pw[1],
                     ship.center.z + pw[2])
    return point, nw, r - d


def _emit_object_collision(obj_a, obj_b, contact, force,
                           b_offset=_NO_OFFSET) -> None:
    """Post ET_OBJECT_COLLISION — one event per object, source/destination
    swapped.

    That pairing is SDK ground truth, not a guess: MissionLib.py:3906 states
    "Only need to check either the source or the destination, since there's an
    event sent for each", and FriendlyFireCollisionHandler reads
    GetDestination() as the ship that collided and GetSource() as what it hit.
    A single event would silently work for whichever object happened to be the
    destination and never fire for the other.

    `force` is the impulse magnitude (GetCollisionForce; the reference records
    it as the magnitude of a vector). Points: the narrow phase resolves a pair
    down to one deepest contact, so there is exactly one point today — the
    event applies BC's two-most-separated reduction on whatever it is given, so
    this stays correct if that ever yields a real manifold.

    `contact` is in A's set-local frame. Each event's point is in its
    DESTINATION's own set-local coordinates -- Effects.CollisionEffect places
    an explosion at GetPoint(i) in the destination's GetContainingSet() -- so
    B's event gets the contact shifted back by `b_offset` (identity when zero,
    so a same-set pair posts the one contact to both).

    Posted BEFORE the impact damage (collision_stops.h). Raise-safe, like
    _emit_cloaked_collision: a failure here must not abort collision
    response, which has already mutated positions by this point and still
    has the damage to apply.
    """
    import App
    from engine import dev_mode
    for dest, source, point in ((obj_a, obj_b, contact),
                                (obj_b, obj_a, _shifted(contact, b_offset, -1.0))):
        try:
            evt = App.CollisionEvent_Create()
            evt.SetEventType(App.ET_OBJECT_COLLISION)
            evt.SetSource(source)
            evt.SetDestination(dest)
            evt.SetPoints([point])
            evt.SetCollisionForce(force)
            App.g_kEventManager.AddEvent(evt)
        except Exception as _e:
            dev_mode.log_swallowed("emit ET_OBJECT_COLLISION", _e)


def _emit_planet_collision(obj_a, obj_b) -> None:
    """Broadcast ET_PLANET_COLLISION when exactly one party is a Planet (moons
    and suns included: Sun subclasses Planet, and the collidable roster
    already treats both as the same immovable anchor). Source = the planet,
    destination = the object that struck it; ONE event per contact, on the
    same impact-only path as ET_OBJECT_COLLISION, so a resting grind is
    silent. Two planets never reach here (two immovables return early).

    Evidence is SDK usage only -- the stbc-reference MCP was unavailable:
    E1M2.PlanetCollision (E1M2.py:1308), the event's only SDK consumer, reads
    Planet_Cast(GetSource()) and ShipClass_Cast(GetDestination()). BC's own
    ShipClass::PlanetCollisionHandler (registered on this event in the
    decompile) is unreconstructed; we post the event, we do not model what
    that handler does. A DebrisChunk destination is safe: E1M2's
    ShipClass_Cast gives None and it returns. Raise-safe."""
    import App
    from engine.appc.planet import Planet
    from engine import dev_mode
    a_planet, b_planet = isinstance(obj_a, Planet), isinstance(obj_b, Planet)
    if a_planet == b_planet:
        return
    planet, other = (obj_a, obj_b) if a_planet else (obj_b, obj_a)
    try:
        evt = App.TGEvent_Create()
        evt.SetEventType(App.ET_PLANET_COLLISION)
        evt.SetSource(planet)
        evt.SetDestination(other)
        App.g_kEventManager.AddEvent(evt)
    except Exception as _e:
        dev_mode.log_swallowed("emit ET_PLANET_COLLISION", _e)


def _emit_cloaked_collision(obj_a, obj_b) -> None:
    """Broadcast ET_CLOAKED_COLLISION when either party to a collision is a
    cloaked or cloaking ship.  Raise-safe; the source is the cloaked ship."""
    import App
    for cloaked, other in ((obj_a, obj_b), (obj_b, obj_a)):
        # Resolve on the class: a stub (before Stage 4d, TGObject's
        # catch-all) returns truthy stubs, which made planets look cloaked (#6).
        getter = getattr(type(cloaked), "GetCloakingSubsystem", None)
        if getter is None:
            continue
        try:
            cloak = getter(cloaked)
        except Exception:
            continue
        if cloak is None or not cloak.IsTryingToCloak():
            continue
        try:
            evt = App.TGEvent_Create()
            evt.SetEventType(App.ET_CLOAKED_COLLISION)
            evt.SetSource(cloaked)
            evt.SetDestination(other)
            App.g_kEventManager.AddEvent(evt)
        except Exception:
            pass
        return  # one event per collision is enough


def tick_collisions(dt: float, ship_instances=None):
    """Per-frame entry point: consume overlays for every collidable, then
    detect + resolve all overlapping pairs. Returns the list of collision
    tuples. Call once per render frame after motion + player input have run.

    When the dev-only Disable Collisions toggle is active, existing knockback
    overlays still decay (above) but no new pair is detected or resolved, so
    impulse, de-penetration, and collision damage are all suppressed. An
    object with SetCollisionsOn(0) gets the same treatment individually: it is
    excluded from pair resolution but its existing overlay still plays out.

    Always the native step (engine/appc/native_collisions.py; native App
    layer Stage 1, no switch; its stops in C since Stage 11+12 Task C4,
    native/src/host/collision_stops.h). The contract is the collision
    vectors, tests/unit/test_collision_vectors.py (R2). There is no Python
    collision loop (T20 slice 20-J, spec §10 ruling 23: the whole-frame
    fallback and the ASK path are deleted): a roster entry with no mirror
    row, a body the snapshot cannot take and a pair the step cannot decide
    are each a counted refusal (native_collisions.refusals() / counts())."""
    from engine.appc import native_collisions
    return native_collisions.tick(dt, ship_instances)
