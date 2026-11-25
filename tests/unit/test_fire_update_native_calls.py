"""Native App layer Stage 5b, Task 4 (spec docs/superpowers/specs/2026-11-16-
native-app-stage5b-fire-design.md B1, B7, B11; plan Task 4): FireScript's
native Update (host_bindings.cc, namespace ``fire``) starts firing and checks
visibility natively.

* B1: ``fire::fire_system_at_target`` runs ``startfire::start_firing`` with
  the kind ``kind_of`` gives the system's type (isinstance against the four
  installed classes), never ``system.StartFiring`` by attribute: a class
  patch of StartFiring is not seen by a stock FireScript (programme §3.2).
* B7: ``self.TargetVisible(pTarget)`` is decided per FireScript type: our
  sensor gate (ai_sensor_gate._gated_fire_script_target_visible) runs in C,
  can_detect native for a registered pair; the SDK's stub writes 1; any
  other wrapper is called.
* B11: fire::update, the rating and the avoid scan push the native context
  "stand-in" (an SDK callback they make reads it); our bodies they reach
  (start-firing, the gate) push "engine", a Python fallback gate included.

The seeded differential runs fire_diff's fire scene twice per seed and gate
state: once through the SDK's own Update (``ai_native._force_python``), once
through the native one, and compares the effects of every step (rows,
owned fields, latch rows, events in order, counters, both RNG streams).
"""
from tests.helpers import main_thread
import sys

import pytest
from tests.helpers import ship_members

_h = pytest.importorskip("_dauntless_host")

import App
import AI.Preprocessors as pp

from engine.appc import ai_native, ai_optimized, ai_sensor_gate
from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from engine.appc.ai import PreprocessingAI_Create
from tests.helpers import fire_diff, rowless
from tests.helpers import sub_members as _sm

#: Steps of the seeded fire scene (0.2 s each), as the oracle tests run it.
_STEPS = 40

_GATES = ("installed", "not_installed", "foreign_wrapper")


def _fire_script_class():
    """The engine's FireScript class (FireScript_NonLethal)."""
    return ai_optimized._non_lethal_class(pp.FireScript)


def _foreign_wrapper(inner):
    """A TargetVisible wrapper that is neither our gate nor the SDK's stub,
    marked as an engine override (so the stock rule checks the SDK base's
    TargetVisible instead): fire::update must CALL it."""
    def TargetVisible(self, pTarget):
        return inner(self, pTarget)
    TargetVisible._dauntless_native_entry = True
    return TargetVisible


def _gated_scene(seed, gate, force_python):
    """fire_diff's seeded fire scene, the gate in state `gate`, the Update
    the SDK's (`force_python`) or the native one."""
    base = fire_diff.fire_scene(seed)

    def build(mp):
        w = base(mp)
        if gate == "not_installed":
            ai_sensor_gate.uninstall_ai_sensor_gate()
            assert "TargetVisible" not in pp.FireScript.__dict__ or \
                pp.FireScript.__dict__["TargetVisible"] is not \
                ai_sensor_gate._gated_fire_script_target_visible
        elif gate == "foreign_wrapper":
            mp.setattr(_fire_script_class(), "TargetVisible",
                       _foreign_wrapper(pp.FireScript.TargetVisible),
                       raising=False)
        mp.setattr(ai_native, "_force_python", force_python)
        return w
    return build


_TV_NAMES = ("TargetVisible", "_gated_fire_script_target_visible")


def _steps_watching_target_visible(n, entered):
    """fire_diff.fire_scene_steps(n), with the TargetVisible frames (the
    SDK stub, our gate, a wrapper) it enters counted into `entered`."""
    act = fire_diff.fire_scene_steps(n)

    def watched(w, mp):
        def prof(frame, event, arg):
            if event == "call" and frame.f_code.co_name in _TV_NAMES:
                entered[frame.f_code.co_name] = \
                    entered.get(frame.f_code.co_name, 0) + 1
        old = sys.getprofile()
        sys.setprofile(prof)
        try:
            return act(w, mp)
        finally:
            sys.setprofile(old)
    return watched


