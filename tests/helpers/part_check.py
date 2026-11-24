"""The part check's TEST-ONLY observers (native/src/host/breakup_native.h
THE PART-CHECK OBSERVERS), held for the life of a ``MonkeyPatch``.

``hull_breakup.after_wear`` and ``part_severance.record_hit`` are C
(breakup_native.h), and their C callers -- the damage queues
(damage_queues.cc: the warp-core wound, a visible-damage hole, an internal
blast) and HIT_PRESENT (hit_present.cc: the hull wear, the severance) --
ask each callee's observer first. A test or recorder that stands in for the
part check at those C calls sets the observer:

- ``after_wear(mp, fn)`` / ``record_hit(mp, fn)``: ``fn(*args)`` in place of
  the body, which does not run (what replacing the module attribute did),
  with the C caller's positional arguments (``(ship, iid)`` or ``(ship,
  iid, ship_instances)``; record_hit's four). Each ALSO replaces the module
  attribute with ``fn``, so a Python caller meets it too: the coverage the
  module patch alone gave while the C callers looked the name up.
- ``install_after_wear(mp, observer)`` / ``install_record_hit(mp,
  observer)``: the raw ``observer(args, body)``; ``body`` is the binding
  (``_dauntless_host.breakup_after_wear`` / ``severance_record_hit``).

Each observer is an attribute of a slot object that ``mp.setattr`` sets, so
``mp.undo()`` (a test's ``monkeypatch`` teardown, a recorder's ``m.undo()``)
puts the previous one back, nesting included. tests/conftest.py's per-test
block calls :func:`clear`, and so does tests/helpers/in_flight.py
IN_FLIGHT_RESETS between a test's arms: the C seams and the slots together
(a slot left naming a cleared observer would be a later ``mp.setattr``'s
"old" value, re-armed by its undo).
"""
import _dauntless_host as _h


class _Slot:
    """One C observer as an attribute (a MonkeyPatch undoes attributes)."""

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


_AFTER_WEAR = _Slot("breakup_set_after_wear_observer")
_RECORD_HIT = _Slot("severance_set_record_hit_observer")


def install_after_wear(mp, observer):
    """``observer(args, body)`` for every C caller's after_wear until ``mp``
    is undone."""
    mp.setattr(_AFTER_WEAR, "fn", observer)


def install_record_hit(mp, observer):
    """``observer(args, body)`` for every C caller's record_hit until ``mp``
    is undone."""
    mp.setattr(_RECORD_HIT, "fn", observer)


def after_wear(mp, fn):
    """``fn(*args)`` in place of the part check, at the C callers and for a
    Python caller of ``hull_breakup.after_wear``."""
    from engine.appc import hull_breakup
    install_after_wear(mp, lambda args, body: fn(*args))
    mp.setattr(hull_breakup, "after_wear", fn)


def record_hit(mp, fn):
    """``fn(*args)`` in place of the severance, at the C caller and for a
    Python caller of ``part_severance.record_hit``."""
    from engine.appc import part_severance
    install_record_hit(mp, lambda args, body: fn(*args))
    mp.setattr(part_severance, "record_hit", fn)


def off(mp):
    """No observer until ``mp`` is undone: the C callers run the C bodies
    (a pin inside a fixture that installed one, e.g. the damage-queue
    rig)."""
    mp.setattr(_AFTER_WEAR, "fn", None)
    mp.setattr(_RECORD_HIT, "fn", None)


def clear():
    """No observers, in C and in the slots (tests/conftest.py's per-test
    block; tests/helpers/in_flight.py IN_FLIGHT_RESETS)."""
    _AFTER_WEAR.fn = None
    _RECORD_HIT.fn = None
