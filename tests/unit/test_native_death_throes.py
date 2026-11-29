"""The throes are C (C runtime phase 2 Task 12 slice 3; native/src/host/
death_native.h THE THROES): ship_death.begin / deliver_splash / _remove /
retire, death_cascade's rolls, plan and blast, splash_damage, the splash
weight, visible_damage's appends and DamageableObject.AddDamage.

Pins: the names are the C bindings (no Python body left in engine/); the
rolls, the plan and the splash are held DRAW FOR DRAW and bit for bit to
the deleted frozen Python's answers (oracle_death.py), recorded
(565eebbce, at 21b02c99b: tests/fixtures/apply_hit_vectors.json.gz, each
test's case its stream of answers, tests/helpers/beam_vectors.py Wants); on
REAL ships, a death begins once with BC's window, posts ET_OBJECT_EXPLODING with the killer and
splashes its neighbours at the boundary; a blast damages first and draws
its point from P when it only shows; AddDamage queues the hole under the
hole scale and hits the hull through shields.
"""
import pytest

import App
import _dauntless_host as _h

from engine.appc import (combat, death_cascade, effect_queue, presentation_rng,
                         ship_death, splash_damage, visible_damage)
from engine.appc.math import TGPoint3
from engine.appc.objects import DamageableObject
from engine.appc.subsystems import HullSubsystem
from tests.helpers import beam_vectors as bv
from tests.helpers import event_posts

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_native_death_throes.py::"
    "test_a_split_distance_splash_is_the_recorded_splash":
        "test_native_death_throes.py::"
        "test_a_split_distance_splash_matches_the_python",
    "test_native_death_throes.py::test_the_blast_scale_is_the_recorded_scale":
        "test_native_death_throes.py::"
        "test_the_blast_scale_matches_the_python",
    "test_native_death_throes.py::test_the_duration_is_the_recorded_duration":
        "test_native_death_throes.py::test_the_duration_matches_the_python",
    "test_native_death_throes.py::test_the_plan_is_the_recorded_plan":
        "test_native_death_throes.py::test_the_plan_matches_the_python",
    "test_native_death_throes.py::"
    "test_the_plan_on_bc_stream_draws_as_recorded":
        "test_native_death_throes.py::"
        "test_the_plan_on_bc_stream_draws_as_the_python",
    "test_native_death_throes.py::test_the_splash_is_the_recorded_splash":
        "test_native_death_throes.py::test_the_splash_matches_the_python",
    "test_native_death_throes.py::"
    "test_the_splash_weight_is_the_recorded_weight":
        "test_native_death_throes.py::"
        "test_the_splash_weight_matches_the_python",
})

_WANTS = []


@pytest.fixture(autouse=True)
def _oracle_answers(request):
    """This test's stream of the deleted frozen Python's answers, recorded
    (rule (b): the want from the vector, the got from C, compared by the
    test's own assertion)."""
    from tests.helpers import contract_vectors as cv
    # Closed only if the test passed (a failed one said why: one
    # report; a skipped or xfailed one asked an unknown part).
    yield from cv.stream(request, _WANTS, bv.Wants("apply_hit"))


def _want(label):
    """The frozen Python's next answer (recorded)."""
    return _WANTS[-1](label)


@pytest.fixture(autouse=True)
def _clean():
    for m in (effect_queue, ship_death, visible_damage):
        m.reset()
    yield
    _h._test_death_spy(None)
    for m in (effect_queue, ship_death, visible_damage):
        m.reset()
    for name in ("throes_splash", "throes_death"):
        if App.g_kSetManager.GetSet(name) is not None:
            App.g_kSetManager.DeleteSet(name)


class _Script:
    """A scripted stream: the values in order (cycled), each call logged."""

    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    def __call__(self, n):
        v = self.values[len(self.calls) % len(self.values)]
        self.calls.append(n)
        return v


def _ship(name, x=0.0, hull=1000.0):
    ship = App.ShipClass_Create(name)
    h = HullSubsystem("Hull")
    h.SetMaxCondition(hull)
    h.SetCritical(1)
    ship.SetHull(h)
    ship.SetTranslateXYZ(x, 0.0, 0.0)
    ship.SetRadius(1.0)
    return ship


