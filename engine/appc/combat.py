"""Combat geometry + the damage entry.

apply_hit is THE DAMAGE ENTRY (native: native_combat.apply_hit, damage.h;
C runtime phase 2 Task 12 deleted its Python body): shields face →
overlapping subsystems → hull, then the report (HIT_PRESENT, ET_WEAPON_HIT)
at the tick boundary so mission handlers (FriendlyFireHandler etc.) see the
hit. The geometry helpers here are the Python readers' (the HUD, collisions,
splash damage, Manual Aim).
"""
from engine.appc.math import TGPoint3
from engine.appc.events import WeaponHitEvent
from engine.core.ids import implements
from engine import host_io
import _dauntless_host as _host


def sphere_hit(point, center, radius: float) -> bool:
    """Point-in-sphere test using squared distance (no sqrt)."""
    dx = point.x - center.x
    dy = point.y - center.y
    dz = point.z - center.z
    r = float(radius)
    return (dx * dx + dy * dy + dz * dz) <= r * r


def ray_sphere_entry(origin, direction, max_dist: float,
                     center, radius: float):
    """Return the entry point of the ray (origin, unit `direction`) into
    the sphere (`center`, `radius`), or `None` if the ray's segment of
    length `max_dist` misses the sphere.

    If `origin` is already inside the sphere, returns `origin` (the
    "entry" degenerates to the start of the ray).
    """
    if radius <= 0.0:
        return None
    ox = origin.x - center.x
    oy = origin.y - center.y
    oz = origin.z - center.z
    b = ox * direction.x + oy * direction.y + oz * direction.z
    c = ox * ox + oy * oy + oz * oz - radius * radius
    if c <= 0.0:
        return origin
    if b >= 0.0:
        return None
    disc = b * b - c
    if disc < 0.0:
        return None
    t_enter = -b - disc ** 0.5
    if t_enter < 0.0 or t_enter > max_dist:
        return None
    return TGPoint3(
        origin.x + direction.x * t_enter,
        origin.y + direction.y * t_enter,
        origin.z + direction.z * t_enter,
    )


PHASER_DEFAULT_DAMAGE_RADIUS = 0.15
"""Fallback splash radius (game units) used only when neither hardpoint nor
payload defines a SetDamageRadiusFactor. Phaser hardpoints in stock SDK
always write 0.15 explicitly, so this default is reached only by
hand-authored weapons that forget to declare a radius.
"""


def weapon_splash_radius(hardpoint_weapon, payload_template) -> float:
    """Resolve R_hit per spec §3.2.

    hardpoint_weapon: WeaponProperty on the firing ship's hardpoint, or None.
    payload_template: projectile-type template (e.g. PhotonTorpedo), or None
                      for phasers / non-projectile weapons.

    Returns the splash radius in game units. Hardpoint DRF overrides payload
    DRF when both are set and non-zero; falls back to the phaser default
    (0.15 GU) when neither is available.
    """
    if hardpoint_weapon is not None and hasattr(hardpoint_weapon, "GetDamageRadiusFactor"):
        drf = hardpoint_weapon.GetDamageRadiusFactor()
        if drf > 0.0:
            return float(drf)
    if payload_template is not None and hasattr(payload_template, "GetDamageRadiusFactor"):
        drf = payload_template.GetDamageRadiusFactor()
        if drf > 0.0:
            return float(drf)
    return PHASER_DEFAULT_DAMAGE_RADIUS


