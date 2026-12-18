"""The part-slot sweep in a real fight (native App layer Stage 4d Task 8).

The C part sweep (`_dauntless_host.part_resolve_stale`) runs at every K1,
K2, step and beam feed boundary, several times a tick. It visits -- calls
resolve_part_slots for -- only the ships of the tick's list whose part slots
may be stale, found by one native pass over the list (THE PART STATE's
sweep, part_slots.h; the deleted combat_part_stale_ships). Through the
host's own frame entry (tests/helpers/host_frame_fight; combat_stress, 8 AI
ships and the player, a real fight):

- a fight in which no slot goes stale visits no ship;
- a generation bump (an input of the resolution changed) visits every ship
  of the list once, in list order, then none;
- a ship whose leaf is learned late (THE PENDING SET, no bump) visits that
  ship alone;
- a leaf written again over fresh slots visits none, and leaves the pending
  set empty.

The Stage 4 exit check (test_stage4_exit_no_python_ship_pass.py) pins that
no per-ship Python runs in the sweep as the fleet doubles; the unit cases
(a pending ship in no list, a ship made pending mid-sweep, a fresh ship
marked pending, a ship listed twice) are in test_native_part_slots.py.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import types

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine import host_loop
from engine.appc import native_combat as nc
from tests.helpers import driver_hooks  # noqa: E402
from engine.core.loop import GameLoop
from tests.helpers import bc_assets, headless_mission
from tests.helpers import host_frame_fight as hff
from tests.helpers import art_members

pytestmark = pytest.mark.skipif(_h is None, reason="native module not built")

WARM_UP_FRAMES = 30


@pytest.fixture
def fight(monkeypatch):
    """(ctx, visits): combat_stress warmed up, then every resolve_part_slots
    call recorded."""
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "8")
    monkeypatch.delenv("DAUNTLESS_COMBAT_IDLE", raising=False)
    monkeypatch.delenv("DAUNTLESS_COMBAT_WING_SIZE", raising=False)
    headless_mission.clear_in_flight()
    headless_mission.load(hff.MISSION)
    loop = GameLoop(owns_boundary=False)
    player = App.Game_GetCurrentPlayer()
    ctx = hff.headless_context(
        monkeypatch, types.SimpleNamespace(player=player), loop)
    hff.drive(ctx, (1,), WARM_UP_FRAMES)
    visits = []
    real = _h.part_resolve

    def spy(ship):
        visits.append(ship)
        return real(ship)
    # The C sweep calls the C resolution directly (T20 slice 20-I3a): its
    # interpose point "parts.resolve".
    driver_hooks.hook(monkeypatch, "parts.resolve", spy)
    return ctx, visits


def _listed_with_rows():
    """The tick's ship list, each ship with a row once, in list order."""
    out, seen = [], set()
    for s in host_loop._all_ships_for_tick():
        if handle_of(s) is not None and id(s) not in seen:
            seen.add(id(s))
            out.append(s)
    return out


def test_a_fight_with_no_stale_slot_visits_no_ship(fight):
    ctx, visits = fight
    hff.drive(ctx, hff.FRAME_TICKS, 10)
    assert visits == []


def test_a_bump_visits_every_listed_ship_once_then_none(fight):
    ctx, visits = fight
    ships = _listed_with_rows()
    assert len(ships) == 9
    _h.part_bump_gen()
    hff.drive(ctx, (1,), 1)
    assert [id(s) for s in visits] == [id(s) for s in ships]
    visits.clear()
    hff.drive(ctx, hff.FRAME_TICKS, 5)
    assert visits == []


def _late_arrival(pset):
    """A Bird of Prey with no script (its leaf not known), far off, added to
    the fight's set."""
    import importlib
    import sys
    ship = App.ShipClass_Create("Late Arrival")
    mod_name = "ships.Hardpoints.birdofprey"
    mod = sys.modules.get(mod_name) or importlib.import_module(mod_name)
    mod.LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    ship.SetTranslateXYZ(0.0, 0.0, 5000.0)
    pset.AddObjectToSet(ship, "Late Arrival")
    return ship


def test_a_leaf_learned_late_visits_that_ship_alone(fight):
    """No bump: THE PENDING SET's path. The new ship's arrival itself bumps
    the generation (its mount order) and is settled first."""
    ctx, visits = fight
    late = _late_arrival(App.Game_GetCurrentPlayer().GetContainingSet())
    assert _h.test_part_leaf_known(late) is None
    hff.drive(ctx, (1,), 2)
    visits.clear()
    gen = nc.part_gen()
    late.SetScript("ships.BirdOfPrey")      # the leaf is learned here
    assert _h.test_part_leaf_known(late) is not None and nc.part_gen() == gen
    hff.drive(ctx, (1,), 1)
    assert visits == [late]
    assert _h.test_part_state()["resolved"][handle_of(late)] == nc.part_gen()
    visits.clear()
    hff.drive(ctx, hff.FRAME_TICKS, 5)
    assert visits == []


def test_a_leaf_written_again_visits_nothing_and_leaves_no_pending(fight):
    """A leaf written again over fresh slots: pending, but not stale. No
    ship is visited, and the pending set is empty after the next sweep."""
    ctx, visits = fight
    ship = _listed_with_rows()[3]
    leaf = _h.test_part_leaf_known(ship)
    assert leaf is not None
    art_members.set_leaf(ship, leaf)      # PartLeafField: pending
    assert handle_of(ship) in _h.test_part_state()["pending"]
    hff.drive(ctx, (1,), 1)
    assert visits == []
    assert not _h.test_part_state()["pending"]
