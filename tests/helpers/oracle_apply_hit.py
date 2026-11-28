"""The deleted combat._apply_hit, FROZEN as a test oracle (C runtime phase 2
Task 12 deleted it from engine/: THE DAMAGE ENTRY is native, damage.h).

The differentials that pinned the native hit to this Python reference keep
running against it (spec §3: "a frozen oracle may live in tests/helpers/
while a differential needs it"): tests/integration/
test_native_damage_differential.py's recording (its vectors since hygiene
slice 2.3) and the reference arms that install it. Copied from engine/appc/
combat.py at a413d4e67, statement for statement, with two substitutions:

* ShieldSubsystem.ApplyDamage (deleted with it; its C body at a413d4e67,
  subsystems_native.cc sh_apply_damage) is shield_apply_damage below, the
  face written raw (the record, no watcher: as that body wrote it); a test
  double's own ApplyDamage is still called, as the body called it;
* the module-level helpers it called are FROZEN here too wherever their
  engine name is now the C under test (fix round 1): the subsystem walk
  (_iter_subsystems, the deleted Python walk; combat._iter_subsystems is
  the C walk that builds the native arm's mount order), the splash weight
  (oracle_death._splash_weight, the deleted Python falloff;
  _h.death_splash_weight is damage.h splash_falloff), and the shield face
  (_shield_face_from_hit_point, the deleted Python face rule; the C is
  damage.cc shield_face). The reference arm therefore reads none of the
  native damage code it is held against. weapon_splash_radius,
  shields_block, _WEAPON_TYPE_IDS and the face rule's body frame and hull
  box (_body_frame_delta, _hull_box_for) stay combat's own (Python, the
  engine's live readers, read at call time), and the
  mount formula is subsystems.subsystem_world_position (Python, the
  engine's readers'; the native hit reads the C mount).

install(mp) routes combat.apply_hit through this oracle for the life of
`mp` (the reference arm). Never imported by engine/. Our design.

RETIREMENT (checkpoint A sweep A3, M7; ruling OD-R12). Eleven files PIN
this oracle rather than hold the native hit to it: their targets are
row-less fakes the native entry refuses (damage_refusals no_row), so they
test this frozen Python, not the game. They are kept, not deleted, and
retire with this module:
  tests/unit/test_apply_hit_splash.py
  tests/unit/test_apply_hit_splash_radius_override.py
  tests/unit/test_apply_hit_articulated_splash.py
  tests/unit/test_apply_hit_intensity.py
  tests/unit/test_apply_hit_routing.py
  tests/unit/test_apply_hit_state_diff.py
  tests/unit/test_combat_primary_for_dispatch.py
  tests/unit/test_subsystem_takes_full_residual.py
  tests/unit/test_torpedo_decal_emission.py
  tests/integration/test_combat_routes_through_host_io.py
  tests/integration/test_damage_severity_sequence.py
Their models on real ships through the native entry: tests/integration/
test_splash_attribution_galaxy.py (splash attribution and the full-damage
offer on a Galaxy, the LIGHT phaser, the articulated splash on a Bird of
Prey). The differentials that held the native hit to this oracle
(test_native_damage_differential, test_native_k2_dispatch,
test_native_k3_dispatch, and k1_fight's reference arm) are recorded
vectors since hygiene slices 2.3, 2.5 and 2.6.
"""
from tests.helpers import sub_members as _sm
from tests.helpers.oracle_death import _splash_weight


# ── Frozen helpers (C runtime phase 2 Task 12 fix round 1) ──────────────────

def _iter_subsystems(ship):
    """The deleted combat._iter_subsystems (a413d4e67), FROZEN: every leaf
    subsystem on `ship`, the hull excluded -- each top-level subsystem
    (GetSubsystems) followed by its children; the legacy GetNumChildSubsystems
    / GetChildSubsystem(i) pair for a ship without GetSubsystems; none for a
    TGObject whose class does not implement GetSubsystems (a plain
    DamageableObject) or an object with neither surface (a debris chunk)."""
    import _dauntless_host as _host
    from engine.core.ids import TGObject, implements
    if isinstance(ship, TGObject) and not implements(ship, "GetSubsystems"):
        return
    hull = ship.GetHull()

    if hasattr(ship, "GetSubsystems"):
        for s in ship.GetSubsystems():
            if s is None or s is hull:
                continue
            yield s
            children = _host.subsystem_children(s)
            if children:
                for c in children:
                    if c is not None and c is not hull:
                        yield c
        return

    if not hasattr(ship, "GetNumChildSubsystems"):
        return

    n = ship.GetNumChildSubsystems()
    for i in range(n):
        s = ship.GetChildSubsystem(i)
        if s is not None and s is not hull:
            yield s


