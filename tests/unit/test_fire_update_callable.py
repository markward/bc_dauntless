"""Native App layer Stage 5b, Task 5 (spec docs/superpowers/specs/2026-11-16-
native-app-stage5b-fire-design.md B6, B12; plan Task 5): FireScript's
``Update`` is a C callable (fire_script_bindings.cc, namespace ``fireupd``).

* B6: ``_non_lethal_class(FireScript).Update`` is ``_dauntless_host.
  make_fire_update(base)``: vectorcall, bound like a function, with
  ``functools.update_wrapper``'s metadata in its ``__dict__``, so the walk's
  arity probe (``inspect.signature(inst.Update)``, ai_driver and 5a's
  aitree.cc ``arity_try``) still sees ``(dEndTime)``. Its body is the
  deleted ``ai_optimized._fire_update`` and the wrapper's PS_DONE ->
  PS_NORMAL mapping, statement for statement; the frozen Python copies'
  effects (tests/helpers/fire_diff.py) are the reference, recorded as
  cases of tests/fixtures/fire_glue_vectors.json.gz while they still
  agreed with the C (C runtime phase 2 hygiene Task 2 slice 2.1;
  tests/helpers/fire_vectors.py).
* B12: the A/B helper counts native subsystem-choice RNG draws by
  ``_dauntless_host.combat_ai_fire_rng_draws()``, kept at the draw.

* B14: ``FireScript_NonLethal`` carries none of 5a's walk flags (written
  at Stage 5 integration, Task 9, against 5a's real names; PF9).
"""
import inspect
import sys

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
import AI.Preprocessors as pp

from engine.appc import ai_native, ai_optimized
from engine.appc.ai import OptimizedFireScript, PreprocessingAI_Create
from tests.helpers import fire_diff, fire_vectors

#: Steps of the seeded fire scene (0.2 s each).
_STEPS = 12


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(ai_native, "_force_python", False)
    ai_native.reset_stats()
    yield
    _h.ai_memo_force_off(False)


def _cls():
    return ai_optimized._non_lethal_class(pp.FireScript)


def _scene_inst():
    """A bare FireScript_NonLethal instance (no world): for the binding
    facts only."""
    return ai_optimized._wrap_non_lethal(pp.FireScript("Vorcha"))


# ── B14: the walk calls the C Update, not one of 5a's flagged kinds ─────────

#: 5a's walk flags (engine/appc/ai_optimized.py; read by native/src/host/
#: aitree.cc's preprocessor kinds): phased avoidance on the type's
#: `_dauntless_avoid_base` (with `_dauntless_avoid_next`), ManagePower on
#: `_dauntless_walk_kind`. A FireScript carrying one would be stepped as that
#: kind -- the SDK base's Update, or no call at all -- and never reach the C
#: Update.
_5A_WALK_FLAGS = ("_dauntless_walk_kind", "_dauntless_avoid_base",
                  "_dauntless_avoid_next")


def test_fire_script_carries_no_5a_walk_flag():
    cls = _cls()
    inst = _scene_inst()
    for flag in _5A_WALK_FLAGS:
        assert not hasattr(cls, flag), flag
        assert flag not in vars(inst), flag
        assert flag not in vars(cls.Update), flag
    # The flags exist where 5a puts them (the names are real, not guessed).
    assert ai_optimized.ManagePower.__dict__["_dauntless_walk_kind"] == \
        "manage_power"
    phased = ai_optimized._phased_avoidance_class(pp.AvoidObstacles)
    assert phased.__dict__["_dauntless_avoid_base"] is pp.AvoidObstacles
    assert "_dauntless_avoid_next" in phased.__dict__
    # So the walk steps a FireScript through its Update: the C callable.
    assert type(type(inst).Update).__name__ == "FireUpdate"


# ── B6: what the walk and the stock rule see ────────────────────────────────

def test_update_is_the_c_callable_with_the_sdk_signature():
    upd = _cls().Update
    assert type(upd).__name__ == "FireUpdate"
    assert upd._dauntless_native_entry is True
    assert list(inspect.signature(upd).parameters) == ["self", "dEndTime"]


