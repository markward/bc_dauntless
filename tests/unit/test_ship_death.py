# tests/unit/test_ship_death.py
"""Unit tests for the ship death sequence (engine/appc/ship_death.py)."""
from tests.helpers import sub_members as _sm
import pytest

from engine.appc import death_cascade, effect_queue, ship_death
from tests.helpers import ai_fields


class FakeSet:
    """Minimal SetClass stand-in recording removals by name."""
    def __init__(self):
        self.removed = []
    def RemoveObjectFromSet(self, name):
        self.removed.append(name)


class FakeShip:
    """Minimal ship: lifecycle flags + name + containing set + radius."""
    def __init__(self, name="Enemy1", containing_set=None, radius=1.0):
        self._name = name
        self._set = containing_set if containing_set is not None else FakeSet()
        _sm.put(self, _radius=radius)
        self._dying = False
        self._dead = False
    def GetName(self):           return self._name
    def GetContainingSet(self):  return self._set
    def GetRadius(self):         return _sm.get(self, '_radius')
    def IsDying(self):           return 1 if self._dying else 0
    def IsDead(self):            return 1 if self._dead else 0
    def SetDying(self, v):       self._dying = bool(v)
    def SetDead(self, v=True):   self._dead = bool(v) if v is not True else True
    # --- surface the death cascade exercises on every dying ship ---
    def GetLifeTime(self):       return 1.0e30      # BC's "unset" sentinel
    def GetNode(self):           return None
    def AddDamage(self, pEmitPos, fRadius, fDamage): pass
    def GetRandomPointOnModel(self):
        from engine.appc.math import TGPoint3
        return TGPoint3(0.0, 0.0, 0.0)


@pytest.fixture(autouse=True)
def _clean_registry():
    ship_death.reset()
    yield
    ship_death.reset()


def test_begin_marks_ship_dying():
    ship = FakeShip()
    ship_death.begin(ship)
    assert ship.IsDying() == 1
    assert ship.IsDead() == 0


def test_begin_applies_death_splash(monkeypatch):
    """Every death explosion deals the ship's faithful splash damage to nearby
    objects (BC m_splashDamage). ship_death.begin is the single fire point;
    the splash is queued after its ET_OBJECT_EXPLODING and delivered at the
    tick boundary (native damage M2)."""
    import _dauntless_host as _hd
    hit = []
    # The SPLASH body's splash (C), seen through the death bodies' seam.
    _hd._test_death_spy(lambda kind, *a: hit.append(a[0]) if kind == "splash"
                        else NotImplemented)
    ship = FakeShip()
    ship_death.begin(ship)
    effect_queue.boundary()             # the tick boundary
    assert hit == [ship]


def test_begin_is_idempotent():
    ship = FakeShip()
    ship_death.begin(ship)
    ship_death.begin(ship)  # second call must not double-register
    # Advance just short of the throes window: still exactly one entry, alive.
    ship_death.advance(death_cascade.THROES_MIN - 0.01)
    assert ship.IsDead() == 0


def test_advance_marks_dead_at_throes_but_keeps_wreck_in_set():
    s = FakeSet()
    ship = FakeShip(name="Doomed", containing_set=s)
    ship_death.begin(ship)
    ship_death.advance(ship_death.MAX_THROES_DURATION)   # throes expire
    # Death-marker fired; the hull stays in its set as a hulk, but it is no
    # longer a target (V7: the lock clears on the same sample).
    assert ship.IsDead() == 1
    assert s.removed == []
    assert ship_death.is_targetable_wreck(ship) is False


def test_wreck_becomes_a_persistent_hulk_when_the_throes_end():
    """The throes ending ends selectability, NOT the hull. It stays in its set
    as a hulk so it keeps drawing and colliding — see test_ship_death_hulks.py."""
    s = FakeSet()
    ship = FakeShip(name="Doomed", containing_set=s)
    ship_death.begin(ship)
    ship_death.advance(ship_death.MAX_THROES_DURATION)    # -> linger
    ship_death.advance(ship_death.WRECK_LINGER_DURATION)  # -> hulk
    assert s.removed == []
    assert ship_death.is_targetable_wreck(ship) is False


def test_advance_does_not_kill_before_throes_elapse():
    ship = FakeShip()
    ship_death.begin(ship)
    ship_death.advance(death_cascade.THROES_MIN / 2.0)
    assert ship.IsDead() == 0
    assert ship.IsDying() == 1


def test_evicted_hulk_entry_is_pruned_and_never_removed_twice():
    """Eviction is now the final step. Once a hulk is evicted its entry must
    leave the registry, or later frames would re-remove it."""
    s = FakeSet()
    ship = FakeShip(name="Doomed", containing_set=s)
    ship_death.begin(ship)
    ship_death.advance(ship_death.MAX_THROES_DURATION)
    ship_death.advance(ship_death.WRECK_LINGER_DURATION)   # -> hulk

    # Push it past the cap with fresher deaths.
    for i in range(ship_death.MAX_HULKS):
        other = FakeShip(name=f"Other{i}")
        ship_death.begin(other)
        ship_death.advance(ship_death.MAX_THROES_DURATION)
        ship_death.advance(ship_death.WRECK_LINGER_DURATION)

    assert s.removed == ["Doomed"]        # evicted as the oldest
    s.removed.clear()
    ship_death.advance(1.0)               # entry pruned -> no second removal
    assert s.removed == []


def test_is_targetable_wreck_false_for_untracked_ship():
    ship = FakeShip()
    assert ship_death.is_targetable_wreck(ship) is False


