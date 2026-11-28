"""The event bus's recorded vectors (C runtime phase 2 hygiene, Task 2
slice 2.2; plan docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md).

The Stage 4d differential (tests/unit/test_event_bus_differential.py)
compared the frozen Python bus (tests/helpers/event_bus_oracle.py) with the
C bus on the traces tests/helpers/event_bus_diff.py takes. Its answers were
recorded here while they still agreed with the C
(tests/helpers/contract_vectors.py ``oracle_case``; recorded at 7d710b349,
the recording commit 83bc0a548), and then it was deleted. ONE file,
``tests/fixtures/event_bus_vectors.json.gz`` (``event_bus/1``):

* ``fuzz/<seed>``: the trace of fuzz seed `seed`, for the 300 seeds of
  :data:`SEEDS` (the differential's default count; its 10,000-seed exit bar
  was a one-off run, never the test's);
* ``case/<name>``: the trace of every named case (``event_bus_diff.CASES``,
  the two deep cases included);
* ``depth/nested_post``: the most AddEvents that nest at the interpreter's
  default recursion limit (the C must equal it);
* ``depth/chain/<kind>``: the oracle's longest instance chain under a fixed
  headroom (the C must be within a factor of two of it: the bus's C hops
  are not the oracle's Python frames).

A trace is stored in full (300 seeds and the cases are ~0.45 MB): every
row, made canonical by :func:`canonical` (tuples as lists, floats by hex,
dict keys as strings) with one normalisation, a traceback's
``File "<path>", line <n>, in <fn>`` read as ``File "<path from the
project root>", in <fn>``, so a vector holds no checkout path and no
line number of the harness (both arms ran the same harness file, so the
differential never compared them as the bus's).

REPLAY ONLY: with the oracle deleted there is no reference, so a recording
run raises (a re-record needs Mark's consent). A TEST helper; our design
throughout.
"""
from __future__ import annotations

import re
from pathlib import Path

from tests.helpers import contract_vectors as cv
from tests.helpers import event_bus_diff as diff

EVENT_BUS = cv.path("event_bus_vectors.json.gz")
FMT = "event_bus/1"

#: The fuzz seeds recorded (fixed: the differential's default 300).
SEEDS = range(0, 300)

#: Of :data:`SEEDS`, the ones the forced type-tag failure test replays.
TAG_FAIL_SEEDS = range(0, 100)

#: The two chain kinds whose depth class is held (``depth/chain/<kind>``).
CHAIN_KINDS = ("call-next", "unresolvable")

_ROOT = str(Path(__file__).resolve().parents[2]) + "/"
_FRAME = re.compile(r'File "([^"]*)", line \d+, in ')


def _frame(m):
    path = m.group(1)
    if path.startswith(_ROOT):
        path = path[len(_ROOT):]
    return 'File "%s", in ' % path


def canonical(value):
    """`value` (a trace, a row, a number) as plain JSON values: floats
    ``["f", hex]``, tuples as lists, dict keys as strings, a traceback
    frame line without its checkout path or line number."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _FRAME.sub(_frame, value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return ["f", value.hex()]
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if isinstance(value, dict):
        return {str(k): canonical(v) for k, v in value.items()}
    raise TypeError("event_bus_vectors: no canonical form for %s"
                    % type(value).__name__)


def seed_case(seed) -> str:
    return "fuzz/%d" % seed


def named_case(name) -> str:
    return "case/%s" % name


def chain_case(kind) -> str:
    return "depth/chain/%s" % kind


NESTED_POST = "depth/nested_post"


def case_names() -> set:
    """Every case the file holds: the seeds, the named cases, the depths."""
    return ({seed_case(s) for s in SEEDS}
            | {named_case(n) for n in diff.CASES}
            | {chain_case(k) for k in CHAIN_KINDS} | {NESTED_POST})


def _hold(name, live, reference):
    cv.oracle_case(EVENT_BUS, name, FMT, lambda: canonical(live()),
                   None if reference is None else
                   (lambda: canonical(reference())))


def hold_seed(seed, reference=None) -> None:
    """Today's trace of fuzz seed `seed` held to ``fuzz/<seed>``.
    `reference` (record time only): the frozen oracle's trace thunk."""
    _hold(seed_case(seed), lambda: diff.run(seed, "live"), reference)


def hold_case(name, reference=None) -> None:
    """Today's trace of named case `name` held to ``case/<name>``."""
    _hold(named_case(name), lambda: diff.run_case(name, "live"), reference)


def hold_value(name, value, reference=None) -> None:
    """Today's `value` held to case `name`."""
    _hold(name, lambda: value, reference)


def oracle_value(name, reference=None):
    """The ORACLE's answer for case `name` (rule (b), a want the C is held
    to by a test's own comparison, not by equality): at record time
    (:data:`contract_vectors.RECORD_ENV` names the file) `reference()` is
    recorded and returned; else the stored value. Recording with no
    `reference` raises: replay only."""
    if cv.recording(EVENT_BUS):
        if reference is None:
            raise AssertionError(
                "REPLAY ONLY: a re-record needs Mark's consent (%s, case %s)"
                % (EVENT_BUS.name, name))
        if EVENT_BUS.is_file():
            held = cv.load_cases(EVENT_BUS)["format"]
            cv._CASES.pop(str(EVENT_BUS), None)
            if held != FMT:
                raise AssertionError("%s holds format %r, not %r"
                                     % (EVENT_BUS.name, held, FMT))
        ref = canonical(reference())
        raw = cv.raw_floats(ref)
        if raw:
            raise AssertionError("%s case %s: a raw float at %s"
                                 % (EVENT_BUS.name, name, ", ".join(raw)))
        cv.record_case(EVENT_BUS, name, ref, FMT)
        return ref
    doc = cv.load_cases(EVENT_BUS)
    if doc["format"] != FMT:
        raise AssertionError("%s holds format %r, not %r"
                             % (EVENT_BUS.name, doc["format"], FMT))
    if name not in doc["cases"]:
        raise AssertionError("%s has no case %r" % (EVENT_BUS.name, name))
    return doc["cases"][name]