# ── The Python is gone ──────────────────────────────────────────────────────

def test_the_names_are_the_c_bindings():
    assert death_cascade.roll_duration is _h.death_roll_duration
    assert death_cascade.plan is _h.death_plan
    assert death_cascade.begin is _h.death_begin_plan
    assert death_cascade.roll_blast_scale is _h.death_roll_blast_scale
    assert death_cascade._fire_blast is _h.death_fire_blast
    assert ship_death.begin is _h.death_ship_begin
    assert ship_death.deliver_splash is _h.death_deliver_splash
    assert ship_death._out_of_action is _h.death_out_of_action
    assert ship_death._remove is _h.death_remove
    assert ship_death.retire is _h.death_retire
    assert splash_damage.apply is _h.death_splash_apply
    # No engine name for the falloff (checkpoint A sweep A3, m13): the C
    # splash calls damage.h splash_falloff itself; tests reach it through
    # _h.death_splash_weight.
    assert not hasattr(combat, "_splash_weight")
    assert visible_damage.queue_world_hole is _h.death_queue_world_hole
    assert not hasattr(visible_damage, "hole_scale")
    assert type(DamageableObject.__dict__["AddDamage"]).__name__ == \
        "method_descriptor"
    assert death_cascade.THROES_MIN == 5.0 and death_cascade.MAX_BLASTS == 200


# ── Draw for draw against the frozen Python ─────────────────────────────────

@pytest.mark.parametrize("duration", [0.0, 0.1, 4.0, 5.0, 9.97, 15.0])
@pytest.mark.parametrize("values", [[0], [1], [3, 0, 2, 1], [2, 3]])
def test_the_plan_is_the_recorded_plan(duration, values):
    a = _Script(values)
    got = death_cascade.plan(duration, a)
    want, calls = _want("plan")
    assert [t.hex() for t in got] == [t.hex() for t in want]
    assert tuple(a.calls) == tuple(calls)


def test_the_plan_on_bc_stream_draws_as_recorded():
    App.g_kSystemWrapper.SetRandomSeed(7)
    got = death_cascade.plan(12.5)
    want = _want("plan")
    assert [t.hex() for t in got] == [t.hex() for t in want]


@pytest.mark.parametrize("values", [[0, 0], [599, 1000], [600, 7], [899, 500],
                                    [900, 1], [999, 1000]])
def test_the_blast_scale_is_the_recorded_scale(values):
    a = _Script(values)
    got = death_cascade.roll_blast_scale(a)
    want, calls = _want("roll_blast_scale")
    assert got.hex() == want.hex()
    assert tuple(a.calls) == tuple(calls) == (1000, 1001)


def test_the_blast_scale_reads_the_dial_at_use():
    try:
        death_cascade.set_big_tier_chance(0.4)
        for v in ([0, 3], [650, 900], [999, 2]):
            got = death_cascade.roll_blast_scale(_Script(v))
            want = _want("roll_blast_scale")
            assert got.hex() == want.hex()
    finally:
        death_cascade.reset_blast_size_tiers()


@pytest.mark.parametrize("life", [None, 4.0, 1.0e6, 1.0e6 + 1.0])
def test_the_duration_is_the_recorded_duration(life):
    ship = _ship("Doomed")
    if life is not None:
        ship.SetLifeTime(life)
    a = _Script([37])
    got = death_cascade.roll_duration(ship, a)
    want, calls = _want("roll_duration")
    assert got.hex() == want.hex()
    assert tuple(a.calls) == tuple(calls)


@pytest.mark.parametrize("args", [(0.3, 0.15, 0.0), (0.3, 0.15, 0.375),
                                  (0.3, 0.15, 0.45), (0.0, 0.2, 0.1),
                                  (0.5, 0.0, 0.1), (1.7, 3.3, 2.9)])
def test_the_splash_weight_is_the_recorded_weight(args):
    want = _want("splash_weight")
    assert _h.death_splash_weight(*args).hex() == want.hex()


