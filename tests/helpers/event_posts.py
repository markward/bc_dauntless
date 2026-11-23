"""Observing ``TGEventManager.AddEvent`` posts from tests (Ruling OVR-5).

Under Ruling OVR-1 native code posts through the C AddEvent directly, and an
instance patch of ``App.g_kEventManager.AddEvent`` then sees Python posts
only (slice 2b moves the recorders here first, so the native post sites can
go direct with every vector byte-identical). A recorder or spy that must see EVERY post (native and Python, in post
order, before dispatch) installs itself here instead: the TEST-ONLY C post
observer (``_dauntless_host.event_set_post_observer``) hands each post to
the spies registered for that manager.

A spy has the shape the instance patches had, ``fn(evt, _orig)``: it runs
before the post (and after, if it does work after ``_orig`` returns) and
calls ``_orig(evt)`` to go on. Spies stack like the patches they replace:
the newest is outermost. Each spy sees only posts to the manager that was
``App.g_kEventManager`` when it was installed (what its instance patch
saw).

:func:`observe` registers a spy for a ``MonkeyPatch``'s lifetime (its undo
removes it); :func:`observing` is the same as a context manager;
:func:`intercept` registers a one-argument stand-in that SUPPRESSES the post
(what ``AddEvent = events.append`` did; Ruling OVR-6).
"""
import contextlib
import sys

#: ((manager, fn), ...), oldest first. Replaced, never mutated, so a
#: MonkeyPatch undo restores it.
_SPIES = ()


def _dispatch(em, evt, body):
    chain = [fn for mgr, fn in _SPIES if mgr is em]
    if not chain:
        return body(em, evt)

    def call(i, e):
        if i < 0:
            return body(em, e)
        return chain[i](e, lambda e2: call(i - 1, e2))
    return call(len(chain) - 1, evt)


def _install(spies):
    import _dauntless_host
    sys.modules[__name__]._SPIES = spies
    _dauntless_host.event_set_post_observer(_dispatch if spies else None)


def observe(mp, fn, manager=None):
    """Register `fn(evt, _orig)` for every post to `manager` (default: the
    current ``App.g_kEventManager``) until `mp` is undone."""
    import App
    import _dauntless_host
    em = App.g_kEventManager if manager is None else manager
    mp.setattr(sys.modules[__name__], "_SPIES", _SPIES + ((em, fn),))
    # The C hook is (re)installed on every registration; with no spy left
    # _dispatch only calls the body. The conftest reset clears it.
    _dauntless_host.event_set_post_observer(_dispatch)


def intercept(mp, fn, manager=None):
    """The instance patch ``AddEvent = fn`` as a spy, until `mp` is undone:
    `fn(evt)` runs IN PLACE of every post to `manager` (native or Python),
    the event is not dispatched, and fn's result is the post's."""
    observe(mp, lambda evt, _orig: fn(evt), manager)


@contextlib.contextmanager
def observing(fn, manager=None):
    """:func:`observe` without a MonkeyPatch: `fn` is registered for the
    block."""
    import App
    em = App.g_kEventManager if manager is None else manager
    before = _SPIES
    _install(before + ((em, fn),))
    try:
        yield
    finally:
        _install(before)
