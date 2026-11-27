"""Which event types came from App's dynamic counter (App.py
Game_GetNextEventType), for the recorders that name them by first sight
("dyn#N": tests/helpers/golden_fight.py, tests/helpers/subsystems_scene.py),
so a scene's rows do not depend on what ran before it in the process.

The counter counts up for the whole process (it is never reset: not by a
mission swap, not by the per-test conftest reset), so a long one-process run
takes it past 0x10000. ``DYNAMIC`` holds:

- every int in [1200, 0x10000), exactly the range the recorders always used
  (it also holds a few FIXED ints, BC's ET_KEYBOARD_EVENT 0x1000 and the
  engine's 0x1400 and 0x5E01-0x5E03, labelled dyn#N too; harmless, as labels
  go by first sight);
- above that, a number the allocator has issued: below the counter and not
  one of the fixed values it skips (App._fixed_event_types: BC's own ET_*
  constants from 0x20003 up stay raw).
"""
import App

FLOOR = 1200
_OLD_TOP = 0x10000


class _Dynamic:
    def __contains__(self, et):
        if not isinstance(et, int) or isinstance(et, bool):
            return False
        if FLOOR <= et < _OLD_TOP:
            return True
        return (_OLD_TOP <= et < App._next_event_type_id
                and et not in App._fixed_event_types())


DYNAMIC = _Dynamic()