def test_signatures_equal_the_sdk_updates():
    """5a's walk (aitree.cc arity_try) probes ``inspect.signature`` of the
    BOUND method and counts its positional parameters: (dEndTime), one, as
    with the Python wrapper (functools.wraps over the SDK Update)."""
    inst = _scene_inst()
    sdk = pp.FireScript("Vorcha")
    assert inspect.signature(_cls().Update) == \
        inspect.signature(pp.FireScript.Update)
    assert str(inspect.signature(_cls().Update)) == "(self, dEndTime)"
    assert inspect.signature(inst.Update) == inspect.signature(sdk.Update)
    assert str(inspect.signature(inst.Update)) == "(dEndTime)"
    kinds = (inspect.Parameter.POSITIONAL_ONLY,
             inspect.Parameter.POSITIONAL_OR_KEYWORD)
    arity = sum(1 for p in inspect.signature(inst.Update).parameters.values()
                if p.kind in kinds)
    assert arity == 1


def test_update_binds_like_a_function():
    cls = _cls()
    inst = _scene_inst()
    upd = cls.__dict__["Update"]
    assert cls.Update is upd                         # unbound: itself
    assert upd.__get__(None, cls) is upd
    bound = inst.Update
    assert type(bound) is type(pp.FireScript("x").Update)   # a method
    assert bound.__func__ is upd and bound.__self__ is inst
    assert inst.Update == inst.Update


def test_update_carries_the_wraps_metadata():
    upd = _cls().Update
    sdk = pp.FireScript.Update
    assert upd.__wrapped__ is sdk
    for name in ("__name__", "__qualname__", "__doc__", "__module__"):
        assert getattr(upd, name) == getattr(sdk, name), name
    assert upd.__dict__["_dauntless_native_entry"] is True


def test_class_identity_is_unchanged():
    cls = _cls()
    assert cls is ai_optimized._non_lethal_class(pp.FireScript)
    assert cls.__name__ == "FireScript_NonLethal"
    assert cls.__bases__ == (pp.FireScript, OptimizedFireScript)
    assert getattr(ai_optimized, "FireScript_NonLethal") is cls
    inst = _scene_inst()
    assert type(inst) is cls
    assert isinstance(inst, pp.FireScript)
    assert isinstance(inst, OptimizedFireScript)
    assert cls.GetChildTargets is ai_optimized.GetChildTargets


def test_other_wrapper_classes_keep_their_python_closure():
    avoid = ai_optimized._non_lethal_class(pp.AvoidObstacles).Update
    assert inspect.isfunction(avoid)
    assert not getattr(avoid, "_dauntless_native_entry", False)


def test_the_fire_binding_left_the_table():
    """No Python glue calls the native bodies: FireScript's Update, and
    since C runtime phase 2 Task 18 GetTargetRating and TestCourseOverride,
    are the host's own callables (ai_optimized's _BINDINGS table is gone).
    The bindings stay for direct callers (tests/helpers/ai_memo_child.py
    calls them)."""
    assert not hasattr(ai_optimized, "_bindings")
    assert not hasattr(ai_optimized, "_BINDINGS")
    assert not hasattr(ai_optimized, "_fire_update")
    assert callable(_h.combat_ai_fire_update)
    assert callable(_h.combat_ai_avoid_scan)
    assert callable(_h.combat_ai_target_rating)


def test_the_new_bindings_are_required():
    """A stale build lacking them fails configure (PF12)."""
    from engine.appc import native_combat as nc
    assert {"make_fire_update", "combat_ai_fire_rng_draws"} <= \
        set(nc._REQUIRED_BINDINGS)


def test_make_fire_update_wants_a_class():
    with pytest.raises(TypeError):
        _h.make_fire_update(object())


# ── The body, against its recorded cases ────────────────────────────────────

def _shape_call(inst, shape, t):
    cls = type(inst)
    if shape == "positional":
        return inst.Update(t)
    if shape == "keyword":
        return inst.Update(dEndTime=t)
    if shape == "none":
        return inst.Update()
    if shape == "two":
        return inst.Update(t, t)
    if shape == "bad_kw":
        return inst.Update(fEndTime=t)
    if shape == "unbound":
        return cls.Update(inst, t)
    if shape == "self_keyword":
        return cls.Update(self=inst, dEndTime=t)
    if shape == "no_self":
        return cls.Update()
    if shape == "self_twice":
        return cls.Update(inst, self=inst)
    if shape == "bound_getattr":
        return getattr(inst, "Update")(t + 1.0)     # 5a's walk
    raise AssertionError(shape)


_SHAPES = ("positional", "keyword", "none", "two", "bad_kw", "unbound",
           "self_keyword", "no_self", "self_twice", "bound_getattr")


