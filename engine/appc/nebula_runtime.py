"""Per-sim-tick nebula membership tracking.

Diffs which ships are inside which MetaNebula each tick and broadcasts
ET_ENTERED_NEBULA / ET_EXITED_NEBULA, raises ET_ENVIRONMENT_DAMAGE at 16 Hz
on the ships inside an armed nebula, lands the creation hit and scales
sensor range. No GL -- pure gameplay.

Mirrors the SDK's Conditions/ConditionInNebula.py event contract: the
source of each event is the nebula, the destination is the ship.

THE NATIVE STEP (native App layer Stage 4d Task 1; spec docs/superpowers/
specs/2026-11-16-native-app-stage4d-main-design.md section 2.1, rulings
R1-R5). NebulaTracker.update's per-tick body is the C++ step
(native/src/combat/src/nebula_track.cc, nebula_track.h): it reads the set's
members from the set index and the mirror rows (the spheres, `_damage`, a
ship's store position, the nebula_sensor_saved flag), keeps the tracker's
state in the mirror, and queues what the tick reports as the effect queue's
nebula kinds (effect_queue.py, THE NEBULA KINDS). Python delivers them, in
emission order, at the end of the update's own effect_queue.session():
deliver_enter / deliver_env / deliver_exit / deliver_restore below. The
Python body it replaced is frozen in tests/helpers/nebula_radiation_oracle.py.
A delivery's sensor scale and restore are C (native/src/host/nebula_sensor.h;
C runtime phase 2 Task 16): the saved range is the ship's record member, the
events and the creation hit stay here (SDK handlers).

One tracker: the native state is the process's (the mirror's), so a
NebulaTracker starts it afresh and the newest one's listeners are served
(host_loop builds one; our design).
"""
import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None


def _fire(event_type, nebula, ship):
    evt = App.TGEvent_Create()
    evt.SetEventType(event_type)
    evt.SetSource(nebula)
    evt.SetDestination(ship)
    from engine.appc.events import dispatch_passes
    return dispatch_passes(evt)


def _ignores_env_damage(ship):
    """Check if ship has registered IgnoreEvent for ET_ENVIRONMENT_DAMAGE."""
    from engine.appc.events import instance_handlers
    return "MissionLib.IgnoreEvent" in instance_handlers(
        ship, App.ET_ENVIRONMENT_DAMAGE)


# ── Environmental damage, as the original exe applies it ─────────────────────
# Measured on stbc.exe (stbc-oracle bible §15, E1, `docs/results/nebula/*`):
# a SetupDamage(hull, shields) nebula raises ET_ENVIRONMENT_DAMAGE on every
# contained ship 16 times a second for as long as it is inside — but the only
# DAMAGE is ONE hit, to a ship that is already inside when the nebula is
# created: `shields / 16` to every face if the shields are up (discarded when
# ≤ 100 per face), else `hull / 16` to the hull (no threshold). A ship that
# flies into an existing nebula takes nothing while the events keep coming.
# Nothing lands at easy difficulty. The 1/16 is the event rate: the stock
# nebula was authored as damage-per-second and the engine applies one tick's
# worth, once. So the E3M2 dust cloud never damages the player, who warps in
# after Vesuvi 4 is built; Brex's "raise shields" line is the SDK's
# CoreDamage reacting to the events.
#
# This replaced a continuous `per-second × dt` drain to everyone inside,
# which had the player in E3M2 losing 150 hull a second.
ENV_DAMAGE_EVENT_HZ = 16.0
ENV_DAMAGE_FRACTION = 1.0 / 16.0
ENV_SHIELD_HIT_THRESHOLD = 100.0


def _shields_up(ship):
    """The face-hit branch applies when the shields are raised."""
    getter = getattr(ship, "GetShieldSubsystem", None)
    shields = getter() if getter is not None else None
    if shields is None:
        return None
    is_on = getattr(shields, "IsOn", None)
    if callable(is_on):
        return shields if is_on() else None
    total = 0.0
    for face in range(shields.NUM_SHIELDS):
        total += shields.GetCurrentShields(face)
    return shields if total > 0.0 else None


def _apply_creation_hit(ship, hull_arg, shield_arg):
    """The one hit a ship present at the nebula's creation takes."""
    if hull_arg <= 0.0 and shield_arg <= 0.0:
        return
    if not hasattr(ship, "GetHull"):
        return
    if _ignores_env_damage(ship):
        return
    # SetHurtable(0) is the only immunity (native damage M1), as for
    # radiation's drain (radiation.apply_chunk) and combat.apply_hit.
    from engine.core.ids import implements
    if implements(ship, "IsImmuneToDamage") and bool(ship.IsImmuneToDamage()):
        return
    from engine.core.game import Game_GetDifficulty
    if Game_GetDifficulty() <= 0:
        return                                   # easy: nothing lands
    shields = _shields_up(ship)
    if shields is not None:
        per_face = shield_arg * ENV_DAMAGE_FRACTION
        if per_face <= ENV_SHIELD_HIT_THRESHOLD:
            return                               # discarded, hull untouched
        for face in range(shields.NUM_SHIELDS):
            cur = shields.GetCurrentShields(face) - per_face
            shields.SetCurrentShields(face, cur if cur > 0.0 else 0.0)
        return
    hull = ship.GetHull()
    if hull is not None and hull_arg > 0.0:
        new = hull.GetCondition() - hull_arg * ENV_DAMAGE_FRACTION
        hull.SetCondition(new if new > 0.0 else 0.0)