def _without_ai_native(run):
    """A run's result less ai_native's counters: the SDK side counts every
    Update `not_stock` (forced), the native side `native`."""
    out = dict(run)
    out["effects"] = {k: v for k, v in run["effects"].items()
                      if k != "ai_native"}
    return out


@pytest.mark.parametrize("gate", _GATES)
@pytest.mark.parametrize("seed", range(8))
def test_seeded_update_effects_match(gate, seed):
    sdk_seen, nat_seen = {}, {}
    want = fire_diff.run("engine", _gated_scene(seed, gate, True),
                         _steps_watching_target_visible(_STEPS, sdk_seen),
                         seed=seed)
    got = fire_diff.run("engine", _gated_scene(seed, gate, False),
                        _steps_watching_target_visible(_STEPS, nat_seen),
                        seed=seed)
    fallbacks = dict(nc.counts()["fire_fallbacks"])
    a, b = _without_ai_native(want), _without_ai_native(got)
    assert b == a, fire_diff.first_difference(b, a)
    # The native side ran the native Update, the SDK side never did.
    assert got["effects"]["ai_native"]["fire"]["native"] > 0
    assert want["effects"]["ai_native"]["fire"]["native"] == 0
    # The SDK side ran TargetVisible in Python; the native side only CALLS
    # a foreign wrapper (which runs the gate it wraps).
    assert sdk_seen, sdk_seen
    if gate == "foreign_wrapper":
        assert nat_seen.get("TargetVisible", 0) > 0, nat_seen
    else:
        assert nat_seen == {}, nat_seen
    # B13: a stock scene takes no fallback.
    assert not any(fallbacks.values()), fallbacks


# ── One FireScript, step by step ────────────────────────────────────────────

class _OneFire:
    """fire_diff's World with ONE FireScript on the Galaxy aiming at the
    Vorcha with `getters`' weapon systems; the gate installed if `gate`."""

    def __init__(self, mp, getters=("GetPhaserSystem",), gate=True):
        self.w = fire_diff.World(mp)
        if gate:
            ai_sensor_gate.install_ai_sensor_gate()
            self.w.on_close.append(ai_sensor_gate.uninstall_ai_sensor_gate)
        self.fs = pp.FireScript("Vorcha")
        self.node = PreprocessingAI_Create(self.w.galaxy, "Fire")
        self.node.SetPreprocessingMethod(self.fs, "Update")
        self.inst = self.node.GetPreprocessingInstance()
        for getter in getters:
            self.inst.AddWeaponSystem(getattr(self.w.galaxy, getter)())

    def update(self, n=1):
        out = None
        for _ in range(n):
            self.w.clock[0] += 0.2
            out = self.inst.Update(self.w.clock[0])
        return out

    def close(self):
        self.w.close()


@pytest.fixture
def one_fire(monkeypatch):
    made = []

    def make(**kw):
        s = _OneFire(monkeypatch, **kw)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(ai_native, "_force_python", False)
    ai_native.reset_stats()
    yield


def _fallbacks():
    return dict(nc.counts()["fire_fallbacks"])


def test_a_class_patch_of_start_firing_is_not_seen_by_native_update(
        one_fire, monkeypatch):
    """B1 (programme §3.2): the native Update runs the start-firing body of
    the system's kind; a StartFiring patched onto the system's class is
    not called by it (the SDK's own Update, by attribute, does call it)."""
    hits = []
    real = ws.PhaserSystem.StartFiring

    def patched(self, *args, **kwargs):
        hits.append(args)
        return real(self, *args, **kwargs)
    scene = one_fire()
    monkeypatch.setattr(ws.PhaserSystem, "StartFiring", patched,
                        raising=False)
    records = nc.counts()["k1_records"]
    scene.update(4)                      # visible, choose, fire, ...
    assert ai_native.stats()["fire"]["native"] == 4
    assert hits == []
    phasers = scene.w.galaxy.GetPhaserSystem()
    assert fire_diff.writes(phasers)[0] is True            # _fire_held
    assert nc.counts()["k1_records"] > records             # it armed
    # The SDK's Update calls the patch by attribute.
    monkeypatch.setattr(ai_native, "_force_python", True)
    scene.update(4)
    assert hits, "the SDK path never called the patched StartFiring"


