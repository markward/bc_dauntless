import pytest
import App
from engine.appc.sets import SetClass_Create


def _obj_at(x, y, z):
    o = App.ShipClass_Create(); o.SetName("o")
    o.SetTranslateXYZ(x, y, z); o.Update(0)
    return o


def _make_nebula():
    n = App.MetaNebula_Create(
        155.0 / 255.0, 90.0 / 255.0, 185.0 / 255.0,
        145.0, 10.5,
        "data/Backgrounds/nebulaoverlay.tga",
        "data/Backgrounds/nebulaexternal.tga",
    )
    n.SetupDamage(150.0, 20.0)
    n.AddNebulaSphere(0.0, 1500.0, 0.0, 1500.0)
    return n


def test_metanebula_getters_return_constructor_values():
    n = _make_nebula()
    r, g, b = n.GetTintRGB()
    assert abs(r - 155.0 / 255.0) < 1e-6
    assert abs(g - 90.0 / 255.0) < 1e-6
    assert abs(b - 185.0 / 255.0) < 1e-6
    assert n.GetVisibility() == 145.0
    assert n.GetSensorDensity() == 10.5
    assert n.GetInternalTexture() == "data/Backgrounds/nebulaoverlay.tga"
    assert n.GetExternalTexture() == "data/Backgrounds/nebulaexternal.tga"
    assert n.GetDamage() == (150.0, 20.0)


def test_metanebula_cast_accepts_nebula_rejects_other():
    n = _make_nebula()
    assert App.MetaNebula_Cast(n) is n
    assert App.MetaNebula_Cast(object()) is None
    assert App.MetaNebula_Cast(None) is None


def test_point_in_sphere_membership():
    neb = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga", "e.tga")
    neb.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    assert neb.IsObjectInNebula(_obj_at(10.0, 0.0, 0.0))   # inside
    assert not neb.IsObjectInNebula(_obj_at(200.0, 0.0, 0.0))  # outside


def test_multi_sphere():
    neb = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga", "e.tga")
    neb.AddNebulaSphere(0.0, 0.0, 0.0, 50.0)
    neb.AddNebulaSphere(500.0, 0.0, 0.0, 50.0)
    assert neb.IsObjectInNebula(_obj_at(490.0, 0.0, 0.0))   # inside 2nd
    assert not neb.IsObjectInNebula(_obj_at(250.0, 0.0, 0.0))  # between


def test_get_nebula_and_class_list():
    App.g_kSetManager._sets.clear()
    s = SetClass_Create(); App.g_kSetManager.AddSet(s, "N")
    neb = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga", "e.tga")
    s.AddObjectToSet(neb, "neb")
    assert s.GetNebula() is neb
    assert neb in s.GetClassObjectList(App.CT_NEBULA)


from engine.appc.nebula_runtime import NebulaTracker


class _FakeShip:
    def __init__(self, name, x, y, z):
        self._name = name
        self._x, self._y, self._z = x, y, z

    def GetName(self):
        return self._name

    def move_to(self, x, y, z):
        self._x, self._y, self._z = x, y, z

    def GetWorldLocation(self):
        import App
        return App.TGPoint3(self._x, self._y, self._z)


class _EventSink:
    """Broadcast listener that records (event_type, source_name, dest_name)."""
    def __init__(self):
        self.events = []

    def record_enter(self, evt):
        self.events.append(("enter", evt.GetSource().GetName(),
                            evt.GetDestination().GetName()))

    def record_exit(self, evt):
        self.events.append(("exit", evt.GetSource().GetName(),
                            evt.GetDestination().GetName()))


def _set_with_nebula():
    import App
    s = App.SetClass_Create()
    n = _make_nebula()                       # sphere at (0,1500,0) r=1500
    s.AddObjectToSet(n, "neb")
    return s, n


def test_tracker_fires_enter_then_exit_once_per_transition():
    import App
    s, n = _set_with_nebula()
    sink = _EventSink()
    w = App.TGPythonInstanceWrapper()
    w.SetPyWrapper(sink)
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_ENTERED_NEBULA, w, "record_enter")
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_EXITED_NEBULA, w, "record_exit")

    ship = _FakeShip("Player", 0.0, 5000.0, 0.0)   # far outside
    tracker = NebulaTracker()

    tracker.update(s, [ship], 1.0)                 # outside → no event
    assert sink.events == []

    ship.move_to(0.0, 1500.0, 0.0)                 # centre → enter
    tracker.update(s, [ship], 1.0)
    assert sink.events == [("enter", "neb", "Player")]

    tracker.update(s, [ship], 1.0)                 # still inside → no repeat
    assert sink.events == [("enter", "neb", "Player")]

    ship.move_to(0.0, 5000.0, 0.0)                 # leave → exit
    tracker.update(s, [ship], 1.0)
    assert sink.events == [("enter", "neb", "Player"),
                           ("exit", "neb", "Player")]