def _resolve_hit_point(ship_instances, ship,
                       ray_origin, ray_direction,
                       max_dist: float, fallback_point,
                       sphere_fallback: bool = True):
    """Three-tier hit-point fallback. Returns ``(point, normal)``.

    ``normal`` is a unit ``TGPoint3`` only when the mesh trace
    succeeded; sphere-entry and fallback paths return ``normal=None``.

    Tiers:
    1. Mesh trace via ``host_io.ray_trace_mesh`` (requires a renderer
       InstanceId for this ship). Returns the surface point and the
       surface normal.
    2. Bounding-sphere entry. No normal available. Skipped when
       ``sphere_fallback`` is False: collisions pass a piece-boundary
       ``fallback_point`` that is far closer to the hull than the
       ~2x-inflated whole-body sphere (collisions._trace_own_hull).
    3. ``fallback_point`` passed by the caller (torpedo position or
       phaser target_pos). No normal.
    """
    if ray_direction is None:
        return fallback_point, None
    iid = ship_instances.get(ship) if ship_instances is not None else None
    if iid is None:
        return fallback_point, None
    # The ray is in the ship's own set coordinates; the mesh query speaks the
    # renderer's (view) coordinates. Move in, and move the hit back out, so
    # the point handed on is in the ship's own set (Plan 2's rule).
    from engine.systems import frames
    to_view = frames.view_offset(frames.containing_set(ship))
    o = frames.shifted(ray_origin, to_view)
    try:
        result = host_io.ray_trace_mesh(
            iid,
            (o.x, o.y, o.z),
            (ray_direction.x, ray_direction.y, ray_direction.z),
            max_dist,
        )
    except Exception:
        # Native trace errors must not kill a combat tick; degrade to sphere entry.
        result = None
    if result is not None:
        (px, py, pz), (nx, ny, nz), _t = result
        return (frames.shifted(TGPoint3(px, py, pz), to_view, -1.0),
                TGPoint3(nx, ny, nz))
    if not sphere_fallback:
        return fallback_point, None
    center = ship.GetWorldLocation()
    # The sphere as drawn: GetRadius(), already scaled (collisions.world_radius).
    from engine.appc.collisions import world_radius
    radius = world_radius(ship) if hasattr(ship, "GetRadius") else 0.0
    entry = ray_sphere_entry(ray_origin, ray_direction, max_dist,
                             center, radius)
    if entry is not None:
        return entry, None
    return fallback_point, None


def _body_frame_delta(ship, hit_point):
    """Convert ``hit_point - ship.GetWorldLocation()`` into the ship's
    body frame using the column-vector convention from CLAUDE.md.

    ``R = ship.GetWorldRotation()`` stores body axes as columns. To
    express ``delta_world`` in body coordinates we project onto each
    column: ``dx_body = dot(delta_world, R.GetCol(i))``. Equivalent to
    ``R.transpose() * delta_world`` for orthonormal R.

    Returns ``(dx, dy, dz)`` floats. If ``ship`` has no
    ``GetWorldRotation`` method (legacy test fakes), treats R as
    identity so body == world.
    """
    ship_pos = ship.GetWorldLocation()
    dx_w = hit_point.x - ship_pos.x
    dy_w = hit_point.y - ship_pos.y
    dz_w = hit_point.z - ship_pos.z
    if not hasattr(ship, "GetWorldRotation"):
        return (dx_w, dy_w, dz_w)
    R = ship.GetWorldRotation()
    cx = R.GetCol(0)
    cy = R.GetCol(1)
    cz = R.GetCol(2)
    return (
        dx_w * cx.x + dy_w * cx.y + dz_w * cx.z,
        dx_w * cy.x + dy_w * cy.y + dz_w * cy.z,
        dx_w * cz.x + dy_w * cz.y + dz_w * cz.z,
    )


def _subsystem_world_position(ship, subsystem):
    """Return the world-space position of `subsystem` on `ship` -- the
    splash catchment centre.

    Delegates to `subsystems.subsystem_world_position`, the one mount
    formula. This used to be a private copy of it, and when articulation
    taught the shared one to follow a moving part the copy was missed: with
    a Bird of Prey's wings up a wingtip cannon's catchment stayed ~0.9 ship
    units away at its rest mount, against a hit point taken off the POSED
    hull, so a direct hit on the drawn gun reached nothing.
    """
    from engine.appc.subsystems import subsystem_world_position
    return subsystem_world_position(subsystem, ship)


def _splash_weight(r_sub: float, r_hit: float, d: float) -> float:
    """Linear falloff weight for splash damage attribution.

    `r_sub`  — subsystem catchment radius
    `r_hit`  — weapon splash radius
    `d`      — distance from impact point to subsystem world position

    Returns 1.0 when the impact is inside (or on the surface of) the
    subsystem sphere, decays linearly to 0 at the combined-sphere edge,
    and is exactly 0 at or beyond. A zero `r_hit` degenerate weapon
    returns 0.0 with no division by zero.
    """
    if r_hit <= 0.0:
        return 0.0
    raw = (r_sub + r_hit - d) / r_hit
    if raw <= 0.0:
        return 0.0
    if raw >= 1.0:
        return 1.0
    return raw


