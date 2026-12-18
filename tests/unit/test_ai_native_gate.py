"""The stock gate and the counters for native stock
preprocessors (phase 6 AI part 2, Task 1; engine/appc/ai_native.py).

A native preprocessor path runs only for an instance the SDK would have run
unchanged. These tests pin what "stock" means: the functions come from the
real SDK file, nobody shadowed them on the class, the instance or an engine
subclass, and a patch made at any time is seen on the NEXT call."""
import AI.Preprocessors as pp

from engine.appc import ai_native
from engine.appc import ai_sensor_gate

SELECT = ("GetTargetRating",)
AVOID = ("NeedToAvoid",)
FIRE = ("Update",)


def _select():
    return pp.SelectTarget("Tgt")


def test_the_stock_sdk_functions_are_stock():
    assert ai_native.is_stock_sdk_function(
        pp.SelectTarget.GetTargetRating, "SelectTarget.GetTargetRating")
    assert ai_native.is_stock_sdk_function(
        pp.AvoidObstacles.NeedToAvoid, "AvoidObstacles.NeedToAvoid")
    assert ai_native.is_stock_sdk_function(
        pp.FireScript.Update, "FireScript.Update")
    assert ai_native.preprocessor_is_stock(_select(), "SelectTarget", SELECT)
    assert ai_native.preprocessor_is_stock(
        pp.AvoidObstacles(), "AvoidObstacles", AVOID)
    assert ai_native.preprocessor_is_stock(
        pp.FireScript("Tgt"), "FireScript", FIRE)


def test_a_wrong_qualname_is_not_stock():
    assert not ai_native.is_stock_sdk_function(
        pp.SelectTarget.GetTargetRating, "SelectTarget.Update")


def test_a_monkeypatch_is_not_stock_and_is_seen_on_the_next_call(monkeypatch):
    inst = _select()
    assert ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)

    original = pp.SelectTarget.GetTargetRating

    def patched(self, pTarget):
        return 0.0
    monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", patched)
    assert not ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)

    monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", original)
    assert ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)


def test_a_subclass_method_is_not_stock():
    class Mod(pp.SelectTarget):
        def GetTargetRating(self, pTarget):
            return 1.0
    assert not ai_native.preprocessor_is_stock(
        Mod("Tgt"), "SelectTarget", SELECT)


def test_a_subclass_that_overrides_nothing_is_stock():
    class Quiet(pp.SelectTarget):
        pass
    assert ai_native.preprocessor_is_stock(
        Quiet("Tgt"), "SelectTarget", SELECT)


def test_an_instance_dict_override_is_not_stock():
    inst = _select()
    assert ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)
    inst.__dict__["GetTargetRating"] = lambda pTarget: 0.0
    assert not ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)
    del inst.__dict__["GetTargetRating"]
    assert ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)


def test_a_function_from_another_file_with_the_same_qualname_is_not_stock():
    ns = {}
    src = ("class SelectTarget:\n"
           "    def GetTargetRating(self, pTarget):\n"
           "        return 0.0\n")
    exec(compile(src, "/somewhere/else/Preprocessors.py", "exec"), ns)
    fn = ns["SelectTarget"].GetTargetRating
    assert fn.__qualname__ == "SelectTarget.GetTargetRating"
    assert not ai_native.is_stock_sdk_function(
        fn, "SelectTarget.GetTargetRating")

    class Faker(ns["SelectTarget"]):
        pass
    assert not ai_native.preprocessor_is_stock(
        Faker(), "SelectTarget", SELECT)


def test_a_class_that_is_not_the_sdk_class_is_not_stock():
    assert not ai_native.preprocessor_is_stock(
        _select(), "AvoidObstacles", AVOID)


def test_the_sensor_gate_wrapper_counts_as_stock():
    ai_sensor_gate.uninstall_ai_sensor_gate()
    try:
        ai_sensor_gate.install_ai_sensor_gate()
        assert getattr(pp.SelectTarget.FindGoodTarget, "_sensor_gated", False)
        assert getattr(pp.FireScript.TargetVisible, "_sensor_gated", False)
        assert ai_native.preprocessor_is_stock(
            _select(), "SelectTarget", ("FindGoodTarget", "GetTargetRating"))
        assert ai_native.preprocessor_is_stock(
            pp.FireScript("Tgt"), "FireScript", ("TargetVisible", "Update"))
    finally:
        ai_sensor_gate.uninstall_ai_sensor_gate()
    assert not getattr(pp.SelectTarget.FindGoodTarget, "_sensor_gated", False)
    assert ai_native.preprocessor_is_stock(
        _select(), "SelectTarget", ("FindGoodTarget", "GetTargetRating"))
    assert ai_native.preprocessor_is_stock(
        pp.FireScript("Tgt"), "FireScript", ("TargetVisible", "Update"))


