"""THE FROZEN ORACLE of the nebula tracker (native App layer Stage 4d,
Task 1; spec docs/superpowers/specs/2026-11-16-native-app-stage4d-main-
design.md sections 2.1-2.2, rulings R1-R6), and below it the radiation
driver's (Task 2).

A verbatim copy of ``engine/appc/nebula_runtime.py`` as it stood when the
native nebula step (native/src/combat/src/nebula_track.cc) replaced
``NebulaTracker.update``'s body, AFTER the exit-order prep (exits in the
order the ships first appear in the ship list): the module's helpers and
the whole ``NebulaTracker`` with its own private state (``_inside``,
``_sensor_saved``, ``_env_accum``, ``_armed``, ``env_listeners``). Nothing
is imported from nebula_runtime: the engine's copies of the delivery-side
helpers (the creation hit, the sensor scale) may change, this one may not.

THE RADIATION HALF (Task 2) is a verbatim copy of ``engine/appc/
radiation.py`` as it stood when the native radiation step (native/src/
combat/src/radiation_step.cc) replaced ``RadiationDriver.update``'s per-tick
body: the module's constants and helpers and the whole ``RadiationDriver``
with its own private state (``_accum``, ``_outages``) and its own ``_rng``.
Two renames only, so the halves share one module: radiation's ``_fire`` is
``_rad_fire`` here, and ``_shields_absorbing`` calls this file's own
``_shields_up`` (radiation imported nebula_runtime's, the same body).

FROZEN: nothing here is maintained alongside the engine. It is the reference
tests/unit/test_stage4d_nebula_tracker.py and tests/unit/
test_stage4d_radiation_driver.py compare the native steps against.
⚠️ A change to the tracker's behaviour changes this oracle IN THE SAME
COMMIT, or the differential no longer proves anything.
"""
import App


def _nebulae_in_set(pSet):
    """MetaNebula objects in pSet (empty list when none — cheap early-out)."""
    out = []
    for obj in pSet.GetClassObjectList(App.CT_NEBULA):
        neb = App.MetaNebula_Cast(obj)
        if neb is not None:
            out.append(neb)
    return out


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


def _clamp01(v):
    """Clamp value to [0, 1]."""
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return v


