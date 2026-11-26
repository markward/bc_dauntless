"""Ruling OVR-1 slice 2 (C runtime phase 2; Mark's option A, 2026-11-22):
native code calls the C function of an App method, never a patch, a
subclass override or an instance attribute of it; a Python caller still
sees the override (programme spec §3.2).

Covered here:
  * AUD-4: ShipClass.SetAI / ClearAI end the in-system warp through the C
    end (ships_native.cc -> travel_native.h end_in_system_warp), never the
    ``_dauntless_host.warp_end_in_system_warp`` binding looked up by name.
  * HandleRepairPriorityEvent (subsystems_native.cc): the chain goes on
    through TGEventHandlerObject's C CallNextHandler.
  * articulation.leaf_for (articulation_native.cc): the script name is
    ObjectClass's C GetScript.
  * ShipClass.SetAI / ClearAI (slice 2b) and the roster's root end
    (slice 3) announce the retired tree through fire_ai_done's C function,
    never a patched ``ai_driver.fire_ai_done``; its TEST-ONLY observer
    (``ai_set_fire_ai_done_observer``, Ruling OVR-5) sees every call; its
    body reads the AI node's C GetID (slice 3).
  * Native posts go to TGEventManager's C AddEvent (slice 2c), never an
    instance attribute or a class patch of it; a Python caller still sees
    either; the TEST-ONLY post observer (tests/helpers/event_posts.py) sees
    both.
  * ai_teardown.silence (slice 4e-i) is C: the manager's method handlers
    go through the C filter, never a patched RemoveBroadcastHandlersIf.
  * ai_teardown.release_tree and tear_down (slice 4e-ii) are C: the death
    walk, SetAI / ClearAI and the delete's forget_deleted call them
    directly, never a patched module attribute; their TEST-ONLY observer
    (``ai_set_release_tree_observer``) sees every call.
  * dev_mode.log_swallowed and dev_mode.is_enabled (slice 4f): no native
    source looks either up by name; native swallows go to the C log
    (dev_log.h), seen by its TEST-ONLY observer (tests/helpers/
    swallow_observer.py), never a patch; a Python caller still sees the
    patch. (Per site: test_native_rock_flag, test_stage910_edges,
    test_native_damage_queues, test_hit_present_native,
    test_native_breakup, test_subsystem_deliveries_native,
    test_cloak_dev_log.)
  * The death walk (slice 4g): _mark_dead's SetDead and the lock scan's
    SetTarget / SetTargetSubsystem are the C functions, never a class
    patch or an instance attribute; the App-call observer sees them. So
    are ensure_select's AddBroadcastPythonMethodHandler / SetEventFlag, the
    tree detach's GetAllAIsInTree, SetTarget(name)'s menu-row GetShip and
    the roster's root-end ClearAI (stage910_edges and the AI vectors pin
    the last).
(The alert drain's C SetAlertLevel is pinned by test_tick_queue_differential
and test_tick_queue_vectors; the warp-state step's parent hold by
test_stage4d_warp_state_step; FireScript.WeaponTooDangerous by
test_native_fire_script.)
"""
import re
import sys
import types
from pathlib import Path

import pytest

import App
import _dauntless_host as _h
from engine.appc import articulation
from engine.appc import override_routing
from engine.appc.ai import PlainAI_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import RepairSubsystem, SensorSubsystem
from tests.helpers import event_posts, swallow_observer
from tests.helpers import ship_members


@pytest.fixture(autouse=True)
def _clean_sets():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


# ── AUD-4: SetAI / ClearAI end the flight through the C end ──────────────

def _warping_ship(name):
    ship = ShipClass()
    ship.SetName(name)
    target = ShipClass()
    target.SetName(name + "T")
    target.SetTranslateXYZ(0.0, 1000.0, 0.0)
    assert ship.InSystemWarp(target, 100.0) == 1
    return ship, target


@pytest.fixture
def warp_posts(monkeypatch):
    """The ET_IN_SYSTEM_WARP posts (destination, bool), seen through the
    TEST-ONLY post observer (tests/helpers/event_posts.py), which sees the C
    end's post whether it goes by attribute or to the C AddEvent."""
    posts = []

    def add_event(evt, _orig):
        if evt.GetEventType() == App.ET_IN_SYSTEM_WARP:
            posts.append((evt.GetDestination(), int(evt.GetBool())))
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    return posts


@pytest.mark.parametrize("how", ["SetAI", "ClearAI"])
def test_set_or_clear_ai_ends_the_flight_through_the_c_end(
        how, monkeypatch, warp_posts):
    """The flight ends (ET_IN_SYSTEM_WARP False, the flight record gone)
    while the binding a Python caller would look up is replaced: SetAI /
    ClearAI never call it."""
    called = []
    monkeypatch.setattr(_h, "warp_end_in_system_warp",
                        lambda ship, reason="aborted": called.append(ship))
    ship, _target = _warping_ship("W")
    flight = _h.warp_flight_of(ship)
    assert flight is not None and flight.ended_reason is None
    if how == "SetAI":
        ship.SetAI(PlainAI_Create(ship, "New"))
    else:
        ship.ClearAI()
    assert called == []
    assert flight.ended_reason == "aborted"
    assert _h.warp_flight_of(ship) is None
    assert warp_posts == [(ship, 1), (ship, 0)]
    # A Python caller still reaches the replaced binding.
    _h.warp_end_in_system_warp(ship)
    assert called == [ship]


def test_set_ai_without_a_flight_posts_nothing(warp_posts, monkeypatch):
    called = []
    monkeypatch.setattr(_h, "warp_end_in_system_warp",
                        lambda ship, reason="aborted": called.append(ship))
    ship = ShipClass()
    ship.SetAI(PlainAI_Create(ship, "New"))
    ship.ClearAI()
    assert called == [] and warp_posts == []


# ── HandleRepairPriorityEvent's CallNextHandler ───────────────────────────

def _priority_event(bay):
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_REPAIR_INCREASE_PRIORITY)
    evt.SetDestination(bay)
    return evt


