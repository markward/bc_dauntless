"""Observing the Tau Ceti shuttle service's named steps from tests (C
runtime phase 2 T19b S7c; Ruling T19b-2 D7-7, Ruling OVR-6's shape).

The shuttle service is C (native/src/host/shuttle_native.h): a C leg enters
a phase through the C body, so a patch of ``shuttle_service._enter`` sees
only the Python callers. A test that must see EVERY call of a step installs
a spy here instead: the TEST-ONLY C step observer
(``_dauntless_host.shuttle_set_step_observer``) hands each call of a named
step (C's and the binding's alike) to the spies registered for that step,
with the tuple of arguments the step's body takes.

Steps: ``"enter"``, args ``(shuttle, phase)``; ``"player_owns_bay"``, args
``()`` (its result is the step's: the tick reads its truth).

A spy has the shape the module patches had, ``fn(args, _orig)``: it runs
before the step (and after, if it does work after ``_orig`` returns) and
calls ``_orig(*args)`` to go on. Spies stack like the patches they replace:
the newest is outermost.

:func:`observe` registers a spy for a ``MonkeyPatch``'s lifetime (its undo
removes it); :func:`intercept` registers a stand-in ``fn(*args)`` that runs
IN PLACE of the step (the body does not run; fn's result is the step's).
The conftest per-test reset clears the hook and :data:`_SPIES`.
"""
import sys

#: The named steps the C observer reports.
STEPS = ("enter", "player_owns_bay")

#: ((step, fn), ...), oldest first. Replaced, never mutated, so a
#: MonkeyPatch undo restores it.
_SPIES = ()


def _dispatch(step, args, body):
    chain = [fn for st, fn in _SPIES if st == step]
    if not chain:
        return body(*args)

    def call(i, a):
        if i < 0:
            return body(*a)
        return chain[i](a, lambda *a2: call(i - 1, a2))
    return call(len(chain) - 1, tuple(args))


def observe(mp, step, fn):
    """Register `fn(args, _orig)` for every call of `step` until `mp` is
    undone."""
    import _dauntless_host
    if step not in STEPS:
        raise ValueError("no shuttle step %r (steps: %s)" % (step, STEPS))
    mp.setattr(sys.modules[__name__], "_SPIES", _SPIES + ((step, fn),))
    # The C hook is (re)installed on every registration; with no spy left
    # _dispatch only calls the body. The conftest reset clears it.
    _dauntless_host.shuttle_set_step_observer(_dispatch)


def intercept(mp, step, fn):
    """`fn(*args)` runs IN PLACE of every call of `step` (its body does not
    run) until `mp` is undone."""
    observe(mp, step, lambda args, _orig: fn(*args))
