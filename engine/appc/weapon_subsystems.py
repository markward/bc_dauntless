"""Weapon subsystem hierarchy — split out of engine.appc.subsystems.

Holds the weapon classes (WeaponSystem and its descendants), the
_EnergyWeaponFireMixin, and the weapon-only module helpers. These are part
of engine.appc.subsystems' public surface and are re-exported from there, so
callers continue to ``from engine.appc.subsystems import PhaserSystem`` etc.

The base classes (ShipSubsystem, PoweredSubsystem) and the shared
subsystem-state/position predicates (_is_offline, subsystem_world_position)
stay in engine.appc.subsystems; we import them UP from there. Because of that
import direction, this module must never be imported before
engine.appc.subsystems has finished loading (the façade re-export at the
bottom of subsystems.py guarantees the normal load order).
"""

import math as _math

import _dauntless_host as _host_mod

from engine.core import ids
from engine.appc import c_getters as _c_getters, effect_queue, native_combat
from engine.appc.native_combat import (
    OwnedClassDefault, OwnedMaxReady, OwnedScalar)
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.subsystems import (
    ShipSubsystem,
    PoweredSubsystem,
    _is_offline,
    subsystem_world_position,
)


# ── Voice priority (guide §8) ──────────────────────────────────────────────
# BC's shipped voice priorities (TGSound+0x68) -- a voice-stealing RANK, never
# a gain. 0.9 when the firing ship is the local player's; remote is
# per-weapon. Co-fired voices (phaser Start + Loop) take the second at
# priority - 0.01; the purpose of that step is unknown, and BC's consumer of
# the field was never identified, so treat all of this as best-reading, not
# gospel.
LOCAL_FIRE_PRIORITY = 0.9
REMOTE_PHASER_PRIORITY = 0.6
REMOTE_PULSE_PRIORITY = 0.5
CO_FIRED_PRIORITY_STEP = 0.01


# ── Torpedo reload slots ───────────────────────────────────────────────────
# BC stores one float per MaxReady at TorpedoTube+0xAC
# (docs/reference/gameplay/combat-and-damage.md:748).  We store the
# GAME TIME at which each slot began cooling; _SLOT_LOADED means "ready".
_SLOT_LOADED = -1.0


def _game_time() -> float:
    """The game clock — pause-frozen and frame-rate independent.

    NEVER time.monotonic(): wall time advances while the sim is frozen, which
    made every tube instantly reload on unpause.  Deferred import is the
    established idiom in this module (see spawn_launch).

    The import lives INSIDE the try: an ImportError here must fall through to
    the same 0.0 sentinel as any other clock failure, not escape uncaught.

    The 0.0 fallback is silent by design (a per-frame weapon loop must never
    raise), but silent-and-permanent is dangerous here: CanFire's gate
    (0 - 0 = 0 < ImmediateDelay) and the reload step's gate (0 - 0 = 0 <
    ReloadDelay) both stay false forever once every stamp is 0.0, bricking
    every torpedo tube with no exception anywhere. Route the swallow through
    dev_mode.log_swallowed (same idiom as _broadcast_reload below) so a
    developer can see it happened instead of just watching torpedoes stop
    reloading."""
    try:
        import App
        return float(App.g_kUtopiaModule.GetGameTime())
    except Exception as _e:
        from engine import dev_mode
        dev_mode.log_swallowed("torpedo tube _game_time clock read", _e)
        return 0.0


def _resolve_aim_world(ship, target):
    """Unit vector in world space from ship → target, or ship-forward if no target."""
    if (ship is not None and target is not None
            and hasattr(target, "GetWorldLocation")
            and hasattr(ship, "GetWorldLocation")):
        ship_pos   = ship.GetWorldLocation()
        target_pos = target.GetWorldLocation()
        dx = target_pos.x - ship_pos.x
        dy = target_pos.y - ship_pos.y
        dz = target_pos.z - ship_pos.z
        length = (dx * dx + dy * dy + dz * dz) ** 0.5
        if length > 1e-6:
            return TGPoint3(dx / length, dy / length, dz / length)
    # Fallback: ship's body +Y axis rotated into world.
    fwd = TGPoint3(0.0, 1.0, 0.0)
    if ship is not None and hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            fwd.MultMatrixLeft(rot)
    length = (fwd.x * fwd.x + fwd.y * fwd.y + fwd.z * fwd.z) ** 0.5
    if length > 1e-6:
        return TGPoint3(fwd.x / length, fwd.y / length, fwd.z / length)
    return TGPoint3(0.0, 1.0, 0.0)


def _resolve_bank_aim_world(bank, target):
    """Unit vector from a bank's mount Position (world) → target.

    The firing arc originates at the bank's mount point on the ship's
    hull, NOT at the ship's centre of mass and NOT at the strip emit
    point.  Galaxy DorsalPhaser1's Position = (0, 1.27, 0.5) sits a
    full GU forward of ship centre; at close range the two aims
    disagree by tens of degrees, causing arcs to gate inconsistently
    between the fire-time check and the per-tick re-check.  See
    research doc § "Bug F".

    Falls back to ship-pos based aim when the bank has no parent ship
    (legacy fixtures, unit tests).
    """
    if bank is None or target is None or not hasattr(target, "GetWorldLocation"):
        return _resolve_aim_world(None, target)
    if not hasattr(bank, "_emitter_world_position"):
        ship = bank._climb_to_ship() if hasattr(bank, "_climb_to_ship") else None
        return _resolve_aim_world(ship, target)
    origin = bank._emitter_world_position()
    target_pos = target.GetWorldLocation()
    dx = target_pos.x - origin.x
    dy = target_pos.y - origin.y
    dz = target_pos.z - origin.z
    length = (dx * dx + dy * dy + dz * dz) ** 0.5
    if length > 1e-6:
        return TGPoint3(dx / length, dy / length, dz / length)
    # Degenerate: bank Position coincides with target — fall back to
    # ship-forward so the arc gate has a sensible direction to test.
    ship = bank._climb_to_ship() if hasattr(bank, "_climb_to_ship") else None
    return _resolve_aim_world(ship, None)


