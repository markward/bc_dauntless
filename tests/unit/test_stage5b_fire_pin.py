"""Stage 5b's exit pin, without a launch (native App layer Stage 5b Task 8,
spec 2026-11-16-native-app-stage5b-fire-design.md §2 item 8, B11, B13).

Stage 5b made the AI's fire path native: a stock FireScript's Update is a
C callable (Task 5) running ``fire::update``, which calls the one C
start-firing body (Task 3; its gates from rows) and TargetVisible natively
(Task 4); the K1 session is C (Task 2); ``subsystems_hidden`` answers from
rows (Task 6) and the target-subsystem sync is C (Task 7). This test pins
that on a synthetic stock fight, with no mission launch (our design):
`n_ships` Galaxies (``loadspacehelper.CreateShip``), each running the SDK's
``AI.Compound.FedAttack.CreateAI(ship, "Target<i>")``, face `n_ships`
Vorchas named ``Target<i>`` in one set. Each tick is the AI roster
(``ai_driver.tick_all_ai``, the native walk) and the charging kernel
(``host_loop._advance_weapons``), on the real game clock.

WHAT "FROM THE FIRE PATH" MEANS (controller ruling PF8). ``sys.setprofile``
sees every Python frame. Most of :data:`FIVE_B_NAMES` still exist and have
callers outside the fire path (``sensor_detection.can_detect``: the sensor
sweep; ``subsystems._is_offline``: the subsystem stage; ``ids.
get_object_by_id``: SDK scripts through ``ObjectClass_GetObjectByID``;
``native_combat.now`` / ``drain``: the tick boundary; ``effect_queue.
deferring``: the deliveries' own broadcasts), so the pin is not
process-wide. A name is judged when a native body of the fire path enters
it DIRECTLY: it is entered under a B11 native context
(``_dauntless_host.native_context()`` "engine" or "stand-in") and its Python
caller was entered outside that context (no Python frame between it and the
native body). That is the shape a counted fallback or a reintroduced Python
call has (the C body calling Python by name); a call made by Python that a
native body called (the session-end delivery's spawns and broadcasts, an SDK
method's own callees) is that Python's, not the fire path's. The rating and
the avoid scan push "stand-in" too: their direct calls are judged with the
fire path's. Blind spot (our design): a native body entered from Python
that was itself entered under the same label ("engine" called from a
delivery under "engine") is not told apart from that Python; its fallbacks
are still counted (B13, asserted 0 here).

Judged wherever entered (:data:`_ANYWHERE`): the Python 5b deleted or
replaced with C (:data:`_NOW_C`, :data:`_GONE`; nothing else may call
them); the SDK's own ``FireScript.TargetVisible`` stub (the gate replaces
it, so entering it means a stub misread as a call); and the FireScript's
Python closure ``_non_lethal_class.<locals>.Update`` when its ``self`` is a
FireScript (other SDK preprocessors keep that closure).

Out of scope: ``native_combat.k1_pump`` (the per-tick K1 walk over firing
systems, host_loop's ``sim.combat``), not 5b's chain; it is not ticked here.

* :func:`test_a_stock_fight_enters_none_of_5bs_python` -- none of
  :data:`FIVE_B_NAMES` is entered from the fire path, every B13 fallback
  counter reads 0 (``nc.counts()["fire_fallbacks"]``), the Python a native
  body enters directly under "engine" is only :data:`ALLOWED`, and the scene
  really fired: every FireScript Update native, each weapon kind (beam,
  pulse, torpedo, tractor) through a K1 session, the TargetVisible gate and
  subsystems_hidden answered natively (``fire_native_counts``).
* :func:`test_census_of_engine_frames_by_native_context` -- the same scene
  at N and 2N; every engine frame entered with no SDK frame above it,
  labelled by its native context at entry, printed sorted by growth: Task 9's
  review input. Asserts only that the census is not vacuous.

``preprocessor_is_stock`` is pinned never-entered only where the stock-rule
memo is live (CPython 3.11, ``ai_memo_status()["enabled"]``): with the memos
off the C Update asks it on every call by design (Review Focus 2), so there
it is left out of the asserted set, with that reason (PF8).
"""
from tests.helpers import obj_ids  # noqa: E402
import collections
import importlib
import math
import os
import sys