#: THE SUBSYSTEM WALK: every leaf subsystem of a ship, the hull excluded --
#: each top-level subsystem (GetSubsystems) followed by its children; none
#: for a TGObject whose class does not implement GetSubsystems (a plain
#: DamageableObject, a planet). C since C runtime phase 2 Task 12
#: (native/src/host/subsystems_native.h iter_subsystems), a list.
_iter_subsystems = _host.combat_iter_subsystems


def _hull_box_for(ship):
    """The ship's cached hull box as ``(centre, half_extents)`` in the body
    frame at the ship's CURRENT scale, or ``None``.

    ``ship._shield_hull_box`` is written at spawn by the host loop's realize
    step from the renderer's ``model_aabb`` (see
    ``engine/host_loop.py`` ↦ ``_cache_shield_hull_box``), in world units at
    ``GetScale() == 1``. The per-frame ``GetScale()`` multiplier is applied
    here so a rescaled ship (DockWithStarbase, asteroid systems) keeps its
    centre offset in step with the instance matrix.

    Returns ``None`` for anything malformed or degenerate so the caller
    degrades to the raw-axis rule instead of raising inside a combat tick.
    ``_``-prefixed names raise ``AttributeError`` on the ``TGObject`` stub
    path (see ``engine/core/ids.py``), so ``getattr(..., None)`` is safe.
    """
    box = getattr(ship, "_shield_hull_box", None)
    try:
        centre, half = box
        cx, cy, cz = (float(v) for v in centre)
        hx, hy, hz = (float(v) for v in half)
    except (TypeError, ValueError):
        return None
    if hx <= 0.0 or hy <= 0.0 or hz <= 0.0:
        return None
    try:
        scale = float(ship.GetScale())
    except (AttributeError, TypeError, ValueError):
        scale = 1.0
    if scale <= 0.0:
        scale = 1.0
    return ((cx * scale, cy * scale, cz * scale),
            (hx * scale, hy * scale, hz * scale))


def shields_block(ship) -> bool:
    """True when ``ship``'s shield generator would absorb a weapon hit now.

    The Python half of "the shot met the bubble": :func:`apply_hit` uses it
    to decide whether the facing takes the damage. The drawn beam's half is
    its C++ twin: ``beam_geometry::shields_block`` (native/src/combat/src/
    beam_geometry.cc, the K2 kernel's and the beam feed's for a ShipClass)
    and ``feed_shields_block`` in beam_feed.cc, which answers a target whose
    ``GetShields`` is TGObject's stub as this function does through the
    ``_Stub``'s truthiness (HasShields/IsOn truthy, then IsDisabled truthy:
    False). Change both, or the visible beam contradicts where the damage
    went.

    Covers generator presence, power (``IsOn``), disabled/destroyed, the
    cloak-transition window, and the disable-NPC-shields dev cheat. It does NOT
    cover the per-hit ``bypass_shields`` primitive (collisions, AddDamage,
    explosions) — that is the caller's to apply — and it does not look at
    per-facing charge, since a facing can be empty while the generator is up.
    """
    import engine.dev_combat_cheats as _cheats
    import App

    # implements, not hasattr: an object with no GetShields of its own (a
    # planet, a plain DamageableObject) has no generator. TGObject's
    # catch-all used to answer a stub chain here that also ended in False
    # (its IsDisabled stub is truthy); Stage 4d R1 keeps that answer.
    shields = ship.GetShields() if implements(ship, "GetShields") else None
    if shields is None:
        return False
    # Unshielded hulls (asteroids, debris, most props) still get a
    # ShieldSubsystem so SDK code can chain GetShields() without null-guarding
    # — but every face declares MaxShields 0. Without this check they read as
    # shielded now that the generator defaults on, and the beam renderer would
    # stop the beam at a bubble the object does not have. Same predicate the
    # target list uses to suppress the shield bar.
    if not bool(getattr(shields, "HasShields", lambda: 1)()):
        return False
    if not bool(getattr(shields, "IsOn", lambda: 1)()):
        return False
    if bool(getattr(shields, "IsDisabled", lambda: 0)()):
        return False
    if bool(getattr(shields, "IsDestroyed", lambda: 0)()):
        return False
    if cloak_shields_suspended(ship):
        return False
    if _cheats.disable_npc_shields_active():
        try:
            game = App.Game_GetCurrentGame() if hasattr(App, "Game_GetCurrentGame") else None
            player = game.GetPlayer() if game is not None and hasattr(game, "GetPlayer") else None
        except Exception:
            player = None
        if player is None or ship is not player:
            return False
    return True


