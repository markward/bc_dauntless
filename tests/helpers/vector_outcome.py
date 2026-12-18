"""How a recorded vector's raise is compared: by the exception's type and
its door, never by the rest of its message (C runtime phase 2 hygiene,
Task 5 slices 5V and 5V2; Mark's rulings 2026-12-02).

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

Every stored-error shape is reduced (slice 5V the first two; slice 5V2 the
rest, since the rule covers them all), by :func:`comparable_doc` wherever
it sits:

* the ``["raise", type, message]`` triple (tests/helpers/fire_diff.py
  ``_outcome`` and the tests' own ``_outcome`` helpers);
* the event bus's result row ``["result", label, "raise", type, message]``
  (tests/helpers/event_bus_diff.py), whose tail is that triple;
* a getter record ``["raise", ["type", module, name], message, ...]``
  (tests/fixtures/getter_vectors.json.gz): its message, and its cause's
  when ``[3]`` is a type (``[4]`` the cause's message); a ``name``, the
  context and the flags after them exactly;
* fire_glue's K1 session raise, every string tagged:
  ``[["str", "raised"], ["str", type], ["str", message], [["str", note],
  ...]]``: its message and each note (the engine's);
* effect_drain's ``["raised", type, message, [note, ...]]``: each note (the
  engine's); the type and message are the harness's planted raise, which
  say WHICH delivery raised, so they stay exact;
* the AI walk's errors (tests/helpers/ai_walk_vectors.py, the ai_walk and
  ai_edge vectors): a log's ``["escaped", type, message]``, the
  ``["tuple", type, message]`` argument of a ``_report_script_error`` call,
  a node's ``_activation_error`` / ``_last_script_error`` field holding
  ``["tuple", type, message]``, and the builder scene's ``["mark", "tick",
  "builders", rows]``, whose rows hold ``[type, message]`` (or None) at
  ``[2]``.

An engine LOG line or swallow site label is compared by its TAG (slice
5W; Mark's ruling 2026-12-02, "same rule"): its leading ``[name]``, else
its door, else nothing (:func:`log_tag`); the wording after it is not
compared (the focused tests pin it). :func:`comparable_doc` reduces:

* a swallow row's site label (the C log's TEST-ONLY observer, each
  family's row): ``["swallow", label, type, ...]`` (rock_plan, sensor),
  ``["swallowed", label, type]`` (debris_ghost, hit_present), ``[tick,
  "swallowed", label, type]`` (damage_queue), ``[tick, "swallowed", None,
  label, type, digests]`` (death_schedule) and ``["cond_fail", label,
  type, message]`` (tick_queue); the type and a planted message exactly;
* a captured log held as a tagged string, ``["str", "[name] ..."]``
  (fire_glue's no-fire line): each line by its tag, the line count
  exactly.

The rock probes' logged swallows in the p2 files are reduced by their test
(tests/helpers/p2_damage_scenes.py ``comparable_logs``). Two families stay
exact under the STOP rule (two different lines in one case told apart only
after the tag): the event bus's ``["stderr", text]`` rows (``[events]
broadcast handler %r raised for event type %s``) and the defensive
cloak's ``[cloak] <ship> -> <verb>`` lines (environment_step).

A record whose place alone says it is an error (a test's own
``[type, message]`` answer: :func:`comparable_pair`; a message stored with
no type: :func:`door`) is reduced by its test. Nothing else is touched:
every other value, an ok result, an effect, an event, an RNG digest, a
planted message the harness raised to tell raise points apart (the bus's
handler rows, tick_queue, death_schedule, rock_plan), still compares
exactly. The stored files never change.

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


#: A log line's bracket tag: ``[events]``, ``[native-combat]``.
TAG = re.compile(r"\[[A-Za-z_][A-Za-z0-9_.\-]*\]")


def log_tag(line):
    """A stored engine log line's or swallow site label's tag: its leading
    bracket name (:data:`TAG`), else its :func:`door`, else None. The
    wording after it is not compared."""
    if not isinstance(line, str):
        return None
    m = TAG.match(line)
    return m.group(0) if m else door(line)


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


def comparable_pair(pair):
    """A ``(type name, message)`` pair as compared: ``(type name, door or
    None)``, of the same sequence type. For a record that is an error by
    its place only (its test says so); :func:`comparable_doc` never guesses
    one."""
    return type(pair)((pair[0], door(pair[1])))


#: An AI node's fields that hold the error it swallowed (``["tuple", type,
#: message]``; tests/helpers/ai_walk_vectors.py ``_NODE_FIELDS``).
NODE_ERROR_FIELDS = frozenset(("_activation_error", "_last_script_error"))


def _seq(v) -> bool:
    return isinstance(v, (list, tuple))


def _msg(v) -> bool:
    return v is None or isinstance(v, str)


def _is_type(v) -> bool:
    return (_seq(v) and len(v) == 3 and v[0] == "type"
            and isinstance(v[1], str) and isinstance(v[2], str))


def _is_tagged(v, value=None) -> bool:
    return (_seq(v) and len(v) == 2 and v[0] == "str" and _msg(v[1])
            and (value is None or v[1] == value))


def _is_error_tuple(v) -> bool:
    return (_seq(v) and len(v) == 3 and v[0] == "tuple"
            and isinstance(v[1], str) and _msg(v[2]))


def _with(v, at, new):
    out = list(v)
    out[at] = new
    return type(v)(out)


#: A swallow row's heads (the swallow observer's row in each family).
SWALLOW_HEADS = frozenset(("swallow", "swallowed", "cond_fail"))


def _swallow_label_at(doc):
    """The index of a swallow row's site label (a str, followed by the
    exception type's name or None), or None when `doc` is no swallow row:
    ``[head, label, type, ...]``, ``[tick, "swallowed", label, type]`` or
    ``[tick, "swallowed", None, label, type, digests]``."""
    n = len(doc)
    if n >= 3 and isinstance(doc[0], str) and doc[0] in SWALLOW_HEADS:
        at = 1
    elif n == 4 and isinstance(doc[0], int) and doc[1] == "swallowed":
        at = 2
    elif (n == 6 and isinstance(doc[0], int) and doc[1] == "swallowed"
          and doc[2] is None):
        at = 3
    else:
        return None
    return at if isinstance(doc[at], str) and _msg(doc[at + 1]) else None


def _is_captured_log(doc) -> bool:
    return (_is_tagged(doc) and isinstance(doc[1], str)
            and TAG.match(doc[1]) is not None)


def _reduced(doc):
    """`doc` reduced as one stored-error record, swallow row or captured
    log, or None when it is not one (its parts are then walked by
    :func:`comparable_doc`)."""
    if _is_raise(doc):
        return comparable(doc)
    n = len(doc)
    head = doc[0] if n else None
    at = _swallow_label_at(doc)
    if at is not None:
        return _with(doc, at, log_tag(doc[at]))
    if _is_captured_log(doc):
        return type(doc)(("str", [log_tag(x) for x in doc[1].split("\n")]))
    if n == 5 and head == "result" and _is_raise(doc[2:]):
        return type(doc)(list(doc[:2]) + list(comparable(doc[2:])))
    if n >= 3 and head == "raise" and _is_type(doc[1]) and _msg(doc[2]):
        out = _with(doc, 2, door(doc[2]))
        if n >= 5 and _is_type(doc[3]) and _msg(doc[4]):
            out = _with(out, 4, door(doc[4]))
        return out
    if (n == 4 and _is_tagged(doc[0], "raised") and _is_tagged(doc[1])
            and _is_tagged(doc[2]) and _seq(doc[3])
            and all(_is_tagged(x) for x in doc[3])):
        return type(doc)((doc[0], doc[1],
                          type(doc[2])(("str", door(doc[2][1]))),
                          type(doc[3])(type(x)(("str", door(x[1])))
                                       for x in doc[3])))
    if (n == 4 and head == "raised" and isinstance(doc[1], str)
            and _msg(doc[2]) and _seq(doc[3])
            and all(isinstance(x, str) for x in doc[3])):
        return _with(doc, 3, type(doc[3])(door(x) for x in doc[3]))
    if n == 3 and head == "escaped" and isinstance(doc[1], str) \
            and _msg(doc[2]):
        return _with(doc, 2, door(doc[2]))
    if (n >= 4 and head == "call" and doc[1] == "_report_script_error"
            and _is_error_tuple(doc[3])):
        return _with(doc, 3, _with(doc[3], 2, door(doc[3][2])))
    if n == 4 and head == "mark" and doc[1] == "tick" \
            and doc[2] == "builders" and _seq(doc[3]):
        return _with(doc, 3, type(doc[3])(
            _with(row, 2, comparable_pair(row[2]))
            if _seq(row) and len(row) > 2 and _seq(row[2])
            and len(row[2]) == 2 else row
            for row in doc[3]))
    return None


def comparable_doc(doc):
    """`doc` (a canonical vector case, or today's run made canonical) with
    every stored-error record in it reduced (the module docstring lists the
    shapes): its message, by :func:`door`. A new value; `doc` is not
    changed."""
    if isinstance(doc, dict):
        return {k: (_with(v, 2, door(v[2]))
                    if k in NODE_ERROR_FIELDS and _is_error_tuple(v)
                    else comparable_doc(v))
                for k, v in doc.items()}
    if _seq(doc):
        got = _reduced(doc)
        if got is not None:
            return got
        return type(doc)(comparable_doc(v) for v in doc)
    return doc
