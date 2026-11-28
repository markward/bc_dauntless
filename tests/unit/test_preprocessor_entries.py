"""C runtime phase 2 Task 18 (plan Task 18; spec docs/superpowers/specs/
2026-11-21-c-runtime-phase2-native-objects-design.md): the stock
preprocessor wrappers are C callables, as FireScript's Update is
(``make_fire_update``, tests/unit/test_fire_update_callable.py).

* ``_native_select_class(SelectTarget).GetTargetRating`` is
  ``_dauntless_host.make_target_rating(base)``;
  ``_phased_avoidance_class(AvoidObstacles).TestCourseOverride`` is
  ``_dauntless_host.make_test_course_override(base, non_lethal)``. Each is
  the deleted Python wrapper (and, for the avoidance, the deleted
  ``_native_test_course_override`` body) statement for statement; the
  frozen Python copies' answers are the reference, recorded as cases of
  tests/fixtures/fire_glue_vectors.json.gz while they still agreed with the
  C (C runtime phase 2 hygiene Task 2 slice 2.1; tests/helpers/
  fire_vectors.py).
* The stock-identity gate stays Python's to decide [SDK-forced]: a mod's
  preprocessor runs the SDK Python, a stock one runs native.
* The App methods both native bodies call are the C functions the method
  table installed (method_table.h THE RULE): a Python patch or override of
  one reaches Python callers only.
"""
from tests.helpers import sub_members as _sm
import inspect
import random
import types

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
import AI.Preprocessors as pp

from engine.appc import ai_native, ai_optimized
from engine.appc import math as appc_math
from engine.appc.planet import Planet_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShieldSubsystem
from tests.helpers import contract_vectors as cv
from tests.helpers import fire_vectors
from tests.helpers import preprocessor_glue_oracle as oracle
from tests.unit import test_native_avoid_scan as avoid_scenes
from tests.unit import test_native_target_rating as rating_scenes


def _reset_app_state():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(ai_native, "_force_python", False)
    _reset_app_state()
    ai_native.reset_stats()
    yield
    _h.ai_memo_force_off(False)
    _reset_app_state()


@pytest.fixture(params=("memos_on", "memos_off"))
def memos(request):
    _h.ai_memo_force_off(request.param == "memos_off")
    yield request.param
    _h.ai_memo_force_off(False)


def _select_cls():
    return ai_optimized._native_select_class(pp.SelectTarget)


def _avoid_cls():
    return ai_optimized._phased_avoidance_class(pp.AvoidObstacles)


def _oracle_rating():
    return oracle.target_rating(pp.SelectTarget)


def _oracle_course():
    return oracle.course_override(
        ai_optimized._non_lethal_class(pp.AvoidObstacles))


def _recording() -> bool:
    """RECORD TIME ONLY: the frozen glue's answers are collected inline."""
    return cv.recording(fire_vectors.FIRE_GLUE)


def _case(name, got, ref):
    """`got` (the C's answers) held to case ``preproc/<name>`` of
    tests/fixtures/fire_glue_vectors.json.gz (recorded from `ref`, the
    frozen glue's)."""
    fire_vectors.case(fire_vectors.FIRE_GLUE, "preproc/" + name,
                      lambda: got, reference=lambda: ref)


def _stats_delta(before, after):
    out = {}
    for kind in after:
        a, b = after[kind], before[kind]
        out[kind] = (a["native"] - b["native"], a["python"] - b["python"],
                     {k: v - b["reasons"].get(k, 0)
                      for k, v in a["reasons"].items()
                      if v != b["reasons"].get(k, 0)},
                     {k: v - b["counts"].get(k, 0)
                      for k, v in a["counts"].items()
                      if v != b["counts"].get(k, 0)})
    return out


def _counted(fn):
    """(outcome, the ai_native counter change) of one call."""
    before = ai_native.stats()
    got = rating_scenes._outcome(fn)
    return got, _stats_delta(before, ai_native.stats())


# ── The callables ───────────────────────────────────────────────────────────

def test_get_target_rating_is_the_c_callable():
    fn = _select_cls().__dict__["GetTargetRating"]
    assert type(fn).__name__ == "TargetRating"
    assert fn._dauntless_native_entry is True
    assert fn.__wrapped__ is pp.SelectTarget.GetTargetRating
    assert inspect.signature(fn) == \
        inspect.signature(pp.SelectTarget.GetTargetRating)
    for name in ("__name__", "__qualname__", "__doc__", "__module__"):
        assert getattr(fn, name) == \
            getattr(pp.SelectTarget.GetTargetRating, name), name