SHIELD_ELLIPSOID_AXIS_SCALE = 3.0 ** 0.5
"""Bubble semi-axis ÷ hull AABB half-extent.

BC's ``ComputeShieldEllipsoid`` (``0x005ABAC0``) multiplies the model bound's
half-extents by √3 — the minimal factor that puts every corner of the box on
the ellipsoid, so the hull is inside by construction. Mirrors
``kShieldEllipsoidAxisScale`` in ``native/src/renderer/include/renderer/
shield_state.h``, which sizes the rendered bubble; keep the two in step or the
beam will stop somewhere the splash is not.
"""


def shield_bubble_entry(ship, ray_origin, ray_direction, max_dist: float):
    """World-space point where the segment enters ``ship``'s shield bubble, or
    ``None``.

    Mirrors ``ShipClass::TestHit`` (stbc_reference
    ``spec/ShieldFacingDamage.md`` §2.3 steps 4-6): take the segment into the
    ship's body frame, subtract the ellipsoid centre offset, divide
    component-wise by the semi-axes — which maps the ellipsoid onto the unit
    sphere — and intersect there. The near intersection is rescaled by the
    semi-axes and rotated back out to world space.

    ``None`` means "no bubble to stop this shot", and every caller degrades to
    the hull path on it. Four ways to get it, all deliberate:

    * the ship has no cached hull box (headless, not yet realized, test fakes);
    * the segment misses the ellipsoid entirely;
    * the segment is too short to reach it;
    * the origin is already INSIDE the bubble — BC runs the hull test first in
      that case (§2.3 step 5), and a point-blank shooter inside the bubble has
      no entry point to report.

    Does NOT consider shield charge. Callers that need "would a facing actually
    stop this" pair it with :func:`shields_block`.
    """
    if ray_direction is None:
        return None
    box = _hull_box_for(ship)
    if box is None:
        return None
    (cx, cy, cz), (hx, hy, hz) = box
    ax = hx * SHIELD_ELLIPSOID_AXIS_SCALE
    ay = hy * SHIELD_ELLIPSOID_AXIS_SCALE
    az = hz * SHIELD_ELLIPSOID_AXIS_SCALE

    # Body frame, relative to the ellipsoid centre, then onto the unit sphere.
    ox, oy, oz = _body_frame_delta(ship, ray_origin)
    o = ((ox - cx) / ax, (oy - cy) / ay, (oz - cz) / az)

    # The direction transforms the same way, but the component-wise divide is
    # anisotropic so it does not stay unit length. Renormalise, and carry the
    # shrink factor into max_dist so the segment's reach is preserved.
    if hasattr(ship, "GetWorldRotation"):
        R = ship.GetWorldRotation()
        col = (R.GetCol(0), R.GetCol(1), R.GetCol(2))
        db = tuple(ray_direction.x * c.x + ray_direction.y * c.y
                   + ray_direction.z * c.z for c in col)
    else:
        db = (ray_direction.x, ray_direction.y, ray_direction.z)
    d = (db[0] / ax, db[1] / ay, db[2] / az)
    d_len = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) ** 0.5
    if d_len < 1e-12:
        return None
    d = (d[0] / d_len, d[1] / d_len, d[2] / d_len)

    # Unit sphere at the origin.
    b = o[0] * d[0] + o[1] * d[1] + o[2] * d[2]
    c = o[0] * o[0] + o[1] * o[1] + o[2] * o[2] - 1.0
    if c <= 0.0:
        return None                      # origin inside the bubble
    if b >= 0.0:
        return None                      # pointing away
    disc = b * b - c
    if disc < 0.0:
        return None                      # misses
    t = -b - disc ** 0.5
    if t < 0.0 or t > float(max_dist) * d_len:
        return None                      # behind, or beyond the segment

    # Back out: unit sphere -> ellipsoid -> body -> world.
    px = (o[0] + d[0] * t) * ax + cx
    py = (o[1] + d[1] * t) * ay + cy
    pz = (o[2] + d[2] * t) * az + cz
    p = TGPoint3(px, py, pz)
    if hasattr(ship, "GetWorldRotation"):
        p.MultMatrixLeft(ship.GetWorldRotation())
    ship_pos = ship.GetWorldLocation()
    p.x += ship_pos.x
    p.y += ship_pos.y
    p.z += ship_pos.z
    return p