def _shape_steps(shape, n=_STEPS):
    def act(w, mp):
        w.trace = []
        for _ in range(n):
            w.clock[0] += 0.2
            fire_diff._perturb(w, mp, w.step_rng)
            for fire in w.fires:
                w.trace.append(fire_diff._outcome(
                    w, lambda: _shape_call(fire.inst, shape, w.clock[0])))
    return act


def _both(name, build, act, seed):
    """The engine run held to its recorded case ``fire_update/<name>`` of
    tests/fixtures/fire_glue_vectors.json.gz; the engine run."""
    return fire_vectors.run_case(
        fire_vectors.FIRE_GLUE, "fire_update/" + name, build, act, seed=seed)


@pytest.mark.parametrize("shape", _SHAPES)
def test_call_shapes_hold_their_recorded_effects(shape):
    for seed in range(2):
        got = _both("shape/%s/%d" % (shape, seed),
                    fire_diff.fire_scene(seed), _shape_steps(shape), seed)
        stats = got["effects"]["ai_native"]["fire"]
        if shape in ("positional", "keyword", "unbound", "self_keyword",
                     "bound_getattr"):
            assert stats["native"] > 0, stats
            assert stats["python"] == 0, stats
        elif shape in ("none", "two", "bad_kw"):
            assert stats["native"] == 0, stats
            assert stats["reasons"] == {"no_mirror": stats["python"]}
            assert all(o[0] == "raise" and o[1] == "TypeError"
                       for o in got["trace"]), got["trace"]
        else:                          # no self: the binding's own TypeError
            assert stats == {"native": 0, "python": 0, "reasons": {},
                             "counts": stats["counts"]}, stats
            assert all(o[0] == "raise" and o[1] == "TypeError"
                       for o in got["trace"]), got["trace"]


def test_no_self_messages_are_the_closures():
    cls = _cls()
    inst = _scene_inst()
    with pytest.raises(TypeError) as e:
        cls.Update()
    assert str(e.value) == ("FireScript.Update() missing 1 required "
                            "positional argument: 'self'")
    with pytest.raises(TypeError) as e:
        cls.Update(inst, self=inst)
    assert str(e.value) == ("FireScript.Update() got multiple values for "
                            "argument 'self'")


def test_ps_done_maps_to_ps_normal():
    """A target not in the set: the SDK body returns PS_DONE, the wrapper
    PS_NORMAL (the divergence), on both paths."""
    def act(w, mp):
        w.trace = []
        fire = w.fires[0]
        fire.inst.sTarget = "Nobody"
        for force in (False, True):
            mp.setattr(ai_native, "_force_python", force)
            w.clock[0] += 0.2
            w.trace.append(fire.inst.Update(w.clock[0]))
    got = _both("ps_done", fire_diff.fire_scene(0), act, 0)
    assert got["trace"] == [App.PreprocessingAI.PS_NORMAL] * 2
    stats = got["effects"]["ai_native"]["fire"]
    assert (stats["native"], stats["python"]) == (1, 1), stats


def _sdk_update_entries(entered):
    code = pp.FireScript.Update.__code__

    def prof(frame, event, arg):
        if event == "call" and frame.f_code is code:
            entered.append(1)
    return prof


@pytest.mark.parametrize("variant", ["force_python", "class_override",
                                     "instance_override"])
def test_force_python_and_mod_override_run_the_sdk_update(variant):
    """``_force_python`` (read in place), or a mod's FireScript method (on
    the SDK class, or on the instance), sends the call to the SDK's
    Update: counted not_stock, the same effects as the frozen Python's
    (its recorded case)."""
    entered = []

    def build(mp):
        w = fire_diff.fire_scene(1)(mp)
        if variant == "force_python":
            mp.setattr(ai_native, "_force_python", True)
        elif variant == "class_override":
            real = pp.FireScript.CheckGoodShot
            mp.setattr(pp.FireScript, "CheckGoodShot",
                       lambda self, *a: real(self, *a))
        else:
            for fire in w.fires:
                real = fire.inst.CheckGoodShot
                fire.inst.CheckGoodShot = lambda *a, _r=real: _r(*a)
        return w

    steps = fire_diff.fire_scene_steps(_STEPS)

    def act(w, mp):
        del entered[:]                  # this run's entries only
        sys.setprofile(_sdk_update_entries(entered))
        try:
            return steps(w, mp)
        finally:
            sys.setprofile(None)

    got = _both("mod_path/" + variant, build, act, 1)
    stats = got["effects"]["ai_native"]["fire"]
    calls = _STEPS * 2                         # seed 1: two FireScripts
    assert stats["native"] == 0 and stats["python"] == calls, stats
    assert stats["reasons"] == {"not_stock": calls}, stats
    assert len(entered) == calls


