"""THE FROZEN ORACLES of the defensive-cloak controller and the warp-state
walk (native App layer Stage 4c Task 5, spec docs/superpowers/specs/
2026-11-15-native-app-stage4c-rosters-design.md sections 2.5 and R5; Stage
4d Task 3, spec 2026-11-16-native-app-stage4d-main-design.md section 2.3 and
R6).

The defensive cloak is frozen WHOLE (Stage 4d Task 3 moved its body to C++,
native/src/combat/src/defensive_cloak.cc): verbatim copies of
``engine.appc.defensive_cloak``'s constants, its own per-ship state (the
``_defensive`` id set and the ``_elapsed`` / ``_cooldown`` dicts, here plain
Python containers), ``reset_defensive_cloak_state``, ``_forget``,
``is_defensive``, ``_functional_cloak``, ``_hull_pct``, ``_dev_log``, the
walk ``tick_defensive_cloak`` as it stood before the native rosters (a
snapshot ``list(iter_ships())``, every ship's ``_update_ship``, then the
state pruned against the ids of that list), ``_update_ship`` and
``_reserve_recovered``; and of ``CloakingSubsystem.StartCloaking`` /
``StopCloaking`` (``_start_cloaking`` / ``_stop_cloaking``: the state change
the native step makes and the side effects it queues: ``_cloak_dev_log`` /
``_fire`` / ``_play_cloak_sfx`` / ``_stop_weapons``, the CloakingSubsystem
bodies as they stood before C runtime phase 2 Task 10 moved them to C
(native/src/host/subsystem_deliveries.cc), frozen here as functions of the
cloak).
Nothing here imports an engine body it replaces (R6).

The warp-state walk is frozen WHOLE too (Stage 4d Task 5 moves its bodies
to C++, native/src/combat/src/warp_in_step.cc): ``engine.appc.warp_state.
tick_warp_states`` as it stood before the native rosters (the
``iter_ships()`` GENERATOR, Python running between members, each ship's
``_warp_subsystem``), and verbatim copies of
``WarpEngineSubsystem.step_dewarp_drive`` / ``tick_transition`` /
``_hold_ship`` / ``_end_dewarp_drive`` with its class constants, called on
the subsystem. The slide's state is the oracle's OWN mutable copy
(``_Drive``), seeded from the subsystem's ``_dewarp_drive`` (the row) at each
visit and written back whole after the step, so ``drive.elapsed += dt``
reads as it did on the old mutable ``_DewarpDrive``; every other write is
the body's own write, through the record's test-only raw write
(``sub_members.put``: T20 slice 20-WE moved the four members into the warp
engine's kind record; representation only, the logic is untouched).
Nothing here imports an engine body it replaces (R6).

FROZEN: nothing here is maintained alongside the engine. It is the reference
tests/unit/test_stage4d_defensive_cloak.py and tests/unit/
test_stage4c_cloak_warp_walks.py compare against. ⚠️ A change to the
controller's or the walk's behaviour changes this oracle IN THE SAME COMMIT,
or the differentials no longer prove anything.
"""
from tests.helpers import sub_members as _sm
import engine.dev_mode as dev_mode
from engine.appc import native_combat
from engine.appc.math import TGPoint3
from engine.appc.ship_iter import iter_ships
from engine.appc.subsystems import WarpEngineSubsystem
from tests.helpers import state_probe
from tests.helpers import ship_members

# ── The defensive-cloak controller (engine/appc/defensive_cloak.py, frozen) ──

# Hull-condition thresholds (fraction 0..1). Hysteresis gap prevents thrash.
CLOAK_HULL_THRESHOLD: float = 0.35     # hide below this
FIT_TO_FIGHT_THRESHOLD: float = 0.70   # re-engage at/above this
CLOAK_REENTRY_RESERVE_FRACTION: float = 0.5
DEFENSIVE_CLOAK_TIMEOUT_S: float = 60.0
DEFENSIVE_CLOAK_COOLDOWN_S: float = 60.0

# Per-ship mode: ships present in this set are DEFENSIVE (hiding). Absent == NORMAL.
_defensive: set = set()
# id(ship) -> seconds spent in the current DEFENSIVE episode (timeout accrual).
_elapsed: dict = {}
# id(ship) -> seconds remaining before a timed-out ship may re-enter DEFENSIVE.
_cooldown: dict = {}


