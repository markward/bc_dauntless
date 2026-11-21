"""Engine-side defensive cloak-to-repair controller.

A crippled cloak-capable AI ship breaks off, cloaks, and repairs in hiding, then
re-engages once healed or is flushed out by reserve exhaustion (Part B). This is
an engine behavior overlaid on the SDK AI (same pattern as collision_avoidance):
while a ship is DEFENSIVE its SDK AI will be suppressed (tick_all_ai skips it,
Task 3), so the SDK CloakShip/focus lifecycle never fights this controller for
the cloak.

Spec: docs/superpowers/specs/2026-07-07-cloak-survival-resource-design.md.

THE DECISION IS NATIVE (native App layer Stage 4d Task 3, spec docs/
superpowers/specs/2026-11-16-native-app-stage4d-main-design.md §2.3; our
design): tick_defensive_cloak runs native/src/combat/src/defensive_cloak.cc
over the Ships roster, the old `_update_ship` statement by statement. The
per-ship state is the ship's mirror row (def_hiding, def_elapsed,
def_cooldown; the old `_defensive` id set and `_elapsed` / `_cooldown`
dicts); the AI roster reads def_hiding natively (aitree.cc). Where the old
body called StartCloaking / StopCloaking the step writes the cloak's state
and queues the rest (CLOAK_BEGIN / DECLOAK_BEGIN: CloakingSubsystem.
_cloak_begin_effects / _decloak_begin_effects), and its dev trace as DEF_LOG
(deliver_log); all are delivered at the end of the call's own effect-queue
session, before gl.ai. Accepted (R1): every handler runs after the whole
walk, and a ship already reads as hiding when its ET_CLOAK_BEGINNING handler
runs. The frozen Python body: tests/helpers/cloak_warp_oracle.py.
"""
import engine.dev_mode as dev_mode

# The native step and the rows (CLAUDE.md, Build layout: the engine needs
# the host module; a missing one fails at the first call, never at import).
try:
    import _dauntless_host as _host
except ImportError:  # pragma: no cover - the engine needs the host module
    _host = None

# ⚠️ The five tunables below are TWINNED in native/src/combat/include/
# dauntless/combat/defensive_cloak.h (kCloakHullThreshold ...): the native
# step decides with those. Change both (test_stage4d_defensive_cloak.py
# compares them).
# Hull-condition thresholds (fraction 0..1). Hysteresis gap prevents thrash.
CLOAK_HULL_THRESHOLD: float = 0.35     # hide below this
FIT_TO_FIGHT_THRESHOLD: float = 0.70   # re-engage at/above this

# Anti-thrash re-entry gate (fraction 0..1 of the backup reserve's limit). A
# ship forced out of DEFENSIVE by reserve exhaustion (Part B) has a ~0 reserve;
# without this gate it would immediately re-enter (still crippled, still
# targeted) and re-fire StartCloaking every few frames -- an audible/visual
# strobe that also defeats the "flushed out -> fight" behavior. Requiring the
# reserve to rebuild past this fraction before re-cloaking forces the ship to
# fight via its SDK AI while its reactor recovers: a weak reactor rebuilds
# slowly and stays out longer, a healthy one can hide again sooner.
CLOAK_REENTRY_RESERVE_FRACTION: float = 0.5

# Max seconds a ship may stay defensively cloaked in one episode. AI ships were
# hiding indefinitely; a hard cap forces them back out to fight. After a timeout
# the ship is held out of DEFENSIVE for DEFENSIVE_CLOAK_COOLDOWN_S so a healthy
# ship (reserve still full) can't just re-cloak on the next frame, which would
# make the timeout meaningless. Both tunable by eye.
DEFENSIVE_CLOAK_TIMEOUT_S: float = 60.0
DEFENSIVE_CLOAK_COOLDOWN_S: float = 60.0

# DEF_LOG's codes (defensive_cloak.h DefensiveLog), each its trace line.
LOG_FORCED_OUT, LOG_REPAIRED, LOG_TIMEOUT, LOG_HIDE = 0, 1, 2, 3


def reset_defensive_cloak_state() -> None:
    """Clear all per-ship state (every row's). For test isolation / mission
    swap (mirrors collision_avoidance.reset_avoidance_state). Takes no
    native entry: callable on an unconfigured mirror (the test-only
    `_unconfigure()`)."""
    if _host is not None:
        _host.combat_defensive_cloak_reset()


