"""Engine-side defensive cloak-to-repair controller.

A crippled cloak-capable AI ship breaks off, cloaks, and repairs in hiding, then
re-engages once healed or is flushed out by reserve exhaustion (Part B). This is
an engine behavior overlaid on the SDK AI (same pattern as collision_avoidance):
while a ship is DEFENSIVE its SDK AI will be suppressed (tick_all_ai skips it,
Task 3), so the SDK CloakShip/focus lifecycle never fights this controller for
the cloak.

Spec: docs/superpowers/specs/2026-07-07-cloak-survival-resource-design.md.
"""
import engine.dev_mode as dev_mode

# The AI roster's native half (native/src/host/aitree.cc): the defensive
# mirror is pushed through it. The engine needs the host module (CLAUDE.md,
# Build layout); a missing one fails at the first push, never at import.
try:
    import _dauntless_host as _host
except ImportError:  # pragma: no cover - the engine needs the host module
    _host = None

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

class _DefensiveIds(set):
    """``_defensive``: a set of id()s whose every CHANGE pushes the whole set
    to the native AI roster (aitree_set_defensive; native App layer Stage 3c
    Task 10, spec 2026-11-14 5.2; our design), which skips those ships with
    no Python ``is_defensive`` call. Only a write that changes the set
    pushes: ``_update_ship`` discards the id of every AI-less or cloakless
    ship every tick, and ``intersection_update`` runs every tick. Whole,
    because changes are rare (a ship hides or comes out) and the set is
    small. A set of ids, not a per-row flag: ids of ships that left play are
    dropped where only the id is at hand, and tests write the set
    directly."""

    __slots__ = ()

    def _push(self) -> None:
        _aitree_set_defensive(tuple(self))

    def add(self, sid) -> None:
        if sid not in self:
            super().add(sid)
            self._push()

    def discard(self, sid) -> None:
        if sid in self:
            super().discard(sid)
            self._push()

    def remove(self, sid) -> None:
        super().remove(sid)         # KeyError when absent: nothing changed
        self._push()

    def pop(self):
        out = super().pop()         # KeyError when empty: nothing changed
        self._push()
        return out

    def clear(self) -> None:
        if self:
            super().clear()
            self._push()

    # The bulk writes can only grow (update) or only shrink (the other two)
    # the set, so a size change is exactly a content change.
    def update(self, *others) -> None:
        n = len(self)
        super().update(*others)
        if len(self) != n:
            self._push()

    def intersection_update(self, *others) -> None:
        n = len(self)
        super().intersection_update(*others)
        if len(self) != n:
            self._push()

    def difference_update(self, *others) -> None:
        n = len(self)
        super().difference_update(*others)
        if len(self) != n:
            self._push()

    def symmetric_difference_update(self, other) -> None:
        before = frozenset(self)
        super().symmetric_difference_update(other)
        if self != before:
            self._push()

    def __ior__(self, other):
        self.update(other)
        return self

    def __iand__(self, other):
        self.intersection_update(other)
        return self

    def __isub__(self, other):
        self.difference_update(other)
        return self

    def __ixor__(self, other):
        self.symmetric_difference_update(other)
        return self


def _aitree_set_defensive(ids) -> None:
    _host.aitree_set_defensive(ids)


# Per-ship mode: ships present in this set are DEFENSIVE (hiding). Absent == NORMAL.
_defensive: set = _DefensiveIds()
# id(ship) -> seconds spent in the current DEFENSIVE episode (timeout accrual).
_elapsed: dict = {}
# id(ship) -> seconds remaining before a timed-out ship may re-enter DEFENSIVE.
_cooldown: dict = {}


def reset_defensive_cloak_state() -> None:
    """Clear all per-ship state. For test isolation / mission swap (mirrors
    collision_avoidance.reset_avoidance_state)."""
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
    """True while this ship is hiding-to-repair. tick_all_ai skips the SDK AI of
    such ships so the two cloak drivers never conflict."""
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


def tick_defensive_cloak(dt: float) -> None:
    """Per-frame controller. Runs BEFORE tick_all_ai each frame; ships it marks
    DEFENSIVE have their SDK AI suppressed by tick_all_ai this frame.

    Only CANDIDATES are visited (native App layer Stage 4c Task 5, spec
    2026-11-15-native-app-stage4c-rosters section 2.5; our design): the
    native roster reads the Ships roster whole, as `list(iter_ships())` did,
    and yields in its order (multiplicity kept) each ship that has an AI and
    a cloak slot (not "a functional cloak": a superset of the spec's wording,
    a non-functional slot is admitted and the body decides) by its mirror row, or that the controller tracks, tested
    when the walk reaches it (ET_CLOAK_* handlers run between two ships).
    Any other ship's _update_ship was a no-op. The prune still runs against
    that whole snapshot (live_among). The frozen walk: tests/helpers/
    cloak_warp_oracle.py. The body moves to C++ in Stage 4d (spec R5)."""
    walk = _host.combat_cloak_roster(_defensive, _elapsed)
    for ship, _handle in walk:
        _update_ship(ship, dt)

    # Drop state for ships that left play so the dicts can't grow unbounded
    # (mirrors collision_avoidance.tick_collision_avoidance).
    live = walk.live_among({*_defensive, *_elapsed, *_cooldown})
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
            cloak.StopCloaking()
            _forget(sid)
            _dev_log(ship, "re-engaging (repaired %d%%)" % int(hull_pct * 100))
            return
        if elapsed >= DEFENSIVE_CLOAK_TIMEOUT_S:     # hidden too long -> come out and fight
            cloak.StopCloaking()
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
        cloak.StartCloaking()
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