@pytest.mark.parametrize("where", ["class", "instance"])
def test_the_repair_priority_handler_calls_the_c_call_next_handler(
        where, monkeypatch):
    """The bay's own handler (the newest) passes the chain to the older
    one through the C CallNextHandler: a patch of the method on the class
    or the instance is not called by it, and a Python caller still
    reaches the patch."""
    seen = []
    mod = types.ModuleType("_ovr1_older_handler")
    mod.older = lambda obj, evt: seen.append((obj, evt))
    monkeypatch.setitem(sys.modules, "_ovr1_older_handler", mod)
    bay = RepairSubsystem("Repair")
    bay.AddOldestPythonFuncHandlerForInstance(
        App.ET_REPAIR_INCREASE_PRIORITY, "_ovr1_older_handler.older")
    patched = []

    def spy(self_or_evt=None, evt=None):
        patched.append(1)
    if where == "class":
        monkeypatch.setattr(App.TGEventHandlerObject, "CallNextHandler", spy)
    else:
        bay.CallNextHandler = types.MethodType(spy, bay)
    evt = _priority_event(bay)
    bay.ProcessEvent(evt)
    assert seen == [(bay, evt)]
    assert patched == []
    bay.CallNextHandler(evt)
    assert patched == [1]


class _SubEvent:
    def __init__(self, sub):
        self._sub = sub

    def GetObjPtr(self):
        return self._sub


def test_a_bay_lookalike_is_not_read_as_a_bay():
    """Checkpoint A sweep A7-X5 (memory safety, F3's class): the handler
    toggles only a REAL RepairSubsystem (a native object of that type): a
    Mock(spec=RepairSubsystem) claims the class through `__class__`
    (isinstance is True) but has no record, which the C toggle would read
    through a reinterpret_cast of its memory. The toggle's first step is
    its main-thread check, so run off the main thread: the toggle is never
    entered for the lookalike (no refusal), and the event passes on
    through its CallNextHandler."""
    from unittest import mock
    from engine.appc import subsystems
    fake = mock.Mock(spec=RepairSubsystem)
    assert isinstance(fake, RepairSubsystem)
    evt = _SubEvent(SensorSubsystem("Sensors"))
    assert _off_main(
        lambda: subsystems.HandleRepairPriorityEvent(fake, evt)) is None
    fake.CallNextHandler.assert_called_once_with(evt)


def test_a_real_bay_enters_the_toggle():
    """The control: a real bay does enter the toggle (off the main thread,
    its main-thread refusal)."""
    from engine.appc import subsystems
    bay = RepairSubsystem("Repair")
    evt = _SubEvent(SensorSubsystem("Sensors"))
    err = _off_main(lambda: subsystems.HandleRepairPriorityEvent(bay, evt))
    assert isinstance(err, RuntimeError)
    assert "HandleIncreasePriority" in str(err) and "main thread" in str(err)


def test_a_real_bay_still_toggles_from_the_priority_event():
    """The real bay keeps its toggle under the real-type gate (one team:
    the waiting entry promotes to the head), and the chain goes on."""
    from engine.appc import subsystems
    from engine.appc.properties import RepairSubsystemProperty
    from engine.appc.subsystems import ShipSubsystem
    bay = RepairSubsystem("Repair")
    prop = RepairSubsystemProperty("Repair")
    prop.SetNumRepairTeams(1)
    bay.SetProperty(prop)
    a, b = ShipSubsystem("a"), ShipSubsystem("b")
    for s in (a, b):
        s.SetMaxCondition(1000.0)
        s.SetCondition(100.0)
    assert bay.AddToRepairList(a) == 1 and bay.AddToRepairList(b) == 1
    assert bay._repair_queue() == (a, b)
    assert subsystems.HandleRepairPriorityEvent(bay, _SubEvent(b)) is None
    assert bay._repair_queue() == (b, a)
    bay._clear_repair_queue()


# ── articulation.leaf_for's GetScript ────────────────────────────────────

class _ScriptOverride(ShipClass):
    def GetScript(self):
        return "_ovr1_other_ship"


def _ship_script(monkeypatch, name, leaf):
    mod = types.ModuleType(name)
    mod.GetShipStats = lambda: {"HardpointFile": leaf}
    monkeypatch.setitem(sys.modules, name, mod)


def test_leaf_for_reads_the_c_get_script(monkeypatch):
    """The ship's leaf comes from the script SetScript stored (ObjectClass's
    C GetScript), not from a subclass's GetScript override; the SPV's
    Python caller (override_routing.hardpoint_leaf_for_ship) still sees
    the override."""
    _ship_script(monkeypatch, "_ovr1_own_ship", "OwnLeaf")
    _ship_script(monkeypatch, "_ovr1_other_ship", "OtherLeaf")
    ship = _ScriptOverride()
    ship.SetScript("_ovr1_own_ship")
    assert articulation.leaf_for(ship) == "ownleaf"
    assert override_routing.hardpoint_leaf_for_ship(ship) == "OtherLeaf"


def test_leaf_for_ignores_a_patched_get_script(monkeypatch):
    _ship_script(monkeypatch, "_ovr1_own_ship", "OwnLeaf")
    calls = []

    def get_script(self):
        calls.append(self)
        return "_ovr1_other_ship"
    monkeypatch.setattr(ShipClass, "GetScript", get_script)
    ship = ShipClass()
    ship.SetScript("_ovr1_own_ship")
    assert articulation.leaf_for(ship) == "ownleaf"
    assert calls == []


def test_override_routing_resolves_a_script_name_and_asks_a_double(
        monkeypatch):
    """hardpoint_leaf_for_script (what leaf_for hands the C GetScript's
    name) and hardpoint_leaf_for_ship (what it asks of an object no App
    class declares GetScript on, a test double, by attribute)."""
    _ship_script(monkeypatch, "_ovr1_double_ship", "DoubleLeaf")

    class _Double:
        def GetScript(self):
            return "_ovr1_double_ship"
    assert override_routing.hardpoint_leaf_for_script(
        "_ovr1_double_ship") == "DoubleLeaf"
    assert override_routing.hardpoint_leaf_for_script("") is None
    assert override_routing.hardpoint_leaf_for_ship(_Double()) == "DoubleLeaf"


# ── fire_ai_done: SetAI / ClearAI call the C function (slice 2b) ─────────

@pytest.fixture
def ai_done_events(monkeypatch):
    """The ET_AI_DONE broadcasts delivered, as (destination, AI id)."""
    seen = []
    mod = types.ModuleType("_ovr1_ai_done_handler")
    mod.done = lambda obj, evt: seen.append((evt.GetDestination(),
                                             evt.GetInt()))
    monkeypatch.setitem(sys.modules, "_ovr1_ai_done_handler", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_AI_DONE, None, "_ovr1_ai_done_handler.done")
    yield seen
    App.g_kEventManager.RemoveBroadcastHandler(
        App.ET_AI_DONE, None, "_ovr1_ai_done_handler.done")