def test_the_splash_is_the_recorded_splash(monkeypatch):
    """The C splash hits through combat.apply_hit (by name), held to the
    frozen Python's hits (recorded) with every argument by .hex()."""
    src = _ship("Source", 0.0)
    src.SetSplashDamage(400.0, 6.0)
    near = _ship("Near", 2.5)
    edge = _ship("Edge", 6.5)
    _far = _ship("Far", 40.0)
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "throes_splash")
    for s in (src, near, edge, _far):
        pset.AddObjectToSet(s, s.GetName())
    hits = []

    def spy(target, amount, point, **kw):
        hits.append((target.GetName(), float(amount).hex(),
                     tuple(float(c).hex() for c in (point.x, point.y, point.z)),
                     kw["normal"], kw["weapon_type"], kw["splash_radius"],
                     kw["bypass_shields"], kw["source"] is src))
    monkeypatch.setattr(combat, "apply_hit", spy)
    splash_damage.apply(src)
    got = list(hits)
    want = _want("splash_hits")
    assert tuple(got) == want and [h[0] for h in got] == ["Near", "Edge"]


@pytest.mark.parametrize("x", [3.0000112999999815, 3.0000497999999185],
                         ids=["impact_point", "splash_band"])
def test_a_split_distance_splash_is_the_recorded_splash(monkeypatch, x):
    """The splash band's distance and the impact point's are `** 0.5` as the
    deleted Python's (cb::py_pow), never a sqrt fold: at a distance whose
    libm pow and sqrt differ by an ulp (d2 = x**2 + 1) the hit's amount and
    point are the frozen Python's bit for bit. The first x splits the
    impact point (its trace direction), the second the band's falloff
    weight, so each site has its own case (T20 slice 20-Xa fix round 1;
    20-Xa reviews X I-2 / Y I-4)."""
    import math
    y = 1.0
    d2 = x * x + y * y
    assert d2 ** 0.5 != math.sqrt(d2)               # the input splits
    src = _ship("Source", 0.0)
    src.SetSplashDamage(400.0, 6.0)
    split = _ship("Split", 0.0)
    split.SetTranslateXYZ(x, y, 0.0)
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "throes_splash")
    for s in (src, split):
        pset.AddObjectToSet(s, s.GetName())
    hits = []

    def spy(target, amount, point, **kw):
        hits.append((target.GetName(), float(amount).hex(),
                     tuple(float(c).hex() for c in (point.x, point.y, point.z))))
    monkeypatch.setattr(combat, "apply_hit", spy)
    splash_damage.apply(src)
    got = list(hits)
    want = _want("splash_hits")
    assert [h[0] for h in got] == ["Split"]
    assert tuple(got) == want


# ── Real ships ──────────────────────────────────────────────────────────────

def test_a_death_begins_once_explodes_with_the_killer_and_splashes(monkeypatch):
    victim = _ship("Victim", 0.0)
    victim.SetSplashDamage(300.0, 5.0)
    neighbour = _ship("Neighbour", 2.0)
    killer = _ship("Killer", 30.0)
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "throes_death")
    for s in (victim, neighbour, killer):
        pset.AddObjectToSet(s, s.GetName())
    events = []

    def spy(evt, _orig):
        if evt.GetEventType() == App.ET_OBJECT_EXPLODING:
            events.append((evt.GetSource(), evt.GetFiringPlayerID()))
        return _orig(evt)
    event_posts.observe(monkeypatch, spy)
    hull_before = neighbour.GetHull().GetCondition()
    ship_death.begin(victim, killer=killer)
    ship_death.begin(victim, killer=killer)       # idempotent
    (e,) = ship_death.entries()
    assert e["ship"] is victim and e["phase"] == "throes"
    assert 5.0 <= e["time_left"] < 15.0
    assert e["cascade"]["blasts"][0] == 0.0
    assert victim.IsDying() == 1
    assert events == [(victim, killer.GetObjID())]
    assert neighbour.GetHull().GetCondition() == hull_before   # at the boundary
    effect_queue.boundary()
    assert neighbour.GetHull().GetCondition() < hull_before
    assert killer.GetHull().GetCondition() == 1000.0           # out of reach


def test_retire_marks_dead_and_removes_from_the_set():
    ship = _ship("Gone")
    pset = App.SetClass_Create()
    pset.AddObjectToSet(ship, "Gone")
    ship_death.retire(ship)
    assert ship.IsDead() == 1
    assert pset.GetObject("Gone") is None


