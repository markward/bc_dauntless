"""A case the native collision step cannot decide is a COUNTED REFUSAL
(C runtime phase 2 Task 20, slice 20-J; spec §10 ruling 23 "Delete it").

There is no Python collision fallback and no ASK path any more:

* a PAIR the geometry twins cannot decide (a twin's std::invalid_argument,
  a row dropped mid-step, a NaN inverse-mass sum, a zero shield-splash
  reach, a mover with no transform) is skipped with nothing written --
  every refusal site precedes the pair's first write -- and counted by
  reason in C. ``native_collisions.counts()`` keeps its key set (Ruling
  T20-23, decision J-4 (a)): ``asks`` is the pairs refused, ``ask_reasons``
  the same by reason. One stderr line per reason. The refused pair takes
  the same step of the walk as a skipped one, so every other pair is met
  in the same order (CC-5);
* a BODY the snapshot cannot take is left out of its frame (decision J-6;
  like a roster entry with no row): it meets nothing that frame, the rest
  of the set still collides. ``python_frames`` counts the frames that left
  one out. One stderr line per reason.

The duck scene is the retired ``collision_vectors[ask]`` case's (Ruling
T20-23: the case is retired, consented; the behaviour vector is
``p2_collision_behaviour``): a ship whose shield generator the mirror
cannot name, met by a rock.
"""
from __future__ import annotations

import gc
import sys
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import collision_state, collisions, debris_chunk
from engine.appc import native_collisions as nco
from engine.appc import native_combat as nc
from tests.helpers import collision_diff as cd
from tests.helpers import ship_members

DT = cd.DT
#: The twin's own message for the duck's shields (combat geometry).
DUCK_WHY = "combat geometry: _shield_subsystem -- answer in Python"
NAN_WHY = "inv_sum is NaN (_ke_damage asserts)"
SPLASH_WHY = "SHIELD_SPLASH_REACH_PER_RADIUS is 0"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    # The log-once keys this file's lines use start empty (a reason logged
    # by an earlier test file must not hide this file's line).
    monkeypatch.setattr(nco, "_logged", set())
    App.g_kSetManager._sets.clear()
    debris_chunk.clear(False)
    nco.reset_counts()
    yield
    _h.cxx_set_fault(None)
    _h.combat_coll_end()
    debris_chunk.clear(False)
    App.g_kSetManager._sets.clear()
    nco.reset_counts()


def _duck(s, name, pos, vel=(0.0, 0.0, 0.0)):
    d = cd._v_ship(s, name, pos, vel, radius=2.0)
    ship_members.put(d, _shield_subsystem=cd._VDuckShields())
    return d


def _observe(monkeypatch):
    seen = []
    monkeypatch.setattr(nco, "_damage_observer",
                        lambda args, kw: seen.append(args[0]))
    return seen


def _run(objs, frames, seen=None):
    """`frames` frames of the production stage: the scripted motion, then
    collisions.tick_collisions. Each frame's hits as (a, b) pairs, and the
    damaged ships per frame when `seen` is the observer's list."""
    beat = cd._v_drive(objs)
    out, damaged = [], []
    for f in range(frames):
        beat(f)
        if seen is not None:
            del seen[:]
        out.append([(h[0], h[1]) for h in
                    collisions.tick_collisions(DT)])
        if seen is not None:
            damaged.append(list(seen))
    return out, damaged


def _lines(err, text):
    return [ln for ln in err.splitlines() if text in ln]


# ── The pair refusal ───────────────────────────────────────────────────────

def test_the_duck_pair_is_refused_and_the_other_pairs_still_impact(
        monkeypatch, capsys):
    s = cd._v_set("Refusals")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    duck = _duck(s, "Duck", (0.0, 20.0, 0.0))
    rock = cd._v_rock(s, "Rock", (2.4, 20.0, 0.0), (-3.0, 0.0, 0.0))
    c = cd._v_ship(s, "C", (0.0, 40.0, 0.0), (0.0, 2.0, 0.0))
    d = cd._v_ship(s, "D", (0.0, 43.1, 0.0), (0.0, -2.0, 0.0))
    seen = _observe(monkeypatch)
    capsys.readouterr()
    hits, damaged = _run([a, b, duck, rock, c, d], 30, seen)
    counts = nco.counts()
    # Every frame met the duck pair, and refused it.
    assert counts["asks"] == 30
    assert counts["ask_reasons"] == {DUCK_WHY: 30}
    assert counts["python_frames"] == 0 and counts["native_frames"] == 30
    # Nothing written for it: no damage entry for the duck or the rock, and
    # neither has an overlay (an impact's impulse writes one).
    assert not [o for frame in damaged for o in frame if o in (duck, rock)]
    assert collision_state.overlay(duck) is None
    assert collision_state.overlay(rock) is None
    # The other pairs are unaffected: A/B and C/D impact in frame 0, in the
    # walk's order.
    assert hits[0] == [(a, b), (c, d)]
    assert counts["impacts"] >= 2
    # One stderr line for the reason, over 30 refusals.
    err = capsys.readouterr().err
    assert len(_lines(err, DUCK_WHY)) == 1, err