@pytest.mark.parametrize("how", ["SetAI", "ClearAI"])
def test_set_or_clear_ai_announces_through_the_c_fire_ai_done(
        how, monkeypatch, ai_done_events):
    """The retired tree's ET_AI_DONE is posted by fire_ai_done's C body
    while ``ai_driver.fire_ai_done`` is replaced: SetAI / ClearAI never
    call the patch, the TEST-ONLY observer sees the call (its body run),
    and a Python caller still reaches the patch."""
    from engine.appc import ai_driver
    patched = []
    monkeypatch.setattr(ai_driver, "fire_ai_done",
                        lambda ship, ai: patched.append((ship, ai)))
    observed = []

    def observer(ship, ai, body):
        observed.append((ship, ai))
        return body(ship, ai)
    _h.ai_set_fire_ai_done_observer(observer)
    try:
        ship = ShipClass()
        old = PlainAI_Create(ship, "Old")
        ship.SetAI(old)
        if how == "SetAI":
            ship.SetAI(PlainAI_Create(ship, "New"))
        else:
            ship.ClearAI()
    finally:
        _h.ai_set_fire_ai_done_observer(None)
    assert patched == []
    assert observed == [(ship, old)]
    assert ai_done_events == [(ship, old.GetID())]
    ai_driver.fire_ai_done(ship, old)
    assert patched == [(ship, old)]


def test_the_fire_ai_done_observer_sees_python_callers_only_while_set(
        ai_done_events):
    """The observer is handed a Python caller's call too (the binding is
    the same C function); cleared, the body runs unobserved."""
    observed = []

    def observer(ship, ai, body):
        observed.append((ship, ai))
        return body(ship, ai)
    ship = ShipClass()
    ai = PlainAI_Create(ship, "Plain")
    _h.ai_set_fire_ai_done_observer(observer)
    try:
        _h.ai_fire_ai_done(ship, ai)
    finally:
        _h.ai_set_fire_ai_done_observer(None)
    assert observed == [(ship, ai)]
    assert ai_done_events == [(ship, ai.GetID())]
    _h.ai_fire_ai_done(ship, ai)
    assert observed == [(ship, ai)]
    assert ai_done_events == [(ship, ai.GetID())] * 2
    with pytest.raises(TypeError):
        _h.ai_set_fire_ai_done_observer(1)


class _DoneScript:
    """A PlainAI script that ends at once (US_DONE)."""

    def Update(self):
        from engine.appc.ai import ArtificialIntelligence
        return ArtificialIntelligence.US_DONE

    def GetNextUpdateTime(self):
        return 0.02


def test_the_root_end_announces_through_the_c_fire_ai_done(
        monkeypatch, ai_done_events):
    """Slice 3: a root ending US_DONE is announced by fire_ai_done's C
    function, never a patched ``ai_driver.fire_ai_done``; the TEST-ONLY
    observer sees the call; a Python caller reaches the patch. Since slice
    4g (consent #8) the roster's root end (aitree.cc root_done) calls
    ShipClass's C ClearAI even when an instance ClearAI is None (option A),
    and that C ClearAI makes the announcement."""
    from engine.appc import ai_driver
    from tests.helpers import ai_fields
    from tests.helpers.ai_rows import roster_sets
    patched = []
    monkeypatch.setattr(ai_driver, "fire_ai_done",
                        lambda ship, ai: patched.append((ship, ai)))
    ship = ShipClass()
    ship.SetName("Done")
    roster_sets(monkeypatch, [("OvrDone", [ship])])
    root = PlainAI_Create(ship, "Root")
    ai_fields.set(root, "_script_instance", _DoneScript())
    ship.SetAI(root)
    ship.ClearAI = None          # not consulted: ShipClass's C ClearAI runs
    observed = []

    def observer(s, a, body):
        observed.append((s, a))
        return body(s, a)
    _h.ai_set_fire_ai_done_observer(observer)
    try:
        ai_driver.tick_all_ai(1.0 / 60.0)
    finally:
        _h.ai_set_fire_ai_done_observer(None)
    assert patched == []
    assert observed == [(ship, root)]
    assert ai_done_events == [(ship, root.GetID())]
    assert ship.GetAI() is None                # the C ClearAI cleared it
    ai_driver.fire_ai_done(ship, root)
    assert patched == [(ship, root)]


def test_fire_ai_done_reads_the_c_get_id(monkeypatch, ai_done_events):
    """Slice 3: fire_ai_done's body reads the AI node's C GetID; a patch of
    the class or an instance attribute changes Python callers only."""
    from engine.appc.ai import ArtificialIntelligence
    ship = ShipClass()
    ai = PlainAI_Create(ship, "Node")
    real = ai.GetID()
    monkeypatch.setattr(ArtificialIntelligence, "GetID", lambda self: real + 1000)
    ai.GetID = lambda: real + 2000
    assert ai.GetID() == real + 2000                     # a Python caller
    _h.ai_fire_ai_done(ship, ai)
    assert ai_done_events == [(ship, real)]


def test_a_native_post_ignores_a_patched_add_event_a_python_caller_sees_it(
        monkeypatch):
    """A timer's delivery (timer_bindings.cc, a native post) reaches the
    manager's C AddEvent although the instance attribute and the class
    attribute are both replaced; ``em.AddEvent(evt)`` from Python still
    calls the instance patch. The post observer sees the native post."""
    from engine.appc.events import TGEvent_Create, TGEventManager
    from engine.appc.timers import TGTimer_Create, TGTimerManager
    em = TGEventManager()
    tm = TGTimerManager(em)
    t = TGTimer_Create()
    t.SetTimerStart(0.0)
    t.SetDelay(0.0)
    evt = TGEvent_Create()
    t.SetEvent(evt)
    tm.AddTimer(t)
    patched, observed = [], []
    monkeypatch.setattr(TGEventManager, "AddEvent",
                        lambda self, e: patched.append(("class", e)))
    em.AddEvent = lambda e: patched.append(("instance", e))
    event_posts.observe(monkeypatch,
                        lambda e, _orig: (observed.append(e), _orig(e))[1],
                        em)
    tm.tick(1.0 / 60.0)
    assert observed == [evt] and patched == []
    other = TGEvent_Create()
    em.AddEvent(other)                         # a Python caller
    assert patched == [("instance", other)] and observed == [evt]


