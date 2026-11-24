"""HIT_PRESENT delivered natively (native App layer Stage 9+10 Task D5; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2 D5,
§15 items 1 and 5; native/src/host/hit_present.h).

R9 (tests/unit/test_hit_present_vectors.py) is the body's contract: every
renderer call, hit-VFX append, callout and P event of a corpus of hits on
real headless hulls. This file pins what R9 cannot see:

* QUIET: a HIT_PRESENT that opens none of its callouts' gates enters no
  Python frame (the drain's delivery included); one that opens a gate
  enters exactly that callout;
* THE CALLOUTS (_play_audio, _emit_smoke) are looked up on their modules
  at the call (a patch is called); the part check and the severance are
  their C bodies, called directly (a module patch is not called; checkpoint
  A sweep A2); nothing else of the deleted Python is (a patched
  hit_vfx.spawn / host_io.world_to_body is not);
* THE SWALLOW keeps hit_feedback.present's scope: a row instance that is
  not an InstanceId raises TypeError where the deleted Python's first
  host_io call raised, what was presented before stays, the rest is
  skipped, and dev_mode.log_swallowed("hit_feedback.dispatch") sees it
  (D2 review Low-3);
* THE PENDING TABLE (hull_wear) holds its ship strongly until the entry is
  sent or reset, keeps insertion order, and drains by the window;
* THE THROTTLES are keyed by row handle (spec §14 Q4);
* THE GOLDEN SPIES (tests/helpers/k3_fight.py spy_hits, spy_presentation)
  rebuild the SAME rows the base spies logged for a HIT_PRESENT, plain
  rows, never RestRows, checked against R9's own recorded calls;
* the effect drain's test body never erases HIT_PRESENT's production body
  (D4 review Minor 1), and an empty flush after a reset inside a delivery
  drops the stale errors as Python did (D4 review Minor 2).

Real ships (tests/helpers/sdk_ai_world) and real headless hull instances
(tests/helpers/headless_models.py), through the R9 corpus' World.
"""
import contextlib
from tests.helpers import swallow_observer
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "hit_present_install"),
    reason="native HIT_PRESENT not built")

from engine import dev_mode  # noqa: E402
from engine.appc import effect_queue as eq  # noqa: E402
from engine.appc import (hit_feedback, hull_breakup, hull_hit_smoke,  # noqa: E402
                         hull_wear)
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from tests.helpers import contract_vectors as cv  # noqa: E402
from tests.helpers import game_clock  # noqa: E402
from tests.helpers import part_check  # noqa: E402
from tests.helpers import hit_present_corpus as corpus  # noqa: E402
from tests.helpers import presentation_observer  # noqa: E402


@contextlib.contextmanager
def _world(mp):
    """The R9 corpus' World (real ships, real hulls), the player P, the
    eligible ships marked, the clock pinned at 0; nothing spied."""
    from engine.core.game import Game, _set_current_game
    from tests.helpers.headless_models import Models
    corpus._reset()
    App.g_kSetManager._sets.clear()
    try:
        with Models(mp) as models:
            w = corpus.World(mp, models)
            w.raise_after_wear = False
            game = Game()
            game.SetPlayer(w.ships["P"])
            _set_current_game(game)
            corpus.set_eligible(
                w, [lb for lb, v in corpus.SHIPS.items() if v[2]])
            game_clock.pin(mp, 0.0)
            yield w
    finally:
        corpus._reset()
        _set_current_game(None)
        App.g_kSetManager._sets.clear()


def _hit(w, ship, shape, weapon, **kw):
    return corpus.inputs_of(w, corpus._hit(ship, shape, weapon, **kw))


def _deliver(inputs):
    eq.emit(eq.HIT_PRESENT, *eq.hit_present_operands(**inputs))
    eq.boundary()


def _python_calls(fn):
    """The Python frames `fn()` enters (code names), in order."""
    seen = []

    def prof(frame, event, _arg):
        if event == "call":
            seen.append(frame.f_code.co_name)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