def test_a_class_patch_of_set_power_level_is_not_seen_by_native_update(
        one_fire, monkeypatch):
    """OVR-1 slice 3e (programme §3.2): the native Update's App calls are
    the C functions (method_table::call_native): a SetPowerLevel patched
    onto PhaserSystem is not called by it, and the phasers' level is set;
    the SDK's own Update, a Python caller, calls the patch."""
    hits = []

    def patched(self, level):
        hits.append(level)
    scene = one_fire()
    phasers = scene.w.galaxy.GetPhaserSystem()
    phasers.SetPowerLevel(App.PhaserSystem.PP_MEDIUM)
    want = (App.PhaserSystem.PP_HIGH if scene.inst.bHighPower
            else App.PhaserSystem.PP_LOW)
    monkeypatch.setattr(ws.PhaserSystem, "SetPowerLevel", patched)
    scene.update(4)
    assert ai_native.stats()["fire"]["native"] == 4
    assert hits == []
    assert phasers.GetPowerLevel() == want            # the C function ran
    monkeypatch.setattr(ai_native, "_force_python", True)
    scene.update(4)
    assert hits, "the SDK path never called the patched SetPowerLevel"


def test_the_app_call_observer_sees_native_update_calls_only_while_set(
        one_fire):
    """The TEST-ONLY App-call observer (``method_table_set_call_observer``,
    the AddEvent seam's shape) is handed every native App call in place of
    call_native's body, (receiver, name, args); it calls body(obj, *args).
    Cleared, nothing sees the calls."""
    seen = []

    def observer(obj, name, args, body):
        seen.append((obj, name, args))
        return body(obj, *args)
    scene = one_fire()
    phasers = scene.w.galaxy.GetPhaserSystem()
    _h.method_table_set_call_observer(observer)
    try:
        scene.update(4)
    finally:
        _h.method_table_set_call_observer(None)
    assert [a for o, name, a in seen
            if o is phasers and name == "SetPowerLevel"], seen
    assert (scene.node, "GetShip", ()) in seen
    n = len(seen)
    scene.update(1)
    assert len(seen) == n
    with pytest.raises(TypeError):
        _h.method_table_set_call_observer(1)


def test_a_patch_of_ai_sensor_gate_can_detect_is_not_seen_with_rows(
        one_fire, monkeypatch):
    """B3 + Ruling CPA-48 N-2: the gate's can_detect is the C entry's body
    for EVERY pair; a patch of ai_sensor_gate.can_detect does not steer it.
    A target with no row (row-less via forget_rows, 3e Task 6) is the
    entry's counted refusal: not visible, and still no Python gate."""
    from engine.appc import sensor_detection as sd
    hits = []
    monkeypatch.setattr(ai_sensor_gate, "can_detect",
                        lambda *a, **k: hits.append(a) or False)
    scene = one_fire()
    sd.reset_counts()
    scene.update(1)                      # bTargetVisible starts 0: it looks
    assert hits == []
    assert scene.inst.bTargetVisible == 1            # the positive twin
    assert sd.counts()["native"] >= 1
    assert sd.counts()["python_rowless"] == 0
    assert "target_visible_python" not in _fallbacks()

    rowless.forget_row(scene.w.vorcha)
    scene.inst.bTargetVisible = 0                    # so the gate looks
    sd.reset_counts()
    scene.update(1)
    assert hits == []
    assert sd.counts() == {"native": 0, "python_rowless": 1, "refused": 0}
    assert scene.inst.bTargetVisible == 0            # refused: not visible


def _target_visible_native():
    return _h.fire_native_counts()["target_visible_native"]


