"""SDK bridge-officer configuration — LoadBridge.ConfigureForShip, guarded.

The SDK wires each station's menu to its officer at mission load:
LoadBridge.Load builds the menus (Bridge/*MenuHandlers.CreateMenus), then
LoadBridge.ConfigureForShip(pBridgeSet, pShip) runs each character's
ConfigureForShip (Bridge/Characters/<name>.py), whose AttachMenuTo<station>
registers the officer's acknowledgement handlers on those menus (for Helm:
Report / SetCourse / HelmDock / AllStop on the top menu, OrbitPlanet on the
Orbit Planet submenu — sdk/Build/scripts/Bridge/HelmCharacterHandlers.py).

The SDK function (LoadBridge.py:271) is five sequential unguarded calls, so
the first officer that raises silently costs every later station its voice.
We iterate the same five calls in the same order, each behind its own guard:
one station's unimplemented Appc surface must not abort bridge load or the
other stations. Helm (Kiska) is the station this increment must land.
"""

from __future__ import annotations

from engine import dev_mode

# (SDK Bridge/Characters module, object name in the bridge set), in the
# LoadBridge.ConfigureForShip call order.
_STATIONS = (
    ("Felix", "Tactical"),
    ("Kiska", "Helm"),
    ("Saffi", "XO"),
    ("Miguel", "Science"),
    ("Brex", "Engineer"),
)

_COMMUNICATE_HANDLER = __name__ + ".CommunicateToReport"

# Instance handlers an SDK AttachMenuTo* registers that its own Detach never
# removes, by bridge object name: (App event-type attribute, handler name).
# Bridge/EngineerCharacterHandlers.py registers __name__ + ".Report" (and
# ".Communicate"), i.e. "Bridge.EngineerCharacterHandlers.Report", but
# DetachMenuFromEngineer removes the literal "EngineerCharacterHandlers.Report",
# which matches nothing. Each re-attach on the same menu (every new player:
# each Quick Battle battle) stacked one more Report, and Brex gave his report
# once per copy (issue #39). The other stations' Detach use __name__.
_UNDETACHED_SDK_HANDLERS = {
    "Engineer": (
        ("ET_REPORT", "Bridge.EngineerCharacterHandlers.Report"),
        ("ET_COMMUNICATE", "Bridge.EngineerCharacterHandlers.Communicate"),
    ),
}

# _officer_key of the last configure_bridge_officers call. Identities, not
# objects, so a stale pairing never keeps a dead player or bridge alive.
_configured_key = None


def _officer_key(bridge_set, player):
    """Which player and which officer/menu objects a configure attached.
    Characters and menus are rebuilt per load, so a new load never matches."""
    import App
    key = [id(player)]
    for _char_name, object_name in _STATIONS:
        char = App.CharacterClass_Cast(bridge_set.GetObject(object_name))
        key.append(id(char) if char is not None else None)
        key.append(id(char.GetMenu()) if char is not None else None)
    return tuple(key)


def configure_bridge_officers(bridge_set, player):
    """Run each Bridge.Characters.<name>.ConfigureForShip, individually guarded.

    Returns {character_module_name: None | exception} so callers (and the dev
    log) can see which stations wired cleanly. Safe to call on every mission
    load: menus and characters are recreated per load, and AttachMenuTo*
    self-detaches before re-registering.
    """
    global _configured_key
    _configured_key = _officer_key(bridge_set, player)
    results = {}
    for char_name, object_name in _STATIONS:
        try:
            module = __import__("Bridge.Characters." + char_name,
                                fromlist=[char_name])
            module.ConfigureForShip(bridge_set, player)
            _drop_undetached_sdk_handlers(bridge_set, object_name)
            _wire_communicate_to_report(bridge_set, object_name)
            results[char_name] = None
        except Exception as exc:
            results[char_name] = exc
            dev_mode.log_swallowed(
                "bridge officer ConfigureForShip %s (%s)"
                % (char_name, object_name), exc)
    return results


def _drop_undetached_sdk_handlers(bridge_set, object_name) -> None:
    """Keep one copy of each handler in _UNDETACHED_SDK_HANDLERS: what the
    SDK's Detach meant to leave after its re-attach. RemoveHandlerForInstance
    removes the OLDEST match, so the copy kept is the newest registration."""
    pairs = _UNDETACHED_SDK_HANDLERS.get(object_name)
    if not pairs:
        return
    import App
    from engine.appc.events import instance_handlers
    char = App.CharacterClass_Cast(bridge_set.GetObject(object_name))
    menu = char.GetMenu() if char is not None else None
    if not menu:
        return
    for type_attr, name in pairs:
        event_type = getattr(App, type_attr)
        for _extra in range(instance_handlers(menu, event_type).count(name) - 1):
            menu.RemoveHandlerForInstance(event_type, name)


