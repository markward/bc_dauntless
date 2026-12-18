"""Unit tests for SetClass and SetManager."""
import pytest
import App
from engine.appc.sets import SetClass, SetManager, SetClass_Create
from engine.appc.ships import ShipClass_Create
from tests.helpers import obj_members  # noqa: E402


def test_set_class_create_returns_set():
    s = SetClass_Create()
    assert isinstance(s, SetClass)


def test_set_class_name_roundtrip():
    s = SetClass_Create()
    s.SetName("Biranu1")
    assert s.GetName() == "Biranu1"


def test_set_class_add_and_get_object():
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    result = s.AddObjectToSet(ship, "player")
    assert result is True
    assert s.GetObject("player") is ship


def test_set_class_add_sets_name_on_object():
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "USS Enterprise")
    assert ship.GetName() == "USS Enterprise"


def test_set_class_get_missing_returns_none():
    s = SetClass_Create()
    assert s.GetObject("no such ship") is None


def test_set_class_delete_object():
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "ship1")
    s.DeleteObjectFromSet("ship1")
    assert s.GetObject("ship1") is None


def test_set_manager_add_and_get():
    mgr = SetManager()
    s = SetClass_Create()
    mgr.AddSet(s, "TestSet")
    assert mgr.GetSet("TestSet") is s


def test_set_manager_add_sets_name():
    mgr = SetManager()
    s = SetClass_Create()
    mgr.AddSet(s, "Biranu1")
    assert s.GetName() == "Biranu1"


def test_set_manager_get_missing_returns_none():
    mgr = SetManager()
    assert mgr.GetSet("no such set") is None


def test_set_manager_delete_set():
    mgr = SetManager()
    s = SetClass_Create()
    mgr.AddSet(s, "TempSet")
    mgr.DeleteSet("TempSet")
    assert mgr.GetSet("TempSet") is None


def test_set_manager_delete_all_sets():
    mgr = SetManager()
    mgr.AddSet(SetClass_Create(), "A")
    mgr.AddSet(SetClass_Create(), "B")
    mgr.DeleteAllSets()
    assert mgr.GetNumSets() == 0


def test_app_g_kSetManager_accessible():
    assert App.g_kSetManager is not None


def test_app_set_class_create():
    s = App.SetClass_Create()
    assert isinstance(s, SetClass)


# ── SetClass cameras ──────────────────────────────────────────────────────────

def test_get_camera_returns_none_when_unset():
    """CutsceneCameraBegin's `if not pSet.GetCamera(name):` guard depends on
    a freshly-loaded set having no cameras yet."""
    s = SetClass()
    assert s.GetCamera("CutsceneCam") is None


def test_add_camera_then_get_round_trip():
    s = SetClass()
    cam = object()
    s.AddCameraToSet(cam, "CutsceneCam")
    assert s.GetCamera("CutsceneCam") is cam


def test_active_camera_round_trip():
    s = SetClass()
    cam = object()
    s.AddCameraToSet(cam, "MainCam")
    assert s.GetActiveCamera() is None
    s.SetActiveCamera("MainCam")
    assert s.GetActiveCamera() is cam


def test_remove_camera_clears_active_when_active():
    s = SetClass()
    cam = object()
    s.AddCameraToSet(cam, "MainCam")
    s.SetActiveCamera("MainCam")
    s.RemoveCameraFromSet("MainCam")
    assert s.GetCamera("MainCam") is None
    assert s.GetActiveCamera() is None


# ── SetManager rendered-set tracking ──────────────────────────────────────────

def test_make_rendered_set_round_trip():
    sm = App.g_kSetManager
    pSet = SetClass()
    sm.AddSet(pSet, "bridge")
    sm.MakeRenderedSet("bridge")
    assert sm.GetRenderedSet() is pSet


def test_get_rendered_set_returns_none_when_unset():
    from engine.appc.sets import SetManager
    fresh = SetManager()
    assert fresh.GetRenderedSet() is None


# ── SetClass.GetFirstObject / GetNextObject iteration ────────────────────────

def test_get_first_object_returns_none_when_empty():
    s = SetClass()
    assert s.GetFirstObject() is None


