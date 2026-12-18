"""tests/helpers/row_growth.py moves a row by a REAL reallocation in any
process state (checkpoint A sweep A9d, Ruling CPA-44).

A table's row vector doubles its capacity each time it grows, and a freed
row is reused before a new one is appended: a helper that only "makes rows
until the row moves" pays twice the last use's rows on every use, so in one
long pytest process (the merge gate's shape) it ran past its LIMIT. The
helper now gives the table's spare capacity back first
(``combat_row_table_shrink``, TEST ONLY) and reads what the move costs
(``combat_row_capacity``, TEST ONLY, stateless).
"""
import threading

import pytest

import _dauntless_host as _h

from engine.appc.objects import DamageableObject
from tests.helpers import row_growth


def test_the_capacity_query_answers_size_capacity_and_free():
    o = DamageableObject()
    h = _h.handle_of(o)
    size, capacity, free = _h.combat_row_capacity(h)
    assert 1 <= size <= capacity
    assert 0 <= free < size
    keep = [DamageableObject() for _ in range(3)]
    size2, capacity2, free2 = _h.combat_row_capacity(h)
    # Three more live rows: each took a free slot or a new one.
    assert (size2 - size) + (free - free2) == 3
    assert capacity2 >= size2
    del keep


def test_the_capacity_query_changes_nothing():
    o = DamageableObject()
    h = _h.handle_of(o)
    address = _h.combat_row_address(h)
    first = _h.combat_row_capacity(h)
    assert _h.combat_row_capacity(h) == first
    assert _h.combat_row_address(h) == address


def test_the_capacity_query_answers_none_for_no_row():
    assert _h.combat_row_capacity(-1) is None
    assert _h.combat_row_capacity(0x7FFF_FFFF_FFFF) is None


def test_the_shrink_leaves_no_spare_capacity_and_keeps_the_row():
    o = DamageableObject()
    h = _h.handle_of(o)
    keep = [DamageableObject() for _ in range(70)]
    o.SetSplashDamage(3.5, 2.0)
    size, _capacity, free = _h.combat_row_capacity(h)
    assert _h.combat_row_table_shrink(h) is True
    assert _h.combat_row_capacity(h) == (size, size, free)
    assert _h.combat_row_address(h) is not None
    assert o.GetSplashDamage() == 3.5
    del keep


def test_the_shrink_answers_false_for_no_row():
    assert _h.combat_row_table_shrink(-1) is False


def test_the_shrink_is_refused_off_the_main_thread():
    o = DamageableObject()
    h = _h.handle_of(o)
    keep = [DamageableObject() for _ in range(70)]
    before = _h.combat_row_capacity(h)
    address = _h.combat_row_address(h)
    out = []

    def run():
        try:
            out.append(_h.combat_row_table_shrink(h))
        except Exception as exc:
            out.append(exc)

    t = threading.Thread(target=run)
    t.start()
    t.join()
    assert isinstance(out[0], RuntimeError)
    assert _h.combat_row_capacity(h) == before
    assert _h.combat_row_address(h) == address
    del keep


def test_every_use_moves_the_row_and_no_use_pays_for_the_last(monkeypatch):
    """Thirty uses in a row: each moves its row by growth, and none makes
    more rows than the table had free plus one. (Before A9d each use made
    twice the rows of the one before: the vector's doubling.)"""
    for _ in range(30):
        o = DamageableObject()
        h = _h.handle_of(o)
        keep = []
        # Prepared (as a Mover is at its making): the shrink inside the use
        # is then no reallocation, and the cost is exact.
        row_growth.prepare(h, DamageableObject, keep)
        _size, _capacity, free = _h.combat_row_capacity(h)
        assert free == 0
        filled = len(keep)
        monkeypatch.setattr(row_growth, "LIMIT", free + 1)
        assert row_growth.grow_until_moved(h, DamageableObject, keep) is True
        assert len(keep) - filled <= free + 1


def test_the_row_moved_by_growth_not_by_the_shrink():
    """The address the helper compares is read AFTER the shrink: with no
    row made the helper reports no move."""
    o = DamageableObject()
    h = _h.handle_of(o)
    # UNPREPARED on purpose (the shrink inside the use is a reallocation),
    # so by hand: no free slot (an unprepared use refuses to pay many in
    # the call), and spare capacity for the shrink to give back.
    keep = []
    for _ in range(row_growth.LIMIT):
        size, capacity, free = _h.combat_row_capacity(h)
        if free == 0 and capacity > size:
            break
        keep.append(DamageableObject())
    assert free == 0 and capacity > size
    made = []

    def make():
        made.append(1)
        return DamageableObject()

    assert row_growth.grow_until_moved(h, make, keep) is True
    assert made, "the row moved with no row made"


def test_a_table_that_never_moves_says_what_it_would_have_cost(monkeypatch):
    o = DamageableObject()
    h = _h.handle_of(o)
    monkeypatch.setattr(row_growth, "LIMIT", 0)
    with pytest.raises(AssertionError):
        row_growth.grow_until_moved(h, DamageableObject, [])
    # Kept for a test whose native call swallowed it; raised here, so taken.
    assert len(row_growth.take_failures()) == 1


