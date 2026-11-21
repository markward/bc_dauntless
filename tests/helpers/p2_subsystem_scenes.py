"""The C runtime phase 2 subsystem App surface contract's recorder (phase
2, Task 2: r2 §6 "B"; plan docs/superpowers/plans/2026-11-21-c-runtime-
phase2-native-objects.md). One fixture,
``tests/fixtures/p2_subsystem_surface_vectors.json.gz``, recorded by
``python -m tests.helpers.p2_subsystem_scenes --record``.

The world (:func:`world`): stock ships built by ``loadspacehelper.
CreateShip`` (real hardpoints) in one set "P2S": a Galaxy at the origin,
a Vor'cha 60 GU ahead, a Warbird and a Bird of Prey abeam. Each case
(:data:`CASES`) is a scripted SDK-call sequence on one family's
subsystems; per call (:func:`Script.do`): the target's label, the method,
its arguments, its return (or the exception's type), every event posted
by the call and by the tick boundary after it (type, source,
destination: p2_surface.Events), then every BC getter of the target's
chain (p2_surface.answers). Families: condition (SetCondition /
SetConditionPercentage / Repair / SetInvincible, threshold events),
power (SetPowerPercentageWanted, Turn / TurnOn / TurnOff, StealPower /
StealPowerFromReserve / DeductPower / AddPower, battery setters),
shields (Set / Get Cur / Max shields, single and total percentages),
cloak (Start / StopCloaking, InstantCloak / InstantDecloak), sensors
(IdentifyObject / ForceObjectIdentified / IsObjectKnown / ScanAllObjects
/ Visible / Near / Far / probes), repair (AddToRepairList /
HandleIncreasePriority / IsBeingRepaired), warp (SetWarpState /
TransitionToState / speed / effect time / SetPlacement / exit location;
warp TRANSITIONS over time belong to p2_warp_flight, Task 3). Ticked cases
(the game clock pinned and moved, the subsystem stage then the tick
boundary each tick): a cloak and a decloak over the cloak time, repair
applied per tick, sensor identification over time (the host's sweep,
``sensor_contacts.tick``, with the Galaxy the player), AddProbe.

SEAMS -- binding on Tasks 9-10: events through ``App.g_kEventManager.
AddEvent`` (looked up at each post); the ticked cases drive
``native_subsystems.step_all`` (the game's stage) and, for the sensors,
``engine.appc.sensor_contacts.tick`` (the host's sweep); the probe case
reads our ``SensorSubsystem.probes()``.

RNG: no call here draws on the gameplay RNG today (none reaches
GetRandomNumber or module ``random``); each case is seeded all the same
(p2_surface.seed). Measured seed-independent (the replay is identical
seeded 7 instead of SEED). Labels: ships by name, subsystems ``<ship>/<name>``.
A moved vector is BLOCKED (spec §10): diagnose, then Mark rules; never
re-record it.
"""
from __future__ import annotations

import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps

FORMAT = 1
SEED = 20261121

SHIPS = (("Galaxy", "Galaxy", (0.0, 0.0, 0.0)),
         ("Vorcha", "Target", (0.0, 60.0, 0.0)),
         ("Warbird", "Warbird", (40.0, 0.0, 0.0)),
         ("BirdOfPrey", "Bop", (-40.0, 0.0, 0.0)))


class World:
    def __init__(self, mp):
        self.set = App.SetClass_Create()
        App.g_kSetManager.AddSet(self.set, "P2S")
        self.labels = cv.Labels()
        self.labels.name(self.set, "P2S")
        self.ships = {}
        for kind, name, at in SHIPS:
            ship = ps.create_ship(kind, name)
            ship.SetTranslateXYZ(*at)
            self.set.AddObjectToSet(ship, name)
            self.ships[name] = ship
            self.labels.name(ship, name)
        for name, ship in self.ships.items():
            for sub in ps.tree(ship):
                self.labels.name(sub, "%s/%s" % (name, sub.GetName()))
        self.events = ps.Events(mp, self.labels)
        from tests.helpers import game_clock
        self.clock = game_clock.pin(mp, 100.0)

    def tick(self, n=1, host=None):
        """`n` game ticks of the subsystem stage (engine.core.loop's
        _update_ship_subsystems: native_subsystems.step_all over the native
        roster) with the game clock moved a tick first, then the tick
        boundary; `host(now)` after the stage when given (the host frame's
        hooks: sensor_contacts.tick)."""
        from engine.appc import effect_queue, native_subsystems
        from engine.core.loop import TICK_DELTA
        for _ in range(n):
            self.clock[0] += TICK_DELTA
            native_subsystems.step_all(TICK_DELTA)
            if host is not None:
                host(App.g_kUtopiaModule.GetGameTime())
            effect_queue.boundary()

    def sub(self, ship, getter):
        return ps.public(self.ships[ship], getter)()