# ── Quiet ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("weapon", ("phaser", "collision"))
def test_a_hit_with_no_gate_open_enters_no_python(monkeypatch, weapon):
    """F (not eligible, not the player), a second hit 0.05 s after the
    first: the audio edge, the decal and (phaser) the smoke throttle are
    closed, the phaser wear accumulates without a flush, a collision's dent
    0 lands no wear: shield flash, hull visual, decal throttle, wear table,
    clock -- no Python frame. Positive control: the first hit (an audio
    edge, and for the phaser a decal emit's wear flush) enters its
    callouts."""
    with _world(monkeypatch) as w:
        played = []
        monkeypatch.setattr(hit_feedback, "_play_audio",
                            lambda *a: played.append(a))
        game_clock.set_time(1.0)
        eq.emit(eq.HIT_PRESENT, *eq.hit_present_operands(
            **_hit(w, "F", "hull", weapon)))
        first = _python_calls(eq.boundary)
        assert "<lambda>" in first, first     # the audio edge's callout
        game_clock.set_time(1.05)
        eq.emit(eq.HIT_PRESENT, *eq.hit_present_operands(
            **_hit(w, "F", "hull", weapon)))
        second = _python_calls(eq.boundary)
        assert second == [], second
        assert len(played) == 1
        if weapon == "phaser":
            assert len(hull_wear.pending()) == 1


def test_the_drain_api_and_the_python_body_are_gone():
    for name in ("dispatch", "present", "_hull_impact_visual",
                 "use_instances", "delivery_instances", "_audio_should_play",
                 "_last_decal_emit", "_last_dispatch_time", "_mesh_xyz",
                 "_structural_hit"):
        assert not hasattr(hit_feedback, name), name
    for name in ("maybe_emit", "_last_smoke_roll", "_now"):
        assert not hasattr(hull_hit_smoke, name), name
    for name in ("_pending", "_Pending", "accumulate_phaser", "flush", "send",
                 "_send_pending", "_after_wear", "_now"):
        assert not hasattr(hull_wear, name), name
    for fn in (hull_wear.drain, hull_wear.reset):
        assert type(fn).__name__ == "builtin_function_or_method"
    with pytest.raises(RuntimeError, match="natively"):
        eq._DELIVER[eq.HIT_PRESENT]()


# ── The callouts ─────────────────────────────────────────────────────────────

def test_audio_is_looked_up_and_the_part_check_is_c(monkeypatch):
    """An audio patch made after hit_feedback's import is the one called;
    the part check and the severance are C bodies, seen at their TEST-ONLY
    observers (tests/helpers/part_check.py; checkpoint A sweep A2); the
    deleted Python internals are not called (a patched hit_vfx.spawn /
    host_io.world_to_body is not obeyed: presentation internals are no mod
    surface)."""
    from engine import host_io
    from engine.appc import hit_vfx
    seen = []
    with _world(monkeypatch) as w:
        monkeypatch.setattr(hit_feedback, "_play_audio",
                            lambda s, p, wt=None: seen.append(
                                ("audio", int(s), (p.x, p.y, p.z), wt)))
        part_check.after_wear(
            monkeypatch, lambda ship, iid: seen.append(
                ("wear", w.labels.get(ship))))
        part_check.record_hit(
            monkeypatch, lambda ship, iid, bp, a: seen.append(
                ("sever", w.labels.get(ship), a)))
        monkeypatch.setattr(hit_vfx, "spawn",
                            lambda *a, **k: seen.append("spawn"))
        monkeypatch.setattr(host_io, "world_to_body",
                            lambda *a, **k: seen.append("w2b"))
        game_clock.set_time(2.0)
        _deliver(_hit(w, "E", "hull_big", "torpedo"))
    assert seen == [("audio", 1, (21.0, -1.0, 0.5), "torpedo"),
                    ("wear", "E"), ("sever", "E", 120.0)], seen


def test_the_part_check_is_the_c_body_not_the_module_patch(monkeypatch):
    """Option A (Ruling OVR-1; checkpoint A sweep A2): a structural hull
    hit's part check is hull_breakup.after_wear's C body, called directly,
    so a patch of the module's ``after_wear`` is not called by HIT_PRESENT;
    the C body ran (its first by-name ask, damage_geometry.
    breakables_allowed_for, saw the ship); a Python caller reaches the
    patch."""
    from engine.appc import damage_geometry
    patched, asked = [], []
    with _world(monkeypatch) as w:
        monkeypatch.setattr(hull_breakup, "after_wear",
                            lambda *a, **k: patched.append(a))
        monkeypatch.setattr(damage_geometry, "breakables_allowed_for",
                            lambda ship: asked.append(ship) or False)
        ship = w.ships["E"]
        game_clock.set_time(2.0)
        _deliver(_hit(w, "E", "hull_big", "torpedo"))
        assert patched == []
        assert asked == [ship]
        hull_breakup.after_wear(ship, None)
        assert patched == [(ship, None)]


