"""Profile radiation: a deliberate departure from BC.

BC's SetupDamage nebula deals ONE hit at creation (bible §15 E1; see
nebula_runtime). The radial profile adds real harm, scaled by BC's own
Vesuvi 4 numbers. Damage is carried by ET_ENVIRONMENT_DAMAGE at 16 Hz: each
event that runs its destination's handler chain to the end lands 1/16 s of
drain (and one outage roll, Task 8); a handler that stops the chain cancels
it, as E3M2's CoreDamage and MissionLib.IgnoreEvent do in BC.

Design: docs/superpowers/specs/2026-09-23-radial-system-profile-design.md.

THE NATIVE STEP (native App layer Stage 4d Task 2; spec docs/superpowers/
specs/2026-11-16-native-app-stage4d-main-design.md section 2.2, rulings
R1-R5). RadiationDriver.update's per-tick body is the C++ step
(native/src/combat/src/radiation_step.cc, radiation_step.h): it reads the
set's ships from the set index and the mirror rows (each ship's warp engine,
its containing set's resolved frame and the profile's `radiation` column,
its store position, the nebula tracker's armed ships), ticks the outage list
it owns, keeps each ship's accumulator on its row, and queues one RAD_ENV
(ship, r, m) per due 1/16 s (effect_queue.py, THE RADIATION KIND). Python
delivers them in emission order at the end of update's own
effect_queue.session(): deliver_env below fires the event and, if the chain
passed, lands apply_chunk at once. apply_chunk and the outage roll (its RNG
draws in the same order) are C too since C runtime phase 2 Task 19
(native/src/host/radiation_chunk.h; the driver's RNG called out per draw);
on_local_event stays Python. The Python bodies they replaced are frozen in
tests/helpers/nebula_radiation_oracle.py.

One driver: the native state is the process's (the mirror's), so a new
RadiationDriver forgets the outage list and the accumulators (writing
nothing, as today's dicts went with the old driver) and the newest one's
apply_chunk and RNG are served (host_loop builds one; our design).
"""
from __future__ import annotations

import random

import App


try:
    import _dauntless_host as _h
except ImportError:
    _h = None

#: radiation_step.h's kEventHz twin (tests/unit/test_stage4d_radiation_driver
#: pins it). The drain and outage constants are radiation_chunk.cc's.
EVENT_HZ = 16.0
DIFFICULTY_MULT = (0.0, 0.5, 1.0)


def _mult() -> float:
    from engine.core.game import Game_GetDifficulty
    level = Game_GetDifficulty()
    return DIFFICULTY_MULT[max(0, min(2, int(level)))]


def _fire(ship) -> bool:
    from engine.appc.events import dispatch_passes
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_ENVIRONMENT_DAMAGE)
    evt.SetDestination(ship)
    return dispatch_passes(evt)


#: What each refusal means (radiation_step.h THE REFUSALS, plus Python's
#: own rowless_outage), for its one line.
_REFUSAL_TEXT = {
    "rowless_ship": "a ship with no mirror row is not served (R4)",
    "not_stock": "class %s overrides a stock warp predicate "
                 "(ShipClass.GetWarpEngineSubsystem or WarpEngineSubsystem."
                 "IsWarping), or the stock one was patched: its ships are "
                 "refused (R5)",
    "warp_ref": "a ship's warp engine has no mirror row: that ship is not "
                "served",
    "frame": "a ship's set frame could not be resolved: that ship is not "
             "served (R4)",
    "no_transform": "a ship whose transform slot is gone is not served",
    "rowless_outage": "an outage drew a subsystem with no mirror row: it "
                      "does not go out",
}
_counts = {k: 0 for k in _REFUSAL_TEXT}

#: The driver whose apply_chunk and RNG the delivery serves (One driver,
#: above).
_active = None


def counts() -> dict:
    """The refusals since the last reset_module(), every reason present."""
    return dict(_counts)


def reset_module() -> None:
    """Test isolation (native_combat.reset() calls it): the refusal counts
    zeroed and the served driver forgotten."""
    global _active
    _active = None
    for k in _counts:
        _counts[k] = 0


