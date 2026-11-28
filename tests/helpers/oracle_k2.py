"""THE FROZEN ORACLE of the native beam kernel K2 (native App layer Stage
3b, Task 5; spec docs/superpowers/specs/
2026-11-13-native-app-stage3b-weapons-design.md §5).

Verbatim copies, as they stood when Stage 3b retired the in-engine Python
step, of host_loop's `cb.phasers` loop body: ``_phaser_step_ship``,
``_phaser_step_bank``, ``_phaser_contact``, ``_phaser_aim_point``,
``_phaser_level`` and ``_phaser_damage_for_tick`` (with
``PHASER_INTENSITY_SCALE``). ``step_phasers`` is the loop host_loop ran
over them with native combat off. ``install`` opens beam_blockers' step
around it.

What they call stays live in the engine (our design): the sensor gate
(``can_detect``), the arc and offline tests (``engine.appc.subsystems``),
the bank's dwell and stop methods (its strip is the frozen
copy, tests/helpers/oracle_strip_geometry.py), the hit point and shield bubble
(``combat``), the blockers (``beam_blockers``) and the damage path
(``combat.apply_hit``, live for every non-kernel caller: spec §4.5). The
contact feedback (``hit_feedback.beam_contact``) is CUT (native App layer
Stage 9+10 Task E1, spec 2026-11-19 §8.2): a resting contact's inputs go to
the no-op hook :func:`rest_contact`; K2's presentation is held by the K2
rest vectors (tests/fixtures/k2_rest_vectors.json.gz).

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the K2 differentials compare the native kernel against.
⚠️ A change to K2's behaviour changes this oracle IN THE SAME COMMIT, or the
differential no longer proves anything.
"""
from engine.appc import combat
from tests.helpers import beam_blockers_oracle as beam_blockers
from tests.helpers.oracle_target_dead import target_reads_dead
from engine.appc.math import TGPoint3
from engine.appc.sensor_detection import can_detect
from engine.appc.subsystems import _is_offline
from tests.helpers.oracle_weapon_geometry import _resolve_bank_aim_world
# The frozen Python geometry (C runtime phase 2 Task 11 fix round 1): the
# engine names are bound to the C front-ends now.
from tests.helpers.oracle_weapon_geometry import _emitter_in_arc, _same_set
# The bank's strip (T20 slice 20-Z2 A6): its method is C now (weapons_native.h
# THE STRIP), so the oracle reads the frozen Python strip -- whose mount is
# the frozen Python mount, never the C mount the differential checks (Ruling
# T20-36 item 2) -- not the method.
from tests.helpers.oracle_strip_geometry import _strip_emit_position
from tests.helpers import state_probe


def step_phasers(ships, dt: float, ship_instances) -> None:
    """host_loop's `cb.phasers` step with native combat off: the loop body
    for every ship, in list order."""
    for ship in ships:
        _phaser_step_ship(ship, dt, ship_instances)


# Beam damage per second is MaxDamage × this, by the phaser system's power
# level (PP_LOW, PP_MEDIUM, PP_HIGH); measured on the original exe
# (stbc-oracle bible §2.1).
PHASER_INTENSITY_SCALE = (0.25, 0.5, 0.5)


def _phaser_damage_for_tick(max_damage: float,
                             max_damage_distance: float,
                             dist: float,
                             dt: float) -> float:
    """Phaser damage: plateau within MaxDamageDistance, then R/d decay.

    Verified against the real BC engine via dev-console instrumentation
    (docs/reference/instrumented_experiments/2026-06-29-weapon-exchange-console-probe.md,
    probe q09). Damage is FULL while `dist <= MaxDamageDistance` (R), then
    decays inverse-linearly as `MaxDamage * (R / dist)` beyond R — so a shot
    still deals ~30% at ~2.9*R. The curve is continuous at dist=R (both
    branches give `MaxDamage * dt`). Returns 0 if MaxDamageDistance is 0
    (uninitialized property).

    This replaced the earlier inverse-square `MaxDamage/(1+(dist/R)**2)`
    guess, which under-damaged at every range beyond ~0.5*R.

    No hard distance cutoff here — the system-level fire gate
    (PhaserSystem at PHASER_MAX_RANGE_GU = 700 GU ≈ 122.5 km) prevents
    fire on out-of-range targets, so this function only runs for shots
    the engine already decided to take."""
    if max_damage_distance <= 0.0:
        return 0.0
    if dist <= max_damage_distance:
        return max_damage * dt                       # plateau within R
    return max_damage * (max_damage_distance / dist) * dt   # R/d beyond