def test_severance_is_the_c_record_hit_not_the_module_patch(monkeypatch):
    """Option A (checkpoint A sweep A2): HIT_PRESENT's severance is
    part_severance.record_hit's C body, called directly: E rigged as a Bird
    of Prey and struck on its starboard wing, the patch is not called and
    the wing's part damage grows by the absorbed hull; a Python caller
    reaches the patch."""
    from engine.appc import part_severance
    from tests.helpers import art_members
    patched = []
    with _world(monkeypatch) as w:
        ship = w.ships["E"]
        art_members.set_leaf(ship, "birdofprey")
        art_members.put(ship, poses={})
        monkeypatch.setattr(part_severance, "record_hit",
                            lambda *a, **k: patched.append(a))
        before = part_severance.damage_on(ship, "left wing01")
        game_clock.set_time(2.0)
        _deliver(_hit(w, "E", "hull_big", "torpedo", point=(0.8, 0.0, -0.4)))
        assert patched == []
        assert part_severance.damage_on(ship, "left wing01") == (
            pytest.approx(before + 120.0))
        part_severance.record_hit(ship, None, (80.0, 0.0, -40.0), 1.0)
        assert patched == [(ship, None, (80.0, 0.0, -40.0), 1.0)]


def test_a_bad_instance_keeps_the_old_swallow_scope(monkeypatch):
    """obj_iid -2 (present but not an InstanceId): the shield flash's
    host_io call was the deleted Python's first with it, so the hit raises
    TypeError there, swallowed as "hit_feedback.dispatch": nothing after it
    (hull visual, audio, kick) is presented. With no shield absorption the
    hull visual's anchor raises instead, after classify, before the
    spawn."""
    from engine.appc import camera_shake
    logged = []
    events = []
    with _world(monkeypatch) as w:
        swallow_observer.intercept(monkeypatch,
                                   lambda ctx, exc: logged.append(
                                       (ctx, type(exc).__name__)))
        monkeypatch.setattr(hit_feedback, "_play_audio",
                            lambda *a: events.append("audio"))
        presentation_observer.add(monkeypatch,
                                  lambda kind, *a: events.append(kind))
        fid = nc._fid("obj_iid")
        _h.combat_set_i(nc.slot(w.ships["P"]), fid, -2)
        _deliver(_hit(w, "P", "hull", "torpedo"))
        assert logged == [("hit_feedback.dispatch", "TypeError")]
        assert events == ["hit_present", "hit_present_done"], events
        assert camera_shake.get_energy() == 0.0
        del events[:], logged[:]
        _deliver(_hit(w, "P", "hull_big", "torpedo"))
        assert logged == [("hit_feedback.dispatch", "TypeError")]
        assert events == ["hit_present", "hit_present_done"], events
        # No normal: no host_io call ever took the instance (no anchor, no
        # decal, no severance), so nothing raises and the hit presents.
        del events[:], logged[:]
        _deliver(_hit(w, "P", "hull_big", "torpedo", normal=None))
        assert logged == []
        assert events == ["hit_present", "hit_vfx", "audio", "hit_present_done"]
        assert camera_shake.get_energy() > 0.0


def test_a_raising_callout_ends_the_body_but_not_the_drain(monkeypatch):
    """_play_audio raising: swallowed ("hit_feedback.dispatch"); the hull
    visual before it stays, the camera kick after it is skipped; the next
    entry is delivered."""
    from engine.appc import camera_shake
    logged, events = [], []
    with _world(monkeypatch) as w:
        swallow_observer.intercept(monkeypatch,
                                   lambda ctx, exc: logged.append(
                                       (ctx, type(exc).__name__)))

        # Option A (Ruling OVR-1 slice 4f): the body's swallow is the C
        # log, never a patch of the Python name.
        patched = []
        monkeypatch.setattr(dev_mode, "log_swallowed",
                            lambda *a, **k: patched.append(a))

        def boom(*a):
            raise ValueError("audio")
        monkeypatch.setattr(hit_feedback, "_play_audio", boom)
        presentation_observer.add(monkeypatch,
                                  lambda kind, *a: events.append(kind))
        _deliver(_hit(w, "P", "hull", "collision"))
        assert logged == [("hit_feedback.dispatch", "ValueError")]
        assert patched == []
        assert "hit_vfx" in events and events[-1] == "hit_present_done"
        assert "damage_decal_add" not in events
        assert camera_shake.get_energy() == 0.0


# ── The VIEW shift (the deleted _mesh_xyz) ───────────────────────────────────

