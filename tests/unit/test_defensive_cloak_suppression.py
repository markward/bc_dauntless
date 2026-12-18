"""tick_all_ai must skip the SDK AI of a ship the defensive-cloak controller has
marked DEFENSIVE (so the SDK CloakShip/focus lifecycle doesn't fight the engine
controller). Normal ships still tick."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import App
from engine.appc.ships import ShipClass
from engine.appc.subsystems import CloakingSubsystem, HullSubsystem
from engine.appc import defensive_cloak
from engine.appc.ai import PlainAI
from engine.appc.ai_driver import tick_all_ai
from tests.helpers import ai_walk_spy


def _reset():
    defensive_cloak.reset_defensive_cloak_state()
    App.g_kSetManager._sets.clear()


def test_defensive_ship_sdk_ai_is_suppressed(monkeypatch):
    _reset()
    pSet = App.SetClass_Create()
    pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass()
    pSet.AddObjectToSet(ship, "S1")
    ai = PlainAI(ship, "Counting")
    ship.SetAI(ai)

    # The roster's walks of this ship, seen where the roster makes them
    # (tests/helpers/ai_walk_spy.py: each root walk's dispatch).
    seen = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [ship], seen.append)

    # NORMAL: ship's AI is ticked.
    tick_all_ai(game_time=0.0)
    assert seen == [ship]

    # DEFENSIVE (the row's def_hiding): ship's AI is skipped.
    import _dauntless_host as h
    h.combat_defensive_cloak_set(handle_of(ship), 1, 0.0, None)
    seen.clear()
    tick_all_ai(game_time=1.0)
    assert seen == []
    _reset()


def test_the_roster_reads_the_hiding_flag_by_handle():
    """Stage 4d Task 3: the AI roster's skip is the ship row's def_hiding,
    read by its handle (aitree_is_defensive), the same flag is_defensive
    reads; no id() set is mirrored any more."""
    import _dauntless_host as h
    _reset()
    pSet = App.SetClass_Create()
    pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass()
    pSet.AddObjectToSet(ship, "S1")
    slot = handle_of(ship)
    assert not h.aitree_is_defensive(slot)
    assert not hasattr(h, "aitree_set_defensive")
    h.combat_defensive_cloak_set(slot, 1, 0.0, None)
    assert h.aitree_is_defensive(slot) and defensive_cloak.is_defensive(ship)
    defensive_cloak.reset_defensive_cloak_state()
    assert not h.aitree_is_defensive(slot)
    assert not h.aitree_is_defensive(-1)
    _reset()
