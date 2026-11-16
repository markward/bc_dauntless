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
the native step makes and the side effects it queues, calling the cloak's
own ``_cloak_dev_log`` / ``_fire`` / ``_play_cloak_sfx`` / ``_stop_weapons``).
Nothing here imports an engine body it replaces (R6).

The warp-state walk is still the Stage 4c copy: ``engine.appc.warp_state.
tick_warp_states`` (the ``iter_ships()`` GENERATOR, Python running between
members) with its per-ship bodies imported from the engine, where they stay
until Stage 4d Task 5 moves them.

FROZEN: nothing here is maintained alongside the engine. It is the reference
tests/unit/test_stage4d_defensive_cloak.py and tests/unit/
test_stage4c_cloak_warp_walks.py compare against. ⚠️ A change to the
controller's or the walk's behaviour changes this oracle IN THE SAME COMMIT,
or the differentials no longer prove anything.
"""
import engine.dev_mode as dev_mode
from engine.appc import warp_state as _ws
from engine.appc.ship_iter import iter_ships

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


def _start_cloaking(cloak) -> None:
    if cloak._cloak_state in (_CLOAK_CLOAKED, _CLOAK_CLOAKING):
        return
    cloak._cloak_state = _CLOAK_CLOAKING
    cloak._transition_elapsed = 0.0
    cloak._cloak_dev_log("cloaking")
    cloak._fire("ET_CLOAK_BEGINNING")
    cloak._play_cloak_sfx("Cloak")
    cloak._stop_weapons()


def _stop_cloaking(cloak) -> None:
    if cloak._cloak_state in (_CLOAK_DECLOAKED, _CLOAK_DECLOAKING):
        return
    cloak._cloak_state = _CLOAK_DECLOAKING
    cloak._transition_elapsed = 0.0
    cloak._cloak_dev_log("decloaking")
    cloak._fire("ET_DECLOAK_BEGINNING")
    cloak._play_cloak_sfx("Uncloak")


def tick_defensive_cloak(dt: float) -> None:
    """Per-frame controller. Runs BEFORE tick_all_ai each frame; ships it marks
    DEFENSIVE have their SDK AI suppressed by tick_all_ai this frame."""
    ships = list(iter_ships())
    for ship in ships:
        _update_ship(ship, dt)

    # Drop state for ships that left play so the dicts can't grow unbounded
    # (mirrors collision_avoidance.tick_collision_avoidance).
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


# ── The warp-state walk (Stage 4c copy; bodies still the engine's) ──────────

def tick_warp_states(dt: float) -> None:
    """Advance every ship's warp-in slide, then its pending dewarp transition
    (see WarpEngineSubsystem.TransitionToState)."""
    for ship in iter_ships():
        sub = _ws._warp_subsystem(ship)
        if sub is not None:
            sub.step_dewarp_drive(dt)
            sub.tick_transition(dt)
