"""The Stage 4 exit check (native App layer programme item 4; spec
2026-11-16-native-app-stage4d-main §2.7, §6): no per-tick or per-frame
Python pass over ships remains on the sim path outside the allowed DRIVERS
below. One of those drivers still carries per-ship Python in steady state,
and the exit holds with it as a NAMED exception (final review I1, ruled
2026-11-16; each reason in DRIVERS says which): (c) SDK-visible event
deliveries. The other two are closed: (b) the AI tree's engine glue per AI
ship left with Stage 5 (5a: the walk's glue native; 5b: the fire path
native), and the AI walk's entry stays pinned flat in NATIVE_ENTRIES; (a)
the SDK timer walk left with Stage 8a (the walk is C:
native/src/host/timer_bindings.h) and the TimeSlice walk with Stage 8b
(native/src/host/time_slice_bindings.h), and their due timers' and
processes' deliveries, under the "delivery" native context, are (c)'s
family (the ("<native>", "delivery") driver). TGTimerManager.tick and
TimeSliceProcessManager.tick have no Python body any more, so they are not
in NATIVE_ENTRIES either: that table pins Python bodies the probe traces
(Stage 8 spec §3.1). The C proximity pass (8c) and the C tick queues (8d)
push NO native context, by ruling: the Python passes they replaced were
never DRIVERS, so the engine frames their callbacks enter stay judged
"plain", as before; "delivery" is reserved for the timer and TimeSlice
walks (Stage 8 spec §3.3, §3.4) and, since Stage 9+10 Task D4, the C
effect drain's: effect_queue._drain, (c)'s driver until then, left DRIVERS
(its deliveries run under "delivery", spec 2026-11-19-native-app-stage9-10
§7.2 D4 and §15 item 2) and effect_queue.flush left REMAINING (it is C).

METHOD. A Python pass over ships is Python work whose size grows with the
number of ships. So the same scene runs twice, through the host's own frame
entry (host_loop._run_frame_sim, headless, tests/helpers/host_frame_fight; no
binary): combat_stress with FLEET ships and with 2 x FLEET (the same type mix,
doubled), an armed MetaNebula over the whole ring (so the nebula stage, the
radiation stage and both of their deliveries run), cloaking ships (Warbird,
Bird of Prey: the defensive cloak), a real fight, and a DEATH WINDOW (Stage
9+10 Task D6, spec 2026-11-19-native-app-stage9-10 §11): the same two ships
(DEATH_SHIPS, one per side, the same types in both runs) are destroyed on
the window's first tick, through the `]` dev key's death path
(DestroySystem of the hull), with a short fixed death (DEATH_THROES_S and
DEATH_PLAN stand in for BC's 5-15 s roll and its random blast spacing, and
the cascade's S1 helper answers 0, so both runs fire the same blasts: test
scaffolding, our design),
so the throes, every blast, the final barrage, the end of the throes
(SetDead, the AI teardown, the lock scan, ET_OBJECT_DESTROYED) and the hulk
all run inside the traced window. A death's own Python is per EVENT and the
same in both runs (two deaths each); a pass over the fleet inside a death
(a scan, a broadcast into per-ship handlers, a released tree whose lists
are sized by the fleet) grows with it and is seen. After a warm-up, a
sys.settrace probe counts the Python LINES each engine code object runs over
the same frames in both runs. A code object that runs at least one more line
per added ship, and either loops itself or is called at least once more per
added ship, is doing per-ship Python work (a body with no loop that merely
took another branch more often is not: `_has_loop`).

Each such line is attributed to the nearest DRIVER on its Python stack (the
first match walking f_back):
- an SDK frame (BC's scripts: the SDK drives it, not the engine's sim loop);
- one of the DRIVERS below, each allowed with its reason (the named
  exception (c) and its delivery family, per SDK process);
- with neither on the stack, a frame entered while a native body that
  stands in for an SDK body is running (``_dauntless_host.native_context()``
  reads "stand-in": the C FireScript Update, the target rating, the avoid
  scan; 5b spec B11) is that SDK body's own call (an App cast, a getter
  with a Python body, SetPowerLevel, ...): SDK-forced, attributed "sdk".
  Our bodies under them (start-firing, TargetVisible, the K1 session, the
  target-subsystem sync) push "engine", so our Python they call still
  counts;
- otherwise "plain": engine Python on the sim path with no allowed driver.

Every plain grower must be listed in REMAINING, a pass ruled to stay (the
three this check found at the Stage 4 exit were made native by Task 8; what
it holds since Stage 5 is the AI walk's per-event engine Python, each with
its reason). A new per-ship Python pass fails here, naming itself; an
every-tick REMAINING entry that no longer grows fails too, so the list
cannot go stale.

Also pinned: the four passes Stage 4d made native (defensive cloak, warp
state, nebula tracker, radiation driver) and the AI walk's entry run every
tick with Python bodies whose size does NOT grow with the fleet, and the
Python ship-walk primitives (ship_iter, SetClass.GetObjectList, ...) are
never entered on the sim path outside an allowed driver.

Blind spots (our design): a pass run only in C (``list(d.values())``) is not
Python and not counted; the render stand-ins of host_frame_fight
(_reconcile_scene, _sync_instance_transforms: GL) and the frame's render
half are outside the sim path and not run (the render half and the audio
pump hold no Python per-ship pass since Stage 11+12: no REMAINING or DRIVERS
entry names them, and the steady-frame pin is tests/unit/
test_render_half_quiet.py, tests/unit/test_audio_pump_quiet.py); a pass that never fires in the
window (a warp) is not seen -- the per-stage differentials cover those
bodies. Deaths are in the window since Stage 9+10 Task D6 (above); a
damaging blast's point (S2, GetRandomPointOnModel) still differs between
the runs, held flat only by the growth floor.
"""
import collections
import dis
import gc
import importlib
import os
import sys
import types

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.core.loop import GameLoop
from tests import conftest
from tests.helpers import bc_assets, headless_mission
from tests.helpers import host_frame_fight as hff