def test_test_course_override_is_the_c_callable():
    fn = _avoid_cls().__dict__["TestCourseOverride"]
    assert type(fn).__name__ == "CourseOverride"
    assert fn._dauntless_native_entry is True
    assert fn.__wrapped__ is pp.AvoidObstacles.TestCourseOverride
    assert inspect.signature(fn) == \
        inspect.signature(pp.AvoidObstacles.TestCourseOverride)


@pytest.mark.parametrize("cls_of, name", [
    (_select_cls, "GetTargetRating"), (_avoid_cls, "TestCourseOverride")])
def test_the_callables_bind_like_functions(cls_of, name):
    cls = cls_of()
    fn = cls.__dict__[name]
    assert getattr(cls, name) is fn
    assert fn.__get__(None, cls) is fn
    inst = cls.__new__(cls)
    bound = getattr(inst, name)
    assert isinstance(bound, types.MethodType)
    assert bound.__func__ is fn and bound.__self__ is inst


def test_the_python_bodies_left_the_engine():
    """No Python copy of the moved glue is left in engine/ (the frozen
    oracle lives in tests/helpers)."""
    for name in ("_native_test_course_override", "_bindings", "_BINDINGS"):
        assert not hasattr(ai_optimized, name), name
    # The direct bindings stay (tests and the oracle call them).
    assert callable(_h.combat_ai_avoid_scan)
    assert callable(_h.combat_ai_target_rating)


def test_the_new_bindings_are_required():
    from engine.appc import native_combat as nc
    assert {"make_target_rating", "make_test_course_override"} <= \
        set(nc._REQUIRED_BINDINGS)


def test_the_factories_want_classes():
    with pytest.raises(TypeError):
        _h.make_target_rating(object())
    with pytest.raises(TypeError):
        _h.make_test_course_override(object(), pp.AvoidObstacles)
    with pytest.raises(TypeError):
        _h.make_test_course_override(pp.AvoidObstacles, object())


# ── GetTargetRating against the frozen oracle ───────────────────────────────

def test_target_rating_equals_the_oracle_on_random_scenes(memos):
    rng = random.Random(20261122)
    scene = rating_scenes._Scene(rng)
    native = 0
    answers, ref = [], []
    for pair in range(300):
        if pair % 10 == 0:
            scene.shuffle()
        rater = rng.choice(scene.ships + [scene.loner, scene.shieldless])
        inst = scene.inst_for(rater, rng.choice(scene.groups))
        scene.tune(inst)
        cand = rng.choice(scene.candidates)
        if _recording():
            ref.append(_counted(lambda: _oracle_rating()(inst, cand)))
        got = _counted(lambda: inst.GetTargetRating(cand))
        answers.append(got)
        native += got[1]["select"][0]
    _case("rating_random/" + memos, answers, ref)
    assert native > 200, native


def test_no_ship_returns_the_sdks_int_uncounted():
    pSet, ours, them, inst = rating_scenes._pair()
    inst.pCodeAI = type("NoShip", (), {"GetShip": lambda self: None})()
    ref = _counted(lambda: _oracle_rating()(inst, them)) if _recording() \
        else None
    got = _counted(lambda: inst.GetTargetRating(them))
    _case("rating_no_ship", got, ref)
    assert got[0] == ("ok", "int", "-1")


def _rating_shape(inst, them, shape):
    """`shape`'s call of the engine method (`fn`: the class attribute)."""
    def call(fn):
        if shape == "positional":
            return fn(inst, them)
        if shape == "bound":
            return fn.__get__(inst, type(inst))(them)
        if shape == "keyword":
            return fn(inst, pTarget=them)
        if shape == "self_keyword":
            return fn(self=inst, pTarget=them)
        if shape == "missing":
            return fn(inst)
        if shape == "nothing":
            return fn()
        if shape == "extra":
            return fn(inst, them, them)
        if shape == "bad_kw":
            return fn(inst, them, fTarget=them)
        if shape == "twice":
            return fn(inst, them, pTarget=them)
        if shape == "self_twice":
            return fn(inst, them, self=inst)
        if shape == "no_self":
            return fn(pTarget=them)
        raise AssertionError(shape)
    return call


