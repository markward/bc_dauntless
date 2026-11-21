"""The App methods that are C method descriptors, installed from the
generated method tables (native App layer Stage 4a-4d; C runtime phase 2
Task 6).

BC's SWIG layer bound each App method straight onto an Appc C function
(`new.instancemethod(Appc.X, None, Class)`), so an SDK call such as
`pShip.GetAI()` ran no Python frame. Our App classes do the same: each
entry of a class's method table becomes, on the class, a real method
descriptor whose call is a C function -- a getter's attribute read
(`SLOT`), a global call (`GLOBAL_CALL`, UtopiaModule.GetGameTime), or a C
body of its own (a store or row read, a setter, an action).

THE TABLE IS C's (spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-
native-objects-design.md §5.2, §10 "Method table source"): one X-macro
declaration per family, native/src/host/methods/<family>.def
(`METHOD(Class, Name, c_function, flags)`, the docstring as `DOC(...)`),
generates the registry; `install(cls)` asks it for the class's entries
(`_dauntless_host.method_table(class_name)` -> ((name, id), ...)) and
installs each (`_dauntless_host.install_method`). There is no Python twin
of the table: a new method is added to its family's `.def` only. The
docstrings live there too. tests/unit/test_method_table.py checks the table
against BC's measured surface (an entry that is not BC surface is marked
ENGINE with the task that removes it).

WHEN (our design; Stage 4a Task 3 ruling A): each defining module calls
`install(<Class>)` right after the class body (engine/core/ids.py,
engine/appc/{events,objects,ships,subsystems,ai,timers,time_slice,
particles,sets,projectiles,debris_chunk}.py, App.py), so a method exists
from the moment its class does. Engine modules build objects at import
(characters.py's `_NULL_MENU` registers a mirror row, calling GetObjID)
long before App.py finishes; a method installed later would leave them an
explicit BC stub. This module imports no engine class and no App, so any
module can call `install` that early. `install_all()`, at the end of the
root App.py, installs nothing: it checks every table entry is the C method
it names on its class (`_h.method_getter_target`: installed as that class's
method, reading what the entry reads) and raises if one is not, then
records INSTALLED.

It is an ordinary class attribute (our design; the Appc contract): a
subclass that defines the method keeps its own (SubtitleAction.GetObjID);
assigning `Class.M = f` replaces the descriptor in the class dict, and
`del Class.M` then removes the attribute, after which Python's MRO decides
what `M` is. Nothing puts the descriptor back except `install` again, which
only tests do. There is no switch, no fallback and no per-call gate
(SIG-235). A patch or override changes PYTHON callers only: native code
calls the entry's C function, never the class attribute (programme spec
§3.2). Platform: a C method descriptor checks its receiver, so an unbound
call with an object that is not an instance (`TGObject.GetObjID(x)`)
raises TypeError, as BC's own instancemethod binding did; no caller makes
one.
"""
from __future__ import annotations

import sys

import _dauntless_host as _h

# (cls, method_name, what it reads) for every table entry, in registry
# order, once install_all() has checked them: the attribute name for a slot
# getter, "<global>.<method>()" for a global call, "fixed:<Class.Name>" for a
# C function.
INSTALLED: tuple = ()

# The registry's read surface (C's; tests substitute a probe table here).
_method_table = _h.method_table
_table_classes = _h.method_table_classes

# class name -> the class install() installed it on (install_all checks it).
_CLASSES: dict = {}

# Called with each class right after install(cls) (properties.py's bag
# mask: a property must not inherit a name installed on TGObject).
_AFTER_INSTALL: list = []


def after_install(hook) -> None:
    """Run `hook(cls)` after every install(cls) from now on."""
    _AFTER_INSTALL.append(hook)


def class_of(class_name: str):
    """The class install() put `class_name`'s table on (KeyError: none)."""
    return _CLASSES[class_name]


def names_of(class_name: str) -> frozenset:
    """The method names `class_name`'s table provides (empty: none)."""
    return frozenset(name for name, _mid in _method_table(class_name))


def table() -> tuple:
    """Every registry entry as ``(class name, method name, reads, doc)``, in
    registry order: a read-only view of C's table (tests)."""
    out = []
    for cls_name in _table_classes():
        for name, mid in _method_table(cls_name):
            info = _h.method_table_info(mid)
            out.append((cls_name, name, info["reads"], info["doc"]))
    return tuple(out)


def register_child_bodies(num_body, child_body) -> None:
    """Hold engine/appc/subsystems.py's GetNumChildSubsystems /
    GetChildSubsystem bodies for the C getters' non-row calls (Stage 7b
    Task 2; our design, as register_property_template): taken right after
    the class body, so a later rebinding of the module names is not seen."""
    _h.children_register(num_body, child_body)