# ── The memos ───────────────────────────────────────────────────────────────

_DECISIONS = ("preprocessor_is_stock", "_fire_surface_globals")


def _decision_counter(seen, contexts=None):
    """Counts the Python decisions entered into `seen`; with `contexts`, a
    set, also the native context each one (and the stock rule's
    ``_verdict_pp``) was entered under."""
    names = {ai_native.preprocessor_is_stock.__code__: _DECISIONS[0],
             ai_optimized._fire_surface_globals.__code__: _DECISIONS[1],
             ai_native._verdict_pp.__code__: "_verdict_pp"}

    def prof(frame, event, arg):
        if event == "call":
            name = names.get(frame.f_code)
            if name is not None:
                seen[name] = seen.get(name, 0) + 1
                if contexts is not None:
                    contexts.add((name, _h.native_context()))
    return prof


class _OneFire:
    """fire_diff's World with ONE FireScript on the Galaxy aiming at the
    Vorcha with its phasers."""

    def __init__(self, mp):
        self.w = fire_diff.World(mp)
        self.fs = pp.FireScript("Vorcha")
        self.node = PreprocessingAI_Create(self.w.galaxy, "Fire")
        self.node.SetPreprocessingMethod(self.fs, "Update")
        self.inst = self.node.GetPreprocessingInstance()
        self.inst.AddWeaponSystem(self.w.galaxy.GetPhaserSystem())

    def update(self, n=1, prof=None):
        out = []
        for _ in range(n):
            self.w.clock[0] += 0.2
            if prof is not None:
                sys.setprofile(prof)
            try:
                out.append(self.inst.Update(self.w.clock[0]))
            finally:
                sys.setprofile(None)
        return out


@pytest.fixture
def one_fire(monkeypatch):
    made = []

    def make():
        s = _OneFire(monkeypatch)
        made.append(s)
        return s
    yield make
    for s in made:
        s.w.close()


def _memos_on():
    return bool(_h.ai_memo_status()["enabled"])


@pytest.mark.skipif(
    not _memos_on(),
    reason="the memos are off on this Python (3.11 only): every call asks "
           "Python, which test_update_with_memos_forced_off_matches pins")
def test_memo_hit_miss_and_counters_match(one_fire):
    """On a memo hit the C callable answers the stock verdict and the
    surface itself (no Python decision); a class change (the type's version
    tag moves) is a miss: Python decides once, then hits again. Every call
    is counted native, in place."""
    scene = one_fire()
    scene.update(1)                                   # warm: decided once
    seen = {}
    scene.update(4, prof=_decision_counter(seen))
    assert seen == {}, seen
    cls = type(scene.inst)
    cls._t5_probe = 1                                 # moves the tag
    contexts = set()
    try:
        scene.update(1, prof=_decision_counter(seen, contexts))
        assert seen.get("preprocessor_is_stock") == 1, seen
        assert {c for _n, c in contexts} == {"engine"}, contexts
        seen.clear()
        scene.update(3, prof=_decision_counter(seen))
        assert seen == {}, seen
    finally:
        del cls._t5_probe
    stats = ai_native.stats()["fire"]
    assert stats["native"] == 9 and stats["python"] == 0, stats


def test_update_with_memos_forced_off_matches(one_fire):
    """Review Focus 2: with the memos forced off (any Python but 3.11), the
    C callable asks ``ai_native.preprocessor_is_stock`` and
    ``_fire_surface_globals`` on every call, and the seeded scene matches
    its recorded cases."""
    scene = one_fire()
    # Warm: the class verdict decided once. The counts below are a warm
    # class's; run alone, a cold ai_native._pp_cache would add one
    # _verdict_pp to the first count (it was warmed by an earlier test).
    scene.update(1)
    seen = {}
    contexts = set()
    _h.ai_memo_force_off(True)
    try:
        scene.update(5, prof=_decision_counter(seen, contexts))
        assert seen == {"preprocessor_is_stock": 5,
                        "_fire_surface_globals": 5}, seen
        # The class verdict decided afresh (a new class version would do
        # the same): the stock rule, asked by the C Update, reads "engine"
        # (B11), as every decision does.
        ai_native._pp_cache.pop(type(scene.inst), None)
        scene.update(1, prof=_decision_counter(seen, contexts))
        assert seen["_verdict_pp"] == 1, seen
        assert contexts == {("preprocessor_is_stock", "engine"),
                            ("_fire_surface_globals", "engine"),
                            ("_verdict_pp", "engine")}, contexts
        for seed in range(3):
            _both("memos_off/%d" % seed, fire_diff.fire_scene(seed),
                  fire_diff.fire_scene_steps(_STEPS), seed)
    finally:
        _h.ai_memo_force_off(False)
    assert ai_native.stats()["fire"]["native"] >= 5