# ── AI_NODE_GETSHIP: the SDK's `self.pCodeAI.GetShip()` (slice 3e) ────────

def _patch_node_get_ship(monkeypatch, node):
    """Replace the AI node's GetShip on its class and on the instance; the
    instance patch is what a Python caller reaches."""
    from engine.appc.ai import ArtificialIntelligence
    monkeypatch.setattr(ArtificialIntelligence, "GetShip", lambda self: None)
    node.GetShip = lambda: None
    assert node.GetShip() is None                     # a Python caller


def test_the_rating_reads_the_ai_nodes_c_get_ship(monkeypatch):
    """Slice 3e: the native GetTargetRating reads the AI node's C GetShip
    (``self.pCodeAI.GetShip()``); a patch of the class or an instance
    attribute reaches Python callers only (the SDK body rates -1)."""
    import AI.Preprocessors as pp
    from engine.appc import ai_native
    from tests.unit.test_native_target_rating import _pair
    monkeypatch.setattr(ai_native, "_force_python", False)
    _pset, ours, them, inst = _pair()
    want = inst.GetTargetRating(them)
    assert inst.pCodeAI.GetShip() is ours
    _patch_node_get_ship(monkeypatch, inst.pCodeAI)
    assert pp.SelectTarget.GetTargetRating(inst, them) == -1
    assert inst.GetTargetRating(them).hex() == want.hex()


def test_test_course_override_reads_the_ai_nodes_c_get_ship(monkeypatch):
    """Slice 3e: the native TestCourseOverride reads the AI node's C
    GetShip; a patched one (None: the SDK body's early return) is not
    seen, so the scan runs."""
    from engine.appc import ai_native
    from tests.unit.test_native_avoid_scan import _inst, _scene_in_a_set
    monkeypatch.setattr(ai_native, "_force_python", False)
    ship, _others = _scene_in_a_set()
    inst = _inst(ship)
    inst.pCodeAI = PlainAI_Create(ship, "Avoid")
    _patch_node_get_ship(monkeypatch, inst.pCodeAI)
    ai_native.reset_stats()
    inst.TestCourseOverride()
    assert ai_native.stats()["avoid"]["native"] == 1


def test_the_get_ship_observer_sees_the_native_sdk_calls_only_while_set(
        monkeypatch):
    """The TEST-ONLY observer (``ai_set_get_ship_observer``, fire_ai_done's
    seam shape) is handed each native stand-in's ``self.pCodeAI.GetShip()``
    in place of the C call; it calls body(node). Cleared, nothing sees it."""
    from engine.appc import ai_native
    from tests.unit.test_native_target_rating import _pair
    monkeypatch.setattr(ai_native, "_force_python", False)
    _pset, ours, them, inst = _pair()
    node = inst.pCodeAI
    seen = []

    def observer(n, body):
        seen.append(n)
        return body(n)
    _h.ai_set_get_ship_observer(observer)
    try:
        want = inst.GetTargetRating(them)
    finally:
        _h.ai_set_get_ship_observer(None)
    assert seen == [node]
    assert inst.GetTargetRating(them).hex() == want.hex()
    assert seen == [node]
    with pytest.raises(TypeError):
        _h.ai_set_get_ship_observer(1)


# ── The off-list arms (slice 3e, Mark's rule "everywhere") ───────────────

def test_ensure_select_reads_the_c_get_ship_and_calls_the_c_set_target(
        monkeypatch):
    """Slice 3e: ``_ensure_select_target_initialized``'s body reads the AI
    node's C GetShip (a patched None is not seen: the registrations run)
    and sets the target through the ship's C SetTarget (a class patch is
    not called); a Python caller reaches both patches."""
    from engine.appc import ai_native
    from tests.unit.test_native_target_rating import _pair
    monkeypatch.setattr(ai_native, "_force_python", False)
    _pset, ours, them, inst = _pair()
    inst.__dict__.pop("_dauntless_codeaiset_done", None)
    inst.bSetShipTarget = 1
    inst.sCurrentTarget = "Them"
    _patch_node_get_ship(monkeypatch, inst.pCodeAI)
    targets = []
    monkeypatch.setattr(ShipClass, "SetTarget",
                        lambda self, t: targets.append((self, t)))
    _h.ai_ensure_select_target_initialized(inst)
    assert inst._dauntless_codeaiset_done is True
    assert targets == []
    assert ours.GetTarget() is them
    ours.SetTarget("Them")                           # a Python caller
    assert targets == [(ours, "Them")]


def test_the_walk_calls_the_c_fire_sync_never_a_patched_global(monkeypatch):
    """Slice 3e: the preprocess step's FireScript sync is its C function,
    never a patched ``ai_driver._sync_fire_script_target_subsystem``; the
    TEST-ONLY observer (``fire_sync_set_observer``) sees the walk's call
    and a Python caller's; a Python caller reaches the patch."""
    from engine.appc import ai_driver
    from engine.appc.ai import PreprocessingAI_Create
    from tests.helpers import ai_fields

    class _Fire:
        def __init__(self):
            self.lWeapons = []
            self.idTargetedSubsystem = None

        def Update(self, dt):
            return None

    patched, observed = [], []
    monkeypatch.setattr(ai_driver, "_sync_fire_script_target_subsystem",
                        lambda inst: patched.append(inst))
    ship = ShipClass()
    node = PreprocessingAI_Create(ship, "Fire")
    inst = _Fire()
    ai_fields.set(node, "_preprocessing_instance", inst)
    ai_fields.set(node, "_preprocessing_method", "Update")

    def observer(i, body):
        observed.append(i)
        return body(i)
    _h.fire_sync_set_observer(observer)
    try:
        ai_driver.tick_ai(node, 0.0)
        _h.fire_sync_target_subsystem(inst)          # a Python caller
    finally:
        _h.fire_sync_set_observer(None)
    assert patched == []
    assert observed == [inst, inst]
    ai_driver._sync_fire_script_target_subsystem(inst)
    assert patched == [inst]
    with pytest.raises(TypeError):
        _h.fire_sync_set_observer(1)