def register_vector_templates(point_cls, matrix_cls) -> None:
    """Hold TGPoint3's ``__init__`` / ``Length`` / ``x`` / ``y`` / ``z`` and
    TGMatrix3's ``GetCol`` / ``m01`` / ``m11`` / ``m21`` for
    GetRelativePositionInfo's C fast path (Stage 4b Task 6; our design, as
    ``register_property_template``): engine/appc/math.py calls this right
    after both class bodies, before anything could patch them. While a
    class still resolves them to exactly these (decided per type version)
    the getter reads points' slots as doubles; a later patch makes it take
    the body's own Python-level steps, which call the patch."""
    _h.relpos_register_vectors(point_cls, matrix_cls)


def register_property_template(cls) -> None:
    """Hold TGModelProperty's own `__getattr__` and `_field_value` for the
    condition getters (Stage 4b Task 5 review fix; our design): GetMaxCondition
    reads a stock property's data bag in C only while the property's type
    resolves both to exactly these, so they are taken here, right after the
    class body (engine/appc/properties.py), before anything could patch
    them. A later patch is then a per-type mismatch: the Python call."""
    _h.condition_register_property(cls)


def register_event_bus(events_globals: dict, wrapper_cls) -> None:
    """Hold engine/appc/events.py's namespace and `wrapper_cls`'s own
    ``GetPyWrapper`` / ``_owner_gone`` for the C AddEvent (Stage 4d Task 3;
    our design, as ``register_property_template``): the dispatch reads the
    bus's globals (``_freed_types``, ``_SWEEP_SMALL``, ``_release_id`` ...)
    from that namespace at each use, and runs those two methods' bodies
    inline only while a wrapper's type resolves them to exactly these
    (decided per type version; an override is called). events.py calls this
    right after the wrapper's class body."""
    _h.event_bus_register(events_globals, wrapper_cls)


def install(cls) -> None:
    """Install `cls`'s method table entries on it: called by its defining
    module right after the class body. Raises KeyError for a class the
    table does not name, TypeError for a class named as one already
    installed from another module."""
    entries = _method_table(cls.__qualname__)
    if not entries:
        raise KeyError("c_getters.install: %s.%s has no method table entry"
                       % (cls.__module__, cls.__qualname__))
    # The table is keyed by class name: ONE module per name. A class of the
    # same name from another module is refused (never installed over the
    # first); the same module's class again (a reload) replaces it.
    prev = _CLASSES.get(cls.__qualname__)
    if prev is not None and prev.__module__ != cls.__module__:
        raise TypeError(
            "c_getters.install: %s.%s: the method table's %s is %s.%s's"
            % (cls.__module__, cls.__qualname__, cls.__qualname__,
               prev.__module__, prev.__qualname__))
    # The module is mid-import, but already in sys.modules: its namespace
    # dict is the one a global call's body would have had as globals.
    module_globals = vars(sys.modules[cls.__module__])
    for _name, mid in entries:
        _h.install_method(cls, mid, module_globals)
    _CLASSES[cls.__qualname__] = cls
    for hook in _AFTER_INSTALL:
        hook(cls)


def _not_installed(cls, method_name: str, reads: str):
    """None when `cls`'s own `method_name` is the C method the table asks
    for: installed as (cls, method_name), reading `reads`. Else why not."""
    descr = vars(cls).get(method_name)
    kind = type(descr).__name__
    if kind != "method_descriptor":
        return kind
    target = _h.method_getter_target(descr)
    if target is None:
        return "not a C getter"
    owner, installed_as, got = target
    if owner is not cls or installed_as != method_name:
        return "installed as %s.%s" % (owner.__qualname__, installed_as)
    if got != reads:
        return "reads %s" % got
    return None


def install_all() -> None:
    """Check every table entry is the C method it names on its class (each
    defining module installed its own): a method_descriptor installed as
    that class's method, reading what the entry reads (or calling its
    global, or bound to its C function). Raise RuntimeError naming every one
    that is not. Then record INSTALLED."""
    global INSTALLED
    done, missing = [], []
    for cls_name in _table_classes():
        entries = _method_table(cls_name)
        cls = _CLASSES.get(cls_name)
        if cls is None:
            missing.extend("%s.%s (its class was never installed)"
                           % (cls_name, name) for name, _mid in entries)
            continue
        for name, mid in entries:
            reads = _h.method_table_info(mid)["reads"]
            why = _not_installed(cls, name, reads)
            if why is not None:
                missing.append("%s.%s.%s (%s)"
                               % (cls.__module__, cls_name, name, why))
            done.append((cls, name, reads))
    if missing:
        raise RuntimeError(
            "c_getters: not installed as C method descriptors: %s (each "
            "defining module calls c_getters.install(<Class>) after the "
            "class body)" % ", ".join(missing))
    INSTALLED = tuple(done)
    # implements() caches per-class answers; drop any taken mid-import.
    from engine.core.ids import clear_implements_cache
    clear_implements_cache()