_RATING_SHAPES = ("positional", "bound", "keyword", "self_keyword",
                  "missing", "nothing", "extra", "bad_kw", "twice",
                  "self_twice", "no_self")


@pytest.mark.parametrize("shape", _RATING_SHAPES)
def test_target_rating_call_shapes_match_the_sdk_function(shape):
    """Every call shape answers as the SDK function itself does (the same
    TypeError text for a bad one: the callable carries its qualname), and
    a well-formed one runs native."""
    pSet, ours, them, inst = rating_scenes._pair()
    call = _rating_shape(inst, them, shape)
    want = rating_scenes._outcome(
        lambda: call(pp.SelectTarget.GetTargetRating))
    got, delta = _counted(lambda: call(type(inst).GetTargetRating))
    assert got == want
    native, python = delta["select"][:2]
    if got[0] == "ok":
        assert (native, python) == (1, 0), delta
    else:
        assert got[1] == "TypeError"
        assert (native, python) == (0, 0), delta


@pytest.mark.parametrize("variant", ["force_python", "class_patch",
                                     "instance_override"])
def test_target_rating_mod_path_runs_the_sdk(variant, monkeypatch):
    pSet, ours, them, inst = rating_scenes._pair()
    calls = []
    real = pp.SelectTarget.GetTargetRating
    if variant == "force_python":
        monkeypatch.setattr(ai_native, "_force_python", True)
    elif variant == "class_patch":
        def patched(self, pTarget):
            calls.append(1)
            return real(self, pTarget)
        monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", patched)
    else:
        def own(pTarget):
            calls.append(1)
            return real(inst, pTarget)
        inst.__dict__["GetTargetRating"] = own
    ref = _counted(lambda: _oracle_rating()(inst, them)) if _recording() \
        else None
    before = len(calls)
    got = _counted(lambda: type(inst).GetTargetRating(inst, them))
    _case("rating_mod_path/" + variant, got, ref)
    assert got[1]["select"][:3] == (0, 1, {"not_stock": 1})
    # A class patch runs; an instance attribute is the mod's own and is not
    # what `base.GetTargetRating` (the SDK class's) calls.
    assert len(calls) - before == {"force_python": 0, "class_patch": 1,
                                   "instance_override": 0}[variant]


def test_target_rating_no_mirror_runs_the_sdk_body():
    """A value the native rating cannot read exactly (a factor past 2**53):
    the SDK body answers, counted python/no_mirror, on both sides."""
    pSet, ours, them, inst = rating_scenes._pair()
    inst.fDistanceFactor = 1 << 60
    ref = _counted(lambda: _oracle_rating()(inst, them)) if _recording() \
        else None
    got = _counted(lambda: inst.GetTargetRating(them))
    _case("rating_no_mirror", got, ref)
    assert got[1]["select"][:3] == (0, 1, {"no_mirror": 1})


# ── TestCourseOverride against the frozen oracle ────────────────────────────

def _crowd(rng):
    pset = App.SetClass_Create()
    pset.SetName("AvoidCrowd")
    ship = avoid_scenes._ship(2.0)
    pset.AddObjectToSet(ship, "Me")
    others = []
    for i in range(16):
        o = avoid_scenes._ship(1.0)
        pset.AddObjectToSet(o, "Other%d" % i)
        others.append(o)
    planet = Planet_Create(5.0, "")
    pset.AddObjectToSet(planet, "Rock")
    others.append(planet)
    return ship, others


def _shuffle_crowd(ship, others, rng):
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    _sm.get(avoid_scenes, '_velocity')(ship, rng)
    for o in others:
        avoid_scenes._place(o, rng, 25)
        if isinstance(o, ShipClass):
            _sm.get(avoid_scenes, '_velocity')(o, rng)
            o.SetRadius(rng.uniform(0.5, 3.0))


def _course_outcome(fn):
    try:
        v = fn()
    except Exception as exc:                   # noqa: BLE001 -- compared
        return ("raise", type(exc).__name__, str(exc))
    return ("ok", avoid_scenes._course(v))


def _course_calls(inst, call):
    """`call()`'s (outcome, counter change, the sha256 of the unit-vector
    RNG state after it)."""
    before = ai_native.stats()
    out = _course_outcome(call)
    return (out, _stats_delta(before, ai_native.stats()),
            fire_vectors.sha(appc_math._unit_vector_rng.getstate()))