def test_a_refused_pair_takes_only_its_own_step_of_the_walk(monkeypatch):
    """CC-5: the duck meets the rock (refused) and then the mate (an
    impact): the refusal must neither end the walk nor skip the rest of
    the duck's pairs."""
    s = cd._v_set("Refusals")
    duck = _duck(s, "Duck", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    rock = cd._v_rock(s, "Rock", (2.4, 0.0, 0.0), (-3.0, 0.0, 0.0))
    mate = cd._v_ship(s, "Mate", (0.0, 3.1, 0.0), (0.0, -2.0, 0.0))
    hits, _ = _run([duck, rock, mate], 1)
    assert hits[0] == [(duck, mate)]
    assert nco.counts()["ask_reasons"] == {DUCK_WHY: 1}


def _pose(o):
    p = o.GetTranslate()
    return (p.x, p.y, p.z, collision_state.overlay(o))


# ── Every refusal site: counted, nothing written, the walk goes on (CC-5) ──
#
# Fix round 1 (Ruling T20-31; reviews Y I-1 / I-2, X I-2): each of the five
# sites in next() is reached by a scene whose refused pair is A's pair
# (0, 2), FOLLOWED in A's row by (0, 3), which must still resolve -- so a
# refusal that ended the walk, or skipped the rest of A's pairs, fails. A
# (index 0) at the origin; B (1) at +x closing; X (2), the pair to refuse,
# at -x closing; E (3) at +y closing. Only A's three pairs touch.

def _row_scene(refused_mass=1000.0):
    s = cd._v_set("Refusals")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    x = cd._v_ship(s, "X", (-3.1, 0.0, 0.0), (2.0, 0.0, 0.0),
                   mass=refused_mass)
    e = cd._v_ship(s, "E", (0.0, 3.1, 0.0), (0.0, -2.0, 0.0))
    return a, b, x, e


def _damaged(monkeypatch):
    seen = []
    monkeypatch.setattr(nco, "_damage_observer",
                        lambda args, kw: seen.append(args[0]))
    return seen


def _during_first_impact(monkeypatch, action):
    """Run `action()` once, inside the walk, at the first impact stop's
    ET_OBJECT_COLLISION callout (the C stop loop calls it by name)."""
    real = collisions._emit_object_collision
    done = []

    def emit(*args, **kw):
        out = real(*args, **kw)
        if not done:
            done.append(1)
            action()
        return out
    monkeypatch.setattr(collisions, "_emit_object_collision", emit)
    return done


def test_a_row_dropped_mid_step_is_refused_and_the_walk_goes_on(monkeypatch):
    """The A-B impact's callout frees X's row (combat_unregister: the drain's
    free, now); X's pair with A is refused, the A-E pair after it still
    resolves."""
    a, b, x, e = _row_scene()
    hx = _h.handle_of(x)
    seen = _damaged(monkeypatch)
    done = _during_first_impact(monkeypatch, lambda: _h.combat_unregister(hx))
    hits = [(h[0], h[1]) for h in collisions.tick_collisions(DT)]
    assert done == [1]
    assert hits == [(a, b), (a, e)]
    assert nco.counts()["ask_reasons"] == {"a row was dropped mid-step": 1}
    assert x not in seen and seen.count(a) == 2      # A-B and A-E only
    App.g_kSetManager._sets.clear()


def test_a_mover_with_no_valid_transform_is_refused_and_the_walk_goes_on(
        monkeypatch):
    """The A-B impact's callout frees X's transform slot (its row lives); X's
    impact with A is refused before its first write, A-E still resolves."""
    from engine.appc.transform_store import get_store
    a, b, x, e = _row_scene()
    row = _h.combat_dump(_h.handle_of(x))
    slot = (row["xform_index"], row["xform_gen"])
    seen = _damaged(monkeypatch)
    done = _during_first_impact(monkeypatch,
                                lambda: get_store().free(*slot))
    a_overlay, a_after_ab = [], []
    real_emit = collisions._emit_object_collision

    def emit(o1, o2, *args, **kw):
        # A's overlay at the A-E emit (A-E's own impulse already in: the
        # step writes a pair's overlay before its stop is emitted) and right
        # after A-B's: X's refused pair, walked in between, must not have
        # written A's side (T20 slice 20-Xa; 20-J re-review N-1).
        if o2 is e:
            a_overlay.append(collision_state.overlay(a))
        r = real_emit(o1, o2, *args, **kw)
        if o2 is b:
            a_after_ab.append(collision_state.overlay(a))
        return r
    monkeypatch.setattr(collisions, "_emit_object_collision", emit)
    hits = [(h[0], h[1]) for h in collisions.tick_collisions(DT)]
    assert done == [1]
    assert hits == [(a, b), (a, e)]
    assert nco.counts()["ask_reasons"] == {"a mover has no valid transform": 1}
    assert x not in seen and seen.count(a) == 2
    assert collision_state.overlay(x) is None        # nothing written
    # A-B and X's pair push A along x, A-E along y only (E sits on A's y
    # axis): A-B wrote A's x, A-E its y, X's refused pair nothing.
    (ab,), (ae,) = a_after_ab, a_overlay
    assert ab.x != 0.0 and ab.y == 0.0 and ae.y != 0.0
    assert ae.x == ab.x
    App.g_kSetManager._sets.clear()


def test_a_nan_refusal_takes_only_its_own_step_of_the_walk():
    a, b, x, e = _row_scene(refused_mass=float("nan"))
    before = _pose(x)
    hits = [(h[0], h[1]) for h in collisions.tick_collisions(DT)]
    assert hits == [(a, b), (a, e)]
    assert nco.counts()["ask_reasons"] == {NAN_WHY: 1}
    assert _pose(x) == before                        # nothing written


def test_a_splash_refusal_takes_only_its_own_step_of_the_walk(monkeypatch):
    """The zero splash reach refuses every IMPACT, so the pair after the
    refused one is a GRIND (A-E sliding, not closing): it still lands."""
    from engine.appc import hit_feedback
    s = cd._v_set("Refusals")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0))
    x = cd._v_ship(s, "X", (-3.1, 0.0, 0.0), (2.0, 0.0, 0.0))
    e = cd._v_ship(s, "E", (0.0, 3.1, 0.0), (1.0, 0.0, 0.0))
    seen = _damaged(monkeypatch)
    monkeypatch.setattr(hit_feedback, "SHIELD_SPLASH_REACH_PER_RADIUS", 0.0)
    nco.push_constants()
    try:
        assert collisions.tick_collisions(DT) == []
    finally:
        monkeypatch.undo()
        nco.push_constants()
    assert nco.counts()["ask_reasons"] == {SPLASH_WHY: 1}
    assert nco.counts()["grinds"] == 1
    assert seen == [a, e]                            # the grind, A then E
    assert collision_state.overlay(x) is None


