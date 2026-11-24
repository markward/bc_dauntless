"""Make a mirror table grow until a named row MOVES (OD-R7, checkpoint A
sweep A6-1 R-t8-2).

A mirror row lives in its table's ``std::vector``; a new row past the
table's capacity reallocates it and every row moves. A native write that
holds a row pointer across a call that can run Python (an argument's
``__float__`` / ``__index__``, a ``__setattr__``) must fetch the row again
after that call. These helpers build the Python that moves the row mid-call;
``_dauntless_host.combat_row_address`` (TEST ONLY, stateless) proves it did.

One long pytest process (the merge gate) uses these many times on one
table: see ``grow_until_moved`` for why each use first gives the table's
spare capacity back, and ``prepare`` for when.
"""
import _dauntless_host as _h

#: Rows made at most before a helper gives up (the table never moved).
LIMIT = 200_000


def prepare(handle):
    """Give the spare capacity of ``handle``'s table back NOW, before the
    native call under test takes its row pointer. The shrink inside
    ``grow_until_moved`` is then no reallocation, so the growth allocates
    the new block while the block the caller holds is still live and can
    never land on it. A ``Mover`` does this when it is made; a test that
    calls ``grow_until_moved`` from its own callout calls this first."""
    assert _h.combat_row_table_shrink(handle), (
        "no live row for handle %r" % (handle,))


def grow_until_moved(handle, make, keep):
    """Call ``make()`` (each result kept alive in ``keep``) until the row
    ``handle`` names has moved AWAY from where the caller holds it; True
    once it has. AssertionError past LIMIT.

    The move is a REAL reallocation by growth, in any process state
    (checkpoint A sweep A9d): the table's spare capacity is given back
    first (``combat_row_table_shrink``, TEST ONLY), so the row moves at the
    first row made past the table's free slots. Without that each use paid
    twice the rows of the one before (a vector doubles when it grows, and
    the rows a use made are free slots for the next), and one long pytest
    process ran past LIMIT.

    Two addresses are stale (A9d fix round 1, I1): the one read BEFORE the
    shrink -- the native caller under test holds it -- and the shrunk
    block's. An unprepared shrink frees the first, and the allocator may
    give the regrown block that same address: a write through a pointer
    that was never fetched again would then reach the live row and the
    test would pass. So the helper grows until the row is at neither, and
    only a row ``make()`` made counts as the move."""
    held = _h.combat_row_address(handle)
    assert held is not None, "no live row for handle %r" % (handle,)
    assert _h.combat_row_table_shrink(handle)
    stale = {held, _h.combat_row_address(handle)}
    size, capacity, free = _h.combat_row_capacity(handle)
    assert capacity == size, "the shrink left %d spare rows" % (capacity - size)
    for _ in range(LIMIT):
        keep.append(make())
        if _h.combat_row_address(handle) not in stale:
            return True
    raise AssertionError(
        "the row never moved in %d rows (the table had %d rows, %d free)"
        % (LIMIT, size, free))


class Mover:
    """A number whose ``__float__`` / ``__index__`` / ``__bool__`` first
    makes rows until ``handle``'s row moves, then answers ``value``."""

    def __init__(self, value, handle, make):
        self.value = value
        self.handle = handle
        self.make = make
        self.keep = []
        self.moved = False
        prepare(handle)

    def _move(self):
        if not self.moved:
            self.moved = grow_until_moved(self.handle, self.make, self.keep)

    def __float__(self):
        self._move()
        return float(self.value)

    def __index__(self):
        self._move()
        return int(self.value)

    def __int__(self):
        return self.__index__()

    def __bool__(self):
        self._move()
        return bool(self.value)
