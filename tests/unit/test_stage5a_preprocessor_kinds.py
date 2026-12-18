"""Stage 5a Task 5: our wrappers around SDK preprocessors leave the AI walk's
step.

Spec docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md
§2 item 5. Two preprocessor kinds are decided in the native walk
(aitree.cc ``preprocess_step_impl``) from a class flag, for an instance that
has no ``Update`` / ``GetNextUpdateTime`` of its own:

* phased avoidance (``ai_optimized._phased_avoidance_class``, flagged
  ``_dauntless_avoid_base``): the walk calls the SDK base class's ``Update``,
  looked up on the base at call time, maps PS_DONE to PS_NORMAL, enters the
  ``ai.avoid`` profiler scope only while the profiler is on, and computes the
  first reschedule's phase factor in C. Neither ``PhasedAvoidObstacles.Update``
  nor ``AvoidObstacles_NonLethal.Update`` (nor our ``GetNextUpdateTime``) is
  entered; a patch of the SDK class, or an instance shadow, is still seen.
* ``ManagePower`` (ours, flagged ``_dauntless_walk_kind = "manage_power"``):
  PS_NORMAL on a 3.0 s cadence with no Python call at all.

The native phase factor was pinned against ``ai_optimized._phase_factor``
over a seeded sweep (the 5a plan, Task 5), fallback counter included; that
Python copy left engine/ in C runtime phase 2 hygiene slice 2.0 (minors row
A41) after its answers were recorded as tests/fixtures/ai_phase_vectors.json.gz
(tests/helpers/ai_phase_vectors.py, recorded at b28bdcd1d), which the walk
is now held to. Claims that read a process-wide ObjID compare the walk with
itself on a test-double ship of that id (``_c_first``).
"""
import sys

import pytest

import App
from engine.appc import ai_optimized
from engine.appc.ai import (
    ArtificialIntelligence,
    PlainAI_Create,
    PreprocessingAI,
    PreprocessingAI_Create,
)
from engine.appc.ai_driver import tick_ai
from engine.appc.ships import ShipClass
from engine.core import frame_profiler
from tests.helpers import ai_fields
from tests.helpers import ai_phase_vectors as apv
from tests.helpers import contract_vectors as cv
from tests.helpers import ship_members

PS_DONE = App.PreprocessingAI.PS_DONE
PS_NORMAL = App.PreprocessingAI.PS_NORMAL


@pytest.fixture(autouse=True)
def _isolate_dynamic_classes():
    """Undo the dynamic classes the fake ``AvoidObstacles`` below makes
    ai_optimized mint (as test_avoid_obstacles_sdk_cadence.py does): the
    generated class is published into the module's globals by name."""
    caches = (ai_optimized._NON_LETHAL_CLASSES,
              ai_optimized._PHASED_AVOIDANCE_CLASSES)
    before_caches = [dict(c) for c in caches]
    before_globals = dict(vars(ai_optimized))
    yield
    for cache, snapshot in zip(caches, before_caches):
        cache.clear()
        cache.update(snapshot)
    g = vars(ai_optimized)
    for name in [n for n in g if n not in before_globals]:
        del g[name]
    g.update(before_globals)


class AvoidObstacles:
    """Named after the SDK class: the registry is keyed by class name."""

    def __init__(self, delay=0.25, result=0):
        self.fMinimumUpdateDelay = 0.0
        self.fMaximumUpdateDelay = 0.25
        self.fUpdateDelay = delay
        self.result = result
        self.calls = []
        self.pCodeAI = None

    def GetNextUpdateTime(self):
        return self.fUpdateDelay

    def Update(self, dEndTime):
        self.calls.append(dEndTime)
        return self.result


class _Child:
    def __init__(self):
        self.updates = 0

    def GetNextUpdateTime(self):
        return 0.0

    def Update(self):
        self.updates += 1
        return ArtificialIntelligence.US_ACTIVE


_A_SHIP = object()


def _node(inst, ship=_A_SHIP, child=False):
    node = PreprocessingAI_Create(ShipClass() if ship is _A_SHIP else ship, "Avoid")
    if child:
        child_ai = PlainAI_Create(None, "child")
        ai_fields.set(child_ai, "_script_instance", _Child())
        node.SetContainedAI(child_ai)
    node.SetPreprocessingMethod(inst, "Update")
    return node


def _codes(fn_holder_cls, name):
    return fn_holder_cls.__dict__[name].__code__