def _phaser_aim_point(ship, target):
    """World point the firing `ship`'s phasers aim at on `target`, plus the
    locked subsystem when the point IS that subsystem (else None).

    Priority is BC's ShipClass target offset: Manual Aim's cursor pick
    (ship.is_using_target_offset(), target-local & unscaled -> pos +
    R·(offset·scale), the same transform a tube's aim applies),
    else the locked subsystem's world position, else the target's centre.
    ONE helper for both consumers -- the damage tick and the drawn beam --
    so they can never disagree about where the beam lands."""
    probe = getattr(type(ship), "is_using_target_offset", None)
    if callable(probe) and ship.is_using_target_offset():
        from tests.helpers.oracle_subsystem_mount import target_offset_world
        return target_offset_world(target, ship.GetTargetOffsetTG()), None
    target_sub = ship.GetTargetSubsystem() if hasattr(ship, "GetTargetSubsystem") else None
    if target_sub is not None and hasattr(target_sub, "GetWorldLocation"):
        return target_sub.GetWorldLocation(), target_sub
    return target.GetWorldLocation(), None


# Continuous phaser damage tick (`cb.phasers`).  Each ship's PhaserSystem has
# banks set firing by the weapon tick (cb.held_weapons); advance them here:
# re-check arc (auto-stop drifters), compute distance falloff, and route damage
# through apply_hit (which routes shields → subsystem → hull, calls
# hit_feedback.dispatch, and broadcasts WeaponHitEvent).

def _phaser_step_ship(ship, dt: float, ship_instances) -> None:
    """The `cb.phasers` loop body for one ship."""
    sys_ = ship.GetPhaserSystem() if hasattr(ship, "GetPhaserSystem") else None
    if sys_ is None:
        return
    # Disabled-weapons gate: parent aggregates child IsDisabled. When
    # the system flips disabled mid-tick (incoming hit during the
    # previous frame's damage routing), stop any active banks and
    # skip the damage loop for this ship. Spec §4.2.
    # Power-off gate: a system turned off via the power slider (IsOn()==0)
    # must also stop any already-firing banks immediately.  _is_offline
    # only checks IsDisabled/IsDestroyed and does NOT cover the powered-
    # down case, so we gate on IsOn() here as a separate check.
    if _is_offline(sys_) or not sys_.IsOn():
        sys_.StopFiring()
        return
    # GetNumWeapons is read ONCE; GetWeapon(i) re-reads the children live.
    for i in range(sys_.GetNumWeapons()):
        _phaser_step_bank(ship, sys_, i, dt, ship_instances)


