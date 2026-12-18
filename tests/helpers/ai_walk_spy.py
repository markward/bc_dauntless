"""See each root walk the AI roster makes, without patching the walk.

Native App layer Stage 5a Task 6a, reworked in Stage 5c Task 8 (plan P6;
our design). The walk's forwarders (``ai_driver.tick_ai``, the ``_tick_*``
handlers, ...) are not looked up by the native walk, so a test cannot patch
one to watch the roster's walks.

The native roster (``aitree_tick_all``) reads each ship's ``ai_root`` row
and calls no ``GetAI`` before a walk (Stage 5c spec R11). Its walks are
heard through the TEST-ONLY walk observer (``aitree_set_walk_observer``),
which the walk calls at each node dispatch: a ROOT walk the roster made is
a dispatch at depth 1 (``aitree_focus_depth()``) whose nearest Python frame
is ``ai_driver.tick_all_ai`` (the forwarder into the roster; a root walk a
script starts has the script's frame there), of a node that is a watched
ship's installed AI (its ``_ai``). The native roster's own ``GetAI`` calls
(the still-installed check after a tree ends ``US_DONE``, and the ask for
an AI with no AiNode row) are not walks. Each watched ship carries a
pass-through instance ``GetAI`` holding its watchers' tokens. (Until Stage
7c Task 4 the wrapper also heard the frozen walker oracle's roster, which
called ``GetAI`` before each walk; the oracle is retired.)

The observer is one process-wide hook: a test using this spy must not run
a walk vector check (which sets its own) at the same time. The conftest
per-test reset clears it.
"""
from __future__ import annotations

import sys
import weakref

from engine.appc import ai_driver
from tests.helpers import ship_members

#: The engine roster's forwarder, as defined at import (a patch of
#: ``ai_driver.tick_all_ai`` that calls the original still runs this code).
_ROSTER_CODE = ai_driver.__dict__["tick_all_ai"].__code__

#: token -> on_walk, for the length of a test (MonkeyPatch.setitem), so a
#: wrapper left on a ship that outlives the test reports to nobody.
_ACTIVE: dict = {}
#: The watched ships, weakly (the observer finds a walked root's ship here).
_WATCHED: list = []


def _observe(node):
    """The native roster's walk observer: report a root walk the roster
    made of a watched ship's installed AI (the module docstring)."""
    import _dauntless_host
    if _dauntless_host.aitree_focus_depth() != 1:
        return                      # a child dispatch, or a nested walk
    if sys._getframe(1).f_code is not _ROSTER_CODE:
        return                      # a root walk a script (or test) started
    for ref in list(_WATCHED):
        s = ref()
        if s is None:
            _WATCHED.remove(ref)
            continue
        if ship_members.get(s, "_ai", None) is not node:     # owned (Stage 7c)
            continue
        wrapper = s.__dict__.get("GetAI")
        for token in list(getattr(wrapper, "_ai_walk_spy_tokens", ())):
            on_walk = _ACTIVE.get(token)
            if on_walk is not None:
                on_walk(s)


def _wrapper_for(ship, prev):
    """A pass-through ``GetAI`` carrying the ship's watcher tokens (the
    observer finds them on it). `prev`: the ship's own instance ``GetAI`` it
    shadows, or None (the class's is called)."""
    ship_ref = weakref.ref(ship)
    tokens = []

    def GetAI():
        s = ship_ref()
        return prev() if prev is not None else type(s).GetAI(s)

    GetAI._ai_walk_spy_tokens = tokens
    return GetAI


def watch_roster_walks(monkeypatch, ships, on_walk) -> None:
    """Call ``on_walk(ship)`` each time the roster walks one of `ships`' AI
    trees (as the walk dispatches the root), for the length of
    `monkeypatch`'s test.

    Wraps ``GetAI`` at instance level on each ship (once per ship; a second
    watch adds its callback to the same wrapper, and the same `on_walk`
    twice, or an equal bound method, is one). The wrapper holds only a
    ``weakref.ref`` to its ship, and is set in the ship's ``__dict__``
    directly, not through the MonkeyPatch, so it never keeps a ship alive;
    the callbacks are registered through the MonkeyPatch, so after the test
    a surviving wrapper reports to nobody. A ``GetAI`` the ship already has
    in its ``__dict__`` (not this spy's) is what the wrapper calls (the
    class's otherwise). The native roster's walks are heard through the
    walk observer, installed here (the conftest reset clears it)."""
    import _dauntless_host
    _dauntless_host.aitree_set_walk_observer(_observe)
    for ship in ships:
        own = ship.__dict__
        wrapper = own.get("GetAI")
        if not hasattr(wrapper, "_ai_walk_spy_tokens"):
            wrapper = _wrapper_for(ship, wrapper)
            own["GetAI"] = wrapper
            _WATCHED.append(weakref.ref(ship))
        tokens = wrapper._ai_walk_spy_tokens
        if any(_ACTIVE.get(t) == on_walk for t in tokens):
            continue
        token = object()
        monkeypatch.setitem(_ACTIVE, token, on_walk)
        tokens.append(token)