pytestmark = pytest.mark.skipif(_h is None, reason="native module not built")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
_TESTS = os.path.join(_ROOT, "tests") + os.sep

# combat_stress's AI ships per run: the small fleet is one of each of its
# eight types, the large one two of each (the same mix, doubled).
FLEET = 8
ADDED = FLEET

# Untraced frames first (mission start, first sightings), then the traced
# window: hff.FRAME_TICKS cycled (3, 1, 6, 0, 2 ticks; a frame with no tick
# included), 72 ticks -- over a second of game time, so the 1 Hz cadences
# (the sensor sweep) run in it.
WARM_UP_FRAMES = 30
TRACED_FRAMES = 30

# A grower runs at least this many more lines in the large run: one line per
# added ship, once in the window.
GROWTH_FLOOR = ADDED

# THE DEATH WINDOW (Stage 9+10 Task D6; spec 2026-11-19-native-app-stage9-10
# §11): these ships die in both runs, on the traced window's first tick
# (combat_stress names Friend-N / Enemy-N in the same type order whatever
# the fleet: an Akira and a Galor, neither cloaks). Their death is short and
# fixed: DEATH_THROES_S stands in for death_cascade.roll_duration's 5-15 s
# (an S1 draw) and DEATH_PLAN for death_cascade.plan's random spacing (S1
# draws), so the window (72 ticks, 1.2 s) holds the whole death -- the
# throes, five blasts, the final barrage (due at once: the throes are
# shorter than its lead), the end of the throes and the hulk -- and both
# runs fire the same blasts. The cascade's own S1 helper (death_cascade.
# _rand: each blast's damage roll and its size tier, whose pick loop runs
# a roll-dependent number of lines) answers 0, so the blasts are the same
# in both runs too (every one damages, at the smallest tier).
DEATH_SHIPS = ("Friend-2", "Enemy-3")
DEATH_THROES_S = 0.75
DEATH_PLAN = (0.0, 0.15, 0.3, 0.45, 0.6)

# The allowed drivers: (module file relative to the project, co_qualname) ->
# (own body may grow, reason). "own body may grow" is False for an entry that
# hands the walk to C++: its own lines must stay flat.
#
# The player's 1 Hz sensor sweep was a driver here while it was Python
# (("engine/appc/sensor_contacts.py", "_sweep")). It is C since C runtime
# phase 2 T19b part B slice S4 (native/src/host/sensor_contacts_native.h),
# so there is no Python frame to be a driver, and it pushes no native
# context (Ruling CPA-59): the engine Python it still enters is judged
# "plain", each body ruled into REMAINING below with its reason (_SWEEP),
# and a new per-ship Python pass under the sweep fails naming itself. That
# the sweep RAN in the window is witnessed by its C counter
# (_dauntless_host.sensor_contacts_sweeps_run; test_the_scene_reaches_
# every_stage), and that it is the C entry by SWEEP_ENTRY.
DRIVERS = {}

# The sweep: the name engine Python binds, and the C entry it must be.
SWEEP_ENTRY = ("engine.appc.sensor_contacts", "_sweep", "sensor_contacts_sweep")