def _emitter_world_direction(emitter, ship) -> TGPoint3:
    """The emitter's mount direction rotated into WORLD space.

    This is what BC's Weapon::CalculateRoughDirection returns.  Evidence:
    AI/Preprocessors.py:447-456 dots the result against a world-space target
    delta, and AI/PlainAI/IntelligentCircleObject.py:204,234 converts it
    world->model explicitly ("Change it to model space").

    DISTINCT from GetDirection(), which stays MODEL space — ConditionTorpsReady
    .py:128 dots that against a model-space restriction vector.  Do not conflate.

    Orphaned emitter (no owning ship): return the un-rotated body direction.

    Guards on hasattr, not isinstance(emitter, ShipSubsystem): _emitter_in_arc
    reuses this helper with duck-typed test doubles (see
    tests/unit/test_property_set_orientation.py::_FakeEmitter) that implement
    GetDirection() without subclassing ShipSubsystem.
    """
    local = emitter.GetDirection() if hasattr(emitter, "GetDirection") else None
    if not isinstance(local, TGPoint3):
        local = TGPoint3(0.0, 1.0, 0.0)     # BC model-forward default
    world = TGPoint3(local.x, local.y, local.z)
    if ship is not None and hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            world.MultMatrixLeft(rot)       # v_world = R . v_body (column-vector)
    return world


def _emitter_in_arc(emitter, ship, aim_world):
    """Returns True if `aim_world` (unit vector) lies inside the emitter's
    firing arc, rotated into world space via the ship's rotation.

    Emitters with explicit SetArcWidthAngles / SetArcHeightAngles use a
    yaw × pitch rectangular cone.  Bare emitters (no arc setters — i.e.
    torpedo tubes) fall back to a 90° dot-product check against the
    emitter's SetDirection.
    """
    if not hasattr(emitter, "GetDirection"):
        return True
    try:
        local_dir = emitter.GetDirection()
    except Exception:
        return True
    if not isinstance(local_dir, TGPoint3):
        return True
    world_dir = _emitter_world_direction(emitter, ship)

    # Emitter without explicit arc bounds (torpedo tubes) — fall back to
    # a 90° dot-product cone.  ShipSubsystem always exposes a typed
    # GetArcWidthAngles() returning wide defaults, so the trigger for the
    # arc check is the _arc_set flag set by SetProperty when an
    # EnergyWeaponProperty actually supplied bounds.  Bare test emitters
    # (no _arc_set attr at all) use the same typed-tuple probe as before.
    has_arc = getattr(emitter, "_has_arc", None)
    use_arc_check = (has_arc() if callable(has_arc)
                     else getattr(emitter, "_arc_set", None))
    if use_arc_check is None:
        arc_w = None
        if hasattr(emitter, "GetArcWidthAngles"):
            try:
                arc_w = emitter.GetArcWidthAngles()
            except Exception:
                arc_w = None
        use_arc_check = isinstance(arc_w, tuple) and len(arc_w) == 2
    if not use_arc_check:
        return (world_dir.x * aim_world.x
              + world_dir.y * aim_world.y
              + world_dir.z * aim_world.z) > 0.0
    arc_w = emitter.GetArcWidthAngles()

    # Up: rotate the stored body up axis directly into world space.
    up_local = emitter.GetUp() if hasattr(emitter, "GetUp") else TGPoint3(0.0, 0.0, 1.0)
    world_up = TGPoint3(up_local.x, up_local.y, up_local.z)
    if ship is not None and hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            world_up.MultMatrixLeft(rot)

    # Right = world_forward × world_up. Under the right-handed convention
    # (post 2026-06-18 un-mirror: AlignToVectors builds forward × up, det > 0,
    # and the renderer draws R with no reflection) this equals R·(forward×up)
    # = R·GetCol(0) = the TRUE starboard axis the player sees. Deriving it as a
    # cross of the rotated forward/up keeps gate and beam in one frame and is
    # handedness-correct without reading the stored _right. Matches
    # _strip_emit_position. See tests/unit/test_phaser_arc_handedness.py and
    # docs/superpowers/plans/2026-06-18-render-handedness-unmirror.md.
    world_right = TGPoint3(
        world_dir.y * world_up.z - world_dir.z * world_up.y,
        world_dir.z * world_up.x - world_dir.x * world_up.z,
        world_dir.x * world_up.y - world_dir.y * world_up.x,
    )

    # Project aim onto body frame.
    fwd_dot   = world_dir.x   * aim_world.x + world_dir.y   * aim_world.y + world_dir.z   * aim_world.z
    right_dot = world_right.x * aim_world.x + world_right.y * aim_world.y + world_right.z * aim_world.z
    up_dot    = world_up.x    * aim_world.x + world_up.y    * aim_world.y + world_up.z    * aim_world.z

    import math as _math
    yaw   = _math.atan2(right_dot, fwd_dot)
    pitch = _math.asin(max(-1.0, min(1.0, up_dot)))

    # Bounds are an unordered pair. Stock hardpoints author some larger-first
    # -- every Fed Starbase phaser, the Ambassador/Akira/Cardassian-station
    # belly phasers (cardstarbase.py: SetArcHeightAngles(1.745329, -0.087266))
    # -- and read literally that range is empty, so the bank never fires.
    # The getters keep the authored order; only the gate sorts.
    yaw_lo, yaw_hi = sorted(arc_w)
    arc_h = emitter.GetArcHeightAngles() if hasattr(emitter, "GetArcHeightAngles") else None
    if not (isinstance(arc_h, tuple) and len(arc_h) == 2):
        # Arc width set but height missing — allow any pitch.
        return yaw_lo <= yaw <= yaw_hi
    pitch_lo, pitch_hi = sorted(arc_h)
    return (yaw_lo <= yaw <= yaw_hi) and (pitch_lo <= pitch <= pitch_hi)


