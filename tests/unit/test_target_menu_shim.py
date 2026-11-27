"""Unit tests for the target-list SDK shim (engine/appc/target_menu.py)."""
from tests.helpers import sub_members as _sm
import pytest

import App
from engine.appc.ships import ShipClass
from engine.appc.perception import Contact


def _listed(*ships):
    """Contact records for ships the player can see and target — what
    perceived_by returns for an in-range, uncloaked, living contact.

    set_contacts takes perception.Contact records rather than bare ships: the
    record carries the frame's verdict, and the menu derives the listing from
    `targetable`. Row IsVisible is NOT derived from `perceivable` — set_contacts
    asserts SetVisible() on every listed row, so that flag answers nothing about
    detectability; readers that need it read `perceivable` off the record.
    The distance is 0.0 because nothing in this file reads it.
    """
    return [Contact(ship=s, surface_gu=0.0,
                    perceivable=True, targetable=True) for s in ships]




@pytest.fixture(autouse=True)
def _reset_singletons():
    """Reset module-level singletons between tests so ordering doesn't matter.

    Also ensures the "bridge" set exists in g_kSetManager — required by
    RebuildShipMenus — and is cleaned up afterwards so tests that add ships
    don't bleed across.
    """
    from engine.appc.sets import SetClass
    App._reset_target_menu_singleton()
    # Register a fresh bridge set for every test that needs it.
    bridge_set = SetClass()
    App.g_kSetManager.AddSet(bridge_set, "bridge")
    yield
    App._reset_target_menu_singleton()
    App.g_kSetManager.DeleteSet("bridge")


def test_st_subsystem_menu_records_ship_and_defaults_visible():
    ship = ShipClass()
    ship.SetName("Test Ship")
    menu = App.STSubsystemMenu(ship)
    assert menu.GetShip() is ship
    assert menu.IsVisible() == 1


def test_st_subsystem_menu_show_name_methods_set_and_clear_the_caption():
    """ShowUnknownName / ShowRealName drive the row's caption
    (GetCaption()): sensor-tiers §5 wires them from Contact.identified, so
    they are no longer no-ops. Must not raise, and the caption must flip
    between the placeholder and the real label."""
    ship = ShipClass()
    ship.SetName("Test Ship")
    menu = App.STSubsystemMenu(ship)
    menu.ShowUnknownName()
    assert menu.GetCaption() != menu.GetLabel()
    menu.ShowRealName()
    assert menu.GetCaption() == menu.GetLabel()


def test_st_component_menu_is_st_menu_subclass():
    """STComponentMenu never invoked from SDK Python; bare subclass is enough."""
    from engine.appc.characters import STMenu
    assert issubclass(App.STComponentMenu, STMenu)


def test_st_target_menu_inherits_st_top_level_menu():
    from engine.appc.characters import STTopLevelMenu
    menu = App.STTargetMenu("Targets")
    assert isinstance(menu, STTopLevelMenu)
    assert menu.GetLabel() == "Targets"


def test_st_target_menu_child_traversal():
    target_menu = App.STTargetMenu("Targets")
    ship_a, ship_b, ship_c = ShipClass(), ShipClass(), ShipClass()
    ship_a.SetName("A"); ship_b.SetName("B"); ship_c.SetName("C")
    # Membership is pushed, not appended: children are derived from the
    # contact list, so the menu builds its own rows.
    target_menu.set_contacts(_listed(ship_a, ship_b, ship_c))
    sub_a = target_menu.GetObjectEntry(ship_a)
    sub_b = target_menu.GetObjectEntry(ship_b)
    sub_c = target_menu.GetObjectEntry(ship_c)

    assert target_menu.GetFirstChild() is sub_a
    assert target_menu.GetLastChild() is sub_c
    assert target_menu.GetNextChild(sub_a) is sub_b
    assert target_menu.GetNextChild(sub_c) is None
    assert target_menu.GetPrevChild(sub_c) is sub_b
    assert target_menu.GetPrevChild(sub_a) is None


def test_st_target_menu_nth_child_indexes_the_listed_rows():
    """GetNthChild must index the same rows GetNumChildren counts; STMenu's
    generic one indexes _children, which the target menu does not use."""
    target_menu = App.STTargetMenu("Targets")
    ship_a, ship_b = ShipClass(), ShipClass()
    ship_a.SetName("A"); ship_b.SetName("B")
    target_menu.set_contacts(_listed(ship_a, ship_b))

    assert target_menu.GetNumChildren() == 2
    assert target_menu.GetNthChild(0) is target_menu.GetObjectEntry(ship_a)
    assert target_menu.GetNthChild(1) is target_menu.GetObjectEntry(ship_b)
    assert target_menu.GetNthChild(2) is None
    assert target_menu.GetNthChild(-1) is None