# Per-ship Python passes still on the sim path, each ruled with a reason. Key:
# (module file, co_qualname) -> (runs every tick in the scene, what it is).
# Stage 4d Task 8 made native the three the Stage 4 exit found (Task 7
# report): the tick's ship list (_all_ships_for_tick's comprehension), K1's
# pump handles (k1_pump's slot(ship) loop) and the part-slot sweep's scan of
# the list while THE PENDING SET held a ship in no list
# (resolve_stale_part_slots), which left it empty.
#
# Stage 5 (5b Task 9): with exception (b) gone, the engine Python the native
# AI walk still enters by name has no driver above it. Each entry below is
# per EVENT (a node's activation edge, a node's first visit, a K1 session's
# end), not a walk over ships; tests/unit/test_stage5a_glue_pin.py pins
# the walk's direct engine callees per ship on a stock attack tree (a
# settled walk enters none). They grow with the fleet because each AI ship
# has its own edges and sessions. Ruled from the non-launch 5b fire scene (N vs 2N
# ships); the launched run (Task 10) confirms or removes them. None is held
# by the staleness check yet: effect_queue.flush runs at the fire cadence in a
# fight, but only when a session ends with held effects, so whether the exit
# scene's window always shows it is for the launched run to establish (then it
# may be flipped to every-tick).
#
# The launched run (Stage 5 launch batch, 2026-11-17) showed five plain
# growers: ConditionalAI._on_deactivated and effect_queue.flush (listed), and
# the activation side of the same edges, ConditionalAI._on_activated,
# ConditionScript.SetActive and TGCondition.SetActive (10 condition
# activations in the 8-ship window, 20 in the 16-ship one: per edge, not
# every tick), ruled in with an _EDGE reason (5c spec §4: the activation
# edges stay Python after 5c; removed in Stage 9+10 Task B7, below). It did
# not show ArtificialIntelligence._on_activated / _on_deactivated, the
# SetInactive pair or _memoisable_evalfunc (and its genexpr): per-event
# entries the non-launch fire scene saw, kept then (they are not held by
# the staleness check). effect_queue.flush stays not-every-tick:
# it grew by 16 lines (7456 -> 7472) against a floor of 8, a margin too thin
# to hold it every window.
# Stage 9+10 Task B1 made those edges native for the stock classes (spec
# 2026-11-19-native-app-stage9-10 §5.2 B-E1/E3): a stock node's or
# condition's edge enters none of the eight bodies REMAINING listed for it
# (ArtificialIntelligence's and ConditionalAI's `_on_activated` /
# `_on_deactivated`, ConditionScript's and TGCondition's SetActive /
# SetInactive): the core runs ConditionalAI's condition loop and each
# condition's SetActive / SetInactive body itself, calling Python only for
# a hook the rows say exists (an SDK condition instance's Activate /
# Deactivate: SDK-forced, attributed to the SDK). Task B7 removed the eight
# `_EDGE` entries from REMAINING (and `_EDGE` with them): a stock tree's
# edge that grew one of them again is a regression this test must name. A
# class with hooks of its own, and an SDK or engine caller of the
# condition forwarders, are not in this scene.
# Stage 9+10 Task B3 made the EvalFunc memo verdict C (§5.2 B-memo):
# `_memoisable_evalfunc` is a forwarder the walk never enters and its
# genexpr is gone, so both entries left REMAINING.
# An AI torpedo system that runs dry: its fire attempt posts ET_CANT_FIRE.
# A DRIVER, not REMAINING entries: _origin attributes every frame entered under
# the post (its TGEvent build, the destination ship's ProcessEvent, the id
# registry's weak hold) to it, so those general bodies stay judged everywhere
# else (5b final-fix re-review ruling (a)).
_CANT_FIRE = ("5b spec B10: _post_cant_fire stays Python, in position -- on "
              "a finite empty ammo type the native start-firing calls the "
              "engine's TorpedoSystem._post_cant_fire captured at install "
              "(TGEvent is Python: event production, exception (c)'s "
              "family). Per event (an empty tube's fire attempt), not a "
              "walk over ships; not seen in the non-launch scene (no empty "
              "tube), ruled here so the launched run needs no new round")
DRIVERS[("engine/appc/weapon_subsystems.py",
         "TorpedoSystem._post_cant_fire")] = (True, _CANT_FIRE)