def _entered(fn):
    """The code objects of the Python frames entered while `fn` runs."""
    seen = []

    def prof(frame, event, _arg):
        if event == "call":
            seen.append(frame.f_code)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


def _sdk_avoid_node(child=True):
    """A shipless SDK AvoidObstacles: its Update returns PS_DONE at once
    (AI/Preprocessors.py, `if pShip == None`)."""
    import AI.Preprocessors
    node = _node(AI.Preprocessors.AvoidObstacles(), ship=None, child=child)
    assert node.GetShip() is None
    return node, AI.Preprocessors.AvoidObstacles


# ── phased avoidance: the step ──────────────────────────────────────────────

def test_the_wrappers_carry_the_walk_flags():
    import AI.Preprocessors
    sdk = AI.Preprocessors.AvoidObstacles
    cls = ai_optimized._phased_avoidance_class(sdk)
    assert cls.__dict__["_dauntless_avoid_base"] is sdk
    assert cls.__dict__["_dauntless_avoid_next"] is sdk.__dict__["GetNextUpdateTime"]
    # No Python copy of the phase (hygiene slice 2.0, A41): the walk alone.
    assert "GetNextUpdateTime" not in cls.__dict__
    assert not hasattr(ai_optimized, "_phase_factor")
    assert not hasattr(ai_optimized, "_phase_key")
    assert ai_optimized.ManagePower.__dict__["_dauntless_walk_kind"] == "manage_power"


def test_phased_avoidance_runs_the_sdk_update_with_no_wrapper_frame():
    node, sdk = _sdk_avoid_node()
    phased = type(node._preprocessing_instance)
    non_lethal = phased.__mro__[1]
    assert phased.__name__ == "PhasedAvoidObstacles"
    assert non_lethal.__name__ == "AvoidObstacles_NonLethal"
    tick_ai(node, 0.0)                 # the arity probe runs once, unprofiled
    ai_fields.set(node, "_next_update_time", 0.0)
    seen = _entered(lambda: tick_ai(node, 1.0))
    assert _codes(sdk, "Update") in seen
    assert _codes(sdk, "GetNextUpdateTime") in seen
    for code in (_codes(phased, "Update"), _codes(non_lethal, "Update"),
                 frame_profiler.scope.__wrapped__.__code__):
        assert code not in seen, code.co_qualname


def test_ps_done_maps_to_normal_without_python():
    node, _sdk = _sdk_avoid_node()       # shipless: the SDK Update says PS_DONE
    for t in (0.0, 1.0):
        assert tick_ai(node, t) == ArtificialIntelligence.US_ACTIVE
        assert ai_fields.attr(node, "_status") == ArtificialIntelligence.US_ACTIVE
        assert ai_fields.attr(node, "_last_preprocess_status") == PS_NORMAL
    assert ai_fields.attr(node, "_contained_ai")._script_instance.updates == 2


def test_a_patched_sdk_avoid_update_is_what_runs(monkeypatch):
    import AI.Preprocessors
    got = []

    def patched(self, dEndTime):
        got.append((self, dEndTime))
        return PS_DONE
    node, _sdk = _sdk_avoid_node()
    monkeypatch.setattr(AI.Preprocessors.AvoidObstacles, "Update", patched)
    assert tick_ai(node, 2.0) == ArtificialIntelligence.US_ACTIVE
    assert got == [(node._preprocessing_instance, 3.0)]
    assert type(got[0][1]) is float
    assert ai_fields.attr(node, "_last_preprocess_status") == PS_NORMAL


def test_a_non_done_result_passes_through():
    inst = AvoidObstacles(result=PreprocessingAI.PS_SKIP_DORMANT)
    node = _node(inst)
    assert tick_ai(node, 0.0) == ArtificialIntelligence.US_DORMANT
    assert ai_fields.attr(node, "_last_preprocess_status") == PreprocessingAI.PS_SKIP_DORMANT
    assert inst.calls == [1.0]


def test_an_instance_level_update_is_still_called():
    node, _sdk = _sdk_avoid_node()
    inst = node._preprocessing_instance
    got = []

    def own(dEndTime):
        got.append(dEndTime)
        return PS_DONE                   # no wrapper of ours: PS_DONE is lethal
    inst.__dict__["Update"] = own
    assert tick_ai(node, 0.0) == ArtificialIntelligence.US_DONE
    assert got == [1.0]