def _wire_communicate_to_report(bridge_set, object_name) -> None:
    """Register the Communicate→Report conversion on the officer's menu.

    Every station menu's "Report" row is the SDK Communicate button
    (BridgeMenus.CreateCommunicateButton): its activation event is
    ET_COMMUNICATE with the menu as destination, NOT ET_REPORT. In stock BC
    the Appc C++ side consumed ET_COMMUNICATE (turning the officer to camera)
    and dispatched ET_REPORT to the officer's menu, which is what the
    station's *CharacterHandlers.Report actually listens for. This shim is
    that missing Appc behaviour. Registered AFTER AttachMenuTo* so LIFO
    dispatch runs it before the SDK's NothingToAdd fallback (registered at
    menu-build time by CreateMenus).
    """
    import App
    char = App.CharacterClass_Cast(bridge_set.GetObject(object_name))
    menu = char.GetMenu() if char is not None else None
    if not menu:
        return
    menu.RemoveHandlerForInstance(App.ET_COMMUNICATE, _COMMUNICATE_HANDLER)
    menu.AddPythonFuncHandlerForInstance(App.ET_COMMUNICATE,
                                         _COMMUNICATE_HANDLER)


def CommunicateToReport(pMenu, pEvent):
    """ET_COMMUNICATE instance handler: re-dispatch as ET_REPORT.

    Falls through to the next handler (the SDK's CommonAnimations.NothingToAdd
    "nothing to add" fallback) when no Report handler is registered on the
    menu, matching BC where officers without a report say exactly that.
    """
    import App
    from engine.appc.events import instance_handlers
    if instance_handlers(pMenu, App.ET_REPORT):
        evt = App.TGIntEvent_Create()
        evt.SetEventType(App.ET_REPORT)
        evt.SetInt(0)
        evt.SetSource(pEvent.GetSource())
        evt.SetDestination(pMenu)
        App.g_kEventManager.AddEvent(evt)
        return
    pMenu.CallNextHandler(pEvent)


def configure_for_player(player) -> None:
    """Attach the bridge officers to a newly assigned player.

    Called by Game.SetPlayer BEFORE it posts ET_SET_PLAYER — where Appc ran
    LoadBridge.ConfigureForShip (no SDK Python calls it). The ORDER is
    load-bearing: Miguel's AttachMenuToScience registers
    ScienceCharacterHandlers.TargetChanged on the player, and that handler
    never calls CallNextHandler. Attached here it is the OLDEST handler in the
    player's LIFO ET_TARGET_WAS_CHANGED chain, below the ones the ET_SET_PLAYER
    listeners (HelmMenuHandlers.SetPlayer, ScienceMenuHandlers.SetPlayer) and
    the mission add afterwards, so it ends the chain harmlessly. Attached
    after them it ran first and swallowed every target change: Helm's
    Intercept and Science's Scan Target never enabled, and E1M2's own
    TargetChanged never ran.

    No-op before a bridge exists. Every SDK mission loads its bridge before
    creating the player; wire_after_mission_load covers anything else. Also a
    no-op when this player is already attached to these officers: one
    CreatePlayerShip assigns the player twice here (sets.AddObjectToSet's
    early identity broadcast, then MissionLib's own SetPlayer), and a second
    attach would lift Science's handler above the first round's listeners.
    """
    import App
    bridge = App.g_kSetManager.GetSet("bridge")
    if bridge is not None and player is not None \
            and _configured_key != _officer_key(bridge, player):
        configure_bridge_officers(bridge, player)


def wire_after_mission_load() -> None:
    """The post-load officer wiring — called by host_loop's
    _after_mission_loaded (and by the host-level tests, so the tested path IS
    the live path).

    Normally a no-op: the player was assigned during loader.load() and
    Game.SetPlayer already attached the officers (configure_for_player).
    Players created later (the boot QuickBattle spawns the ship at battle
    start and on every restart) are attached by their own SetPlayer. This
    only configures a player/officer pairing that was never attached;
    re-attaching one that was would put Science's TargetChanged back on top
    of the chain (see configure_for_player).
    """
    import App
    import MissionLib
    bridge = App.g_kSetManager.GetSet("bridge")
    player = MissionLib.GetPlayer()
    if bridge is not None and player is not None \
            and _configured_key != _officer_key(bridge, player):
        configure_bridge_officers(bridge, player)


def announce_course_set() -> None:
    """Fire ET_SET_COURSE (non-intercept) at the Helm menu.

    In stock BC the SortedRegionMenu's course buttons carried this event; the
    CEF Set Course modal replaced that menu and dispatches no SDK event, so
    the host calls this after a destination is picked. Non-intercept subtype:
    HelmCharacterHandlers.SetCourse speaks gh075 / sets ReadyToWarp, and
    HelmMenuHandlers.SetCourse ignores anything but EST_SET_COURSE_INTERCEPT.
    """
    import App
    bridge = App.g_kSetManager.GetSet("bridge")
    char = (App.CharacterClass_GetObject(bridge, "Helm")
            if bridge is not None else None)
    menu = char.GetMenu() if char is not None else None
    if not menu:
        return
    evt = App.TGIntEvent_Create()
    evt.SetEventType(App.ET_SET_COURSE)
    evt.SetInt(App.CharacterClass.EST_SET_COURSE_TO_MISSION_AREA)
    evt.SetDestination(menu)
    App.g_kEventManager.AddEvent(evt)


