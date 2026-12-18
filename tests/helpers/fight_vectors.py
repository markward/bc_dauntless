"""The two-arm fights' recorded vectors (C runtime phase 2 hygiene, Task 2
slice 2.3; plan docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md).

The kernel differentials fought each scene twice, the reference arm (the
kernels' frozen oracles, tests/helpers/oracle_k*.py, and the frozen Python
damage path, oracle_apply_hit.py: both deleted since; posed scenes the frozen
articulation step too) and the native arm, and compared them tick by tick.
The reference arm's fights were recorded here while it still agreed with
the C (tests/helpers/contract_vectors.py ``oracle_case``), so each test now
fights only the native arm and holds it to the recording.

One file per fight family, ``tests/fixtures/fight_<family>_vectors.json.gz``
(format ``fight_<family>/1``), one case per scene a test fought. A case is
what the deleted comparison compared, made canonical (floats by hex, tuples
as lists, objects by the scene's own labels) and laid out by tick
(:class:`Trace`): ``{"ticks": {"<tick>": {<stream>: ...}}, "totals":
{...}}``, the tick zero-padded to five digits (:func:`tick_key`), so a
difference is found at its earliest tick, before any total.
Each tick holds that tick's per-tick record (``row``) and the rows each
ordered log took at that tick, in order, so a difference names its tick.
The presentation calls are held as the comparison held them
(k3_fight.compare_calls): the game-state calls in order, each tick's
presentation as a sorted multiset, shielded contacts and K2 rests left out.

Size (Ruling H-11): a family whose file would pass 1 MB in full stores, of
each case, every tick as the sha256 of its canonical text except the first,
the last and every 60th, which stay in full (:data:`DIGESTS`); a failure
still names its tick.

REPLAY ONLY once the reference arm is gone: a recording run then raises (a
re-record needs Mark's consent). A TEST helper; our design throughout.
"""
from __future__ import annotations

import hashlib

from tests.helpers import contract_vectors as cv

#: Of a digested case, every this-many-th tick is stored in full (with the
#: first and the last).
FULL_EVERY = 60

#: The families stored as per-tick digests (their full rows would pass
#: 1 MB); every other family is stored in full.
DIGESTS = frozenset({"articulation", "k0", "k3", "posed"})


def path(family: str):
    """``tests/fixtures/fight_<family>_vectors.json.gz``."""
    return cv.path("fight_%s_vectors.json.gz" % family)


def fmt(family: str) -> str:
    return "fight_%s/1" % family


def canonical(value):
    """`value` as plain JSON values: floats ``["f", hex]``, tuples (and
    tuple subclasses) as lists, dict keys as strings (``repr`` of a non-
    string key), sets as sorted lists. Any other object raises: a trace
    holds labels, never objects."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return ["f", value.hex()]
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if isinstance(value, dict):
        return {(k if isinstance(k, str) else repr(k)): canonical(v)
                for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((canonical(v) for v in value), key=cv.dumps)
    raise TypeError("fight_vectors: no canonical form for %s"
                    % type(value).__name__)


def sha(value) -> str:
    """The sha256 of canonical `value`'s text."""
    return hashlib.sha256(cv.dumps(value).encode()).hexdigest()


