"""A FloatRangeWatcher's native struct for a test (T20 slice 20-W;
native/src/host/watcher_native.h).

Before 20-W a watcher's state lived in its instance dict and class
defaults (`_value`, `_checks`, `_next_id`, `_event_manager`, `_owner`, the
adoption's `_cond_owner` / `_cond_which` / `_watch_owner` / `_watch_index`)
and a test read or wrote it by attribute. It is the C struct's now and no
attribute holds it: a write of an old name would make a plain instance
attribute nothing reads. ``get`` is the read (``_dauntless_host.
watcher_members``: a fresh dict, the adoption keys named as the deleted
attributes were), ``put`` the raw write (``watcher_set_members``: the main
thread first, a value the struct cannot hold refused and counted in
``_dauntless_host.setter_refusals()``, no side effect, no record write).
``put`` refuses ``checks`` (AddRangeCheck / RemoveRangeCheck write them)
and the adoption (C adopts). Production code calls the App methods; only
tests use these.

Keys: ``value`` (the watcher's own value, None when it has none: an
adopted watcher's value is its owner's record's), ``has_value``,
``checks`` ({id: (threshold, direction, event)}, in insertion order),
``next_id``, ``event_manager``, ``owner`` (the constructor's / the pulse
cannon's), ``cond_owner`` / ``cond_which`` (a subsystem's condition
watcher), ``watch_owner`` / ``watch_index`` (a generator's or plant's).
"""
import _dauntless_host as _h


def get(w) -> dict:
    """`w`'s struct, a fresh dict."""
    return _h.watcher_members(w)


def put(w, **members) -> None:
    """Raw writes of `w`'s struct members (``event_manager=mgr``,
    ``value=0.5``, ``has_value=False``, ``owner=x``, ``next_id=n``)."""
    _h.watcher_set_members(w, **members)