def _native():
    from engine.appc import native_combat
    native_combat._require_live()     # configure() checked the module too
    return _h


def _slot(obj):
    return _h.handle_of(obj)


def _log_once(why, name=None) -> None:
    from engine.appc import native_combat
    text = _REFUSAL_TEXT[why]
    if name is not None:
        text = text % name
    native_combat._log_once(("radiation", why, name),
                            "radiation driver: " + text)


def _log_not_stock(handle) -> None:
    """The NOT_STOCK line, once per class, naming it."""
    from engine.appc import native_combat
    obj = native_combat.row_object(handle)
    _log_once("not_stock", type(obj).__name__ if obj is not None else "?")


# ── Delivery: the radiation kind (effect_queue.py THE RADIATION KIND) ───────

def deliver_env(ship, r, m) -> None:
    """RAD_ENV: the 16 Hz environment event; if the ship's handler chain ran
    to the end, the chunk lands at once (the gate and its damage adjacent,
    in emission order)."""
    if _fire(ship):
        driver = _active
        if driver is not None:
            driver.apply_chunk(ship, r, m)


class RadiationDriver:
    def __init__(self, sample_for, rng=None):
        global _active
        # on_local_event's sample (the nebula listener path re-samples r at
        # delivery, as today); the step reads the profile natively.
        self._sample_for = sample_for
        self._rng = rng if rng is not None else random.Random()
        _active = self
        if _h is not None:
            _h.combat_radiation_forget()

    def reset(self) -> None:
        """Every accumulator dropped and every outage ended (its subsystem
        back online), in start order. Takes no native entry, as
        NebulaTracker.reset: callable on an unconfigured mirror (the
        test-only `_unconfigure()`; the next test's reset runs it), the
        native state being the mirror's, live rows only."""
        if _h is not None:
            _h.combat_radiation_reset()

    def active_outages(self) -> dict:
        """{id(subsystem): seconds left} in start order."""
        from engine.appc import native_combat
        out = {}
        for h, secs in _native().combat_radiation_outages():
            sub = native_combat.row_object(h)
            if sub is not None and _slot(sub) == h:
                out[id(sub)] = secs
        return out

    def accumulators(self) -> dict:
        """{id(ship): seconds banked toward its next event}."""
        from engine.appc import native_combat
        out = {}
        for h, acc in _native().combat_radiation_accumulators():
            ship = native_combat.row_object(h)
            if ship is not None and _slot(ship) == h:
                out[id(ship)] = acc
        return out

    def update(self, pSet, dt) -> None:
        """One fixed sim tick over `pSet`: the native step, then its entries
        delivered at the end of this call's own effect-queue session (R2).
        Ships inside an ARMED local MetaNebula ride the nebula tracker's
        events instead (the step reads the tracker's armed ships)."""
        global _active
        _active = self
        h = _native()
        from engine.appc import effect_queue, native_combat
        with effect_queue.session():
            try:
                refused, not_stock = h.combat_radiation_step(pSet, dt,
                                                             _mult())
            finally:
                native_combat.site_compute_taken(
                    native_combat.TIMER_RADIATION)
            for why, n in refused.items():
                if n:
                    _counts[why] += n
                    if why != "not_stock":
                        _log_once(why)
            for oh in not_stock:
                _log_not_stock(oh)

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
        """1/16 s of drain, then the outage roll from this driver's RNG: the
        C chunk (native/src/host/radiation_chunk.h; C runtime phase 2 Task
        19). Shields per face while they can absorb it (on, the generator
        not offline, a face above 0), else the hull. An immune ship
        (SetHurtable(0)) takes neither drain nor an outage roll, matching
        combat.apply_hit's IsImmuneToDamage gate; an invincible one (E3M2's
        Derelict Warbird) is drained like any other and cannot die of it
        (ruling M1, native/src/host/death_native.h). A roll that drew a
        subsystem with no row is this module's `rowless_outage` refusal."""
        if _native().radiation_apply_chunk(ship, radiation, mult, self._rng):
            _counts["rowless_outage"] += 1
            _log_once("rowless_outage")
