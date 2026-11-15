"""The App getters that are C method descriptors (native App layer Stage 4a).

BC's SWIG layer bound each App method straight onto an Appc C function
(`new.instancemethod(Appc.X, None, Class)`), so an SDK call such as
`pShip.GetAI()` ran no Python frame. Stage 4 does the same for our App
classes: each entry here becomes, on its class, a real method descriptor
(`_dauntless_host.install_slot_getter`; native/src/host/method_getters.h)
whose call is exactly `PyObject_GetAttr(self, attr_name)` -- the Python body
`return self.<attr_name>` it replaces, with no frame and no bound-method
object. Spec docs/superpowers/specs/2026-11-15-native-app-stage4a-getters-design.md.

It is an ordinary class attribute (our design; the Appc contract): a
subclass that defines the method keeps its own; assigning `Class.M = f`
replaces the descriptor in the class dict, and `del Class.M` then removes
the attribute, after which Python's MRO decides what `M` is. Nothing puts
the descriptor back except `install_all()` again, which only tests do. There
is no switch, no fallback and no per-call gate (SIG-235).

`install_all()` runs once, at engine import (the end of the root `App.py`),
after every class in the table exists. The table is EMPTY until Stage 4a
Task 3 fills it with the engine getters.
"""
from __future__ import annotations

import _dauntless_host as _h

# (cls, method_name, attr_name) for every getter install_all() installed,
# in table order.
INSTALLED: tuple = ()


def _table() -> tuple:
    """The install table: ``(cls, method_name, attr_name, doc)`` entries.

    A function, so the engine classes it names (Task 3) are imported when it
    is read, after they all exist, not when this module is imported. The
    getter's docstring lives here, in `doc`.
    """
    return ()


def install_all() -> None:
    """Install every table entry as a C method descriptor on its class."""
    global INSTALLED
    done = []
    for cls, method_name, attr_name, doc in _table():
        _h.install_slot_getter(cls, method_name, attr_name, doc)
        done.append((cls, method_name, attr_name))
    INSTALLED = tuple(done)