def test_the_gate_refuses_a_rowless_target_and_counts_it_as_a_refusal(
        one_fire):
    """The merge-tier twin of the test above (Ruling CPA-48 N-2): the AI's
    TargetVisible gate reads a target with no row as NOT visible, counted
    python_rowless by the sensor queries and NOT as a native answer of the
    fire path (the gate's own `target_visible_native`). The positive twin,
    same scene with its row: visible, one native answer in each count."""
    from engine.appc import sensor_detection as sd
    scene = one_fire()
    sd.reset_counts()
    answered = _target_visible_native()
    scene.update(1)                      # bTargetVisible starts 0: it looks
    assert scene.inst.bTargetVisible == 1
    assert sd.counts() == {"native": 1, "python_rowless": 0, "refused": 0}
    assert _target_visible_native() == answered + 1

    rowless.forget_row(scene.w.vorcha)
    scene.inst.bTargetVisible = 0                    # so the gate looks
    sd.reset_counts()
    answered = _target_visible_native()
    scene.update(1)
    assert sd.counts() == {"native": 0, "python_rowless": 1, "refused": 0}
    assert scene.inst.bTargetVisible == 0            # refused: not visible
    assert _target_visible_native() == answered      # no native answer


@pytest.mark.parametrize("target", ["with_a_row", "rowless"])
def test_the_gate_off_the_main_thread_is_refused_and_counts_nothing(
        one_fire, monkeypatch, target):
    """The gate's can_detect is the sensor queries' object-level body, the
    thread FIRST (Ruling CPA-53): off the main thread it refuses before a
    row is resolved, so not even a row-less target is counted. The twin on
    the main thread is the test above."""
    import threading
    from engine.appc import sensor_detection as sd
    scene = one_fire()
    if target == "rowless":
        rowless.forget_row(scene.w.vorcha)

    def state():
        return (sd.counts(), _h.sensor_refusal_totals(),
                _target_visible_native(), scene.inst.bTargetVisible)
    sd.reset_counts()
    before = state()
    with monkeypatch.context() as mp:
        main_thread.name_main(mp, threading.get_ident() + 1)
        with pytest.raises(RuntimeError) as e:
            scene.update(1)
    assert str(e.value).startswith("sensor_can_detect:"), e.value
    assert state() == before


def _tree_with(monkeypatch, scene, hook):
    """``scene.node.GetAllAIsInTree()`` answering the real tree plus
    `hook`, for a UsingWeaponType callback. The SDK's Update (a Python
    caller) reaches the instance attribute; the native Update calls the
    node's C GetAllAIsInTree (OVR-1 slice 3e), so the same answer reaches
    it through the TEST-ONLY App-call observer instead."""
    real_tree = scene.node.GetAllAIsInTree
    tree = lambda: list(real_tree()) + [hook]               # noqa: E731
    monkeypatch.setattr(scene.node, "GetAllAIsInTree", tree, raising=False)

    def route(obj, name, args, body):
        if obj is scene.node and name == "GetAllAIsInTree":
            return tree()
        return body(obj, *args)
    _h.method_table_set_call_observer(route)    # the conftest reset clears it


class _ShiftyAI:
    """A code AI that is no ArtificialIntelligence: GetShip answers the
    ship for GetTarget's call, then None (P6: its GetShip is called)."""

    def __init__(self, ship):
        self.ship = ship
        self.calls = 0

    def GetShip(self):
        self.calls += 1
        return self.ship if self.calls == 1 else None

    def GetAllAIsInTree(self):
        return [self]


@pytest.mark.parametrize("how", ["no_code_ai_attribute", "no_ship"])
def test_target_visible_without_a_ship_writes_one(how, one_fire,
                                                  monkeypatch):
    """Review Focus 5: the gate writes 1 when there is no ship -- pCodeAI
    gone (a UsingWeaponType handler deletes it before TargetVisible runs)
    or a code AI whose GetShip answers None -- even though the firer could
    not detect the target (its sensors destroyed). As the Python gate."""
    out = {}
    for force_python in (True, False):
        scene = one_fire()
        scene.w.galaxy.GetSensorSubsystem().SetDestroyed(1)
        if how == "no_code_ai_attribute":
            inst = scene.inst

            class _Hook:
                def CallExternalFunction(self, name, weapons):
                    del inst.pCodeAI
            _tree_with(monkeypatch, scene, _Hook())
            inst.bCallUsingWeaponTypeFunc = 1
        else:
            scene.inst.pCodeAI = _ShiftyAI(scene.w.galaxy)
        monkeypatch.setattr(ai_native, "_force_python", force_python)
        entered = []

        def prof(frame, event, arg):
            if event == "call" and frame.f_code.co_name in _TV_NAMES:
                entered.append(frame.f_code.co_name)
        sys.setprofile(prof)
        try:
            scene.update(1)
        finally:
            sys.setprofile(None)
        out[force_python] = (scene.inst.bTargetVisible, entered)
    assert out[True] == (1, ["_gated_fire_script_target_visible"]), out
    assert out[False] == (1, []), out