def test_the_roster_reads_a_ships_c_get_ai_for_a_rowless_slot(monkeypatch):
    """Slice 3e: an AI slot holding an object with no AI node row is read
    through ShipClass's C GetAI (the roster's ``get_ai`` op), never an
    instance attribute: the slot's own object reaches the walk's handle
    check (R3: TypeError naming its type), where a patched GetAI answering
    None would have skipped the ship."""
    from engine.appc import ai_driver
    from tests.helpers.ai_rows import roster_sets

    class _NotANode:
        pass
    ship = ShipClass()
    ship.SetName("Rowless")
    roster_sets(monkeypatch, [("OvrRowless", [ship])])
    ship_members.put(ship, _ai=_NotANode())
    ship.GetAI = lambda: None
    assert ship.GetAI() is None                      # a Python caller
    with pytest.raises(TypeError, match="_NotANode"):
        ai_driver.tick_all_ai(1.0 / 60.0)


# ── ai_teardown.silence is C (slice 4e-i) ────────────────────────────────

class _Owner:
    def Event(self, _evt):
        pass


def test_silence_is_the_c_function_and_ignores_a_patched_filter(monkeypatch):
    """ai_teardown.silence is ai_teardown_native.h's C body: it filters the
    manager's method handlers through the C filter (event_bus.h
    remove_broadcast_methods_if), never a patch of RemoveBroadcastHandlersIf
    (class or instance); a Python caller of that method still sees the
    patch. The owner's wrapper is silenced and off the handler list."""
    from engine.appc import ai_teardown
    from engine.appc.events import TGEventManager, TGPythonInstanceWrapper
    assert ai_teardown.silence is _h.ai_teardown_silence
    owner = _Owner()
    w = TGPythonInstanceWrapper()
    owner.pEventHandler = w
    w.SetPyWrapper(owner)
    em = App.g_kEventManager
    em.AddBroadcastPythonMethodHandler(App.ET_OBJECT_DESTROYED, w, "Event")
    patched = []
    monkeypatch.setattr(TGEventManager, "RemoveBroadcastHandlersIf",
                        lambda self, funcs=None, methods=None:
                        patched.append("class"))
    ai_teardown.silence([owner])
    assert patched == []
    assert w.GetPyWrapper() is None
    assert all(e[0] is not w for e in em.GetBroadcastMethodHandlers().get(
        App.ET_OBJECT_DESTROYED, []))
    em.RemoveBroadcastHandlersIf(methods=lambda a, b: False)  # Python caller
    assert patched == ["class"]


def test_silence_matches_an_alias_sharing_an_owners_dict():
    """An owner is matched by identity OR by its __dict__ (the native
    SelectTarget binding is an alias object sharing the SDK instance's
    __dict__): a wrapper and a process that answer the alias are silenced."""
    from engine.appc import ai_teardown
    from engine.appc.events import TGPythonInstanceWrapper
    from engine.appc.time_slice import PythonMethodProcess, g_kAIManager
    owner = _Owner()
    alias = _Owner()
    alias.__dict__ = owner.__dict__
    w = TGPythonInstanceWrapper()
    w.SetPyWrapper(alias)               # held strongly: not on the owner
    em = App.g_kEventManager
    em.AddBroadcastPythonMethodHandler(App.ET_OBJECT_DESTROYED, w, "Event")
    proc = PythonMethodProcess()
    proc.SetFunction(alias, "Event")
    g_kAIManager.Add(proc)
    owner.proc = proc
    try:
        ai_teardown.silence([owner])
        assert w.GetPyWrapper() is None
        assert all(e[0] is not w for e in em.GetBroadcastMethodHandlers().get(
            App.ET_OBJECT_DESTROYED, []))
        assert proc not in g_kAIManager._live()
    finally:
        g_kAIManager.Remove(proc)


def test_silence_and_the_mission_change_read_a_wrappers_stock_owner():
    """A TGPythonInstanceWrapper subclass's GetPyWrapper override is never
    asked: the teardown filter and its Python twin (mission_change's
    _mission_scoped) read the stock body's owner, as the bus does (T20
    slice 20-Xa, 20-L review X m5; Ruling T20-25 L-3 (a)). The override
    answers a decoy that is not the silenced owner and IS of a
    mission-scoped package, while the stock owner is not: the twin's answer
    (False) tells the stock owner from the decoy AND from no owner, which
    are both True (fix round 1, 20-Xa review Y m-3)."""
    from engine.appc import ai_teardown
    from engine.appc.events import TGPythonInstanceWrapper
    from engine.core import mission_change
    asked = []

    class _MissionDecoy(_Owner):
        pass
    _MissionDecoy.__module__ = "AI.FakeMissionScript"
    decoy = _MissionDecoy()

    class _Lying(TGPythonInstanceWrapper):
        def GetPyWrapper(self):
            asked.append(1)
            return decoy
    owner = _Owner()
    w = _Lying()
    # Not kept on the owner (`owner.pEventHandler`): the filter would find
    # the wrapper there without asking for its owner.
    w.SetPyWrapper(owner)
    assert mission_change._mission_scoped(w) is False
    em = App.g_kEventManager
    em.AddBroadcastPythonMethodHandler(App.ET_OBJECT_DESTROYED, w, "Event")
    ai_teardown.silence([owner])
    assert all(e[0] is not w for e in em.GetBroadcastMethodHandlers().get(
        App.ET_OBJECT_DESTROYED, []))
    assert asked == []


# ── ai_teardown.release_tree and tear_down are C (slice 4e-ii) ────────────

def _released_leaf(ship, name):
    """A PlainAI leaf with a script instance (tests/helpers/ai_fields)."""
    from tests.helpers import ai_fields
    leaf = PlainAI_Create(ship, name)
    ai_fields.set(leaf, "_script_instance", _Owner())
    return leaf


@pytest.fixture
def release_seen():
    """release_tree's calls as (root, spare), at its TEST-ONLY observer
    (ai_teardown_native.h): it sees every caller, native or Python, and
    calls the body."""
    seen = []

    def observe(root, spare, body):
        seen.append((root, spare))
        return body(root, spare)
    _h.ai_set_release_tree_observer(observe)
    yield seen
    _h.ai_set_release_tree_observer()