def _phaser_step_bank(ship, sys_, i: int, dt: float, ship_instances) -> None:
    """The `cb.phasers` loop body for `bank = sys_.GetWeapon(i)` (each
    `continue` of the loop is a return here)."""
    bank = sys_.GetWeapon(i)
    if bank is None:
        return
    target = state_probe.read(bank, "_target")
    if not bank.IsFiring():
        # A bank that stopped (charge out) with dwell still
        # banked delivers it as a final partial pulse — the rows
        # show a 7.8 after the last 66-point quantum when the
        # Galaxy's bank ran dry (`phaser_galaxy_front_57`).
        dwell = bank.take_dwell() if hasattr(bank, "take_dwell") else 0.0
        if dwell <= 0.0 or target is None or target_reads_dead(target):
            return
        flush_dwell = dwell
    else:
        if target is None or target_reads_dead(target):
            bank.StopFiring()
            return
        flush_dwell = None      # decided below, once the aim is known
    # Sensor gate (authoritative): this is the per-tick chokepoint where
    # continuous phaser damage is actually applied. A bank can be left
    # IsFiring by an AI that stopped updating (e.g. the firing ship's
    # own SelectTarget cleared its target once its sensors degraded, so
    # FireScript bailed via PS_DONE without StopFiring), so gating only
    # FireScript.TargetVisible isn't enough — stranded banks would keep
    # dealing damage here. A ship that can't detect its target can't
    # keep firing at it. See engine/appc/sensor_detection.can_detect.
    if flush_dwell is None and not can_detect(ship, target):
        bank.StopFiring()
        return
    # INTERIM cross-set guard (system-frames Plan 2, Ruling 5):
    # everything below -- _phaser_aim_point, the emitter strip, the
    # distance falloff, the hit trace -- is a raw set-local compare,
    # so a bank left firing at a target in ANOTHER set (or a setless
    # one) would deal damage wherever raw numbers coincide, invisibly
    # (the native beam feed already drops cross-frame beams). No damage,
    # no feedback; stop the bank, and drop any banked dwell. Stopgap
    # until frame-aware weapon engagement lands (spec §6 widening
    # list). Same-set pairs are untouched.
    if not _same_set(ship, target):
        if flush_dwell is None:
            bank.StopFiring()
        return
    target_pos, target_sub = _phaser_aim_point(ship, target)
    emitter_pos = _strip_emit_position(bank, target_pos)
    # Distance: emit point → target (drives damage falloff).
    dx = target_pos.x - emitter_pos.x
    dy = target_pos.y - emitter_pos.y
    dz = target_pos.z - emitter_pos.z
    dist = (dx * dx + dy * dy + dz * dz) ** 0.5
    aim_unit = TGPoint3(dx / dist, dy / dist, dz / dist) if dist > 1e-6 else None
    # Arc check: aim from bank Position → target (NOT emit_pos →
    # target). The firing cone originates at the mount, not at
    # the emit point. Mismatch between this site and StartFiring
    # was Bug F — a bank could pass arc at fire-time and fail
    # on the next tick because its emit point sat past the
    # target on the strip. See research doc § Bug F.
    arc_aim = _resolve_bank_aim_world(bank, target_sub or target)
    beam_on = True
    if flush_dwell is None:
        beam_on = bank.IsBeamOn()        # before an arc fail stops the bank
        if not _emitter_in_arc(bank, ship, arc_aim):
            # Swept off: deliver the partial pulse, then stop.
            flush_dwell = bank.take_dwell()
            bank.StopFiring()
        else:
            flush_dwell = bank.accumulate_dwell(dt)
    # The beam reaches its target when the beam-on delay ends: until then
    # there is no contact to show, and a bank stopped inside the delay (its
    # target swept out of the arc) never landed. Measured on the original
    # (stbc-oracle AI duels, CombatTap weapon-hit rows against each bank's
    # IsFiring): one zero-damage hit -- the shield impact -- 0.50-0.52 s
    # before the first damaging one at every range, i.e. at the end of the
    # delay. A pulse to flush (the stopped bank's partial pulse) still lands.
    if flush_dwell <= 0.0 and not beam_on:
        return
    level = _phaser_level(sys_)
    # Where the beam is touching, resolved EVERY contact frame —
    # the per-frame impact feedback below needs it as much as the
    # pulse does (and this is what the pre-pulse code did anyway).
    impact_point, impact_normal = combat._resolve_hit_point(
        ship_instances=ship_instances, ship=target,
        ray_origin=emitter_pos,
        ray_direction=(aim_unit if dist > 1e-6 else None),
        max_dist=(dist * 1.5 if dist > 1e-6 else 0.0),
        fallback_point=target_pos,
    )
    # Where the beam crossed the bubble — the same point the native
    # beam feed (beam_feed.cc) stops the DRAWN beam at, so the flash lands on
    # the beam's own tip instead of 236 NIF units behind it. None
    # when no facing is up, which falls the flash back to the hull
    # point inside dispatch.
    bubble_entry = (
        combat.shield_bubble_entry(target, emitter_pos, aim_unit,
                                   dist * 1.5)
        if (aim_unit is not None and combat.shields_block(target))
        else None)
    if aim_unit is not None:
        # The first object in the beam's path takes the contact (spec 5).
        b = beam_blockers.first_blocker(
            ship, target, emitter_pos, aim_unit,
            beam_blockers.contact_distance(emitter_pos, impact_point,
                                           bubble_entry),
            beam_blockers.step_ships(), beam_blockers.step_planets(),
            ship_instances)
        if b is not None:
            if b.kind == "planet":
                return
            target, dist, impact_point, impact_normal, bubble_entry = (
                b.obj, b.dist, b.point, b.normal, b.bubble)
    _phaser_contact(ship, sys_, bank, target, dist, dt, flush_dwell, level,
                    impact_point, impact_normal, bubble_entry, ship_instances)