def test_a_nan_inverse_mass_pair_is_refused_before_its_first_write(capsys):
    s = cd._v_set("Refusals")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    a.SetMass(float("nan"))
    before = (_pose(a), _pose(b))
    capsys.readouterr()
    assert collisions.tick_collisions(DT) == []
    assert (_pose(a), _pose(b)) == before
    assert nco.counts()["ask_reasons"] == {NAN_WHY: 1}
    assert len(_lines(capsys.readouterr().err, NAN_WHY)) == 1


def test_a_zero_splash_reach_refuses_the_impact_before_its_first_write(
        monkeypatch):
    from engine.appc import hit_feedback
    s = cd._v_set("Refusals")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    before = (_pose(a), _pose(b))
    monkeypatch.setattr(hit_feedback, "SHIELD_SPLASH_REACH_PER_RADIUS", 0.0)
    nco.push_constants()
    try:
        assert collisions.tick_collisions(DT) == []
    finally:
        monkeypatch.undo()
        nco.push_constants()
    assert (_pose(a), _pose(b)) == before
    assert nco.counts()["ask_reasons"] == {SPLASH_WHY: 1}


def test_the_counts_keep_their_key_set():
    """Decision J-4 (a): the recorded tails dump counts() whole."""
    assert set(nco.counts()) == {"native_frames", "python_frames", "impacts",
                                 "grinds", "asks", "ask_reasons"}


