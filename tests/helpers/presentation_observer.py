"""The native presentation observer, shared (native App layer Stage 9+10
Task E1; native/src/host/presentation_observer.h).

``_dauntless_host.presentation_set_observer(fn)`` holds ONE callable,
called ``fn(kind, *args)`` for each presentation a native body makes (the
K2 drain's and HIT_PRESENT's kinds: presentation_observer.h). Several spies want
it at once (the golden presentation spy, the K2 shield capture, the K2 rest
vectors' observation), so they add themselves here: :func:`add` installs
one dispatcher as the native observer and appends ``fn`` to the list it
calls, for the life of the pytest monkeypatch ``mp`` (its undo restores
the list; the dispatcher left installed then calls nothing). The conftest
reset clears the native slot between tests (tests/helpers/in_flight.py).
"""
from __future__ import annotations

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

_fns: tuple = ()


def _dispatch(kind, *args):
    for fn in _fns:
        fn(kind, *args)


def add(mp, fn) -> None:
    """Call ``fn(kind, *args)`` for every native presentation, after the
    callables already added, until ``mp`` is undone."""
    import sys
    mod = sys.modules[__name__]
    mp.setattr(mod, "_fns", _fns + (fn,))
    _h.presentation_set_observer(_dispatch)