def test_get_first_object_returns_first_inserted():
    from engine.appc.objects import ObjectClass
    s = SetClass()
    a, b = ObjectClass(), ObjectClass()
    s.AddObjectToSet(a, "alpha")
    s.AddObjectToSet(b, "beta")
    assert s.GetFirstObject() is a


def test_get_next_object_walks_in_insertion_order():
    from engine.appc.objects import ObjectClass
    s = SetClass()
    a, b, c = ObjectClass(), ObjectClass(), ObjectClass()
    s.AddObjectToSet(a, "alpha")
    s.AddObjectToSet(b, "beta")
    s.AddObjectToSet(c, "gamma")
    assert s.GetNextObject(a.GetObjID()) is b
    assert s.GetNextObject(b.GetObjID()) is c


def test_get_next_object_wraps_to_first():
    """SDK iteration loop relies on wrap-around to detect end-of-iteration."""
    from engine.appc.objects import ObjectClass
    s = SetClass()
    a, b = ObjectClass(), ObjectClass()
    s.AddObjectToSet(a, "alpha")
    s.AddObjectToSet(b, "beta")
    assert s.GetNextObject(b.GetObjID()) is a


def test_get_next_object_returns_none_for_unknown_id():
    s = SetClass()
    assert s.GetNextObject(999999) is None


def test_set_lights_initially_empty():
    pSet = App.SetClass_Create()
    assert pSet._lights == []
    assert pSet._lights_by_name == {}
    assert pSet.GetLight("missing") is None


def test_set_create_ambient_light_4_arg():
    from engine.appc.lights import Light
    pSet = App.SetClass_Create()
    light = pSet.CreateAmbientLight(1.0, 1.0, 1.0, 0.7, "ambientlight1")
    assert isinstance(light, Light)
    assert light._kind == Light.KIND_AMBIENT
    assert light._color == (1.0, 1.0, 1.0)
    assert light._dimmer == 0.7
    assert pSet._lights == [light]
    assert pSet.GetLight("ambientlight1") is light


def test_set_create_directional_light_8_arg():
    from engine.appc.lights import Light
    pSet = App.SetClass_Create()
    light = pSet.CreateDirectionalLight(1, 1, 1, 1, 1, 0, 0, "light1")
    assert light._kind == Light.KIND_DIRECTIONAL
    assert light._color == (1.0, 1.0, 1.0)
    assert light._dimmer == 1.0
    assert light._direction_world == (1.0, 0.0, 0.0)
    assert pSet.GetLight("light1") is light


def test_set_backdrops_initially_empty():
    pSet = App.SetClass_Create()
    assert pSet._backdrops == []


def test_add_backdrop_to_set_appends_in_order():
    pSet = App.SetClass_Create()
    star = App.StarSphere_Create()
    cloud1 = App.BackdropSphere_Create()
    cloud2 = App.BackdropSphere_Create()
    pSet.AddBackdropToSet(star, "stars")
    pSet.AddBackdropToSet(cloud1, "nebula1")
    pSet.AddBackdropToSet(cloud2, "nebula2")
    assert pSet._backdrops == [star, cloud1, cloud2]


def test_add_backdrop_assigns_name_to_object():
    pSet = App.SetClass_Create()
    star = App.StarSphere_Create()
    pSet.AddBackdropToSet(star, "Backdrop stars")
    assert star.GetName() == "Backdrop stars"


def test_set_unrelated_renderer_methods_still_stub():
    """Regression: SetClass's BC stubs (a _RendererStub each, once a
    catch-all) still handle non-light methods."""
    pSet = App.SetClass_Create()
    # SetBackgroundModel is now implemented — call succeeds and records state.
    pSet.SetBackgroundModel("data/Models/Sets/X.nif", 0, 0, 0)
    assert pSet.GetBackgroundModelNIF() == "data/Models/Sets/X.nif"