def _subsystem_world_position(ship, subsystem):
    """The deleted combat._subsystem_world_position forwarder: the splash
    catchment centre, subsystems.subsystem_world_position (the one Python
    mount formula, articulation included)."""
    from engine.appc.objects import ObjectClass
    if isinstance(ship, ObjectClass):
        from tests.helpers.oracle_subsystem_mount import subsystem_world_position
        return subsystem_world_position(subsystem, ship)
    return _fake_ship_mount(ship, subsystem)


def _fake_ship_mount(ship, subsystem):
    """The mount on a test's FAKE ship (no ObjectClass: it has no native
    record, and the C articulation queries refuse it; Ruling CPA-36). A
    fake has no rig, so the part pose is identity and the mount is the
    rest of subsystems._subsystem_world_position, operand for operand:
    ship_loc + R . local. A test whose ship is articulated builds a real
    one (tests/helpers/art_ship.py; art_members refuses a fake)."""
    from engine.appc.math import TGMatrix3, TGPoint3
    if not hasattr(ship, "GetWorldLocation"):
        return TGPoint3(0.0, 0.0, 0.0)
    ship_pos = ship.GetWorldLocation()
    local = subsystem.GetPosition() if hasattr(subsystem, "GetPosition") else None
    if not isinstance(local, TGPoint3):
        return TGPoint3(ship_pos.x, ship_pos.y, ship_pos.z)
    offset = TGPoint3(local.x, local.y, local.z)
    if hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            offset.MultMatrixLeft(rot)
    return TGPoint3(ship_pos.x + offset.x, ship_pos.y + offset.y,
                    ship_pos.z + offset.z)


def _shield_face_from_hit_point(ship, hit_point) -> int:
    """The deleted combat._shield_face_from_hit_point (a413d4e67), FROZEN:
    the hull-box dominant-axis face rule. Its authority text moved to the C
    it was ported to (native/src/combat/src/damage.cc shield_face). The body
    frame and the scaled hull box are combat's live Python readers'
    (_body_frame_delta, _hull_box_for: shield_bubble_entry's), not C."""
    from engine.appc import combat
    bx, by, bz = combat._body_frame_delta(ship, hit_point)
    box = combat._hull_box_for(ship)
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


def shield_apply_damage(shields, face, amount):
    """The deleted ShieldSubsystem.ApplyDamage(face, amount): the face absorbs
    (1 - b) of the hit, b the pass-through ramp on the charge tick's
    fraction (bypassed at <= 0.1); what reaches the hull is returned."""
    face = int(face)
    amt = float(amount)
    cur_l = list(_sm.get(shields, "_current_shields"))
    mx_l = list(_sm.get(shields, "_max_shields"))
    cur = cur_l[face]
    mx = mx_l[face] if face < len(mx_l) else 0.0
    if mx <= 0.0 or cur <= 0.0:
        return amt
    frac = cur / mx
    ramp = _sm.get(shields, "_ramp_fraction")    # None: no ramp yet
    if face < len(ramp) and ramp[face] is not None:
        frac = ramp[face]
    if frac <= 0.1:
        return amt
    b = 0.0 if frac >= 0.6 else 0.6 * (1.0 - 2.0 * (frac - 0.1))
    now = cur - (1.0 - b) * amt
    cur_l[face] = now if now >= 0.0 else 0.0
    _sm.put(shields, _current_shields=cur_l)
    return b * amt if now >= 0.0 else b * amt - now


def _pick_primary_subsystem_for_dispatch(allocations):
    """Return the subsystem with the highest splash weight in
    `allocations`, ties broken by first appearance, or None if the list
    is empty or every weight is zero.

    `allocations` is an iterable of `(subsystem, weight)` tuples
    produced by the apply_hit resolver loop. The HIT_PRESENT presentation
    (native since Stage 9+10 Task D5, hit_present.cc) wants a single subsystem so the per-stage severity
    classifier (shield-only / hull-pen / critical-fail) can decide
    which subsystem's state transition to report.
    """
    primary = None
    best = 0.0
    for sub, w in allocations:
        if w > best:
            best = w
            primary = sub
    return primary