# ── Discharge sources (RE'd from stbc.exe 2026-09-14; experiment doc
# 2026-09-09-phaser-discharge-rate-source.md, Findings Q-D1..Q-D5) ────────
#
# Three energy-weapon subclasses, three consumption models.  There is NO
# shared base-class discharge — the common UpdateCharge has a recharge arm
# only — so the property the hardpoint authors as `NormalDischargeRate` is
# read by exactly one gameplay path (pulse) and ignored by the other (phaser).
#
# PhaserBank: charge-units per SECOND while the beam is up, indexed by the
# owning PhaserSystem's power level (system field, not the bank's).  It is
# the sibling of the power-level DAMAGE table (0.25/0.5/0.5 at 0x00893170):
# same index, contiguous, at 0x0089317c..0x00893184.  Not scaled by bank
# condition (recharge is; discharge is not).
PHASER_DISCHARGE_BY_POWER_LEVEL = (0.35, 1.0, 1.0)      # PP_LOW, PP_MEDIUM, PP_HIGH

# PulseWeapon: a flat per-SHOT cost, taken inside Fire, of the authored
# NormalDischargeRate × this scale on the weapon's OWN PowerSetting
# (EnergyWeapon field — a different field from PhaserSystem.PowerLevel;
# collapsing the two is the next bug of this shape).
PULSE_COST_SCALE_BY_POWER_SETTING = (0.5, 1.0, 2.0)     # LOW, MED, HIGH
# PulseWeapon::GetDamageScale (0x00575270): a pure function of the same
# power setting — a bolt lands as the projectile script's GetDamage() × this.
# Read from the exe and measured on seven hulls (clean-room
# PulseWeaponDamage.md C1–C7; stbc-oracle `pulse_warbird_front_40_{low,meta,
# high}`): Warbird RomulanCannon 400 → 80 / 200 / 400; the setting is 1 on
# every stock emitter, so every stock bolt lands at HALF its script value —
# the Bird of Prey's apparent 220 is two 110-bolts in one sample. Damage and
# cost move together, which is why a full charge buys the same burst total
# at any setting. Nothing in any hardpoint, ship or projectile script sets
# the power setting; only the scripted SetPowerSetting (and save-load) can.
PULSE_DAMAGE_SCALE_BY_POWER_SETTING = (0.2, 0.5, 1.0)   # LOW, MED, HIGH

# Beam timing, measured on the original exe (stbc-oracle bible §2.2 and the
# per-bank rows of `phaser_high_front_57` / `phaser_galaxy_front_57`):
#
#   * A bank that has just lit (IsFiring true) neither drains nor damages for
#     BEAM_ON_DELAY_S — two fire-timer thresholds (40 ticks). Its charge then
#     drains at the discharge rate and its dwell accumulates.
#   * Damage is not continuous: it is flushed as one pulse each time the
#     dwell exceeds BEAM_DWELL_FLUSH_S (the clean-room `0x00572440` step 6
#     threshold at `0x008E53E0`), the pulse being MaxDamage × intensity ×
#     distance factor × dwell. Measured: the first quantum lands 1.156 s
#     after IsFiring (= 0.656 + 0.5), then every 0.53 s; a Kessok beam's
#     quantum is 106.25 = 400 × 0.5 × 0.53125; a Galaxy bank's 66.4.
#   * The total a full charge delivers is the drain window minus the delay:
#     four Kessok beams, 7 charge at 1.0/s → 800/s × (7.5 − 0.66) s ≈ 5 470.
#
# The threshold is tested against the dwell banked BEFORE this frame, and the
# flush includes this frame's dt, so a pulse carries 32 ticks of dwell
# (0.533 at 60 Hz, quantum 106.7) — what the rows show — not 31.
BEAM_ON_DELAY_S = 2 * 0.33
# BC's inter-shot delay threshold (TryFireWeapon, 0x00584E40): a held
# weapon's fire timer must reach it before the walk tries it again. Pushed to
# the native K1 kernel (fire control's one copy, native_combat.push_globals).
FIRE_TIMER_THRESHOLD = 0.33
BEAM_DWELL_FLUSH_S = 0.5

# Default PowerSetting.  ASSUMED, not RE'd: the SDK never calls
# EnergyWeapon.SetPowerSetting (zero call sites) and the constructor value
# was not read from the image.  MED (×1.0) is the neutral choice — change it
# here and in test_energy_weapon_discharge_source.py together.
_DEFAULT_POWER_SETTING = 1


# Keys already announced by _announce_once. Per process, never reset on a
# mission swap: the point is to tell the player once, not once per mission.
_announced: set = set()


def _announce_once(key, message: str) -> None:
    """Print a `[weapons]` line the first time `key` is seen.

    For weapons a sideloaded mod left without a projectile module or a fire
    sound -- usually because it depends on a pack the player never
    installed. Production output, not --developer only: otherwise the player
    sees a dead or mute weapon and nothing says why."""
    if key in _announced:
        return
    _announced.add(key)
    print("[weapons] " + message, flush=True)


# The substitute when a hardpoint's projectile module cannot be imported.
# BC's own baseline round, and already the ammo layer's fallback: when
# ships.py:_resolve_torpedo_ammo fails the same import it reports the type as
# "Photon" with photon launch speed and power cost. Completing that here keeps
# one story rather than a type calling itself Photon and firing nothing.
_FALLBACK_PROJECTILE = "Tactical.Projectiles.PhotonTorpedo"

# script name -> resolved module, or None once the fallback has also failed.
# Also the once-per-script log gate: an unimportable module is unimportable
# every shot, and a tube fires many times a minute.
_projectile_modules: dict = {}


