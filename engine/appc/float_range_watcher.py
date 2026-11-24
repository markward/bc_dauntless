"""FloatRangeWatcher — threshold-crossing watcher for a single float value.

Several SDK Condition classes drive their state off a `FloatRangeWatcher`
they obtain from a subsystem getter (e.g. ``pPower.GetMainBatteryWatcher()``,
``pShields.GetShieldWatcher(side)``, ``pWeapon.GetChargeWatcher()``):

    pEvent = App.TGFloatEvent_Create()
    pEvent.SetEventType(ET_POWER_FRACTION_CHANGED)
    pEvent.SetSource(pPower)
    pEvent.SetDestination(self.pEventHandler)
    self.idWatcher = pWatcher.AddRangeCheck(
        self.fFraction, App.FloatRangeWatcher.FRW_BOTH, pEvent)
    ...
    pWatcher.RemoveRangeCheck(self.idWatcher)
    fNow = pWatcher.GetWatchedVariable()

See sdk/Build/scripts/Conditions/ConditionPowerBelow.py:62-72,
ConditionSingleShieldBelow.py:113-122, ConditionPulseReady.py:158-167.

In the original Appc engine the watcher lived in C++ and the owning
subsystem pushed new values each tick. Here the owner calls
:meth:`_update` with the latest value; on a registered threshold crossing in
the watched direction the watcher stamps the value onto ``pEvent`` (via
``SetFloat``) and broadcasts it through the event manager — exactly the path
``g_kEventManager.AddEvent`` takes (engine/appc/events.py:TGEventManager.AddEvent),
so the event reaches ``pEvent``'s destination handler.

Subsystem getters that hand a watcher to these conditions are wired in a
later task (W1.T2); this module only provides the watcher itself.
"""
from typing import Optional

import _dauntless_host as _h  # noqa: E402 (the adopted watchers' C)


def _maybe_adopted(w) -> bool:
    """`w` names an owner, so C decides whether it is adopted (THE ONE
    ADOPTION RULE, subsystems_native.cc adopted_of: a subsystem's condition
    watcher `_cond_owner`, a generator's or plant's `_watch_owner`, a pulse
    cannon's charge watcher `_owner` whose `_charge_watcher` slot holds it).
    A plain watcher -- nobody's -- never calls into C."""
    return (w._cond_owner is not None or w._watch_owner is not None
            or w._owner is not None)


def _guard(w) -> None:
    """THE MAIN-THREAD RULE for an adopted watcher (C runtime phase 2 Task
    10 fix round 1; the pulse cannon's, ruling T10-2): every write checks
    the thread FIRST, before anything changes (RuntimeError off it)."""
    if _maybe_adopted(w):
        _h.subsystem_watcher_guard(w)


class _WatchedValue:
    """`FloatRangeWatcher._value`. A data descriptor over the instance dict
    (our design, native App layer Stage 3a): a copy in `__dict__["_value"]`
    is what a read returns while it is there; an adopted watcher with none
    there reads its owner's record; its write goes to the record when the
    record takes it, else into the dict. An adopted watcher (`_watch_owner`: a shield generator's
    seven, a plant's two; `_cond_owner`: a condition watcher; `_owner`: a
    pulse cannon's charge watcher, ruling T10-2) reads and writes its
    subsystem's NATIVE RECORD (C runtime phase 2 Task 10 fix round 1 and
    Task 11, subsystem_watcher_value / _set_value: the native pieces, the
    damage chain and K0 write the value there, with no copy back); off the
    main thread such a write raises, nothing written. An unadopted watcher
    (a hand-set `owner=` included) never leaves its dict."""

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        try:
            return obj.__dict__["_value"]
        except KeyError:
            pass
        if _maybe_adopted(obj):
            return _h.subsystem_watcher_value(obj)     # the record's
        raise AttributeError("_value")

    def __set__(self, obj, value) -> None:
        if _maybe_adopted(obj) and _h.subsystem_watcher_set_value(obj, value):
            pass                            # the record took it
        else:
            obj.__dict__["_value"] = value