def test_add_damage_queues_the_scaled_hole_and_hits_through_shields():
    ship = _ship("Hit")
    hull = ship.GetHull()
    p = TGPoint3(0.0, 1.0, 0.0)
    ship.AddDamage(p, 0.5, 120.0)
    (e,) = visible_damage.entries()
    assert e["kind"] == "world" and e["influ"] == 0.5 and e["strength"] == 120.0
    assert hull.GetCondition() < 1000.0
    visible_damage.reset()
    prev = _h.death_hole_scale(2.0)
    try:
        DamageableObject().AddDamage(p, 0.5, 120.0)        # no ship: hole only
        (e,) = visible_damage.entries()
        assert e["influ"] == 1.0 and e["strength"] == 240.0
    finally:
        _h.death_hole_scale(prev)
    with pytest.raises(TypeError):
        ship.AddDamage(p, 0.5)


def test_a_damaging_blast_damages_first_and_a_showing_one_draws_p(monkeypatch):
    ship = _ship("Blasted")
    seen = []
    monkeypatch.setattr(death_cascade, "_debris_explosion",
                        lambda s, point, size: seen.append(("fx", size)))
    monkeypatch.setattr(death_cascade, "_light",
                        lambda s, size: seen.append(("light", size)))
    monkeypatch.setattr(death_cascade, "_death_sound",
                        lambda s: seen.append(("sound",)))
    # The damage roll comes first: 0 < 3 damages; the size draws 0 then 0.
    damaging = _Script([0, 0, 0])
    death_cascade._fire_blast(ship, True, damaging)
    assert damaging.calls == [10, 1000, 1001]
    assert [e["kind"] for e in visible_damage.entries()] == ["world"]
    m = 0.7                                        # tier 0, low end
    assert seen == [("fx", 1.0 * 0.25 * m), ("light", 1.0 * 0.25 * m),
                    ("sound",)]
    visible_damage.reset()
    del seen[:]
    showing = _Script([9])
    death_cascade._fire_blast(ship, False, showing)
    assert showing.calls == [10]                   # the rest is P's
    assert visible_damage.entries() == []
    assert [s[0] for s in seen] == ["fx", "light"]


def test_a_blast_that_raises_is_swallowed(monkeypatch):
    """Swallowed through the C log_swallowed (Ruling OVR-1 slice 4c: a
    direct call, seen at its TEST-ONLY observer; a patch of
    dev_mode.log_swallowed is not called)."""
    import _dauntless_host as _h
    from engine import dev_mode
    ship = _ship("Fragile")
    logged = []
    patched = []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda ctx, e=None: patched.append(ctx))
    _h.dev_set_swallow_observer(lambda ctx, e, body: logged.append(ctx))

    def boom(*a):
        raise RuntimeError("no fx")
    monkeypatch.setattr(death_cascade, "_debris_explosion", boom)
    try:
        death_cascade._fire_blast(ship, False, _Script([0, 0, 0]))
    finally:
        _h.dev_set_swallow_observer(None)
    assert logged == ["death cascade blast"]
    assert patched == []
    assert [e["kind"] for e in visible_damage.entries()] == ["world"]


def test_the_presentation_scope_is_closed_after_a_blast(monkeypatch):
    ship = _ship("Scoped")
    monkeypatch.setattr(death_cascade, "_debris_explosion",
                        lambda *a: None)
    monkeypatch.setattr(death_cascade, "_light", lambda *a: None)
    death_cascade._fire_blast(ship, False, _Script([9]))
    assert not presentation_rng.in_scope()