def test_reset_counts_zeroes_the_refusals():
    s = cd._v_set("Refusals")
    duck = _duck(s, "Duck", (0.0, 0.0, 0.0))
    rock = cd._v_rock(s, "Rock", (2.4, 0.0, 0.0), (-3.0, 0.0, 0.0))
    _run([duck, rock], 2)
    _h.cxx_set_fault("coll.snapshot", "boom-why", "invalid_argument")
    collisions.tick_collisions(DT)
    c = nco.counts()
    assert c["asks"] == 2 and c["python_frames"] == 1
    nco.reset_counts()
    c = nco.counts()
    assert (c["asks"], c["ask_reasons"], c["python_frames"]) == (0, {}, 0)


# ── The snapshot refusal ───────────────────────────────────────────────────

def _three():
    """Three ships on an equilateral triangle (side 3.1, inside the 3.2
    contact sum), each closing on the centre: every pair touches."""
    s = cd._v_set("Refusals")
    x = cd._v_ship(s, "X", (0.0, 0.0, 0.0), (1.732, 1.0, 0.0))
    y = cd._v_ship(s, "Y", (3.1, 0.0, 0.0), (-1.732, 1.0, 0.0))
    z = cd._v_ship(s, "Z", (1.55, 2.6847, 0.0), (0.0, -2.0, 0.0))
    return x, y, z


@pytest.mark.parametrize("left_out", [0, 1, 2])
def test_a_body_the_snapshot_cannot_take_is_left_out_of_its_frame(
        left_out, capsys):
    """Decision J-6: the body (the fault point's hit `left_out`) meets
    nothing that frame; the other two still impact; the frame counts
    python_frames, not native_frames; one line per reason."""
    bodies = _three()
    capsys.readouterr()
    _h.cxx_set_fault("coll.snapshot", "boom-why", "invalid_argument",
                     left_out)
    hits = collisions.tick_collisions(DT)
    rest = [o for i, o in enumerate(bodies) if i != left_out]
    assert [(h[0], h[1]) for h in hits] == [tuple(rest)]
    c = nco.counts()
    assert (c["python_frames"], c["native_frames"]) == (1, 0)
    assert (c["asks"], c["ask_reasons"]) == (0, {})
    err = capsys.readouterr().err
    assert len(_lines(err, "boom-why")) == 1, err
    assert "left out of this frame" in _lines(err, "boom-why")[0]