def test_an_instance_level_get_next_update_time_is_still_called():
    inst = AvoidObstacles()
    node = _node(inst)
    wrapped = node._preprocessing_instance
    wrapped.__dict__["GetNextUpdateTime"] = lambda: 7.0
    tick_ai(node, 0.0)
    assert ai_fields.attr(node, "_next_update_time") == 7.0
    assert "_avoid_phase_applied" not in wrapped.__dict__


def test_a_raising_sdk_update_is_reported(capfd):
    import AI.Preprocessors

    def boom(self, dEndTime):
        raise RuntimeError("avoid failure")
    node, _sdk = _sdk_avoid_node()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(AI.Preprocessors.AvoidObstacles, "Update", boom)
        assert tick_ai(node, 0.0) == ArtificialIntelligence.US_ACTIVE
    assert node._last_script_error == ("RuntimeError", "avoid failure")
    assert ai_fields.attr(node, "_last_preprocess_status") == PS_NORMAL
    assert "raised RuntimeError: avoid failure" in capfd.readouterr().err


# ── the profiler scope ──────────────────────────────────────────────────────

@pytest.fixture
def _profiler(monkeypatch):
    monkeypatch.setattr(frame_profiler, "_frame_calls", {})
    monkeypatch.setattr(frame_profiler, "_frame_acc", {})
    monkeypatch.setattr(frame_profiler, "_scope_stack", [])
    monkeypatch.setattr(frame_profiler, "_parents", {})
    monkeypatch.setattr(frame_profiler, "_order", [])
    return monkeypatch


def test_the_ai_avoid_scope_is_recorded_when_profiling(_profiler):
    node, _sdk = _sdk_avoid_node()
    _profiler.setattr(frame_profiler, "_enabled", True)
    tick_ai(node, 0.0)
    assert frame_profiler._frame_calls.get("ai.avoid") == 1
    assert frame_profiler._scope_stack == []


def test_the_scope_closes_when_the_sdk_update_raises(_profiler, capfd):
    import AI.Preprocessors

    def boom(self, dEndTime):
        assert frame_profiler._scope_stack == ["ai.avoid"]
        raise RuntimeError("avoid failure")
    node, _sdk = _sdk_avoid_node()
    _profiler.setattr(AI.Preprocessors.AvoidObstacles, "Update", boom)
    _profiler.setattr(frame_profiler, "_enabled", True)
    tick_ai(node, 0.0)
    assert frame_profiler._frame_calls.get("ai.avoid") == 1
    assert frame_profiler._scope_stack == []
    assert node._last_script_error == ("RuntimeError", "avoid failure")


def test_no_scope_is_entered_while_the_profiler_is_off(_profiler):
    def no_scope(name):
        raise AssertionError("scope() entered with the profiler off")
    _profiler.setattr(frame_profiler, "scope", no_scope)
    node, _sdk = _sdk_avoid_node()
    assert tick_ai(node, 0.0) == ArtificialIntelligence.US_ACTIVE
    assert node._last_script_error is None
    assert frame_profiler._frame_calls == {}


# ── the phase factor ────────────────────────────────────────────────────────

class _Ship:
    def __init__(self, obj_id):
        self.obj_id = obj_id

    def GetObjID(self):
        return self.obj_id


class _CodeAI:
    def __init__(self, ship):
        self.ship = ship

    def GetShip(self):
        return self.ship


_NO_KEY = object()


def _phased(delay=0.25):
    inst = AvoidObstacles(delay=delay)
    node = _node(inst)
    return node, node._preprocessing_instance


def _first_interval(node, wrapped, pcodeai):
    """One due step at game time 0.0 from a fresh latch, `pCodeAI` set."""
    d = wrapped.__dict__
    d.pop("_avoid_phase_applied", None)
    if pcodeai is _NO_KEY:
        d.pop("pCodeAI", None)
    else:
        d["pCodeAI"] = pcodeai
    ai_fields.set(node, "_next_update_time", 0.0)
    tick_ai(node, 0.0)
    assert d["_avoid_phase_applied"] is True
    return ai_fields.attr(node, "_next_update_time")


def _c_first(obj_id, delay=0.25):
    """The walk's first interval for a fresh phased instance whose ship has
    ObjID `obj_id` (asked by attribute: a test double)."""
    node, wrapped = _phased(delay=delay)
    return _first_interval(node, wrapped, _CodeAI(_Ship(obj_id)))