class Script:
    """The call log of one case."""

    def __init__(self, world):
        self.w = world
        self.rows = []

    def do(self, obj, method, *args, snap=True, shown=None):
        """One call; `shown` replaces the arguments as recorded (an object
        id, a process-lifetime counter, recorded as the object it names)."""
        from engine.appc import effect_queue
        w = self.w
        try:
            res = ps.enc(ps.public(obj, method)(*args), w.labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        effect_queue.boundary()
        self.rows.append([ps.enc(obj, w.labels), method,
                          ps.enc(list(args), w.labels) if shown is None
                          else shown, res,
                          w.events.take(),
                          ps.answers(obj, w.labels) if snap else None])
        return res


def _condition(s, w):
    g = w.ships["Galaxy"]
    sensor = g.GetSensorSubsystem()
    bank = g.GetPhaserSystem().GetChildSubsystem(0)
    hull = g.GetHull()
    mx = sensor.GetMaxCondition()
    s.do(sensor, "SetCondition", mx * 0.5)
    s.do(sensor, "SetConditionPercentage", 0.2)
    s.do(sensor, "Repair", 100.0)
    s.do(sensor, "SetConditionPercentage", 0.0)
    s.do(sensor, "SetConditionPercentage", 1.0)
    s.do(sensor, "SetInvincible", 1)
    s.do(sensor, "SetCondition", 0.0)
    s.do(sensor, "SetInvincible", 0)
    s.do(bank, "SetCondition", bank.GetMaxCondition() * 0.1)
    s.do(bank, "SetMaxCondition", 500.0)
    s.do(bank, "SetConditionPercentage", 0.0)
    s.do(g.GetPhaserSystem(), "IsDisabled")
    s.do(hull, "SetConditionPercentage", 0.5)
    s.do(hull, "Repair", 1.0e9)


def _power(s, w):
    g = w.ships["Galaxy"]
    phasers = g.GetPhaserSystem()
    plant = g.GetPowerSubsystem()
    s.do(phasers, "SetPowerPercentageWanted", 0.5)
    s.do(phasers, "TurnOff")
    s.do(phasers, "TurnOn")
    s.do(phasers, "Turn", 0)
    s.do(phasers, "Turn", 1)
    s.do(phasers, "SetPowerPercentageWanted", 1.25)
    s.do(phasers, "SetPowerPercentageWanted", -1.0)
    s.do(g.GetShields(), "TurnOff")
    s.do(g.GetShields(), "TurnOn")
    s.do(plant, "StealPower", 100.0)
    s.do(plant, "StealPowerFromReserve", 50.0)
    s.do(plant, "DeductPower", 25.0)
    s.do(plant, "AddPower", 10.0)
    s.do(plant, "SetMainBatteryPower", 1000.0)
    s.do(plant, "SetBackupBatteryPower", 0.0)
    s.do(plant, "SetAvailablePower", 5.0)
    s.do(plant, "StealPower", 1.0e9)
    s.do(plant, "SetMainBatteryPower", 1.0e12)


def _shields(s, w):
    g = w.ships["Galaxy"]
    sh = g.GetShields()
    s.do(sh, "SetCurShields", 0, 100.0)
    s.do(sh, "SetCurShields", 1, 1.0e9)
    s.do(sh, "SetCurShields", 2, -5.0)
    s.do(sh, "SetMaxShields", 3, 500.0)
    s.do(sh, "SetCurShields", 3, 400.0)
    s.do(sh, "GetSingleShieldPercentage", 3)
    s.do(sh, "GetShieldPercentage")
    s.do(sh, "SetConditionPercentage", 0.1)
    s.do(sh, "SetConditionPercentage", 1.0)
    s.do(g, "SetAlertLevel", App.ShipClass.RED_ALERT, snap=False)
    s.do(sh, "IsOn")
    s.do(g, "SetAlertLevel", App.ShipClass.GREEN_ALERT, snap=False)
    s.do(sh, "IsOn")


def _cloak(s, w):
    for name in ("Warbird", "Bop"):
        c = w.ships[name].GetCloakingSubsystem()
        s.do(c, "StartCloaking")
        s.do(c, "StopCloaking")
        s.do(c, "InstantCloak")
        s.do(c, "StartCloaking")
        s.do(c, "InstantDecloak")
        s.do(c, "SetConditionPercentage", 0.0)
        s.do(c, "StartCloaking")
        s.do(c, "InstantCloak")


def _sensors(s, w):
    g = w.ships["Galaxy"]
    sen = g.GetSensorSubsystem()
    tgt = w.ships["Target"]
    far = w.ships["Warbird"]
    for t in (tgt, far):
        s.do(sen, "IsObjectKnown", t)
        s.do(sen, "IsObjectVisible", t)
        s.do(sen, "IsObjectNear", t)
        s.do(sen, "IsObjectFar", t)
    s.do(sen, "IdentifyObject", tgt)
    s.do(sen, "IsObjectKnown", tgt)
    s.do(sen, "ForceObjectIdentified", far)
    s.do(sen, "IsObjectKnown", far)
    s.do(sen, "ScanAllObjects")
    s.do(sen, "SetNumProbes", 3)
    s.do(sen, "SetBaseSensorRange", 250.0)
    s.do(sen, "IsObjectNear", tgt)
    s.do(sen, "SetConditionPercentage", 0.0)
    s.do(sen, "IsObjectVisible", tgt)
    s.do(sen, "IdentifyObject", w.ships["Bop"])


def _repair(s, w):
    g = w.ships["Galaxy"]
    bay = g.GetRepairSubsystem()
    sensor = g.GetSensorSubsystem()
    bank = g.GetPhaserSystem().GetChildSubsystem(1)
    sensor.SetConditionPercentage(0.5)
    bank.SetConditionPercentage(0.25)
    w.events.take()
    s.do(bay, "IsBeingRepaired", sensor)
    s.do(bay, "AddToRepairList", sensor)
    s.do(bay, "IsBeingRepaired", sensor)
    s.do(bay, "AddToRepairList", bank)
    s.do(bay, "AddToRepairList", sensor)
    s.do(bay, "HandleIncreasePriority", bank)
    s.do(bay, "IsBeingRepaired", bank)
    s.do(bay, "AddToRepairList", g.GetHull())
    s.do(bay, "SetConditionPercentage", 0.0)
    s.do(bay, "IsBeingRepaired", sensor)


def _warp(s, w):
    """The warp engine's own setters and getters only. Warp TRANSITIONS
    (states over time, the dewarp drive, the flight) are pinned by
    p2_warp_flight (Task 3), not here."""
    g = w.ships["Galaxy"]
    warp = g.GetWarpEngineSubsystem()
    placement = App.PlacementObject_Create("Arrive", "P2S")
    placement.SetTranslateXYZ(0.0, 100.0, 0.0)
    s.do(warp, "SetPlacement", placement)
    s.do(warp, "GetPlacement")
    s.do(warp, "GetWarpExitLocation")
    s.do(warp, "GetWarpExitRotation")
    s.do(warp, "SetPlacement", None)
    s.do(warp, "SetWarpSpeed", 5.0)
    s.do(warp, "SetWarpEffectTime", 2.5)
    s.do(warp, "GetWarpExitLocation")
    s.do(warp, "GetWarpExitRotation")
    s.do(warp, "GetPlacement")
    s.do(warp, "SetWarpState", App.WarpEngineSubsystem.WES_NOT_WARPING)
    s.do(warp, "TransitionToState", App.WarpEngineSubsystem.WES_NOT_WARPING)
    s.do(warp, "SetConditionPercentage", 0.0)
    s.do(warp, "IsDisabled")


def _watch_ticks(s, w, n, probe, host=None, every=1):
    """`n` ticks; a ``["tick", k, None, answers, events, None]`` row (the
    call rows' shape: answers where a return is, events where its events
    are) whenever the `probe()` answers or the events moved, and every
    `every`-th tick."""
    last = None
    for k in range(n):
        w.tick(host=host)
        got = probe()
        events = w.events.take()
        if got != last or events or (every > 1 and k % every == 0):
            s.rows.append(["tick", k, None, got, events, None])
            last = got


def _cloak_ticked(s, w):
    """A real cloak over time: StartCloaking, the transition over the cloak
    time to cloaked, then StopCloaking back to decloaked."""
    for name in ("Warbird", "Bop"):
        c = w.ships[name].GetCloakingSubsystem()

        def probe(c=c):
            return [ps.call(c, n) for n in (
                "IsCloaking", "IsCloaked", "IsDecloaking", "IsTryingToCloak",
                "GetTransitionFraction", "GetCloakTime")]
        s.do(c, "StartCloaking")
        _watch_ticks(s, w, 420, probe)
        s.do(c, "StopCloaking")
        _watch_ticks(s, w, 420, probe)


def _repair_ticked(s, w):
    """Repair applied per tick: two damaged subsystems on the list, the
    stage run; the conditions every 30 ticks and whenever an event posts."""
    g = w.ships["Galaxy"]
    bay = g.GetRepairSubsystem()
    sensor = g.GetSensorSubsystem()
    bank = g.GetPhaserSystem().GetChildSubsystem(1)
    s.do(sensor, "SetConditionPercentage", 0.5, snap=False)
    s.do(bank, "SetConditionPercentage", 0.0, snap=False)
    s.do(bay, "AddToRepairList", sensor, snap=False)
    s.do(bay, "AddToRepairList", bank, snap=False)

    def probe():
        return [ps.call(sensor, "GetCondition"), ps.call(bank, "GetCondition"),
                ps.call(bay, "IsBeingRepaired", (sensor,)),
                ps.call(bay, "IsBeingRepaired", (bank,))]
    _watch_ticks(s, w, 600, probe, every=30)
    s.do(bay, "SetConditionPercentage", 0.0, snap=False)
    _watch_ticks(s, w, 120, probe)


def _sensors_ticked(s, w):
    """Identification over time: the Galaxy the player, the host's sensor
    sweep (sensor_contacts.tick) after each stage, the contacts' known /
    visible answers as the identification time runs."""
    from engine.appc import sensor_contacts
    from tests.helpers import hit_present_spy
    g = w.ships["Galaxy"]
    sen = g.GetSensorSubsystem()
    hit_present_spy.set_player(g)
    try:
        def probe():
            return [[w.labels.get(t), ps.call(sen, "IsObjectKnown", (t,)),
                     ps.call(sen, "IsObjectVisible", (t,)),
                     ps.call(sen, "IsObjectNear", (t,))]
                    for t in (w.ships["Target"], w.ships["Warbird"],
                              w.ships["Bop"])]

        def host(now):
            sensor_contacts.tick(g, now)
        _watch_ticks(s, w, 420, probe, host=host)
        s.do(sen, "SetConditionPercentage", 0.0, snap=False)
        _watch_ticks(s, w, 120, probe, host=host)
    finally:
        hit_present_spy.set_player(None)


def _probe(s, w):
    """AddProbe: a launched probe remembered by object id, then deleted."""
    g = w.ships["Galaxy"]
    sen = g.GetSensorSubsystem()
    probe_ship = ps.create_ship("Probe", "Probe1")
    probe_ship.SetTranslateXYZ(0.0, 30.0, 0.0)
    w.set.AddObjectToSet(probe_ship, "Probe1")
    w.labels.name(probe_ship, "Probe1")
    w.events.take()        # its creation's own posts
    s.do(sen, "GetNumProbes")
    s.do(sen, "AddProbe", probe_ship.GetObjID(), shown=[["id", "Probe10"]])
    s.do(sen, "probes")
    s.do(sen, "GetNumProbes")
    s.do(sen, "IsObjectVisible", w.ships["Target"])
    s.do(w.set, "DeleteObjectFromSet", "Probe1", snap=False)
    w.tick()
    s.do(sen, "probes")


#: name -> (script(script, world), None).
CASES = {"condition": (_condition, None), "power": (_power, None),
         "shields": (_shields, None), "cloak": (_cloak, None),
         "sensors": (_sensors, None), "repair": (_repair, None),
         "warp": (_warp, None),
         "cloak_ticked": (_cloak_ticked, None),
         "repair_ticked": (_repair_ticked, None),
         "sensors_ticked": (_sensors_ticked, None),
         "probe": (_probe, None)}

FIXTURES = {"p2_subsystem_surface_vectors.json.gz": CASES}


def run(mp, case):
    fn, _arg = case
    ps.seed(SEED)
    try:
        w = World(mp)
        s = Script(w)
        fn(s, w)
        return s.rows
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


def check_p2_subsystem_surface(doc):
    cases = doc["cases"]
    assert sorted(cases) == sorted(CASES)
    for name, rows in cases.items():
        assert rows, name
        assert any(r[4] for r in rows), "%s posted nothing" % name
        raised = [r for r in rows if isinstance(r[3], list)
                  and r[3][:1] == ["raise"]]
        assert len(raised) < len(rows), name


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_a.py",
                             ",".join(FIXTURES), sys.argv[1:]))
