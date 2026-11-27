"""One frame of the PRODUCTION collision stage over given objects (T20 slice
20-J, decision J-3 (i): the tests of the deleted Python pair loop,
``collisions.resolve_collisions`` / ``_respond_pair``, re-anchored).

``collisions.tick_collisions(dt, ship_instances)`` walks every registered
set's collidables (native_collisions THE ROSTER: ships, rocks, planets with
GetRadius() > 0, then the live debris chunks), so the objects must be in a
set the set manager holds:

* :func:`register` -- put `objs` into ONE fresh set registered with the
  manager, in argument order (the roster order, so the pairs are met as
  ``resolve_collisions(objs)`` met them); returns the set;
* :func:`collide` -- :func:`register`, then one frame; the frame's hits,
  ``[(a, b, contact, v_rel)]`` per impact, as ``resolve_collisions``
  returned. ``dt`` defaults to 0.0, ``resolve_collisions``' default: no
  grind (a grind needs dt > 0) and the overlay step a no-op (x + v * 0);
* :func:`forget_sets` -- every registered set out of the manager (the
  objects are kept): the per-test reset keeps the manager's sets by design,
  so a test that registers one removes it.

A pair the native step cannot decide is a counted refusal, never a Python
answer (native_collisions.counts()). A refusal also returns no hit, so
every frame here FAILS on any refusal the stage counts -- a pair
(``asks``), a body the snapshot could not take (``python_frames``), a
roster entry with no row (``refusals()["no_row"]``) or a set left out of the
frames table (``frame_skips()``) -- unless the caller passes
``refusals=True``: "no contact" must never be a refusal in disguise.
"""
from __future__ import annotations

import itertools

import App

_names = itertools.count()


def register(*objs, name=None):
    pSet = App.SetClass_Create()
    name = name or "CollisionStage%d" % next(_names)
    App.g_kSetManager.AddSet(pSet, name)
    for i, o in enumerate(objs):
        pSet.AddObjectToSet(o, "%s-%d" % (name, i))
    return pSet


def collide(*objs, dt=0.0, ship_instances=None, refusals=False):
    register(*objs)
    return frame(dt, ship_instances, refusals)


def frame(dt=0.0, ship_instances=None, refusals=False):
    """One more frame over whatever is registered."""
    from engine.appc import collisions, native_collisions
    before = _refusal_state(native_collisions)
    hits = collisions.tick_collisions(dt, ship_instances=ship_instances)
    after = _refusal_state(native_collisions)
    if not refusals:
        assert after == before, (
            "the collision stage refused: %r -> %r (%r)"
            % (before, after, native_collisions.counts()["ask_reasons"]))
    return hits


def _refusal_state(native_collisions):
    """Every refusal the stage counts: pairs, snapshot frames, row-less
    roster entries, sets left out of the frames table."""
    c = native_collisions.counts()
    return (c["asks"], c["python_frames"],
            native_collisions.refusals()["no_row"],
            native_collisions.frame_skips())


def forget_sets():
    App.g_kSetManager._sets.clear()
