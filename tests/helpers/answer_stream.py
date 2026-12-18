"""A deleted oracle's answers, recorded as one stream per test (C runtime
phase 2 hygiene, Task 2 slice 2.11; plan docs/superpowers/plans/2026-11-27-
c-runtime-p2-hygiene.md).

The getter, class-fact, SDK-route and torpedo-visual oracles (the frozen
Python bodies tests/helpers/oracle_app_getters.py, oracle_slot_getters.py,
oracle_class_facts.py, method_flag_oracle.py, oracle_globals.py,
oracle_host_walks.py, oracle_sdk_routes.py and oracle_torpedo_visual.py)
were the reference their tests compared the C with: each answer of the
oracle was asked in the test's own order, between C calls. Those answers
are recorded here, one :class:`beam_vectors.Wants` stream per test
(case ``<node id>/<suffix>``), in the families ``getter``,
``class_fact``, ``sdk_route`` and ``torpedo_visual``
(tests/fixtures/<family>_vectors.json.gz).

Why not tests/helpers/mount_answers.py (2.9): its stream and labels are
the mount's; these answers are OUTCOMES (a value or an exception, with
types, float bit patterns and messages), so a stream stores the canonical
form :func:`canon` makes of one, and :func:`hold` compares today's C
outcome, made canonical the same way, with the recorded one.

A test module installs :func:`stream` as an autouse fixture. Each answer is
labelled with its place in the stream and the question asked, so a replay
that asks another question, or in another order, fails. Nothing a
process's history decides is recorded: an object's address is scrubbed
from every string, the game root is ``<game>``, and a test names any other
history-made value (a handle, an object id) through `subst` / `ids`.

REPLAY ONLY once an oracle is gone: a recording run raises (a re-record
needs Mark's consent). A TEST helper; our design throughout.
"""
from __future__ import annotations

import re
import struct

from tests.helpers import beam_vectors as bv
from tests.helpers import contract_vectors as cv
from tests.helpers import vector_outcome

_STACK: list = []

_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")


def stream(request, family: str, suffix: str):
    """The autouse fixture's body: this test's stream (case ``<node
    id>/<suffix>``), closed at teardown only if the test passed
    (:func:`contract_vectors.stream`: a failed test gives one report, not a
    FAILED and an ERROR; a skipped or xfailed one's stored case is not
    checked)."""
    yield from cv.stream(request, _STACK,
                         bv.Wants(family, case=cv.node_case(suffix)))


def _top():
    if not _STACK:
        raise AssertionError("answer_stream: no stream open (install "
                             "answer_stream.stream as an autouse fixture)")
    return _STACK[-1]


def recording() -> bool:
    """Whether the open stream records (its oracle is live)."""
    return _top().recording


def want(label: str, fn=None, subst=(), ids=None):
    """The next recorded answer, canonical (:func:`canon`), labelled with
    its place and `label`. Recording, `fn()` (the oracle's answer) is made
    canonical and stored; replay, `fn` is never called."""
    w = _top()
    name = "%d %s" % (len(w.log), label)
    return w(name, None if fn is None
             else (lambda: canon(fn(), subst=subst, ids=ids)))


def hold(label: str, got, fn=None, subst=(), ids=None, where=None,
         compare=None):
    """Today's C outcome `got` held to the recorded answer (:func:`want`):
    both canonical, equal as compared (:func:`comparable`; then the test's
    own `compare`, for an error its place alone names, on both sides).
    Returns the recorded answer."""
    expected = want(label, fn, subst=subst, ids=ids)
    actual = canon(got, subst=subst, ids=ids)
    a, e = comparable(actual), comparable(expected)
    if compare is not None:
        a, e = compare(a), compare(e)
    assert a == e, ("%s (%r):\n  C:        %r\n  recorded: %r"
                    % (label, where, actual, expected))
    return expected


def comparable(answer):
    """A canonical answer as a replay compares it: a stored error by its
    type and door (tests/helpers/vector_outcome.py ``comparable_doc``)."""
    return vector_outcome.comparable_doc(answer)


def same(got, expected, subst=(), ids=None) -> bool:
    """Whether today's outcome `got` (made canonical here) is the recorded
    answer `expected` as compared (:func:`comparable`)."""
    return comparable(canon(got, subst=subst, ids=ids)) == comparable(
        expected)


def plain(v):
    """A recorded answer of plain values back to them (:func:`canon`'s
    inverse for a dict, a list, a bool and a float; a str, an int and None
    are themselves; any other tagged tuple stays as recorded)."""
    if isinstance(v, tuple):
        if v and v[0] == "dict":
            return {plain(k): plain(e) for k, e in v[1:]}
        if v and v[0] == "list":
            return [plain(e) for e in v[1:]]
        if len(v) == 2 and v[0] == "bool":
            return bool(v[1])
        if len(v) == 3 and v[0] == "float":
            return struct.unpack("<d", bytes.fromhex(v[2]))[0]
        return tuple(plain(e) for e in v)
    return v


def _game_root():
    try:
        from engine import paths
        return str(paths.game_root())
    except Exception:  # noqa: BLE001 - no root configured: nothing to name
        return None


def _text(s: str, subst) -> str:
    s = _ADDRESS.sub(" at 0x?", s)
    for old, new in subst:
        s = s.replace(old, new)
    root = _game_root()
    if root:
        s = s.replace(root, "<game>")
    return s


def canon(v, subst=(), ids=None):
    """`v` as the stream stores it, comparable after the round trip
    (nested tuples of str / int / None): a bool ``("bool", 0|1)``, an int
    subclass ``("int", qualname, value)``, a float ``("float", hex, bits)``
    (the bits keep a NaN's sign), bytes ``("bytes", hex)``, a class
    ``("type", module, qualname)``, a list ``("list", ...)``, a dict
    ``("dict", (k, v), ...)`` in its order, a set sorted. A string has
    every ``" at 0x..."`` address scrubbed, each `subst` (old, new) pair
    applied and the game root named ``<game>``. `ids` maps an int a
    process's history made (an object id, a handle) to its label. Any other
    object raises: a stream holds outcomes, never objects."""
    def c(x):
        if x is None:
            return None
        if isinstance(x, bool):
            return ("bool", int(x))
        if isinstance(x, int):
            if ids and type(x) is int and x in ids:
                return ("id", ids[x])
            if type(x) is int:
                return x
            return ("int", type(x).__qualname__, int(x))
        if isinstance(x, str):
            return _text(str(x), subst)
        if isinstance(x, float):
            return ("float", float(x).hex(),
                    struct.pack("<d", x).hex())
        if isinstance(x, bytes):
            return ("bytes", x.hex())
        if isinstance(x, type):
            return ("type", x.__module__, x.__qualname__)
        if isinstance(x, tuple):
            out = tuple(c(e) for e in x)
            if len(out) == 2 and out[0] == "f" and isinstance(out[1], str):
                raise TypeError("answer_stream: (\"f\", str) reads back as a "
                                "float; tag it")
            return out
        if isinstance(x, list):
            return ("list",) + tuple(c(e) for e in x)
        if isinstance(x, dict):
            return ("dict",) + tuple((c(k), c(e)) for k, e in x.items())
        if isinstance(x, (set, frozenset)):
            return ("set",) + tuple(sorted((c(e) for e in x), key=repr))
        raise TypeError("answer_stream: no canonical form for %s"
                        % type(x).__qualname__)
    return c(v)
