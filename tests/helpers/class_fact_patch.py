"""An Object row's class facts written as if its class were not what it is,
for a test (T20 slice 20-G5b).

A test that needs a row whose `is_damageable` or `is_ship_class` disagrees
with its object (a target the kernels must refuse) used to poke the fact
into the row through the generic combat_set_i; that binding is gone. The
facts' one writer is THE CLASS FACTS' write (native/src/host/class_facts.h,
`_dauntless_host.class_facts_write`), which reads each stock class BY NAME
at every write: `write_without(obj, fact)` runs that write with the class
the fact is an isinstance of patched to one nothing is an instance of, then
puts the class back; `write(obj)` runs it as the engine does (the facts the
object's real class gives). Every other fact the patched class decides moves
with it (a ShipClass patched away also writes has_posed_parts and
warp_hold_stock 0), as a row of such a class would read.
"""
import importlib

import _dauntless_host as _h

#: fact -> (module, class) whose isinstance the fact is.
_HOMES = {"is_damageable": ("engine.appc.objects", "DamageableObject"),
          "is_ship_class": ("engine.appc.ships", "ShipClass")}


class _NoInstance:
    """A class no object is an instance of."""


def write(obj) -> None:
    """`obj`'s class facts as its class gives them (the engine's write)."""
    _h.class_facts_write(obj, _h.handle_of(obj))


def write_without(obj, fact: str) -> None:
    """`obj`'s class facts with `fact` 0: its class read as no instance."""
    mod_name, cls_name = _HOMES[fact]
    mod = importlib.import_module(mod_name)
    real = getattr(mod, cls_name)
    setattr(mod, cls_name, _NoInstance)
    try:
        write(obj)
    finally:
        setattr(mod, cls_name, real)
    assert _h.combat_dump(_h.handle_of(obj))[fact] == 0, fact