def reset_defensive_cloak_state() -> None:
    """Clear all per-ship state."""
    _defensive.clear()
    _elapsed.clear()
    _cooldown.clear()


def _forget(sid: int, cooldown: float = 0.0) -> None:
    """Release a ship from DEFENSIVE: drop its mode + timeout accrual, and
    optionally start a re-hide cooldown."""
    _defensive.discard(sid)
    _elapsed.pop(sid, None)
    if cooldown > 0.0:
        _cooldown[sid] = cooldown


def is_defensive(ship) -> bool:
    """True while this ship is hiding-to-repair."""
    return id(ship) in _defensive


def _functional_cloak(ship):
    """The ship's cloaking subsystem if present and usable, else None."""
    get = getattr(ship, "GetCloakingSubsystem", None)
    cloak = get() if callable(get) else None
    if cloak is None:
        return None
    if cloak.IsDisabled() or cloak.IsDestroyed():
        return None
    return cloak


def _hull_pct(ship):
    hull = ship.GetHull() if hasattr(ship, "GetHull") else None
    if hull is None:
        return None
    return hull.GetConditionPercentage()


def _dev_log(ship, verb: str) -> None:
    if not dev_mode.is_enabled():
        return
    name = ship.GetName() if hasattr(ship, "GetName") else "<ship>"
    print("[cloak] %s -> %s" % (name, verb))


# CloakingSubsystem.StartCloaking / StopCloaking (engine/appc/subsystems.py),
# frozen as called on `cloak`.
_CLOAK_DECLOAKED, _CLOAK_CLOAKING, _CLOAK_CLOAKED, _CLOAK_DECLOAKING = 0, 1, 2, 3


# The deleted CloakingSubsystem effect bodies (engine/appc/subsystems.py
# before Task 10), frozen as functions of `cloak`.
def _cloak_dev_log(cloak, verb: str) -> None:
    if not dev_mode.is_enabled():
        return
    ship = cloak.GetParentShip() if hasattr(cloak, "GetParentShip") else None
    name = ship.GetName() if (ship is not None and hasattr(ship, "GetName")) else "<ship>"
    print(f"[cloak] {name} -> {verb}")


def _fire(cloak, event_attr: str) -> None:
    from engine.appc import contact_refresh
    contact_refresh.mark_dirty("cloak")
    try:
        import App
        ship = cloak.GetParentShip() if hasattr(cloak, "GetParentShip") else None
        owner = ship if ship is not None else cloak
        evt = App.TGEvent_Create()
        evt.SetEventType(getattr(App, event_attr))
        evt.SetSource(owner)
        evt.SetDestination(owner)
        App.g_kEventManager.AddEvent(evt)
    except Exception as _e:
        dev_mode.log_swallowed("subsystem event broadcast", _e)


def _stop_weapons(cloak) -> None:
    try:
        ship = cloak._climb_to_ship() if hasattr(cloak, "_climb_to_ship") else None
        if ship is None:
            return
        for getter in ("GetPhaserSystem", "GetPulseWeaponSystem",
                       "GetTorpedoSystem"):
            fn = getattr(ship, getter, None)
            system = fn() if callable(fn) else None
            if system is not None and hasattr(system, "StopFiring"):
                system.StopFiring()
    except Exception as _e:
        dev_mode.log_swallowed("cloak weapons stop", _e)


def _play_cloak_sfx(cloak, name: str) -> None:
    try:
        import App
        mgr = getattr(App, "g_kSoundManager", None)
        if mgr is None:
            return
        snd = mgr.GetSound(name)
        if snd is None:
            return
        ship = cloak._climb_to_ship() if hasattr(cloak, "_climb_to_ship") else None
        if ship is not None and hasattr(ship, "GetWorldLocation"):
            loc = ship.GetWorldLocation()
            snd.Play(position=(loc.x, loc.y, loc.z))
        else:
            snd.Play()
    except Exception as _e:
        dev_mode.log_swallowed("cloak sfx", _e)


