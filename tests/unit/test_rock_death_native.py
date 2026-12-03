"""rocks.death.begin is C (T20 slice 20-R2; native/src/host/rocks_native.h
THE ROCK DEATH): the deleted Python begin and _life (tests/helpers/
rock_death_oracle.py, frozen, deleted since) are the specification: their
scenes, what a rock death does in order (the events posted, the swallows logged, the
break-up's call, the dying table, the flags), were recorded as
tests/fixtures/rock_plan_vectors.json.gz (one stream per test,
tests/helpers/answer_stream.py; C runtime phase 2 hygiene slice 2.12), and
the C begin is held to them scene for scene.
"""
import math

import pytest

import _dauntless_host as _h

import App
from tests.helpers import event_posts, rock_breakup_seam
from tests.helpers import answer_stream as ans
from tests.helpers import beam_vectors as bv
from tests.helpers import swallow_observer
from tests.unit.test_rock_class import _make

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_rock_death_native.py::"
    "test_begin_is_the_recorded_begin_scene_for_scene":
        "test_rock_death_native.py::"
        "test_begin_is_the_deleted_python_scene_for_scene",
})

_SETS = ("RockNative", "RockNative 2")


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "rock_plan", "death")


@pytest.fixture(autouse=True)
def _fresh():
    from engine.rocks import death
    death.reset()
    yield
    death.reset()
    for name in _SETS:
        if App.g_kSetManager.GetSet(name) is not None:
            App.g_kSetManager.DeleteSet(name)


def _in_set(obj, name, set_name="RockNative"):
    pSet = App.g_kSetManager.GetSet(set_name)
    if pSet is None:
        pSet = App.SetClass_Create()
        App.g_kSetManager.AddSet(pSet, set_name)
    pSet.AddObjectToSet(obj, name)
    return pSet


# A death script by the SDK's route (SetDeathScript: the C RunDeathScript
# resolves it), standing in for an instance override, which native code
# never asks.
_script = {"fn": None}


def _death_script(obj):
    if _script["fn"] is not None:
        _script["fn"](obj)


def _set_script(monkeypatch, rock, fn):
    monkeypatch.setitem(_script, "fn", fn)
    rock.SetDeathScript(__name__ + "._death_script")


def _trace(monkeypatch, scene):
    """Run `scene()` (it calls the C entry, :func:`_begin`) and return every
    observable step, in order."""
    from engine.rocks import death
    rows = []
    labels = {}

    def label(o):
        if o is None:
            return None
        return labels.setdefault(id(o), "obj%d" % len(labels))

    def post(evt, body):
        rows.append(("event", bv.event_name(evt.GetEventType()),
                     label(evt.GetSource()),
                     label(evt.GetDestination())))
        return body(evt)
    with monkeypatch.context() as mp:
        event_posts.observe(mp, post)
        swallow_observer.intercept(
            mp, lambda ctx, e: rows.append(("swallow", ctx, type(e).__name__,
                                            str(e))))
        rock_breakup_seam.install_breakup(
            mp, lambda r, s, n, k, body: rows.append(
                ("breakup", label(r), label(s), n, label(k))))
        objs = scene()
    for o in objs:
        if o is None:
            continue
        rows.append(("state", label(o), o.IsDying(), o.IsDead(),
                     o.CanCollide()))
    rows.append(("dying", [(label(e["rock"]), e["time_left"].hex())
                           for e in death.entries()]))
    return rows


def _begin(*args):
    """THE ROCK DEATH's C entry (rocks.death.begin), as the scenes call it."""
    from engine.rocks import death
    death.begin(*args)


def _plain():
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    _begin(rock)
    return [rock]


def _with_killer():
    rock, killer = _make(App.GENUS_ASTEROID), _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    _in_set(killer, "Asteroid 2")
    _begin(rock, killer)
    return [rock, killer]


def _setless():
    rocks = [_make(App.GENUS_ASTEROID) for _ in range(3)]
    for r in rocks:
        _begin(r)
    return rocks


def _again():
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    _begin(rock)
    _begin(rock)
    return [rock]


def _dead():
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    rock.SetDead()
    _begin(rock)
    return [rock]


def _none():
    _begin(None)
    return []


def _life_set(life):
    def scene():
        rock = _make(App.GENUS_ASTEROID)
        _in_set(rock, "Asteroid 1")
        rock.SetLifeTime(life)
        _begin(rock)
        return [rock]
    return scene


def _script_scene(fn):
    def scene():
        rock = _make(App.GENUS_ASTEROID)
        _in_set(rock, "Asteroid 1")
        _script["fn"] = fn
        rock.SetDeathScript(__name__ + "._death_script")
        try:
            _begin(rock)
        finally:
            _script["fn"] = None
        return [rock]
    return scene


def _raises(obj):
    raise RuntimeError("script boom")


def _breakup_raises():
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    import pytest as _pt
    with _pt.MonkeyPatch.context() as mp:
        def boom(r, s, n, k, body):
            raise ValueError("breakup boom")
        rock_breakup_seam.install_breakup(mp, boom)
        _begin(rock)
    return [rock]