def test_the_view_point_is_shifted_by_the_instances_own_view_offset(
        monkeypatch):
    """Our design (hit_present.h): the deleted _mesh_xyz shifted the hit by
    frames.view_offset(the ship's set); the body shifts it by the offset
    host_loop pushed with the instance's sim source (set_instance_sim_
    source: the frame its translation is in), so the relative point the
    mesh query gets is the hit's place on the ship, however far the set is
    from the viewed one."""
    import _dauntless_host
    from tests.helpers.hit_present_spy import observe, present
    from tests.helpers.hit_present_spy import ship as make_ship
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)
    ship = make_ship("Away", 10.0, 2.0)          # set-local (10, 2, 0)
    off = (4000.0, -250.0, 8.0)
    iid = _dauntless_host.create_instance(0)
    try:
        h = ship._xform
        _dauntless_host.set_instance_sim_source(iid, h[0], h[1], 1.0, off)
        point = TGPoint3(13.0, 2.0, 0.5)           # 3 GU off the ship
        present(ship=ship, point=point, normal=TGPoint3(1.0, 0.0, 0.0),
                damage=20.0, absorbed_shields=10.0, absorbed_hull=10.0,
                weapon_type="torpedo", ship_instances={ship: iid})
    finally:
        _dauntless_host.destroy_instance(iid)
    view = (13.0 + off[0], 2.0 + off[1], 0.5 + off[2])
    [flash] = calls.shield_hits
    assert flash["point"] == view
    [(_iid, w_point, _n, out)] = calls.world_to_body
    assert w_point == view
    assert out[0] == pytest.approx((3.0, 0.0, 0.5))   # unrotated, scale 1
    [(args, _kw)] = calls.decals
    assert args[1] == view


# ── The pending table ────────────────────────────────────────────────────────

def test_the_pending_table_holds_its_ship_until_sent(monkeypatch):
    sent = []
    with _world(monkeypatch) as w:
        part_check.after_wear(
            monkeypatch, lambda ship, iid: sent.append(w.labels.get(ship)))
        ship = w.ships["F"]
        game_clock.set_time(1.0)
        _deliver(_hit(w, "F", "hull", "phaser"))   # emitted: flushed at once
        assert sent == ["F"] and hull_wear.pending() == []
        game_clock.set_time(1.05)
        _deliver(_hit(w, "F", "hull", "phaser"))   # held
        [entry] = hull_wear.pending()
        assert entry[0] is ship and entry[7] == 1.05
        del entry
        held = sys.getrefcount(ship)
        hull_wear.drain(1.2)                       # 0.15 < 0.2: kept
        assert len(hull_wear.pending()) == 1
        assert sys.getrefcount(ship) == held
        hull_wear.drain(1.3)                       # window elapsed: sent
        assert sent == ["F", "F"] and hull_wear.pending() == []
        assert sys.getrefcount(ship) == held - 1   # the table's reference
        game_clock.set_time(1.5)
        _deliver(_hit(w, "F", "hull", "phaser"))   # emitted (0.5 >= 0.2)
        game_clock.set_time(1.55)
        _deliver(_hit(w, "F", "hull", "phaser"))   # held
        assert sys.getrefcount(ship) == held
        hull_wear.reset()
        assert hull_wear.pending() == []
        assert sys.getrefcount(ship) == held - 1


def test_drain_keeps_insertion_order(monkeypatch):
    sent = []
    with _world(monkeypatch) as w:
        part_check.after_wear(
            monkeypatch, lambda ship, iid: sent.append(w.labels.get(ship)))
        for label, t in (("R", 1.0), ("E", 1.01), ("F", 1.02)):
            game_clock.set_time(t)
            _deliver(_hit(w, label, "hull", "phaser"))
        del sent[:]
        for label, t in (("E", 1.1), ("F", 1.11), ("R", 1.12)):
            game_clock.set_time(t)
            _deliver(_hit(w, label, "hull", "phaser"))
        assert [w.labels.get(e[0]) for e in hull_wear.pending()] == [
            "E", "F", "R"]
        hull_wear.drain(5.0)
        assert sent == ["E", "F", "R"]


def test_the_developer_wear_knobs_are_read_at_use(monkeypatch):
    """hull_wear.PHASER_RATE / COLLISION_MIN_HULL_DAMAGE (Developer Options
    -> Hull damage) are read from the module at each hit, never pushed."""
    assert hull_wear.wear_for_hit("phaser", 50.0) == pytest.approx(0.1)
    monkeypatch.setattr(hull_wear, "PHASER_RATE", 2.0)
    assert hull_wear.wear_for_hit("phaser", 50.0) == pytest.approx(0.2)
    assert hull_wear.wear_for_hit("collision", 150.0, 1.0) == pytest.approx(
        0.3)
    monkeypatch.setattr(hull_wear, "COLLISION_MIN_HULL_DAMAGE", 200.0)
    assert hull_wear.wear_for_hit("collision", 150.0, 1.0) == 0.0


# ── The throttles ────────────────────────────────────────────────────────────

