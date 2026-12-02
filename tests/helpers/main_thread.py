"""Faking the main thread for a test (T20 slice 20-F1).

The main thread's ident is C state (`_dauntless_host.is_main_thread`,
native/src/host/store_offmain.h); a test moves it through the TEST-ONLY
seam `test_set_main_ident`, which every C and Python main-thread test
follows at once. tests/helpers/in_flight.py TEST_SEAMS restores it between
tests whatever a test leaves.
"""
import re
import threading

import _dauntless_host as _h

# THE OFF-MAIN REFUSAL's one shape (C runtime phase 2 hygiene, Task 5 slice
# 5H): every door that refuses a call off the main thread raises
# RuntimeError "<door>: off the main thread; nothing was written", the door
# first. REFUSAL matches any door's (the ratchet's); refusal(door) is the
# `match=` of one door's.
_SHAPE = ": off the main thread; nothing was written"
REFUSAL = re.compile(r"^(?P<door>.+)%s$" % re.escape(_SHAPE))


def refusal(door: str) -> str:
    """`door`'s off-main refusal, as a pytest.raises `match=`."""
    return r"^%s%s$" % (re.escape(door), re.escape(_SHAPE))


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
