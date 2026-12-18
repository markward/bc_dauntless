"""A rock's record members for a test (T20 slice 20-R3b; native/src/host/
rocks_native.h THE ROCK MEMBERS).

Before 20-R3b a rock's catalogue family and break-up generation were
instance-dict attributes (``rock._rock_family``, ``rock._rock_generation``)
a test wrote and read directly. They are members of the object's native
record now and no attribute holds them: these are that read and write.
Production code calls the bindings itself (RockClass_Create sets the
family, the C break-up writes each piece's generation); the generation's
write is TEST-ONLY.
"""
import _dauntless_host as _h


def family(obj) -> str:
    """`obj`'s rock family ("silicate" until one is written)."""
    return _h.rock_family(obj)


def set_family(obj, family_name: str) -> None:
    """Writes `obj`'s rock family (what ``obj._rock_family = x`` did)."""
    _h.rock_set_family(obj, family_name)


def generation(obj) -> int:
    """`obj`'s break-up generation (0 for a mission rock)."""
    return _h.rock_generation(obj)


def set_generation(obj, gen: int) -> None:
    """Writes `obj`'s break-up generation (what ``obj._rock_generation = n``
    did): TEST-ONLY."""
    _h.rock_test_set_generation(obj, gen)