# Stage 8 (8.0.1): the native delivery loops (a due timer or process into its
# handlers) push the "delivery" native context; a frame entered under it with
# no SDK or driver frame above is attributed here. Stage 8b: the TimeSlice
# walk is C (native/src/host/time_slice_bindings.h), so its former driver,
# TimeSliceProcessManager.tick, left DRIVERS; each due process's Update runs
# under "delivery" and is attributed here.
_DELIVERY = ("NAMED EXCEPTION (c), SDK-visible event deliveries, all "
             "under the 'delivery' native context: a due timer or process "
             "delivered into its handlers (Stage 8), and each queued effect "
             "or event the C effect drain delivers (Stage 9+10 D4: "
             "effect_queue._drain was this exception's driver; the drain is "
             "native/src/host/effect_drain.h now). One delivery per due "
             "timer, process or queued effect, never a walk over ships -- "
             "but per EVENT into SDK Python handlers, and some streams are "
             "per ship: in an armed nebula every contained ship gets "
             "ET_ENVIRONMENT_DAMAGE at 16 Hz (SDK-forced: BC raises it per "
             "contained ship), whose delivery includes the radiation "
             "listener's Python profile sample "
             "(RadiationDriver.on_local_event; our design); in a radiation "
             "zone RAD_ENV is the same 16 Hz per-ship stream (our design; "
             "not exercised by this scene). Not removable while the "
             "handlers are Python")
DRIVERS[("<native>", "delivery")] = (True, _DELIVERY)

# Stage 9+10 Task D4: effect_queue.flush (a K1 session's end delivering its
# held effects, ruled here at the Stage 5 exit) is the C drain's
# (effect_drain.h): no Python body, so it left REMAINING; its deliveries are
# the ("<native>", "delivery") driver's.
#
# Stage 9+10 Task D6 (the death window's first launched run): the AI tree a
# dying ship releases at the end of its throes is ONE Python call per tree,
# ai_teardown.release_tree (spec 2026-11-19-native-app-stage9-10 §14 Q2,
# controller ruling): its silence walk over the tree's conditions and
# handlers grows with the fleet (a tree's target lists and condition
# handlers are sized by it). Each entry below was verified a DESCENDANT of
# release_tree by the probe's call stacks (every call, in the 16-ship run;
# GetPyWrapper's but 2, from the tick boundary, the same in both runs).
# release_tree is reached from the dying ships' teardown AND from ClearAI
# (tick_all_ai: a tree ending, as trees whose target died do), both per
# event, not every tick.
# Ruling OVR-1 slices 4e-i / 4e-ii made silence and release_tree C
# (ai_teardown_native.h): what stays is the two Python methods of Python
# engine classes the C silence still calls, per released wrapper / process.
_RELEASE_TREE = ("the C tree release (ai_teardown_native.h) calls these "
                 "Python methods of Python engine classes per released "
                 "wrapper / process, per tree, not every tick")
_PROX_BUILD = ("Stage 11+12 B3: the proximity table build is C (proximity_"
               "pass.cc), rebuilt on an epoch move; it reads each check's "
               "_anchor, a Python property (engine Python, per check)")
# Ruling CPA-59: what the C sensor sweep (1 Hz, the player's own set; see
# DRIVERS) still enters in Python, per contact or per band crossing, never
# per tick. The set walk (SetClass.GetObjectList) and the current player
# (Game_GetCurrentGame / Game.GetPlayer) are C and are NOT here: the walk
# primitive is held by test_no_python_walk_primitive_on_the_sim_path.
_SWEEP_EVENT = ("the C sensor sweep's band posts (far / near entered / left: "
                "one per contact per band crossing, at 1 Hz): TGEvent and "
                "TGBoolEvent are Python App classes, so the event the SDK's "
                "handlers receive is built by calling them (event "
                "production, exception (c)'s family; Ruling CPA-59)")
_SWEEP_DIAL = ("the C sensor sweep reads sensor_dials.get, a Python dial "
               "store, by name at each use (continuity_window_s per known "
               "or shown contact), at the sweep's 1 Hz, not per tick "
               "(Ruling CPA-59)")