def _shield_face_from_hit_point(ship, hit_point) -> int:
    """Hull-box dominant-axis selection via :func:`_body_frame_delta`.

    Face indices follow the ``ShieldSubsystem`` class constants:
    FRONT/REAR ↔ ±body-Y, TOP/BOTTOM ↔ ±body-Z, LEFT/RIGHT ↔ ∓body-X,
    per CLAUDE.md's column-vector rotation convention
    (``R.GetCol(0)`` = ship-right, ``R.GetCol(1)`` = ship-forward,
    ``R.GetCol(2)`` = ship-up). Ships lacking ``GetWorldRotation``
    receive identity R from :func:`_body_frame_delta`, so legacy
    fixtures keep their pre-rotation behaviour.

    The delta is measured from the hull AABB **centre** and normalised by the
    hull **half-extents** before the dominant-axis compare — i.e. the hull box
    is mapped to a unit cube, where "largest component" and "which face of the
    box" are the same question. Comparing raw components instead applies a 45°
    cone to a hull that is 4–8× longer than it is tall: on a Galaxy that labels
    only 6.6% of the dorsal surface TOP (Sovereign 4.2%, Keldon 5.7%), billing
    every other dorsal hit to FRONT/REAR/LEFT/RIGHT — and on hulls whose model
    origin sits off the AABB centre (Sovereign −0.07 in Z, Keldon +0.14) it
    inverts the dorsal/ventral call outright for hits near the mid-plane.

    The normalisation is OUR design. Checked against the clean-room reference
    2026-08-11 — what it settles, and what it does not:

    * CONFIRMED, and it is why this approach is sound: ``ShieldClass`` holds
      **no geometry at all**. Its object model (``sizeof 0x15C``,
      reviewed-not-tested) is six per-facing scalars — ``m_curShields[6]``,
      ``m_fraction[6]``, ``m_breached[6]`` — plus a seventh "combined" fraction
      and a ``FloatRangeWatcher[7]``; the caps live on the companion
      ShieldProperty. No extents, offsets, normals or bounding box anywhere in
      the class. So BC's facing decision is necessarily made from hull geometry
      held elsewhere, exactly as it is here.
    * CONFIRMED: the facing set and order are front, rear, top, bottom, left,
      right, with ``GetNumShields()`` a fixed 6 — matching ShieldSubsystem's
      constants — and the seventh combined watcher slot matches our
      ``_shield_watchers`` array of ``NUM_SHIELDS + 1``.
    * CONFIRMED: of the 20 scripted ``ShieldClass_`` entries, every
      facing-taking one takes an ALREADY-RESOLVED index. There is no scripted
      entry that applies damage to a shield, and none that maps a point or a
      direction to a facing. The chooser is engine-internal and was never
      script-visible, so this function is filling a genuine engine gap rather
      than duplicating surface the SDK could have called.
    * ✅ SETTLED 2026-08-16 — ``stbc_reference`` ``spec/ShieldFacingDamage.md``
      (``reviewed-not-tested``; the routines are unreconstructed — read from
      the original, never executed). The chooser is **ShipClass::TestHit**
      (``0x005AE730``), NOT ShieldClass, and it runs at collision-detection
      time. The bubble lives on ShipClass (``+0x24C..+0x254`` semi-axes,
      ``+0x258..+0x260`` centre), built from the MODEL bound half-extents × √3.

      The normalisation here is **vindicated**: dividing by the semi-axes
      rather than the raw half-extents differs only by uniform scalars (√3 and
      two node scales), which cannot change which axis dominates. The axis →
      index table and the y → z → x tie order both match the binary exactly.

    ✅ **CLOSED 2026-08-19 — the input now matches too.** BC does not take the
    dominant axis of the impact point; it takes it of the point where the
    shot's SEGMENT ENTERS the ellipsoid. `apply_hit` now passes that entry
    point (`shield_point`, from :func:`shield_bubble_entry`, which mirrors
    §2.3 steps 4-6) instead of the hull impact, falling back to the hull point
    for callers with no segment.

    This function is unchanged — it always took a point and applied the right
    rule; only what it is fed moved. Measured impact: sampling 400k shots at a
    Galaxy, entry and impact chose different facings on **6.0%** of them.

    ⚠️ The note this replaced said closing it "needs the segment plumbed to
    this function, which no caller currently passes". That was true when
    written and went stale: `shield_point` arrived later with the shield-impact
    pipeline work, already computed by both weapon families, and sat unused by
    the facing choice for weeks. If you are estimating work here, re-check what
    the callers already pass before believing a comment about what is missing.

    Two related divergences live elsewhere and are NOT this function's
    problem, but belong in the same change: absorption is a pass-through ramp
    rather than the strict cascade in ``ShieldSubsystem.ApplyDamage``, and
    beams apply damage in 0.5 s pulses rather than per tick.

    Ships with no cached box (not yet realized, headless, test fakes) fall back
    to the raw-component compare, which is exact for an isotropic hull.
    """
    bx, by, bz = _body_frame_delta(ship, hit_point)
    box = _hull_box_for(ship)
    if box is not None:
        (cx, cy, cz), (hx, hy, hz) = box
        bx = (bx - cx) / hx
        by = (by - cy) / hy
        bz = (bz - cz) / hz
    abs_x, abs_y, abs_z = abs(bx), abs(by), abs(bz)
    if abs_y >= abs_x and abs_y >= abs_z:
        return 0 if by >= 0 else 1
    if abs_z >= abs_x:
        return 2 if bz >= 0 else 3
    return 4 if bx <= 0 else 5


