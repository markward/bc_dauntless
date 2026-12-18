"""The split's chunk-spawn TEST-ONLY observer (native/src/host/
breakup_native.h THE PART-CHECK OBSERVERS), held for the life of a
``MonkeyPatch`` (T20 slice 20-R0; the A2 pattern, tests/helpers/
part_check.py).

The breakup's C ``spawn_components`` asks the observer first at each chunk
it spawns:

- ``intercept(mp, fn)``: ``fn(*args)`` in place of the spawn, which does not
  run, with the split's seven positional arguments ``(iid, ship, cells,
  centroid, radius_gu, parent_mass, total)``; its result is the chunk the
  split returns. It ALSO replaces ``engine.appc.debris_chunk.spawn`` with
  ``fn``, so a Python caller (part_detach_render) meets it too.
- ``install(mp, observer)``: the raw ``observer(args, body)``; ``body(*args)``
  runs the spawn.

The observer is an attribute of a slot object that ``mp.setattr`` sets, so
``mp.undo()`` puts the previous one back. tests/helpers/in_flight.py
clear_test_seams (HELPER_SEAMS) calls :func:`clear`.
"""
from tests.helpers.part_check import _Slot

_SPAWN = _Slot("breakup_set_chunk_spawn_observer")


def install(mp, observer):
    """``observer(args, body)`` at every split's chunk spawn until ``mp`` is
    undone."""
    mp.setattr(_SPAWN, "fn", observer)


def intercept(mp, fn):
    """``fn(*args)`` in place of the chunk spawn, at the split and for a
    Python caller of ``debris_chunk.spawn``."""
    from engine.appc import debris_chunk
    install(mp, lambda args, body: fn(*args))
    mp.setattr(debris_chunk, "spawn", fn)


def clear():
    """No observer, in C and in the slot (tests/helpers/in_flight.py
    clear_test_seams)."""
    _SPAWN.fn = None