@pytest.mark.parametrize("obj_id", [0, 1, 7, 37, 2**31 - 1, 2**31, 2**40, -5])
def test_the_native_phase_factor_is_the_recorded_factor(obj_id):
    """The walk's first interval, held to the frozen Python factor's
    (ai_phase_vectors case ``factor/<id>``)."""
    node, wrapped = _phased()
    pcodeai = _CodeAI(_Ship(obj_id))
    apv.case("factor/%d" % obj_id,
             lambda: cv.hexify(_first_interval(node, wrapped, pcodeai)))


def test_a_seeded_sweep_of_ten_thousand_ids_is_the_recorded_sweep():
    """5a plan, Task 5 (phase factor): the native hash against the Python one over a seeded
    sweep, small and strided ids, negatives, and ids wider than 64 bits (the
    mask)."""
    ids = apv.sweep_ids()
    assert len(ids) >= 10_000
    node, wrapped = _phased(delay=1.0)
    ship = _Ship(0)
    pcodeai = _CodeAI(ship)

    def walk():
        out = []
        for obj_id in ids:
            ship.obj_id = obj_id
            out.append(_first_interval(node, wrapped, pcodeai))
        return cv.hexify(out)
    apv.case("seeded_sweep", walk)


class _RaisingCodeAI:
    def GetShip(self):
        raise RuntimeError("no ship yet")


class _RaisingShip:
    def GetObjID(self):
        raise ValueError("no id yet")


class _NotCallable:
    GetShip = 5


@pytest.mark.parametrize("pcodeai", [
    _NO_KEY,                       # no pCodeAI in the instance dict
    None,                          # pCodeAI None
    _CodeAI(None),                 # no ship yet
    _CodeAI(_Ship(True)),          # a bool id
    _CodeAI(_Ship(3.0)),           # not an int
    _CodeAI(_Ship(None)),
    _RaisingCodeAI(),              # GetShip raises an Exception
    _CodeAI(_RaisingShip()),       # GetObjID raises an Exception
    _NotCallable(),                # GetShip not callable
    object(),                      # no GetShip at all
], ids=["absent", "none", "shipless", "bool", "float", "none_id", "getship_raises",
        "getobjid_raises", "not_callable", "no_getship"])
def test_the_fallback_counter_advances_as_recorded(monkeypatch, request, pcodeai):
    """No key: the walk draws the next fallback ordinal (41 -> 42), held to
    the frozen Python's (ai_phase_vectors case ``fallback/<kind>``)."""
    counter = [41]
    monkeypatch.setattr(ai_optimized, "_PHASE_FALLBACK", counter)   # read at call time
    node, wrapped = _phased()

    def walk():
        counter[0] = 41
        first = _first_interval(node, wrapped, pcodeai)
        return {"first": cv.hexify(first), "counter": list(counter)}
    apv.case("fallback/" + request.node.callspec.id, walk)
    assert counter == [42]


def test_an_int_subclass_id_is_a_key(monkeypatch):
    class _Id(int):
        pass
    counter = [0]
    monkeypatch.setattr(ai_optimized, "_PHASE_FALLBACK", counter)
    node, wrapped = _phased()
    pcodeai = _CodeAI(_Ship(_Id(-123456789)))
    apv.case("int_subclass",
             lambda: cv.hexify(_first_interval(node, wrapped, pcodeai)))
    assert counter == [0]


def test_a_base_exception_from_get_ship_propagates():
    class _Stop(BaseException):
        pass

    class _Stopper:
        def GetShip(self):
            raise _Stop()
    node, wrapped = _phased()
    with pytest.raises(_Stop):
        _first_interval(node, wrapped, _Stopper())


def test_only_the_first_reschedule_is_phased():
    node, wrapped = _phased(delay=0.25)
    pcodeai = _CodeAI(_Ship(12345))
    wrapped.__dict__["pCodeAI"] = pcodeai
    tick_ai(node, 0.0)
    first = ai_fields.attr(node, "_next_update_time")
    apv.case("only_first", lambda: cv.hexify(first))
    assert first == _c_first(12345)
    assert wrapped.__dict__["_avoid_phase_applied"] is True
    tick_ai(node, first)
    assert ai_fields.attr(node, "_next_update_time") == first + 0.25
    # A truthy latch of any type keeps the SDK cadence.
    wrapped.__dict__["_avoid_phase_applied"] = 1
    tick_ai(node, ai_fields.attr(node, "_next_update_time"))
    assert ai_fields.attr(node, "_next_update_time") == first + 0.5