def test_st_target_menu_get_object_entry_by_ship_identity():
    target_menu = App.STTargetMenu("Targets")
    ship_a, ship_b = ShipClass(), ShipClass()
    ship_a.SetName("A"); ship_b.SetName("B")
    target_menu.set_contacts(_listed(ship_a, ship_b))
    sub_a = target_menu.GetFirstChild()
    sub_b = target_menu.GetLastChild()
    assert sub_a.GetShip() is ship_a
    assert sub_b.GetShip() is ship_b
    assert target_menu.GetObjectEntry(ship_a) is sub_a
    assert target_menu.GetObjectEntry(ship_b) is sub_b
    stranger = ShipClass(); stranger.SetName("?")
    assert target_menu.GetObjectEntry(stranger) is None


def test_create_w_installs_singleton():
    App._reset_target_menu_singleton()
    assert App.STTargetMenu_GetTargetMenu() is None

    menu = App.STTargetMenu_CreateW("Targets")
    assert isinstance(menu, App.STTargetMenu)
    assert menu.GetLabel() == "Targets"
    assert App.STTargetMenu_GetTargetMenu() is menu


def test_subsystem_menu_cast_lenient_passthrough():
    """Mirrors STMenu_Cast — real instance → self; None → None; other → pass through."""
    ship = ShipClass()
    menu = App.STSubsystemMenu(ship)
    assert App.STSubsystemMenu_Cast(menu) is menu
    assert App.STSubsystemMenu_Cast(None) is None
    sentinel = object()
    assert App.STSubsystemMenu_Cast(sentinel) is sentinel


def test_clear_target_list_removes_all_rows():
    target_menu = App.STTargetMenu("Targets")
    target_menu.set_contacts(_listed(ShipClass(), ShipClass()))
    assert target_menu.GetFirstChild() is not None
    target_menu.ClearTargetList()
    assert target_menu.GetFirstChild() is None


def test_clear_persistent_target_drops_hint():
    target_menu = App.STTargetMenu("Targets")
    target_menu._persistent_target_name = "USS Enterprise"
    target_menu.ClearPersistentTarget()
    assert target_menu._persistent_target_name is None


def test_only_the_published_persistent_target_accessor_exists():
    """`ClearPersistentTarget` is real SWIG surface — sdk/Build/scripts/App.py
    :8074, called from TacticalInterfaceHandlers.py:656,
    Bridge/HelmMenuHandlers.py:947 and Multiplayer/MissionShared.py:354 — so it
    stays.

    `SetPersistentTarget` / `GetPersistentTarget` were never published (grep
    App.py: the only `PersistentTarget` binding is the Clear one) and were ours
    alone, with zero production callers. `GetPersistentTarget`'s docstring
    claimed a save/load reader that re-fires `ET_RESTORE_PERSISTENT_TARGET`;
    nothing in this tree defines or fires that event. Deleted rather than left
    as a plausible-looking hook nobody drives. If persistent-target restore is
    ever built, add the accessors back WITH the caller.
    """
    from engine.appc.target_menu import STTargetMenu

    assert hasattr(STTargetMenu, "ClearPersistentTarget")
    assert not hasattr(STTargetMenu, "SetPersistentTarget")
    assert not hasattr(STTargetMenu, "GetPersistentTarget")


def _make_mission_with_groups(friendly=(), enemy=(), neutral=()):
    from engine.core.game import Mission
    m = Mission()
    for name in friendly:
        m.GetFriendlyGroup().AddName(name)
    for name in enemy:
        m.GetEnemyGroup().AddName(name)
    for name in neutral:
        m.GetNeutralGroup().AddName(name)
    return m


def test_resolve_affiliation_uses_mission_groups():
    from engine.appc.target_menu import resolve_affiliation
    mission = _make_mission_with_groups(
        friendly=["F"], enemy=["E"], neutral=["N"]
    )
    f = ShipClass(); f.SetName("F")
    e = ShipClass(); e.SetName("E")
    n = ShipClass(); n.SetName("N")
    u = ShipClass(); u.SetName("U")
    assert resolve_affiliation(f, mission) == "FRIENDLY"
    assert resolve_affiliation(e, mission) == "ENEMY"
    assert resolve_affiliation(n, mission) == "NEUTRAL"
    assert resolve_affiliation(u, mission) == "UNKNOWN"


def test_reset_affiliation_colors_recomputes_each_row():
    from engine.core.game import Game, Episode, _set_current_game

    mission = _make_mission_with_groups(friendly=["Dauntless"], enemy=["Kor"])
    episode = Episode(); episode.SetCurrentMission(mission)
    game = Game(); game.SetCurrentEpisode(episode)
    _set_current_game(game)
    try:
        a = ShipClass(); a.SetName("Dauntless")
        b = ShipClass(); b.SetName("Kor")
        target_menu = App.STTargetMenu("Targets")
        target_menu.set_contacts(_listed(a, b))
        sub_a, sub_b = target_menu.GetObjectEntry(a), target_menu.GetObjectEntry(b)

        target_menu.ResetAffiliationColors()
        assert sub_a.GetAffiliation() == "FRIENDLY"
        assert sub_b.GetAffiliation() == "ENEMY"

        # Defection: Kor changes sides mid-mission.
        mission.GetEnemyGroup().RemoveName("Kor")
        mission.GetFriendlyGroup().AddName("Kor")
        target_menu.ResetAffiliationColors()
        assert sub_b.GetAffiliation() == "FRIENDLY"
    finally:
        _set_current_game(None)