_SCENES = {
    "plain": _plain,
    "killer": _with_killer,
    "setless": _setless,
    "again": _again,
    "dead": _dead,
    "none": _none,
    "life 2": _life_set(2.0),
    "life unset": _life_set(1.0e6),
    "life nan": _life_set(math.nan),
    "life zero": _life_set(0.0),
    "script sets life": _script_scene(lambda o: o.SetLifeTime(0.25)),
    "script raises": _script_scene(_raises),
    "script dies": _script_scene(lambda o: o.SetDead()),
    "breakup raises": _breakup_raises,
}


@pytest.mark.parametrize("scene", sorted(_SCENES))
def test_begin_is_the_recorded_begin_scene_for_scene(monkeypatch, scene):
    got = _trace(monkeypatch, _SCENES[scene])
    ans.hold("trace", got)


def test_begin_is_the_c_entry():
    from engine.rocks import death
    assert death.begin is _h.rock_death_begin_entry
    assert "_life" not in vars(death)
    assert "_warned_setless" not in vars(death)


def test_the_death_check_calls_the_c_begin_not_the_module_name(monkeypatch):
    """death_native's begin_death calls the C body directly: a raw patch of
    rocks.death.begin is not called by a hull death."""
    from engine.appc import effect_queue
    from engine.rocks import death
    called = []
    monkeypatch.setattr(death, "begin", lambda *a, **k: called.append(a))
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    rock.DamageSystem(rock.GetHull(), 1e9)
    effect_queue.boundary()
    assert called == []
    assert death.is_dying_rock(rock)


def test_the_death_script_runs_once_in_the_presentation_scope(monkeypatch):
    from engine.appc import presentation_rng
    from engine.rocks import death
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    seen = []
    _set_script(monkeypatch, rock,
                lambda obj: seen.append(presentation_rng.in_scope()))
    death.begin(rock)
    death.begin(rock)
    assert seen == [True]
    assert not presentation_rng.in_scope()


def test_an_override_is_not_asked():
    """THE RULE: the rock's C methods, never a Python override."""
    from engine.rocks import death
    from engine.appc.ships import ShipClass
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")

    def loud(self, *a, **k):
        raise AssertionError("override asked")

    class _Loud(ShipClass):
        pass
    rock.__class__ = _Loud
    for name in ("IsDead", "SetDying", "GetContainingSet", "GetName",
                 "RunDeathScript", "SetCollisionsOn", "GetLifeTime"):
        setattr(_Loud, name, loud)
    death.begin(rock)
    assert death.is_dying_rock(rock)


def test_a_rock_that_is_no_object_class_is_refused():
    from engine.rocks import death

    class _Rock:
        def IsDead(self): return 0
    with pytest.raises(TypeError, match="ObjectClass"):
        death.begin(_Rock())
    assert death.entries() == []


def test_begin_refuses_off_main_before_anything(monkeypatch):
    from engine.rocks import death
    from tests.helpers import main_thread
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    seen = []
    event_posts.observe(monkeypatch, lambda evt, body: seen.append(evt))
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match="rock_death.begin.*main thread"):
            death.begin(rock)
    assert seen == [] and death.entries() == []
    assert rock.IsDying() == 0 and rock.CanCollide() == 1


def test_a_death_script_that_moves_the_rock_row_lands_every_write(monkeypatch):
    """The death script runs Python that grows the Object table (row
    growth): every write after it lands on the rock's moved row."""
    from engine.appc.objects import DamageableObject
    from engine.rocks import death
    from tests.helpers import row_growth
    rock = _make(App.GENUS_ASTEROID)
    _in_set(rock, "Asteroid 1")
    mover = row_growth.Mover(0, _h.handle_of(rock), DamageableObject)
    _set_script(monkeypatch, rock, lambda obj: mover._move())
    death.begin(rock)
    assert mover.moved
    assert rock.IsDying() == 1 and rock.CanCollide() == 0
    assert [e["rock"] for e in death.entries()] == [rock]


def test_the_set_less_warning_is_once_per_reset():
    from engine.rocks import death
    logged = []
    import pytest as _pt
    with _pt.MonkeyPatch.context() as mp:
        swallow_observer.intercept(mp, lambda ctx, e: logged.append(ctx))
        death.begin(_make(App.GENUS_ASTEROID))
        death.begin(_make(App.GENUS_ASTEROID))
        death.reset()
        death.begin(_make(App.GENUS_ASTEROID))
    assert logged.count("set-less dying rock: no breakup") == 2


def test_a_swallowed_break_up_or_death_script_logs_its_site(monkeypatch):
    """The site labels a rock death's swallows log, which the vectors
    compare by tag only (tests/helpers/vector_outcome.py, slice 5W): the
    break-up's and the death script's (named by its script)."""
    rows = _trace(monkeypatch, _breakup_raises)
    assert ("swallow", "rock breakup", "ValueError", "breakup boom") in rows
    rows = _trace(monkeypatch, _script_scene(_raises))
    assert ("swallow", "run death script %s._death_script" % __name__,
            "RuntimeError", "script boom") in rows
