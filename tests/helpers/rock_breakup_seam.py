"""The rock death's TEST-ONLY observers (native/src/host/rocks_native.h THE
ROCK-DEATH OBSERVERS), held for the life of a ``MonkeyPatch`` (T20 slice
20-R0; the A2 pattern, tests/helpers/part_check.py).

The rock death's break-up and the break-up's ghosting ask their observer
first (rocks_native.h ``break_up`` / ``ghost``):

- ``intercept(mp, fn)``: ``fn(rock, pSet, name, killer)`` in place of the
  break-up, which does not run (the Python ``_break_up`` it also replaced
  until 20-R3a is gone: the break-up is C).
- ``ghost(mp, fn)``: ``fn(objs)`` in place of the ghosting; it also
  replaces ``engine.rocks.death._ghost`` (a direct caller of the name).
- ``plan(mp, fn)``: ``fn(name, radius, generation=g)`` in place of the
  break-up's plan, its result the plan; it also replaces
  ``engine.rocks.breakup.plan`` (a Python caller of the name).
- ``install_breakup(mp, observer)`` / ``install_ghost(mp, observer)`` /
  ``install_plan(mp, observer)``: the raw ``observer(rock, pSet, name,
  killer, body)`` / ``observer(objs, body)`` / ``observer(name, radius,
  generation, body)``; ``body`` runs the callee.

Each observer is an attribute of a slot object that ``mp.setattr`` sets, so
``mp.undo()`` puts the previous one back. tests/helpers/in_flight.py
clear_test_seams (HELPER_SEAMS) calls :func:`clear`.
"""
from tests.helpers.part_check import _Slot

_BREAKUP = _Slot("rock_death_set_breakup_observer")
_GHOST = _Slot("rock_death_set_ghost_observer")
_PLAN = _Slot("rock_death_set_plan_observer")


def install_breakup(mp, observer):
    """``observer(rock, pSet, name, killer, body)`` at every rock death's
    break-up until ``mp`` is undone."""
    mp.setattr(_BREAKUP, "fn", observer)


def install_ghost(mp, observer):
    """``observer(objs, body)`` at every break-up's ghosting until ``mp`` is
    undone."""
    mp.setattr(_GHOST, "fn", observer)


def install_plan(mp, observer):
    """``observer(name, radius, generation, body)`` at every break-up's
    plan until ``mp`` is undone."""
    mp.setattr(_PLAN, "fn", observer)


def intercept(mp, fn):
    """``fn(rock, pSet, name, killer)`` in place of the break-up."""
    install_breakup(mp, lambda rock, pSet, name, killer, body:
                    fn(rock, pSet, name, killer))


def plan(mp, fn):
    """``fn(name, radius, generation=g)`` in place of the break-up's
    plan."""
    from engine.rocks import breakup
    install_plan(mp, lambda name, radius, generation, body:
                 fn(name, radius, generation=generation))
    mp.setattr(breakup, "plan", fn)


def ghost(mp, fn):
    """``fn(objs)`` in place of the break-up's ghosting."""
    from engine.rocks import death
    install_ghost(mp, lambda objs, body: fn(objs))
    mp.setattr(death, "_ghost", fn)


def clear():
    """No observers, in C and in the slots (tests/helpers/in_flight.py
    clear_test_seams)."""
    _BREAKUP.fn = None
    _GHOST.fn = None
    _PLAN.fn = None