def _subsystem_state_flags(sub) -> tuple:
    """Snapshot (IsDamaged, IsDisabled, IsDestroyed) as a 3-tuple of bools,
    diffable against a later snapshot via :func:`_diff_state`.

    Missing methods default to False so legacy test fixtures
    (pre-dating the full ShipSubsystem interface) keep working.
    """
    return (
        bool(sub.IsDamaged())   if hasattr(sub, "IsDamaged")   else False,
        bool(sub.IsDisabled())  if hasattr(sub, "IsDisabled")  else False,
        bool(sub.IsDestroyed()) if hasattr(sub, "IsDestroyed") else False,
    )


def _diff_state(before: tuple, after: tuple):
    """Worst NEW state-flag, or None if no flag flipped False→True.

    Priority: destroyed > disabled > None. Pre-existing True flags are
    ignored — only False→True transitions count.

    The `damaged` flag is deliberately excluded from the CRITICAL trigger
    semantics: IsDamaged() typically returns condition < max_condition,
    so it flips True on every subsystem's first damage tick, which would
    promote every first hit to CRITICAL — too noisy. CRITICAL is reserved
    for "this subsystem stopped working" (disabled or destroyed).
    `_subsystem_state_flags` still snapshots all three flags so future
    consumers can read them, but `_diff_state` ignores the damaged one.
    """
    _b_dmg, b_dis, b_des = before
    _a_dmg, a_dis, a_des = after
    if a_des and not b_des:
        return "destroyed"
    if a_dis and not b_dis:
        return "disabled"
    return None