def test_the_gate_without_a_ship_off_the_main_thread_counts_nothing(
        one_fire, monkeypatch):
    """With no ship the gate asks no sensor query, so the thread check is
    its own, made before its count (Ruling CPA-53): off the main thread it
    refuses, `target_visible_native` and bTargetVisible untouched. The twin
    on the main thread writes 1 and counts one native answer."""
    import threading
    out = {}
    for off_main in (True, False):
        scene = one_fire()
        scene.inst.pCodeAI = _ShiftyAI(scene.w.galaxy)
        before = (_target_visible_native(), scene.inst.bTargetVisible)
        assert before[1] == 0
        if off_main:
            with monkeypatch.context() as mp:
                main_thread.name_main(mp, threading.get_ident() + 1)
                with pytest.raises(RuntimeError) as e:
                    scene.update(1)
            assert str(e.value).startswith("fire_target_visible_gate:"), e.value
        else:
            scene.update(1)
        out[off_main] = (_target_visible_native() - before[0],
                         scene.inst.bTargetVisible)
    assert out == {True: (0, 0), False: (1, 1)}


_CONTEXTS: list = []


def test_native_context_inside_update_callbacks_is_stand_in(one_fire,
                                                             monkeypatch):
    """B11: an SDK callback the native Update makes (a UsingWeaponType
    hook) reads "stand-in"; a Python fallback gate our bodies call --
    start-firing's old body, run here for a system whose parent has no row
    (prescan_gate_row): its offline gate and its detect gate -- reads
    "engine". (TargetVisible's gate has no Python
    fallback since T20 slice 20k-c.) Outside every native body: None."""
    from engine.appc import sensor_detection as sd
    scene = one_fire()
    inst = scene.inst

    class _Hook:
        def CallExternalFunction(self, name, weapons):
            _CONTEXTS.append(("hook", _h.native_context()))
    _tree_with(monkeypatch, scene, _Hook())
    real_offline = ws._is_offline
    real_detect = sd.can_detect
    monkeypatch.setattr(
        ws, "_is_offline",
        lambda s: _CONTEXTS.append(("offline", _h.native_context()))
        or real_offline(s))
    monkeypatch.setattr(
        sd, "can_detect",
        lambda a, b: _CONTEXTS.append(("detect", _h.native_context()))
        or real_detect(a, b))
    del _CONTEXTS[:]
    holder = ws.ShipSubsystem("Holder")
    _sm.put(scene.w.galaxy.GetPhaserSystem(), _parent_subsystem=holder)
    rowless.forget_row(holder)
    inst.bCallUsingWeaponTypeFunc = 1
    scene.update(3)                      # look, choose, fire the phasers
    assert ("hook", "stand-in") in _CONTEXTS, _CONTEXTS
    assert ("detect", "engine") in _CONTEXTS, _CONTEXTS
    assert ("offline", "engine") in _CONTEXTS, _CONTEXTS
    assert {c for _w, c in _CONTEXTS} == {"stand-in", "engine"}, _CONTEXTS
    assert _h.native_context() is None
    assert _fallbacks()["prescan_gate_row"] >= 1
    del _CONTEXTS[:]