def test_tracker_reset_clears_membership():
    import App
    s, n = _set_with_nebula()
    ship = _FakeShip("Player", 0.0, 1500.0, 0.0)
    tracker = NebulaTracker()
    tracker.update(s, [ship], 1.0)                 # now inside
    tracker.reset()
    sink = _EventSink()
    w = App.TGPythonInstanceWrapper()
    w.SetPyWrapper(sink)
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_EXITED_NEBULA, w, "record_exit")
    # After reset, an inside ship is treated as "newly seen": staying inside
    # fires a fresh ENTER, never a spurious EXIT.
    tracker.update(s, [ship], 1.0)
    assert all(e[0] != "exit" for e in sink.events)


class _FakeHull:
    def __init__(self, cond):
        self._c = cond

    def GetCondition(self):
        return self._c

    def SetCondition(self, v):
        self._c = v


class _FakeShields:
    NUM_SHIELDS = 6

    def __init__(self, per_face):
        self._f = [per_face] * self.NUM_SHIELDS

    def GetCurrentShields(self, face):
        return self._f[int(face)]

    def SetCurrentShields(self, face, v):
        self._f[int(face)] = v


class _FakeSensor:
    def __init__(self, base):
        self._b = base

    def GetBaseSensorRange(self):
        return self._b

    def SetBaseSensorRange(self, v):
        self._b = v


class _DamageableShip(_FakeShip):
    def __init__(self, name, x, y, z, hull=1000.0, shield=500.0, sensor=2000.0):
        super().__init__(name, x, y, z)
        self._hull = _FakeHull(hull)
        self._shield = _FakeShields(shield)
        self._sensor = _FakeSensor(sensor)
        self._instance_handlers = {}   # event_type -> [qualified_name]

    def GetHull(self):
        return self._hull

    def GetShieldSubsystem(self):
        return self._shield

    def GetSensorSubsystem(self):
        return self._sensor

    def AddPythonFuncHandlerForInstance(self, event_type, qualified_name):
        self._instance_handlers.setdefault(event_type, []).append(qualified_name)

    def GetInstanceHandlers(self, event_type):
        # The public listing nebula_runtime reads (events.instance_handlers).
        return list(self._instance_handlers.get(event_type, []))


# ── Environmental damage, as measured on the original exe ────────────────────
# stbc-oracle bible §15 (E1): one hit, to a ship present when the nebula is
# created — shields/16 to every face if the shields are up (discarded when
# ≤ 100 per face), else hull/16 to the hull — then nothing, however long it
# stays; a ship entering later takes nothing; not at easy difficulty. These
# replaced tests of a continuous per-second drain that BC does not have.

@pytest.fixture(autouse=True)
def _medium_difficulty():
    from engine.core import game
    before = game.Game_GetDifficulty()
    game.Game_SetDifficulty(1)
    yield
    game.Game_SetDifficulty(before)


def test_creation_hit_lands_on_every_face_once_when_shields_are_up():
    s, n = _set_with_nebula()
    n.SetupDamage(5000.0, 5000.0)
    ship = _DamageableShip("P", 0.0, 1500.0, 0.0, hull=1000.0, shield=500.0)
    tracker = NebulaTracker()
    tracker.update(s, [ship], 1.0 / 60.0)          # first sighting: the hit
    for face in range(6):
        assert ship.GetShieldSubsystem().GetCurrentShields(face) == pytest.approx(500.0 - 312.5)
    assert ship.GetHull().GetCondition() == 1000.0
    for _ in range(600):
        tracker.update(s, [ship], 1.0 / 60.0)      # 10 s more inside: nothing
    assert ship.GetShieldSubsystem().GetCurrentShields(0) == pytest.approx(500.0 - 312.5)
    assert ship.GetHull().GetCondition() == 1000.0