def test_the_throttles_are_keyed_by_row_handle(monkeypatch):
    with _world(monkeypatch) as w:
        monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a: None)
        game_clock.set_time(3.0)
        _deliver(_hit(w, "E", "hull", "phaser", source="Src1"))
        th = _h.hit_present_throttles()
        ship, src = w.ships["E"], w.sources["Src1"]
        assert th["audio"] == {(ship, 1): 3.0}
        assert th["decal"] == {(ship, 0): 3.0}
        assert th["smoke"] == {(ship, src): 3.0}
        hit_feedback.reset_audio_throttle()
        hit_feedback.reset_decal_throttle()
        hull_hit_smoke.reset()
        th = _h.hit_present_throttles()
        assert th == {"audio": {}, "decal": {}, "smoke": {}}


# ── The golden spies (k3_fight) ──────────────────────────────────────────────

def _base_hit_row(inputs, tick, label):
    """The base spy_hits row (k3_fight at 1127a7a2d): present_spy's formula
    over the kwargs effect_queue._hit_present gave hit_feedback.present."""
    from tests.helpers.k3_fight import hx
    kw = dict(inputs)
    has = kw.pop("has_instances")
    kw["ship_instances"] = {} if has else None
    sp, point = kw.get("shield_point"), kw.get("point")
    return ("hit_present", tick, label(kw["ship"]), hx(float(kw["damage"])),
            hx(point), label(kw.get("source")), hx(kw.get("normal")),
            hx(kw.get("weapon_type")), hx(float(kw.get("radius"))),
            hx(sp), sp is not None and sp is point,
            hx(float(kw.get("absorbed_shields"))),
            hx(float(kw.get("absorbed_subsystem"))),
            hx(float(kw.get("absorbed_hull"))), label(kw.get("subsystem")),
            repr(kw.get("sub_transition")), kw.get("persist_decal"),
            kw.get("allow_structural_wear"),
            kw.get("ship_instances") is not None, hx(kw.get("tangent")),
            hx(None if kw.get("decal_radius") is None
               else float(kw["decal_radius"])),
            hx(float(kw.get("decal_dent"))), kw.get("single_impact"),
            hx(None if kw.get("shield_radius") is None
               else float(kw["shield_radius"])), sorted(kw))


def test_the_golden_spies_rows_are_the_base_rows(monkeypatch):
    """Every hit of R9's matrix and edges cases with the golden spies and
    R9's own recorder installed: each "hit_present" row is the base spy's
    formula over the hit's inputs; each "vfx" / "shield_hit" row is the base
    spawn / shield spy's row over the call R9 recorded (the deleted
    Python's own call, by R9's replay), in order, as plain rows (no
    RestRow); the after hooks run once per hit, after it."""
    from tests.helpers import k3_fight
    from tests.helpers.k3_fight import RestRow, hx
    steps = [s for s in corpus.CASES["matrix"] + corpus.CASES["edges"]
             if s[0] == "hit"]
    with _world(monkeypatch) as w:
        corpus.install(w)
        calls, after = [], []
        tick = [0]

        def label(o):
            return None if o is None else o.GetName()
        k3_fight.spy_hits(monkeypatch, calls, lambda: tick[0], label,
                          after=[lambda: after.append(tick[0])])
        k3_fight.spy_presentation(monkeypatch, calls, lambda: tick[0],
                                  label, contacts=False)
        seen = set()
        for k, (_, t, h) in enumerate(steps):
            tick[0] = k
            game_clock.set_time(t)
            inputs = corpus.inputs_of(w, h)
            start = len(calls)
            log_start = len(w.log)
            _deliver(inputs)
            rows = calls[start:]
            assert rows[0] == _base_hit_row(inputs, k, label), k
            assert not any(isinstance(r, RestRow) for r in rows)
            recorded = w.log[log_start:]
            want = []
            for r in recorded:
                if r[0] == "hit_vfx":
                    (_, pos, normal, sev, iid, bp, _bn, kind, count,
                     pset) = r
                    want.append((
                        "vfx", k, hx(TGPoint3(*_unhex(pos))),
                        None if normal is None
                        else hx(TGPoint3(*_unhex(normal))),
                        repr(hit_feedback.Severity(sev)), iid is not None,
                        None if bp is None else hx(tuple(_unhex(bp))),
                        kind, count, pset, list(k3_fight.HIT_VFX_KW)))
                elif r[0] == "shield_hit":
                    _, iid, point, rgba, intensity, radius = r
                    want.append((
                        "shield_hit", k, iid is not None,
                        hx(tuple(_unhex(point))),
                        (repr(tuple(_unhex(rgba))), hx(_unhex(intensity)),
                         hx(_unhex(radius))), []))
            assert rows[1:] == want, (k, rows[1:], want)
            assert after[-1] == k
            seen.update(r[0] for r in want)
            seen.update("spark" for r in want if r[0] == "vfx" and r[8])
        assert after == list(range(len(steps)))
        assert seen == {"vfx", "shield_hit", "spark"}, seen   # not vacuous