def _resolve_projectile_module(script_name):
    """The SDK module for `script_name`, falling back to the stock photon.

    Community ship mods can ship projectile modules as Python 1.5 `.pyc`
    with NO source — the LC Intrepid pack's ZZ_VoyPhoton and ZZ_Tricobalt
    are magic 0x4E99, the Python `stbc.exe` embeds. Those now load: both SDK
    finders take a mod `.pyc` and engine/py15 lifts straight-line 1.5
    bytecode into the AST its source would have parsed to. What still lands
    here is bytecode the lifter refuses (it prints one `[sdk-loader]` line
    naming the module) or any other import failure.

    Substituting a photon is a DELIBERATE INFIDELITY, chosen so a sideloaded
    ship is flyable: a mod's tricobalt becomes an ordinary photon rather than
    nothing at all. It is not a reconstruction of anything BC does. Before
    this, the caller returned in silence AFTER Fire() had already spent the
    round and reloaded the tube, so a mod's torpedoes drained the magazine
    and launched nothing, with no event and no log.

    Returns None only when the fallback itself cannot be imported, which
    means the SDK tree is missing — the caller still declines to fire.
    """
    if script_name in _projectile_modules:
        return _projectile_modules[script_name]

    import importlib
    from engine import dev_mode
    try:
        mod = importlib.import_module(script_name)
    except Exception as _e:
        # Not just ImportError: a Python-2-era module can also raise
        # SyntaxError or AttributeError through the SDK loader's fixups, and
        # every one of those leaves us equally unable to launch.
        dev_mode.log_swallowed(
            "projectile module %r unimportable; substituting %s"
            % (script_name, _FALLBACK_PROJECTILE), _e)
        _announce_once(("projectile", script_name),
                       "torpedo module %s not loadable -- firing %s instead"
                       % (script_name, _FALLBACK_PROJECTILE))
        try:
            mod = importlib.import_module(_FALLBACK_PROJECTILE)
        except Exception as _e2:
            dev_mode.log_swallowed(
                "fallback projectile %s unimportable" % _FALLBACK_PROJECTILE,
                _e2)
            mod = None

    _projectile_modules[script_name] = mod
    return mod


def _reset_projectile_module_cache() -> None:
    """Drop the resolved-module cache. Mission swaps reload the SDK tree and a
    mod install can change what resolves, so a cached failure must not outlive
    either."""
    _projectile_modules.clear()
    _pulse_params_cache.clear()
    _pulse_modules.clear()
    _tube_launch_cache.clear()
    # Not re-resolved here (mid mission-swap teardown): banks and ammo types
    # already built re-read their module on the next native push or K1 entry.
    native_combat.mark_pulse_stale()


# script name -> (module_ok, launch_speed, lifetime) for the native mirror
# (ruling P6). Cleared with _projectile_modules.
_pulse_params_cache: dict = {}

# script name -> the module those params were read from (module_ok 1 only):
# the module a cannon's native launch carries (native_combat.
# push_pulse_params; launch deferral, Task 3). Every K1 entry checks each
# entry against sys.modules and re-pushes a re-imported one
# (native_combat._refresh_stale_launches; fire control native only, M8.3).
_pulse_modules: dict = {}

# script name -> (launch state, launch speed) of a torpedo script, the per-
# type launch cache K1's native tube launch reads (P6 extended to tubes;
# spec 2026-11-02-combat-launch-deferral §4.1): read when an ammo type of the
# script is loaded (native_combat.push_ammo_launch), and pushed to every
# ammo type of that script. Cleared with _projectile_modules.
_tube_launch_cache: dict = {}

# The launch states (mirror.h ammo_launch_state).
LAUNCH_UNCACHED, LAUNCH_CACHED, LAUNCH_UNRESOLVED = range(3)


def tube_launch_params(mod) -> tuple:
    """(state, launch speed) of a resolved torpedo module: LAUNCH_UNRESOLVED
    for None (no module: the launch does not fire), else LAUNCH_CACHED
    and the speed the kernel's launch uses (GetLaunchSpeed(), 0.0 without
    one). What its Create does decides nothing: every launch inside the
    deferral runs it at the boundary (rulings L1, L6). A GetLaunchSpeed that
    raises stays uncached: its launches do not fire (a counted no-fire,
    launch_uncached)."""
    if mod is None:
        return (LAUNCH_UNRESOLVED, 0.0)
    try:
        speed = (float(mod.GetLaunchSpeed()) if hasattr(mod, "GetLaunchSpeed")
                 else 0.0)
    except Exception:       # noqa: BLE001 - uncached: a no-fire
        return (LAUNCH_UNCACHED, 0.0)
    return (LAUNCH_CACHED, speed)


def pulse_module_script(bank) -> str:
    """The projectile script PulseWeapon.Fire would import for `bank`: its
    property's GetModuleName(), or "" (Fire then refuses). `_property` is
    row-owned (Stage 7b): read by attribute, None when never set, so it is
    safe while the bank is still being constructed."""
    prop = bank.GetProperty() if hasattr(bank, "GetProperty") else None
    script = prop.GetModuleName() if (
        prop is not None and hasattr(prop, "GetModuleName")) else ""
    return script or ""


def pulse_module_params(script) -> tuple:
    """(module_ok, launch_speed, lifetime) for the pulse projectile `script`,
    the values native fire control's pulse decision and launch direction
    read (pushed to the cannon's row; missing GetLaunchSpeed reads 0.0,
    missing GetLifetime the 8 s default). module_ok is 0 when the script is
    empty or does not import: that cannon does not fire (k1_no_fire
    pulse_module). Cached once per script, with the module itself
    (_pulse_modules)."""
    hit = _pulse_params_cache.get(script)
    if hit is None:
        mod, hit = _resolve_pulse_module(script)
        _pulse_params_cache[script] = hit
        if mod is not None:
            _pulse_modules[script] = mod
    return hit