def test_creation_hit_lands_on_the_hull_when_shields_are_down():
    s, n = _set_with_nebula()
    n.SetupDamage(5000.0, 5000.0)
    ship = _DamageableShip("P", 0.0, 1500.0, 0.0, hull=1000.0, shield=0.0)
    tracker = NebulaTracker()
    tracker.update(s, [ship], 1.0 / 60.0)
    assert ship.GetHull().GetCondition() == pytest.approx(1000.0 - 312.5)
    tracker.update(s, [ship], 1.0 / 60.0)
    assert ship.GetHull().GetCondition() == pytest.approx(1000.0 - 312.5)


def test_shield_hit_at_or_below_100_per_face_is_discarded_and_hull_untouched():
    s, n = _set_with_nebula()
    n.SetupDamage(5000.0, 1600.0)                   # 1600 / 16 = 100.0: discarded
    ship = _DamageableShip("P", 0.0, 1500.0, 0.0, hull=1000.0, shield=500.0)
    NebulaTracker().update(s, [ship], 1.0 / 60.0)
    assert ship.GetShieldSubsystem().GetCurrentShields(0) == 500.0
    assert ship.GetHull().GetCondition() == 1000.0


def test_ship_entering_an_existing_nebula_takes_nothing():
    s, n = _set_with_nebula()
    n.SetupDamage(5000.0, 5000.0)
    ship = _DamageableShip("P", 0.0, 5000.0, 0.0, hull=1000.0, shield=0.0)   # outside
    tracker = NebulaTracker()
    tracker.update(s, [ship], 1.0 / 60.0)
    ship.move_to(0.0, 1500.0, 0.0)                  # now inside
    for _ in range(120):
        tracker.update(s, [ship], 1.0 / 60.0)
    assert ship.GetHull().GetCondition() == 1000.0


def test_no_creation_hit_at_easy_difficulty():
    from engine.core import game
    game.Game_SetDifficulty(0)
    s, n = _set_with_nebula()
    n.SetupDamage(5000.0, 5000.0)
    ship = _DamageableShip("P", 0.0, 1500.0, 0.0, hull=1000.0, shield=0.0)
    NebulaTracker().update(s, [ship], 1.0 / 60.0)
    assert ship.GetHull().GetCondition() == 1000.0


class _UnhurtableShip(_DamageableShip):
    def IsImmuneToDamage(self):
        return 1


def test_no_creation_hit_on_an_unhurtable_ship():
    """SetHurtable(0) is the only immunity (native damage M1): the creation
    hit honours it, as radiation's drain and combat.apply_hit do."""
    s, n = _set_with_nebula()
    n.SetupDamage(5000.0, 5000.0)
    up = _UnhurtableShip("U", 0.0, 1500.0, 0.0, hull=1000.0, shield=500.0)
    down = _UnhurtableShip("D", 0.0, 1500.0, 0.0, hull=1000.0, shield=0.0)
    NebulaTracker().update(s, [up, down], 1.0 / 60.0)
    assert up.GetShieldSubsystem().GetCurrentShields(0) == 500.0
    assert down.GetHull().GetCondition() == 1000.0


def test_environment_damage_event_at_16_hz_while_inside():
    import App
    s, n = _set_with_nebula()                       # SetupDamage(150, 20): armed
    ship = _DamageableShip("P", 0.0, 1500.0, 0.0, hull=1000.0, shield=500.0)
    fired = []
    orig = App.g_kEventManager.AddEvent
    def spy(evt):
        if evt.GetEventType() == App.ET_ENVIRONMENT_DAMAGE:
            fired.append(evt.GetDestination())
        return orig(evt)
    App.g_kEventManager.AddEvent = spy
    try:
        tracker = NebulaTracker()
        for _ in range(60):
            tracker.update(s, [ship], 1.0 / 60.0)   # one second inside
    finally:
        App.g_kEventManager.AddEvent = orig
    assert len(fired) == 16
    assert all(d is ship for d in fired)


def test_one_argument_setup_damage_arms_nothing():
    s, n = _set_with_nebula()
    n.SetupDamage(1.0)                              # the Multi6 form
    assert n.GetDamage() == (0.0, 0.0)