def test_locks_clear_when_the_throes_end():
    """V7: the lock (and reticule) clear on the sample the dying phase ends.
    The scan is native since Stage 9+10 Task C1 (it is no patch point): seen
    through a ship locked on the dying one, in a registered set."""
    import App
    from engine.appc.ships import ShipClass
    victim = ShipClass(); victim.SetName("Victim")
    shooter = ShipClass(); shooter.SetName("Shooter")
    pSet = App.SetClass()
    for s in (victim, shooter):
        pSet.AddObjectToSet(s, s.GetName())
    App.g_kSetManager.AddSet(pSet, "locks_at_end")
    try:
        shooter.SetTarget(victim)
        ship_death.begin(victim)
        ship_death.advance(death_cascade.THROES_MIN / 2.0)
        assert shooter.GetTarget() is victim    # mid-throes: still locked
        ship_death.advance(ship_death.MAX_THROES_DURATION)
        assert shooter.GetTarget() is None      # cleared at throes end
    finally:
        App.g_kSetManager._sets.pop("locks_at_end", None)


def test_destroyed_event_fires_at_throes_not_linger():
    import App
    seen = []
    orig = App.g_kEventManager.AddEvent

    def capture(evt):
        seen.append(evt.GetEventType())
        return orig(evt)
    App.g_kEventManager.AddEvent = capture
    try:
        ship = FakeShip()
        ship_death.begin(ship)
        ship_death.advance(ship_death.MAX_THROES_DURATION)
        assert App.ET_OBJECT_DESTROYED in seen   # fired at the 5s mark
        assert ship.IsDead() == 1
        assert ship._set.removed == []           # still in set (lingering)
    finally:
        App.g_kEventManager.AddEvent = orig


def test_reset_clears_registry():
    ship = FakeShip()
    ship_death.begin(ship)
    ship_death.reset()
    ship_death.advance(ship_death.MAX_THROES_DURATION)
    assert ship.IsDead() == 0  # nothing ticked


def test_out_of_action_predicate():
    ship = FakeShip()
    assert ship_death._out_of_action(ship) is False
    ship.SetDying(True)
    assert ship_death._out_of_action(ship) is True
    ship.SetDying(False)
    ship.SetDead(True)
    assert ship_death._out_of_action(ship) is True


def test_begin_ignores_none():
    ship_death.begin(None)  # must not raise
    ship_death.advance(ship_death.MAX_THROES_DURATION)  # registry stayed empty


def test_advance_prunes_ship_with_no_set():
    ship = FakeShip()
    ship._set = None  # GetContainingSet() -> None
    ship_death.begin(ship)
    ship_death.advance(ship_death.MAX_THROES_DURATION)  # must not raise
    assert ship.IsDead() == 1


# --- Task 2: critical-flag trigger via DamageSystem -------------------------
from engine.appc.objects import DamageableObject


class FakeSub:
    """Subsystem with condition + critical flag (mirrors ShipSubsystem)."""
    def __init__(self, max_condition=100.0, critical=0):
        self._cond = float(max_condition)
        self._max = float(max_condition)
        _sm.put(self, _critical=int(critical))
        _sm.put(self, _destroyed=False)
    def GetCondition(self):      return self._cond
    def SetCondition(self, v):   self._cond = max(0.0, float(v))
    def GetMaxCondition(self):   return self._max
    def IsCritical(self):        return _sm.get(self, '_critical')
    def SetDestroyed(self, v):   _sm.put(self, _destroyed=bool(v))
    def IsDestroyed(self):       return 1 if _sm.get(self, '_destroyed') else 0


class FakeDamageable(DamageableObject):
    """DamageableObject with a hull, for trigger tests. Its lifecycle flags
    are the native record's (IsDying / SetDying / IsDead / SetDead are C
    methods the death bodies call directly since C runtime phase 2 Task 12
    slice 3: a Python override would be seen by Python callers only)."""
    def __init__(self):
        super().__init__()
        self._hull = FakeSub(critical=1)
        self._name = "Subject"
        self._set = FakeSet()
    def GetHull(self):           return self._hull
    def GetName(self):           return self._name
    def GetContainingSet(self):  return self._set
    def GetRadius(self):         return 1.0


def test_damaging_critical_subsystem_to_zero_triggers_death():
    obj = FakeDamageable()
    obj.DamageSystem(obj.GetHull(), 100.0)  # hull is critical
    effect_queue.boundary()                      # the tick boundary (ruling M5)
    assert obj.IsDying() == 1


def test_a_non_ship_damageable_dies_without_the_catch_all(monkeypatch):
    """Stage 4d (R1): a DamageableObject with no GetPowerSubsystem or
    RunDeathScript of its own starts dying as before once TGObject's
    catch-all is gone (it used to answer both with stubs: no warp core to
    breach, a no-op death script)."""
    obj = FakeDamageable()
    obj.DamageSystem(obj.GetHull(), 100.0)
    effect_queue.boundary()
    assert obj.IsDying() == 1


def test_damaging_noncritical_subsystem_to_zero_does_not_trigger_death():
    obj = FakeDamageable()
    sensors = FakeSub(critical=0)
    obj.DamageSystem(sensors, 100.0)
    effect_queue.boundary()
    assert sensors.GetCondition() == 0.0
    assert obj.IsDying() == 0


def test_warp_core_critical_triggers_death():
    obj = FakeDamageable()
    warp_core = FakeSub(critical=1)
    obj.DamageSystem(warp_core, 100.0)
    effect_queue.boundary()
    assert obj.IsDying() == 1


def test_partial_damage_does_not_trigger_death():
    obj = FakeDamageable()
    obj.DamageSystem(obj.GetHull(), 40.0)  # hull still at 60
    effect_queue.boundary()
    assert obj.IsDying() == 0


def test_killing_blow_on_dying_ship_is_no_op():
    """A second killing blow through DamageSystem on an already-dying ship
    must not re-trigger begin (the IsDying guard prevents double-register)."""
    obj = FakeDamageable()
    obj.DamageSystem(obj.GetHull(), 100.0)  # first kill -> dying
    effect_queue.boundary()
    assert obj.IsDying() == 1
    obj.DamageSystem(obj.GetHull(), 100.0)  # second blow -> still just dying
    effect_queue.boundary()
    assert obj.IsDying() == 1
    assert len(ship_death.entries()) == 1