REMAINING: dict = {
    ("engine/appc/events.py", "TGBoolEvent_Create"): (False, _SWEEP_EVENT),
    ("engine/appc/events.py", "TGBoolEvent.__init__"): (False, _SWEEP_EVENT),
    ("engine/appc/events.py", "TGBoolEvent.SetBool"): (False, _SWEEP_EVENT),
    ("engine/appc/events.py", "TGEvent.__init__"): (False, _SWEEP_EVENT),
    ("engine/appc/events.py", "TGEvent.SetEventType"): (False, _SWEEP_EVENT),
    ("engine/appc/events.py", "TGEvent.SetSource"): (False, _SWEEP_EVENT),
    ("engine/appc/events.py", "TGEvent.SetDestination"): (False, _SWEEP_EVENT),
    ("engine/appc/sensor_dials.py", "get"): (False, _SWEEP_DIAL),
    # (silence and its owned / teardown closures are C since Ruling OVR-1
    # slice 4e-i, release_tree since 4e-ii, ai_teardown_native.h: the two
    # Python methods the C silence still calls stay.)
    ("engine/appc/events.py", "TGPythonInstanceWrapper.GetPyWrapper"): (
        False, _RELEASE_TREE),
    ("engine/appc/time_slice.py", "PythonMethodProcess._resolve_instance"): (
        False, _RELEASE_TREE),
    # The proximity table's BUILD, run when the proximity epoch moves: it
    # walks every ProximityCheck and every object it checks. Stage 8 made
    # the per-tick pass native and deferred the build (8c P2); Stage 11+12
    # Task B3 made it C (native/src/host/proximity_pass.cc), so its Python
    # growers (proximity_table._build, _Table.add, _want, location_is_stored,
    # now C's too) left this list. What stays: the C build reads
    # `check._anchor` through the attribute (ProximityCheck's property, so
    # the read runs where it ran), one Python getter call per check. The
    # epoch moves in this window at each dying ship's tree release
    # (ProximityCheck.RemoveAndDelete's touch; R6,
    # tests/unit/test_proximity_build_vectors.py), not at its set removal.
    ("engine/appc/ai.py", "ProximityCheck._anchor"): (False, _PROX_BUILD),
    # A freed event-handler owner's weakref finaliser (records its event
    # types for the next AddEvent's prune; events.py _owner_freed_callback).
    # It runs wherever a collection lands, once per freed owner: the death
    # window frees more owners in the larger run (0 -> 14 lines at the
    # stage end). Per freed object, not a pass over ships (controller
    # ruling 2026-11-19).
    ("engine/appc/events.py", "_owner_freed_callback.<locals>.freed"): (
        False, "a freed handler owner's weakref finaliser: per freed "
               "object, where a collection lands; records only"),
}

# The four passes Stage 4d made native, and the AI walk's entry: each must run
# in the window with a Python body that does not grow with the fleet.
NATIVE_ENTRIES = (
    ("engine/appc/defensive_cloak.py", "tick_defensive_cloak"),
    ("engine/appc/warp_state.py", "tick_warp_states"),
    ("engine/appc/nebula_runtime.py", "NebulaTracker.update"),
    ("engine/appc/radiation.py", "RadiationDriver.update"),
    ("engine/appc/ai_driver.py", "tick_all_ai"),
)

# The Python ship-walk primitives: never entered on the sim path outside an
# allowed driver or SDK code (SDK scripts walk sets themselves: SDK-forced).
WALK_PRIMITIVES = (
    ("engine/appc/ship_iter.py", "iter_set_objects"),
    ("engine/appc/ship_iter.py", "iter_ships"),
    ("engine/appc/ship_iter.py", "iter_active_ships"),
    ("engine/appc/sets.py", "SetClass.GetObjectList"),
    ("engine/appc/sets.py", "SetClass.GetNebula"),
    ("engine/appc/sets.py", "SetClass.GetNextObject"),
    ("engine/host_loop.py", "_iter_ships_in_set"),
)


def _kind(filename):
    if filename.startswith(_TESTS):
        return "tests"
    if filename.startswith(_ROOT + os.sep):
        return "engine"
    if "/lib/python3" in filename or filename.startswith("<"):
        return "python"
    return "sdk"


def _key(code):
    return (os.path.relpath(code.co_filename, _ROOT), code.co_qualname)


