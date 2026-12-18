"""Sensor contact identification — feeds the SDK bridge menus.

The player-only contact manager (``engine.appc.sensor_contacts``) walks the
player's set, buckets contacts into near/far bands, and arms a passive
identification once a contact is near and detectable — due one
identification time (BC: 4.0 s) later. Scans (``SensorSubsystem.IdentifyObject``,
``ScanAllObjects``) arm the same deferred identification, unconditional on
range/detectability, so a scan always lands once its dwell elapses.
``_identify_one`` in this module is the single commit point for all three
paths: it marks the contact known (``SensorSubsystem.AddKnownObject``) and
broadcasts ``ET_SENSORS_SHIP_IDENTIFIED``. That drives the SDK's
``Bridge/HelmMenuHandlers.ShipIdentified`` (per-target Hail / fleet-command
buttons) and ``ScienceMenuHandlers.ShipIdentified`` (scan buttons), and unlocks
target-info panels that gate on ``IsObjectKnown``.

Without this the SDK's ``ObjectEnteredSet`` only ever identifies *commandable
fleet* ships (``IsObjectKnown`` was always 0), so planets, stations and neutral
contacts never received a hail button — clicking the empty "Hail" menu did
nothing.

Identification is one-shot per contact: ``AddKnownObject`` de-dupes so each
contact fires the identify event once, and a contact stays known once seen
(the SDK's ``ExitedSet`` removes its button on ``ET_EXITED_SET`` at set exit).
"""

import App
import _dauntless_host as _h
import engine.dev_mode as dev_mode


# _identify_one(sensors, obj) -> bool: identify a single contact to *sensors*.
# The single commit point for every identification path: the passive
# per-tick dwell and both scan paths (SensorSubsystem.IdentifyObject,
# ScanAllObjects via schedule_area_scan), all funneled through
# engine.appc.sensor_contacts. De-dupes on IsObjectKnown so no path can
# double-fire for one contact. True if *obj* was newly identified; False if
# it was already known, None, or *sensors* is None or no sensor array.
#
# It is C (native/src/host/sensor_contacts_native.h identify_one has the
# order, statement for statement): localize the display name
# (display_names.apply_display_name, for objects created after the
# mission-load batch pass), mark the contact known, mark the contact list
# dirty (the row's caption must not trail the reticle's shows_identity),
# then, ONLY on the current player's sensors, rename the Scan Object button
# and release the "Unknown N" placeholder -- rename THEN release, before the
# event: Science's ShipIdentified de-dupes a newly identified contact's
# button by its REAL name, so the placeholder button must already carry it
# (spec Sec6). The Scan Object menu and the placeholder are the PLAYER's UI;
# every public way in is already player-gated, and this guard is defence in
# depth so an NPC's sensors never rename the number the player's list shows.
# Last, ET_SENSORS_SHIP_IDENTIFIED is broadcast with the contact as its
# destination (the SDK's ShipIdentified reads GetDestination()).
_identify_one = _h.sensor_contacts_identify_one


def _resolve_sensors_and_set(player):
    """Return ``(sensors, pSet)`` for *player*, or ``(None, None)`` if either the
    sensor subsystem or a set with GetObjectList is unavailable. Shared by the
    passive sweep and the active area scan."""
    if player is None:
        return None, None
    sensors = (player.GetSensorSubsystem()
               if hasattr(player, "GetSensorSubsystem") else None)
    if sensors is None:
        return None, None
    pSet = (player.GetContainingSet()
            if hasattr(player, "GetContainingSet") else None)
    if pSet is None or not hasattr(pSet, "GetObjectList"):
        return None, None
    return sensors, pSet


def schedule_area_scan(player) -> int:
    """Active area scan: arm a scan identification for every unknown ship /
    station / planet in *player*'s set, ignoring range, one identification
    time apart (BC's ScanAllObjects spaces its scan actions by
    GetIdentificationTime). Returns how many were armed."""
    sensors, pSet = _resolve_sensors_and_set(player)
    if sensors is None:
        return 0
    from engine.appc.ships import ShipClass
    from engine.appc.planet import Planet
    from engine.appc import sensor_contacts
    dwell = sensors.GetIdentificationTime()
    n = 0
    for obj in pSet.GetObjectList():
        if obj is None or obj is player or not isinstance(obj, (ShipClass, Planet)):
            continue
        if sensors.IsObjectKnown(obj):
            continue
        n += 1
        sensor_contacts.schedule_scan(obj, dwell * n)
    return n


def ScanAllObjectsAction(pAction, iShipID) -> int:
    """TGScriptAction entry played by the ScanAllObjects sequence. Re-looks up
    the scanning ship by id (SDK idiom) and arms the area scan. Returns 0 so
    TGScriptAction.Play auto-completes."""
    try:
        ship = App.TGObject_GetTGObjectPtr(iShipID)
        if ship is not None:
            schedule_area_scan(ship)
    except Exception as _e:
        dev_mode.log_swallowed("ScanAllObjectsAction", _e)
    return 0