# --- Task 3: DestroySystem --------------------------------------------------
def test_destroy_system_on_critical_kills():
    obj = FakeDamageable()
    obj.DestroySystem(obj.GetHull())
    effect_queue.boundary()
    assert obj.GetHull().GetCondition() == 0.0
    assert obj.GetHull().IsDestroyed() == 1
    assert obj.IsDying() == 1


def test_destroy_system_on_noncritical_zeroes_but_no_death():
    obj = FakeDamageable()
    sensors = FakeSub(critical=0)
    obj.DestroySystem(sensors)
    effect_queue.boundary()
    assert sensors.GetCondition() == 0.0
    assert sensors.IsDestroyed() == 1
    assert obj.IsDying() == 0


def test_destroy_system_none_is_noop():
    obj = FakeDamageable()
    obj.DestroySystem(None)  # must not raise
    assert obj.IsDying() == 0


# --- Task 4: host-loop wiring ------------------------------------------------
def test_host_loop_advance_combat_ticks_death():
    """_advance_combat must call ship_death.advance so dying ships progress."""
    import engine.host_loop as host_loop
    ship = FakeShip(name="Tick")
    ship_death.begin(ship)
    # Drive the per-frame combat hub with no ships and a full-throes dt.
    host_loop._advance_combat([], ship_death.MAX_THROES_DURATION)
    assert ship.IsDead() == 1


def test_mission_teardown_calls_ship_death_reset(monkeypatch):
    """The mission-swap teardown must clear the death registry (no dangling
    throes): a real dev-picker swap reaches ship_death.reset(), by way of
    host_loop.reset_mission_state (behaviour, not the source text)."""
    import engine.host_loop as host_loop
    from engine.appc import ship_death
    calls = []
    monkeypatch.setattr(ship_death, "reset", lambda: calls.append(1))

    class _StubLoader:
        def load(self, name):
            return host_loop.MissionSession(mission_name=name)

    class _FakeRenderer:
        def destroy_instance(self, iid):
            pass

    h = host_loop.HostController()
    h.renderer = _FakeRenderer()
    h.loader = _StubLoader()
    h.session = host_loop.MissionSession(mission_name="prev")
    h.swap_mission("Next.Mission")
    h._drain_pending_swap()
    assert calls == [1]


# --- Task 5: AI gate --------------------------------------------------------
# A real ship: since native App layer Stage 5a Task 1 the AI walk decides
# out-of-action in C from DamageableObject's IsDying / IsDead, so a fake that
# is not a DamageableObject is walked as alive (FakeShip above is one).
def _real_ship(name):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    return ship


def test_dying_ship_ai_tick_returns_done_without_running():
    from engine.appc import ai_driver
    from engine.appc.ai import PlainAI, ArtificialIntelligence

    class SpyAI(PlainAI):
        def __init__(self, ship):
            super().__init__(ship)

    ship = _real_ship("AIShip")
    ship.SetDying(True)
    ai = SpyAI(ship)

    status = ai_driver.tick_ai(ai, 0.0)
    assert status == ArtificialIntelligence.US_DONE


def test_alive_ship_ai_tick_not_gated():
    from engine.appc import ai_driver
    from engine.appc.ai import PlainAI
    ship = _real_ship("LiveShip")  # not dying
    ai = PlainAI()
    ai_fields.set(ai, "_ship", ship)
    # Should not raise and should not be force-returned by the death gate.
    ai_driver.tick_ai(ai, 0.0)


# --- Task 6: weapon gate ----------------------------------------------------
def test_weapon_offline_when_parent_ship_dying():
    from engine.appc.subsystems import _is_offline

    class FakeWeapon:
        def __init__(self, ship):
            self._ship = ship
        def IsDisabled(self):   return 0
        def IsDestroyed(self):  return 0
        def GetParentShip(self): return self._ship

    ship = FakeShip(name="Gunner")
    weapon = FakeWeapon(ship)
    assert _is_offline(weapon) is False  # alive: weapon online
    ship.SetDying(True)
    assert _is_offline(weapon) is True   # dying: weapon gated offline


def test_weapon_offline_unaffected_when_no_parent_ship():
    from engine.appc.subsystems import _is_offline

    class FakeWeaponNoShip:
        def IsDisabled(self):   return 0
        def IsDestroyed(self):  return 0
        def GetParentShip(self): return None

    assert _is_offline(FakeWeaponNoShip()) is False


# --- Task 7: explosion VFX --------------------------------------------------
def test_cascade_spawns_explosion_controllers():
    """The cascade registers particle controllers targeting an Explosion sprite.

    The first blast lands on the first advance(), not inside begin() -- BC
    enters its loop at fExplosionTime = 0, and we tick that from the frame hub.
    """
    from engine.appc import particles
    particles.reset()
    ship = FakeShip(name="Boom", radius=3.0)
    ship_death.begin(ship)
    ship_death.advance(1.0 / 60.0)
    descriptors = particles.snapshot_descriptors()
    assert len(descriptors) >= 1
    paths = [d.get("texture_path", "") for d in descriptors]
    assert any("Explosion" in p for p in paths)
    particles.reset()


def test_cascade_keeps_exploding_for_the_whole_window():
    """BC's ~4-5 blasts a second, not the four we used to emit. Counts the
    controllers born across a death rather than those alive at one instant."""
    from engine.appc import particles
    particles.reset()
    ship = FakeShip(name="Storm", radius=3.0)
    ship_death.begin(ship)
    born = 0
    for _ in range(int(ship_death.MAX_THROES_DURATION * 60)):
        before = len(particles.snapshot_descriptors())
        ship_death.advance(1.0 / 60.0)
        after = len(particles.snapshot_descriptors())
        born += max(0, after - before)
    assert born >= 15, f"only {born} explosions across the whole death"
    particles.reset()