class _Probe:
    """sys.settrace: Python lines and calls per (origin, code object)."""

    def __init__(self):
        self.lines = collections.Counter()
        self.calls = collections.Counter()
        self.codes = {}
        self._kinds = {}
        self._drivers = {}
        # The C final barrage's _tune callouts (Ruling OVR-1 slice 4d: no
        # Python _fire_final frame left): a _tune not entered from the
        # blast's _debris_explosion.
        self.final_tunes = 0

    def _kind_of(self, code):
        k = self._kinds.get(code)
        if k is None:
            k = self._kinds[code] = _kind(code.co_filename)
        return k

    def _driver_of(self, code):
        d = self._drivers.get(code, 0)
        if d == 0:
            key = _key(code) if self._kind_of(code) == "engine" else None
            d = self._drivers[code] = key if key in DRIVERS else None
        return d

    def _origin(self, frame):
        f = frame.f_back
        while f is not None:
            code = f.f_code
            if self._kind_of(code) == "sdk":
                return "sdk"
            d = self._driver_of(code)
            if d is not None:
                return d
            f = f.f_back
        # No SDK frame and no driver above: entered under a native SDK
        # stand-in, it is the SDK body's own call (B11).
        ctx = _h.native_context()
        if ctx == "stand-in":
            return "sdk"
        # Entered under a Stage 8 delivery loop (a due timer or process into
        # its handlers): the delivery driver's own call (8.0.1).
        if ctx == "delivery":
            return ("<native>", "delivery")
        return "plain"

    def trace(self, frame, event, _arg):
        code = frame.f_code
        if self._kind_of(code) != "engine":
            return None
        if code.co_name == "_tune" and (
                frame.f_back is None
                or frame.f_back.f_code.co_name != "_debris_explosion"):
            self.final_tunes += 1
        own = self._driver_of(code)
        origin = self._origin(frame)
        # A driver's own body is attributed to itself.
        key = (own if own is not None else origin, _key(code))
        self.calls[key] += 1
        self.codes[key[1]] = code
        lines = self.lines

        def local(_f, ev, _a):
            if ev == "line":
                lines[key] += 1
            return local
        return local


def _run(mp, ships):
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", str(ships))
    mp.delenv("DAUNTLESS_COMBAT_IDLE", raising=False)
    mp.delenv("DAUNTLESS_COMBAT_WING_SIZE", raising=False)
    headless_mission.clear_in_flight()
    headless_mission.load(hff.MISSION)
    loop = GameLoop(owns_boundary=False)
    player = App.Game_GetCurrentPlayer()
    scene = types.SimpleNamespace(player=player)
    # The death window: a short fixed death (DEATH_THROES_S, DEATH_PLAN) for
    # every ship that dies here, and the hook that kills DEATH_SHIPS on the
    # traced window's first tick (armed after the warm-up).
    from engine.appc import ship_death
    # The window, the plan and BC's stream in the death bodies, scripted
    # through their C seams (C runtime phase 2 Task 12 slice 3 made them C;
    # cleared between tests by tests/helpers/in_flight.py).
    import _dauntless_host as _hd

    def death_spy(kind, *args):
        if kind == "duration":
            return DEATH_THROES_S
        if kind == "plan":
            return list(DEATH_PLAN)
        return NotImplemented
    _hd._test_death_spy(death_spy)
    _hd._test_death_stream(lambda n: 0)
    doomed = [player.GetContainingSet().GetObject(n) for n in DEATH_SHIPS]
    assert all(s is not None for s in doomed), DEATH_SHIPS
    kill = {"armed": False}

    def tick_hook():
        if kill["armed"]:
            kill["armed"] = False
            for ship in doomed:
                ship.DestroySystem(ship.GetHull())   # the `]` dev key's path
    ctx = hff.headless_context(mp, scene, loop, tick_hook=tick_hook)
    # An armed nebula over the whole ring: the nebula stage's ENTER/ENV
    # events and the radiation stage's ride on them run every tick.
    nebula = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 0.5, "i.tga",
                                   "e.tga")
    nebula.AddNebulaSphere(0.0, 0.0, 0.0, 5000.0)
    nebula.SetupDamage(0.0, 1600.0)
    player.GetContainingSet().AddObjectToSet(nebula, "Exit Check Nebula")
    # What the load released (a previous run's world, once its last holder
    # -- placement's waypoint by name, say -- was replaced) is collected now,
    # its rows freed in the warm-up, not by the cyclic collector inside the
    # window.
    gc.collect()
    hff.drive(ctx, (1,), WARM_UP_FRAMES)
    probe = _Probe()
    from engine import host_loop
    probe.ships = len(host_loop._all_ships_for_tick())
    assert not ship_death.entries(), "a death before the window"
    kill["armed"] = True
    sweeps_before = _h.sensor_contacts_sweeps_run()
    sys.settrace(probe.trace)
    try:
        hff.drive(ctx, hff.FRAME_TICKS, TRACED_FRAMES)
    finally:
        sys.settrace(None)
    # The C sensor sweeps begun inside the traced window (its C counter).
    probe.sweeps = _h.sensor_contacts_sweeps_run() - sweeps_before
    # The death window's outcome (read untraced): every death sequence in
    # the table, by ship name and phase, and the doomed ships' IsDead.
    probe.deaths = sorted((e["ship"].GetName(), e["phase"])
                          for e in ship_death.entries())
    probe.doomed_dead = [bool(s.IsDead()) for s in doomed]
    # Hold no ship past the run: the large run must measure its own fleet
    # (the `runs` fixture's docstring).
    doomed.clear()
    return probe