def test_engine_internals_are_taken_once(one_fire, monkeypatch):
    """B3: the stock rule, the surface decision, the note and the method
    list are the functions the C Update took when it was made; a later
    patch of the module attribute does not steer it (memos off, so every
    call asks them)."""
    scene = one_fire()
    for mod, name in ((ai_native, "preprocessor_is_stock"),
                      (ai_optimized, "_fire_surface_globals"),
                      (ai_native, "note")):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)
    monkeypatch.setattr(ai_optimized, "_FIRE_METHODS", ())
    _h.ai_memo_force_off(True)
    try:
        scene.update(3)
    finally:
        _h.ai_memo_force_off(False)
    assert ai_native.stats()["fire"]["native"] == 3


def test_counts_that_are_not_exact_ints_go_through_note(one_fire,
                                                         monkeypatch):
    """The counters are written in place only while every entry is an exact
    int (in exact dicts); otherwise ``ai_native.note`` is called, as the
    Python did."""
    class Count(int):
        pass

    class Reasons(dict):
        pass
    scene = one_fire()
    ai_native._counts["fire"]["native"] = Count(0)
    entered = []
    note = ai_native.note.__code__

    def prof(frame, event, arg):
        if event == "call" and frame.f_code is note:
            entered.append(frame.f_locals["path"])
    scene.update(1, prof=prof)
    assert entered == ["native"]
    # Count(0) + 1 is an exact int: the next note is in place again.
    assert type(ai_native._counts["fire"]["native"]) is int
    assert ai_native._counts["fire"]["native"] == 1
    entered.clear()
    scene.update(2, prof=prof)
    assert entered == []
    assert ai_native._counts["fire"]["native"] == 3
    ai_native._counts["fire"]["reasons"] = Reasons()
    monkeypatch.setattr(ai_native, "_force_python", True)
    scene.update(1, prof=prof)                 # a reason: not an exact dict
    assert entered == ["python"]
    assert ai_native._counts["fire"]["reasons"] == {"not_stock": 1}
    assert ai_native._counts["fire"]["python"] == 1


# ── Review Focus 3: an exception inside the native Update ───────────────────

class _Boom:
    """An ``iLastUpdate`` whose ``==`` raises: the SDK body's own compare
    (``self.iLastUpdate == -2``) raises inside the native Update."""

    def __eq__(self, other):
        raise ValueError("sdk compare", 3)

    __hash__ = object.__hash__


def test_an_sdk_exception_inside_native_update_propagates_unchanged():
    def act(w, mp):
        w.trace = []
        for _ in range(4):
            w.clock[0] += 0.2
            fire_diff._perturb(w, mp, w.step_rng)
            for fire in w.fires:
                fire.inst.bTargetVisible = 1
                fire.inst.iLastUpdate = _Boom()
                fire.inst.sTarget = fire.target
                try:
                    fire.inst.Update(w.clock[0])
                    w.trace.append(("ok",))
                except ValueError as exc:
                    w.trace.append(("raise", exc.args))
            for fire in w.fires:
                del fire.inst.iLastUpdate
    got = _both("sdk_exception", fire_diff.fire_scene(1), act, 1)
    assert got["trace"] and all(t == ("raise", ("sdk compare", 3))
                                for t in got["trace"]), got["trace"]
    stats = got["effects"]["ai_native"]["fire"]
    assert stats["native"] == len(got["trace"]) and stats["python"] == 0
    assert _h.native_context() is None


# ── The native context (B11) and frames ─────────────────────────────────────

def test_update_pushes_engine(one_fire, monkeypatch):
    """The callable runs under "engine"; fire::update under it pushes
    "stand-in" for the SDK body's own callbacks."""
    scene = one_fire()
    seen = []
    monkeypatch.setattr(ai_native, "_force_python", True)
    real = pp.FireScript.Update

    def prof(frame, event, arg):
        if event == "call" and frame.f_code is real.__code__:
            seen.append(_h.native_context())
    scene.update(1, prof=prof)
    assert seen == ["engine"]
    assert _h.native_context() is None