def pulse_module(script):
    """The module `script`'s cached params were read from
    (pulse_module_params), or None (not resolved, or not importable)."""
    return _pulse_modules.get(script)


def resolve_pulse_module_params(script) -> tuple:
    """pulse_module_params without the cache (the audit's independent answer)."""
    return _resolve_pulse_module(script)[1]


def _resolve_pulse_module(script) -> tuple:
    """(the module or None, (module_ok, launch_speed, lifetime)) for
    `script`, imported as the cannon's decision imported it."""
    hit = (0, 0.0, 0.0)
    mod = None
    if script:
        import importlib
        from engine import dev_mode
        try:
            mod = importlib.import_module(script)
            speed = (float(mod.GetLaunchSpeed())
                     if hasattr(mod, "GetLaunchSpeed") else 0.0)
            life = (float(mod.GetLifetime()) if hasattr(mod, "GetLifetime")
                    else _PULSE_DEFAULT_LIFETIME)
            hit = (1, speed, life)
        except Exception as _e:  # noqa: BLE001 - announced, a no-fire
            mod = None
            dev_mode.log_swallowed(
                "pulse module %r not resolvable for the native mirror"
                % (script,), _e)
            # No fallback bolt (unlike torpedoes): the cannon stays dead
            # (module_ok 0: its Fire is a counted no-fire, fire control
            # native only, M6), but it says why instead of just never
            # firing -- the line the deleted Python decision printed.
            _announce_once(("projectile", script),
                           "pulse module %s not loadable -- those cannons "
                           "will not fire" % script)
    return mod, hit


# BC's range gate on the pulse launch solve: refuse when the predicted
# intercept is further than this many seconds' worth of effective bolt speed.
_PULSE_RANGE_GATE_SECONDS = 30.0
_PULSE_DEFAULT_LIFETIME = 8.0        # C++ default when the module has no GetLifetime


def _cloak_blocks_fire(weapon_system) -> bool:
    """True when the owning ship is cloaked or mid-cloak, so it cannot fire.

    BC forces all weapons offline for as long as the cloak is engaged — you
    sacrifice offence for invisibility.  ``IsTryingToCloak()`` is true for both
    CLOAKING (fading out) and CLOAKED; a DECLOAKING ship is already committed to
    reappearing and may fire.  Cheap and raise-safe: ships with no cloak (the
    common case) climb to a None subsystem and fall straight through.
    """
    ship = (weapon_system.GetParentShip()
            if hasattr(weapon_system, "GetParentShip") else None)
    if ship is None:
        return False
    getter = getattr(ship, "GetCloakingSubsystem", None)
    if getter is None:
        return False
    cloak = getter()
    return cloak is not None and bool(cloak.IsTryingToCloak())


# warp_state imports ships, which imports this module, so it cannot be bound at
# import time. Resolved once on first use and cached (a lazy import that
# breaks the cycle).
_warp_state_mod = None


def _warp_state():
    global _warp_state_mod
    if _warp_state_mod is None:
        from engine.appc import warp_state
        _warp_state_mod = warp_state
    return _warp_state_mod


def _dewarp_blocks_fire(weapon_system) -> bool:
    """True while the owning ship is sliding onto its warp-in placement
    (warp-in spec 6.1, "During the slide": it holds fire until it has fully
    arrived). Accepts any subsystem in the chain -- GetParentShip climbs.
    Our rule, not recovered BC behaviour."""
    ship = (weapon_system.GetParentShip()
            if ids.implements(weapon_system, "GetParentShip") else None)
    if ship is None:
        return False
    return _warp_state().is_arriving(ship)


def _target_undetectable(weapon_system, target) -> bool:
    """True when the firing ship cannot detect *target* (fully cloaked, nebula
    lock-break, or degraded/offline sensors).

    Mirrors the authoritative per-tick chokepoint in host_loop._advance_combat
    (``can_detect(ship, target)`` → ``bank.StopFiring()``) at the *fire-
    initiation* points, so the warm-up SFX never starts on a shot the damage
    tick would immediately drop. Without this gate, an AI (or held trigger)
    re-firing every tick at a cloaked target produces a start/stop/restart SFX
    loop — the "ship's horn" bug.

    Raise-safe and cheap: a positionless / sensorless fixture reads back the
    fallback sensor range from ``can_detect`` and is therefore detectable, so
    non-cloak tests are unaffected. A weapon with no resolvable parent ship is
    treated as detectable (no gate)."""
    if target is None:
        return False
    ship = (weapon_system.GetParentShip()
            if hasattr(weapon_system, "GetParentShip") else None)
    if ship is None:
        return False
    try:
        from engine.appc.sensor_detection import can_detect
        return not can_detect(ship, target)
    except Exception:
        return False


# ── The weapons are native (C runtime phase 2 Task 11) ──────────────────────
#
# Every App method of the classes below is a C method installed from the
# method table (native/src/host/methods/weapon.def, bodies in
# native/src/host/weapons_native.cc) right after its class body, over the
# weapon's native record (dauntless/combat/subsystem_members.h: the weapon
# parts and kind records); the launch, the weapon events and the fire sound
# are the effect queue's native deliveries there. A patch or override of one
# changes Python callers only; the engine calls the C function.
#
# The fields left as descriptors are the ones Python outside this module
# still writes by attribute, each until its writer moves:
#   * the energy-weapon and tube values ships.py's SetupProperties copies
#     from the hardpoint (`_max_charge`, `_min_firing_charge`,
#     `_normal_discharge_rate`, `_recharge_rate`, `_charge_level`,
#     `_cooldown_time`, `_immediate_delay`, `_reload_delay`, `_max_ready`,
#     `_num_ready`): Task 13 (SetupProperties in C);
#   * the pulse cannon's charge watcher and its check count
#     (`_charge_watcher`, `_watch_checks`: FloatRangeWatcher writes the count
#     onto its owner), which move with the subsystem watchers (a Task 10 fix
#     round).
# Each reads and writes the same record member the C methods do.