#: What each refusal means (nebula_track.h THE REFUSALS), for its one line.
_REFUSAL_TEXT = {
    "rowless_ship": "a ship with no mirror row is not tracked (R4)",
    "no_transform": "a ship whose transform slot is gone is not tracked",
    "not_stock": "MetaNebula class %s overrides a stock MetaNebula "
                 "predicate (IsObjectInNebula or GetDamage), or MetaNebula's "
                 "own was patched: its nebulae are refused (R5)",
    "damage": "a MetaNebula row holds no (hull, shields) damage: that "
              "nebula is refused",
}
_counts = {k: 0 for k in _REFUSAL_TEXT}

#: The tracker whose listeners the delivery serves (One tracker, above).
_active = None


def counts() -> dict:
    """The native step's refusals since the last reset_module(), every
    reason present (nebula_track.h THE REFUSALS)."""
    return dict(_counts)


def reset_module() -> None:
    """Test isolation (native_combat.reset() calls it): the refusal counts
    zeroed and the served tracker forgotten (its listeners with it)."""
    global _active
    _active = None
    for k in _counts:
        _counts[k] = 0


def _native():
    from engine.appc import native_combat
    native_combat._require_live()     # configure() checked the module too
    return _h


# ── Delivery: the nebula kinds (effect_queue.py THE NEBULA KINDS) ────────────

def deliver_enter(nebula, ship, first, hull, shield):
    """NEB_ENTER: the ship entered; `first`: present at the nebula's first
    sighting, which lands the creation hit with the damage the step read."""
    _fire(App.ET_ENTERED_NEBULA, nebula, ship)
    # The sensor scale is C (native/src/host/nebula_sensor.h, C runtime
    # phase 2 Task 16): the saved range is the ship's record member.
    _h.nebula_sensor_scale(ship, nebula.GetSensorDensity())
    if first:
        _apply_creation_hit(ship, hull, shield)


def deliver_env(nebula, ship):
    """NEB_ENV: the 16 Hz environment event, then the tracker's listeners
    (radiation's on_local_event) with whether its handler chain passed."""
    passed = _fire(App.ET_ENVIRONMENT_DAMAGE, nebula, ship)
    tracker = _active
    if tracker is not None:
        for listener in tracker.env_listeners:
            listener(ship, passed)


def deliver_exit(nebula, ship):
    """NEB_EXIT: the ship left a nebula it was inside last tick."""
    _fire(App.ET_EXITED_NEBULA, nebula, ship)
    _h.nebula_sensor_restore(ship)


def deliver_restore(ship):
    """NEB_RESTORE: a set with no nebula restores a scaled sensor range."""
    _h.nebula_sensor_restore(ship)


class NebulaTracker:
    def __init__(self):
        global _active
        # callable(ship, passed: bool) -- notified whenever this tracker fires
        # ET_ENVIRONMENT_DAMAGE, after the event's handler chain has run.
        self.env_listeners = []
        _active = self
        if _h is not None:
            _h.combat_nebula_reset()

    def reset(self):
        """Every nebula's membership, accumulator and armed flag forgotten,
        and every ship's saved sensor range (left scaled)."""
        if _h is not None:
            _h.combat_nebula_reset()

    def ships_in_armed_nebula(self) -> set:
        """ids of ships currently inside a nebula that raises
        ET_ENVIRONMENT_DAMAGE -- the profile's radiation rides those events
        instead of firing its own (one stream per ship)."""
        from engine.appc import native_combat
        out = set()
        for h in _native().combat_nebula_ships_in_armed():
            obj = native_combat.row_object(h)
            if obj is not None and _h.handle_of(obj) == h:
                out.add(id(obj))
        return out

    def inside_any(self, ship) -> bool:
        """Whether `ship` is inside any nebula the tracker tracks."""
        h = _h.handle_of(ship) if ship is not None else None
        return h is not None and _native().combat_nebula_inside_any(h)

    def update(self, pSet, dt):
        """One tick over `pSet`: the native step, then its entries delivered
        at the end of this call's own effect-queue session (R2)."""
        global _active
        _active = self
        h = _native()
        from engine.appc import effect_queue, native_combat
        with effect_queue.session():
            try:
                refused, not_stock = h.combat_nebula_step(pSet, dt)
            finally:
                native_combat.site_compute_taken(native_combat.TIMER_NEBULA)
            for why, n in refused.items():
                if n:
                    _counts[why] += n
                    if why != "not_stock":
                        _log_once(why)
            for nh in not_stock:
                _log_not_stock(nh)


def _log_once(why) -> None:
    from engine.appc import native_combat
    native_combat._log_once(("nebula", why),
                            "nebula tracker: " + _REFUSAL_TEXT[why])


def _log_not_stock(handle) -> None:
    """The NOT_STOCK line, once per class, naming it."""
    from engine.appc import native_combat
    obj = native_combat.row_object(handle)
    name = type(obj).__name__ if obj is not None else "?"
    native_combat._log_once(
        ("nebula", "not_stock", name),
        "nebula tracker: " + _REFUSAL_TEXT["not_stock"] % name)