def test_a_frame_that_leaves_two_bodies_out_counts_one_frame():
    """python_frames counts FRAMES (J-4 (a)): two bodies whose transforms
    the snapshot cannot read leave one frame counted, not two; the pair
    they are not in still collides."""
    from engine.appc.transform_store import get_store
    x, y, z = _three()
    s = App.g_kSetManager.GetSet("Refusals")
    w = cd._v_ship(s, "W", (40.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    v = cd._v_ship(s, "V", (43.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    for o in (x, y):
        row = _h.combat_dump(_h.handle_of(o))
        get_store().free(row["xform_index"], row["xform_gen"])
    hits = [(h[0], h[1]) for h in collisions.tick_collisions(DT)]
    assert hits == [(w, v)]
    c = nco.counts()
    assert (c["python_frames"], c["native_frames"]) == (1, 0)
    App.g_kSetManager._sets.clear()


def test_the_snapshot_refusal_logs_once_per_reason_and_frees_the_next_frame(
        capsys):
    x, y, z = _three()
    capsys.readouterr()
    _h.cxx_set_fault("coll.snapshot", "boom-why", "invalid_argument")
    collisions.tick_collisions(DT)
    _h.cxx_set_fault("coll.snapshot", "boom-why", "invalid_argument")
    collisions.tick_collisions(DT)
    # The fault is spent: the third frame takes every body (X meets Y).
    hits = collisions.tick_collisions(DT)
    assert (x, y) in [(h[0], h[1]) for h in hits]
    c = nco.counts()
    assert (c["python_frames"], c["native_frames"]) == (2, 1)
    assert len(_lines(capsys.readouterr().err, "boom-why")) == 1


def test_a_snapshot_raise_that_is_no_twins_fallback_propagates():
    """Only a twin's std::invalid_argument is a refusal: any other raise
    in the snapshot propagates, as it did, and counts nothing."""
    _three()
    _h.cxx_set_fault("coll.snapshot", "boom-why", "runtime_error")
    with pytest.raises(RuntimeError, match="boom-why"):
        collisions.tick_collisions(DT)
    c = nco.counts()
    assert (c["python_frames"], c["native_frames"]) == (0, 0)
    assert _h.combat_coll_next() is None


# ── The counters' C doors ──────────────────────────────────────────────────

def _refused_once():
    s = cd._v_set("Refusals")
    duck = _duck(s, "Duck", (0.0, 0.0, 0.0))
    cd._v_rock(s, "Rock", (2.4, 0.0, 0.0), (-3.0, 0.0, 0.0))
    cd._v_ship(s, "Q", (30.0, 0.0, 0.0))
    collisions.tick_collisions(DT)
    _h.cxx_set_fault("coll.snapshot", "armed-why", "invalid_argument")
    collisions.tick_collisions(DT)
    got = _h.combat_coll_refusals()
    assert got == (1, {DUCK_WHY: 1})
    return got


def test_the_reset_door_refuses_off_the_main_thread_first():
    got = _refused_once()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="^combat_coll_reset_refusals: "
                                               "off the main thread"):
            _h.combat_coll_reset_refusals()
    finally:
        _h.test_set_main_ident(None)
    assert _h.combat_coll_refusals() == got
    _h.combat_coll_reset_refusals()
    assert _h.combat_coll_refusals() == (0, {})


def test_the_reset_door_checks_the_thread_before_configure():
    """Armed first: a non-zero count the refused call would zero."""
    got = _refused_once()
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="^combat_coll_reset_refusals: "
                                               "off the main thread"):
            _h.combat_coll_reset_refusals()
    finally:
        _h.test_set_main_ident(None)
    assert _h.combat_coll_refusals() == got


_PY311 = pytest.mark.skipif(sys.version_info >= (3, 12),
                            reason="3.12+ runs a collection at the eval "
                                   "breaker, never inside an allocation")


@_PY311
def test_the_refusals_read_is_the_record_before_any_python_runs():
    """CPA-66: the read copies the counters before it builds its answer; a
    collection's callback that resets them meanwhile does not reach it.
    Called bare."""
    was = _refused_once()
    ran = []

    def cb(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.combat_coll_reset_refusals()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(cb)
        gc.set_threshold(1)
        gc.enable()
        got = _h.combat_coll_refusals()
    finally:
        gc.disable()
        if cb in gc.callbacks:
            gc.callbacks.remove(cb)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == ["start"]
    assert got == was
    assert _h.combat_coll_refusals() == (0, {})


# ── The stage helper fails on every refusal (tests/helpers/collision_stage) ─

def test_the_stage_helper_fails_on_a_frame_skip(monkeypatch):
    """The stage helper's fourth check (20-J re-review N-3): a set the
    frames table leaves out (an unresolved row frame, counted in
    frame_skips) is a refusal, never "no contact"."""
    from tests.helpers import collision_stage as stage
    from tests.helpers.unresolved_frame import unresolve_frame
    s = cd._v_set("Refusals")
    cd._v_ship(s, "Skipped", (0.0, 0.0, 0.0))
    stage.frame()                           # resolved: no refusal
    unresolve_frame(monkeypatch, s)
    before = nco.frame_skips()
    with pytest.raises(AssertionError, match="the collision stage refused"):
        stage.frame()
    assert nco.frame_skips() == before + 1
    stage.frame(refusals=True)              # the opt-out still runs
    App.g_kSetManager._sets.clear()


def test_the_stage_helper_fails_on_a_row_less_roster_entry():
    """Fix round 1 (reviews Y m-7 / X M-6): a negative re-anchored test must
    never read a refused roster entry (no row) as "no contact"."""
    from tests.helpers import collision_stage as stage
    from tests.helpers.rowless import forget_row
    s = cd._v_set("Refusals")
    gone = cd._v_ship(s, "Gone", (0.0, 0.0, 0.0))
    forget_row(gone)
    with pytest.raises(AssertionError, match="the collision stage refused"):
        stage.frame()
    assert nco.refusals()["no_row"] == 1
    stage.frame(refusals=True)              # the opt-out still runs
    App.g_kSetManager._sets.clear()