def _both_courses(inst, wrapper):
    """The engine's TestCourseOverride, and (record time only) the frozen
    glue's from the same unit-vector RNG state before it: (got, ref)."""
    ref = None
    if _recording():
        state = appc_math._unit_vector_rng.getstate()
        ref = _course_calls(inst, lambda: wrapper()(inst))
        appc_math._unit_vector_rng.setstate(state)
    return _course_calls(inst, lambda: inst.TestCourseOverride()), ref


def test_test_course_override_equals_the_oracle_on_crowded_scenes(memos):
    rng = random.Random(20261122)
    ship, others = _crowd(rng)
    fired = native = 0
    answers, ref = [], []
    for trial in range(60):
        _shuffle_crowd(ship, others, rng)
        inst = avoid_scenes._inst(ship)
        got, want = _both_courses(inst, _oracle_course)
        answers.append(got)
        ref.append(want)
        native += got[1]["avoid"][0]
        fired += got[0][1][0] is not None
    _case("course_crowded/" + memos, answers, ref)
    assert fired > 15, fired
    assert native == 60, native


def test_test_course_override_early_returns_match_the_oracle():
    """No ship, and a ship in no set: (None, None), nothing counted."""
    for which, ship in (("no_ship", None),
                        ("no_set", avoid_scenes._ship(1.0))):
        inst = avoid_scenes._inst(ship)
        got, want = _both_courses(inst, _oracle_course)
        _case("course_early/" + which, got, want)
        assert got[0] == ("ok", (None, None))
        assert got[1]["avoid"] == (0, 0, {}, {})


class _Seconds(float):
    """A float the scan does not read natively (not an exact float)."""


def test_test_course_override_no_mirror_runs_the_sdk_loop():
    """A node parameter the scan cannot read natively (fPredictionTime a
    float subclass): the SDK loop runs, counted python/no_mirror, on both
    sides, on scenes where it finds objects to avoid."""
    rng = random.Random(3)
    ship, others = _crowd(rng)
    fired = 0
    answers, ref = [], []
    for trial in range(30):
        _shuffle_crowd(ship, others, rng)
        inst = avoid_scenes._inst(ship)
        inst.fPredictionTime = _Seconds(inst.fPredictionTime)
        got, want = _both_courses(inst, _oracle_course)
        answers.append(got)
        ref.append(want)
        assert got[1]["avoid"][:3] == (0, 1, {"no_mirror": 1})
        fired += got[0][1][0] is not None
    _case("course_no_mirror", answers, ref)
    assert fired > 5, fired


@pytest.mark.parametrize("variant", ["force_python", "class_patch",
                                     "instance_override"])
def test_test_course_override_mod_path_runs_the_sdk(variant, monkeypatch):
    ship, others = _crowd(random.Random(5))
    _shuffle_crowd(ship, others, random.Random(6))
    inst = avoid_scenes._inst(ship)
    calls = []
    real = pp.AvoidObstacles.NeedToAvoid
    if variant == "force_python":
        monkeypatch.setattr(ai_native, "_force_python", True)
    elif variant == "class_patch":
        def patched(self, *a):
            calls.append(1)
            return real(self, *a)
        monkeypatch.setattr(pp.AvoidObstacles, "NeedToAvoid", patched)
    else:
        def own(*a):
            calls.append(1)
            return real(inst, *a)
        inst.__dict__["NeedToAvoid"] = own
    if _recording():
        # The frozen glue's own NeedToAvoid calls (recorded with its run).
        state = appc_math._unit_vector_rng.getstate()
        n = len(calls)
        ref = (_course_calls(inst, lambda: _oracle_course()(inst)),
               len(calls) - n)
        appc_math._unit_vector_rng.setstate(state)
    else:
        ref = None
    n = len(calls)
    got = _course_calls(inst, lambda: inst.TestCourseOverride())
    # The C's NeedToAvoid calls are the frozen glue's, in number.
    _case("course_mod_path/" + variant, (got, len(calls) - n), ref)
    assert got[1]["avoid"][:3] == (0, 1, {"not_stock": 1})
    if variant != "force_python":
        assert len(calls) > n


_COURSE_SHAPES = ("bound", "unbound", "self_keyword", "nothing", "extra",
                  "bad_kw", "self_twice")