# Whose __init__ the C record defaults run for (weapons_native.cc
# InitKind): weapon_init(self, kind) after super().__init__.
_INIT_WEAPON, _INIT_SYSTEM, _INIT_TORPEDO_SYS, _INIT_PHASER_SYS, \
    _INIT_TRACTOR_SYS, _INIT_ENERGY, _INIT_PULSE, _INIT_TUBE = range(8)


# K1Spawn::Kind (k1_fire_control.h): a SPAWN entry's kind operand.
SPAWN_TUBE, SPAWN_PULSE, SPAWN_DUMB = range(3)


def _post_weapon_fired(weapon, target) -> None:
    """ET_WEAPON_FIRED for `weapon`'s shot at `target`: the WEAPON_FIRED
    delivery acting now (it queues itself while the effect queue defers;
    weapons_native.cc)."""
    _host_mod.effect_deliver_now(effect_queue.WEAPON_FIRED, weapon, target)


class _EnergyWeaponFireMixin:
    """BC's EnergyWeapon: the marker of PhaserBank, PulseWeapon and
    TractorBeam (each installs its own C methods: the charge, Fire / CanFire
    / StopFiring, UpdateCharge as the C K0 step, the dwell).

    REMOTE_FIRE_PRIORITY: the remote-fire voice priority the fire sound
    reads (guide §8): 0.5 for pulse and tractor, PhaserBank's 0.6."""

    REMOTE_FIRE_PRIORITY = REMOTE_PULSE_PRIORITY

    # SetupProperties' private writes (see above): Task 13.
    _charge_level = OwnedScalar(float)
    _max_charge = OwnedScalar(float)
    _min_firing_charge = OwnedScalar(float)
    _normal_discharge_rate = OwnedScalar(float)
    _recharge_rate = OwnedScalar(float)


class Weapon(ShipSubsystem):
    """BC leaf emitter -- sdk/Build/scripts/App.py:5758 `class Weapon(ShipSubsystem)`.

    Deliberately NOT a PoweredSubsystem: in BC a weapon has no power, no IsOn
    and no charge. Power lives on the parent WeaponSystem; charge lives on
    EnergyWeapon (App.py:6426-6440), which torpedo tubes do not inherit.
    `CanHit` has one SDK call site, on a PhaserBank
    (Conditions/ConditionInPhaserFiringArc.py:175); the tube lacks it, and
    `IsInArc` has none. The methods are C (methods/weapon.def)."""

    _WEAPON_INIT = _INIT_WEAPON

    def __init__(self, name: str = ""):
        super().__init__(name)
        _host_mod.weapon_init(self, type(self)._WEAPON_INIT)


_c_getters.install(Weapon)


class WeaponSystem(PoweredSubsystem):
    """Weapon system -- has firing state and an optional target.

    Reparented under PoweredSubsystem because every weapon system in BC
    has a power line (sdk/.../App.py:6361). StartFiring arms the BC tick
    and the per-frame dispatch is the native K1 walk
    (host_loop._pump_held_weapons); the leaf emitters PhaserBank,
    PulseWeapon and TractorBeam derive from it here. The methods are C
    (methods/weapon.def)."""

    _WEAPON_INIT = _INIT_SYSTEM

    def __init__(self, name: str = ""):
        super().__init__(name)
        _host_mod.weapon_init(self, type(self)._WEAPON_INIT)


# ── StartFiring, natively: one C body, four kinds (Stage 5b Task 3) ─────────
#
# Each class's StartFiring(target=None, offset=None) is a C method
# descriptor (host_bindings.cc, namespace startfire; the Python bodies are
# frozen in tests/helpers/start_firing_oracle.py), its kind fixed here:
#   * base (WeaponSystem): arm the BC tick -- the gates, the writes, then
#     one immediate K1 update (dt 0);
#   * held (_HeldFireWeaponSystem): no target, nothing to fire at; else base;
#   * torpedo (TorpedoSystem): a finite ammo type with no rounds left posts
#     ET_CANT_FIRE (_post_cant_fire, captured at install) and arms nothing;
#   * tractor (TractorBeamSystem): the gates, then the native engage.
# Each is installed right after its class body (and its method table),
# before any subclass is created: app_surface (engine/core/app_surface.py)
# runs at each class's creation, stubbing a BC method the class lacks.
_c_getters.install(WeaponSystem)
_host_mod.install_start_firing(WeaponSystem, "base")