def _phaser_level(sys_):
    """The firing system's power level, which indexes
    PHASER_INTENSITY_SCALE."""
    return (sys_.GetPowerLevel()
            if hasattr(sys_, "GetPowerLevel") else sys_.PP_HIGH)


_EVALUATE = object()


def rest_contact(**kw) -> None:
    """A resting contact's inputs (beam_contact's kwargs): presents nothing
    (Task E1 cut the oracle's rest presentation). A hook for the
    differentials' spies (tests/helpers/k3_fight.spy_rest_contacts)."""


def _phaser_contact(ship, sys_, bank, target, dist: float, dt: float,
                    flush_dwell: float, level, impact_point, impact_normal,
                    bubble_entry, ship_instances,
                    shields_block=_EVALUATE) -> None:
    """One bank's effect on a contact tick: the beam's resting feedback, or
    its damage pulse. `shields_block` is the loop's own answer when the
    caller has one that nothing has run since (native K2); by default
    beam_contact evaluates its own."""
    if flush_dwell <= 0.0:
        # Not a damage pulse: the beam is still resting on the
        # target. Its PRESENTATION is cut from this oracle (native App
        # layer Stage 9+10 Task E1, spec 2026-11-19 §8.2: the K2 drain
        # presents every rest natively, held by the K2 rest vectors, R11);
        # the rest's inputs -- what hit_feedback.beam_contact (deleted)
        # took -- still reach rest_contact, which the differentials' spies
        # wrap (k3_fight.spy_rest_contacts).
        given = {} if shields_block is _EVALUATE \
            else {"shields_block": shields_block}
        rest_contact(
            ship=target, source=ship,
            point=impact_point, normal=impact_normal,
            shield_point=bubble_entry,
            tick_damage=_phaser_damage_for_tick(
                max_damage=bank.GetMaxDamage(),
                max_damage_distance=bank.GetMaxDamageDistance(),
                dist=dist, dt=dt,
            ) * PHASER_INTENSITY_SCALE[level],
            ship_instances=ship_instances,
            weapon_type="phaser",
            radius=combat.weapon_splash_radius(bank, None),
            **given,
        )
        return
    # One pulse: MaxDamage × intensity × distance factor × dwell
    # (clean-room 0x00572A50; measured stbc-oracle bible §2.2).
    damage = _phaser_damage_for_tick(
        max_damage=bank.GetMaxDamage(),
        max_damage_distance=bank.GetMaxDamageDistance(),
        dist=dist,
        dt=flush_dwell,
    ) * PHASER_INTENSITY_SCALE[level]
    if damage > 0:
        # LIGHT (PP_LOW) phaser power is "disable, don't destroy":
        # damage routes to subsystems only, the hull takes no condition
        # damage (verified by dev-console probe) and no plating wear
        # or severance share (the structural gate, hit_present.h).
        # `sys_` is the firing PhaserSystem; read PP_LOW off it directly.
        damage_hull = (sys_.GetPowerLevel() != sys_.PP_LOW
                       if hasattr(sys_, "GetPowerLevel") else True)
        combat.apply_hit(target, damage, impact_point,
                         source=ship,
                         normal=impact_normal,
                         ship_instances=ship_instances,
                         weapon_type="phaser",
                         hardpoint_weapon=bank,
                         damage_hull=damage_hull,
                         shield_point=bubble_entry)


def install(mp) -> None:
    """Run this oracle where the engine runs K2 (`mp` a pytest
    monkeypatch): host_loop's `cb.phasers` calls native_combat.k2_phasers
    which steps every ship here instead, inside beam_blockers' step that
    this opens itself (the engine's K2 is native and needs none), and
    reports the step done."""
    from engine.appc import native_combat

    def k2_phasers(ships, dt, ship_instances, planet_instances=None):
        beam_blockers.begin_step(ships, planet_instances or {})
        try:
            step_phasers(ships, dt, ship_instances)
        finally:
            beam_blockers.end_step()
        return True
    mp.setattr(native_combat, "k2_phasers", k2_phasers)