@pytest.mark.parametrize("shape", _COURSE_SHAPES)
def test_test_course_override_call_shapes_match_the_sdk_function(shape):
    inst = avoid_scenes._inst(avoid_scenes._ship(1.0))      # in no set

    def call(fn):
        if shape == "bound":
            return fn.__get__(inst, type(inst))()
        if shape == "unbound":
            return fn(inst)
        if shape == "self_keyword":
            return fn(self=inst)
        if shape == "nothing":
            return fn()
        if shape == "extra":
            return fn(inst, 1)
        if shape == "bad_kw":
            return fn(inst, fTime=1)
        if shape == "self_twice":
            return fn(inst, self=inst)
        raise AssertionError(shape)
    want = _course_outcome(lambda: call(pp.AvoidObstacles.TestCourseOverride))
    got = _course_outcome(lambda: call(type(inst).TestCourseOverride))
    assert got == want


# ── THE RULE: the native bodies call the C functions ────────────────────────
# (A shield class's GetShieldPercentage: tests/unit/test_native_target_
# rating.py::test_a_shield_class_overriding_getshieldpercentage_is_not_seen.)

@pytest.mark.parametrize("name", ["StartGetSubsystemMatch",
                                  "GetNextSubsystemMatch", "GetHull",
                                  "GetShields"])
def test_rating_ignores_a_ship_class_patch(name, monkeypatch):
    pSet, ours, them, inst = rating_scenes._pair()
    for w in them.GetPhaserSystem(), them.GetTorpedoSystem():
        w.SetCondition(100.0)
    them.GetHull().SetCondition(250.0)
    sh = them.GetShields()
    for f in range(6):
        sh.SetMaxShields(f, 100.0)
        sh.SetCurrentShields(f, 50.0)
    sh.TurnOn()
    stock = inst.GetTargetRating(them)
    real_start = ShipClass.StartGetSubsystemMatch
    patch = {
        "StartGetSubsystemMatch": lambda self, ct=None:
            real_start(self, None),
        "GetNextSubsystemMatch": lambda self, it=None: None,
        "GetHull": lambda self: them._shields_for_test_hull,
        "GetShields": lambda self: them._shields_for_test,
    }[name]
    full = ShieldSubsystem("Shield")
    them._shields_for_test = full
    hull = type(them.GetHull())("Hull")
    hull.SetMaxCondition(10.0)
    them._shields_for_test_hull = hull
    monkeypatch.setattr(ShipClass, name, patch)
    assert inst.GetTargetRating(them).hex() == stock.hex()
    assert pp.SelectTarget.GetTargetRating(inst, them) != stock


def test_rating_ignores_a_subsystem_condition_override(monkeypatch):
    pSet, ours, them, inst = rating_scenes._pair()
    them.GetPhaserSystem().SetCondition(100.0)
    stock = inst.GetTargetRating(them)
    from engine.appc.subsystems import ShipSubsystem
    monkeypatch.setattr(ShipSubsystem, "GetCombinedConditionPercentage",
                        lambda self: 0.5)
    assert inst.GetTargetRating(them).hex() == stock.hex()
    assert pp.SelectTarget.GetTargetRating(inst, them) != stock


@pytest.mark.parametrize("name", ["GetRadius", "GetContainingSet"])
def test_course_override_ignores_a_ship_class_patch(name, monkeypatch):
    """The native TestCourseOverride calls the ship's C functions: a patch
    of one moves the SDK's answer, not the native one. (GetWorldLocation and
    GetVelocityTG are also read by the SDK's AvoidObjects, Python, which
    sees a patch: test_course_override_queries_from_the_c_pose.)"""
    from engine.appc.math import TGPoint3
    rng = random.Random(11)
    ship, others = _crowd(rng)
    for trial in range(40):
        _shuffle_crowd(ship, others, rng)
        inst = avoid_scenes._inst(ship)
        state = appc_math._unit_vector_rng.getstate()
        base = _course_outcome(inst.TestCourseOverride)
        if base[1][0] is not None:
            break
    else:
        raise AssertionError("no avoiding scene")
    pset = ship.GetContainingSet()
    patch = {
        "GetRadius": lambda self: 0.0,
        "GetContainingSet": lambda self: None,
    }[name]
    appc_math._unit_vector_rng.setstate(state)
    assert _course_outcome(
        lambda: pp.AvoidObstacles.TestCourseOverride(inst)) == base
    monkeypatch.setattr(ShipClass, name, patch)
    appc_math._unit_vector_rng.setstate(state)
    assert _course_outcome(inst.TestCourseOverride) == base
    appc_math._unit_vector_rng.setstate(state)
    assert _course_outcome(
        lambda: pp.AvoidObstacles.TestCourseOverride(inst)) != base
    assert pset is not None