def apply_hit(ship, damage: float, hit_point, source, *,
              normal=None, ship_instances=None,
              weapon_type: str | None = None,
              hardpoint_weapon=None, payload_template=None,
              splash_radius: float | None = None,
              damage_hull: bool = True,
              bypass_shields: bool = False,
              shield_point=None,
              hit_tangent=None, decal_radius: float | None = None,
              decal_dent: float = 0.0,
              single_impact: bool = False,
              shield_radius: float | None = None) -> None:
    """Apply `damage` to `ship` per the spherical-splash attribution model.

    Flow:
    1. Resolve splash radius `R_hit` from (hardpoint_weapon, payload_template).
    2. Apply shield attenuation on the impact-direction face.
    3. Damage the hull at full post-shield damage (unconditional).
    4. Walk every non-hull subsystem; for each whose damage sphere
       intersects the splash sphere, apply `D · w_i` independently.
    5. Queue hit_feedback (HIT_PRESENT) with shield / subsystem / hull
       totals and the highest-weight subsystem as the "primary" for
       severity classification.
    6. Queue the WeaponHitEvent (WEAPON_HIT) carrying hit point, normal,
       splash radius, and primary subsystem.
    The condition writes of 2-4 land at once; every effect they and the hit
    report is delivered at the tick boundary (native damage M2,
    engine/appc/effect_queue.py).

    Kwargs:
        normal              — TGPoint3 surface normal at hit_point (mesh
                              trace), or None.
        ship_instances       — ship→renderer-instance map; whether one was
                              given gates HIT_PRESENT's instance steps (its
                              native body reads the ship row's iid, D5).
        weapon_type         — "phaser" / "torpedo" / "tractor" / None. Used by
                              dispatch for audio routing, and mapped onto the
                              engine's WeaponHitEvent type by _WEAPON_TYPE_IDS.
        hardpoint_weapon    — WeaponProperty on the firing ship's hardpoint
                              (used to resolve R_hit). None for legacy callers.
        payload_template    — projectile-type template (used to resolve R_hit
                              when hardpoint DRF is not set). None for phasers.
        splash_radius       — explicit R_hit override in game units. When set,
                              supersedes the (hardpoint_weapon, payload_template)
                              resolution. Used by the warp-core breach to force a
                              1.3 GU blast. None for all weapon callers.
        damage_hull         — when False, the hull takes NO condition damage
                              (subsystems still take their weighted share). This
                              is the LIGHT (PP_LOW) phaser "disable, don't
                              destroy" mode verified by dev-console probe. The
                              hull is still flagged as struck for cosmetic
                              feedback (scorch decal, severity, audio), but the
                              structural plating wear is suppressed. Defaults True
                              (FULL / torpedo / collision / explosion).
        bypass_shields      — when True, skip the shield cascade entirely and
                              route full damage to hull/subsystems. This is the
                              `AddDamage` explosion/collision primitive verified
                              by dev-console probe (shields do not absorb a warp-
                              core breach or a ramming impact). Defaults False
                              (normal weapon fire cascades through shields).
        shield_point        — world point on the shield BUBBLE where the shot
                              entered, from combat.shield_bubble_entry. Drives
                              the shield-flash anchor AND the shield FACING
                              choice, which is what BC selects it from
                              (ShipClass::TestHit, spec §2.3). The damage
                              itself and the subsystem splash attribution keep
                              using `hit_point` (the hull impact) — only the
                              facing moved. None — collisions, splash damage,
                              any caller without a ray — falls back to
                              `hit_point`,
                              which is the pre-existing behaviour.

                              This matters because the bubble stands √3 off the
                              hull: 236 NIF units (~1.34 GU) on a Galaxy's long
                              axis. Anchoring the flash on the hull point put it
                              behind the beam's own tip and, for an oblique
                              shot, in a different direction from the bubble
                              centre entirely.
        hit_tangent          — world-space slip direction for a collision
                              scuff, or None.
        decal_radius         — visual decal radius in GU; overrides `r_hit`
                              for the decal (and the plating wear matching
                              its reach), never for the subsystem catchment /
                              WeaponHitEvent.
        decal_dent           — collision scuff impact weight: 1 crumples
                              (facets + dish), 0 scrapes (scratches).
        single_impact        — a one-push hit (a collision's closing impact):
                              the shield flash takes the single-impact seed,
                              not the per-tick one. See hit_present.h (HIT_PRESENT).
        shield_radius        — shield-flash size override (DRF units); like
                              decal_radius, never feeds the catchment.
    """
    from engine.appc import combat
    from engine.appc.events import WeaponHitEvent
    import engine.dev_combat_cheats as _cheats
    import App

    r_hit = combat.weapon_splash_radius(hardpoint_weapon, payload_template)
    if splash_radius is not None:
        r_hit = float(splash_radius)

    # -- Developer combat cheats (dev-mode only; no-ops in production). --
    # Resolve the player once, then apply: 2x player weapons (source is
    # player), god mode (target is player -> suppress all state mutation
    # but keep feedback), and disable-NPC-shields (target is not player).
    # Every getter ANDs with dev_mode, so a production build is unaffected.
    # Spec: docs/superpowers/specs/2026-06-08-developer-options-menu-design.md
    try:
        _game = App.Game_GetCurrentGame() if hasattr(App, "Game_GetCurrentGame") else None
        _player = _game.GetPlayer() if _game is not None and hasattr(_game, "GetPlayer") else None
    except Exception:
        _player = None
    _target_is_player = _player is not None and ship is _player
    _source_is_player = _player is not None and source is _player

    if _cheats.double_player_weapons_active() and _source_is_player:
        damage = float(damage) * 2.0

    # Ship-level immunity: SetHurtable(0) only (E7M2's JonKa and Chairo "not
    # hurtable", E3M1's "player can't be hurt"). SetInvincible lets damage
    # land and only stops the death (ruling M1, engine/appc/death_check.py).
    # Real gameplay, NOT a dev cheat, so it applies regardless of dev mode.
    # Handled exactly like god mode: skip every state mutation but still
    # compute absorbed_* so the shot visually/audibly connects. implements()
    # (not hasattr) so a ship lacking the method reads "not immune", never a
    # truthy _Stub.
    from engine.core.ids import implements as _implements
    _ship_immune = (_implements(ship, "IsImmuneToDamage")
                    and bool(ship.IsImmuneToDamage()))

    # When god mode protects the player OR the ship is immune, mutation calls
    # are skipped but the absorbed_* amounts are still computed so hit feedback
    # fires unchanged.
    _commit = not ((_cheats.god_mode_active() and _target_is_player)
                   or _ship_immune)

    # 1. Shields take the first bite. Identical to the pre-splash flow.
    remaining = float(damage)
    absorbed_shields = 0.0
    shields = ship.GetShields() if hasattr(ship, "GetShields") else None
    # Generator presence / power / disabled / destroyed / cloak-fade window /
    # the disable-NPC-shields cheat all live in shields_block, whose C++ twin
    # the beam feed uses so the drawn beam can't stop somewhere the damage
    # didn't (change both: see its docstring).
    shields_online = combat.shields_block(ship)
    # Explosion / collision primitive (AddDamage): bypass the shield cascade
    # entirely — full damage reaches the hull/subsystems, shield faces untouched.
    if bypass_shields:
        shields_online = False
    # `hasattr(shields, "ApplyDamage")`: the stock generator's was deleted
    # with this body (shield_apply_damage stands in); a double's own.
    from engine.appc.subsystems import ShieldSubsystem as _Stock
    own = getattr(shields, "ApplyDamage", None)
    if shields_online and (own is not None or isinstance(shields, _Stock)):
        # BC chooses the facing from where the shot's SEGMENT ENTERS the
        # ellipsoid, not from where it lands on the hull (ShipClass::TestHit
        # 0x005AE730, spec §2.3). `shield_point` is exactly that entry point —
        # shield_bubble_entry mirrors steps 4-6 — and both weapon families
        # already pass it. It was used only as the VFX anchor until now.
        #
        # The bubble is √3× the hull, ~2 GU of travel apart on a Galaxy, so an
        # oblique shot can cross a facing boundary in between: sampling 400k
        # shots at a Galaxy, the two inputs disagreed on 6.0% of them.
        #
        # None — collisions, splash damage, any caller without a segment —
        # falls back to the hull point. BC runs the hull test first in that
        # case too (§2.3 step 5).
        face = _shield_face_from_hit_point(
            ship, hit_point if shield_point is None else shield_point)
        before = remaining
        if _commit:
            remaining = (own(face, remaining) if own is not None
                         else shield_apply_damage(shields, face, remaining))
        else:
            # God mode: compute the overflow WITHOUT draining the face, so
            # the shield flash still fires but the player's shields stay full.
            cur = (shields.GetCurrentShields(face)
                   if hasattr(shields, "GetCurrentShields") else before)
            remaining = max(0.0, remaining - cur)
        absorbed_shields = before - remaining

    post_shield = remaining
    absorbed_hull = 0.0
    absorbed_subsystem_total = 0.0
    allocations: list = []  # (subsystem, weight) for primary picking
    primary_transition = None

    hull = ship.GetHull() if hasattr(ship, "GetHull") else None

    if post_shield > 0.0:
        # 2. Hull takes full post-shield damage — UNLESS damage_hull is False
        #    (LIGHT phaser: subsystems only, hull HP untouched). `absorbed_hull`
        #    is still set so the hull reads as struck for cosmetic feedback
        #    (scorch decal, severity, audio); only the condition mutation and
        #    the structural plating wear (gated separately below via
        #    allow_structural_wear) are suppressed.
        if hull is not None and hasattr(ship, "DamageSystem"):
            if _commit and damage_hull:
                ship.DamageSystem(hull, post_shield, source)
            absorbed_hull = post_shield

        # 3. Each non-hull subsystem within the splash sphere is offered the
        #    FULL post-shield damage, and the residuals sum. Total can exceed
        #    post_shield — that is the model, not an accident.
        #
        #    It used to take a distance-weighted share. BC offers the full
        #    damage to every overlapping subsystem
        #    (docs/superpowers/specs/2026-08-16-shield-system-redesign-design.md
        #    §12, where it is named as a real divergence and deferred).
        #
        #    ⚠️ Evidence: the BC side is a reviewed-not-tested binary reading,
        #    and that same spec records our probe q05 data as NON-DISCRIMINATING
        #    between the two models. What tips it is Mark's live report
        #    (2026-08-20) that Dauntless shows less subsystem damage than it
        #    should. Do not cite this as measured BC behaviour.
        #
        #    Scope, measured over 200k hull hits on the real Galaxy hardpoint
        #    before changing anything: the weight was already clamped to 1.0 for
        #    any hit inside a subsystem's own radius, so 62% of overlaps were
        #    unaffected and this is a 1.26x increase overall. The reason
        #    subsystem damage is scarce is that 58% of hull hits overlap NO
        #    subsystem at all — the catchment (r_sub + r_hit ~ 0.4 GU) is tiny
        #    against a 2.32 x 3.22 x 0.70 GU hull. That is a separate question.
        #
        #    `w` is still recorded in `allocations`: it ranks which subsystem
        #    the impact VFX names as primary, which must stay distance-based.
        for sub in _iter_subsystems(ship):
            pos = sub.GetPosition() if hasattr(sub, "GetPosition") else None
            if pos is None:
                continue
            r_sub = sub.GetRadius() if hasattr(sub, "GetRadius") else 0.0
            h_world = _subsystem_world_position(ship, sub)
            dx = hit_point.x - h_world.x
            dy = hit_point.y - h_world.y
            dz = hit_point.z - h_world.z
            d = (dx * dx + dy * dy + dz * dz) ** 0.5
            if d >= r_sub + r_hit:
                continue
            w = _splash_weight(r_sub, r_hit, d)
            if w <= 0.0:
                continue
            allocations.append((sub, w))
            amount = post_shield
            # Per-subsystem invincibility (MissionLib.MakeSubsystemsInvincible
            # — e.g. a capture-mission warp core that must survive while the
            # rest of the ship is fought down). The hit still registers for
            # feedback (allocations / absorbed total above), only the condition
            # mutation is skipped. implements() guards the truthy-_Stub trap.
            sub_immune = (_implements(sub, "IsInvincible")
                          and bool(sub.IsInvincible()))
            if hasattr(ship, "DamageSystem"):
                before_flags = _subsystem_state_flags(sub)
                if _commit and not sub_immune:
                    ship.DamageSystem(sub, amount, source)
                absorbed_subsystem_total += amount
                after_flags = _subsystem_state_flags(sub)
                transition = _diff_state(before_flags, after_flags)
                if transition is not None and primary_transition is None:
                    primary_transition = transition

    primary_subsystem = _pick_primary_subsystem_for_dispatch(allocations)

    # 4. and 5. -- what the hit REPORTS goes to the tick boundary (native
    # damage M2; engine/appc/effect_queue.py, THE DAMAGE KINDS), after the
    # entries its condition writes emitted above: HIT_PRESENT fans out VFX,
    # audio, camera shake and severance (native: hit_present.h), WEAPON_HIT
    # posts ET_WEAPON_HIT (post_weapon_hit). Their handlers run at the
    # flush, so a handler sees every hit of the tick applied.
    # The entries are the frozen encoding (effect_queue, THE DAMAGE KINDS):
    # no instances map in the entry -- delivery reads the ship row's obj_iid
    # (the session map's, Stage 9+10 Task A1) when the hit was given one.
    from engine.appc import effect_queue
    effect_queue.emit(effect_queue.HIT_PRESENT, *effect_queue.hit_present_operands(
        ship=ship, source=source, point=hit_point, normal=normal,
        damage=damage, subsystem=primary_subsystem,
        absorbed_shields=absorbed_shields,
        absorbed_subsystem=absorbed_subsystem_total,
        absorbed_hull=absorbed_hull, sub_transition=primary_transition,
        has_instances=ship_instances is not None, weapon_type=weapon_type,
        radius=r_hit, persist_decal=_commit,
        allow_structural_wear=damage_hull, shield_point=shield_point,
        tangent=hit_tangent, decal_radius=decal_radius,
        decal_dent=decal_dent, single_impact=single_impact,
        shield_radius=shield_radius))
    # The hull-vs-shield flag reuses the `post_shield > 0` branch above: any
    # damage left after the facing absorbed its share reached the hull.
    effect_queue.emit(effect_queue.WEAPON_HIT, *effect_queue.weapon_hit_operands(
        ship=ship, source=source, damage=damage, hit_point=hit_point,
        normal=normal, radius=r_hit, subsystem=primary_subsystem,
        weapon_type=combat._WEAPON_TYPE_IDS.get(weapon_type,
                                         WeaponHitEvent.NON_WEAPON),
        is_hull_hit=post_shield > 0.0))


def install(mp):
    """The reference arm: combat.apply_hit (its gameplay check and memo
    clears, as the deleted wrapper had) runs this oracle for the life of
    `mp`; native_combat.damage_system refuses, so DamageableObject.
    DamageSystem (C since Task 12 slice 3, death_native.h) writes through
    its refusal branch: the one condition write."""
    from engine.appc import combat, native_combat as nc

    def reference_apply_hit(*args, **kwargs):
        from engine.appc import presentation_rng
        from engine.core import step_memo
        presentation_rng.check_gameplay("combat.apply_hit")
        step_memo.forget()
        try:
            return apply_hit(*args, **kwargs)
        finally:
            step_memo.forget()
    mp.setattr(combat, "apply_hit", reference_apply_hit)
    mp.setattr(nc, "damage_system", lambda *args, **kwargs: False)