def test_a_none_delay_is_zero_and_a_missing_sdk_method_is_zero():
    node, wrapped = _phased()
    wrapped.fUpdateDelay = None
    wrapped.__dict__["_avoid_phase_applied"] = True
    tick_ai(node, 0.0)
    assert ai_fields.attr(node, "_next_update_time") == 0.0

    class AvoidObstaclesBare:
        def Update(self, dEndTime):
            return 0
    cls = ai_optimized._phased_avoidance_class(AvoidObstaclesBare)
    assert cls.__dict__["_dauntless_avoid_next"] is None
    bare = cls()
    pp = PreprocessingAI_Create(ShipClass(), "Bare")
    ai_fields.set(pp, "_preprocessing_instance", bare)
    ai_fields.set(pp, "_preprocessing_method", "Update")
    bare.pCodeAI = None
    tick_ai(pp, 1.0)
    assert ai_fields.attr(pp, "_next_update_time") == 1.0
    assert bare.__dict__["_avoid_phase_applied"] is True


# ── ManagePower ─────────────────────────────────────────────────────────────

def _manage_power_node():
    import AI.Preprocessors
    node = PreprocessingAI_Create(ShipClass(), "Power")
    child_ai = PlainAI_Create(None, "child")
    ai_fields.set(child_ai, "_script_instance", _Child())
    node.SetContainedAI(child_ai)
    node.SetPreprocessingMethod(AI.Preprocessors.ManagePower(0), "Update")
    assert type(node._preprocessing_instance) is ai_optimized.ManagePower
    return node


def test_manage_power_makes_no_python_call():
    node = _manage_power_node()
    tick_ai(node, 0.0)                 # the arity probe runs once, unprofiled
    assert ai_fields.attr(node, "_next_update_time") == 3.0
    mp_codes = {f.__code__ for f in vars(ai_optimized.ManagePower).values()
                if hasattr(f, "__code__")}
    child = ai_fields.attr(node, "_contained_ai")._script_instance
    step = lambda: tick_ai(node, 3.0)                                # noqa: E731
    seen = _entered(step)
    assert not mp_codes & set(seen)
    # Only the caller, tick_ai's own frame and the contained child's script.
    from engine.appc import ai_driver
    allowed = {step.__code__, ai_driver.tick_ai.__code__,
               _Child.Update.__code__, _Child.GetNextUpdateTime.__code__}
    assert set(seen) <= allowed, [c.co_qualname for c in seen]
    assert _Child.Update.__code__ in seen
    assert ai_fields.attr(node, "_next_update_time") == 6.0
    assert type(ai_fields.attr(node, "_next_update_time")) is float
    assert ai_fields.attr(node, "_last_preprocess_status") == PS_NORMAL
    assert ai_fields.attr(node, "_status") == ArtificialIntelligence.US_ACTIVE
    assert child.updates == 2


def test_a_manage_power_instance_shadow_is_called():
    node = _manage_power_node()
    inst = node._preprocessing_instance
    inst.__dict__["GetNextUpdateTime"] = lambda: 5.0
    tick_ai(node, 0.0)
    assert ai_fields.attr(node, "_next_update_time") == 5.0

    node = _manage_power_node()
    inst = node._preprocessing_instance
    inst.__dict__["Update"] = lambda dEndTime: PS_DONE
    assert tick_ai(node, 0.0) == ArtificialIntelligence.US_DONE


# ── the walk over both kinds, held to its recorded vectors ──────────────────