class _ReusingTable:
    """A row table whose allocator gives the regrown block the address the
    shrink freed (what a coalescing allocator may do): `_h`'s three row
    entries as the helper calls them."""
    A, B, D = 0xA000, 0xB000, 0xD000

    def __init__(self):
        self.address = self.A
        self.growths = [self.A, self.D]     # the first growth lands on A again

    def combat_row_table_shrink(self, handle):
        self.address = self.B               # A is freed
        return True

    def combat_row_address(self, handle):
        return self.address

    def combat_row_capacity(self, handle):
        return (8, 8, 0)

    def grow(self):
        self.address = self.growths.pop(0)
        return object()


def test_a_regrown_block_at_the_address_the_caller_holds_is_no_move(monkeypatch):
    """The C caller under test holds the address read BEFORE the shrink. A
    growth that lands the rows back on that address would let a write
    through a never-refetched pointer reach the live row: the helper keeps
    growing until the row is at neither the held address nor the shrunk
    block's (A9d fix round 1, I1)."""
    table = _ReusingTable()
    monkeypatch.setattr(row_growth, "_h", table)
    keep = []
    assert row_growth.grow_until_moved(7, table.grow, keep) is True
    assert table.address == table.D
    assert len(keep) == 2


def test_a_mover_gives_the_spare_capacity_back_when_it_is_made():
    """Outside the native call: the shrink inside the use then moves
    nothing, so the growth allocates while the held block is still live
    and can never land on it."""
    o = DamageableObject()
    h = _h.handle_of(o)
    keep = []
    for _ in range(row_growth.LIMIT):        # until the table holds spare rows
        size, capacity, _free = _h.combat_row_capacity(h)
        if capacity > size:
            break
        keep.append(DamageableObject())
    assert capacity > size
    mover = row_growth.Mover(1.0, h, DamageableObject)
    size, capacity, _free = _h.combat_row_capacity(h)
    assert capacity == size
    held = _h.combat_row_address(h)
    assert float(mover) == 1.0 and mover.moved
    assert _h.combat_row_address(h) != held
    del keep


# ── Fix slice D1 (Ruling CPA-62): the free slots are filled BEFORE the native
# call, by a cheap row of the same table. A use whose in-call maker is a whole
# ship (twenty-odd subsystem rows each) once paid the object table's free
# slots in ships, left the subsystem table 200,000 rows long, and every later
# use on that table ran past LIMIT inside a callout that swallows.

def _free_slots(n):
    """At least `n` free slots in the object table; a live row's handle."""
    o = DamageableObject()
    h = _h.handle_of(o)
    # A row is freed here as the per-test reset frees every row (an
    # object's own death only queues its row's free).
    for gone in [DamageableObject() for _ in range(n)]:
        _h.combat_unregister(_h.handle_of(gone))
    assert _h.combat_row_capacity(h)[2] >= n
    return o, h


def test_prepare_fills_the_free_slots_so_the_move_costs_no_more_than_two_rows():
    o, h = _free_slots(300)
    keep, made = [], []
    row_growth.prepare(h, DamageableObject, keep)
    size, capacity, free = _h.combat_row_capacity(h)
    assert free == 0 and capacity == size
    assert len(keep) >= 300

    def make():
        made.append(1)
        return DamageableObject()

    held = _h.combat_row_address(h)
    assert row_growth.grow_until_moved(h, make, keep) is True
    assert _h.combat_row_address(h) != held
    assert 1 <= len(made) <= 2


def test_a_mover_fills_the_free_slots_when_it_is_made():
    o, h = _free_slots(300)
    made = []

    def make():
        made.append(1)
        return DamageableObject()

    mover = row_growth.Mover(1.0, h, make)
    assert _h.combat_row_capacity(h)[2] == 0
    before = len(made)
    assert before >= 300
    assert float(mover) == 1.0 and mover.moved
    assert 1 <= len(made) - before <= 2


def test_a_use_that_was_never_filled_refuses_to_pay_the_free_slots_in_the_call():
    """Unprepared, with more free slots than IN_CALL_LIMIT: the growth is
    refused before a row is made (the in-call maker may be a whole ship)."""
    o, h = _free_slots(row_growth.IN_CALL_LIMIT + 50)
    made = []

    def make():
        made.append(1)
        return DamageableObject()

    with pytest.raises(AssertionError, match="prepare"):
        row_growth.grow_until_moved(h, make, [])
    assert made == []
    assert row_growth.take_failures() != []


def test_a_failed_move_is_kept_for_the_test_that_swallowed_it(monkeypatch):
    """A callout the native code swallows (a GetObjID, a __del__) hides the
    helper's AssertionError: the failure is kept, a Mover's `moved` raises
    it, and the suite's per-test check (tests/conftest.py) reads the rest."""
    o = DamageableObject()
    h = _h.handle_of(o)
    assert row_growth.take_failures() == []
    mover = row_growth.Mover(0, h, DamageableObject)
    monkeypatch.setattr(row_growth, "LIMIT", 0)
    try:
        mover._move()                 # as a swallowing callout would
    except AssertionError:
        pass
    with pytest.raises(AssertionError, match="never moved"):
        mover.moved
    with pytest.raises(AssertionError, match="never moved"):
        row_growth.check_no_swallowed_failure()
    assert row_growth.take_failures() == []       # the check took them
    row_growth.check_no_swallowed_failure()