def test_set_get_display_name_fills_out_param():
    """SDK idiom (HelmMenuHandlers.py:405, BridgeHandlers.py:1403):
    kName = App.TGString(); pSet.GetDisplayName(kName). Previously fell
    through __getattr__ to a _RendererStub, so the "Entering <system>"
    banner showed no system name."""
    from engine.appc.localization import TGString
    from engine.appc.sets import SetClass_MakeDisplayName

    s = SetClass()
    s.SetName("Albirea1")
    k = App.TGString()
    s.GetDisplayName(k)
    assert str(k) == SetClass_MakeDisplayName("Albirea1")
    assert str(k) == "Albirea 1"  # trailing-digit fallback is deterministic
    assert isinstance(k, TGString)


def test_set_get_display_name_no_arg_returns_tgstring():
    from engine.appc.localization import TGString

    s = SetClass()
    s.SetName("Vesuvi System")
    got = s.GetDisplayName()
    assert isinstance(got, TGString)
    assert str(got) == "Vesuvi System"


def _fresh_manager_with_bridge():
    import App
    from engine.appc.sets import SetManager, SetClass
    mgr = SetManager()
    bridge = SetClass()
    space = SetClass()
    mgr.AddSet(bridge, "bridge")
    mgr.AddSet(space, "Vesuvi6")
    return mgr, bridge, space


def test_rendered_set_is_bridge_while_bridge_visible():
    import engine.appc.top_window as top_window
    top_window.reset_for_tests()                      # bridge visible (default)
    mgr, bridge, space = _fresh_manager_with_bridge()
    mgr.MakeRenderedSet("Vesuvi6")
    # SDK-facing: on the bridge, the bridge IS the rendered set
    # (MissionLib.EndCutscene's restore conditional, MissionLib.py:790).
    assert mgr.GetRenderedSet() is bridge
    # Engine-internal: the explicit MakeRenderedSet target is unaffected.
    assert mgr.get_explicit_rendered_set() is space


def test_rendered_set_follows_explicit_when_tactical():
    import engine.appc.top_window as top_window
    top_window.reset_for_tests()
    top_window.TopWindow_GetTopWindow().ForceTacticalVisible()
    mgr, bridge, space = _fresh_manager_with_bridge()
    mgr.MakeRenderedSet("Vesuvi6")
    assert mgr.GetRenderedSet() is space
    assert mgr.get_explicit_rendered_set() is space


def test_rendered_set_bridge_flag_without_bridge_set_falls_back():
    # Headless harnesses have no "bridge" set registered; the flag must
    # not make GetRenderedSet return None-forever.
    import engine.appc.top_window as top_window
    top_window.reset_for_tests()                      # bridge visible
    from engine.appc.sets import SetManager, SetClass
    mgr = SetManager()
    space = SetClass()
    mgr.AddSet(space, "Vesuvi6")
    mgr.MakeRenderedSet("Vesuvi6")
    assert mgr.GetRenderedSet() is space


def test_resolve_active_set_ignores_bridge_visibility():
    # Exterior lighting must key off the explicit rendered set even while
    # the player is on the bridge (bridge sets have their own lights; the
    # exterior scene must not inherit them).
    import App
    import engine.appc.top_window as top_window
    from engine.appc.sets import SetClass
    from engine.host_loop import _resolve_active_set

    top_window.reset_for_tests()                      # bridge visible
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._rendered_set_name = None

    bridge = SetClass()
    bridge._lights = [object()]                       # bridge has lights
    space = SetClass()
    space._lights = [object()]
    App.g_kSetManager.AddSet(bridge, "bridge")
    App.g_kSetManager.AddSet(space, "Vesuvi6")
    App.g_kSetManager.MakeRenderedSet("Vesuvi6")

    assert _resolve_active_set(None) is space