def _slot(ship):
    d = getattr(ship, "__dict__", None)
    return d.get("_nslot") if d is not None else None


def state_of(ship) -> tuple:
    """(hiding, elapsed or None, cooldown or None): the ship's controller
    state, read from its row (elapsed only while hiding, as the old
    `_elapsed`). A ship with no row has none."""
    h = _slot(ship)
    st = None if h is None or _host is None else \
        _host.combat_defensive_cloak_state(h)
    if st is None:
        return (False, None, None)
    hiding, elapsed, cooldown = st
    return (hiding, elapsed if hiding else None, cooldown)


def is_defensive(ship) -> bool:
    """True while this ship is hiding-to-repair. tick_all_ai skips the SDK AI of
    such ships so the two cloak drivers never conflict (natively: the row's
    def_hiding, aitree.cc)."""
    return state_of(ship)[0]


#: What each refusal means (defensive_cloak.h THE REFUSALS), for its line.
_REFUSAL_TEXT = {
    "rowless_ship": "a ship with no mirror row is not decided (R4)",
    "not_stock": "class %s overrides a method the native step stands in for "
                 "(ShipClass GetAI / GetTarget / GetHull / "
                 "GetCloakingSubsystem / GetPowerSubsystem; a cloak's "
                 "IsDisabled / IsDestroyed / IsTryingToCloak / StartCloaking "
                 "/ StopCloaking; a hull's GetConditionPercentage / "
                 "GetMaxCondition; a plant's GetBackupBatteryLimit / "
                 "GetBackupBatteryPower / GetProperty / _prop_f), or the "
                 "stock one was patched: its ships are refused (R5)",
    "cloak_ref": "a ship's cloak has no mirror row: that ship is not decided",
    "hull": "a ship's hull has no mirror row, or its max condition cannot "
            "be read: that ship is not decided",
    "power": "a ship's power plant has no mirror row, or its PowerProperty "
             "values are not mirrored: that ship is not decided",
}
_counts = {k: 0 for k in _REFUSAL_TEXT}


def counts() -> dict:
    """The refusals since the last reset_module(), every reason present."""
    return dict(_counts)


def reset_module() -> None:
    """Test isolation (native_combat.reset() calls it): the counts zeroed."""
    for k in _counts:
        _counts[k] = 0


def _log_once(why, name=None) -> None:
    from engine.appc import native_combat
    text = _REFUSAL_TEXT[why]
    if name is not None:
        text = text % name
    native_combat._log_once(("defensive_cloak", why, name),
                            "defensive cloak: " + text)


def _log_not_stock(handle) -> None:
    """The NOT_STOCK line, once per class, naming it."""
    from engine.appc import native_combat
    obj = native_combat.row_object(handle)
    _log_once("not_stock", type(obj).__name__ if obj is not None else "?")


def _dev_log(ship, verb: str) -> None:
    if not dev_mode.is_enabled():
        return
    name = ship.GetName() if hasattr(ship, "GetName") else "<ship>"
    print("[cloak] %s -> %s" % (name, verb))


def deliver_log(ship, code, pct) -> None:
    """DEF_LOG: the controller's dev trace line for `code`."""
    if code == LOG_FORCED_OUT:
        _dev_log(ship, "re-engaging (forced out)")
    elif code == LOG_REPAIRED:
        _dev_log(ship, "re-engaging (repaired %d%%)" % int(pct * 100))
    elif code == LOG_TIMEOUT:
        _dev_log(ship, "re-engaging (timeout)")
    else:
        _dev_log(ship, "defensive hide (hull %d%%)" % int(pct * 100))


def tick_defensive_cloak(dt: float) -> None:
    """Per-frame controller. Runs BEFORE tick_all_ai each frame; ships it marks
    DEFENSIVE have their SDK AI suppressed by tick_all_ai this frame.

    One native step over the whole Ships roster (multiplicity kept), then
    its entries delivered at the end of this call's own effect-queue
    session (see the module docstring). Refusals are counted and logged
    once; the step never falls back to Python (R4, R5)."""
    from engine.appc import effect_queue, native_combat
    with effect_queue.session():
        try:
            refused, not_stock = _host.combat_defensive_cloak_step(
                float(dt), dev_mode.is_enabled())
        finally:
            native_combat.site_compute_taken(native_combat.TIMER_CLOAK)
        for why, n in refused.items():
            if n:
                _counts[why] += n
                if why != "not_stock":
                    _log_once(why)
        for oh in not_stock:
            _log_not_stock(oh)