def test_spawn_explosion_raise_safe(monkeypatch):
    """If the SDK Effects call raises, the death must still proceed -- the
    lifecycle can never depend on VFX succeeding."""
    import Effects
    def boom(*a, **k):
        raise RuntimeError("no backend")
    monkeypatch.setattr(Effects, "CreateDebrisExplosion", boom)
    ship = FakeShip(name="Safe")
    ship_death.begin(ship)          # must not raise
    ship_death.advance(1.0 / 60.0)  # nor must the cascade
    assert ship.IsDying() == 1


def test_carve_survives_a_failing_effects_backend(monkeypatch):
    """The carve is dealt before the VFX, so a dead effects backend costs the
    ship its fireballs but never its holes."""
    import Effects
    monkeypatch.setattr(Effects, "CreateDebrisExplosion",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    # Pin the death window and the cascade's RNG (see _pin_cascade_rand):
    # left at the default unset-lifetime + real RNG, this assertion is only
    # PROBABLY true -- at the true worst case (minimum 5.0s rolled duration,
    # slowest legitimate blast spacing) as few as 12 blasts occur, and at a
    # 30% carve chance each, P(zero carves) = 0.7**12 ~= 1.4%. Pinned as
    # below, the cascade deterministically carves on every one of its ~67
    # blasts (see _pin_cascade_rand's derivation) -- the assertion no longer
    # depends on a draw at all.
    _pin_cascade_rand(monkeypatch)
    ship = CarveRecordingShip(radius=4.0)
    ship.GetLifeTime = lambda: 10.0
    _run_full_death(ship)
    assert ship.damage_calls, "VFX failure swallowed the hull damage too"


# --- Task 8: ET_OBJECT_DESTROYED broadcast ----------------------------------
def test_app_defines_object_destroyed_constant():
    import App
    assert isinstance(App.ET_OBJECT_DESTROYED, int)


def test_death_broadcasts_object_destroyed_once():
    import App
    from engine.appc.events import TGPythonInstanceWrapper

    fired = {"count": 0, "source_name": None}

    class Listener:
        def Destroyed(self, pEvent):
            fired["count"] += 1
            src = pEvent.GetSource()
            fired["source_name"] = src.GetName() if src is not None else None

    listener = Listener()
    wrapper = TGPythonInstanceWrapper()
    wrapper.SetPyWrapper(listener)

    ship = FakeShip(name="Marked")
    # Register a per-source method handler keyed on this ship (the SDK
    # ConditionDestroyed pattern: target == the watched object).
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_OBJECT_DESTROYED, wrapper, "Destroyed", ship)

    ship_death.begin(ship)
    ship_death.advance(ship_death.MAX_THROES_DURATION)

    assert fired["count"] == 1
    assert fired["source_name"] == "Marked"

    # BC's TGEventManager has no RemoveAllInstanceHandlers (the catch-all
    # used to answer it with a no-op stub): remove the handler itself.
    App.g_kEventManager.RemoveBroadcastHandler(
        App.ET_OBJECT_DESTROYED, wrapper, "Destroyed", ship)


# --- ET_OBJECT_EXPLODING broadcast (BC "started exploding") ------------------
def test_app_defines_object_exploding_constant():
    import App
    assert isinstance(App.ET_OBJECT_EXPLODING, int)
    assert App.ET_OBJECT_EXPLODING != App.ET_OBJECT_DESTROYED


def test_begin_broadcasts_object_exploding_immediately():
    """BC fires ET_OBJECT_EXPLODING the instant the throes start — this is the
    event E1M2 (and 23 other SDK missions) subscribe to for kill-detection.
    It must fire at begin(), before any advance()."""
    import App
    seen = []
    orig = App.g_kEventManager.AddEvent

    def capture(evt):
        seen.append(evt.GetEventType())
        return orig(evt)
    App.g_kEventManager.AddEvent = capture
    try:
        ship = FakeShip(name="Debris1")
        ship_death.begin(ship)
        # EXPLODING fires at throes-start, before ET_OBJECT_DESTROYED (removal).
        assert App.ET_OBJECT_EXPLODING in seen
        assert App.ET_OBJECT_DESTROYED not in seen
    finally:
        App.g_kEventManager.AddEvent = orig


def test_exploding_reaches_broadcast_func_handler_with_destination():
    """The E1M2 ObjectDestroyed pattern: a func-broadcast handler on
    ET_OBJECT_EXPLODING that reads pEvent.GetDestination() to identify the
    dying ship. Verifies the event carries destination == the ship."""
    import App
    import sys

    fired = {"count": 0, "dest_name": None}

    mod = sys.modules[__name__]

    def _on_exploding(pMission, pEvent):
        fired["count"] += 1
        dest = pEvent.GetDestination()
        fired["dest_name"] = dest.GetName() if dest is not None else None

    mod._on_exploding = _on_exploding
    try:
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_OBJECT_EXPLODING, object(), __name__ + "._on_exploding")
        ship = FakeShip(name="Debris3")
        ship_death.begin(ship)
        assert fired["count"] == 1
        assert fired["dest_name"] == "Debris3"
    finally:
        # (BC's TGEventManager has no RemoveAllInstanceHandlers: the
        # catch-all used to answer it with a no-op stub.)
        App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
        del mod._on_exploding


# --- Death script (SDK SetDeathScript) --------------------------------------
# Module-level probe target for RunDeathScript resolution (SDK death-script
# signature: def Func(TGObject) — a single arg, the dying object).
_death_probe_calls = []


def _death_probe(obj):
    _death_probe_calls.append(obj)


def _death_probe_raises(obj):
    raise RuntimeError("boom in death script")


def test_ship_class_run_death_script_calls_target_with_ship():
    from engine.appc.ships import ShipClass
    _death_probe_calls.clear()
    ship = ShipClass()
    ship.SetDeathScript(__name__ + "._death_probe")
    assert ship.GetDeathScript() == __name__ + "._death_probe"
    ship.RunDeathScript()
    assert _death_probe_calls == [ship]     # called once, sole arg = the ship


