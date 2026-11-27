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

NATIVE (T20 slice 20-W; ruling T10-2 M1): the watcher is a C type,
``_dauntless_host.FloatRangeWatcherBase`` (native/src/host/
watcher_native.h). Its value, its checks, its event manager, its owner and
its adoption by a subsystem are the C struct's, and its methods --
AddRangeCheck, RemoveRangeCheck, GetWatchedVariable (BC surface) and
``_update`` (ours: the owners' value push) -- are the method table's C
functions (native/src/host/methods/watcher.def). On a registered threshold
crossing in the watched direction the watcher stamps the new value onto
``pEvent`` (``SetFloat``) and posts it through its event manager, else
``App.g_kEventManager``, so the event reaches ``pEvent``'s destination
handler. A watcher a subsystem adopted (a shield generator's seven, a
plant's two, a condition watcher, a pulse cannon's charge watcher) keeps
its value in its owner's native record. Tests read and write the struct
through tests/helpers/watcher_members.py.

The constructor is ``FloatRangeWatcher(initial_value=0.0,
event_manager=None, owner=None)``.
"""
import _dauntless_host as _h

from engine.appc import c_getters as _c_getters


class FloatRangeWatcher(_h.FloatRangeWatcherBase):
    """Watches a single float; fires registered events on threshold crossings.

    Direction constants control which crossings fire:
      * ``FRW_BELOW`` — fires when the value goes from ``>= threshold`` to
        ``< threshold`` (a downward crossing).
      * ``FRW_ABOVE`` — fires on the reverse (an upward crossing).
      * ``FRW_BOTH``  — fires on either crossing (as does any other value).
    The SDK conditions only pass these constants opaquely, and the C walk
    compares a check's direction against this class's own attributes, read
    at each check, so the exact int values are otherwise an internal
    choice; they are BC's measured ones (q13 dump,
    CLASS_CONSTANTS["FloatRangeWatcher"] in engine/appc/
    constants_generated.py). ``FRW_NONE`` is not defined here -- it is
    auto-added onto App.FloatRangeWatcher by
    engine.appc.constants_apply.apply_constants, since this class never
    defined it itself and nothing here consumes it.
    """

    FRW_BELOW: int = 2
    FRW_ABOVE: int = 1
    FRW_BOTH: int = 3


# The table's methods, from the moment the class exists.
_c_getters.install(FloatRangeWatcher)
