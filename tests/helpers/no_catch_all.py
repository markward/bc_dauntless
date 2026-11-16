"""Run a test as if the catch-all __getattr__s were already gone (native App
layer Stage 4d, spec docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md
R1, R6).

`strict(monkeypatch)` replaces the catch-alls Task 4 deletes (TGObject's,
CharacterClass's, SetClass's, and App.py's _TGTypedEvent, _UtopiaModule and
_SystemWrapper) for one test: a name the receiver's mapped BC surface has
still answers as today (Task 4 keeps those as explicit stubs), and any other
name FAILS the test with an AssertionError naming the receiver and the name.
An AssertionError, not an AttributeError, on purpose: hasattr() and
getattr(..., default) swallow only AttributeError, so a guard that still
leans on the catch-all cannot hide. A regression test for a guard that must
keep today's outcome (R1) runs under it and asserts that outcome.

Once Task 4 has deleted the catch-alls there is nothing to replace and
`strict` does nothing; the tests then assert the same outcome on the real
classes.

`mapped_surface(cls)` is the receiver's BC surface: its own mapped BC
class(es), else (an engine-only class, a test double) the nearest mapped
base's (our design; the assumption Task 4's masking shares). APP_MAP maps
the three non-TGObject App.py classes as Task 4 maps them (spec §2.4).
"""
from __future__ import annotations

import sys

# Our design (spec §2.4, R3): the BC class each non-TGObject App.py class
# with a catch-all stands for.
APP_MAP = {
    "_TGTypedEvent": ("TGEvent",),
    "_TGIntEvent": ("TGIntEvent",),
    "_TGStringEvent": ("TGStringEvent",),
    "_TGFloatEvent": ("TGFloatEvent",),
    "_UtopiaModule": ("UtopiaModule",),
    "_SystemWrapper": ("TGSystemWrapperClass",),
}

_SURFACE_CACHE: dict = {}


def _app_bcs(k):
    if k.__module__ == "App":
        return APP_MAP.get(k.__qualname__)
    return None


def mapped_surface(cls) -> frozenset:
    """The BC method names `cls` answers after Task 4 (nearest mapped
    class on its MRO)."""
    got = _SURFACE_CACHE.get(cls)
    if got is not None:
        return got
    from engine.appc.app_surface_generated import surface_of
    from engine.core import app_surface
    tgobject = sys.modules["engine.core.ids"].TGObject
    got = frozenset()
    for k in cls.__mro__:
        if k is object:
            break
        bcs = _app_bcs(k)
        if bcs is None:
            if not issubclass(k, tgobject):
                continue
            try:
                bcs = app_surface.bc_classes_of(k)
            except TypeError:
                bcs = ()
        if bcs:
            got = frozenset().union(*(surface_of(b) for b in bcs))
            break
    _SURFACE_CACHE[cls] = got
    return got


def catch_all_owners():
    """(class, does its catch-all answer underscore names today?) for every
    catch-all Task 4 removes."""
    import App
    from engine.appc.characters import CharacterClass
    from engine.appc.sets import SetClass
    from engine.core.ids import TGObject
    return ((TGObject, False), (CharacterClass, False), (SetClass, False),
            (App._TGTypedEvent, True), (App._UtopiaModule, True),
            (App._SystemWrapper, True))


def strict(monkeypatch) -> list:
    """For this test, a lookup that only a catch-all answers fails it.
    Returns the list of (receiver class, name) it refused: a site that
    swallows every Exception would hide the AssertionError, so a test
    asserts the list is empty too."""
    reached: list = []
    for owner, underscore_counts in catch_all_owners():
        orig = owner.__dict__.get("__getattr__")
        if orig is None:
            continue        # Task 4 has removed it: nothing to simulate

        def __getattr__(self, name, _orig=orig, _u=underscore_counts,
                        _reached=reached):
            if name.startswith("__") and name.endswith("__"):
                raise AttributeError(name)      # R7: Python's default
            if name == "_obj_id" and _u:
                # AddEvent's id release is C's since Stage 4d-events
                # (event_bus.cc release_event, a getattr with a None
                # default). On a typed event the catch-all answered a stub,
                # which released nothing; without it the lookup misses and
                # releases nothing (integration ruling, final review I3).
                # Answer as Task 4 will.
                raise AttributeError(name)
            if name.startswith("_"):
                if not _u:
                    return _orig(self, name)    # already raises today
            elif name in mapped_surface(type(self)):
                return _orig(self, name)        # a BC name: still a stub
            _reached.append((type(self).__qualname__, name))
            raise AssertionError(
                "catch-all reached: %s.%s (Stage 4d removes it)"
                % (type(self).__qualname__, name))

        monkeypatch.setattr(owner, "__getattr__", __getattr__)
    return reached