_OURS = frozenset({ai_optimized.__name__, ai_native.__name__})


def test_update_enters_no_python_frame_of_ours(one_fire):
    """On a memo hit, a stock FireScript's Update enters no frame of
    ai_optimized or ai_native (the wrapper, _fire_update, the stock rule,
    the surface and the counters are C)."""
    if not _memos_on():
        pytest.skip("the memos are off on this Python: the stock rule is "
                    "asked every call (memos-off test)")
    scene = one_fire()
    scene.update(2)                                   # warm the memos
    bad = []

    def prof(frame, event, arg):
        if event == "call" and frame.f_globals.get("__name__") in _OURS:
            bad.append((frame.f_globals["__name__"], frame.f_code.co_name,
                        _h.native_context()))
    scene.update(6, prof=prof)
    # fire::update's own choice counter (Task 4's count_choice, under
    # "engine") is the native body's, not the wrapper's: Task 8's pin.
    assert all(b == ("engine.appc.ai_native", "count", "engine")
               for b in bad), bad
    assert ai_native.stats()["fire"]["native"] == 8


# ── B12: the native RNG draw counter ────────────────────────────────────────

def _counting_rng(mp, draws):
    """App.g_kSystemWrapper.GetRandomNumber wrapped on the instance (the C
    game stream answers, same state): draws[0] counts the calls the SDK's
    ChooseTargetSubsystem makes, draws[1] every other call. The native body
    draws the C GetRandomNumber directly (game_rng.h; C runtime phase 2
    Task 4), never this attribute: a patch reaches Python callers only."""
    real = _h.rng_get_random_number

    def counting(n):
        if sys._getframe(1).f_code.co_name == "ChooseTargetSubsystem":
            draws[0] += 1
        else:
            draws[1] += 1
        return real(n)
    mp.setattr(App.g_kSystemWrapper, "GetRandomNumber", counting)


def _choose_scene(mp):
    """One FireScript choosing subsystem targets (ChooseSubsystemTargets):
    the Vorcha has more targetable subsystems than
    iNumTargetSubsystemsToUpdate (4) needing a rating, so the choice
    draws."""
    w = fire_diff.World(mp)
    fs = pp.FireScript("Vorcha", ChooseSubsystemTargets=1)
    node = PreprocessingAI_Create(w.galaxy, "Fire")
    node.SetPreprocessingMethod(fs, "Update")
    inst = node.GetPreprocessingInstance()
    inst.AddWeaponSystem(w.galaxy.GetPhaserSystem())
    w.choose_node = node
    return w, inst


def _run_choose(force_python):
    draws = [0, 0]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ai_native, "_force_python", force_python)
        App.g_kSystemWrapper.SetRandomSeed(5)
        w, inst = _choose_scene(mp)
        try:
            _counting_rng(mp, draws)
            before = _h.combat_ai_fire_rng_draws()
            s1 = _h.rng_state()
            for _ in range(10):
                w.clock[0] += 0.2
                inst.Update(w.clock[0])
            delta = _h.combat_ai_fire_rng_draws() - before
            end = _h.rng_state()
        finally:
            w.close()
    return draws, delta, end, end != s1


def test_rng_draw_counter_counts_native_subsystem_draws():
    """The native body's subsystem-choice draws are counted by the host
    and come from the C stream directly (the patched attribute never sees
    them); the SDK's are its ChooseTargetSubsystem's GetRandomNumber calls.
    From the same seed both sides draw the same number AND leave the game
    stream in the same state: the native picks are the SDK's draws, on the
    one stream, in its order."""
    (sdk_drawn, other), delta, native_end, moved = _run_choose(False)
    assert delta > 0, "the subsystem-choice RNG never drew"
    assert sdk_drawn == 0 and other == 0
    assert moved
    (sdk_drawn, _other), py_delta, python_end, moved = _run_choose(True)
    assert sdk_drawn > 0 and py_delta == 0
    assert sdk_drawn == delta and moved
    assert native_end == python_end


def test_rng_draw_counter_is_monotonic():
    a = _h.combat_ai_fire_rng_draws()
    _run_choose(False)
    b = _h.combat_ai_fire_rng_draws()
    _run_choose(True)
    c = _h.combat_ai_fire_rng_draws()
    assert isinstance(a, int) and a <= b == c
    assert b > a