def _unhex(v):
    """A normalised (cv.norm) value back to Python floats."""
    if isinstance(v, list) and v and v[0] == "f":
        return float.fromhex(v[1])
    if isinstance(v, list) and v and v[0] == "pt":
        return tuple(float.fromhex(x) for x in v[1:])
    if isinstance(v, list):
        return [_unhex(x) for x in v]
    return v


# ── The effect drain's seam (D4 review Minor 1 and 2) ────────────────────────

def test_detaching_the_test_body_restores_the_production_body(monkeypatch):
    """Ordered: attach the TEST-ONLY body on HIT_PRESENT, detach it; a
    HIT_PRESENT is then delivered by the production body (its observer
    marker), never by `_DELIVER` (whose slot raises)."""
    events = []
    with _world(monkeypatch) as w:
        monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a: None)
        presentation_observer.add(monkeypatch,
                                  lambda kind, *a: events.append(kind))
        _h.effect_drain_set_test_body(eq.HIT_PRESENT)
        _deliver(_hit(w, "F", "hull", "collision"))
        assert [c[0] for c in _h.effect_drain_test_body_calls()] == [
            eq.HIT_PRESENT]
        assert events == []
        _h.effect_drain_set_test_body()
        _deliver(_hit(w, "F", "hull", "collision"))
        assert events[0] == "hit_present" and events[-1] == "hit_present_done"
        assert eq.counts()["failed"] == 0


def test_an_empty_flush_after_a_reset_in_a_delivery_drops_the_errors(
        monkeypatch):
    """Python's flush on an empty queue after a reset() inside a delivery
    was a new outermost flush: the outer batch's collected error was
    dropped, so (strict, under pytest) nothing raised."""
    # FIRE_SOUND and LOOP_STOP are delivered natively (C runtime phase 2
    # Task 11): the drain's TEST-ONLY stub stands in for them, as the
    # `_DELIVER` entries did.
    from tests.helpers.hit_present_spy import stub_every_delivery

    def stub(kind, ops):
        if kind == eq.FIRE_SOUND:
            raise ValueError("first")
        if kind == eq.LOOP_STOP:
            eq.reset()
            eq.flush()
            return None
        return NotImplemented
    stub_every_delivery(monkeypatch, stub)
    eq.post(eq.FIRE_SOUND, None)
    eq.post(eq.LOOP_STOP, None)
    eq.flush()                          # no stale error raised
    assert _h.effect_drain_state()["errors"] == 0
    nc.reset()


# ── hull_wear.drain's mid-walk rules (D5 review Minor 2) ─────────────────────

def _two_held(w):
    """R and E each hit twice: the first emitted (flushed at once), the
    second held, so both are pending and due at t = 5."""
    for label, t in (("R", 1.0), ("E", 1.01)):
        game_clock.set_time(t)
        _deliver(_hit(w, label, "hull", "phaser"))
    for label, t in (("R", 1.1), ("E", 1.11)):
        game_clock.set_time(t)
        _deliver(_hit(w, label, "hull", "phaser"))
    assert [w.labels.get(e[0]) for e in hull_wear.pending()] == ["R", "E"]


def test_drain_sends_the_live_entry_a_callout_grew(monkeypatch):
    """The drain walks a SNAPSHOT, but sends a due entry's LIVE wear when
    the entry is still the one snapshotted: a callout (R's after_wear) that
    merges another held phaser hit into E's pending entry makes E go out
    with both hits' wear, as Python's shared entry object did."""
    rows = []
    with _world(monkeypatch) as w:
        _two_held(w)
        presentation_observer.add(
            monkeypatch, lambda kind, *a: rows.append((kind, a)))

        def after_wear(ship, iid):
            if w.labels.get(ship) == "R":
                game_clock.set_time(1.12)            # not emitted: merged
                _deliver(_hit(w, "E", "hull", "phaser"))
        part_check.after_wear(monkeypatch, after_wear)
        hull_wear.drain(5.0)
        sent = [a[4] for kind, a in rows if kind == "hull_damage_add_body"]
        assert len(sent) == 2, rows
        assert sent[1] == pytest.approx(2.0 * sent[0])
        assert hull_wear.pending() == []