def _start_cloaking(cloak) -> None:
    if state_probe.read(cloak, "_cloak_state") in (_CLOAK_CLOAKED,
                                                  _CLOAK_CLOAKING):
        return
    _sm.put(cloak, _cloak_state=_CLOAK_CLOAKING)
    _sm.put(cloak, _transition_elapsed=0.0)
    _cloak_dev_log(cloak, "cloaking")
    _fire(cloak, "ET_CLOAK_BEGINNING")
    _play_cloak_sfx(cloak, "Cloak")
    _stop_weapons(cloak)


def _stop_cloaking(cloak) -> None:
    if state_probe.read(cloak, "_cloak_state") in (_CLOAK_DECLOAKED,
                                                  _CLOAK_DECLOAKING):
        return
    _sm.put(cloak, _cloak_state=_CLOAK_DECLOAKING)
    _sm.put(cloak, _transition_elapsed=0.0)
    _cloak_dev_log(cloak, "decloaking")
    _fire(cloak, "ET_DECLOAK_BEGINNING")
    _play_cloak_sfx(cloak, "Uncloak")


def tick_defensive_cloak(dt: float) -> None:
    """Per-frame controller. Runs BEFORE tick_all_ai each frame; ships it marks
    DEFENSIVE have their SDK AI suppressed by tick_all_ai this frame."""
    ships = list(iter_ships())
    for ship in ships:
        _update_ship(ship, dt)

    # Drop state for ships that left play so the dicts can't grow unbounded
    live = {id(s) for s in ships}
    _defensive.intersection_update(live)
    for d in (_elapsed, _cooldown):
        for sid in [k for k in d if k not in live]:
            del d[sid]


def _update_ship(ship, dt) -> None:
    sid = id(ship)
    ai = ship.GetAI() if hasattr(ship, "GetAI") else None
    if ai is None:                       # never the player
        _forget(sid)
        return
    cloak = _functional_cloak(ship)
    if cloak is None:                    # cloak lost / no cloak -> leave DEFENSIVE
        _forget(sid)
        return
    hull_pct = _hull_pct(ship)
    if hull_pct is None:
        return

    if sid in _defensive:
        elapsed = _elapsed.get(sid, 0.0) + float(dt)
        _elapsed[sid] = elapsed
        # Exit conditions (forced-out / healed / timed-out).
        if not cloak.IsTryingToCloak():             # forced out (reserve dry) or lost
            _forget(sid)
            _dev_log(ship, "re-engaging (forced out)")
            return
        if hull_pct >= FIT_TO_FIGHT_THRESHOLD:      # healed
            _stop_cloaking(cloak)
            _forget(sid)
            _dev_log(ship, "re-engaging (repaired %d%%)" % int(hull_pct * 100))
            return
        if elapsed >= DEFENSIVE_CLOAK_TIMEOUT_S:     # hidden too long -> come out and fight
            _stop_cloaking(cloak)
            _forget(sid, cooldown=DEFENSIVE_CLOAK_COOLDOWN_S)
            _dev_log(ship, "re-engaging (timeout)")
        return

    # NORMAL: run down any post-timeout re-hide cooldown.
    if sid in _cooldown:
        _cooldown[sid] -= float(dt)
        if _cooldown[sid] <= 0.0:
            _cooldown.pop(sid, None)

    # Enter: crippled + in combat (has a target), reserve recovered, not cooling down.
    target = ship.GetTarget() if hasattr(ship, "GetTarget") else None
    if hull_pct < CLOAK_HULL_THRESHOLD and target is not None:
        if sid in _cooldown:                         # still fighting off a recent timeout
            return
        if not _reserve_recovered(ship):
            return
        _start_cloaking(cloak)
        _defensive.add(sid)
        _elapsed[sid] = 0.0
        _dev_log(ship, "defensive hide (hull %d%%)" % int(hull_pct * 100))


def _reserve_recovered(ship) -> bool:
    """Anti-thrash gate for entering DEFENSIVE (see CLOAK_REENTRY_RESERVE_FRACTION).
    No PowerSubsystem / no usable backup limit -> ungated (existing behavior)."""
    get_power = getattr(ship, "GetPowerSubsystem", None)
    power = get_power() if callable(get_power) else None
    if power is None:
        return True
    limit = power.GetBackupBatteryLimit() if hasattr(power, "GetBackupBatteryLimit") else None
    if not limit:                        # None or 0/unavailable -> ungated
        return True
    reserve = power.GetBackupBatteryPower() if hasattr(power, "GetBackupBatteryPower") else 0.0
    return reserve >= CLOAK_REENTRY_RESERVE_FRACTION * limit