def test_ship_class_run_death_script_none_is_noop():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    assert ship.GetDeathScript() is None
    ship.RunDeathScript()                   # must not raise


def test_ship_class_run_death_script_swallows_raise():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetDeathScript(__name__ + "._death_probe_raises")
    ship.RunDeathScript()                   # exception swallowed, no propagation


def test_begin_invokes_run_death_script_once():
    """ship_death.begin() runs the object's authored death script at throes
    start (the SDK moment BC calls RunDeathScript)."""
    class DeathScriptShip(FakeShip):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.ran = 0
        def RunDeathScript(self):
            self.ran += 1

    ship = DeathScriptShip(name="Debris1")
    ship_death.begin(ship)
    assert ship.ran == 1


def test_death_script_runs_in_the_presentation_scope():
    """Ruling R1 (Mark 2026-11-02): every stock death script draws only for
    debris, sparks and sounds, so it runs in the presentation scope: its
    SDK draws come from the presentation generator, never from the gameplay
    stream (engine/appc/presentation_rng.py)."""
    import App
    import _dauntless_host as _h_rng
    from engine.appc import presentation_rng

    class DeathScriptShip(FakeShip):
        def RunDeathScript(self):
            self.scoped = presentation_rng.in_scope()
            self.state = _h_rng.rng_state()
            App.g_kSystemWrapper.GetRandomNumber(8)
            self.after = _h_rng.rng_state()

    ship = DeathScriptShip(name="Freighter")
    ship_death.begin(ship)
    assert ship.scoped is True
    assert ship.after == ship.state
    assert not presentation_rng.in_scope()


def test_begin_skips_run_death_script_when_absent():
    """A ship without RunDeathScript (e.g. non-ship object) is handled
    gracefully — begin() must not raise."""
    ship = FakeShip(name="Rock")          # plain FakeShip has no RunDeathScript
    ship_death.begin(ship)                # must not raise
    assert ship.IsDying() == 1


# --- Firing-player-id on the explosion event --------------------------------
class FakeAttacker:
    """Minimal killer: only needs GetObjID (BC's firing-player-id is the
    firing ship's object id)."""
    def __init__(self, obj_id):
        self._id = obj_id
    def GetObjID(self):
        return self._id


def _capture_exploding_event(run):
    """Run `run()` while capturing the ObjectExplodingEvent that ship_death
    broadcasts. Returns the captured event (or None)."""
    import App
    captured = {"evt": None}
    orig = App.g_kEventManager.AddEvent

    def capture(evt):
        if evt.GetEventType() == App.ET_OBJECT_EXPLODING:
            captured["evt"] = evt
        return orig(evt)
    App.g_kEventManager.AddEvent = capture
    try:
        run()
    finally:
        App.g_kEventManager.AddEvent = orig
    return captured["evt"]


def test_exploding_event_carries_killer_firing_player_id():
    import App
    attacker = FakeAttacker(4242)
    ship = FakeShip(name="Victim")
    evt = _capture_exploding_event(lambda: ship_death.begin(ship, killer=attacker))
    assert evt is not None
    assert evt.GetFiringPlayerID() == 4242


def test_exploding_event_null_id_when_unattributed():
    import App
    ship = FakeShip(name="Victim")
    evt = _capture_exploding_event(lambda: ship_death.begin(ship))
    assert evt is not None
    assert evt.GetFiringPlayerID() == App.NULL_ID


def test_damage_system_threads_killer_into_exploding_event():
    """End-to-end: a fatal DamageSystem hit attributes the kill on the
    exploding event via the source (firing ship)."""
    target = FakeDamageable()             # critical hull + real lifecycle flags
    attacker = FakeAttacker(7777)
    def fatal_hit():
        target.DamageSystem(target.GetHull(), 100.0, attacker)
        effect_queue.boundary()                 # the tick boundary (ruling M5)
    evt = _capture_exploding_event(fatal_hit)
    assert evt is not None
    assert target.IsDying() == 1
    assert evt.GetFiringPlayerID() == 7777


# --- Sprite-sheet explosion animation ---------------------------------------
def test_anim_controller_texture_cells_default_and_set():
    """AnimTSParticleController defaults to a 1x1 grid (whole texture); the
    descriptor carries atlas_cols/atlas_rows; SetTextureCells overrides them."""
    from engine.appc import particles
    particles.reset()
    c = particles.AnimTSParticleController_Create()
    c.CreateTarget("x.tga")
    particles.register(c)
    (d,) = particles.snapshot_descriptors()
    assert d["atlas_cols"] == 1 and d["atlas_rows"] == 1   # default whole-texture
    c.SetTextureCells(8, 8)
    (d,) = particles.snapshot_descriptors()
    assert d["atlas_cols"] == 8 and d["atlas_rows"] == 8
    particles.reset()


def test_death_explosion_is_explosionA_8x8_sheet():
    """BC's CreateDebrisExplosion targets the colour ExplosionA sheet, and
    CreateTarget declares its 8x8 grid so the renderer animates frames + varies
    the row instead of drawing the whole sheet as one static billboard."""
    from engine.appc import particles
    particles.reset()
    ship = FakeShip(name="Boom", radius=3.0)
    ship_death.begin(ship)
    ship_death.advance(1.0 / 60.0)
    descriptors = particles.snapshot_descriptors()
    sheets = [d for d in descriptors
              if "ExplosionA" in d.get("texture_path", "")
              and d.get("atlas_cols") == 8 and d.get("atlas_rows") == 8]
    assert len(sheets) >= 1
    particles.reset()


