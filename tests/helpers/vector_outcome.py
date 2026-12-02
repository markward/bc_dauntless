"""How a recorded vector's raise is compared: by the exception's type and
its door, never by the rest of its message (C runtime phase 2 hygiene,
Task 5 slice 5V; Mark's ruling 2026-12-02).

The recorded vectors pin numeric results, call order and WHICH call raises.
A raise is stored with its full message, but wording is not behaviour (the
message tests pin wording), so a replay reduces both sides, at compare
time only, to ``("raise", type name, door or None)``:

* the **door** is the text before the first ``": "`` (the whole message
  when it has none) when that text is a dotted identifier, optionally with
  a call suffix: ``PhaserSystem._add_target``, ``App.register(ET_FOO)``,
  ``Owner.m0`` (:data:`DOOR`);
* any other message (Python's own ``'NoneType' object has no attribute
  ...``, ``cannot convert ...``, a ``KeyError``'s ``'key'``) compares by
  type only.

Two stored forms are raise outcomes (the census of slice 5V): the
``["raise", type, message]`` triple (tests/helpers/fire_diff.py
``_outcome`` and the tests' own ``_outcome`` helpers) and the event bus's
result row ``["result", label, "raise", type, message]``
(tests/helpers/event_bus_diff.py), whose tail is that triple. Nothing else
is touched: every other value, an ok result, an effect, an event, an RNG
digest, still compares exactly. The stored files never change.

A TEST helper; our design throughout.
"""
from __future__ import annotations

import re

#: A door: a dotted identifier, optionally followed by one call suffix
#: whose parentheses hold no parentheses (``register(ET_FOO)``,
#: ``Update()``). Matched against the WHOLE text before the first ``": "``.
DOOR = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
                  r"(?:\([^()]*\))?")


def door(message):
    """`message`'s door (:data:`DOOR`), or None (no message, or one that
    does not start with a door)."""
    if not isinstance(message, str):
        return None
    head = message.split(": ", 1)[0]
    return head if DOOR.fullmatch(head) else None


def _is_raise(outcome) -> bool:
    return (isinstance(outcome, (list, tuple)) and len(outcome) == 3
            and outcome[0] == "raise" and isinstance(outcome[1], str)
            and (outcome[2] is None or isinstance(outcome[2], str)))


def comparable(outcome):
    """A raise outcome ``("raise", type name, message)`` as compared:
    ``("raise", type name, door or None)``, of the same sequence type.
    Anything else is returned unchanged."""
    if not _is_raise(outcome):
        return outcome
    return type(outcome)(("raise", outcome[1], door(outcome[2])))


def comparable_doc(doc):
    """`doc` (a canonical vector case, or today's run made canonical) with
    every raise outcome in it reduced by :func:`comparable`: a raise triple
    anywhere, and the tail of an event bus result row. A new value; `doc`
    is not changed."""
    if isinstance(doc, dict):
        return {k: comparable_doc(v) for k, v in doc.items()}
    if isinstance(doc, (list, tuple)):
        if _is_raise(doc):
            return comparable(doc)
        if (len(doc) == 5 and doc[0] == "result"
                and _is_raise(doc[2:])):
            return type(doc)(list(doc[:2]) + list(comparable(doc[2:])))
        return type(doc)(comparable_doc(v) for v in doc)
    return doc