class NebulaTracker:
    def __init__(self):
        # {id(nebula): set(id(ship))} — who is currently inside each nebula.
        self._inside = {}
        # {id(ship): base_range} — saved sensor ranges while scaled.
        self._sensor_saved = {}
        # {id(nebula): seconds banked toward the next ET_ENVIRONMENT_DAMAGE}.
        self._env_accum = {}
        # {id(nebula): bool} -- whether that nebula raises ET_ENVIRONMENT_DAMAGE
        # (SetupDamage armed it). The radial profile's RadiationDriver rides
        # this tracker's events for ships inside an armed local nebula instead
        # of firing its own (one ET_ENVIRONMENT_DAMAGE stream per ship).
        self._armed = {}
        # callable(ship, passed: bool) -- notified whenever this tracker fires
        # ET_ENVIRONMENT_DAMAGE, after the event's handler chain has run.
        self.env_listeners = []

    def reset(self):
        self._inside.clear()
        self._sensor_saved.clear()
        self._env_accum.clear()
        self._armed.clear()

    def ships_in_armed_nebula(self) -> set:
        """ids of ships currently inside a nebula that raises
        ET_ENVIRONMENT_DAMAGE -- the profile's radiation rides those events
        instead of firing its own (one stream per ship)."""
        out = set()
        for key, ships in self._inside.items():
            if self._armed.get(key):
                out |= ships
        return out

    def _scale_sensor(self, ship, density):
        """Scale ship's sensor range by clamp(density, 0, 1). Save base on first scale.

        NOT BC behaviour: the clamp is our guess, and BC's campaign densities
        (10.5, 6.5) clamp to 1.0, so this is a no-op there. BC's "sensor
        scale" is unmeasured — see
        docs/superpowers/deferred/2026-09-28-nebula-sensor-scale-unmeasured.md.
        """
        sensor = ship.GetSensorSubsystem() if hasattr(ship, "GetSensorSubsystem") else None
        if sensor is None:
            return
        sid = id(ship)
        if sid in self._sensor_saved:
            return  # already scaled
        base = sensor.GetBaseSensorRange()
        self._sensor_saved[sid] = base
        sensor.SetBaseSensorRange(base * _clamp01(density))

    def _restore_sensor(self, ship):
        """Restore ship's sensor range to saved base.

        NOTE: single-nebula assumption — a ship simultaneously inside two
        distinct-density nebulae will have its sensor restored on the first
        exit. No target set (Vesuvi4/Multi5/Multi6) overlaps distinct nebulae,
        so this is deferred.
        """
        sid = id(ship)
        if sid not in self._sensor_saved:
            return
        sensor = ship.GetSensorSubsystem() if hasattr(ship, "GetSensorSubsystem") else None
        if sensor is not None:
            sensor.SetBaseSensorRange(self._sensor_saved[sid])
        del self._sensor_saved[sid]

    def update(self, pSet, ships, dt):
        nebulae = _nebulae_in_set(pSet)
        if not nebulae:
            # No nebula in this set: nothing to track. Drop any stale state
            # (e.g. after a set change) so re-entry fires a fresh ENTER.
            if self._inside:
                self._inside.clear()
            # Restore sensor ranges for any ships passed in (no-nebula path).
            if self._sensor_saved:
                for ship in ships:
                    self._restore_sensor(ship)
            return

        for nebula in nebulae:
            key = id(nebula)
            first_sighting = key not in self._inside
            prev = self._inside.get(key, set())
            now = set()
            hull_dmg, shield_dmg = nebula.GetDamage()
            density = nebula.GetSensorDensity()
            # ET_ENVIRONMENT_DAMAGE at 16 Hz to every occupant, damage or not.
            armed = hull_dmg > 0.0 or shield_dmg > 0.0
            self._armed[key] = armed
            accum = self._env_accum.get(key, 0.0) + dt
            fire_env = armed and accum >= 1.0 / ENV_DAMAGE_EVENT_HZ
            if fire_env:
                accum -= 1.0 / ENV_DAMAGE_EVENT_HZ
            self._env_accum[key] = accum
            for ship in ships:
                if nebula.IsObjectInNebula(ship):
                    sid = id(ship)
                    now.add(sid)
                    if sid not in prev:
                        _fire(App.ET_ENTERED_NEBULA, nebula, ship)
                        self._scale_sensor(ship, density)
                        if first_sighting:
                            # Present when the nebula was created: the one hit.
                            _apply_creation_hit(ship, hull_dmg, shield_dmg)
                    if fire_env:
                        passed = _fire(App.ET_ENVIRONMENT_DAMAGE, nebula, ship)
                        for listener in self.env_listeners:
                            listener(ship, passed)
            # Exits: ships that were inside last tick but are not now, in
            # the order they first appear in `ships` (our design, native App
            # layer Stage 4d: a set of ids iterates in an address-dependent
            # order). One no longer in `ships` exits silently.
            exited_ids = prev - now
            if exited_ids:
                for ship in ships:
                    sid = id(ship)
                    if sid in exited_ids:
                        exited_ids.discard(sid)
                        _fire(App.ET_EXITED_NEBULA, nebula, ship)
                        self._restore_sensor(ship)
            self._inside[key] = now


# ══ THE RADIATION DRIVER (engine/appc/radiation.py, frozen; Task 2) ══════════
"""Profile radiation: a deliberate departure from BC.

BC's SetupDamage nebula deals ONE hit at creation (bible §15 E1; see
nebula_runtime). The radial profile adds real harm, scaled by BC's own
Vesuvi 4 numbers. Damage is carried by ET_ENVIRONMENT_DAMAGE at 16 Hz: each
event that runs its destination's handler chain to the end lands 1/16 s of
drain (and one outage roll, Task 8); a handler that stops the chain cancels
it, as E3M2's CoreDamage and MissionLib.IgnoreEvent do in BC.

Design: docs/superpowers/specs/2026-09-23-radial-system-profile-design.md.
"""
import random

from engine.core.ids import implements
from tests.helpers import sub_members as _sm

EVENT_HZ = 16.0
HULL_PER_S = 150.0
SHIELD_PER_S = 20.0
DIFFICULTY_MULT = (0.0, 0.5, 1.0)

OUTAGE_MEAN_INTERVAL_S = 30.0
OUTAGE_MIN_S = 5.0
OUTAGE_MAX_S = 20.0


def _mult() -> float:
    from engine.core.game import Game_GetDifficulty
    level = Game_GetDifficulty()
    return DIFFICULTY_MULT[max(0, min(2, int(level)))]


def _rad_fire(ship) -> bool:
    from engine.appc.events import dispatch_passes
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_ENVIRONMENT_DAMAGE)
    evt.SetDestination(ship)
    return dispatch_passes(evt)


def _shields_absorbing(ship):
    """The generator that takes this chunk, or None when the hull does.

    The hull is exposed when the shields are off, the generator is offline
    (disabled, destroyed, or in a radiation outage -- subsystems._is_offline),
    or every face is at 0. Radiation-local on purpose: nebula_runtime's
    _shields_up keeps BC's measured creation-hit rule (IsOn only)."""
    from engine.appc.subsystems import _is_offline
    shields = _shields_up(ship)
    if shields is None:
        return None
    if implements(shields, "IsDisabled") and _is_offline(shields):
        return None
    for face in range(shields.NUM_SHIELDS):
        if shields.GetCurrentShields(face) > 0.0:
            return shields
    return None