def cloak_shields_suspended(ship) -> bool:
    """True while a ship is fading in or out (CLOAKING / DECLOAKING): its shields
    are DOWN. They don't block damage (apply_hit routes the hit to the hull) and
    read as down on the target status panels — even though the shield CHARGE is
    preserved for when the transition completes. A fully-cloaked ship is
    untargetable; a fully-decloaked ship shields normally. Shared by combat and
    the HUD so both agree the shields are down during the fade."""
    get = getattr(ship, "GetCloakingSubsystem", None)
    cloak = get() if callable(get) else None
    if cloak is None:
        return False
    try:
        return bool(cloak.IsCloaking() or cloak.IsDecloaking())
    except Exception:
        return False


# apply_hit's weapon_type string → the engine's WeaponHitEvent enum. BC's
# disruptor/pulse bolts are Torpedo payloads (sdk/.../Tactical/Projectiles/
# CardassianDisruptor.py builds a pTorp), so they belong on TORPEDO. Anything
# not in this table — "collision" (collisions.py's grind/impact contacts),
# warp-core-breach shockwaves, or no weapon_type at all — is NOT weapon fire
# and reports NON_WEAPON rather than silently passing for a phaser (0).
_WEAPON_TYPE_IDS = {
    "phaser":  WeaponHitEvent.PHASER,
    "torpedo": WeaponHitEvent.TORPEDO,
    "tractor": WeaponHitEvent.TRACTOR_BEAM,
}


