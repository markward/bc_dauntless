"""Faking the main thread for a test (T20 slice 20-F1).

The main thread's ident is C state (`_dauntless_host.is_main_thread`,
native/src/host/store_offmain.h); a test moves it through the TEST-ONLY
seam `test_set_main_ident`, which every C and Python main-thread test
follows at once. tests/helpers/in_flight.py TEST_SEAMS restores it between
tests whatever a test leaves.
"""
import threading

import _dauntless_host as _h


def restore() -> None:
    """The captured ident again."""
    _h.test_set_main_ident(None)


def off_main(monkeypatch, ident=None) -> None:
    """The calling thread is no longer the main thread until `monkeypatch`
    undoes (its context or the test's end). `ident`: the ident named main
    instead (default: one no thread has)."""
    _h.test_set_main_ident(
        threading.get_ident() + 1 if ident is None else ident)
    _undo(monkeypatch)


def name_main(monkeypatch, ident) -> None:
    """The thread with `ident` is the main thread until `monkeypatch`
    undoes."""
    _h.test_set_main_ident(ident)
    _undo(monkeypatch)


def _undo(monkeypatch) -> None:
    # monkeypatch runs its undo list newest first: a setattr of a throwaway
    # attribute whose restore runs the seam's restore is not available, so
    # the restore is an item delete on a dict that restores on __delitem__.
    monkeypatch.setitem(_Restoring(), "main_thread", None)


class _Restoring(dict):
    """monkeypatch.setitem's undo deletes the key it added: that delete
    restores the ident."""

    def __delitem__(self, key):
        dict.__delitem__(self, key)
        restore()


def ident() -> int:
    """The ident the main-thread test compares with now."""
    return _h.main_thread_ident()


def set_ident(value) -> None:
    """The seam itself: an int names that thread main (a negative one: no
    thread), None restores the captured ident. For a worker that names
    itself main and restores in its own finally."""
    _h.test_set_main_ident(value)