def test_death_explosion_tuning_matches_bc(monkeypatch):
    """Each cascade blast is BC's CreateDebrisExplosion(fRadius * 0.25, 1.5,
    ...): life 1.5 s, and size keys scaled by a quarter of the ship radius.

    Radius 8 is chosen so fSize is 2.0 -- at radius 4 the scale factor is 1.0
    and a missing multiply would pass unnoticed. The blast size tier (Ruling
    5, test_death_cascade.py) is pinned to 1 so this reads BC's base size.
    """
    # Every blast at size 1 (the dial's table, read at use by the C roll).
    monkeypatch.setattr(death_cascade, "BLAST_SIZE_TIERS", ((1.0, 1.0, 1.0),))
    from engine.appc import particles
    particles.reset()
    radius = 8.0
    ship = FakeShip(name="Tuned", radius=radius)
    ship_death.begin(ship)
    ship_death.advance(1.0 / 60.0)
    sheets = [d for d in particles.snapshot_descriptors()
              if "ExplosionA" in d.get("texture_path", "")]
    assert sheets
    d = sheets[0]
    # Puff life is deliberately NOT the SDK's 1.5 — see death_cascade.PUFF_LIFE
    # and tests/unit/test_death_cascade_fireball.py.
    assert d["emit_life"] == death_cascade.PUFF_LIFE

    size = radius * death_cascade.BLAST_SIZE_FRACTION          # BC: fRadius / 4
    assert size == 2.0
    # BC's authored curve: 0.1, 0.5, 1.6, 2.0 times fSize.
    assert [v for _t, v in d["size_keys"]] == pytest.approx(
        [0.1 * size, 0.5 * size, 1.6 * size, 2.0 * size])
    particles.reset()


def test_emitter_seed_is_stable_and_distinct():
    """Per-particle randomness must derive from a per-emitter seed that is
    constant across snapshots (a moving emitter must not re-roll particles
    every frame) and differs between emitters (no twin explosions)."""
    from engine.appc import particles
    particles.reset()
    c1 = particles.AnimTSParticleController_Create()
    c2 = particles.AnimTSParticleController_Create()
    particles.register(c1)
    particles.register(c2)
    s1a, s2 = [d["seed"] for d in particles.snapshot_descriptors()]
    particles.advance(0.5)            # a later frame
    s1b = particles.snapshot_descriptors()[0]["seed"]
    particles.reset()
    assert s1a == s1b                 # stable across snapshots
    assert s1a != s2                  # distinct between emitters
    assert 0.0 <= s1a < 1.0


def test_descriptor_anchors_at_last_world_location_when_unresolved():
    """When the emit-from ship has no render instance (removed at death),
    the descriptor anchors at the ship's last world location so the
    explosion finishes at the wreck site. Native (Stage 9+10 D3): the ship's
    row has no render instance, and its store position is the anchor."""
    import App
    from engine.appc import particles
    pSet = App.SetClass_Create()
    wreck = App.ShipClass_Create()
    pSet.AddObjectToSet(wreck, "Wreck")
    wreck.SetTranslateXYZ(10.0, -5.0, 3.0)
    particles.reset()
    c = particles.AnimTSParticleController_Create()
    c.SetEmitFromObject(wreck)
    particles.register(c)
    (d,) = particles.snapshot_descriptors()
    particles.reset()
    assert d["instance_id"] is None
    assert d["emit_pos"] == (10.0, -5.0, 3.0)


# --- Target-lock release at end of death sequence ----------------------------
def test_locks_held_through_throes_and_released_at_finish():
    """Locks on the dying ship persist through the throes window and release
    the moment it ends (stbc-oracle bible §12.2a V7: target and reticule
    clear on the same sample as the removal) — both the target and the
    targeted-subsystem lock (which BC stores on the FIRING ship). Unrelated
    locks survive throughout."""
    import App
    from engine.appc.ships import ShipClass

    pSet = App.SetClass()
    attacker = ShipClass(); attacker.SetName("Attacker")
    bystander = ShipClass(); bystander.SetName("Bystander")
    victim = ShipClass(); victim.SetName("Victim")
    other = ShipClass(); other.SetName("Other")
    for s in (attacker, bystander, victim, other):
        pSet.AddObjectToSet(s, s.GetName())
    # iter_ships walks g_kSetManager — register the set as the game does.
    App.g_kSetManager.AddSet(pSet, "lock_test")
    try:
        attacker.SetTarget(victim)
        attacker.SetTargetSubsystem(object())  # subsystem lock rides on attacker
        bystander.SetTarget(other)             # unrelated lock must survive

        ship_death.begin(victim)
        ship_death.advance(death_cascade.THROES_MIN / 2.0)
        # Mid-throes: still locked on the dying ship.
        assert attacker.GetTarget() is victim
        assert attacker.GetTargetSubsystem() is not None

        ship_death.advance(ship_death.MAX_THROES_DURATION)
        # Throes elapsed: the ship is dead and a hulk; locks on it released
        # (V7: same sample), unrelated kept.
        assert victim.IsDead() == 1
        assert attacker.GetTarget() is None
        assert attacker.GetTargetSubsystem() is None
        assert bystander.GetTarget() is other
    finally:
        App.g_kSetManager._sets.pop("lock_test", None)


def test_out_of_action_false_for_non_damageable_object():
    """A Waypoint / Planet / LightPlacement is not a DamageableObject and never
    dies. The old hasattr() guards read as True on any TGObject (__getattr__
    hands back a truthy _Stub), so every inert placement object reported itself
    DYING to the AI / weapon / target-list gates. Guard on the MRO instead."""
    from engine.appc.placement import Waypoint

    assert ship_death._out_of_action(Waypoint()) is False


# ── explosion lights ─────────────────────────────────────────────────────
# The death fireball is sprite-only in BC; these cover the dynamic lights that
# make it actually cast onto nearby hulls. A blast is born at its ship's store
# position, read through the ship's row (the native table, Stage 9+10 Task
# D2), so these ships are real.