@pytest.mark.parametrize("memos", ["off", "on"])
def test_the_stub_decision_reads_engine(memos, one_fire):
    """B11: TargetVisible's stub decision asks ai_native.is_stock_sdk_function
    (ours, not the SDK body's call) under "engine". With the memos off (any
    Python but 3.11) it asks on every look; on, at most once (a miss)."""
    scene = one_fire(gate=False)            # TargetVisible: the SDK stub
    seen = []

    def prof(frame, event, arg):
        # The stub decision only: the class's stock rule (preprocessor_is_
        # stock's _verdict_pp, asked by the C Update since Task 5, under
        # "engine" too) asks the same function per FireScript method.
        if event == "call" and \
                frame.f_code.co_name == "is_stock_sdk_function" and \
                frame.f_back.f_code.co_name != "_verdict_pp":
            seen.append(_h.native_context())
    _h.ai_memo_force_off(memos == "off")
    try:
        for _ in range(3):
            scene.inst.bTargetVisible = 0        # it looks
            sys.setprofile(prof)
            try:
                scene.update(1)
            finally:
                sys.setprofile(None)
            assert scene.inst.bTargetVisible == 1
    finally:
        _h.ai_memo_force_off(False)
    assert ai_native.stats()["fire"]["native"] == 3
    assert set(seen) <= {"engine"}, seen
    if memos == "off":
        assert seen.count("engine") == 3, seen
    else:
        assert seen.count("engine") <= 1, seen


# ── The stock fight enters no engine frame ──────────────────────────────────

#: The engine modules a stock FireScript's own bodies lived in, and
#: ai_native (our stock decisions).
_WATCHED = frozenset({ws.__name__, nc.__name__, ai_sensor_gate.__name__,
                      ai_native.__name__})


def _under_effect_queue(frame):
    """`frame` runs inside a session-end delivery (effect_queue): exception
    (c)'s handlers, not the fire path."""
    f = frame.f_back
    while f is not None:
        if f.f_globals.get("__name__") == "engine.appc.effect_queue":
            return True
        f = f.f_back
    return False


@pytest.mark.parametrize("variant", ["gate", "stub_memos_off"])
@pytest.mark.parametrize("seed", range(2))
def test_update_enters_no_engine_frame_on_a_stock_fight(seed, variant):
    """Inside a stock FireScript's native Update, no frame of
    weapon_subsystems, native_combat or ai_sensor_gate is entered under the
    "engine" context, and our gate is never entered at all. Frames the SDK
    body's own calls enter (StopFiringAtTarget, SetPowerLevel: "stand-in")
    are its own; session-end deliveries are exception (c): since C runtime
    phase 2 Task 11 the weapon deliveries are C, so a delivery's frames are
    known by the drain's "delivery" native context, not by an effect_queue
    caller, and _post_cant_fire is C (no frame). ai_native is ours: never entered under "stand-in"
    (B11 would file it as the SDK's) -- the stub decision on a memo miss,
    every call with the memos off (the `stub_memos_off` variant: the gate
    not installed), reads "engine", as does the stock rule the C Update
    asks on a memo miss (Task 5)."""
    bad = []

    def prof(frame, event, arg):
        if event != "call":
            return
        module = frame.f_globals.get("__name__")
        if module not in _WATCHED:
            return
        name = frame.f_code.co_name
        ctx = _h.native_context()
        if name == "_gated_fire_script_target_visible":
            bad.append((module, name, ctx))
        elif module == ai_native.__name__:
            if ctx == "stand-in":
                bad.append((module, name, ctx))
        elif ctx not in ("stand-in", "delivery") and \
                not _under_effect_queue(frame):
            bad.append((module, name, ctx))

    base = fire_diff.fire_scene(seed)

    def build(mp):
        w = base(mp)
        if variant == "stub_memos_off":
            ai_sensor_gate.uninstall_ai_sensor_gate()
        return w

    def act(w, mp):
        w.trace = []
        for _ in range(_STEPS):
            w.clock[0] += 0.2
            fire_diff._perturb(w, mp, w.step_rng)
            for fire in w.fires:
                sys.setprofile(prof)
                try:
                    fire.inst.Update(w.clock[0])
                except Exception:               # noqa: BLE001 -- as the walk
                    pass
                finally:
                    sys.setprofile(None)
            nc.k1_pump(w.ships, 0.2)

    _h.ai_memo_force_off(variant == "stub_memos_off")
    try:
        run = fire_diff.run("engine", build, act, seed=seed)
    finally:
        _h.ai_memo_force_off(False)
    assert run["outcome"][0] == "ok", run["outcome"]
    assert bad == [], bad
    assert run["effects"]["ai_native"]["fire"]["native"] > 0
    # B13 (the World reset the counts when it was built).
    after = dict(nc.counts()["fire_fallbacks"])
    assert not any(after.values()), after