def test_release_tree_and_tear_down_are_the_c_functions():
    """No Python body and no install: the death walk's (holder, name)
    callout and its install are gone."""
    from engine.appc import ai_teardown, ship_death
    assert ai_teardown.release_tree is _h.ai_teardown_release_tree
    assert ai_teardown.tear_down is _h.ai_teardown_tear_down
    assert not hasattr(_h, "death_install")
    assert not hasattr(ship_death, "install_walk")


def test_a_patched_release_tree_is_not_called_by_its_native_callers(
        monkeypatch, release_seen):
    """SetAI's and ClearAI's retirement, tear_down and the death walk's
    _mark_dead call the C release_tree: a patch of the module attribute is
    never called by them (the observer shows the C body ran, and the
    released leaf lost its instance); a Python caller still reaches it."""
    from engine.appc import ai_teardown, ship_death
    patched = []
    monkeypatch.setattr(ai_teardown, "release_tree",
                        lambda root, spare=None: patched.append(root))
    ship = ShipClass()
    a = _released_leaf(ship, "A")
    b = _released_leaf(ship, "B")
    ship.SetAI(a)
    ship.SetAI(b)                                   # retires a, sparing b
    assert release_seen == [(a, b)]
    assert a._script_instance is None and b._script_instance is not None
    ship.ClearAI()                                  # retires b
    assert release_seen[1:] == [(b, None)]
    assert b._script_instance is None
    c = _released_leaf(ship, "C")
    ship.SetAI(c)
    ai_teardown.tear_down(ship)
    assert release_seen[2:] == [(c, None)]
    assert c._script_instance is None and ship.GetAI() is None
    d = _released_leaf(ship, "D")
    ship.SetAI(d)
    ship_death._mark_dead(ship)
    assert release_seen[3:] == [(d, None)]
    assert d._script_instance is None
    assert patched == []
    ai_teardown.release_tree(d)                     # a Python caller
    assert patched == [d]


def test_the_release_tree_observer_sees_the_binding_only_while_set():
    from engine.appc import ai_teardown
    seen = []
    ship = ShipClass()
    a = _released_leaf(ship, "A")
    _h.ai_set_release_tree_observer(
        lambda root, spare, body: seen.append((root, spare)))
    try:
        ai_teardown.release_tree(a)
        assert seen == [(a, None)]
        assert a._script_instance is not None       # the body not called
    finally:
        _h.ai_set_release_tree_observer()
    ai_teardown.release_tree(a, spare=None)
    assert seen == [(a, None)]
    assert a._script_instance is None


def test_tear_down_refuses_what_is_no_ship():
    """The deleted body's `ships._C_GET_AI(ship)`: ShipClass's GetAI
    descriptor, which refuses any other object."""
    from engine.appc import ai_teardown
    with pytest.raises(TypeError, match="GetAI"):
        ai_teardown.tear_down(object())


def test_a_deleted_ship_is_torn_down_by_the_c_tear_down(
        monkeypatch, release_seen):
    """The delete's forget_deleted releases a ship's tree and detaches it
    through the C tear_down: a patch of ai_teardown.tear_down (or of
    release_tree) is never called by it."""
    from engine.appc import ai_teardown, objects
    patched = []
    monkeypatch.setattr(ai_teardown, "tear_down",
                        lambda ship: patched.append(("tear_down", ship)))
    monkeypatch.setattr(ai_teardown, "release_tree",
                        lambda root, spare=None: patched.append(root))
    ship = ShipClass()
    a = _released_leaf(ship, "A")
    ship.SetAI(a)
    objects.forget_deleted(ship)
    assert release_seen == [(a, None)]
    assert a._script_instance is None
    assert ShipClass.__dict__["GetAI"](ship) is None
    assert patched == []


# ── AB-2: release_tree and tear_down check the main thread FIRST ───────────
# (Ruling OVR-1 slice 4f; Stage 11+12 AB-2, Task 7's pattern)

class _ForeignNode:
    """A node of no App class: its slot is a plain attribute, so the
    release WRITES it (``_script_instance = None``) itself, before any
    node_release could refuse. Every write and every tree read is
    recorded."""

    def __init__(self, inst):
        object.__setattr__(self, "writes", [])
        object.__setattr__(self, "reads", [])
        object.__setattr__(self, "_script_instance", inst)

    def __setattr__(self, key, value):
        self.writes.append(key)
        object.__setattr__(self, key, value)

    def GetAllAIsInTree(self):
        self.reads.append("GetAllAIsInTree")
        return [self]


def _off_main(fn):
    """fn() on another thread: the exception it raised, or None."""
    import threading
    out = []

    def run():
        try:
            fn()
            out.append(None)
        except BaseException as e:      # noqa: BLE001  the answer
            out.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return out[0]


def test_release_tree_refuses_off_main_before_any_write(release_seen):
    """Off the main thread the C release_tree raises RuntimeError before it
    reads the tree or writes anything (not even the observer is called); on
    the main thread the same release writes the foreign node's slot (the
    write the refusal must precede)."""
    from engine.appc import ai_teardown
    inst = _Owner()
    node = _ForeignNode(inst)
    err = _off_main(lambda: ai_teardown.release_tree(node))
    assert isinstance(err, RuntimeError) and "main thread" in str(err), err
    assert "release_tree" in str(err)
    assert node.writes == [] and node.reads == []
    assert node._script_instance is inst
    assert release_seen == []
    ai_teardown.release_tree(node)                  # the control: on main
    assert release_seen == [(node, None)]
    assert node.reads == ["GetAllAIsInTree"]
    assert node.writes == ["_script_instance"]
    assert node._script_instance is None


def test_tear_down_refuses_off_main_before_any_write(release_seen):
    """Off the main thread the C tear_down raises RuntimeError first (even
    for a non-ship, whose TypeError comes later on the main thread): the
    ship keeps its AI, the leaf its instance, and release_tree never ran;
    on the main thread it releases and detaches."""
    from engine.appc import ai_teardown
    ship = ShipClass()
    a = _released_leaf(ship, "A")
    ship.SetAI(a)
    inst = a._script_instance
    err = _off_main(lambda: ai_teardown.tear_down(ship))
    assert isinstance(err, RuntimeError) and "main thread" in str(err), err
    assert "tear_down" in str(err)
    assert ship.GetAI() is a and a._script_instance is inst
    assert release_seen == []
    # FIRST: before even the GetAI descriptor's refusal of a non-ship.
    err = _off_main(lambda: ai_teardown.tear_down(object()))
    assert isinstance(err, RuntimeError) and "main thread" in str(err), err
    ai_teardown.tear_down(ship)                     # the control: on main
    assert release_seen == [(a, None)]
    assert ship.GetAI() is None and a._script_instance is None