def _lit_ship(radius, xyz=(0.0, 0.0, 0.0)):
    """A real ship of `radius` at `xyz`, in a set."""
    import App
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create("Enemy1")
    App.SetClass_Create().AddObjectToSet(ship, "Enemy1")
    ship.SetRadius(radius)
    ship.SetTranslateXYZ(*xyz)
    return ship

def test_begin_schedules_explosion_lights():
    from engine.appc import explosion_lights
    ship = _lit_ship(20.0, (1.0, 2.0, 3.0))

    ship_death.begin(ship)
    ship_death.advance(1.0 / 60.0)        # cascade fires blast 0
    explosion_lights.advance(1.0 / 60.0)  # ...which is borne here

    data = explosion_lights.render_data()
    assert data, "the first blast of the cascade lit nothing"
    assert data[0]["position"] == pytest.approx((1.0, 2.0, 3.0))


def test_explosion_light_radius_follows_the_fireball_size(monkeypatch):
    """The light must be sized off the SAME formula the sprite uses, not a
    second copy of it — ship_death passes its computed size through. The
    blast size tier is pinned to 1 (BC's base size)."""
    # Every blast at size 1 (the dial's table, read at use by the C roll).
    monkeypatch.setattr(death_cascade, "BLAST_SIZE_TIERS", ((1.0, 1.0, 1.0),))
    from engine.appc import explosion_lights
    ship = _lit_ship(20.0)

    ship_death.begin(ship)
    ship_death.advance(1.0 / 60.0)
    explosion_lights.advance(1.0 / 60.0)

    # BC's per-blast fireball size: a quarter of the ship radius.
    expected_size = 20.0 * death_cascade.BLAST_SIZE_FRACTION
    assert explosion_lights.render_data()[0]["radius"] == pytest.approx(
        expected_size * explosion_lights.RADIUS_FACTOR)


def test_blasts_keep_lighting_the_scene_across_the_throes():
    """The cascade must light the whole death, not just its first frame -- and
    every registered blast must be borne, leaving nothing queued at the end.

    Drives ship_death (which fires the blasts) alongside explosion_lights
    (which bears them); ticking only the latter would make this vacuous.
    """
    from engine.appc import explosion_lights
    ship = _lit_ship(20.0)
    # Pin the death window instead of leaving FakeShip.GetLifeTime at its
    # default "unset" sentinel (1e30): that sentinel sends
    # death_cascade.roll_duration down the RANDOM 5-15s branch, drawing from
    # the SAME global RNG stream as every other test in the suite -- an
    # unrelated earlier test shifting that stream's consumption order can
    # roll a short window here while the loop below always ticks the FULL
    # MAX_THROES_DURATION. A short window's cascade finishes early and the
    # remaining ticks add zero more lit frames, so "lit for more than 50% of
    # the MAXIMUM window" can fail for a death that was simply shorter than
    # the max -- a real flake, not a real regression. Pinning via
    # GetLifeTime instead takes BC's OTHER, deterministic branch (a mission
    # that set a lifetime means it -- see roll_duration's docstring), and
    # the assertion below is scaled to match the pinned value so the two
    # stay consistent with each other.
    pinned_duration = 10.0
    ship.GetLifeTime = lambda: pinned_duration

    ship_death.begin(ship)
    lit_frames = 0
    for _ in range(int(ship_death.MAX_THROES_DURATION * 60)):
        ship_death.advance(1.0 / 60.0)
        explosion_lights.advance(1.0 / 60.0)
        lit_frames += 1 if explosion_lights.render_data() else 0

    # BC's mean spacing is 0.225 s against a 1.5 s light life, so a death is
    # continuously lit rather than a few separated flashes -- measured
    # against the PINNED window (what this death actually ran for), not the
    # maximum possible one.
    assert lit_frames > int(pinned_duration * 60 * 0.5), (
        f"scene was lit for only {lit_frames} frames of the death")
    import _dauntless_host as _h
    assert _h.explosion_lights_rows()[0] == [], \
        "every blast should have been borne"


def test_reset_clears_explosion_lights_too():
    """ship_death.reset() runs on mission swap. A ship that died in the
    previous mission must not keep lighting the next one from its old
    world position."""
    from engine.appc import explosion_lights
    ship = _lit_ship(20.0)

    ship_death.begin(ship)
    ship_death.advance(1.0 / 60.0)
    explosion_lights.advance(1.0 / 60.0)
    assert explosion_lights.render_data()

    ship_death.reset()
    assert explosion_lights.render_data() == []


# ── BC death cascade (Effects.ObjectExploding) ───────────────────────────────
# Replaces the old fixed 5 s / 4-puff sequence. See engine/appc/death_cascade.py.

class CarveRecordingShip(FakeShip):
    """FakeShip that records AddDamage and can be sampled for hull points."""
    def __init__(self, radius=4.0, **kw):
        super().__init__(radius=radius, **kw)
        self.damage_calls = []
        self._samples = 0
    def GetLifeTime(self):
        return 1.0e30                      # BC's "not set" sentinel
    def GetRandomPointOnModel(self):
        from engine.appc.math import TGPoint3
        self._samples += 1
        return TGPoint3(float(self._samples), 0.0, 0.0)
    def AddDamage(self, pEmitPos, fRadius, fDamage):
        self.damage_calls.append((pEmitPos, fRadius, fDamage))


def _run_full_death(ship, seconds=None):
    """Tick a death from begin() to the end of the throes."""
    from engine.appc import death_cascade
    seconds = seconds if seconds is not None else death_cascade.THROES_MAX
    ship_death.begin(ship)
    for _ in range(int(seconds * 60)):
        ship_death.advance(1.0 / 60.0)


