"""See each root walk the AI roster makes, without patching the walk.

Native App layer Stage 5a Task 6a (plan ruling P8; our design). The walk's
forwarders (``ai_driver.tick_ai``, the ``_tick_*`` handlers, ...) are no
longer looked up by the native walk, so a test can no longer patch one to
watch the roster's walks. What it can watch is the roster's own call: the
native roster (``aitree_tick_all``) calls ``ship.GetAI()`` exactly once
before it walks that ship's tree, and since that call is made from C, the
nearest Python frame of it is ``ai_driver.tick_all_ai``'s (the forwarder
into the roster). A script's own ``GetAI`` call has a script frame there,
and is not a walk.

Three more roster calls are told apart:

* the frozen oracle's roster (``_tick_all_ai_python``,
  tests/helpers/ai_walker_oracle.py, installed by ``oracle.install``) makes
  the same call from its own frame: also a walk, so a test can run either
  roster;
* a call answering None is no walk: the oracle's roster asks every ship,
  an AI-less one included (the native roster skips that ship from its row
  with no call);
* a tree that ends ``US_DONE`` with ``_done_event_fired`` still false gets a
  second ``GetAI`` from either roster right after its walk, the
  still-installed check, made after the roster set ``_done_event_fired`` on
  the WALKED AI. That call (the same ship, the same roster pass, the walked
  AI's flag flipped from false to true since its walk call, whatever GetAI
  answers now: the walked AI, or a successor a script installed) is not a
  walk. The walked AI is held weakly.
"""
from __future__ import annotations

import sys
import weakref

from engine.appc import ai_driver
from tests.helpers import ai_walker_oracle as _oracle

#: The engine roster's forwarder, as defined at import (a patch of
#: ``ai_driver.tick_all_ai`` that calls the original still runs this code).
_ROSTER_CODE = ai_driver.__dict__["tick_all_ai"].__code__
#: The frozen oracle's roster body (its clones share this code object).
_ORACLE_ROSTER_CODE = _oracle._tick_all_ai_python.__code__

#: token -> on_walk, for the length of a test (MonkeyPatch.setitem), so a
#: wrapper left on a ship that outlives the test reports to nobody.
_ACTIVE: dict = {}
#: The last walk reported: (roster pass, id(ship), a weak reference to the
#: AI that walk got, that AI's `_done_event_fired` then), or None.
_LAST = [None]


def _roster_pass(code):
    """An identity for the roster pass running now: the count of native
    rosters started, or of oracle rosters run."""
    if code is _ROSTER_CODE:
        import _dauntless_host
        return ("native", _dauntless_host.aitree_roster_count())
    return ("oracle", _oracle.ENTRIES["roster"])


def _fired(ai):
    return bool(getattr(ai, "_done_event_fired", False))


def _weak(ai):
    """A weak reference to `ai`, or a dead one for a type without weakref
    support (whose post-walk check is then reported as a walk)."""
    try:
        return weakref.ref(ai)
    except TypeError:
        return lambda: None


def _wrapper_for(ship, prev):
    """`prev`: the ship's own instance ``GetAI`` it shadows, or None."""
    ship_ref = weakref.ref(ship)
    tokens = []

    def GetAI():
        s = ship_ref()
        ai = prev() if prev is not None else type(s).GetAI(s)
        code = sys._getframe(1).f_code
        if code is not _ROSTER_CODE and code is not _ORACLE_ROSTER_CODE:
            return ai
        if ai is None:
            return ai               # no AI: neither roster walks anything
        key = (_roster_pass(code), id(s))
        last = _LAST[0]
        if last is not None and last[0] == key and not last[2]:
            walked = last[1]()
            if walked is not None and _fired(walked):
                # The post-walk check: the roster set the WALKED AI's
                # `_done_event_fired` since its walk call, then asked again
                # (whatever GetAI answers now, a successor included).
                _LAST[0] = (key, last[1], True)
                return ai
        _LAST[0] = (key, _weak(ai), _fired(ai))
        for token in list(tokens):
            on_walk = _ACTIVE.get(token)
            if on_walk is not None:
                on_walk(s)
        return ai

    GetAI._ai_walk_spy_tokens = tokens
    return GetAI


def watch_roster_walks(monkeypatch, ships, on_walk) -> None:
    """Call ``on_walk(ship)`` each time a roster is about to walk one of
    `ships`' AI trees, for the length of `monkeypatch`'s test.

    Wraps ``GetAI`` at instance level on each ship (once per ship; a second
    watch adds its callback to the same wrapper, and the same `on_walk`
    twice, or an equal bound method, is one). The wrapper holds only a
    ``weakref.ref`` to its ship, and is set in the ship's ``__dict__``
    directly, not through the MonkeyPatch, so it never keeps a ship alive;
    the callbacks are registered through the MonkeyPatch, so after the test
    a surviving wrapper reports to nobody. A ``GetAI`` the ship already has
    in its ``__dict__`` (not this spy's) is what the wrapper calls (the
    class's otherwise)."""
    for ship in ships:
        own = ship.__dict__
        wrapper = own.get("GetAI")
        if not hasattr(wrapper, "_ai_walk_spy_tokens"):
            wrapper = _wrapper_for(ship, wrapper)
            own["GetAI"] = wrapper
        tokens = wrapper._ai_walk_spy_tokens
        if any(_ACTIVE.get(t) == on_walk for t in tokens):
            continue
        token = object()
        monkeypatch.setitem(_ACTIVE, token, on_walk)
        tokens.append(token)