# ── The swallow log and the developer flag are C at every native site ──────
# (Ruling OVR-1 slice 4f)

_NATIVE_SRC = Path(__file__).resolve().parents[2] / "native" / "src"
_BY_NAME = re.compile(r'"(?:log_swallowed|is_enabled|engine\.dev_mode)"')


def test_no_native_source_looks_the_swallow_log_or_the_flag_up_by_name():
    """No C/C++ source names dev_mode's log_swallowed or is_enabled, or the
    engine.dev_mode module, as a string (a getattr / import / callout
    pair): every native swallow is the C log_swallowed and every flag read
    the C developer_mode (dev_log.h). dev_log itself names the logger
    "engine.dev_mode" (logging.getLogger), which the guard must see; its
    header quotes that call."""
    found = []
    for path in sorted(_NATIVE_SRC.rglob("*")):
        if path.suffix not in (".cc", ".h", ".cpp", ".hpp", ".def", ".inc"):
            continue
        text = path.read_text(errors="replace")
        for m in _BY_NAME.finditer(text):
            found.append((path.relative_to(_NATIVE_SRC).as_posix(),
                          text.count("\n", 0, m.start()) + 1, m.group(0)))
    assert ("host/dev_log.cc" in {f for f, _, _ in found}), found
    own = ("host/dev_log.cc", "host/dev_log.h")   # the log's own text
    assert [f for f in found if f[0] not in own] == []
    assert {g for f, _, g in found} == {'"engine.dev_mode"'}


def test_a_native_swallow_skips_a_patched_log_and_reaches_the_observer(
        monkeypatch):
    """SensorSubsystem.AddKnownObject (subsystems_native.cc) swallows a
    raising GetObjID through the C log: the observer sees it, a patch of
    dev_mode.log_swallowed does not; a Python caller still reaches the
    patch."""
    from engine import dev_mode
    patched, seen = [], []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda what, e: patched.append(what))
    swallow_observer.intercept(
        monkeypatch, lambda what, e: seen.append((what, type(e).__name__)))

    class _Bad:
        def GetObjID(self):
            raise RuntimeError("no id")
    SensorSubsystem("Sensors").AddKnownObject(_Bad())
    assert seen == [("AddKnownObject", "RuntimeError")]
    assert patched == []
    dev_mode.log_swallowed("python caller", RuntimeError("x"))
    assert patched == ["python caller"]
    assert seen == [("AddKnownObject", "RuntimeError")]


def test_hit_present_has_no_log_swallowed_callout():
    """HIT_PRESENT's install takes two callouts (_play_audio, _emit_smoke):
    its swallow is the C log (hit_present.cc), not a third (module,
    attribute) pair, and the part check and the severance are C bodies
    called directly (checkpoint A sweep A2), so the old four-pair form is
    refused too."""
    from engine.appc import effect_queue, hit_feedback
    from engine.appc.hit_feedback import Severity
    from engine.appc.math import TGPoint3
    from engine.appc import hull_wear
    audio_smoke = (("engine.appc.hit_feedback", "_play_audio"),
                   ("engine.appc.hull_hit_smoke", "_emit_smoke"))
    retired = (("engine.appc.hull_breakup", "after_wear"),
               ("engine.appc.part_severance", "record_hit"))
    try:
        for callouts in (audio_smoke + (("engine.dev_mode", "log_swallowed"),),
                         audio_smoke + retired):
            with pytest.raises(ValueError, match="two callouts expected"):
                _h.hit_present_install(
                    callouts, {}, (Severity.SHIELD, Severity.HULL,
                                   Severity.CRITICAL),
                    tuple(effect_queue._HIT_WEAPONS), TGPoint3, hull_wear,
                    tuple(effect_queue._TRANSITIONS))
    finally:
        hit_feedback._install_native()      # the real install, unchanged


# ── the death walk's SetDead and lock pair are C calls (slice 4g) ─────────

def test_the_death_walk_calls_the_c_set_dead_and_lock_pair(monkeypatch):
    """_mark_dead's SetDead and the lock scan's SetTarget(None) /
    SetTargetSubsystem(None) are the C functions (death_walk.cc through
    method_table call_native): a class patch or an instance attribute of
    any of them is never called by the walk (the C bodies ran: the ship is
    dead, the lock and the subsystem lock are cleared; the App-call
    observer saw the three calls); a Python caller still sees the patch."""
    from engine.appc import ship_death
    from tests.helpers.sdk_ai_world import _equipped_ship
    pset = App.SetClass_Create()
    pset.SetName("W")
    App.g_kSetManager._sets["W"] = pset
    dying = _equipped_ship(0.0, 0.0)
    other = _equipped_ship(10.0, 0.0)
    pset.AddObjectToSet(dying, "dying")
    pset.AddObjectToSet(other, "other")
    other.SetTarget(dying)
    other.SetTargetSubsystem(dying.GetSensorSubsystem())
    patched = []
    for name in ("SetDead", "SetTarget", "SetTargetSubsystem"):
        monkeypatch.setattr(
            ShipClass, name,
            lambda self, *a, name=name: patched.append(("class", name)))
    dying.SetDead = lambda *a: patched.append(("instance", "SetDead"))
    other.SetTarget = lambda t: patched.append(("instance", "SetTarget"))
    other.SetTargetSubsystem = lambda s: patched.append(
        ("instance", "SetTargetSubsystem"))
    seen = []

    def observe(obj, name, args, body):
        if name in ("SetDead", "SetTarget", "SetTargetSubsystem"):
            seen.append((name, obj, args))
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # the conftest reset clears it
    ship_death._clear_target_locks(dying)
    ship_death._mark_dead(dying)
    assert seen == [("SetTarget", other, (None,)),
                    ("SetTargetSubsystem", other, (None,)),
                    ("SetDead", dying, ())]
    assert other.GetTarget() is None and other.GetTargetSubsystem() is None
    assert dying.IsDead()
    assert patched == []
    other.SetTarget(dying)                          # Python callers
    ShipClass.SetDead(dying)
    assert patched == [("instance", "SetTarget"), ("class", "SetDead")]


