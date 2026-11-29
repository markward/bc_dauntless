"""K0's recorded vectors (C runtime phase 2 hygiene, Task 2 slice 2.4;
plan docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md).

The K0 differentials stepped each scene twice, with K0's frozen Python
oracle (tests/helpers/oracle_k0.py: the every-weapon walk, UpdateReload
and the UpdateCharge bodies) and with the C K0 step, and compared them.
The oracle's runs were recorded here while it still agreed with the C
(tests/helpers/contract_vectors.py ``oracle_case``), so each test now runs
only the C and holds it to the recording.

One file, ``tests/fixtures/k0_kernel_vectors.json.gz`` (format
``k0_kernel/1``), one case per scene a test ran, laid out by tick as the
fights are (tests/helpers/fight_vectors.py :class:`Trace`):

* ``k0_fight`` scenes (``tests/helpers/k0_fight.py`` ``run``): per tick
  every weapon's charging and reload state (``row``, k0_fight.World.state:
  values with their types, floats by hex) and the ordered weapon event log
  (``events``: reload, fired, torpedo_fired, charge_toggle, by name and
  by the scene's labels, never by an event number or an id);
* ``update_charge`` scenes (tests/unit/test_weapons_native.py): per tick
  every weapon's charge, firing and depleted flag after its UpdateCharge
  (``row``) and the event log.

Every case is stored in full rows (the file is under 1 MB; Ruling H-11).

REPLAY ONLY once the oracle is gone: a recording run then raises (a
re-record needs Mark's consent). A TEST helper; our design throughout.
"""
from __future__ import annotations

from tests.helpers import contract_vectors as cv
from tests.helpers import fight_vectors as fv

TARGET = cv.path("k0_kernel_vectors.json.gz")
FORMAT = "k0_kernel/1"


def trace(rows, events) -> fv.Trace:
    """A scene's :class:`fight_vectors.Trace`: `rows[i]` is tick ``i + 1``'s
    record, `events` the ordered log, each row's tick at index 3."""
    tr = fv.Trace()
    tr.per_tick("row", rows)
    tr.stream("events", events, 3)
    return tr


def hold(case: str, live, reference=None) -> None:
    """Hold today's C run of `case` (``live()``, a :class:`Trace`) to its
    recorded trace; `reference()` (the oracle's run) only at record time."""
    fv.hold_at(TARGET, FORMAT, case, live, reference)
