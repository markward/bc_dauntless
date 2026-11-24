"""The travel's parts-time observer (TEST-ONLY; native/src/host/
travel_native.cc THE PARTS-TIME OBSERVER), held for the life of a
``MonkeyPatch``.

``articulation.time_to_reach`` is C (articulation_native.h time_to_reach),
and its C callers in the travel -- a flight's or dash's parts hold and
``warp._parts_warp_time`` (``_h.warp_parts_warp_time``) -- ask the observer
first. A test that sets how long a ship's parts need sets it here:

- ``knob(mp, fn)``: ``fn(ship, state) -> seconds`` in place of time_to_reach
  at the C callers (the body does not run), the callers' own rules (one sim
  tick, the boost, fail-open 0.0) applied to its answer. It ALSO replaces
  the module attribute with ``fn``, so a Python caller meets it too: the
  coverage the module patch alone gave while the C callers looked the name
  up (Ruling CPA-8 OD3).
- ``install(mp, observer)``: the raw ``observer(ship, state, body)``;
  ``body`` is the C time_to_reach as a callable (the
  ``art_time_to_reach`` binding's own row, never fetched off the module by
  name: a patch of ``_dauntless_host.art_time_to_reach`` is not it).

The observer is an attribute of a slot object that ``mp.setattr`` sets, so
``mp.undo()`` puts the previous one back. tests/helpers/in_flight.py
clear_test_seams (HELPER_SEAMS; first in IN_FLIGHT_RESETS, so per test and
between a test's arms) calls :func:`clear`: the C seam and the
slot together (a slot left naming a cleared observer would be a later
``mp.setattr``'s "old" value, re-armed by its undo).
"""
import _dauntless_host as _h


class _Slot:
    """The C observer as an attribute (a MonkeyPatch undoes attributes)."""

    def __init__(self, setter_name):
        self._setter_name = setter_name
        self._fn = None

    @property
    def fn(self):
        return self._fn

    @fn.setter
    def fn(self, observer):
        getattr(_h, self._setter_name)(observer)
        self._fn = observer


_PARTS_TIME = _Slot("travel_set_parts_time_observer")


def install(mp, observer):
    """``observer(ship, state, body)`` for every C caller's time_to_reach
    until ``mp`` is undone."""
    mp.setattr(_PARTS_TIME, "fn", observer)


def knob(mp, fn):
    """``fn(ship, state)`` in place of time_to_reach, at the C callers and
    for a Python caller of ``articulation.time_to_reach``."""
    from engine.appc import articulation
    install(mp, lambda ship, state, body: fn(ship, state))
    mp.setattr(articulation, "time_to_reach", fn)


def clear():
    """No observer, in C and in the slot (tests/helpers/in_flight.py
    clear_test_seams)."""
    _PARTS_TIME.fn = None