def test_ignore_event_opt_out_takes_no_damage():
    import App
    s, n = _set_with_nebula()
    ship = _DamageableShip("Rock", 0.0, 1500.0, 0.0, hull=1000.0)
    ship.AddPythonFuncHandlerForInstance(
        App.ET_ENVIRONMENT_DAMAGE, "MissionLib.IgnoreEvent")
    tracker = NebulaTracker()
    tracker.update(s, [ship], 2.0)
    assert ship.GetHull().GetCondition() == 1000.0
    assert ship.GetShieldSubsystem().GetCurrentShields(0) == 500.0


def test_sensor_range_scaled_on_enter_restored_on_exit():
    import App
    # Build a nebula with sensor_density 0.25 (in range).
    s = App.SetClass_Create()
    n = App.MetaNebula_Create(0.1, 0.1, 0.1, 100.0, 0.25,
                              "i.tga", "e.tga")
    n.SetupDamage(0.0, 0.0)
    n.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    s.AddObjectToSet(n, "neb")
    ship = _DamageableShip("P", 0.0, 0.0, 0.0, sensor=2000.0)
    tracker = NebulaTracker()
    tracker.update(s, [ship], 1.0)             # enter
    assert ship.GetSensorSubsystem().GetBaseSensorRange() == 2000.0 * 0.25
    ship.move_to(0.0, 5000.0, 0.0)
    tracker.update(s, [ship], 1.0)             # exit
    assert ship.GetSensorSubsystem().GetBaseSensorRange() == 2000.0


def test_sensor_density_out_of_range_clamps_to_one():
    import App
    s, n = _set_with_nebula()                  # sensor_density 10.5
    ship = _DamageableShip("P", 0.0, 1500.0, 0.0, sensor=2000.0)
    tracker = NebulaTracker()
    tracker.update(s, [ship], 1.0)
    assert ship.GetSensorSubsystem().GetBaseSensorRange() == 2000.0


def test_aggregate_nebulae_from_set():
    import App
    from engine.host_loop import _aggregate_nebulae
    s, n = _set_with_nebula()
    out = _aggregate_nebulae(s)
    assert len(out) == 1
    d = out[0]
    assert d["spheres"] == [(0.0, 1500.0, 0.0, 1500.0)]
    assert abs(d["rgb"][0] - 155.0 / 255.0) < 1e-6
    assert d["visibility"] == 145.0
    assert d["external_tex"] == "data/Backgrounds/nebulaexternal.tga"
    assert d["internal_tex"] == "data/Backgrounds/nebulaoverlay.tga"
    # Task 4: fbm dials + seed keys are present in the payload
    assert "fbm" in d
    assert len(d["fbm"]) == 3
    assert "seed" in d
    assert len(d["seed"]) == 3


def test_aggregate_nebulae_empty_when_none():
    import App
    from engine.host_loop import _aggregate_nebulae
    s = App.SetClass_Create()
    assert _aggregate_nebulae(s) == []


# ── Exit order (native App layer Stage 4d prep): deterministic ───────────────
# The EXIT events of one tick go out in the order the ships first appear in
# the ship list, never in a set-of-ids order (address-dependent).

def test_exits_of_one_tick_go_out_in_ship_list_order():
    import App
    s = App.SetClass_Create()
    n = App.MetaNebula_Create(0.1, 0.1, 0.1, 100.0, 1.0, "i.tga", "e.tga")
    n.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    s.AddObjectToSet(n, "neb")
    ships = []
    for i in range(12):
        ship = App.ShipClass_Create("S%d" % i)
        ship.SetTranslateXYZ(0.0, 0.0, 0.0)
        s.AddObjectToSet(ship, "S%d" % i)
        ships.append(ship)
    # Neither creation nor address order: the list the tracker is given.
    order = sorted(ships, key=id, reverse=True)
    order = order[1::2] + order[0::2]
    seen = []
    import sys, types
    mod = types.ModuleType("_neb_exit_order")
    mod.h = lambda o, e: (seen.append(e.GetDestination().GetName()),
                          o.CallNextHandler(e))
    sys.modules["_neb_exit_order"] = mod
    for ship in ships:
        ship.AddPythonFuncHandlerForInstance(App.ET_EXITED_NEBULA,
                                             "_neb_exit_order.h")
    tracker = NebulaTracker()
    tracker.update(s, order + order[:3], 1.0 / 60.0)    # all inside
    for ship in ships:
        ship.SetTranslateXYZ(0.0, 5000.0, 0.0)
    tracker.update(s, order + order[:3], 1.0 / 60.0)    # all out at once
    assert seen == [ship.GetName() for ship in order]
