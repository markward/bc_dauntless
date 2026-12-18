"""THE OBJECT ID REGISTRY for a test (native/src/host/object_ids.h; C runtime
phase 2 Task 8 fix round 1). Before it, tests read and wrote
``engine.core.ids``'s module state: ``_registry``, ``_weak_registry`` and the
``_counter`` iterator. They are native now; these are the same reads and
writes.

``COUNTER.next`` is the counter's next id: ``monkeypatch.setattr(COUNTER,
"next", n)`` pins it and restores it with the test (the deleted
``mp.setattr(ids, "_counter", itertools.count(n))``); a plain assignment
pins it for good. ``take()`` hands one out (``next(ids._counter)``).
"""


def _host():
    """`_dauntless_host`, imported at use: this module is imported by a
    pytest plugin (tests/helpers/ai_walk_vectors.py) before conftest puts
    the build's python directory on the path."""
    import _dauntless_host
    return _dauntless_host


class _Counter:
    @property
    def next(self) -> int:
        return _host().ids_peek_next()

    @next.setter
    def next(self, n: int) -> None:
        _host().ids_set_next(n)


COUNTER = _Counter()


def take() -> int:
    """The next id (``next(ids._counter)``)."""
    return _host().ids_allocate()


def strong(obj_id):
    """The strongly held object, or None (``ids._registry.get(obj_id)``)."""
    return _host().ids_strong_get(obj_id)


def strong_ids() -> list:
    """The strong table's ids, in order (``list(ids._registry)``)."""
    return _host().ids_strong_ids()


def strong_objects() -> list:
    return _host().ids_strong_objects()


def strong_items() -> list:
    return _host().ids_strong_items()


def strong_count() -> int:
    return _host().ids_strong_count()


def is_strong(obj_id) -> bool:
    """``obj_id in ids._registry``."""
    return obj_id in set(_host().ids_strong_ids())


def weak_ref(obj_id):
    """The weak entry (a weakref), or None (``ids._weak_registry.get``)."""
    return _host().ids_weak_ref(obj_id)


def is_weak(obj_id) -> bool:
    """``obj_id in ids._weak_registry``."""
    return _host().ids_weak_ref(obj_id) is not None


def weak_objects() -> list:
    """The weak table's live objects, in order."""
    return _host().ids_weak_objects()


def weak_put(obj_id, ref) -> None:
    """A raw weak entry (``ids._weak_registry[obj_id] = ref``; None pops)."""
    _host().ids_weak_put(obj_id, ref)


def strong_pop(obj_id):
    """The raw pop, no findable hook (``ids._registry.pop(obj_id, None)``)."""
    return _host().ids_strong_pop(obj_id)


def strong_clear() -> None:
    """``ids._registry.clear()``."""
    _host().ids_strong_clear()


def snapshot():
    """(next, strong copy, weak copy): restore() puts it back."""
    return _host().ids_snapshot()


def restore(snap) -> None:
    _host().ids_restore(snap)


class _WeakUndo:
    """``mp.setattr(WEAK_UNDO, "pending", (obj_id, ...))`` after a raw
    weak_put: the monkeypatch's undo pops those entries (the deleted
    ``mp.setitem(ids._weak_registry, obj_id, ref)``'s undo)."""

    def __init__(self):
        self._pending = ()

    @property
    def pending(self):
        return self._pending

    @pending.setter
    def pending(self, ids):
        for obj_id in self._pending:
            if obj_id not in ids:
                _host().ids_weak_put(obj_id, None)
        self._pending = tuple(ids)


WEAK_UNDO = _WeakUndo()