class TorpedoAmmoType(_host_mod.NativeBase):
    """A loaded torpedo ammo type -- exposes the SDK GetAmmoName surface.

    It owns an Ammo mirror row, so it carries a native base
    (_dauntless_host.NativeBase; C runtime phase 2 Task 5). Its three
    counts stay owned descriptors over that row (no parked Ammo record
    exists yet for a row-less type; not moved by Task 11).

    Real BC Appc has a TorpedoAmmoType class with per-instance ammo properties
    (damage, blast radius, etc.); the engine needs the name for the
    MissionLib.SetTotalTorpsAtStarbase / LoadTorpedoes lookup pattern, which
    compares ``pTorpType.GetAmmoName() == "Photon"``.
    """
    _unlimited = OwnedScalar(bool)
    _available = OwnedScalar(int)
    _max_torpedoes = OwnedScalar(int)

    def __init__(self, name: str, launch_speed: float = 0.0, power_cost: float = 0.0,
                 max_torpedoes=None, script=None):
        native_combat.register(self, "Ammo")
        self._name = name
        # SDK TorpedoRun.py:130 / StationaryAttack.py:78 use launch speed to
        # predict the torpedo's intercept point.
        self._launch_speed = float(launch_speed)
        # SDK Preprocessors.py:563 reads GetPowerCost() to *rate* ammo types.
        self._power_cost = float(power_cost)
        # Projectile module path (SDK App.py:9574), read by
        # AI/Preprocessors.py:566,714.
        self._script = script
        # ``None`` marks an UNDECLARED slot: the reserve is inert. A
        # declared int (incl. 0) is finite and spawns fully loaded.
        self._unlimited = max_torpedoes is None
        self._max_torpedoes = 0 if max_torpedoes is None else int(max_torpedoes)
        self._available = self._max_torpedoes
        native_combat.push_ammo_launch(self)

    def GetAmmoName(self) -> str:
        return self._name

    def GetMaxTorpedoes(self) -> int:
        """SDK App.py:9572 -- this type's capacity."""
        return self._max_torpedoes

    def SetMaxTorpedoes(self, n) -> None:
        # Declaring a max makes the type finite (App.py:9573).
        self._max_torpedoes = int(n)
        self._unlimited = False
        if self._available > self._max_torpedoes:
            self._available = self._max_torpedoes

    def GetTorpedoScript(self):
        return self._script

    def SetTorpedoScript(self, script) -> None:
        self._script = script
        native_combat.push_ammo_launch(self)

    def GetAvailable(self) -> int:
        """Rounds loaded for this type (GetNumAvailableTorpsToType(slot))."""
        return self._available

    def SetAvailable(self, n) -> None:
        n = int(n)
        self._available = n if self._unlimited else max(0, min(n, self._max_torpedoes))

    def AddAvailable(self, delta) -> None:
        """Load (+) or expend (-) rounds, clamped to [0, max]; no-op for an
        unlimited type. K1 logs a launch's AddAvailable(-1) itself
        (k1_fire_control.cc, log_launch): change both."""
        if self._unlimited:
            return
        self._available = max(0, min(self._available + int(delta), self._max_torpedoes))

    def GetLaunchSpeed(self) -> float:
        """SDK TorpedoRun.py:130 -- used to predict torpedo intercept points."""
        return float(self._launch_speed)

    def GetPowerCost(self) -> float:
        """SDK App.py:9570 -- per-shot power debit."""
        return float(self._power_cost)

    def __repr__(self) -> str:
        return f"<TorpedoAmmoType {self._name!r}>"


class TorpedoSystem(WeaponSystem):
    """The torpedo system: the ammo slot table (`_ammo_by_slot`), the
    selected slot and the ship-wide stagger stamp are its record's; its
    methods are C (methods/weapon.def)."""

    _WEAPON_INIT = _INIT_TORPEDO_SYS


# StartFiring: the torpedo kind, after the method table (it captures the C
# `_post_cant_fire`).
_c_getters.install(TorpedoSystem)
_host_mod.install_start_firing(TorpedoSystem, "torpedo")


# Global phaser fire-range gate. Reconstructed from disassembly:
# Appc.dll exposes PhaserBank_GetMaxPhaserRange (sdk/.../App.py:11511) as
# a per-bank getter that nothing in the SDK ever sets — the engine fills
# it in internally from a single global ("phaser beam range normalisation"
# at 0x008E53DC). Player observation in stock BC (Galaxy class, HUD reading
# ~123 km when phasers still engaged) gives 700 GU = 122.5 km. Per-bank
# MaxDamageDistance (60.0 for Galaxy, 70.0 for Sovereign, etc.) controls
# damage falloff shape, not the firing gate.
PHASER_MAX_RANGE_GU = 700.0

# Tractor-beam engagement range.  BC's tractor emitters carry a per-bank
# MaxDamageDistance ≈ 118-120 GU (galaxy.py AftTractor2 = 118, vorcha = 120);
# unlike phasers there is no single engine-wide constant, so we gate the whole
# system on a representative 120 GU.  A target drifting past this drops the
# beam (the K1 tractor walk re-checks it every tick; the ENGAGE intent
# persists so the beam re-acquires when back in range). Its one home: pushed
# to the native kernel as a global (native_combat._globals).
#
# No other engagement gate: the target's shields do NOT matter. Measured on
# the original exe (stbc-oracle bible §7.5 R1, `tractor_engage_r20_noshields`
# against `tractor_engage_r20`): a Galaxy's projector locks a shielded target
# within one sample of StartFiring exactly as it does an unshielded one.
TRACTOR_MAX_RANGE_GU = 120.0




def _same_set(a, b) -> bool:
    """True iff `a` and `b` stand in the SAME set (identity). A setless
    object on either side shares a set with nothing. Interim weapon guard --
    see _target_within_range_gu."""
    from engine.systems import frames
    set_a = frames.containing_set(a)
    return set_a is not None and set_a is frames.containing_set(b)




def _target_within_range_gu(ship, target, max_range_gu: float) -> bool:
    """True iff `target` is within `max_range_gu` game units of `ship`.

    Shared fire-range gate for energy-weapon aggregators.  Legacy fixture
    support: if either object lacks GetWorldLocation, returns True so
    non-positional tests keep their previous behaviour.

    INTERIM GUARD (system-frames Plan 2, controller Ruling 5): a target whose
    containing set is not the SAME set as the firing ship's -- including a
    setless object on either side -- is out of range. The distance below is
    a raw set-local compare, meaningless across sets, and a cross-set beam is
    no longer drawn, so without this a bank could damage a ship in another
    set whose raw numbers happen to coincide. This is a stopgap until
    frame-aware weapon engagement lands (design spec §6 widening list); it
    makes a ship unable to phaser/tractor a target in a sibling region even
    when physically close. Same-set behaviour is unchanged.
    """
    if ship is None or target is None:
        return False
    if not hasattr(ship, "GetWorldLocation") or not hasattr(target, "GetWorldLocation"):
        return True
    if not _same_set(ship, target):
        return False
    sp = ship.GetWorldLocation()
    tp = target.GetWorldLocation()
    dx, dy, dz = tp.x - sp.x, tp.y - sp.y, tp.z - sp.z
    dist_sq = dx*dx + dy*dy + dz*dz
    return dist_sq <= max_range_gu * max_range_gu