def _kinds_scene(profile=False, shadow=False):
    """Three ships, each: the SDK AvoidObstacles (phased) over the SDK
    ManagePower (ours) over a leaf, a few GU apart so the avoidance scan
    sees its neighbours. `shadow`: ship C's avoidance instance carries its
    own Update (an instance shadow, the Python path)."""
    def scene(mp):
        import AI.Preprocessors
        from engine.appc.ai_driver import tick_all_ai
        from engine.appc.subsystems import HullSubsystem
        from tests.helpers import ai_walk_vectors as awv
        from tests.helpers import k1_fight
        # The avoidance phase hashes the ship's process-wide ObjID: keyed on
        # the name instead, as the k1 fights do, so the walk is the same in
        # every process (its recorded vector, Stage 7c Task 1).
        k1_fight._deterministic_loop(mp)
        if profile:
            mp.setattr(frame_profiler, "_frame_calls", {})
            mp.setattr(frame_profiler, "_frame_acc", {})
            mp.setattr(frame_profiler, "_scope_stack", [])
            mp.setattr(frame_profiler, "_parents", {})
            mp.setattr(frame_profiler, "_order", [])
            mp.setattr(frame_profiler, "_enabled", True)
        ships = []
        for i, name in enumerate(("A", "B", "C")):
            ship = ShipClass()
            ship.SetName(name)
            ship_members.put(ship, _hull=HullSubsystem("H"))
            ship.GetHull().SetMaxCondition(1000.0)
            ship.SetTranslateXYZ(2.0 * i, 0.5 * i, 0.0)
            leaf = PlainAI_Create(ship, name + "-leaf")
            ai_fields.set(leaf, "_script_instance", _Child())
            power = PreprocessingAI_Create(ship, name + "-power")
            power.SetContainedAI(leaf)
            power.SetPreprocessingMethod(AI.Preprocessors.ManagePower(0), "Update")
            avoid = PreprocessingAI_Create(ship, name + "-avoid")
            avoid.SetContainedAI(power)
            avoid.SetPreprocessingMethod(AI.Preprocessors.AvoidObstacles(), "Update")
            if shadow and name == "C":
                inst = avoid._preprocessing_instance
                inst.__dict__["Update"] = lambda dEndTime: PS_NORMAL
            ship.SetAI(avoid)
            ships.append(ship)

        def step(i):
            tick_all_ai((i + 1) / 60.0)
        return awv.synthetic_scene(mp, ships, step)
    return scene


@pytest.mark.parametrize("profile,shadow", [(False, False), (True, False), (False, True)],
                         ids=["plain", "profiling", "instance_shadow"])
def test_both_kinds_walk_identically(profile, shadow):
    """The native walk over both kinds, held to the vector recorded while
    the walker oracle agreed with it (Stage 7c, spec §10;
    tests/fixtures/ai_walk_vectors/test_stage5a_preprocessor_kinds/)."""
    from tests.helpers import ai_walk_vectors as awv
    rec = awv.walk_case(_kinds_scene(profile, shadow), 240)
    calls = rec.calls()
    # The SDK Update is logged (the recorder's class-level wrapper); our
    # kinds' Update / GetNextUpdateTime are not wrapped, so the walk runs its
    # own path and only the three leaves log a script step, every tick.
    assert calls["sdk.AvoidObstacles.Update"] > 0
    assert calls["script.Update"] == 3 * 240
    assert calls["script.GetNextUpdateTime"] == 3 * 240


# ── the phase-key test hook (k1_fight._deterministic_loop) ──────────────────

def _name_key(node):
    """k1_fight's stand-in: the ship's name, not its process-wide ObjID."""
    import zlib
    ai = node.__dict__.get("pCodeAI")
    ship = ai.GetShip() if ai is not None else None
    return zlib.crc32(ship.GetName().encode()) if ship is not None else 0


def _named_phased(name, obj_id):
    ship = ShipClass()
    ship.SetName(name)
    node = _node(AvoidObstacles(), ship=ship)
    wrapped = node._preprocessing_instance
    assert wrapped.__dict__["pCodeAI"].GetShip() is ship
    ship.GetObjID = lambda obj_id=obj_id: obj_id      # the ObjID key, pinned
    return node, wrapped


def test_the_phase_key_hook_keys_the_native_walk_like_the_patched_python(monkeypatch):
    """With the hook set, the walk keys the phase on the hook's answer:
    held, by name and by ObjID, to the vector recorded from the frozen
    Python with ``_phase_key`` patched to the same key (ai_phase_vectors
    case ``hook/<name>``)."""
    import _dauntless_host as h
    ships = (("Friend-1", 101), ("Enemy-2", 7340))
    got = {}
    for name, obj_id in ships:
        def walk(name=name, obj_id=obj_id):
            by_id = _c_first(obj_id)
            h.aitree_set_phase_key_fn(_name_key)
            try:
                node, _wrapped = _named_phased(name, obj_id)
                tick_ai(node, 0.0)
                by_name = ai_fields.attr(node, "_next_update_time")
            finally:
                h.aitree_set_phase_key_fn(None)
            got[name] = (by_id, by_name)
            return {"by_id": cv.hexify(by_id), "by_name": cv.hexify(by_name)}
        apv.case("hook/" + name, walk)
    # The name key really is another key than the ObjID one for these ships.
    assert any(by_id != by_name for by_id, by_name in got.values())