@pytest.mark.parametrize("name", ["GetWorldLocation", "GetVelocityTG",
                                  "GetAccelerationTG"])
def test_course_override_queries_from_the_c_pose(name, monkeypatch):
    """The point and radius the native body hands GetNearObjects come from
    the ship's C getters: a class patch of one moves the SDK's query only."""
    from engine.appc.math import TGPoint3
    ship, others = _crowd(random.Random(9))
    _shuffle_crowd(ship, others, random.Random(10))
    inst = avoid_scenes._inst(ship)
    pm = ship.GetContainingSet().GetProximityManager()
    real_near = type(pm).GetNearObjects
    asked = []

    def near(point, radius, *a):
        asked.append((point.x.hex(), point.y.hex(), point.z.hex(),
                      float(radius).hex()))
        return real_near(pm, point, radius, *a)
    monkeypatch.setitem(pm.__dict__, "GetNearObjects", near)

    def query(fn):
        del asked[:]
        state = appc_math._unit_vector_rng.getstate()
        fn()
        appc_math._unit_vector_rng.setstate(state)
        assert len(asked) == 1
        return asked[0]
    stock = query(inst.TestCourseOverride)
    assert query(lambda: pp.AvoidObstacles.TestCourseOverride(inst)) == stock
    monkeypatch.setattr(ShipClass, name,
                        lambda self: TGPoint3(300.0, -200.0, 100.0))
    assert query(inst.TestCourseOverride) == stock
    assert query(lambda: pp.AvoidObstacles.TestCourseOverride(inst)) != stock


# ── No Python frame of ours on a stock call; the native context ─────────────

_OURS = frozenset({ai_optimized.__name__, ai_native.__name__})


def _memos_on():
    return bool(_h.ai_memo_status()["enabled"])


def _frames_of_ours(fn, n):
    import sys
    bad = []

    def prof(frame, event, arg):
        if event == "call" and frame.f_globals.get("__name__") in _OURS:
            bad.append((frame.f_globals["__name__"], frame.f_code.co_name))
    sys.setprofile(prof)
    try:
        for _ in range(n):
            fn()
    finally:
        sys.setprofile(None)
    return bad


@pytest.mark.skipif(not _memos_on(), reason="the memos are off on this "
                    "Python: the stock rule is asked every call")
def test_a_stock_rating_enters_no_python_frame_of_ours():
    pSet, ours, them, inst = rating_scenes._pair()
    inst.GetTargetRating(them)                       # warm the memos
    assert _frames_of_ours(lambda: inst.GetTargetRating(them), 5) == []
    assert ai_native.stats()["select"]["native"] == 6


@pytest.mark.skipif(not _memos_on(), reason="the memos are off on this "
                    "Python: the stock rule is asked every call")
def test_a_stock_course_override_enters_no_python_frame_of_ours():
    ship, others = _crowd(random.Random(7))
    _shuffle_crowd(ship, others, random.Random(8))
    inst = avoid_scenes._inst(ship)
    inst.TestCourseOverride()                        # warm the memos
    assert _frames_of_ours(inst.TestCourseOverride, 5) == []
    assert ai_native.stats()["avoid"]["native"] == 6


@pytest.mark.parametrize("which", ["rating", "course"])
def test_the_callables_push_engine(which, monkeypatch):
    """The callables run under "engine" (the SDK fallback is called under
    it, as FireScript's Update's is)."""
    import sys
    seen = []
    monkeypatch.setattr(ai_native, "_force_python", True)
    if which == "rating":
        pSet, ours, them, inst = rating_scenes._pair()
        code = pp.SelectTarget.GetTargetRating.__code__
        run = lambda: inst.GetTargetRating(them)          # noqa: E731
    else:
        inst = avoid_scenes._inst(avoid_scenes._ship(1.0))
        code = pp.AvoidObstacles.TestCourseOverride.__code__
        run = inst.TestCourseOverride

    def prof(frame, event, arg):
        if event == "call" and frame.f_code is code:
            seen.append(_h.native_context())
    sys.setprofile(prof)
    try:
        run()
    finally:
        sys.setprofile(None)
    assert seen == ["engine"]
    assert _h.native_context() is None
