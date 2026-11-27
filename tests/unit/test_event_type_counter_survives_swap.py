"""The event-type counter never resets: not at mission start, not between
tests.

SDK modules stay in sys.modules across a swap (we never unload them), so a
number one took at import must never be handed out again. BC's own
UtopiaModule counter is process-global and never reset (our design: all four
BC allocators share one counter here). The per-test conftest reset leaves it
alone too (checkpoint A sweep R1, Ruling CPA-20 (2)): it once put it back to
1200, so a later test's Quick Battle took AI.PlainAI.Warp's
ET_AI_EXITED_WARP for its ET_PRELOAD_DONE and every shuttle warp exit
started a battle. A counter that only counts up for a whole one-process
pytest run climbs into BC's own fixed ET_* values, so the allocator skips
every one of them at or above its floor.

A test here that moves the counter to a chosen number puts it back
(monkeypatch), so no later test is handed a number an import holds.
"""
import pytest

import App
from engine.host_loop import reset_sdk_globals

# Dauntless's own fixed event ints that sit inside the allocator's range:
# ET_KEYBOARD_EVENT (engine/appc/events.py), the Tactical weapon command
# fallback (engine/appc/weapon_tactical_commands.py) and the action
# sequence plumbing (engine/appc/actions.py).
FIXED = [0x1000, 0x1400, 0x5E01, 0x5E02, 0x5E03]


def _app_fixed_event_types():
    """Every int App ET_* constant at or above the allocator's floor."""
    return sorted({v for k, v in vars(App).items()
                   if k.startswith("ET_") and type(v) is int and v >= 1200})


def test_reset_sdk_globals_leaves_counter_alone(monkeypatch):
    monkeypatch.setattr(App, "_next_event_type_id", 4321)
    reset_sdk_globals()
    assert App._next_event_type_id == 4321


def test_number_taken_before_reset_is_not_reissued():
    taken = App.UtopiaModule_GetNextEventType()
    reset_sdk_globals()
    later = [App.Game_GetNextEventType() for _ in range(5)]
    assert taken not in later
    assert min(later) > taken


@pytest.mark.parametrize("fixed", FIXED)
def test_allocator_skips_fixed_ints(fixed, monkeypatch):
    monkeypatch.setattr(App, "_next_event_type_id", fixed - 2)
    got = [App.Game_GetNextEventType() for _ in range(5)]
    assert fixed not in got
    assert got == sorted(set(got))


def test_allocator_skips_bc_music_constants(monkeypatch):
    """BC's first fixed ET_* values inside the allocator's range."""
    monkeypatch.setattr(App, "_next_event_type_id", 131073)
    got = [App.Game_GetNextEventType() for _ in range(5)]
    assert not {131075, 131076, 131077} & set(got)
    assert got == sorted(set(got))


def test_allocator_skips_every_fixed_app_event_type(monkeypatch):
    fixed = _app_fixed_event_types()
    assert len(fixed) > 300          # the measured constant surface
    for v in fixed:
        monkeypatch.setattr(App, "_next_event_type_id", v - 1)
        got = App.Game_GetNextEventType()
        assert got not in fixed, (v, got)
        assert got >= v - 1


def test_the_per_test_reset_never_reissues_a_number_an_imported_module_holds():
    import AI.PlainAI.Warp as W   # import-time allocation, Warp.py:22-23
    held = {W.ET_TOW_INCREMENT, W.ET_AI_EXITED_WARP}
    import tests.conftest as conftest
    conftest._reset_leakable_engine_globals_body()
    later = {App.Game_GetNextEventType() for _ in range(300)}
    assert not held & later


def test_a_mission_harness_run_never_moves_the_counter_back():
    """tools/mission_harness.run_mission once restarted the counter at 200,
    below the floor and under BC's own fixed values (and every number an
    imported module holds), on every run."""
    from tools import mission_harness
    mission_harness.setup_sdk()
    taken = App.Game_GetNextEventType()
    status, _exc = mission_harness.run_mission("no_such_mission_module_r1")
    assert status == "fail"
    assert App.Game_GetNextEventType() > taken


def test_the_recorders_name_every_allocated_type_by_first_sight(monkeypatch):
    """golden_fight and subsystems_scene name a dynamic type "dyn#N" so a
    scene's rows do not depend on what ran before it. A counter that only
    counts up passes 0x10000 in a long process: a type issued there is still
    dynamic; BC's fixed values there are not."""
    from types import SimpleNamespace
    from tests.helpers import golden_fight, subsystems_scene
    monkeypatch.setattr(App, "_next_event_type_id", 0x10000 + 5)
    issued = App.Game_GetNextEventType()
    assert issued in golden_fight._DYNAMIC_EVENT_TYPES
    assert 1200 in golden_fight._DYNAMIC_EVENT_TYPES
    assert 0xFFFF in golden_fight._DYNAMIC_EVENT_TYPES
    assert 1199 not in golden_fight._DYNAMIC_EVENT_TYPES
    assert App.ET_MUSIC_FADE not in golden_fight._DYNAMIC_EVENT_TYPES
    assert App._next_event_type_id not in golden_fight._DYNAMIC_EVENT_TYPES
    world = SimpleNamespace(dynamic={})
    etype = subsystems_scene._World._etype
    assert etype(world, issued) == "dyn#0"
    assert etype(world, 1300) == "dyn#1"
    assert etype(world, App.ET_MUSIC_FADE) == App.ET_MUSIC_FADE