class _HeldFireWeaponSystem(WeaponSystem):
    """Energy-emitter aggregator base (PhaserSystem, PulseWeaponSystem,
    TractorBeamSystem): StartFiring's held kind; its `_can_engage` fire-range
    hook is WeaponSystem's (no gate), PhaserSystem's the global range."""


_host_mod.install_start_firing(_HeldFireWeaponSystem, "held")


class PhaserSystem(_HeldFireWeaponSystem):
    # Power-level constants from sdk/.../App.py:6444-6446 (three levels).
    # PP_LOW is the "disable, don't destroy" mode (combat.apply_hit's
    # `damage_hull`).
    PP_LOW = 0
    PP_MEDIUM = 1
    PP_HIGH = 2
    _WEAPON_INIT = _INIT_PHASER_SYS


_c_getters.install(PhaserSystem)


class PulseWeaponSystem(_HeldFireWeaponSystem):
    """Pulse-weapon (disruptor/cannon) aggregator: no fire-range gate (a
    bolt's lifetime bounds its range)."""


class TractorBeamSystem(_HeldFireWeaponSystem):
    """Tractor-beam aggregator: a UI toggle (StartFiring = engage,
    StopFiring = toggle-off) whose fire decisions are the native K1
    kernel's (k1_fire_control.h, THE TRACTOR WALK); the tractor force
    applies the mode (tractor_force.h). Its mode, firing-edge latch,
    emitter cursor and captured engagement are its record's
    (SubsystemTractorSystem); StopFiring's firing-edge sync is C, the twin
    of K1's tractor_sync."""
    # q10 ground truth (tools/probes/results/q10_battery_drain.txt): the
    # tractor is a DIRECT main-battery siphon, unscaled by the power slider.
    DRAWS_DIRECT_FROM_MAIN = OwnedClassDefault(bool, True)

    # Tractor-beam mode constants from sdk/.../App.py:6774-6779.
    TBS_HOLD          = 0
    TBS_TOW           = 1
    TBS_PULL          = 2
    TBS_PUSH          = 3
    TBS_DOCK_STAGE_1  = 4
    TBS_DOCK_STAGE_2  = 5
    _WEAPON_INIT = _INIT_TRACTOR_SYS


_c_getters.install(TractorBeamSystem)
_host_mod.install_start_firing(TractorBeamSystem, "tractor")


class PhaserBank(_EnergyWeaponFireMixin, WeaponSystem):
    """Individual phaser emitter under a parent PhaserSystem. Its drain is
    the PhaserSystem's power-level table (PHASER_DISCHARGE_BY_POWER_LEVEL,
    pushed to K0), not NormalDischargeRate."""
    REMOTE_FIRE_PRIORITY = REMOTE_PHASER_PRIORITY   # 0.6; pulse/tractor stay 0.5
    _WEAPON_INIT = _INIT_ENERGY


_c_getters.install(PhaserBank)


class PulseWeapon(_EnergyWeaponFireMixin, WeaponSystem):
    """Individual pulse-weapon emitter under a parent PulseWeaponSystem: an
    energy weapon's charge plus a per-shot cooldown (SetCooldownTime). Its
    charge watcher (Conditions/ConditionPulseReady.py:163) watches the
    charge FRACTION; K0 commits its value and queues the crossings."""
    # SetupProperties' private write (see above): Task 13.
    _cooldown_time = OwnedScalar(float)
    # The charge watcher and its check count (see above): they move with
    # the subsystem watchers.
    _watch_checks = OwnedScalar(int)
    _charge_watcher = native_combat.ChargeWatcherField()
    _WEAPON_INIT = _INIT_PULSE

    def __init__(self, name: str = ""):
        super().__init__(name)
        self._watch_checks: int = 0
        self._charge_watcher = FloatRangeWatcher(owner=self)


_c_getters.install(PulseWeapon)


class TractorBeam(_EnergyWeaponFireMixin, WeaponSystem):
    """Individual tractor-beam emitter under a parent TractorBeamSystem:
    the energy weapon's charge model, held without discharge (K0's hold
    step: dropped when the parent is off or starved)."""
    _WEAPON_INIT = _INIT_ENERGY


_c_getters.install(TractorBeam)


# ── Torpedo fire gates (Task 7, audited) ────────────────────────────────────
# BC's targeted torpedo fire resolves a static aim point (no lead/intercept)
# and rejects it outside a square +/-30 degree cone about the tube's authored
# Direction, checked yaw and pitch INDEPENDENTLY.  Neither step touches the
# launch trajectory itself (that stays BC-faithful per Task 6: straight out
# the tube's Direction, aim never steers the shot) -- they are pure FIRE
# gates: fail either and the tube posts ET_WEAPON_FIRE_FAILED and does not
# launch at all.

_TORPEDO_CONE_HALF_ANGLE = 0.5235984   # BC's literal, NOT math.radians(30)


class TorpedoTube(Weapon):
    """Individual launcher under a parent TorpedoSystem. Reload model
    recovered from stbc.exe (docs/reference/gameplay/combat-and-damage.md:
    740-830): one game-clock reload slot per MaxReady, ImmediateDelay a
    CanFire refire gate, ReloadDelay the per-slot cooldown. The ready count,
    the delays, the slots and the skew flag are its record's
    (SubsystemTube); the methods are C (methods/weapon.def)."""
    # SetupProperties' private writes (see above): Task 13. `_max_ready`'s
    # write also fits both slot lists to it (OwnedMaxReady).
    _num_ready = OwnedScalar(int)
    _max_ready = OwnedMaxReady()
    _immediate_delay = OwnedScalar(float)
    _reload_delay = OwnedScalar(float)
    _WEAPON_INIT = _INIT_TUBE


_c_getters.install(TorpedoTube)