def test_rebuild_ship_menu_creates_row_for_new_ship():
    target_menu = App.STTargetMenu("Targets")
    ship = ShipClass(); ship.SetName("Dauntless")
    assert target_menu.GetObjectEntry(ship) is None

    # set_contacts is the listing path; it calls RebuildShipMenu for any
    # contact without a cached row.
    target_menu.set_contacts(_listed(ship))

    row = target_menu.GetObjectEntry(ship)
    assert isinstance(row, App.STSubsystemMenu)
    assert row.GetShip() is ship


def test_rebuild_ship_menu_reuses_existing_row():
    target_menu = App.STTargetMenu("Targets")
    ship = ShipClass(); ship.SetName("Dauntless")
    target_menu.set_contacts(_listed(ship))
    first = target_menu.GetObjectEntry(ship)
    target_menu.RebuildShipMenu(ship)
    second = target_menu.GetObjectEntry(ship)
    assert first is second


def test_rebuild_ship_menus_walks_bridge_set():
    target_menu = App.STTargetMenu("Targets")
    bridge_set = App.g_kSetManager.GetSet("bridge")
    a = ShipClass(); a.SetName("A"); bridge_set.AddObjectToSet(a, "A")
    b = ShipClass(); b.SetName("B"); bridge_set.AddObjectToSet(b, "B")

    target_menu.RebuildShipMenus()

    assert target_menu.GetObjectEntry(a) is not None
    assert target_menu.GetObjectEntry(b) is not None


def test_rebuild_ship_menu_populates_subsystem_children_in_phase2():
    """Phase-2 update: previously this test asserted empty children
    (Phase 1 deferral). With CT_SHIP_SUBSYSTEM dispatch added,
    subsystem rows now populate."""
    from engine.appc.ships import ShipClass_Create
    target_menu = App.STTargetMenu("Targets")
    ship = ShipClass_Create("Test")
    ship.SetName("Dauntless")
    target_menu.set_contacts(_listed(ship))
    row = target_menu.GetObjectEntry(ship)
    assert row is not None
    assert len(_sm.get(row, '_children')) > 0


def test_rebuild_ship_menu_populates_subsystem_rows():
    """RebuildShipMenu walks all targetable subsystems and creates a
    child row per subsystem under the ship's STSubsystemMenu.

    A ShipClass_Create()'d ship has the default subsystem set installed,
    so the row should now have several children (sensor, impulse,
    weapons, shields, hull etc.)."""
    from engine.appc.ships import ShipClass_Create

    target_menu = App.STTargetMenu("Targets")
    ship = ShipClass_Create("Test")
    ship.SetName("Test Ship")

    target_menu.set_contacts(_listed(ship))
    row = target_menu.GetObjectEntry(ship)

    assert len(_sm.get(row, '_children')) > 0, (
        f"Expected subsystem rows, got {len(_sm.get(row, '_children'))} children. "
        "Did CT_SHIP_SUBSYSTEM dispatch get added to StartGetSubsystemMatch?"
    )


# ── SetTarget fallback via target menu ──────────────────────────────────────

def test_set_target_by_name_resolves_via_target_menu_when_no_containing_set():
    """ShipClass.SetTarget(name) must resolve against the active target menu
    when the caller has no containing set.

    Gap fixed in engine/appc/ships.py: CycleTarget (sdk/TacticalInterfaceHandlers.py:709,733)
    passes GetShip().GetName() to SetTarget; if the player ship is not in a
    SetClass the original code returned None. The fix adds a fallback scan of
    STTargetMenu_GetTargetMenu() rows."""
    target_menu = App.STTargetMenu_CreateW("Targets")
    ship_a = ShipClass(); ship_a.SetName("Alpha")
    ship_b = ShipClass(); ship_b.SetName("Bravo")
    target_menu.set_contacts(_listed(ship_a, ship_b))

    player = ShipClass(); player.SetName("Player")
    # Deliberately NOT added to any set.
    assert player.GetContainingSet() is None

    player.SetTarget("Alpha")
    assert player.GetTarget() is ship_a

    player.SetTarget("Bravo")
    assert player.GetTarget() is ship_b

    player.SetTarget("NoSuchShip")
    assert player.GetTarget() is None


def test_set_target_by_name_prefers_containing_set_over_target_menu():
    """When the player IS in a set, resolution uses the set (original path);
    the target-menu fallback must NOT run even when a same-named ship is
    in the menu but a different object is in the set."""
    from engine.appc.sets import SetClass

    target_menu = App.STTargetMenu_CreateW("Targets")
    menu_ship = ShipClass(); menu_ship.SetName("Target")
    target_menu.set_contacts(_listed(menu_ship))

    # A different object with the same name lives in a set.
    pSet = SetClass(); pSet.SetName("battle")
    set_ship = ShipClass()
    pSet.AddObjectToSet(set_ship, "Target")  # SetName + _containing_set set here

    player = ShipClass(); player.SetName("Player")
    pSet.AddObjectToSet(player, "Player")

    player.SetTarget("Target")
    assert player.GetTarget() is set_ship
    assert player.GetTarget() is not menu_ship