def test_get_rendered_set_ignores_bridge_shortcut_during_cutscene():
    """During a cutscene the true render target (MakeRenderedSet — the space set
    for a docking cutscene) must win over the bridge-visible shortcut, so
    Bridge/HelmMenuHandlers.DockStarbase12's `sOldSet = GetRenderedSet()` capture
    is correct on a BRIDGE-start dock (it was wrongly "bridge" before, so the
    delayed ChangeRenderedSet(sOldSet) restore was a no-op and the undock
    exterior camera never re-engaged). EndCutscene clears cutscene mode before
    its own GetRenderedSet() comparison, so that path is unchanged."""
    from engine.appc import top_window
    top_window.reset_for_tests()
    App.g_kSetManager._sets.clear()
    space = SetClass_Create(); space.SetName("Starbase12")
    App.g_kSetManager.AddSet(space, "Starbase12")
    bridge = SetClass_Create(); bridge.SetName("bridge")
    App.g_kSetManager.AddSet(bridge, "bridge")
    App.g_kSetManager.MakeRenderedSet("Starbase12")

    tw = top_window.TopWindow_GetTopWindow()
    tw.ForceBridgeVisible()                       # bridge-visible flag up

    # Not in a cutscene: the bridge shortcut wins (stock BC semantics).
    assert App.g_kSetManager.GetRenderedSet() is bridge
    # In a cutscene: the real MakeRenderedSet target (space set) wins.
    tw.StartCutscene()
    assert App.g_kSetManager.GetRenderedSet() is space
    # Cutscene ends: the shortcut is restored.
    tw.EndCutscene()
    assert App.g_kSetManager.GetRenderedSet() is bridge


# ── SetClass.GetTargetableObjects ────────────────────────────────────────────
# CinematicInterfaceHandlers.CameraTarget:356 does
#   lSources = pSet.GetTargetableObjects(pPlayer, 0)
#   if lSources: ... range(len(lSources)) ...
# With no real method the name fell through SetClass.__getattr__ to a truthy,
# non-iterable _RendererStub: the `if` passed and len() raised
#   TypeError: object of type '_RendererStub' has no len()
# — the live F3 crash. Same bug class as GetNavPoints (sets.py:481).


def test_get_targetable_objects_result_supports_len_and_indexing():
    """THE crash reproduction: the SDK's `range(len(lSources))` +
    `lSources[i]` must work on whatever this returns."""
    s = SetClass_Create()
    player = ShipClass_Create("Galaxy")
    other = ShipClass_Create("Galaxy")
    s.AddObjectToSet(player, "player")
    s.AddObjectToSet(other, "other")

    lSources = s.GetTargetableObjects(player, 0)

    assert len(lSources) == 1
    assert lSources[0] is other
    assert list(lSources) == [other]


def test_get_targetable_objects_on_an_empty_set_is_falsy_not_a_truthy_stub():
    """A set with nothing to target must return an EMPTY list, so the SDK's
    `if lSources:` guard is skipped. A stub was truthy here."""
    s = SetClass_Create()
    assert s.GetTargetableObjects(None, 0) == []
    assert not s.GetTargetableObjects(None, 0)


def test_get_targetable_objects_skips_the_skip_object():
    s = SetClass_Create()
    player = ShipClass_Create("Galaxy")
    s.AddObjectToSet(player, "player")
    assert s.GetTargetableObjects(player, 0) == []
    assert s.GetTargetableObjects(None, 0) == [player]


def test_get_targetable_objects_excludes_untargetable_objects():
    s = SetClass_Create()
    visible = ShipClass_Create("Galaxy")
    hidden = ShipClass_Create("Galaxy")
    hidden.SetTargetable(0)
    s.AddObjectToSet(visible, "visible")
    s.AddObjectToSet(hidden, "hidden")
    assert s.GetTargetableObjects(None, 0) == [visible]


def test_get_targetable_objects_keeps_objects_with_no_istargetable_at_all():
    """The property default is permissive (properties.py:260), and an object
    that cannot answer must not silently vanish from the list — the same
    treatment camera_modes._target_alive gives a missing IsDying. Asked via
    engine.core.ids.implements: hasattr() cannot answer it where the class
    has the BC name as a stub (before Stage 4d, every unknown name)."""
    from engine.core.ids import TGObject

    class _Bare(TGObject):
        pass

    s = SetClass_Create()
    bare = _Bare()
    assert not any("IsTargetable" in k.__dict__ for k in type(bare).__mro__)
    s.AddObjectToSet(bare, "bare")
    assert s.GetTargetableObjects(None, 0) == [bare]