def test_a_foreign_wrapper_carrying_dauntless_wraps_is_not_stock(monkeypatch):
    """_dauntless_wraps is honoured only on wrappers defined in the sensor
    gate's file: a mod copying the attribute gets no free pass."""
    original = pp.SelectTarget.GetTargetRating

    def mine(self, pTarget):
        return 0.0
    mine._dauntless_wraps = original
    monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", mine)
    assert not ai_native.is_stock_sdk_function(
        mine, "SelectTarget.GetTargetRating")
    assert not ai_native.preprocessor_is_stock(_select(), "SelectTarget",
                                               SELECT)


def test_a_clone_of_the_sdk_code_with_other_globals_is_not_stock(monkeypatch):
    import types
    sdk_fn = pp.SelectTarget.GetTargetRating
    clone = types.FunctionType(sdk_fn.__code__, {}, sdk_fn.__name__,
                               sdk_fn.__defaults__, None)
    clone.__qualname__ = sdk_fn.__qualname__
    assert not ai_native.is_stock_sdk_function(
        clone, "SelectTarget.GetTargetRating")
    monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", clone)
    assert not ai_native.preprocessor_is_stock(_select(), "SelectTarget",
                                               SELECT)


def test_a_clone_with_a_closure_or_other_defaults_is_not_stock():
    import types
    sdk_fn = pp.SelectTarget.GetTargetRating
    other = types.FunctionType(sdk_fn.__code__, sdk_fn.__globals__,
                               sdk_fn.__name__, (object(),) * len(
                                   sdk_fn.__defaults__ or ()) or (1,), None)
    other.__qualname__ = sdk_fn.__qualname__
    assert not ai_native.is_stock_sdk_function(
        other, "SelectTarget.GetTargetRating")


def test_a_foreign_wrapper_is_not_stock(monkeypatch):
    original = pp.SelectTarget.FindGoodTarget

    def mine(self):
        return original(self)
    monkeypatch.setattr(pp.SelectTarget, "FindGoodTarget", mine)
    assert not ai_native.preprocessor_is_stock(
        _select(), "SelectTarget", ("FindGoodTarget",))
    # Wrapping the SDK function is not enough: the wrapper's own code is not
    # in the SDK file, and only the sensor gate's functions are unwrapped by
    # their _dauntless_wraps mark.


def test_a_marked_engine_override_is_checked_against_the_sdk_base(monkeypatch):
    """An engine subclass overriding the hot method (marked) is stock exactly
    while the SDK base method it shadows is stock."""
    class EngineSelect(pp.SelectTarget):
        def GetTargetRating(self, pTarget):
            return 0.0
        GetTargetRating._dauntless_native_entry = True

    inst = EngineSelect("Tgt")
    assert ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)

    original = pp.SelectTarget.GetTargetRating

    def patched(self, pTarget):
        return 1.0
    monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", patched)
    assert not ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)
    monkeypatch.setattr(pp.SelectTarget, "GetTargetRating", original)
    assert ai_native.preprocessor_is_stock(inst, "SelectTarget", SELECT)


def test_an_unmarked_override_on_an_engine_subclass_is_not_stock():
    class Sneaky(pp.SelectTarget):
        def GetTargetRating(self, pTarget):
            return 0.0
    assert not ai_native.preprocessor_is_stock(
        Sneaky("Tgt"), "SelectTarget", SELECT)


def test_a_monkeypatched_avoid_override_target_is_seen(monkeypatch):
    """The real case: AvoidObstacles.TestCourseOverride patched on the SDK
    class while an engine subclass carries the marked override."""
    class EngineAvoid(pp.AvoidObstacles):
        def TestCourseOverride(self):
            return None
        TestCourseOverride._dauntless_native_entry = True

    inst = EngineAvoid()
    names = ("TestCourseOverride", "NeedToAvoid")
    assert ai_native.preprocessor_is_stock(inst, "AvoidObstacles", names)
    monkeypatch.setattr(pp.AvoidObstacles, "TestCourseOverride",
                        lambda self: None)
    assert not ai_native.preprocessor_is_stock(inst, "AvoidObstacles", names)