def test_drain_raises_keyerror_when_a_callout_took_a_later_entry(
        monkeypatch):
    """Python's `del _pending[key]` raised KeyError when a callout had
    removed a later due entry (here R's after_wear resets the table): the
    drain raises it, and every ship reference the table and its snapshot
    held is released."""
    with _world(monkeypatch) as w:
        ship_e = w.ships["E"]
        base = sys.getrefcount(ship_e)
        _two_held(w)
        assert sys.getrefcount(ship_e) == base + 1        # the table's
        part_check.after_wear(
            monkeypatch,
            lambda ship, iid: hull_wear.reset()
            if w.labels.get(ship) == "R" else None)
        with pytest.raises(KeyError):
            hull_wear.drain(5.0)
        assert hull_wear.pending() == []
        assert sys.getrefcount(ship_e) == base


# ── No mirror pointer across a callout (D5 review Important 1) ───────────────

@pytest.mark.parametrize("flip", [False, True])
def test_severance_reads_eligibility_after_a_callout_that_grows_the_table(
        monkeypatch, flip):
    """The body holds no pointer into the mirror's Object table across its
    Python callouts: _play_audio here constructs thousands of objects (each
    a new Object row: the table's vector grows and moves) and, with `flip`,
    makes the struck ship ineligible. Severance reads `obj_eligible` after
    the callout, at the deleted Python's time (is_eligible there), through
    the row's handle: no record_hit once flipped, one without (the
    control)."""
    from engine.appc import damage_eligibility
    from engine.appc.objects import ObjectClass
    born, hits = [], []
    with _world(monkeypatch) as w:
        def audio(*_a):
            born.extend(ObjectClass() for _ in range(5000))
            if flip:
                damage_eligibility.reset()
                nc._k4_mark([])
        monkeypatch.setattr(hit_feedback, "_play_audio", audio)
        part_check.record_hit(
            monkeypatch, lambda ship, *a: hits.append(w.labels.get(ship)))
        game_clock.set_time(1.0)
        _deliver(_hit(w, "E", "hull", "torpedo"))
    assert len(born) == 5000
    assert hits == ([] if flip else ["E"])


# ── The callouts' InstanceId (D5 review Minor 1) ─────────────────────────────

def test_instance_ids_compare_and_hash_by_value():
    """InstanceId is a value (index, generation): two objects naming one
    instance are equal and hash alike (dict keys, set members, `!=`), and
    differ from another instance's and from None."""
    a, b = _h.InstanceId(), _h.InstanceId()
    assert a is not b and a == b and not (a != b)
    assert hash(a) == hash(b) and {a: 1}[b] == 1 and len({a, b}) == 1
    made = _h.create_instance(0)
    try:
        again = [i for i in [made] if i == made][0]
        assert made != a and (made == None) is False   # noqa: E711
        assert again == made
    finally:
        _h.destroy_instance(made)


def test_the_callouts_iid_equals_the_session_maps(monkeypatch):
    """HIT_PRESENT hands after_wear and record_hit a fresh InstanceId object
    per call; it equals (and hashes as) the session map's own object, as
    the deleted Python's same object did, for every call."""
    got = []
    with _world(monkeypatch) as w:
        part_check.after_wear(monkeypatch, lambda ship, iid: got.append(iid))
        part_check.record_hit(monkeypatch, lambda ship, iid, *a: got.append(iid))
        for t in (1.0, 1.5):
            game_clock.set_time(t)
            _deliver(_hit(w, "E", "hull", "torpedo"))
        mine = w.instances[w.ships["E"]]
    assert len(got) == 4, got
    assert all(i == mine and hash(i) == hash(mine) for i in got)


def test_the_split_guard_holds_across_equal_instance_ids(monkeypatch):
    """hull_breakup._split's per-ship guard (`entry[1] != iid`) keeps a part
    from spawning twice; the iid it is handed is a new object per
    HIT_PRESENT callout, so the guard must compare by value: the same part
    reported again through an equal iid spawns nothing more (it did not
    before D5, when the map's own object was passed)."""
    from engine import host_io
    from engine.appc.ships import ShipClass
    part = {"parts": [7], "instance_id": None, "voxels": 3,
            "total_voxels": 9, "centroid": (0.0, 0.0, 0.0),
            "bounds_min": (-1.0, -1.0, -1.0), "bounds_max": (1.0, 1.0, 1.0),
            "radius_gu": 1.0}
    # The split is C (Task 12 slice 3d): a sub-floor piece (no instance)
    # bursts once per spawn, seen at the renderer facade; the checks are
    # a window apart, so both run.
    bursts = []
    monkeypatch.setattr(host_io, "hull_split_parts", lambda iid: [dict(part)])
    monkeypatch.setattr(host_io, "breach_burst",
                        lambda iid, c, scale: bursts.append(c))
    ship = ShipClass()
    ship.SetRadius(10.0)                          # above the Galor gate
    try:
        hull_breakup.after_wear(ship, _h.InstanceId(), now=0.0)
        hull_breakup.after_wear(ship, _h.InstanceId(), now=1.0)  # equal iid
    finally:
        hull_breakup.reset()
    assert bursts == [(0.0, 0.0, 0.0)]


