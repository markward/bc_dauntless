"""Make a mirror table grow until a named row MOVES (OD-R7, checkpoint A
sweep A6-1 R-t8-2).

A mirror row lives in its table's ``std::vector``; a new row past the
table's capacity reallocates it and every row moves. A native write that
holds a row pointer across a call that can run Python (an argument's
``__float__`` / ``__index__``, a ``__setattr__``) must fetch the row again
after that call. These helpers build the Python that moves the row mid-call;
``_dauntless_host.combat_row_address`` (TEST ONLY, stateless) proves it did.
"""
import _dauntless_host as _h

#: Rows made at most before a helper gives up (the table never moved).
LIMIT = 200_000


def grow_until_moved(handle, make, keep):
    """Call ``make()`` (each result kept alive in ``keep``) until the row
    ``handle`` names moves; True once it has. AssertionError past LIMIT."""
    before = _h.combat_row_address(handle)
    assert before is not None, "no live row for handle %r" % (handle,)
    for _ in range(LIMIT):
        keep.append(make())
        if _h.combat_row_address(handle) != before:
            return True
    raise AssertionError("the row never moved in %d rows" % LIMIT)


class Mover:
    """A number whose ``__float__`` / ``__index__`` / ``__bool__`` first
    makes rows until ``handle``'s row moves, then answers ``value``."""

    def __init__(self, value, handle, make):
        self.value = value
        self.handle = handle
        self.make = make
        self.keep = []
        self.moved = False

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
