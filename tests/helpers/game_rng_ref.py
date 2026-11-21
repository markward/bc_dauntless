"""The C game generator's reference: CPython's ``random.Random`` (C runtime
phase 2, Task 4; native/src/host/game_rng.h).

``state_of(r)`` packs a ``random.Random``'s state into the bytes
``_h.rng_state()`` returns for the same state (624 words, the index, the
gauss cache: little-endian, 0.0 for no cached value), so a test can hold the
C stream to a Python reference draw for draw, and ``load(r)`` puts a
Python generator's state into the C stream.
"""
import struct


def state_of(r) -> bytes:
    """`r`'s state as ``_h.rng_state()`` bytes."""
    _version, internal, gauss_next = r.getstate()
    words, index = internal[:624], internal[624]
    return (struct.pack("<624I", *words) + struct.pack("<I", index)
            + bytes([gauss_next is not None])
            + struct.pack("<d", 0.0 if gauss_next is None else gauss_next))


def load(r) -> None:
    """Put `r`'s state into the C game stream."""
    import _dauntless_host as _h
    _h.rng_setstate(state_of(r))