def _helm_menu():
    """The Helm officer's menu, or None.

    DEVIATION (deliberate): BC reaches this menu through the tactical control
    window — `TacticalControlWindow_GetTacticalControlWindow().FindMenu(
    Bridge Menus.tgl "Helm")` (HelmMenuHandlers.py:857-860, and again in
    PostWarpEnableMenu at :928-931). We go through the officer instead, the
    same path `announce_course_set`/`announce_warp_engaged` above already use.
    Both reach the same object; the TGL route adds a failure mode (a missing
    or renamed key resolves to None, or worse to the wrong menu) for no gain
    here, since the officer lookup is already proven on this path.
    """
    import App
    bridge = App.g_kSetManager.GetSet("bridge")
    char = (App.CharacterClass_GetObject(bridge, "Helm")
            if bridge is not None else None)
    return char.GetMenu() if char is not None else None


def disable_helm_menu() -> None:
    """Grey out the Helm menu for the duration of a warp.

    BC does this in WarpPressed (HelmMenuHandlers.py:862) right after the
    gating passes. `engine.appc.warp_button.engage` -- the engine step that
    runs at the bottom of the ET_WARP_BUTTON_PRESSED chain in place of
    WarpPressed (spec §1) -- calls this. Before that existed, nothing did:
    live, the Helm menu stayed fully clickable while the warp played.

    MUST be paired with `enable_helm_menu` — see its docstring. Best-effort:
    this runs on a CEF click where a raise is swallowed, and losing the warp
    would be a far worse failure than losing the disable.
    """
    menu = _helm_menu()
    if menu is not None:
        menu.SetDisabled()


def enable_helm_menu() -> None:
    """Restore the Helm menu once a warp finishes — the other half of
    `disable_helm_menu`, and the half that must never be dropped.

    BC pairs SetDisabled() with PostWarpEnableMenu (HelmMenuHandlers.py:918),
    which it schedules INSIDE its own warp sequence
    (WarpSequence.py:324). `engine/appc/warp.py:WarpSequence_Create` is ours,
    not that one, so nothing scheduled it: it is scheduled explicitly on both
    of our warp branches via `_EnableHelmMenuAction`. Without it the Helm menu
    stays greyed out for the rest of the session — the same stuck-state class
    as the "Ready to warp" status that motivated this work.

    NOT reproducing PostWarpEnableMenu's other work (clearing the player's
    target and the target menu's persistent target info, :938-945). That is
    separate behaviour that deserves its own test and its own live check
    rather than riding along with a menu fix.
    """
    menu = _helm_menu()
    if menu is not None:
        menu.SetEnabled()


def _waiting_status():
    """CharacterStatus.tgl's "Waiting" string, or the bare key headless."""
    import App
    try:
        db = App.g_kLocalizationManager.Load("data/TGL/CharacterStatus.tgl")
        try:
            return str(db.GetString("Waiting")) or "Waiting"
        finally:
            App.g_kLocalizationManager.Unload(db)
    except Exception:
        return "Waiting"


def announce_warp_engaged() -> None:
    """Return the Helm officer to "Waiting" once a warp actually engages.

    The counterpart to `announce_course_set` above.  Picking a destination
    routes through HelmCharacterHandlers.SetCourse, which sets the Helm status
    to "ReadyToWarp"; stock BC clears it again in
    Bridge/HelmMenuHandlers.py:WarpPressed (:871-872) when the warp button is
    pressed.  Our CEF modal replaced BC's SortedRegionMenu, and
    `engine.appc.warp_button.engine_warp_step` -- the engine step that runs at
    the bottom of the ET_WARP_BUTTON_PRESSED chain -- deliberately does not run
    SDK WarpPressed itself (spec §1: its pre-warp camera cutscene would fight
    the flythrough). `engine/appc/warp_gates.py` reproduces WarpPressed's
    *gating*; this function is what reproduces this particular side effect --
    before it existed, nothing did, so the Helm box advertised a pending warp
    for the rest of the session (observed live at Starbase 12 after a
    completed warp).

    Deliberately NOT reproducing two other things WarpPressed does in the same
    block:

    * `pHelm.SetActive(1)` — BC clears that in HelmCharacterHandlers.AIDone,
      which our warp path never reaches, so setting it would leave the officer
      highlighted forever: the same stuck-state class this function removes.
    * the `<Name>Yes<1-4>` acknowledgement line — a missing TGL key here kills
      voice *and* subtitle, so it is worth landing separately and verifying on
      its own rather than riding along with a status fix.

    Safe to call with no bridge set: `warp_button.engage` runs off a
    CEF-click-triggered event dispatch and a raise there is swallowed, which
    would silently drop the warp.
    """
    import App
    bridge = App.g_kSetManager.GetSet("bridge")
    char = (App.CharacterClass_GetObject(bridge, "Helm")
            if bridge is not None else None)
    if char is None:
        return
    char.SetStatus(_waiting_status())