def test_adding_and_removing_a_bare_tgobject_needs_no_catch_all(monkeypatch):
    """Stage 4d (R1): a TGObject with no SetName / GetName of its own is
    added and removed as before once TGObject's catch-all is gone: it is not
    renamed and posts no group membership event (the catch-all used to
    answer both with stubs: a no-op rename, and a name no group holds)."""
    from engine.core.ids import TGObject

    class _Bare(TGObject):
        pass

    s = SetClass_Create()
    bare = _Bare()
    s.AddObjectToSet(bare, "bare")
    assert s.GetTargetableObjects(None, 0) == [bare]
    s.RemoveObjectFromSet("bare")


def test_get_targetable_objects_must_be_alive_flag_filters_dying_objects():
    """bMustBeAlive=1 drops a dying object; =0 (what CameraTarget passes, with
    the comment "Sources don't need to be alive...") keeps it."""
    s = SetClass_Create()
    alive = ShipClass_Create("Galaxy")
    dying = ShipClass_Create("Galaxy")
    obj_members.put(dying, _dying=True)
    s.AddObjectToSet(alive, "alive")
    s.AddObjectToSet(dying, "dying")

    assert s.GetTargetableObjects(None, 0) == [alive, dying]
    assert s.GetTargetableObjects(None, 1) == [alive]


def test_get_targetable_objects_must_be_alive_keeps_objects_with_no_isdying():
    """An object that never dies and does not implement IsDying must survive
    the bMustBeAlive filter rather than be dropped by a stub call. (Real
    placements are excluded a line earlier, by IsTargetable — see
    test_get_targetable_objects_excludes_waypoints_and_placements; this pins
    the bMustBeAlive leg on its own.)"""
    from engine.core.ids import TGObject

    class _Bare(TGObject):
        pass

    s = SetClass_Create()
    bare = _Bare()
    assert not any("IsDying" in k.__dict__ for k in type(bare).__mro__)
    s.AddObjectToSet(bare, "bare")
    assert s.GetTargetableObjects(None, 1) == [bare]


def test_get_targetable_objects_excludes_waypoints_and_placements():
    """THE live F3 defect: CameraTarget cycles its camera Source through this
    list, so a targetable waypoint parked the cinematic camera on a nav marker
    instead of a ship. Placements are not targetable in BC — the exclusion is
    PlacementObject's own IsTargetable, not a special case in this filter."""
    from engine.appc.placement import PlacementObject, Waypoint

    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "ship")
    s.AddObjectToSet(Waypoint(), "wp1")
    s.AddObjectToSet(PlacementObject(), "placement1")

    assert s.GetTargetableObjects(None, 0) == [ship]


# ── SetClass.GetNavPoints ────────────────────────────────────────────────────
# Bridge/HelmMenuHandlers.SetupNavPointsMenuFromSet:1096 does
#   lNavPoints = pSet.GetNavPoints()
#   for pNavPoint in lNavPoints: ...AddChild(button); bOpenable = 1
#   if bOpenable: SetOpenable(); SetEnabled()
#   else:         SetNotOpenable(); SetDisabled()
# so this list IS the Helm > Nav Points menu's enabled state. It used to be a
# hardcoded `return []` from the era when the headless model had no nav-point
# objects, which left the row permanently greyed and un-openable — the live
# E1M1 defect: after warping to Starbase 12 the mission tells you to use a nav
# point, and the menu will not open.


def test_get_nav_points_returns_placements_flagged_as_nav_points():
    """THE E1M1 repro. E1M1.py:654 runs E1M1_Starbase12_P.LoadPlacements, which
    creates waypoint "Starbase Nav" with SetNavPoint(1) — the one flagged
    placement in that set. It must come back out of the set."""
    from engine.appc.placement import Waypoint

    s = SetClass_Create()
    nav = Waypoint()
    nav.SetNavPoint(1)
    s.AddObjectToSet(nav, "Starbase Nav")

    assert s.GetNavPoints() == [nav]