def test_the_walk_calls_the_c_blast_destroyed_and_remove(monkeypatch):
    """The death walk's blast, ET_OBJECT_DESTROYED broadcast and hulk
    removal are the C functions (Task 12 slice 3d): a module attribute
    replaced later is never called by the walk."""
    called = []
    for mod, name in ((death_cascade, "_fire_blast"),
                      (ship_death, "_broadcast_destroyed"),
                      (ship_death, "_remove")):
        monkeypatch.setattr(mod, name,
                            lambda *a, _n=name, **k: called.append(_n))
    seen = []
    monkeypatch.setattr(death_cascade, "_debris_explosion",
                        lambda s, point, size, rand=None: seen.append(s))
    monkeypatch.setattr(death_cascade, "_light", lambda s, size: None)
    monkeypatch.setattr(death_cascade, "_death_sound", lambda s: None)
    destroyed = []

    def spy(evt, _orig):
        if evt.GetEventType() == App.ET_OBJECT_DESTROYED:
            destroyed.append(evt.GetSource())
        return _orig(evt)
    event_posts.observe(monkeypatch, spy)
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "throes_death")
    ships = [_ship("Hulk%d" % i) for i in range(_h.DEATH_MAX_HULKS + 1)]
    for s in ships:
        pset.AddObjectToSet(s, s.GetName())
        _h.death_begin(s, 0.1, [0.0], None)
    ship_death.advance(0.25)
    assert called == []
    assert seen == ships
    assert destroyed == ships
    assert pset.GetObject("Hulk0") is None          # the oldest, evicted
    assert pset.GetObject(ships[-1].GetName()) is ships[-1]


# ── The final barrage (Ruling OVR-1 slice 4d: death_native.h fire_final) ─────

class _FinalSet:
    def __init__(self, log):
        self.log = log

    def GetEffectRoot(self):
        self.log.append(("GetEffectRoot",))
        return "root"


class _FinalShip:
    """A double: native code calls its attributes (no App class)."""

    def __init__(self, log, radius=4):
        self.log = log
        self.radius = radius
        self.points = 0

    def GetRadius(self):
        self.log.append(("GetRadius",))
        return self.radius

    def GetContainingSet(self):
        self.log.append(("GetContainingSet",))
        return _FinalSet(self.log)

    def GetRandomPointOnModel(self):
        self.points += 1
        self.log.append(("point", self.points, presentation_rng.in_scope()))
        return "p%d" % self.points


def _final_effects(monkeypatch, log, level):
    import sys
    import types
    made = []

    def builder(kind):
        def build(*args):
            made.append(len(made) + 1)
            n = made[-1]
            log.append((kind, n, args, tuple(type(a).__name__ for a in args),
                        presentation_rng.in_scope()))
            return types.SimpleNamespace(
                n=n, Play=lambda: log.append(("Play", n,
                                              presentation_rng.in_scope())))
        return build
    monkeypatch.setitem(sys.modules, "Effects", types.SimpleNamespace(
        CreateDebrisSparks=builder("sparks"),
        CreateDebrisExplosion=builder("explosion")))
    monkeypatch.setattr(App, "EffectController_GetEffectLevel",
                        lambda: log.append(("level",)) or level)
    monkeypatch.setattr(death_cascade, "_tune",
                        lambda a, puffs: log.append(("tune", a.n, puffs)))
    monkeypatch.setattr(death_cascade, "_light",
                        lambda s, size: log.append(("light", size,
                                                    type(size).__name__)))
    monkeypatch.setattr(death_cascade, "_death_sound",
                        lambda s: log.append(("sound", s.radius)))


@pytest.mark.parametrize("level,count", [
    (App.EffectController.LOW, 2), (App.EffectController.MEDIUM, 4),
    (App.EffectController.HIGH, 4)])
def test_the_final_barrage_calls_in_the_pinned_order(
        monkeypatch, level, count):
    """The deleted Python _fire_final, call for call: the radius, the set's
    effect root, the level, then in the presentation scope the sparks and
    `count` explosions (each point read before its builder), then outside it
    _tune(PUFFS_MAX) per explosion, Play in list order, _light, _death_sound."""
    log = []
    _final_effects(monkeypatch, log, level)
    death_cascade._fire_final(_FinalShip(log))
    expected = [("GetRadius",), ("GetContainingSet",), ("GetEffectRoot",),
                ("level",), ("point", 1, True),
                ("sparks", 1, (1.0, "p1", 0, "root"),
                 ("float", "str", "int", "str"), True)]
    for i in range(count):
        expected += [("point", i + 2, True),
                     ("explosion", i + 2, (4.0, 1.5, "p%d" % (i + 2), 1, "root"),
                      ("float", "float", "str", "int", "str"), True)]
    expected += [("tune", n, death_cascade.PUFFS_MAX) for n in range(2, count + 2)]
    expected += [("Play", n, False) for n in range(1, count + 2)]
    expected += [("light", 4.0, "float"), ("sound", 4)]
    assert log == expected
    assert not presentation_rng.in_scope()