# ── R-T1d: the dispatch picks the body StartFiring resolves to ─────────────

_OWNER = {"base": "WeaponSystem", "held": "_HeldFireWeaponSystem",
          "torpedo": "TorpedoSystem", "tractor": "TractorBeamSystem"}


def _weapon_system_classes():
    seen, todo = set(), [ws.WeaponSystem]
    while todo:
        cls = todo.pop()
        if cls not in seen:
            seen.add(cls)
            todo.extend(cls.__subclasses__())
    return sorted((c for c in seen if c.__module__ == ws.__name__),
                  key=lambda c: c.__qualname__)


def test_update_dispatch_picks_the_body_start_firing_resolves_to():
    """Controller ruling R-T1d: for every stock weapon-system class, the
    kind fire::update dispatches on (kind_of, the _test binding) is the
    class whose own C descriptor `cls.StartFiring` resolves to, so a kind
    mismatch cannot hide behind the fire scene running native on both
    sides."""
    classes = _weapon_system_classes()
    names = {c.__name__ for c in classes}
    assert {"WeaponSystem", "TorpedoSystem", "PhaserSystem",
            "PulseWeaponSystem", "TractorBeamSystem", "PhaserBank",
            "PulseWeapon", "TractorBeam"} <= names, names
    for cls in classes:
        kind = _h._test_start_firing_kind_of(cls)
        owner = getattr(ws, _OWNER[kind])
        assert type(owner.__dict__["StartFiring"]).__name__ == \
            "method_descriptor"
        assert cls.StartFiring is owner.__dict__["StartFiring"], \
            (cls, kind)


# ── B11 in the rating and the avoid scan ────────────────────────────────────

def test_rating_and_avoid_scan_callbacks_read_stand_in(monkeypatch):
    """The rating's Python callbacks run under "stand-in": a damage ledger's
    own ``__contains__`` (the SDK's ``has_key``, which the rating calls on a
    ledger that is not an exact dict). Since C runtime phase 2 Task 18 a
    shield class's own GetShieldPercentage is not called (the rating calls
    the method table's C function: method_table.h THE RULE)."""
    from engine.appc.objects import ObjectGroup
    from engine.appc.planet import _ProximityIteration
    from engine.appc.ships import ShipClass, ShipClass_Create
    from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
    seen = []

    class Shield(ShieldSubsystem):
        def GetShieldPercentage(self):
            seen.append(("shield", _h.native_context()))
            return 0.5

    class Ledger(dict):
        def __contains__(self, key):
            seen.append(("rating", _h.native_context()))
            return dict.__contains__(self, key)

    pset = App.SetClass_Create()
    pset.SetName("StandIn")
    App.g_kSetManager._sets["StandIn"] = pset
    try:
        ours = ShipClass_Create("Ours")
        ours.SetHull(HullSubsystem("Hull"))
        pset.AddObjectToSet(ours, "Ours")
        them = ShipClass_Create("Them")
        them.SetHull(HullSubsystem("Hull"))
        them.SetTranslateXYZ(0.0, 40.0, 0.0)
        pset.AddObjectToSet(them, "Them")
        ship_members.put(them, _shield_subsystem=Shield("Shield"))
        group = ObjectGroup()
        group.AddName("Them")
        node = PreprocessingAI_Create(ours, "Select")
        node.SetPreprocessingMethod(pp.SelectTarget(group), "Update")
        inst = node.GetPreprocessingInstance()
        inst.dDamageReceived = Ledger()
        ai_native.reset_stats()
        inst.GetTargetRating(them)
        assert ai_native.stats()["select"]["native"] == 1
        assert seen == [("rating", "stand-in")], seen

        # The avoid scan's SDK NeedToAvoid half is retired with the
        # `_radius` descriptor (C runtime phase 2 Task 8): it took a
        # row-less ship's int radius out of the dict, and an ObjectClass's
        # radius is now its native record's double, read natively.
        assert _h.native_context() is None
    finally:
        App.g_kSetManager._sets.pop("StandIn", None)