# ── Install checks and the swallow's traceback (D5 review Nits 2, 3) ─────────

def test_the_swallowed_error_keeps_its_traceback(monkeypatch):
    """The body's swallow hands log_swallowed the exception WITH its
    traceback, as the deleted `except Exception as e` did (the dev log's
    exc_info renders where it was raised)."""
    got = []
    with _world(monkeypatch) as w:
        swallow_observer.intercept(monkeypatch,
                                   lambda ctx, exc: got.append((ctx, exc)))

        def boom(*a):
            raise ValueError("audio")
        monkeypatch.setattr(hit_feedback, "_play_audio", boom)
        _deliver(_hit(w, "P", "hull", "collision"))
    [(ctx, exc)] = got
    assert ctx == "hit_feedback.dispatch" and isinstance(exc, ValueError)
    assert exc.__traceback__ is not None
    names = []
    tb = exc.__traceback__
    while tb is not None:
        names.append(tb.tb_frame.f_code.co_name)
        tb = tb.tb_next
    assert "boom" in names, names


@pytest.mark.parametrize("bad", ["severities", "weapons", "transitions"])
def test_install_checks_the_codes_it_hard_codes(bad):
    """The body's Severity, weapon and transition codes are C literals; the
    install checks Python's VALUES against them, not only the sizes, and
    refuses a mismatch before changing anything."""
    from engine.appc import effect_queue
    from engine.appc.hit_feedback import Severity
    sev = (Severity.SHIELD, Severity.HULL, Severity.CRITICAL)
    weapons = tuple(effect_queue._HIT_WEAPONS)
    transitions = tuple(effect_queue._TRANSITIONS)
    if bad == "severities":
        sev = (Severity.HULL, Severity.SHIELD, Severity.CRITICAL)
    elif bad == "weapons":
        weapons = (None, "torpedo", "phaser", "tractor", "collision")
    else:
        transitions = (None, "destroyed", "disabled")
    try:
        with pytest.raises(ValueError, match="%s: " % bad):
            _h.hit_present_install(
                (), {}, sev, weapons, None, None, transitions)
    finally:
        hit_feedback._install_native()      # the real install, unchanged


@pytest.mark.parametrize("order", ["rest_then_hit", "hit_then_rest"])
def test_the_spy_splits_rest_rows_from_hit_rows_on_one_stream(monkeypatch,
                                                              order):
    """D5 review Nit 3: one observer stream carrying a K2 rest's reports and
    a HIT_PRESENT's, in either order: the golden spy (k3_fight.
    spy_presentation) makes the rest's hit-VFX row a RestRow and the
    HIT_PRESENT's a plain row, whatever came before (the "k2_rest" /
    "hit_present" / "hit_present_done" markers)."""
    from tests.helpers import k3_fight, presentation_observer
    from tests.helpers.k3_fight import RestRow
    calls = []
    k3_fight.spy_presentation(monkeypatch, calls, lambda: 0,
                              lambda o: None, contacts=False)
    vfx = ((1.0, 2.0, 3.0), (0.0, 0.0, 1.0), 1, None, None, None, 1, 0,
           None)

    def rest():
        # (bank, target, ship, point, normal, shield_point, tick_damage,
        #  radius, shields, iid): a shielded rest with no instance.
        presentation_observer._dispatch(
            "k2_rest", None, None, None, (0.0, 0.0, 0.0), None, None, 0.0,
            0.15, True, None)
        presentation_observer._dispatch("hit_vfx", *vfx)

    def hit():
        presentation_observer._dispatch("hit_present")
        presentation_observer._dispatch("hit_vfx", *vfx)
        presentation_observer._dispatch("hit_present_done")
    steps = (rest, hit) if order == "rest_then_hit" else (hit, rest)
    for step in steps:
        step()
    kinds = [type(c) is RestRow for c in calls]
    assert len(calls) == 2
    assert kinds == ([True, False] if order == "rest_then_hit"
                     else [False, True])
    assert tuple(calls[0]) == tuple(calls[1])        # same row, its kind