class Trace:
    """One arm's fight, laid out by tick (see the module docstring)."""

    def __init__(self):
        self._ticks = {}
        self._end = {}

    def _at(self, tick):
        return self._ticks.setdefault(int(tick), {})

    def per_tick(self, name, rows, first=1):
        """`rows[i]` is tick ``first + i``'s record under `name`; the count
        is kept too (``totals/<name>_ticks``)."""
        for i, row in enumerate(rows):
            self._at(first + i)[name] = row
        self._end["%s_ticks" % name] = len(rows)

    def by_tick(self, name, mapping):
        """``{tick: value}`` under `name`, each at its tick."""
        for tick, value in mapping.items():
            self._at(tick)[name] = value

    def stream(self, name, rows, tick_index):
        """An ordered log whose row ``r`` was taken at tick
        ``r[tick_index]`` (or ``tick_index(r)``, a callable): each tick
        holds its rows in order. The ticks never go back (a log appended as
        the fight runs); the row count is kept too
        (``totals/<name>_rows``)."""
        tick_of = (tick_index if callable(tick_index)
                   else (lambda r, i=tick_index: r[i]))
        last = None
        for row in rows:
            tick = tick_of(row)
            if last is not None and tick < last:
                raise AssertionError("%s goes back from tick %r to %r"
                                     % (name, last, tick))
            last = tick
            self._at(tick).setdefault(name, []).append(row)
        self._end["%s_rows" % name] = len(rows)

    def calls(self, calls):
        """The presentation-call log as k3_fight.compare_calls compares it:
        ``calls`` the game-state calls (by tick, in order), ``shown`` each
        tick's presentation as a sorted multiset."""
        from tests.helpers.k3_fight import RestRow, split_calls
        ordered, shown = split_calls(
            [c for c in calls if not isinstance(c, RestRow)])
        self.stream("calls", ordered, 1)
        self.by_tick("shown", shown)

    def at_end(self, name, value):
        """A value compared once, after the fight."""
        self._end[name] = value

    def doc(self):
        """The canonical document, every tick in full."""
        return canonical({"ticks": {tick_key(t): self._ticks[t]
                                    for t in sorted(self._ticks)},
                          "totals": self._end})


def tick_key(tick) -> str:
    """A tick's key in a case: zero-padded, so a case's ticks sort (and a
    difference is found) in tick order."""
    return "%05d" % int(tick)


def digest(doc) -> dict:
    """`doc` with every tick but the first, the last and every
    :data:`FULL_EVERY`-th as ``{"sha256": ...}`` of its canonical text."""
    ticks = doc["ticks"]
    keys = sorted(ticks, key=int)
    keep = {keys[0], keys[-1]} if keys else set()
    out = {}
    for k in keys:
        if k in keep or int(k) % FULL_EVERY == 0:
            out[k] = ticks[k]
        else:
            out[k] = {"sha256": sha(ticks[k])}
    return {"ticks": out, "totals": doc["totals"]}


def hold(family: str, case: str, live, reference=None) -> None:
    """Hold today's native fight of `case` to its recorded trace.

    `live()`: the native arm's :class:`Trace`. `reference()`: the
    reference arm's, passed only while the reference arm exists (record
    time: both run, the reference first, and a difference anywhere in the
    full traces is a :class:`contract_vectors.VectorStop` naming its first
    place, before any digest). Replay: the native trace, digested if the
    family is (:data:`DIGESTS`), must equal the stored case."""
    hold_at(path(family), fmt(family), case, live, reference,
            digested=family in DIGESTS)


def hold_at(target, fmt_: str, case: str, live, reference=None,
            digested: bool = False) -> None:
    """:func:`hold` into any per-case file `target` of format `fmt_` (a
    file laid out by :class:`Trace` that is not a fight family's), each
    case stored through :func:`digest` when `digested`."""
    shape = digest if digested else (lambda d: d)
    full = {}

    def frozen():
        full["ref"] = reference().doc()
        return shape(full["ref"])

    def native():
        doc = live().doc()
        if "ref" in full and cv.dumps(doc) != cv.dumps(full["ref"]):
            where, a, b = cv.first_difference(full["ref"], doc) or (
                "<text>", "?", "?")
            raise cv.VectorStop(
                "%s case %s: the reference arm and today's C disagree at "
                "%s:\n  reference: %s\n  C:         %s"
                % (target.name, case, where, repr(a)[:3000],
                   repr(b)[:3000]))
        return shape(doc)

    cv.oracle_case(target, case, fmt_, native,
                   None if reference is None else frozen)
