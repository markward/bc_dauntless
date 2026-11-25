"""Shared fixtures for PR 2b integration tests.  Loads Galaxy + sets up
the input pipeline + a configurable target ship.
"""
import importlib
import sys

import pytest
import App
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.math import TGPoint3
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members


def _setup_input_chain(ship):
    """Mirror _bootstrap_firing_pipeline + the RegisterUnicodeKey calls
    that KeyConfig.MapScancodes does in production."""
    App.Game_GetCurrentPlayer = lambda: ship

    # In production KeyConfig.MapScancodes() does this; tests inline it.
    App.g_kInputManager.RegisterUnicodeKey(App.WC_LBUTTON, App.KY_LBUTTON, None, "LButton")
    App.g_kInputManager.RegisterUnicodeKey(App.WC_RBUTTON, App.KY_RBUTTON, None, "RButton")

    tcw = App.TacticalControlWindow_GetTacticalControlWindow()
    # Reset to prevent duplicate handlers from prior fixture runs.
    tcw.RemoveAllInstanceHandlers()
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)
    import DefaultKeyboardBinding
    DefaultKeyboardBinding.Initialize()
    import TacticalInterfaceHandlers
    TacticalInterfaceHandlers.Initialize(tcw)


def _load_galaxy_hardpoint(ship):
    App.g_kModelPropertyManager.ClearLocalTemplates()
    mod_name = "ships.Hardpoints.galaxy"
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    mod = sys.modules[mod_name]
    mod.LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    return ship


@pytest.fixture
def combat_set():
    """The one set galaxy_red and every target_ship_at ship stand in: a
    torpedo, collision or splash only reaches objects in its own FRAME
    (engine.systems.frames), and objects in one set are always one frame.
    Unregistered, so no set walk sees it; a torpedo joins it through its
    shooter (projectiles.register's set join)."""
    return App.SetClass_Create()


@pytest.fixture
def rostered(combat_set):
    """Opt-in: `combat_set` registered with the set manager, and a function
    making objects its MEMBERS (AddObjectToSet, under their own names). The
    combat step's scan reads the Ships roster -- every ShipClass member of
    every managed set (native App layer Stage 11+12 Task B2), as the host's
    tick list does -- so a ship a torpedo or a bolt must hit has to be in
    it. The set leaves the manager at teardown."""
    name = "IntegrationRosterSet"
    App.g_kSetManager._sets[name] = combat_set

    def enroll(*objs):
        for obj in objs:
            combat_set.AddObjectToSet(obj, obj.GetName())
        return combat_set
    yield enroll
    App.g_kSetManager._sets.pop(name, None)


@pytest.fixture
def galaxy_red(combat_set):
    """Galaxy at RED alert with hardpoint loaded + input chain wired."""
    from engine.appc import projectiles, hit_vfx
    projectiles._active.clear()
    hit_vfx.reset()

    ship = ShipClass_Create("Galaxy")
    _load_galaxy_hardpoint(ship)
    _setup_input_chain(ship)
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    obj_members.set_containing_set(ship, combat_set)

    yield ship

    projectiles._active.clear()
    hit_vfx.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()
    for k in list(sys.modules):
        if k == "ships" or k.startswith("ships."):
            del sys.modules[k]
    tcw = App.TacticalControlWindow_GetTacticalControlWindow()
    tcw.RemoveAllInstanceHandlers()
    from engine.core.game import Game_GetCurrentPlayer as _real_gcp
    App.Game_GetCurrentPlayer = _real_gcp


@pytest.fixture
def target_ship_at(combat_set, monkeypatch):
    """Factory: returns a function that creates a stub target ship at a
    given world position with hull + optional shields.
    """
    def make(x, y, z, hull_max=10000.0, shields_strength=0.0, radius=20.0):
        from engine.appc.subsystems import HullSubsystem
        tgt = ShipClass_Create("Target")
        hull = HullSubsystem("Hull")
        hull.SetMaxCondition(hull_max)
        ship_members.put(tgt, _hull=hull)
        tgt.SetWorldLocation(TGPoint3(x, y, z))
        obj_members.set_containing_set(tgt, combat_set)
        obj_members.put(tgt, _radius=radius)
        # Provide GetRadius accessor (some code paths read it). Through
        # monkeypatch: a bare class assignment outlived the test and made
        # every later native-combat step see ShipClass as patched.
        monkeypatch.setattr(type(tgt), "GetRadius",
                            lambda self: self.GetBaseRadius())
        if shields_strength > 0.0:
            from engine.appc.subsystems import ShieldSubsystem
            from engine.appc.properties import ShieldProperty
            shields = ShieldSubsystem("Shields")
            for f in range(ShieldProperty.NUM_SHIELDS):
                shields.SetMaxShields(f, shields_strength)
            ship_members.put(tgt, _shield_subsystem=shields)
        return tgt
    return make
