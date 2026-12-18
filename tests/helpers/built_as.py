"""A test's object constructed AS a subclass, directly (T20 slice 20-Xb
X-6): the deleted native_combat.reclassify re-pushed an object's class facts
after a test swapped its `__class__`; no class change exists in the engine,
so a test that needs a subclass builds the object as it from the start.

`ship_class_create(cls, name)` is App.ShipClass_Create(name) with the ship
constructed as `cls` (a ShipClass subclass): the factory's own
furnishing, the object registered as `cls` from its first statement.
"""
from contextlib import contextmanager


@contextmanager
def constructing(module, name, cls):
    """While open, `module.<name>` is `cls`: a factory that looks the class
    up at its call constructs `cls` directly. Restored on exit."""
    sentinel = object()
    old = module.__dict__.get(name, sentinel)
    setattr(module, name, cls)
    try:
        yield cls
    finally:
        if old is sentinel:
            delattr(module, name)
        else:
            setattr(module, name, old)


def ship_class_create(cls, name=""):
    from engine.appc import ships
    with constructing(ships, "ShipClass", cls):
        return ships.ShipClass_Create(name)