class RadiationDriver:
    def __init__(self, sample_for, rng=None):
        self._sample_for = sample_for
        self._rng = rng if rng is not None else random.Random()
        self._accum = {}     # id(ship) -> seconds banked toward the next event
        self._outages = {}   # id(sub) -> [sub, id(ship), seconds_left]

    def reset(self) -> None:
        self._accum.clear()
        for sid in list(self._outages):
            self._end(sid)

    def active_outages(self) -> dict:
        return {sid: entry[2] for sid, entry in self._outages.items()}

    def _end(self, sid) -> None:
        sub = self._outages.pop(sid)[0]
        _sm.put(sub, _radiation_out=False)

    def _tick_outages(self, dt, ship_ids) -> None:
        for sid in list(self._outages):
            entry = self._outages[sid]
            entry[2] -= dt
            if entry[2] <= 0.0 or entry[1] not in ship_ids:
                self._end(sid)

    def _maybe_start_outage(self, ship, radiation: float, mult: float) -> None:
        p = radiation * mult * (1.0 / EVENT_HZ) / OUTAGE_MEAN_INTERVAL_S
        if self._rng.random() >= p:
            return
        from engine.appc.subsystems import HullSubsystem, PowerSubsystem
        subs = ship.GetSubsystems() if implements(ship, "GetSubsystems") else []
        pool = [s for s in subs
                if s is not None
                and not isinstance(s, (HullSubsystem, PowerSubsystem))
                and id(s) not in self._outages]
        if not pool:
            return
        sub = self._rng.choice(pool)
        _sm.put(sub, _radiation_out=True)
        self._outages[id(sub)] = [sub, id(ship),
                                   self._rng.uniform(OUTAGE_MIN_S, OUTAGE_MAX_S)]

    def update(self, ships, dt, shared=frozenset()) -> None:
        """One fixed sim tick. `shared`: ids of ships inside an ARMED local
        MetaNebula -- their events come from NebulaTracker (Task 9)."""
        from engine.appc import warp_state
        from engine.appc.ship_death import _out_of_action
        self._tick_outages(dt, {id(s) for s in ships if not _out_of_action(s)})
        m = _mult()
        period = 1.0 / EVENT_HZ
        live = set()
        for ship in ships:
            sid = id(ship)
            if m <= 0.0 or warp_state.is_ship_warping(ship) or sid in shared:
                continue
            r = self._sample_for(ship).radiation
            if r <= 0.0:
                continue
            live.add(sid)
            acc = self._accum.get(sid, 0.0) + dt
            while acc >= period:
                acc -= period
                if _rad_fire(ship):
                    self.apply_chunk(ship, r, m)
            self._accum[sid] = acc
        for sid in list(self._accum):
            if sid not in live:
                del self._accum[sid]

    def on_local_event(self, ship, passed) -> None:
        """NebulaTracker listener: a local armed nebula fired this ship's
        environment event; land the profile's chunk on it if it passed."""
        from engine.appc import warp_state
        m = _mult()
        if not passed or m <= 0.0 or warp_state.is_ship_warping(ship):
            return
        r = self._sample_for(ship).radiation
        if r > 0.0:
            self.apply_chunk(ship, r, m)

    def apply_chunk(self, ship, radiation: float, mult: float) -> None:
        """1/16 s of drain: shields per face while they can absorb it, else
        the hull (see _shields_absorbing).
        An immune ship (SetHurtable(0)) takes neither drain nor an outage
        roll, matching combat.apply_hit's IsImmuneToDamage gate. An
        invincible one (E3M2's Derelict Warbird) is drained like any other
        and cannot die of it (ruling M1, engine/appc/death_check.py)."""
        if implements(ship, "IsImmuneToDamage") and bool(ship.IsImmuneToDamage()):
            return
        dt = 1.0 / EVENT_HZ
        shields = _shields_absorbing(ship)
        if shields is not None:
            per_face = SHIELD_PER_S * radiation * mult * dt
            for face in range(shields.NUM_SHIELDS):
                cur = shields.GetCurrentShields(face) - per_face
                shields.SetCurrentShields(face, cur if cur > 0.0 else 0.0)
        else:
            hull = ship.GetHull() if implements(ship, "GetHull") else None
            amount = HULL_PER_S * radiation * mult * dt
            if hull is not None and amount > 0.0:
                if implements(ship, "DamageSystem"):
                    ship.DamageSystem(hull, amount)
                else:
                    new = hull.GetCondition() - amount
                    hull.SetCondition(new if new > 0.0 else 0.0)
        self._maybe_start_outage(ship, radiation, mult)
