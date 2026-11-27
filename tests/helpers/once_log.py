"""THE ONCE TABLE (native/src/host/dev_log.h; T20 slice 20-Z, decision Z-2)
for tests: the deleted `native_combat._log_once` / `_logged_once`, which
tests patched and read, are C. Every C caller logs there directly, so a
spy is the table's TEST-ONLY observer (`log_once_set_observer`,
`fn(key, message)` before the body), set for one test with monkeypatch's
undo; the keys are `_h.combat_logged_once()` (a frozenset); `forget()`
empties the table (the production clear reset() calls). A TEST helper:
nothing in the engine imports it.
"""
import _dauntless_host as _h


class _Seam:
    """`observer`: the C observer, written through its setter (which hands
    back the one it replaced)."""

    @property
    def observer(self):
        prev = _h.log_once_set_observer(None)
        _h.log_once_set_observer(prev)
        return prev

    @observer.setter
    def observer(self, fn) -> None:
        _h.log_once_set_observer(fn)


_SEAM = _Seam()


def observe(monkeypatch, fn) -> None:
    """`fn(key, message)` sees every log_once call for the test (the line
    is still logged: the body runs after it)."""
    monkeypatch.setattr(_SEAM, "observer", fn)


def keys() -> frozenset:
    return _h.combat_logged_once()


def forget() -> None:
    _h.combat_log_once_clear()