# ── The warp-state walk (engine/appc/warp_state.py and WarpEngineSubsystem,
# frozen) ────────────────────────────────────────────────────────────────

WES_NOT_WARPING = 0
DEWARP_DRIVE_SECONDS = 2.0
_LAND_EPSILON = 1e-9


class _Drive:
    """The oracle's own mutable copy of one warp-in slide (the old
    ``_DewarpDrive``): exit point -> placement, held at `rotation`."""
    __slots__ = ("start", "end", "rotation", "elapsed")

    def __init__(self, start, end, rotation, elapsed):
        self.start = start
        self.end = end
        self.rotation = rotation
        self.elapsed = elapsed


def _drive_of(sub):
    """`sub`'s slide seeded from its row, or None."""
    v = state_probe.read(sub, "_dewarp_drive")
    if v is None:
        return None
    return _Drive(v.start, v.end, v.rotation, v.elapsed)


def _warp_subsystem(ship):
    """The ship's WarpEngineSubsystem, or None. Ships can legitimately be built
    without one, and GetWarpEngineSubsystem() then returns a real None."""
    sub = ship.GetWarpEngineSubsystem()
    return sub if isinstance(sub, WarpEngineSubsystem) else None


def tick_warp_states(dt: float) -> None:
    """Advance every ship's warp-in slide, then its pending dewarp transition
    (see WarpEngineSubsystem.TransitionToState)."""
    for ship in iter_ships():
        sub = _warp_subsystem(ship)
        if sub is not None:
            step_dewarp_drive(sub, dt)
            tick_transition(sub, dt)


def _hold_ship(drive, ship, pos) -> None:
    ship.SetTranslate(pos)
    ship.SetMatrixRotation(drive.rotation)
    zero = TGPoint3(0.0, 0.0, 0.0)
    ship._publish_velocity(zero)
    ship.SetAngularVelocity(zero)
    ship_members.put(ship, _current_speed=0.0)
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.0, 0.0, 0.0))


def _end_dewarp_drive(sub) -> None:
    _sm.put(sub, _dewarp_drive=None, _placement=None)
    native_combat.push_arriving(sub.GetParentShip())


def _encode(drive) -> tuple:
    """The slide's 16 numbers, the record's layout (start, end, the
    rotation's nine entries row-major, elapsed; the deleted
    ``_DewarpDrive.encode``)."""
    a, b = drive.start, drive.end
    return ((a.x, a.y, a.z, b.x, b.y, b.z)
            + tuple(drive.rotation.as_tuple()) + (drive.elapsed,))


def step_dewarp_drive(sub, dt: float) -> None:
    """Advance the warp-in slide by `dt` seconds of game time; on landing
    snap exactly onto the placement and clear it. A dead / dying / setless
    ship is released without being moved."""
    drive = _drive_of(sub)
    if drive is None:
        return
    ship = sub.GetParentShip()
    if (ship is None or ship.IsDead() or ship.IsDying()
            or ship.GetContainingSet() is None):
        _end_dewarp_drive(sub)
        return
    drive.elapsed += float(dt)
    t = drive.elapsed / DEWARP_DRIVE_SECONDS
    if drive.elapsed >= DEWARP_DRIVE_SECONDS - _LAND_EPSILON:
        _hold_ship(drive, ship, drive.end)
        _end_dewarp_drive(sub)
        return
    k = t * t * (3.0 - 2.0 * t)
    a, b = drive.start, drive.end
    _hold_ship(drive, ship, TGPoint3(a.x + (b.x - a.x) * k,
                                     a.y + (b.y - a.y) * k,
                                     a.z + (b.z - a.z) * k))
    # The oracle's copy, written back whole.
    _sm.put(sub, _dewarp_drive=_encode(drive))


def tick_transition(sub, dt: float) -> None:
    """Advance a pending dewarp transition; land on WES_NOT_WARPING when it
    expires."""
    remaining = state_probe.read(sub, "_transition_remaining")
    if remaining is None:
        return
    remaining -= float(dt)
    if remaining <= _LAND_EPSILON:
        _sm.put(sub, _warp_state=WES_NOT_WARPING,
                        _transition_remaining=None)
    else:
        _sm.put(sub, _transition_remaining=remaining)
