"""Read one field of a mirror row by its NAME, through the test-only dump.

``combat_dump(h)`` is THE test-only read of a row (spec §10: "golden harness
and oracles read state through a test-only native dump"; T20 slice 20-G5b
deleted the generic field-id reads, combat_get_scalar among them, and the
field ids with them). A stale handle raises ValueError (the dump's); a name
the row's kind does not have raises KeyError."""
import _dauntless_host as _h


def get(handle, name):
    return _h.combat_dump(handle)[name]


def live(handle) -> bool:
    """Whether `handle` names a live row (the dump answers it): the deleted
    native_combat._live probe, a test's own (T20 slice 20-G5b)."""
    try:
        _h.combat_dump(handle)
    except ValueError:
        return False
    return True
