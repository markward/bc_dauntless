"""The event-type counter never resets at mission start.

SDK modules stay in sys.modules across a swap (we never unload them), so a
number one took at import must never be handed out again. BC's own
UtopiaModule counter is process-global and never reset (our design: all four
BC allocators share one counter here).
"""
import pytest

import App
from engine.host_loop import reset_sdk_globals

# Dauntless's own fixed event ints that sit inside the allocator's range:
# ET_KEYBOARD_EVENT (engine/appc/events.py), the Tactical weapon command
# fallback (engine/appc/weapon_tactical_commands.py) and the action
# sequence plumbing (engine/appc/actions.py).
FIXED = [0x1000, 0x1400, 0x5E01, 0x5E02, 0x5E03]


def test_reset_sdk_globals_leaves_counter_alone():
    App._next_event_type_id = 4321
    reset_sdk_globals()
    assert App._next_event_type_id == 4321


def test_number_taken_before_reset_is_not_reissued():
    taken = App.UtopiaModule_GetNextEventType()
    reset_sdk_globals()
    later = [App.Game_GetNextEventType() for _ in range(5)]
    assert taken not in later
    assert min(later) > taken


@pytest.mark.parametrize("fixed", FIXED)
def test_allocator_skips_fixed_ints(fixed):
    App._next_event_type_id = fixed - 2
    got = [App.Game_GetNextEventType() for _ in range(5)]
    assert fixed not in got
    assert got == sorted(set(got))