def test_get_nav_points_excludes_placements_not_flagged():
    """E1M1_Starbase12_P.py creates five waypoints; four call SetNavPoint(0)
    and only "Starbase Nav" calls SetNavPoint(1). Returning the cutscene
    camera marks would put DockingCam in the player's Helm menu."""
    from engine.appc.placement import Waypoint

    s = SetClass_Create()
    nav = Waypoint()
    nav.SetNavPoint(1)
    cam = Waypoint()
    cam.SetNavPoint(0)
    s.AddObjectToSet(cam, "DockingCam")
    s.AddObjectToSet(nav, "Starbase Nav")

    assert s.GetNavPoints() == [nav]


def test_get_nav_points_excludes_ships():
    """A ShipClass does not implement IsNavPoint, so a stub answers it (an
    explicit BC stub, or before Stage 4d TGObject's catch-all) with a truthy
    _Stub — a hasattr/getattr filter would bill every ship in the set as a
    nav point. Must be asked via engine.core.ids.implements."""
    from engine.appc.placement import Waypoint

    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    nav = Waypoint()
    nav.SetNavPoint(1)
    s.AddObjectToSet(ship, "Starbase 12")
    s.AddObjectToSet(nav, "Starbase Nav")

    assert s.GetNavPoints() == [nav]


def test_get_nav_points_on_a_set_with_none_is_an_empty_iterable_list():
    """Regression guard on the original defect this method was added for: the
    SDK's `for pNavPoint in lNavPoints` must not meet a non-iterable
    _RendererStub, and `if len(lNavPoints)` must be 0 so the menu is disabled
    rather than opened empty."""
    s = SetClass_Create()
    s.AddObjectToSet(ShipClass_Create("Galaxy"), "ship")

    assert s.GetNavPoints() == []
    assert not s.GetNavPoints()
    assert len(s.GetNavPoints()) == 0


# ── removal clears the object's containing set ───────────────────────────────

def test_remove_object_from_set_clears_its_containing_set():
    """A ship removed from its set must stop reporting that set as its
    containing set -- else a torpedo (or anything else keyed off
    GetContainingSet()) can keep interacting with it via a stale frame."""
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "ship1")
    assert ship.GetContainingSet() is s
    s.RemoveObjectFromSet("ship1")
    assert ship.GetContainingSet() is None


def test_delete_object_from_set_clears_its_containing_set():
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "ship1")
    s.DeleteObjectFromSet("ship1")
    assert ship.GetContainingSet() is None


def test_remove_object_from_set_survives_a_raising_sensor_contacts_hook(monkeypatch):
    """sensor_contacts.on_exited_set must not be able to leave an object
    half-removed: if it raises (a bug in the sensor manager, or a weird
    weakref state), RemoveObjectFromSet still finishes the removal rather
    than propagating the exception out of a set-membership operation."""
    from engine.appc import sensor_contacts

    def _boom(pSet, obj):
        raise RuntimeError("boom")

    monkeypatch.setattr(sensor_contacts, "on_exited_set", _boom)
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "ship1")

    s.RemoveObjectFromSet("ship1")   # must not raise

    assert s.GetObject("ship1") is None
    assert ship.GetContainingSet() is None


def test_delete_object_from_set_survives_a_raising_sensor_contacts_hook(monkeypatch):
    from engine.appc import sensor_contacts

    def _boom(pSet, obj):
        raise RuntimeError("boom")

    monkeypatch.setattr(sensor_contacts, "on_exited_set", _boom)
    s = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    s.AddObjectToSet(ship, "ship1")

    s.DeleteObjectFromSet("ship1")   # must not raise

    assert s.GetObject("ship1") is None
    assert ship.GetContainingSet() is None


def test_remove_object_from_set_does_not_clobber_a_later_add_to_another_set():
    """If something re-adds the object to a DIFFERENT set before removal
    finishes (a synchronous handler on the removal broadcast), the removal
    must not stomp that new containing set back to None."""
    a = SetClass_Create()
    b = SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    a.AddObjectToSet(ship, "ship1")

    def _rehome(event, obj, name):
        if event == "removed":
            b.AddObjectToSet(ship, "ship1")

    a.subscribe(_rehome)
    a.RemoveObjectFromSet("ship1")
    assert ship.GetContainingSet() is b