# ── slice 3e's remaining App calls by attribute (slice 4g) ────────────────

def test_ensure_select_registers_through_the_c_manager_and_group_calls(
        monkeypatch):
    """``_ensure_select_target_initialized``'s registrations go to the
    event manager's C AddBroadcastPythonMethodHandler and the target
    group's C SetEventFlag (call_native): a class patch of either is not
    called (the C bodies ran: the handlers are registered, the group's
    flag is set; the App-call observer saw each call); a Python caller
    reaches both patches."""
    from engine.appc import ai_native
    from engine.appc.events import TGEventManager
    from engine.appc.objects import ObjectGroup
    from tests.unit.test_native_target_rating import _pair
    monkeypatch.setattr(ai_native, "_force_python", False)
    _pset, ours, them, inst = _pair()
    inst.__dict__.pop("_dauntless_codeaiset_done", None)
    group = inst.pTargetGroup
    assert group is not None and callable(inst.TargetEnteredSet)
    patched = []
    monkeypatch.setattr(
        TGEventManager, "AddBroadcastPythonMethodHandler",
        lambda self, *a: patched.append("AddBroadcastPythonMethodHandler"))
    monkeypatch.setattr(ObjectGroup, "SetEventFlag",
                        lambda self, *a: patched.append("SetEventFlag"))
    seen = []

    def observe(obj, name, args, body):
        if name in ("AddBroadcastPythonMethodHandler", "SetEventFlag"):
            seen.append((name, obj))
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # the conftest reset clears it
    before = len(App.g_kEventManager.GetBroadcastMethodHandlers().get(
        App.ET_WEAPON_HIT, ()))
    _h.ai_ensure_select_target_initialized(inst)
    assert inst._dauntless_codeaiset_done is True
    assert patched == []
    assert ("SetEventFlag", group) in seen
    assert ("AddBroadcastPythonMethodHandler", App.g_kEventManager) in seen
    assert len(App.g_kEventManager.GetBroadcastMethodHandlers().get(
        App.ET_WEAPON_HIT, ())) == before + 1
    App.g_kEventManager.AddBroadcastPythonMethodHandler(  # Python callers
        App.ET_WEAPON_HIT, inst.pEventHandler, "DamageEvent", ours)
    group.SetEventFlag(App.ObjectGroup.ENTERED_SET)
    assert patched == ["AddBroadcastPythonMethodHandler", "SetEventFlag"]


def test_the_tree_detach_lists_an_app_roots_tree_through_its_c_function(
        monkeypatch):
    """The detach's ``tree_nodes`` op (a tree the rows cannot follow)
    lists an App root's tree through its class's C GetAllAIsInTree
    (call_native): a class patch is not called (the C body ran: the
    foreign child's own list still reached `hidden`, which lost focus);
    a Python caller reaches the patch."""
    from engine.appc.ai import (ArtificialIntelligence, PriorityListAI,
                                PriorityListAI_Create)
    from tests.helpers import ai_fields
    from tests.unit.test_stage910_edges import _focus_leaf
    log = []
    hidden = _focus_leaf("hidden", log)

    class Foreign(ArtificialIntelligence):
        def GetAllAIsInTree(self):
            return [self, hidden]

    foreign = Foreign(None, "foreign")
    root = PriorityListAI_Create(None, "root")
    root.AddAI(foreign, 0)
    ai_fields.set(hidden, "_has_focus", True)
    patched = []
    monkeypatch.setattr(PriorityListAI, "GetAllAIsInTree",
                        lambda self: patched.append(self) or [self])
    seen = []

    def observe(obj, name, args, body):
        if name == "GetAllAIsInTree":
            seen.append(obj)
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # the conftest reset clears it
    d0 = _h.aitree_bridge_counts()
    _h.aitree_deactivate_tree(root)
    assert _h.aitree_bridge_counts()["tree_nodes"] - d0["tree_nodes"] == 1
    assert seen == [root]
    assert patched == []
    assert log == [("LostFocus", "hidden")]
    root.GetAllAIsInTree()                           # a Python caller
    assert patched == [root]


def test_set_target_by_name_reads_a_menu_rows_get_ship_as_native_code_does(
        monkeypatch):
    """SetTarget(name) with no containing set falls back to the target
    menu's rows (ships_native.cc target_from_menu): each row's GetShip is
    made through call_native (the App-call observer sees it); a target
    menu row is engine Python, so no App class declares it and the row's
    attribute answers."""
    from engine.appc import target_menu
    them = ShipClass()
    them.SetName("Them")
    ours = ShipClass()

    class _Row:
        def GetShip(self):
            return them

    class _Menu:
        def GetFirstChild(self):
            return _Row()

        def GetNextChild(self, child):
            return None
    monkeypatch.setattr(target_menu, "STTargetMenu_GetTargetMenu",
                        lambda: _Menu())
    seen = []

    def observe(obj, name, args, body):
        if name == "GetShip":
            seen.append(type(obj).__name__)
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # the conftest reset clears it
    ours.SetTarget("Them")
    assert seen == ["_Row"]
    assert ours.GetTarget() is them


def test_set_target_by_name_reads_the_candidates_name_as_native_code_does(
        monkeypatch):
    """The menu fallback's name test reads each candidate's GetName through
    call_native (ships_native.cc target_from_menu; T20 slice 20-L, commit
    L-A-C1): a ship's GetName is ObjectClass's C function, so a class patch
    of ShipClass.GetName changes Python callers only -- the fallback still
    finds the ship by its own name, and the App-call observer sees the
    call."""
    from engine.appc import target_menu
    them = ShipClass()
    them.SetName("Them")
    ours = ShipClass()

    class _Row:
        def GetShip(self):
            return them

    class _Menu:
        def GetFirstChild(self):
            return _Row()

        def GetNextChild(self, child):
            return None
    monkeypatch.setattr(target_menu, "STTargetMenu_GetTargetMenu",
                        lambda: _Menu())
    monkeypatch.setattr(ShipClass, "GetName", lambda self: "Nobody")
    assert them.GetName() == "Nobody"                # a Python caller: the patch
    seen = []

    def observe(obj, name, args, body):
        if name == "GetName" and obj is them:
            seen.append(type(obj).__name__)
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # the conftest reset clears it
    ours.SetTarget("Them")
    assert seen == ["ShipClass"]
    assert ours.GetTarget() is them