@pytest.fixture(scope="module")
def runs():
    """Both runs, once for the module (about 4 s). A module fixture sets up
    before the first test's per-test reset and outlives it, so it resets the
    engine's leakable globals itself, before, between and after the runs (as
    test_ai_freed_after_scene does). Between, the first run's sets are also
    deleted, as a mission swap deletes them (SetManager.DeleteAllSets, which
    releases every object's id): the second load's fresh world only drops
    them, so the 8-ship run's ships lived on in the id registry through the
    16-ship run -- leafed, their part slots pending, in no list -- and the
    large run measured the small run's leftovers, not its own fleet (Stage
    4d Task 8). A fresh world dropping them left them to the cyclic
    collector, which freed them inside the large run's window. After the
    runs, the last run's sets are deleted too (the tests read only the
    probes), so no set outlives the module (hygiene 5B D7)."""
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    conftest._reset_leakable_engine_globals()
    mp = pytest.MonkeyPatch()
    try:
        small = _run(mp, FLEET)
        mp.undo()
        # The first run released as a mission swap releases it (its rows
        # freed in the large run's warm-up: _run's collect).
        App.g_kSetManager.DeleteAllSets()
        conftest._reset_leakable_engine_globals()
        large = _run(mp, 2 * FLEET)
    finally:
        mp.undo()
        # The last run's sets go too (the tests read only the probes): a
        # "bridge" set left alive made a later file's SetPlayer configure
        # the bridge officers on its bare ship (hygiene 5B D7).
        App.g_kSetManager.DeleteAllSets()
        conftest._reset_leakable_engine_globals()
    return small, large


_LOOP_OPS = frozenset(("FOR_ITER", "JUMP_BACKWARD",
                       "JUMP_BACKWARD_NO_INTERRUPT"))


def _has_loop(code):
    """The code object loops itself (a for / while, or it IS a
    comprehension): only such a body, or one called once per ship, can be a
    pass over ships. A body with neither that runs more lines in the large
    run took another branch (more scratch to drop, a different hit), which
    is no pass."""
    return any(i.opname in _LOOP_OPS for i in dis.get_instructions(code))


def _growth(small, large):
    """{(origin, code key): (lines small, lines large)} for every grower: at
    least GROWTH_FLOOR more lines in the large run, and either a loop of its
    own or called at least once more per added ship."""
    out = {}
    for key in set(small.lines) | set(large.lines):
        lo, hi = small.lines.get(key, 0), large.lines.get(key, 0)
        if hi - lo < GROWTH_FLOOR:
            continue
        code = large.codes.get(key[1]) or small.codes.get(key[1])
        more_calls = large.calls.get(key, 0) - small.calls.get(key, 0)
        if _has_loop(code) or more_calls >= ADDED:
            out[key] = (lo, hi)
    return out


def _fmt(rows):
    return "\n".join("  %s %s:%s  lines %d -> %d" % (
        o if o in ("plain", "sdk") else "driver " + o[1], k[0], k[1], lo, hi)
        for (o, k), (lo, hi) in sorted(rows.items(), key=str))


def test_no_unlisted_python_pass_over_ships(runs):
    small, large = runs
    grown = _growth(small, large)
    plain = {k: v for k, v in grown.items() if k[0] == "plain"}
    if os.environ.get("STAGE4_EXIT_DUMP"):
        with open(os.environ["STAGE4_EXIT_DUMP"], "w") as out:
            out.write(_fmt(grown) + "\n")
    unlisted = {k: v for k, v in plain.items() if k[1] not in REMAINING}
    assert not unlisted, (
        "per-ship Python work on the sim path with no allowed driver "
        "(make it native, or rule it into REMAINING with a reason):\n"
        + _fmt(unlisted))


def test_every_remaining_pass_is_still_there(runs):
    """REMAINING cannot go stale: an every-tick entry that no longer grows
    has been fixed; delete it. Since Stage 9+10 Task D6 it holds only
    per-event entries (the C tree release's, not checked here); its shape is checked
    so a malformed entry cannot slip past the loop."""
    for key, value in REMAINING.items():
        assert (isinstance(key, tuple) and len(key) == 2
                and all(isinstance(k, str) for k in key)), key
        assert (isinstance(value, tuple) and len(value) == 2
                and isinstance(value[0], bool)
                and isinstance(value[1], str) and value[1]), (key, value)
    small, large = runs
    plain = {k[1] for k in _growth(small, large) if k[0] == "plain"}
    gone = [k for k, (every_tick, _why) in REMAINING.items()
            if every_tick and k not in plain]
    assert not gone, "no longer a per-ship pass, delete from REMAINING: %r" % (
        gone,)


