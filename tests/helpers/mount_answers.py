"""The deleted Python mount's answers, recorded (C runtime phase 2 hygiene,
Task 2 slice 2.9; plan docs/superpowers/plans/2026-11-27-c-runtime-p2-
hygiene.md).

The mount (``subsystems.subsystem_world_position`` and its helpers) and the
target-offset transform (``target_offset_world``, ``body_point_world``) are
C: THE MOUNT (native/src/host/weapons_native.h) and weapon_geometry.cc. The
deleted Python bodies were frozen in tests/helpers/oracle_subsystem_mount.py
(deleted in slice 2.9) and the tests compared the C with them. Their
answers to each test's questions were recorded (at bb7b0bd9b) in
``tests/fixtures/subsystem_mount_vectors.json.gz`` (family
``subsystem_mount`` of tests/helpers/beam_vectors.py), one case per test: a
:class:`beam_vectors.Wants` stream, each answer labelled with the question
asked (the kind, and the subsystem's and the ship's names), so a replay
that asks another question, or asks in another order, fails.

A test module installs :func:`answers` as an autouse fixture; each function
below is then the next recorded answer of the running test's case (a
TGPoint3). Its arguments name the question (the label); the point a
question was asked about is the test's own, in the same order as recorded.
The C answer is held to it by the test's own assertion.

REPLAY ONLY: a recording run raises (a re-record needs Mark's consent). A
TEST helper; our design throughout.
"""
from __future__ import annotations

from tests.helpers import beam_vectors as bv

#: target_offset_world's own resolution of the mount (the frozen
#: ``_RESOLVE``), as opposed to a mount given (a subsystem, or None).
RESOLVE = "resolve"

_STACK: list = []


def answers(request):
    """The autouse fixture's body: this test's stream, closed at teardown
    unless the test failed already (one report, not a FAILED and an
    ERROR)."""
    _STACK.append(bv.Wants("subsystem_mount", case=_case()))
    failed = request.session.testsfailed
    try:
        yield _STACK[-1]
    finally:
        wants = _STACK.pop()
        if request.session.testsfailed == failed:
            wants.close()


def _case() -> str:
    """This test's case: its node id (file and test, parameters included)
    then ``/mount``. Not :func:`beam_vectors.case_name`, whose per-test
    count the test's own streams number their cases by."""
    import os
    node = os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0]
    if not node:
        raise AssertionError("mount_answers outside a pytest test")
    return "%s/mount" % node.split("/")[-1]


def _name(obj) -> str:
    if obj is None or obj is RESOLVE:
        return str(obj)
    if hasattr(obj, "GetName"):
        return str(obj.GetName())
    return "<%s>" % type(obj).__name__


def _ask(label):
    if not _STACK:
        raise AssertionError("mount_answers: no stream open (install "
                             "mount_answers.answers as an autouse fixture)")
    return _STACK[-1](label)


def mount(sub, ship):
    """The deleted ``_subsystem_world_position(sub, ship)`` (unmemoised)."""
    return _ask("mount %s on %s" % (_name(sub), _name(ship)))


def world(sub, ship=None):
    """The deleted ``subsystem_world_position(sub, ship)`` (memoised inside
    a step_memo block, as it was)."""
    return _ask("world %s on %s" % (_name(sub), _name(ship)))


def at_pose(sub, ship):
    """The deleted ``subsystem_position_at_pose(sub, ship, loc, rot)``."""
    return _ask("at %s on %s" % (_name(sub), _name(ship)))


def offset(target, mount_sub=RESOLVE):
    """The deleted ``target_offset_world(target, point, mount_sub)``
    (RESOLVE: its own resolution of the mount)."""
    return _ask("offset %s by %s" % (_name(target), _name(mount_sub)))


def body(target):
    """The deleted ``body_point_world(target, point)``."""
    return _ask("body %s" % _name(target))