def test_a_setless_ship_builds_with_no_effect_root(monkeypatch):
    log = []
    _final_effects(monkeypatch, log, App.EffectController.LOW)
    ship = _FinalShip(log)
    ship.GetContainingSet = lambda: None
    death_cascade._fire_final(ship)
    built = [e for e in log if e[0] in ("sparks", "explosion")]
    assert [e[2][-1] for e in built] == [None, None, None]


def test_the_final_barrage_draws_only_the_presentation_stream(monkeypatch):
    """Every draw the barrage makes (the points, the SDK builders) is P's:
    BC's stream is untouched."""
    monkeypatch.setattr(death_cascade, "_light", lambda s, size: None)
    monkeypatch.setattr(death_cascade, "_death_sound", lambda s: None)
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "throes_final")
    ship = _ship("Finale")
    pset.AddObjectToSet(ship, "Finale")
    logged = []
    _h.dev_set_swallow_observer(lambda ctx, e, body: logged.append((ctx, e)))
    before = _h.rng_state()
    p_before = presentation_rng.state()
    try:
        death_cascade._fire_final(ship)
    finally:
        _h.dev_set_swallow_observer(None)
        App.g_kSetManager.DeleteSet("throes_final")
    assert logged == []
    assert _h.rng_state() == before
    assert presentation_rng.state() != p_before


def test_the_final_barrage_is_the_c_function():
    assert death_cascade._fire_final is _h.death_fire_final


def test_a_final_barrage_that_raises_is_swallowed(monkeypatch):
    """One swallow, "death cascade final barrage", through the C
    log_swallowed (a patch of dev_mode.log_swallowed is not called)."""
    from engine import dev_mode
    log = []
    _final_effects(monkeypatch, log, App.EffectController.LOW)
    ship = _FinalShip(log)

    def boom():
        raise RuntimeError("no radius")
    ship.GetRadius = boom
    patched, logged = [], []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda ctx, e=None: patched.append(ctx))
    _h.dev_set_swallow_observer(
        lambda ctx, e, body: logged.append((ctx, type(e).__name__)))
    try:
        death_cascade._fire_final(ship)
    finally:
        _h.dev_set_swallow_observer(None)
    assert logged == [("death cascade final barrage", "RuntimeError")]
    assert patched == []
    assert log == []


def test_the_final_observer_sees_every_call_around_the_body(monkeypatch):
    """TEST ONLY (death_set_final_observer): fn(ship, body) replaces the
    barrage; body(ship) is the real one. It sees the walk's call and a
    Python caller's; None clears it."""
    log = []
    _final_effects(monkeypatch, log, App.EffectController.LOW)
    seen = []
    _h.death_set_final_observer(lambda ship, body: seen.append(ship))
    try:
        a, b = _FinalShip(log), _FinalShip(log)
        _h.death_begin(a, 0.25, [], None)
        ship_death.advance(0.25)
        death_cascade._fire_final(b)
        assert seen == [a, b]
        assert log == []
        _h.death_set_final_observer(lambda ship, body: body(ship))
        death_cascade._fire_final(b)
        assert ("light", 4.0, "float") in log
    finally:
        _h.death_set_final_observer(None)
    del log[:]
    death_cascade._fire_final(b)
    assert seen == [a, b] and ("sound", 4) in log


def test_the_walk_calls_the_c_final_barrage(monkeypatch):
    """Option A: a patch of death_cascade._fire_final is never called by
    the walk, which runs the C barrage (seen by its effects)."""
    log = []
    _final_effects(monkeypatch, log, App.EffectController.LOW)
    patched = []
    monkeypatch.setattr(death_cascade, "_fire_final",
                        lambda ship: patched.append(ship))
    ship = _FinalShip(log)
    _h.death_begin(ship, 0.25, [], None)
    ship_death.advance(0.25)
    assert patched == []
    assert ("sparks", 1, (1.0, "p1", 0, "root"),
            ("float", "str", "int", "str"), True) in log
    assert ("sound", 4) in log