def test_without_the_hook_a_patched_phase_key_is_not_seen(monkeypatch):
    """Spec R1: the walk honours no patch of ``_phase_key``; only the hook.
    Ruling OVR-2 (Mark's option A): nor the ship's patched GetObjID: the
    walk keys the ship's ObjID as its ONE C read gives it
    (object_ids.h obj_id); a Python caller of GetObjID still sees the
    patch."""
    calls = []

    def patched(node):
        calls.append(node)
        return 0
    node, wrapped = _named_phased("Friend-1", 0)
    ship = wrapped.__dict__["pCodeAI"].GetShip()
    real = ShipClass.GetObjID(ship)

    def factor(obj_id):
        return _c_first(obj_id)
    # a patched id whose phase differs from the real one's (the factor is
    # bucketed: an id in the real one's bucket would prove nothing)
    fake = next(i for i in range(10**12, 10**12 + 256)
                if factor(i).hex() != factor(real).hex())
    ship.GetObjID = lambda: fake
    assert ship.GetObjID() == fake                       # a Python caller
    monkeypatch.setattr(ai_optimized, "_phase_key", patched, raising=False)
    tick_ai(node, 0.0)
    assert calls == []
    monkeypatch.undo()
    assert ai_fields.attr(node, "_next_update_time").hex() == factor(real).hex()


def test_the_phase_key_reads_the_ai_nodes_c_get_ship(monkeypatch):
    """Ruling OVR-2: the walk's phase key reads the AI node's C GetShip; a
    patch of the node's class (or an instance attribute) is not seen -- no
    fallback ordinal is drawn -- while a Python caller sees it."""
    counter = [41]
    monkeypatch.setattr(ai_optimized, "_PHASE_FALLBACK", counter)
    ship = ShipClass()
    node = _node(AvoidObstacles(), ship=ship)
    wrapped = node._preprocessing_instance
    pcode = wrapped.__dict__["pCodeAI"]
    assert pcode is node
    monkeypatch.setattr(type(node), "GetShip", lambda self: None)
    pcode.__dict__["GetShip"] = lambda: None
    assert pcode.GetShip() is None                      # a Python caller
    real = ShipClass.GetObjID(ship)
    ai_fields.set(node, "_next_update_time", 0.0)
    tick_ai(node, 0.0)
    assert counter == [41]
    want = _c_first(real)
    assert counter == [41]
    assert ai_fields.attr(node, "_next_update_time").hex() == want.hex()


def test_the_hook_is_cleared_by_the_per_test_reset():
    import _dauntless_host as h
    import tests.conftest as conftest
    h.aitree_set_phase_key_fn(_name_key)
    assert h.aitree_phase_key_fn() is _name_key
    conftest._reset_leakable_engine_globals_body()
    assert h.aitree_phase_key_fn() is None


def test_k1_fights_deterministic_loop_sets_the_hook_and_its_undo_clears_it():
    import _dauntless_host as h
    from tests.helpers import k1_fight
    with pytest.MonkeyPatch.context() as mp:
        k1_fight._deterministic_loop(mp)
        fn = h.aitree_phase_key_fn()
        assert fn is not None and fn is k1_fight.name_phase_key
    assert h.aitree_phase_key_fn() is None


def test_the_hook_rejects_a_non_callable():
    import _dauntless_host as h
    with pytest.raises(TypeError):
        h.aitree_set_phase_key_fn(5)
    assert h.aitree_phase_key_fn() is None


# ── B14: only the AvoidObstacles family carries a walk flag ─────────────────

def test_fire_script_and_select_target_wrappers_carry_no_walk_flag():
    import AI.Preprocessors
    for cls in (ai_optimized._non_lethal_class(AI.Preprocessors.FireScript),
                ai_optimized._native_select_class(AI.Preprocessors.SelectTarget),
                ai_optimized._non_lethal_class(AI.Preprocessors.AvoidObstacles)):
        for flag in ("_dauntless_avoid_base", "_dauntless_avoid_next",
                     "_dauntless_walk_kind"):
            assert not hasattr(cls, flag), (cls.__name__, flag)