# A fixed, non-adversarial RNG for tests whose assertions depend on a COUNT
# derived from the cascade's random draws (blast spacing, the damage-chance
# roll), rather than merely on its outcome shape. Drawing from the real
# global RNG (App.g_kSystemWrapper) makes such a count depend on whatever ran
# before this test in the suite's shared RNG stream -- the same class of bug
# test_blasts_keep_lighting_the_scene_across_the_throes' long comment
# documents for GetLifeTime. This covers the OTHER half: the number of
# blasts, and how many of them carry a carve.
#
# n // 4 gives: rand(4) -> 1 (spacing 0.15s/step -- brisk but not degenerate;
# 0 would collapse every blast onto the same instant), and critically
# rand(10) -> 2, which satisfies `< DAMAGE_CHANCE_IN_10` (3) -- so EVERY
# blast carves, deterministically, not merely "very likely". Ordinary
# fixture: n // 2, used elsewhere (test_death_cascade_fireball.py's `mid`)
# for pure-timing tests, cannot be reused here -- rand(10) -> 5 fails `< 3`,
# so it would carve NOTHING, ever.
def _pin_cascade_rand(monkeypatch):
    """BC's stream in the death bodies, scripted (the C seam that replaced
    patching the deleted death_cascade._rand; cleared between tests by
    tests/helpers/in_flight.py)."""
    import _dauntless_host as _hd
    _hd._test_death_stream(lambda n: n // 4)


def test_throes_duration_varies_per_ship():
    """BC rolls 5-15 s per ship; the old engine gave every ship a flat 5.0."""
    durations = set()
    for _ in range(60):
        ship_death.reset()
        ship = CarveRecordingShip()
        ship_death.begin(ship)
        durations.add(ship_death.entries()[0]["time_left"])
    ship_death.reset()
    assert len(durations) > 1, "every ship got an identical death window"
    from engine.appc import death_cascade
    assert min(durations) >= death_cascade.THROES_MIN
    assert max(durations) < death_cascade.THROES_MAX


def test_death_carves_holes_through_the_dying_hull(monkeypatch):
    """The headline behaviour: a ship dying under the cascade takes repeated
    AddDamage calls at BC's radius/4 and strength 600, which is what tears it
    open. The old sequence carved nothing."""
    from engine.appc import death_cascade
    # Left at the default unset-lifetime + real RNG, `>= 3` is only PROBABLY
    # true: a short rolled duration (BC's 5-15s branch) gives roughly 22
    # blasts, and at a 30% carve chance the probability of fewer than 3
    # carves is about 1% -- observed in the wild as this test failing once in
    # five check_tests.sh runs and then hiding. Pinning GetLifeTime alone
    # (as test_blasts_keep_lighting_the_scene_across_the_throes does) removes
    # the DURATION randomness but not the per-blast spacing/carve-chance
    # randomness stacked on top of it, so _pin_cascade_rand pins that too.
    # Worst case is no longer probabilistic at all: with both pinned, the
    # cascade deterministically produces 67 blasts over the 10s window and
    # EVERY one of them carves (see _pin_cascade_rand's derivation of its
    # rand(10) -> 2 branch), so len(ship.damage_calls) == 67, comfortably
    # clearing the >= 3 floor with no dependence on any draw.
    _pin_cascade_rand(monkeypatch)
    ship = CarveRecordingShip(radius=4.0)
    ship.GetLifeTime = lambda: 10.0
    _run_full_death(ship)

    assert len(ship.damage_calls) >= 3, (
        f"a full death only carved {len(ship.damage_calls)} times")
    for _pt, radius, strength in ship.damage_calls:
        assert radius == pytest.approx(4.0 * death_cascade.DAMAGE_RADIUS_FRACTION)
        assert strength == pytest.approx(death_cascade.DAMAGE_STRENGTH)


def test_carves_are_spread_over_the_hull(monkeypatch):
    """Each blast samples GetRandomPointOnModel afresh, so the ship ends up
    holed all over rather than in one place."""
    # CarveRecordingShip.GetRandomPointOnModel increments a counter on EVERY
    # call and is called once per blast regardless of whether that blast
    # rolls a carve, so the x values recorded in damage_calls are already
    # guaranteed pairwise distinct by construction -- this assertion cannot
    # fail from bad luck. Its actual "different kind of luck" is a VACUOUS
    # pass: at the true worst case (minimum rolled duration, slowest
    # legitimate spacing, zero successful carve rolls) damage_calls can be
    # EMPTY, and `len(set([])) == len([])` (0 == 0) passes without having
    # verified anything. Pinning as in the sibling tests above removes that
    # possibility too: the cascade deterministically produces 67 carves over
    # the 10s window, so `xs` is both non-trivial and distinct.
    _pin_cascade_rand(monkeypatch)
    ship = CarveRecordingShip()
    ship.GetLifeTime = lambda: 10.0
    _run_full_death(ship)
    xs = [pt.x for pt, _r, _s in ship.damage_calls]
    assert len(xs) >= 3, f"only {len(xs)} carves -- too few to prove a spread"
    assert len(set(xs)) == len(xs)


def test_cascade_stops_when_the_wreck_is_removed():
    """Carving must not continue into the linger phase or past removal."""
    from engine.appc import death_cascade
    ship = CarveRecordingShip()
    _run_full_death(ship)
    settled = len(ship.damage_calls)
    for _ in range(int((death_cascade.THROES_MAX
                        + ship_death.WRECK_LINGER_DURATION) * 60)):
        ship_death.advance(1.0 / 60.0)
    assert len(ship.damage_calls) == settled


def test_mission_set_lifetime_still_drives_the_window():
    """E7M1's doomed freighter sets SetLifeTime(4.0); BC honours it instead of
    rolling, and the throes must match."""
    class TimedShip(CarveRecordingShip):
        def GetLifeTime(self):
            return 4.0
    ship = TimedShip()
    ship_death.begin(ship)
    assert ship_death.entries()[0]["time_left"] == pytest.approx(4.0)


def test_reset_clears_cascades():
    ship = CarveRecordingShip()
    ship_death.begin(ship)
    ship_death.reset()
    ship_death.advance(1.0)
    assert ship.damage_calls == []