def test_driver_bodies_that_hand_the_walk_to_cpp_stay_flat(runs):
    """Vacuous since Stage 5, when the AI walk's entry (tick_all_ai, the one
    driver that handed its walk to C++) left DRIVERS; its body is pinned
    flat with NATIVE_ENTRIES. Kept for the next such driver."""
    small, large = runs
    for key, (may_grow, _why) in DRIVERS.items():
        if may_grow:
            continue
        lo = small.lines.get((key, key), 0)
        hi = large.lines.get((key, key), 0)
        assert hi - lo < GROWTH_FLOOR, (key, lo, hi)


@pytest.mark.parametrize("entry", NATIVE_ENTRIES, ids=lambda e: e[1])
def test_the_native_passes_run_every_tick_with_flat_python(runs, entry):
    small, large = runs
    ticks = sum(hff.FRAME_TICKS) * TRACED_FRAMES // len(hff.FRAME_TICKS)
    for probe in runs:
        calls = sum(n for (o, k), n in probe.calls.items() if k == entry)
        assert calls >= ticks, (entry, calls, ticks)
    lo = sum(n for (o, k), n in small.lines.items() if k == entry)
    hi = sum(n for (o, k), n in large.lines.items() if k == entry)
    assert hi - lo < GROWTH_FLOOR, (entry, lo, hi)


def test_no_python_walk_primitive_on_the_sim_path(runs):
    hits = {}
    for probe in runs:
        for (origin, key), n in probe.calls.items():
            if key in WALK_PRIMITIVES and origin == "plain":
                hits[key] = hits.get(key, 0) + n
    assert not hits, hits


def test_the_scene_reaches_every_stage(runs):
    """Non-vacuity: the large run has twice the AI ships (and the player),
    the nebula's events are delivered -- by the C effect drain, under the
    "delivery" native context (Stage 9+10 Task D4) -- the 1 Hz sweep
    runs (it is the C entry, with no Python body to trace, and its C counter
    moved inside the window: once or twice in 1.2 s of game time; Ruling
    CPA-59), and the death window ran whole in both runs (Stage 9+10 Task D6):
    exactly DEATH_SHIPS died, each is dead and a hulk at the window's end,
    and the death's Python bodies (the blast's fireball and the C final
    barrage's _tune callouts, 2 or 4 a death) ran in it."""
    small, large = runs
    assert (small.ships, large.ships) == (FLEET + 1, 2 * FLEET + 1)
    # The sweep engine Python calls is the C entry itself.
    module, name, binding = SWEEP_ENTRY
    sweep = getattr(importlib.import_module(module), name)
    assert isinstance(sweep, types.BuiltinFunctionType), sweep
    assert sweep is getattr(_h, binding)
    for probe in runs:
        seen = {k for _o, k in probe.calls}
        assert probe.sweeps in (1, 2), probe.sweeps
        # No Python body of the sweep ran (a Python sweep is a pass over
        # ships: it would be a driver again, to be ruled).
        assert not [k for k in seen
                    if k[0] == "engine/appc/sensor_contacts.py"
                    and k[1] not in ("_helm_exited_set", "_scan_menu")], seen
        for key in (("engine/appc/nebula_runtime.py", "deliver_env"),
                    # The begin and the blast are C since C runtime phase
                    # 2 Task 12 slice 3 (death_native.h): the blast's
                    # presentation callout is the Python it reaches.
                    ("engine/appc/death_cascade.py", "_debris_explosion")):
            assert key in seen, key
        # The final barrage is C (Ruling OVR-1 slice 4d): each death's
        # tunes its explosions (2, or 4 at MEDIUM and above) by name.
        assert probe.final_tunes in (2 * len(DEATH_SHIPS),
                                     4 * len(DEATH_SHIPS)), probe.final_tunes
        assert probe.deaths == sorted((n, "hulk") for n in DEATH_SHIPS), (
            probe.deaths)
        assert probe.doomed_dead == [True] * len(DEATH_SHIPS)
        delivered = {k for o, k in probe.calls
                     if o == ("<native>", "delivery")}
        assert ("engine/appc/effect_queue.py", "_neb_env") in delivered