def apply_hit(ship, damage: float, hit_point, source, **kwargs) -> None:
    """Apply `damage` to `ship` at world `hit_point` from `source`: THE
    DAMAGE ENTRY, native (native_combat.apply_hit; damage.h apply_hit). C
    runtime phase 2 Task 12 deleted the Python body (combat._apply_hit); its
    model is damage.h's, step for step:

    1. R_hit from (hardpoint_weapon, payload_template), or `splash_radius`.
    2. THE SHIP RULES (a ShipClass's only): the shields take the first bite
       on the facing `shield_point` (else `hit_point`) belongs to
       (damage.h shield_face, the hull-box rule; bypass_shields skips
       them); the hull takes the full post-shield damage (none when
       `damage_hull` is False: the LIGHT phaser); every overlapping
       subsystem is offered the full post-shield damage, in subsystem-walk
       order; SetHurtable(0), god mode on the player and
       MakeSubsystemsInvincible skip the writes but keep the report.
    3. The report, at the tick boundary: HIT_PRESENT (hit_present.h) then
       ET_WEAPON_HIT (the WEAPON_HIT delivery, subsystem_deliveries.h).

    A target with no ship rules -- a debris chunk or a torpedo (no row by
    design), an Object row of another class -- only reports itself.

    Kwargs (native_combat.apply_hit's): normal, ship_instances, weapon_type
    ("phaser" / "torpedo" / "tractor" / None, mapped onto WeaponHitEvent's
    type by _WEAPON_TYPE_IDS), hardpoint_weapon, payload_template,
    splash_radius, damage_hull, bypass_shields, shield_point, hit_tangent,
    decal_radius (the decal and plating-wear reach, never the catchment),
    decal_dent, single_impact, shield_radius.

    Damage can change what a sensor sees (a sensor's condition, a cloak) or
    detach a part a mount sits on, so the combat step's memoised answers are
    dropped on the way in and on the way out (engine.core.step_memo).

    A hit is gameplay: it must never run inside a presentation scope, where
    its draws would come from the presentation generator (raises under
    tests, logs once under --developer:
    engine.appc.presentation_rng.check_gameplay)."""
    from engine.appc import presentation_rng
    presentation_rng.check_gameplay("combat.apply_hit")
    from engine.core import step_memo
    step_memo.forget()
    try:
        from engine.appc import native_combat
        native_combat.apply_hit(ship, damage, hit_point, source, **kwargs)
    finally:
        step_memo.forget()


def bubble_bound_radius(ship) -> float:
    """A radius around ``ship.GetWorldLocation()`` that CONTAINS both the hull
    bounding sphere and the whole shield ellipsoid.

    This is a broadphase bound, not geometry: it exists so a caller can reject
    a candidate pair with one distance test instead of running the ellipsoid
    intersection. It must never under-estimate, or a shot that would have hit
    gets silently dropped — so it takes the ellipsoid centre offset into
    account rather than assuming the bubble is centred on the ship origin (on
    real hulls it is not: a Sovereign's model origin is -6.98 NIF units off in
    Z, and the box is stored as NIF x BC_MODEL_SCALE (0.01), so 0.0698 GU --
    about 12 m. The centre term still earns its place: a Keldon's -81 NIF Y is
    0.81 GU against a bound of roughly 4 GU.)

    bubble ⊆ sphere(ship_pos, |centre| + max(semi-axis)), and the semi-axes are
    the hull half-extents × SHIELD_ELLIPSOID_AXIS_SCALE. Without a cached box
    (headless, not yet realized, test fakes) it falls back to a bound derived
    from GetRadius(), which is conservative for the same reason: the AABB
    half-extents are bounded by the bounding-sphere radius.
    """
    try:
        # Scaled (world_radius = GetRadius(), base x scale): it must contain
        # the projectile loop's hull-sphere test, which uses the scaled radius.
        from engine.appc.collisions import world_radius
        radius = world_radius(ship)
    except Exception:
        # INFINITY, not 0.0. This bound is only ever used to REJECT a pair, so
        # the safe failure direction is "never reject". A 0.0 fallback culls
        # this ship against every projectile in the scene, silently, without
        # the narrow test ever being asked -- the exact under-estimate this
        # function's contract forbids. Infinity degrades to the pre-broadphase
        # behaviour (every pair goes to the narrow test) for that one ship.
        radius = float("inf")

    box = _hull_box_for(ship)
    if box is None:
        # No box => shield_bubble_entry returns None and only the hull sphere
        # test can fire, but bound for the bubble anyway so that a box
        # appearing later (realize order) cannot outgrow a cached bound.
        return radius * (1.0 + SHIELD_ELLIPSOID_AXIS_SCALE)

    (cx, cy, cz), (hx, hy, hz) = box
    centre_len = (cx * cx + cy * cy + cz * cz) ** 0.5
    max_semi = max(abs(hx), abs(hy), abs(hz)) * SHIELD_ELLIPSOID_AXIS_SCALE
    return max(radius, centre_len + max_semi)