class FloatRangeWatcher:
    """Watches a single float; fires registered events on threshold crossings.

    Direction constants control which crossings fire:
      * ``FRW_BELOW`` — fires when the value goes from ``>= threshold`` to
        ``< threshold`` (a downward crossing).
      * ``FRW_ABOVE`` — fires on the reverse (an upward crossing).
      * ``FRW_BOTH``  — fires on either crossing.
    The SDK conditions only pass these constants opaquely, and ``_crossed``
    below compares against this same class's own attributes, so the exact
    int values are otherwise an internal choice; they are BC's measured
    ones (q13 dump, CLASS_CONSTANTS["FloatRangeWatcher"] in
    engine/appc/constants_generated.py). ``FRW_NONE`` is not defined here --
    it is auto-added onto App.FloatRangeWatcher by
    engine.appc.constants_apply.apply_constants, since this class never
    defined it itself and nothing here consumes it.
    """

    FRW_BELOW: int = 2
    FRW_ABOVE: int = 1
    FRW_BOTH: int = 3

    # The pulse cannon whose charge watcher this is (its C weapon_init sets
    # it when it makes the watcher): adopted, the cannon record's
    # ``_watch_checks`` follows the check count and ``_watch_value`` is the
    # value (ruling T10-2). None: nobody. A class default, so an unowned
    # watcher's instance dict is unchanged.
    _owner = None
    # The subsystem whose condition watcher this is, and which one
    # (effect_queue.WATCH_*), set when it made and adopted it (its C
    # GetConditionWatcher / GetCombinedPercentageWatcher: subsystems_native
    # THE WATCHERS): each check added or removed re-encodes its record, and
    # its value is the record's. None: nobody. Class defaults, so an
    # unowned watcher's instance dict is unchanged.
    _cond_owner = None
    _cond_which = None
    # The subsystem that made and adopted this watcher, and its place
    # there: a ShieldSubsystem's `_shield_watchers[_watch_index]`, a
    # PowerSubsystem's main (0) or backup (1) battery watcher (their C
    # __init__: subsystems_native THE WATCHERS). Its value is the owner's
    # record's and each check added or removed re-encodes it, so the native
    # shield and power pieces (subsystem_step.h) decide this watcher's
    # crossings from the record. None: nobody. Class defaults, so an
    # unowned watcher's instance dict is unchanged.
    _watch_owner = None
    _watch_index = None
    # Read from / written to the owner's row once it owns the value (above).
    _value = _WatchedValue()

    def __init__(self, initial_value: float = 0.0, event_manager=None,
                 owner=None) -> None:
        if owner is not None:
            self._owner = owner
        self._value: float = float(initial_value)
        self._checks: dict = {}  # id -> (threshold, direction, pEvent)
        self._next_id: int = 1
        # The event manager used to broadcast crossing events. Defaults to the
        # global App.g_kEventManager so subsystem-created watchers reach the
        # same bus the SDK conditions register their handlers on.
        self._event_manager = event_manager

    def AddRangeCheck(self, threshold: float, direction: int, pEvent) -> int:
        """Register a threshold check and return an opaque id.

        ``pEvent`` is broadcast (with the crossing value stamped via SetFloat)
        whenever the watched value crosses ``threshold`` in ``direction``.
        """
        _guard(self)
        check_id = self._next_id
        self._next_id += 1
        self._checks[check_id] = (float(threshold), int(direction), pEvent)
        if _maybe_adopted(self):
            _h.subsystem_watcher_changed(self)
        return check_id

    def RemoveRangeCheck(self, check_id: int) -> None:
        """Stop firing the check with the given id (no-op if already gone)."""
        _guard(self)
        self._checks.pop(check_id, None)
        if _maybe_adopted(self):
            _h.subsystem_watcher_changed(self)

    def GetWatchedVariable(self) -> float:
        """Return the latest watched value."""
        return self._value

    def _update(self, new_value: float) -> None:
        """Push a new value; fire any check whose threshold was crossed.

        Crossing is evaluated against the *previous* value, so a check only
        fires on the tick the boundary is actually traversed — not while the
        value lingers on one side.

        A weapon's charge watcher (one with an owner: only a weapon is ever
        one) inside the combat effect queue's scope commits the value at
        once and queues WATCH(self, old, new); delivery runs _fire_crossed
        against the checks registered then (engine/appc/effect_queue.py,
        spec 2026-11-02-combat-fire-events §4.2, ruling E3). Every other
        watcher -- shields, condition, batteries -- fires here, as before.

        The native K0 kernel stands in for this method on a pulse weapon's
        owned watcher (k0_charging.h, THE EFFECT QUEUE: the committed value
        as a logged write, then WATCH with the old value, the record's
        `_watch_value`, which every commit here writes): change both. The
        native shield and power pieces stand in for it on an adopted shield
        or battery watcher with no check crossed (subsystem_step.h THE
        WATCHERS, THE POWER PIECE: they write the value; a crossing is
        queued as SHIELD_CROSS / BATTERY_CROSS and delivered through
        _fire_crossed, not through here): change both.
        """
        _guard(self)
        new_value = float(new_value)
        owner = self._owner
        if not self._checks:
            self._value = new_value         # an adopted one: the record's
            return
        old_value = self._value
        if owner is not None:
            from engine.appc import effect_queue
            if effect_queue.deferring():
                self._value = new_value
                effect_queue.post(effect_queue.WATCH, self, old_value,
                                  new_value)
                return
        self._fire_crossed(old_value, new_value)
        self._value = new_value

    def _update_queued(self, new_value: float, subsystem, which: int) -> None:
        """A subsystem's condition watcher's _update (native damage M2): it
        queues like an owned watcher, in both switch states -- the value is
        committed at once and, when the watcher has checks, COND_WATCH(
        subsystem, which, old, new) is emitted; delivery fires the checks
        crossed, as registered THEN (engine/appc/effect_queue.py, ruling
        E3). `which` names this watcher on `subsystem`
        (effect_queue.WATCH_CONDITION / WATCH_COMBINED)."""
        _guard(self)
        new_value = float(new_value)
        old_value = self._value
        self._value = new_value             # an adopted one: the record's
        if self._checks:
            from engine.appc import effect_queue
            effect_queue.emit(effect_queue.COND_WATCH, subsystem, which,
                              float(old_value), new_value)

    def _fire_crossed(self, old_value: float, new_value: float) -> None:
        """Fire every check crossed between the two values."""
        # Snapshot so a handler that mutates the check set mid-dispatch can't
        # corrupt iteration.
        for threshold, direction, pEvent in list(self._checks.values()):
            if self._crossed(old_value, new_value, threshold, direction):
                self._fire(pEvent, new_value)

    @staticmethod
    def _crossed(old_value: float, new_value: float, threshold: float,
                 direction: int) -> bool:
        downward = old_value >= threshold > new_value
        upward = old_value < threshold <= new_value
        if direction == FloatRangeWatcher.FRW_BELOW:
            return downward
        if direction == FloatRangeWatcher.FRW_ABOVE:
            return upward
        # FRW_BOTH (and any unknown direction defaults to firing on either).
        return downward or upward

    def _fire(self, pEvent, value: float) -> None:
        """Stamp the value onto pEvent and broadcast it to its destination."""
        pEvent.SetFloat(value)
        mgr = self._resolve_manager()
        if mgr is not None:
            mgr.AddEvent(pEvent)

    def _resolve_manager(self):
        if self._event_manager is not None:
            return self._event_manager
        # Lazily fall back to the global event manager; imported here to avoid
        # an import cycle (App imports this module).
        try:
            import App
            return App.g_kEventManager
        except Exception:
            return None