def test_no_native_ai_switch_remains():
    """The temporary build switch is gone: only the test-only in-process
    flag forces the SDK Python."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    word = "DAUNTLESS_" + "NATIVE_AI"
    hits = [str(p.relative_to(root))
            for top in ("engine", "native")
            for p in (root / top).rglob("*")
            if p.is_file() and p.suffix in (".py", ".cc", ".h", ".txt",
                                            ".js", ".json")
            and word in p.read_text(errors="ignore")]
    assert hits == []
    assert not hasattr(ai_native, "enabled")


def test_force_python_sends_the_gate_to_the_sdk(monkeypatch):
    inst = pp.FireScript("Tgt")
    assert ai_native.preprocessor_is_stock(inst, "FireScript", FIRE)
    monkeypatch.setattr(ai_native, "_force_python", True)
    assert not ai_native.preprocessor_is_stock(inst, "FireScript", FIRE)
    monkeypatch.setattr(ai_native, "_force_python", False)
    assert ai_native.preprocessor_is_stock(inst, "FireScript", FIRE)


def _real_dict_descriptor(cls):
    for klass in cls.__mro__[1:]:
        d = klass.__dict__.get("__dict__")
        if d is not None:
            return d
    raise AssertionError("no __dict__ slot")


def _make_no_dict_class():
    from engine.appc.ships import ShipClass

    class _NoDict(ShipClass):
        """A ship whose `__dict__` attribute is missing while `hidden`."""
        hidden = False

        @property
        def __dict__(self):
            if type(self).hidden:
                raise AttributeError("__dict__")
            return _real_dict_descriptor(type(self)).__get__(self)

        def __getattr__(self, name):
            raise AttributeError(name)
    return _NoDict


_NoDictShip = _make_no_dict_class()


_EMPTY = {"native": 0, "python": 0, "reasons": {}, "counts": {}}


def test_stats_count_and_reset():
    ai_native.reset_stats()
    ai_native.note("avoid", "native")
    ai_native.note("avoid", "python", "not_stock")
    ai_native.note("avoid", "python", "not_stock")
    ai_native.note("fire", "python", "no_mirror")
    # Results are not calls: they move neither "native" nor "python".
    ai_native.count("avoid", "avoided", 3)
    s = ai_native.stats()
    assert s["avoid"] == {"native": 1, "python": 2,
                          "reasons": {"not_stock": 2},
                          "counts": {"avoided": 3}}
    assert s["fire"] == dict(_EMPTY, python=1, reasons={"no_mirror": 1})
    assert s["select"] == _EMPTY
    ai_native.reset_stats()
    assert all(v == _EMPTY for v in ai_native.stats().values())


def test_stats_reset_on_mission_state_reset():
    from engine import host_loop
    ai_native.note("select", "native")
    host_loop.reset_mission_state()
    assert ai_native.stats()["select"]["native"] == 0


def test_stats_line_prints_with_the_frame_profiler_report():
    from engine.core import frame_profiler
    ai_native.reset_stats()
    ai_native.note("avoid", "native")
    ai_native.note("avoid", "python", "not_stock")
    (line,) = frame_profiler._ai_native_lines()
    assert line == ("  ai native: avoid native 1, python 1 (not_stock 1); "
                    "select native 0, python 0; fire native 0, python 0")
    ai_native.reset_stats()


def test_the_reader_contracts_are_gone():
    """Stage 4b Task 7 (spec 2026-11-15 §2.5): no App method is checked for
    a Python override in the native readers; what stays checks SDK code."""
    for name in ("reader_contract", "object_reads_are_stock",
                 "_READER_BODIES", "_take_reader_bodies",
                 "note_object_fallback", "OBJECT_FALLBACKS"):
        assert not hasattr(ai_native, name), name
    assert "surface" not in ai_native.REASONS
    from engine.appc import ai_optimized, weapon_subsystems
    for name in ("_native_store_ok", "_select_store_ok", "_fire_store_ok",
                 "_decide_store", "_store_watched", "_STORE_KEYS",
                 "_native_scan_applies", "_fire_helpers_stock",
                 "_GET_CHILD_TARGETS", "_CHILD_GLOBALS"):
        assert not hasattr(ai_optimized, name), name
    assert not hasattr(weapon_subsystems, "_START_FIRING_SURFACE")
