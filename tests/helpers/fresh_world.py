"""A fresh headless world for tests that drive real SDK missions/menus: the
UI/menu singletons the SDK menu handlers touch reset, stale sets and event
handlers cleared, and a Game/Episode/Mission context current."""
import gc
import sys

import App
from engine.core.game import Game, Episode, Mission, _set_current_game


def _fresh_world():
    # Reset the UI/menu singletons the SDK menu handlers touch, delete the
    # stale sets + clear event handlers, then build a Game/Episode/Mission
    # context. (The bridge/officer integration tests that once kept their
    # own copies of this import it now.)
    from engine.appc.windows import TacticalControlWindow
    from engine.appc.target_menu import _reset_target_menu_singleton
    from engine.appc.tg_ui import st_widgets
    from engine.sdk_ui.widgets.ship_display import (
        _reset_for_bridge_teardown as _reset_ship_display,
    )

    TacticalControlWindow._instance = None
    _reset_target_menu_singleton()
    st_widgets._reset_module_state()
    _reset_ship_display()
    # The previous world's sets are DELETED, as a mission swap deletes them
    # (SetManager.DeleteAllSets releases every object's id, AI tree and
    # native row: forget_deleted_with_sets), then the mission-scoped module
    # state a swap forgets is forgotten (host_loop.reset_mission_state, the
    # list the swap and the per-test reset share). Dropping the sets only
    # (`_sets.clear()`) kept a test's first load alive in the id registry
    # through its second, and the load's own reset_sdk_globals then deleted
    # an empty set manager (Stage 4d Task 9; found in Task 8's exit check).
    App.g_kSetManager.DeleteAllSets()
    from engine import host_loop
    host_loop.reset_mission_state(None)
    # What that released is collected NOW, before the next load builds ships
    # with the same names: an SDK condition's __del__ looks its ship up BY
    # NAME (SDK-forced: ConditionSingleShieldBelow.RemoveShieldWatcher), so
    # freed by a later cyclic collection it would act on the new world's
    # ship (the per-test reset collects for the same reason; platform:
    # CPython's GC).
    gc.collect()
    # Handlers re-register on each Load; clear stale ones from prior tests.
    App.g_kEventManager.RemoveAllBroadcastHandlers()
    # Game/Episode/Mission scaffolding.
    game = Game()
    episode = Episode()
    mission = Mission()
    episode.SetCurrentMission(mission)
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    # Drop any stale stub modules so the handlers' import chains see the
    # real SDK modules.
    for name in list(sys.modules):
        mod = sys.modules[name]
        if name.startswith("Bridge.") and "StubModule" in type(mod).__name__:
            sys.modules.pop(name)
    return game
