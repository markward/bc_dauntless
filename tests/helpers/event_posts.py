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
(what ``AddEvent = events.append`` did; Ruling OVR-6);
:func:`recording_manager` is a fresh real manager intercepted so (CPA-80: a
test's stand-in manager is refused by native posts).
"""
import contextlib
import sys

#: ((manager, fn), ...), oldest first. Replaced, never mutated. Each
#: registration removes ITS OWN entry (by identity) when it ends, so
#: registrations that do not end in the order they began (an ``observe``
#: made inside an ``observing`` block and outliving it) neither drop one
#: another nor bring an ended one back.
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


class _Registration:
    """One spy's registration as an attribute (a MonkeyPatch undoes
    attributes): on, its entry is the newest of ``_SPIES``; off, that entry
    alone is gone."""

    def __init__(self, em, fn):
        self._entry = (em, fn)
        self._on = False

    @property
    def on(self):
        return self._on

    @on.setter
    def on(self, value):
        if value and not self._on:
            _install(_SPIES + (self._entry,))
        elif not value and self._on:
            # By identity: the same (manager, fn) registered twice is two
            # entries. Already gone (the per-test reset): nothing to do.
            _install(tuple(e for e in _SPIES if e is not self._entry))
        self._on = bool(value)


def observe(mp, fn, manager=None):
    """Register `fn(evt, _orig)` for every post to `manager` (default: the
    current ``App.g_kEventManager``) until `mp` is undone."""
    import App
    em = App.g_kEventManager if manager is None else manager
    # The C hook is (re)installed on every registration and cleared with
    # the last spy. The conftest reset clears both.
    mp.setattr(_Registration(em, fn), "on", True)


def intercept(mp, fn, manager=None):
    """The instance patch ``AddEvent = fn`` as a spy, until `mp` is undone:
    `fn(evt)` runs IN PLACE of every post to `manager` (native or Python),
    the event is not dispatched, and fn's result is the post's."""
    observe(mp, lambda evt, _orig: fn(evt), manager)


def recording_manager(mp, fn):
    """A fresh real ``TGEventManager`` whose every post (native or Python)
    runs `fn(evt)` IN PLACE of delivery (:func:`intercept`) until `mp` is
    undone: what a test's stand-in manager with ``AddEvent = fn`` was before
    CPA-80 (T20 slice 20-Z2), when native code still asked a manager no App
    class declares AddEvent on by attribute. Native code now posts to an
    App event manager only."""
    from engine.appc.events import TGEventManager
    em = TGEventManager()
    intercept(mp, fn, em)
    return em


@contextlib.contextmanager
def observing(fn, manager=None):
    """:func:`observe` without a MonkeyPatch: `fn` is registered for the
    block."""
    import App
    em = App.g_kEventManager if manager is None else manager
    registration = _Registration(em, fn)
    registration.on = True
    try:
        yield
    finally:
        registration.on = False
