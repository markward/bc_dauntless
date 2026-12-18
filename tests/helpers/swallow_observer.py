"""log_swallowed's TEST-ONLY observer (native/src/host/dev_log.h THE
OBSERVER), held for the life of a ``MonkeyPatch``.

The swallow log is C (Ruling OVR-1 slice 4c) and native code calls it
directly (slice 4f), so a module patch of ``engine.dev_mode.log_swallowed``
sees Python callers only (option A). A test or recorder that watches every
swallow -- Python's and native code's -- sets the observer instead:

- ``intercept(mp, fn)``: ``fn(context, exc)`` in place of the log, which does
  not run (what replacing the module attribute did).
- ``observe(mp, fn)``: ``fn(context, exc)``, then the log runs (what a patch
  that called through did).
- ``install(mp, observer)``: the raw ``observer(context, exc, body)``.

The observer is an attribute of a slot object that ``mp.setattr`` sets, so
``mp.undo()`` (a test's ``monkeypatch`` teardown, a recorder's ``m.undo()``)
puts the previous one back, nesting included. tests/helpers/in_flight.py
clear_test_seams (HELPER_SEAMS; first in IN_FLIGHT_RESETS, so per test and
between a test's arms) calls :func:`clear`.
"""
import _dauntless_host as _h


class _Slot:
    """The C observer as an attribute (a MonkeyPatch undoes attributes)."""

    def __init__(self):
        self._fn = None

    @property
    def fn(self):
        return self._fn

    @fn.setter
    def fn(self, observer):
        _h.dev_set_swallow_observer(observer)
        self._fn = observer


_SLOT = _Slot()


def install(mp, observer):
    """``observer(context, exc, body)`` for every log_swallowed call until
    ``mp`` is undone."""
    mp.setattr(_SLOT, "fn", observer)


def intercept(mp, fn):
    """``fn(context, exc)`` in place of the log (the body is not called)."""
    def observer(context, exc, body):
        fn(context, exc)
    install(mp, observer)


def observe(mp, fn):
    """``fn(context, exc)``, then the log itself."""
    def observer(context, exc, body):
        fn(context, exc)
        return body(context, exc)
    install(mp, observer)


def clear():
    """No observer (tests/helpers/in_flight.py clear_test_seams)."""
    _SLOT.fn = None