import pytest

import App

from engine.appc import ai_native
from engine.appc import native_combat as nc
from tests.helpers import game_clock

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# A stale or missing build fails the collection loudly: a module-level skip
# would turn the pin off silently.
assert _h is not None and hasattr(_h, "native_context") and hasattr(
    _h, "fire_sync_target_subsystem"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")

#: Untraced ticks first (the trees' first activation, the builders, the first
#: target pick, the first volleys), then the traced ones.
WARM_TICKS = 60
TRACED_TICKS = 180
TICK_DT = 1.0 / 60.0
#: Where the game clock starts (game_clock.pin).
T0 = 100.0
#: Each Vorcha sits this far ahead (+Y) of its Galaxy: inside phaser range,
#: so the FireScripts fire. The pairs are PAIR_SPACING apart along X.
TARGET_Y = 100.0
PAIR_SPACING = 400.0

_WS = "engine.appc.weapon_subsystems"
_NC = "engine.appc.native_combat"
_EQ = "engine.appc.effect_queue"
_AD = "engine.appc.ai_driver"
_CLOSURE = ("engine.appc.ai_optimized", "_non_lethal_class.<locals>.Update")
#: The SDK's FireScript.TargetVisible stub (AI/Preprocessors.py:344).
_SDK_TV = ("AI.Preprocessors", "FireScript.TargetVisible")

#: 5b's Python, by (f_globals["__name__"], co_qualname): never entered from
#: the fire path. The plan's list, plus Task 7's sync and its helper (the
#: sync is C since Task 7; the helper is gone).
FIVE_B_NAMES = frozenset({
    (_WS, "WeaponSystem.StartFiring"),
    (_WS, "TorpedoSystem.StartFiring"),
    (_WS, "_HeldFireWeaponSystem.StartFiring"),
    (_WS, "TractorBeamSystem.StartFiring"),
    (_WS, "_cloak_blocks_fire"),
    (_WS, "_dewarp_blocks_fire"),
    (_WS, "_target_undetectable"),
    (_WS, "_HeldFireWeaponSystem._can_engage"),
    (_WS, "PhaserSystem._can_engage"),
    (_WS, "PhaserSystem._target_in_system_range"),
    (_WS, "_target_within_range_gu"),
    ("engine.appc.subsystems", "_is_offline"),
    (_NC, "k1_system"),
    (_NC, "k1_tractor_start"),
    (_NC, "_k1_entry"),
    (_NC, "run_k1"),
    (_NC, "_run_k1"),
    (_NC, "_k1_clocks"),
    (_NC, "now"),
    (_NC, "drain"),
    (_NC, "_k1_compute_enter"),
    (_NC, "_k1_compute_exit"),
    (_EQ, "session"),
    (_EQ, "session_ended"),
    (_EQ, "deferring"),
    _CLOSURE,
    ("engine.appc.ai_native", "preprocessor_is_stock"),
    ("engine.appc.ai_native", "note"),
    ("engine.appc.ai_sensor_gate", "_gated_fire_script_target_visible"),
    ("engine.appc.sensor_detection", "can_detect"),
    ("engine.appc.sensor_detection", "is_hidden_by_cloak"),
    ("engine.appc.sensor_detection", "concealment_at"),
    ("engine.appc.sensor_media", "subsystems_hidden"),
    ("engine.appc.sensor_media", "medium_unknown"),
    ("engine.rocks.far_tier", "field_strength_at"),
    ("engine.appc.ship_iter", "active_set"),
    ("engine.systems.frames", "viewing_set"),
    ("engine.core.ids", "get_object_by_id"),
    (_AD, "_sync_fire_script_target_subsystem"),
    (_AD, "_subsystem_belongs_to"),
    ("engine.appc.ai_optimized", "_fire_update"),
    (_NC, "_k1_system_ships"),
    _SDK_TV,
})

#: Python defs 5b replaced with C: the attribute is now a C object (the
#: StartFiring descriptor of Task 3, the sync of Task 7).
_NOW_C = frozenset({
    (_WS, "WeaponSystem.StartFiring"),
    (_WS, "TorpedoSystem.StartFiring"),
    (_WS, "_HeldFireWeaponSystem.StartFiring"),
    (_WS, "TractorBeamSystem.StartFiring"),
    (_AD, "_sync_fire_script_target_subsystem"),
})
#: Python defs Stage 9+10 Task D4 replaced with C after 5b (spec
#: 2026-11-19-native-app-stage9-10-design.md, the D4 as-built block): the
#: effect drain is C, and effect_queue's ``deferring`` / ``session_ended`` /
#: ``flush`` ARE the C functions (``_h.effect_*``). Pinned as C like
#: :data:`_NOW_C` (no Python code, so no Python frame of theirs can be
#: entered); ``flush`` is not one of :data:`FIVE_B_NAMES` (the K1 session's
#: end used to enter it directly under "engine": it was :data:`ALLOWED`),
#: so it is pinned C here and judged wherever entered.
_NOW_C_STAGE910 = frozenset({
    (_EQ, "deferring"),
    (_EQ, "session_ended"),
    (_EQ, "flush"),
})
#: Python defs C runtime phase 2 Task 8 (fix round 1) replaced with C: THE
#: OBJECT ID REGISTRY is native (native/src/host/object_ids.h), and
#: ``ids.get_object_by_id`` IS the host function. Pinned as C like
#: :data:`_NOW_C_STAGE910` (no Python frame of it can be entered).
_NOW_C_T8 = frozenset({
    ("engine.core.ids", "get_object_by_id"),
})
#: C runtime phase 2 Task 11 fix round 1: the range gate's Python body is
#: deleted; the name is bound to its C front-end (weapons_native.cc geom).
_NOW_C_T11F = frozenset({
    ("engine.appc.weapon_subsystems", "_target_within_range_gu"),
})
#: C runtime phase 2 Task 11: the weapon classes' `_can_engage` are C
#: methods from the method table (methods/weapon.def), no Python code.
_NOW_C_T11 = frozenset({
    ("engine.appc.weapon_subsystems", "PhaserSystem._can_engage"),
    ("engine.appc.weapon_subsystems", "_HeldFireWeaponSystem._can_engage"),
})
#: C runtime phase 2 Task 20 slice 20k-c: the sensor rule's Python copies
#: are deleted; the three names ARE the C entry points
#: (native/src/host/sensor_queries.cc), no Python code.
_NOW_C_T20K = frozenset({
    ("engine.appc.sensor_detection", "can_detect"),
    ("engine.appc.sensor_detection", "is_hidden_by_cloak"),
    ("engine.appc.sensor_detection", "concealment_at"),
})
#: C runtime phase 2 Task 20 slice 20-F2: the drain's Python body is
#: deleted; native_combat.drain IS THE DRAIN's binding (native/src/host/
#: combat_drain.h), no Python code (the K1 entry calls its C directly).
_NOW_C_T20F2 = frozenset({
    (_NC, "drain"),
})
#: Python defs 5b deleted outright: the C sync does _subsystem_belongs_to's
#: work (Task 7), the C Update _fire_update's (Task 5), the C K1 session
#: builds the ship list _k1_system_ships built (Task 2).
_GONE = frozenset({
    (_AD, "_subsystem_belongs_to"),
    ("engine.appc.ai_optimized", "_fire_update"),
    (_NC, "_k1_system_ships"),
    # C runtime phase 2 Task 11: PhaserSystem's range check is its C
    # `_can_engage` (no separate helper).
    ("engine.appc.weapon_subsystems", "PhaserSystem._target_in_system_range"),
    # C runtime phase 2 Task 20 slice 20-Z: THE K1 COMPUTE STACK is C
    # (kernel_session.h); the Python enter / exit are deleted.
    (_NC, "_k1_compute_enter"),
    (_NC, "_k1_compute_exit"),
    # (20-Z) the SDK routes' clocks are the C entry's replicas; the Python
    # copy is frozen in tests/helpers/oracle_k1_glue.py.
    (_NC, "_k1_clocks"),
    (_NC, "now"),
})
#: Judged wherever entered (see the module docstring); _CLOSURE too, when
#: its self is a FireScript.
_ANYWHERE = (_NOW_C | _NOW_C_STAGE910 | _NOW_C_T20K | _NOW_C_T20F2 | _GONE
             | {_SDK_TV})

_IS_STOCK = ("engine.appc.ai_native", "preprocessor_is_stock")

#: Whether the stock-rule memos are live (CPython 3.11 and their self-test
#: passed). Read at import, before any test forces them off.
_MEMOS_LIVE = bool(_h.ai_memo_status()["enabled"])

#: What the pin asserts never entered. Without the memos the C Update asks
#: the stock rule on every call by design (Task 5, Review Focus 2;
#: test_fire_update_callable.py pins that path), so there it is skipped,
#: with this reason (PF8).
ASSERTED = FIVE_B_NAMES if _MEMOS_LIVE else FIVE_B_NAMES - {_IS_STOCK}

#: The Python a native body of the fire path may enter DIRECTLY under the
#: "engine" context, each with its reason. Everything else ours under
#: "engine" is C since 5b. Since Stage 9+10 Task D4 that is everything with
#: the memos live: the K1 session's end runs the C drain, whose deliveries
#: (spawns, events, sounds: Python by design, B5) are entered under the
#: innermost "delivery" context, not "engine" (``effect_queue.flush``, the
#: one entry 5b allowed here, is C: :data:`_NOW_C_STAGE910`). (Under "stand-in" the direct calls are the SDK
#: body's own -- App casts, getters with Python bodies, SetPowerLevel:
#: SDK-forced, B11 -- and only FIVE_B_NAMES is judged there.)
#: (fire::update's choice counter, ``ai_native.count``, is written in place
#: since Stage 5 Task 9: no longer entered.)
ALLOWED = {}
if not _MEMOS_LIVE:
    # PF8: without the memos (any Python but 3.11, or DAUNTLESS_AI_MEMOS=0)
    # the C Update asks the stock rule and the module surface on every call
    # by design (Task 5, Review Focus 2), and fire::update's TargetVisible
    # asks whether a stock stub is the SDK's (tv_decide, under "engine").
    _NO_MEMO = ("without the memos (3.12+, DAUNTLESS_AI_MEMOS=0) every call "
                "asks it by design (PF8; Task 5 Review Focus 2)")
    ALLOWED.update({
        _IS_STOCK: _NO_MEMO,
        ("engine.appc.ai_native", "is_stock_sdk_function"): _NO_MEMO,
        ("engine.appc.ai_optimized", "_fire_surface_globals"): _NO_MEMO,
    })

#: The fire path's fallback counters (B13; nc.counts()["fire_fallbacks"]):
#: the start-firing prescan's, the K1 session's target-list read and
#: subsystems_hidden's (the TargetVisible gate hands nothing back since T20
#: slice 20k-c). ``hidden_belt_fill``
#: (combat_field_counts) is a cache fill, not a fallback (PF12), so not here.
B13_COUNTERS = frozenset({
    "prescan_pending", "prescan_system_row",
    "prescan_ship_row", "prescan_target_row",
    "prescan_sets", "prescan_kind", "prescan_gate_row",
    "session_target_list",
    "hidden_view", "hidden_target_row", "hidden_frame_row",
    "hidden_source_stale", "hidden_belt_miss",
})

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
_TESTS = os.path.join(_ROOT, "tests") + os.sep


def _kind(filename):
    """"tests", "python" (the interpreter's own files), "sdk" (BC's
    scripts, lifted from the install: anything under the game root, which
    may sit inside the project) or "engine" (this project's)."""
    if filename.startswith(_TESTS):
        return "tests"
    if "/lib/python3" in filename or filename.startswith("<"):
        return "python"
    from engine import paths
    if filename.startswith(str(paths.game_root()) + os.sep):
        return "sdk"
    if filename.startswith(_ROOT + os.sep):
        return "engine"
    return "sdk"


@pytest.fixture(autouse=True)
def _game_and_sets(monkeypatch):
    from engine.appc import ai_sensor_gate
    from engine.core.game import Game, Episode, Mission, _set_current_game
    monkeypatch.setattr(ai_native, "_force_python", False)
    # The AI sensor gate, as production installs it (host_loop.
    # _bootstrap_firing_pipeline): FireScript.TargetVisible is our gate,
    # which fire::update runs natively. The per-test reset uninstalls it.
    ai_sensor_gate.install_ai_sensor_gate()
    mission = Mission()
    mission.SetScript("tests.unit.test_stage5b_fire_pin")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    App.g_kSetManager._sets.clear()
    try:
        yield
    finally:
        ai_sensor_gate.uninstall_ai_sensor_gate()
        App.g_kSetManager._sets.clear()
        App.g_kEventManager.RemoveAllBroadcastHandlers()
        _set_current_game(None)


class _Fight:
    """The scene: `n` Galaxy/Vorcha pairs in set "Pin5b". Every Galaxy runs
    a stock FedAttack on its own Vorcha (phasers: the held beam kind;
    photon torpedoes) under a tractor FireScript (TBS_HOLD on the same
    Vorcha, SDK-built as TowAway.py builds one: a PreprocessingAI holding
    the attack tree); every Vorcha runs a stock NonFedAttack on its Galaxy
    (disruptor cannons: the pulse kind; torpedoes)."""

    def __init__(self, mp, n):
        import loadspacehelper
        import AI.Compound.FedAttack as fed
        import AI.Compound.NonFedAttack as nonfed
        import AI.Preprocessors as pp
        from engine.appc.math import TGMatrix3
        from engine.appc.time_slice import g_kAIManager
        g_kAIManager.clear()
        nc.reset()
        nc.configure({})
        ai_native.reset_stats()
        self.clock = game_clock.pin(mp, T0)
        self.set = App.SetClass_Create()
        self.set.SetName("Pin5b")
        App.g_kSetManager._sets["Pin5b"] = self.set
        self.galaxies, self.vorchas = [], []
        for i in range(n):
            x = PAIR_SPACING * i
            galaxy = loadspacehelper.CreateShip(
                "Galaxy", self.set, "Galaxy%d" % i, None, 0, 0)
            galaxy.SetTranslateXYZ(x, 0.0, 0.0)
            vorcha = loadspacehelper.CreateShip(
                "Vorcha", self.set, "Target%d" % i, None, 0, 0)
            vorcha.SetTranslateXYZ(x, TARGET_Y, 0.0)
            m = TGMatrix3()
            m.MakeZRotation(math.pi)              # facing its Galaxy
            vorcha.SetMatrixRotation(m)
            self.galaxies.append(galaxy)
            self.vorchas.append(vorcha)
        for i, (galaxy, vorcha) in enumerate(zip(self.galaxies,
                                                 self.vorchas)):
            tractor = pp.FireScript("Target%d" % i)
            tractor.AddTractorBeam(galaxy, App.TractorBeamSystem.TBS_HOLD)
            node = App.PreprocessingAI_Create(galaxy, "TractorHold")
            node.SetInterruptable(1)
            node.SetPreprocessingMethod(tractor, "Update")
            node.SetContainedAI(fed.CreateAI(galaxy, "Target%d" % i))
            galaxy.SetAI(node)
            vorcha.SetAI(nonfed.CreateAI(vorcha, "Galaxy%d" % i))
        self.ships = self.galaxies + self.vorchas
        self.tick_no = 0

    def tick(self, n):
        from engine import host_loop
        from engine.appc import ai_driver
        for _ in range(n):
            self.tick_no += 1
            t = T0 + self.tick_no * TICK_DT
            self.clock[0] = t
            ai_driver.tick_all_ai(t)
            host_loop._advance_weapons(self.ships, TICK_DT)


def _retire():
    """Drop what the scene left behind, so it plays no part in the next one
    (the census runs two scenes in one test): the mission-scoped state, by
    the one list the mission swap and the per-test reset share
    (host_loop.reset_mission_state), the sets, the event handlers and the
    id registry (which holds every TGObject strongly), then a collection.
    A survivor keeps its mirror rows: an old ship still pending part-slot
    resolution made every K1 session of the next scene find work and call
    the Python resolve (seen while writing this test)."""
    import gc
    from engine import host_loop
    from engine.core import ids
    host_loop.reset_mission_state(None)
    _h.aitree_release_walk_state()    # the walk's last ship, held in C
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers()
    obj_ids.strong_clear()
    ids.clear_weak()        # the conditions' native id entries too (B6)
    for _ in range(3):
        gc.collect()
    # Conditions that outlive the collection give their reference back now,
    # while the shared entry exists, and are told their finaliser has
    # nothing left to do (as tests/unit/test_ai_sdk_scripts_vectors.py's
    # _retire_previous_side).
    mod = sys.modules.get("Conditions.ConditionIncomingTorps")
    if mod is not None:
        class _Retired:
            def RemoveReference(self, *args):
                pass
        for obj in gc.get_objects():
            if type(obj) is mod.ConditionIncomingTorps and not isinstance(
                    obj.pInternal, _Retired):
                obj.pInternal.RemoveReference(obj, obj.pCodeCondition)
                obj.pInternal = _Retired()
    for name, mod in list(sys.modules.items()):
        if name.startswith("Conditions.") and isinstance(
                getattr(mod, "g_dInternalInstances", None), dict):
            mod.g_dInternalInstances.clear()


def _traced(n_ships, profile):
    """Build the scene, warm it, then run TRACED_TICKS under `profile`.
    Returns ``(nc.counts(), ai_native.stats(), fire_native_counts())`` as
    the run left them; the scene is retired after."""
    with pytest.MonkeyPatch.context() as mp:
        fight = _Fight(mp, n_ships)
        try:
            fight.tick(WARM_TICKS)
            sys.setprofile(profile)
            try:
                fight.tick(TRACED_TICKS)
            finally:
                sys.setprofile(None)
            return (nc.counts(), ai_native.stats(), _h.fire_native_counts())
        finally:
            del fight
            _retire()


def _resolve(module_name, qualname):
    """The live object `qualname` names in `module_name`, or None when an
    attribute on the way is missing."""
    obj = importlib.import_module(module_name)
    for part in qualname.split(".<locals>.")[0].split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    # A contextmanager (effect_queue.session): its generator's frame is the
    # one entered, keyed by the generator function's own qualname.
    return getattr(obj, "__wrapped__", obj)


def test_every_name_is_spelled_as_the_code_spells_it():
    """A typo in :data:`FIVE_B_NAMES` would pin nothing: every module
    imports; a name still Python resolves to a function with that very
    co_qualname (so a method is keyed by the class that defines it); a name
    5b made C resolves to no Python code; a name 5b deleted is absent."""
    from engine.appc import ai_sensor_gate
    import AI.Preprocessors as pp
    for module_name, qualname in sorted(FIVE_B_NAMES | _NOW_C_STAGE910):
        obj = _resolve(module_name, qualname)
        key = (module_name, qualname)
        if key == _SDK_TV:
            # The gate (installed here) stands where the SDK stub was; the
            # stub is what it replaced.
            obj = ai_sensor_gate._replaced.get(
                (pp.FireScript, "TargetVisible"), obj)
        if key in _GONE:
            assert obj is None, ("5b deleted this def", key)
            continue
        assert obj is not None, key
        if key in _NOW_C:
            assert getattr(obj, "__code__", None) is None, (
                "5b replaced this Python def with C", key)
            continue
        if key in _NOW_C_STAGE910:
            assert getattr(obj, "__code__", None) is None, (
                "Stage 9+10 Task D4 replaced this Python def with C", key)
            assert getattr(_h, obj.__name__, None) is obj, (
                "a host function", key, obj)
            continue
        if key in _NOW_C_T8:
            assert getattr(obj, "__code__", None) is None, (
                "C runtime phase 2 Task 8 replaced this Python def with C",
                key)
            assert getattr(_h, obj.__name__, None) is obj, (
                "a host function", key, obj)
            continue
        if key in _NOW_C_T20K:
            assert getattr(obj, "__code__", None) is None, (
                "C runtime phase 2 Task 20 slice 20k-c replaced this Python "
                "def with C", key)
            assert type(obj).__name__ == "builtin_function_or_method", key
            continue
        if key in _NOW_C_T11F:
            assert getattr(obj, "__code__", None) is None, (
                "C runtime phase 2 Task 11 fix round 1 replaced this Python "
                "def with C", key)
            assert getattr(_h, obj.__name__, None) is obj, (
                "a host function", key, obj)
            continue
        if key in _NOW_C_T20F2:
            assert getattr(obj, "__code__", None) is None, (
                "C runtime phase 2 Task 20 slice 20-F2 replaced this Python "
                "def with C", key)
            assert getattr(_h, obj.__name__, None) is obj, (
                "a host function", key, obj)
            continue
        if key in _NOW_C_T11:
            assert getattr(obj, "__code__", None) is None, (
                "C runtime phase 2 Task 11 replaced this Python def with C",
                key)
            assert type(obj).__name__ == "method_descriptor", (key, obj)
            continue
        if "<locals>" in qualname:
            assert qualname.split(".<locals>.")[0] == obj.__qualname__
            continue
        assert obj.__code__.co_qualname == qualname, (
            qualname, obj.__code__.co_qualname)
        assert obj.__module__ == module_name, (module_name, obj.__module__)


class _FirePathProbe:
    """sys.setprofile: the frames a native body of the fire path enters
    DIRECTLY (see the module docstring), by context; and the names judged
    wherever they are entered."""

    def __init__(self):
        import AI.Preprocessors
        self._fire_script = AI.Preprocessors.FireScript
        self._native_context = _h.native_context
        self._ctx_of = {}                 # live frame -> its context at entry
        self.direct = collections.Counter()      # (context, key) -> calls
        self.anywhere = collections.Counter()    # key -> calls

    def __call__(self, frame, event, arg):
        if event == "return":
            self._ctx_of.pop(frame, None)
            return
        if event != "call":
            return
        ctx = self._native_context()
        self._ctx_of[frame] = ctx
        key = (frame.f_globals.get("__name__"), frame.f_code.co_qualname)
        if key in _ANYWHERE or (
                key == _CLOSURE and isinstance(frame.f_locals.get("self"),
                                               self._fire_script)):
            self.anywhere[key] += 1
        if ctx is not None and self._ctx_of.get(frame.f_back) != ctx:
            self.direct[(ctx, key)] += 1


@pytest.mark.parametrize("n_ships", [4, 8])
def test_a_stock_fight_enters_none_of_5bs_python(n_ships):
    probe = _FirePathProbe()
    counts, stats, natives = _traced(n_ships, probe)
    entered = {key for _ctx, key in probe.direct} | set(probe.anywhere)

    assert not (entered & ASSERTED), sorted(entered & ASSERTED)
    # B13: every fallback counter of the fire path reads 0 (the table holds
    # each one, zeros included, so a renamed or dropped counter fails here).
    assert set(counts["fire_fallbacks"]) >= B13_COUNTERS, \
        sorted(B13_COUNTERS - set(counts["fire_fallbacks"]))
    assert not any(counts["fire_fallbacks"].values()), \
        counts["fire_fallbacks"]
    ours = {key for ctx, key in probe.direct if ctx == "engine"}
    assert ours <= set(ALLOWED), sorted(ours - set(ALLOWED))
    # Not vacuous. Every FireScript Update ran the C body, none the SDK's;
    # every native can_detect answered from rows (no Python fallback).
    assert stats["fire"]["native"] > 0, stats["fire"]
    assert stats["fire"]["python"] == 0, stats["fire"]
    assert counts["native_calls"] > 0 and counts["fallbacks"] == 0, (
        counts["native_calls"], counts["fallbacks"])
    # Each weapon kind's native start-firing ran a K1 session that fired
    # (a kind whose prescan always fell back would also fail B13 above):
    # the held phaser beam, the pulse cannons, the torpedo tubes, the
    # tractor.
    logged = counts["k1_logged"]
    assert counts["k1_records"] > 0
    for kind in ("beam_edge", "pulse_launch", "tube_launch",
                 "tractor_start"):
        assert logged[kind] > 0, (kind, logged)
    # The TargetVisible gate and subsystems_hidden were answered natively.
    assert natives["target_visible_native"] > 0, natives
    assert natives["hidden_native"] > 0, natives


def _sdk_between(frame, kinds):
    """True when an SDK frame lies between `frame` and the nearest frame of
    the test (or the bottom of the stack)."""
    f = frame.f_back
    while f is not None:
        code = f.f_code
        k = kinds.get(code)
        if k is None:
            k = kinds[code] = _kind(code.co_filename)
        if k == "sdk":
            return True
        if k == "tests":
            return False
        f = f.f_back
    return False


def _census_run(n_ships):
    """{(module, qualname, context): calls} for every engine frame entered
    with no SDK frame above it, over the traced ticks."""
    native_context = _h.native_context
    counts = collections.Counter()
    kinds = {}

    def profile(frame, event, arg):
        if event != "call":
            return
        code = frame.f_code
        k = kinds.get(code)
        if k is None:
            k = kinds[code] = _kind(code.co_filename)
        if k != "engine" or _sdk_between(frame, kinds):
            return
        counts[(frame.f_globals.get("__name__"), code.co_qualname,
                native_context())] += 1

    _traced(n_ships, profile)
    return counts


def test_census_of_engine_frames_by_native_context(capsys):
    """Task 9's review input: every engine frame the scene enters with no SDK
    frame above it, at N and 2N ships, labelled by the B11 context at entry
    ("stand-in", "engine", "delivery", or None outside every native body),
    sorted by growth (calls at 2N minus calls at N). Asserts only that it is
    not vacuous: frames were seen under the native fire bodies' contexts.
    Since Stage 9+10 Task D4 the K1 session's end delivers its held effects
    from the C drain under the innermost "delivery" context (spec, D4
    as-built), so that is where the session-end Python is seen; before, it
    was "engine" (the Python flush)."""
    n = 4
    small = _census_run(n)
    large = _census_run(2 * n)
    keys = set(small) | set(large)
    rows = sorted(keys, key=lambda k: (-(large[k] - small[k]), k[0], k[1],
                                       str(k[2])))
    lines = ["stage5b census: engine frames with no SDK frame above, "
             "N=%d vs 2N=%d (%d traced ticks)" % (n, 2 * n, TRACED_TICKS),
             "%7s %7s %7s  %-9s %s" % ("growth", "N", "2N", "context",
                                        "module:qualname")]
    for key in rows:
        lines.append("%7d %7d %7d  %-9s %s:%s" % (
            large[key] - small[key], small[key], large[key], str(key[2]),
            key[0], key[1]))
    with capsys.disabled():
        print("\n" + "\n".join(lines))
    assert rows, "the census saw no engine frame at all"
    assert {k[2] for k in keys} >= {"delivery", "stand-in"}, (
        "the census saw no frame under a native fire body")
