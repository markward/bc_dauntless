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
spare capacity back, and ``prepare`` for when, and for why the table's free
slots are filled there, outside the native call, by a cheap row.

A failure inside the call is often SWALLOWED by the native code under test
(a GetObjID, a ``__del__``, a display callout): it is kept here
(``take_failures``), a ``Mover``'s ``moved`` raises it, and the suite checks
after every test that none was left (``check_no_swallowed_failure``, from
tests/conftest.py).
"""
import _dauntless_host as _h

#: Rows made at most before a helper gives up (the table never moved).
LIMIT = 200_000

#: Free slots a use may still pay for INSIDE the native call. ``prepare``
#: leaves none; a few may be freed between it and the call. Past this the
#: use was never prepared, and its in-call maker (a whole ship, say) would
#: pay every free slot: refused.
IN_CALL_LIMIT = 256

_failures = []


def _fail(message):
    error = AssertionError(message)
    _failures.append(error)
    raise error


def take_failures():
    """The failures kept since the last take (and forget them)."""
    taken = list(_failures)
    del _failures[:]
    return taken


def check_no_swallowed_failure():
    """Raise the first failure a helper kept and no test took: one raised
    inside a callout the native code swallowed."""
    taken = take_failures()
    if taken:
        raise AssertionError(
            "tests/helpers/row_growth.py failed inside a native call "
            "(%d kept); the first: %s" % (len(taken), taken[0])) from taken[0]


def prepare(handle, make, keep):
    """Get ``handle``'s table ready NOW, before the native call under test
    takes its row pointer: fill its free slots with ``make()`` rows (kept
    alive in ``keep``), then give its spare capacity back.

    ``make`` is the CHEAPEST row of the same table (a DamageableObject for
    a ship's, a bare subsystem for a subsystem's), not the in-call maker: a
    freed slot is reused before a row is appended, so an unfilled table
    makes the call pay one row per free slot, and a maker that is a whole
    ship pays twenty-odd subsystem rows for each (fix slice D1, Ruling
    CPA-62: one such use left the subsystem table 200,000 rows long and
    every later use on it ran past LIMIT inside a swallowing callout).

    The shrink inside ``grow_until_moved`` is then no reallocation, so the
    growth allocates the new block while the block the caller holds is
    still live and can never land on it, and the first row made in the
    call is the move. A ``Mover`` does this when it is made; a test that
    calls ``grow_until_moved`` from its own callout calls this first."""
    start = _h.combat_row_capacity(handle)
    if start is None:
        _fail("no live row for handle %r" % (handle,))
    budget = start[2] + 1024
    for _ in range(budget):
        if _h.combat_row_capacity(handle)[2] == 0:
            break
        keep.append(make())
    else:
        _fail("%d rows made and the table still has %d free slots (it had "
              "%d): is the filler a row of this table?"
              % (budget, _h.combat_row_capacity(handle)[2], start[2]))
    if not _h.combat_row_table_shrink(handle):
        _fail("no live row for handle %r" % (handle,))


def grow_until_moved(handle, make, keep):
    """Call ``make()`` (each result kept alive in ``keep``) until the row
    ``handle`` names has moved AWAY from where the caller holds it; True
    once it has. AssertionError past LIMIT, and before any row is made
    when the table has more than IN_CALL_LIMIT free slots (never
    prepared).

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
    if held is None:
        _fail("no live row for handle %r" % (handle,))
    free = _h.combat_row_capacity(handle)[2]
    if free > IN_CALL_LIMIT:
        _fail("the table has %d free slots and the move would pay them all "
              "inside the native call: prepare(handle, make, keep) with a "
              "cheap row of this table before the call" % free)
    if not _h.combat_row_table_shrink(handle):
        _fail("no live row for handle %r" % (handle,))
    stale = {held, _h.combat_row_address(handle)}
    size, capacity, free = _h.combat_row_capacity(handle)
    if capacity != size:
        _fail("the shrink left %d spare rows" % (capacity - size))
    for _ in range(LIMIT):
        keep.append(make())
        if _h.combat_row_address(handle) not in stale:
            return True
    _fail("the row never moved in %d rows (the table had %d rows, %d free)"
          % (LIMIT, size, free))


class Mover:
    """A number whose ``__float__`` / ``__index__`` / ``__bool__`` first
    makes rows until ``handle``'s row moves, then answers ``value``. Made
    BEFORE the native call under test: its making prepares the table
    (``prepare``, with ``make`` as the filler: a Mover's ``make`` is a
    cheap row). ``moved`` raises the move's failure when it had one (the
    native code may have swallowed it)."""

    def __init__(self, value, handle, make):
        self.value = value
        self.handle = handle
        self.make = make
        self.keep = []
        self._moved = False
        self._error = None
        prepare(handle, make, self.keep)

    @property
    def moved(self):
        if self._error is not None:
            raise AssertionError(
                "the move failed inside the native call: %s"
                % (self._error,)) from self._error
        return self._moved

    def _move(self):
        if not self._moved:
            try:
                self._moved = grow_until_moved(self.handle, self.make,
                                               self.keep)
            except AssertionError as error:
                self._error = error
                raise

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
