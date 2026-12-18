"""The C runtime phase 2 small pulled-in systems' contract recorder (phase
2, Task 3; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-
objects-design.md §10 "Six small non-goal writers are pulled in too"; plan
docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md Task
19). One fixture, ``tests/fixtures/p2_small_systems_vectors.json.gz``,
recorded by ``python -m tests.helpers.p2_small_scenes --record``:

* ``sensor_contacts`` (``engine.appc.sensor_contacts``, the player's
  contact manager and its known-set writes): a stock Galaxy the player,
  contacts in the near band, the far band and out of range; the game's loop
  then the host's sweep (``sensor_contacts.tick(player, now)``) per tick.
  Per tick that posts, and every second: the FAR / NEAR crossings (their bool),
  ET_SENSORS_SHIP_IDENTIFIED, and every contact's ``IsObjectKnown`` /
  ``IsObjectNear`` / ``IsObjectFar`` and ``shows_identity`` /
  ``_dauntless_host.sensor_contacts_is_pending``. Steps: passive
  identification; ``IdentifyObject`` of a far contact (the scan); a contact
  moved out and back; a known contact removed from the set (``on_exited_set``);
  the player swapped (the manager wiped); sensors destroyed.
* ``shuttles`` (``engine.systems.shuttle_service``): Tau Ceti's Starbase 12
  and Dry Dock regions built by their SDK ``Initialize``, a player at
  Starbase 12, the service's RNG and the SDK RNG seeded as
  tests/unit/test_shuttle_service.py seeds them; the game's loop for 150 s.
  Per phase change of any shuttle: its name, the phase, its set, the leg's
  AI (root name and every node's name in ``GetAllAIsInTree``); every 10 s
  each launched shuttle's set and pose.
* ``sim_restore`` (``engine.quickbattle.sim_restore``): ``condition_of`` a
  stock Galaxy after damage, shield hits and spent torpedoes (ammo per
  slot), then ``apply_condition`` onto a fresh Galaxy and a Vor'cha, with
  their App answers after (subsystem conditions, shield faces, ammo).
* ``rock_promotion`` (``engine.rocks.promotion``): the viewed set and a
  renderer stand-in answering ``rockfield_query_large`` from a hit list (as
  tests/unit/test_rock_promotion.py does). Per ``tick(player, set, now,
  r)``: the promoted keys, each promoted rock's name, pose, angular
  velocity, targetable / scannable / hailable, hull, the pushes to the
  renderer. Steps: 12 candidates (the cap of 8), the player moving away
  (demote) and back (damaged keys come back damaged), a destroyed rock
  never regrowing, a new view set (demote all).
* ``radiation`` (``engine.appc.radiation``): a set mapped to Vesuvi 4 with
  the profile's radiation set; a stock Galaxy; ``RadiationDriver.update``
  per tick after the game's loop, its RNG ``random.Random(1701)``: shields
  up (per-face drain), shields down (the hull), a handler that stops the
  chain (``MissionLib.IgnoreEvent``), warping (no drain), and a long run at
  full radiation with outages (the subsystems out, by name). Per second:
  the ET_ENVIRONMENT_DAMAGE count, the faces, the hull, the outages.

SEAMS -- BINDING on Task 19: the recorder calls ``sensor_contacts.tick`` /
``shows_identity`` / ``_dauntless_host.sensor_contacts_is_pending``;
``shuttle_service.reset`` / ``roster`` (each shuttle's public ``name`` /
``phase`` / ``ship``) and
``_dauntless_host.shuttle_set_rng``; ``sim_restore.condition_of`` /
``apply_condition``; ``promotion.tick`` / ``promoted`` / ``reset`` with the
renderer stand-in's ``far_enabled`` / ``rockfield_query_large`` /
``rockfield_set_promoted``, and replaces ``engine.rocks.far_tier.frame_for``
(looked up at call time);
``RadiationDriver(sample_for, rng=)`` / ``update`` / ``active_outages``
(keys are ``id(subsystem)``, mapped back to the subsystem here) and
``engine.systems.profile.sample_for_object``; the Vesuvi map's ``profile``
attribute is replaced as tests/unit/test_radiation.py does; the id counter
``engine.core.ids._counter`` is pinned for the shuttle case (an AI's update
phase derives from object ids), as tests/unit/test_shuttle_service.py
pins it. A task that moves these keeps them callable (or repoints this
recorder in the same commit) with the vectors unmoved.

SEAMS -- BINDING on other tasks:

* Tasks 5, 8 and 19: ``engine.core.ids._counter`` is pinned for the
  shuttle case (the object id counter: an AI's update phase derives from
  object ids). Whichever task moves the id counter (Task 5's handle, Task
  8's ids) keeps a settable test hook with the same next-id sequence, or
  repoints this recorder in the same commit.
* Tasks 8, 9, 10, 11, 12, 14, 15, 16, 17 and 19 (every task whose code
  posts an event this fixture observes): every event is observed by the
  post observer (tests/helpers/p2_surface.Events registers its spy with
  ``tests.helpers.event_posts.observe``, Ruling OVR-5), which sees every
  ``TGEventManager.AddEvent`` post, Python's and native code's, in post
  order. Native code that posts keeps its posts on that path (the C
  AddEvent), or the task repoints the spy in the same commit, with the
  vectors unmoved.


RNG: ``shuttles`` (the dock choice from the service's own seeded RNG and
the SDK AI's ``GetRandomNumber``, which this case seeds itself with
``SetRandomSeed(1701)``) and ``radiation`` (outage rolls from the driver's
own ``random.Random(1701)``) draw; ``rock_promotion``, ``sim_restore``
and ``sensor_contacts`` draw nothing. Measured: the whole file is
identical seeded 7 instead of SEED (each drawing case seeds its own
generator, apart from SEED). Task 4 keeps ``GetRandomNumber``'s own
sequence (spec §10: CPython's MT19937 and randrange); ``shuttles`` moves
then only if an engine draw joins that stream inside its scene, and is to
be re-recorded only under Mark's consent. Labels: ships, rocks, sets by name; subsystems ``<ship>/<name>``.
A moved vector is BLOCKED (spec §10): diagnose, then Mark rules; never
re-record it.
"""
from __future__ import annotations

from tests.helpers import obj_ids  # noqa: E402
import math
import random
import sys

import App
import _dauntless_host

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import p2_world as pw

FORMAT = 1
SEED = 20261121
TICK = 1.0 / 60.0
#: The radiation driver's own generator's seed (its outage rolls): fixed,
#: apart from SEED, so the seed measurement sees the global streams only.
RADIATION_SEED = 1701


# ── sensor contacts ─────────────────────────────────────────────────────────

def _sensor_contacts(mp):
    from engine.appc import sensor_contacts as sc
    w = pw.World(mp, "P2C")
    g = w.ship("Galaxy", "Galaxy")
    near = w.ship("Vorcha", "Near", (0.0, 300.0, 0.0))
    far = w.ship("Warbird", "Far", (0.0, 1500.0, 0.0))
    out = w.ship("BirdOfPrey", "Out", (0.0, 9000.0, 0.0))
    other = w.ship("Galaxy", "Other", (-200.0, 0.0, 0.0))
    w.set_player(g)
    contacts = (near, far, out, other)
    rows = []

    def answers(player):
        sen = player.GetSensorSubsystem()
        return [[ps.enc(c, w.labels)] + [ps.call(sen, m, (c,)) for m in (
            "IsObjectKnown", "IsObjectNear", "IsObjectFar")] + [
            bool(sc.shows_identity(c)),
            bool(_dauntless_host.sensor_contacts_is_pending(c))]
                for c in contacts if c is not player]

    def run(tag, n, player):
        for k in range(n):
            w.tick()
            sc.tick(player, w.now())
            events = w.take()
            if events or (k + 1) % 60 == 0:
                rows.append([tag, k + 1, events, answers(player)])

    run("passive", 360, g)
    g.GetSensorSubsystem().IdentifyObject(far)
    rows.append(["IdentifyObject far", w.take(), answers(g)])
    run("scan", 300, g)
    near.SetTranslateXYZ(0.0, 5000.0, 0.0)
    run("near moved out", 120, g)
    near.SetTranslateXYZ(0.0, 250.0, 0.0)
    run("near back", 120, g)
    w.set.RemoveObjectFromSet("Near")
    rows.append(["Near removed", w.take(), answers(g)])
    w.set.AddObjectToSet(near, "Near")
    run("Near re-added", 300, g)
    w.set_player(other)
    run("player swapped", 300, other)
    other.GetSensorSubsystem().SetConditionPercentage(0.0)
    run("sensors destroyed", 120, other)
    return rows


# ── shuttles ────────────────────────────────────────────────────────────────

def _shuttles(mp):
    from engine.core import ids
    from engine.systems import shuttle_service as ss
    from tests.helpers.fresh_world import _fresh_world
    mp.setattr(obj_ids.COUNTER, "next", 900_000_000)
    _fresh_world()
    ss.reset()
    import Systems.Starbase12.Starbase12 as sb
    import Systems.DryDock.DryDock as dd
    sb.Initialize()
    dd.Initialize()
    _dauntless_host.shuttle_set_rng(random.Random(1701))
    App.g_kSystemWrapper.SetRandomSeed(1701)
    w = pw.World(mp, None)
    home = App.g_kSetManager.GetSet("Starbase12")
    player = App.ShipClass_Create()
    home.AddObjectToSet(player, "player")
    start = home.GetObject("Player Start")
    player.SetTranslate(start.GetWorldLocation())
    player.UpdateNodeOnly()
    w.game.SetPlayer(player)
    w.labels.name(player, "player")
    for name in ("Starbase12", "DryDock"):
        w.labels.name(App.g_kSetManager.GetSet(name), name)
    rows = []
    last = {}

    def ai_names(ship):
        root = ship.GetAI() if ship is not None else None
        if root is None:
            return None
        return [n.GetName() for n in root.GetAllAIsInTree()]

    def where(ship):
        if ship is None:
            return None
        s = ship.GetContainingSet()
        return [None if s is None else s.GetName(),
                ps.call(ship, "GetWorldLocation")]

    try:
        for k in range(150 * 60):
            w.tick()
            for s in ss.roster():
                state = [s.phase.name, ai_names(s.ship)]
                if last.get(s.name) != state:
                    last[s.name] = state
                    ship = s.ship
                    st = ship.GetContainingSet() if ship is not None else None
                    rows.append(["phase", k + 1, s.name, state[0],
                                 None if st is None else st.GetName(),
                                 state[1]])
            if (k + 1) % 600 == 0:
                rows.append(["where", k + 1, [[s.name, s.phase.name,
                                               where(s.ship)]
                                              for s in ss.roster()
                                              if s.ship is not None]])
        w.take()
    finally:
        ss.reset()
    return rows


# ── sim_restore ammo ────────────────────────────────────────────────────────

def _ammo(ship):
    t = ship.GetTorpedoSystem()
    if t is None:
        return None
    return [[ps.call(t.GetAmmoType(i), "GetAmmoName"),
             ps.call(t.GetAmmoType(i), "GetAvailable")]
            for i in range(t.GetNumAmmoTypes()) if t.GetAmmoType(i)]


def _restored(ship, labels):
    return {"subsystems": [[ps.enc(s, labels), ps.call(s, "GetCondition")]
                           for s in ps.tree(ship)],
            "shields": [ps.call(ship.GetShields(), "GetCurShields", (f,))
                        for f in ps.FACES],
            "ammo": _ammo(ship)}


def _sim_restore(mp):
    from engine.quickbattle import sim_restore
    w = pw.World(mp, "P2R")
    g = w.ship("Galaxy", "Galaxy")
    rows = [["fresh", ps.enc(sim_restore.condition_of(g), w.labels)]]
    g.GetSensorSubsystem().SetConditionPercentage(0.3)
    g.GetPhaserSystem().GetChildSubsystem(2).SetConditionPercentage(0.0)
    g.GetHull().SetConditionPercentage(0.6)
    sh = g.GetShields()
    for f, v in ((0, 10.0), (3, 0.0), (5, 123.5)):
        sh.SetCurShields(f, v)
    torps = g.GetTorpedoSystem()
    for i in range(torps.GetNumAmmoTypes()):
        ammo = torps.GetAmmoType(i)
        if ammo is not None:
            ammo.SetAvailable(max(0, ammo.GetAvailable() - 3 - i))
    w.tick(2)
    cond = sim_restore.condition_of(g)
    rows.append(["damaged", ps.enc(cond, w.labels), _restored(g, w.labels)])
    fresh = w.ship("Galaxy", "Fresh", (300.0, 0.0, 0.0))
    sim_restore.apply_condition(fresh, cond)
    rows.append(["applied", _restored(fresh, w.labels), w.take()])
    w.tick(2)
    rows.append(["applied+2", _restored(fresh, w.labels), w.take()])
    v = w.ship("Vorcha", "Vorcha", (-300.0, 0.0, 0.0))
    vcond = sim_restore.condition_of(v)
    for i in range(len(vcond["ammo"])):
        vcond["ammo"][i] = None if i % 2 else 1
    sim_restore.apply_condition(v, vcond)
    rows.append(["vorcha ammo", _restored(v, w.labels), w.take()])
    return rows


# ── rock promotion ──────────────────────────────────────────────────────────

class FakeR:
    """The renderer's rock-field queries, answered from a hit list (SYSTEM
    coordinates; the viewed set's anchor is the origin)."""

    def __init__(self, hits):
        self.hits = hits
        self.pushes = []

    def far_enabled(self):
        return True

    def rockfield_query_large(self, c, radius, min_r):
        out = [h for h in self.hits
               if h["radius"] >= min_r and math.dist(h["pos"], c) <= radius]
        return sorted(out, key=lambda h: (math.dist(h["pos"], c), h["key"]))

    def rockfield_set_promoted(self, keys):
        self.pushes.append(list(keys))


def _hit(key, x, y=0.0, z=0.0, radius=4.5, rock=0):
    return {"key": key, "pos": (x, y, z), "radius": radius, "rock": rock,
            "axis": (0.0, 0.0, 1.0), "rate": 0.3, "phase": 1.0}


def _rock_promotion(mp):
    from engine.rocks import far_dials, promotion
    from tests.helpers.viewed_set import release_viewed_set, viewed_set
    far_dials.reset()
    pset = viewed_set()
    w = pw.World(mp, None)
    w.labels.name(pset, "Viewed")
    player = App.ShipClass_Create("Player")
    pset.AddObjectToSet(player, "Player")
    w.labels.name(player, "Player")
    mp.setattr("engine.rocks.far_tier.frame_for",
               lambda vs: ("Test", (0.0, 0.0, 0.0)))
    promotion.reset()
    rows = []
    r = FakeR([_hit(k, 20.0 * k, 3.0 * k, -2.0, radius=4.0 + 0.3 * k,
                    rock=k % 3) for k in range(1, 13)])

    def snap(tag, now):
        rocks = promotion.promoted()
        for key, rock in rocks.items():
            if w.labels.get(rock, False) is False:
                w.labels.name(rock, rock.GetName())
        rows.append([tag, cv.hexify(now), sorted(rocks), [
            [key, ps.call(rock, "GetName"), pw.pose(rock, w.labels),
             ps.call(rock, "IsTargetable"), ps.call(rock, "IsScannable"),
             ps.call(rock, "IsHailable"),
             ps.call(rock.GetHull(), "GetCondition"),
             ps.enc(rock.GetContainingSet(), w.labels)]
            for key, rock in sorted(rocks.items())], list(r.pushes),
            w.take()])
        del r.pushes[:]

    try:
        promotion.tick(player, pset, 0.0, r)
        snap("first", 0.0)
        promotion.tick(player, pset, 0.05, r)
        snap("rate limited", 0.05)
        rocks = promotion.promoted()
        hull = rocks[2].GetHull()
        hull.SetCondition(hull.GetMaxCondition() * 0.4)
        rocks[3].DestroySystem(rocks[3].GetHull())
        w.tick(90)
        promotion.tick(player, pset, 1.0, r)
        snap("damaged, one destroyed", 1.0)
        player.SetTranslateXYZ(-2000.0, 0.0, 0.0)
        promotion.tick(player, pset, 2.0, r)
        snap("player away", 2.0)
        player.SetTranslateXYZ(0.0, 0.0, 0.0)
        promotion.tick(player, pset, 3.0, r)
        snap("player back", 3.0)
        r.hits.append(_hit(0xBEEF, 15.0, radius=6.0))
        promotion.tick(player, pset, 4.0, r)
        snap("a nearer rock (room made)", 4.0)
        other = App.SetClass_Create()
        App.g_kSetManager.AddSet(other, "Other")
        w.labels.name(other, "Other")
        promotion.tick(player, other, 5.0, r)
        snap("another view set", 5.0)
    finally:
        promotion.reset()
        far_dials.reset()
        release_viewed_set()
    return rows


# ── radiation ───────────────────────────────────────────────────────────────

def _irradiated(mp, radiation):
    from engine.systems import frames, region_hooks, resolve
    from engine.systems.profile import Profile, ProfileRow
    s = App.SetClass_Create()
    probe = App.SetClass_Create()
    probe.SetName("Vesuvi4")
    region_hooks.mark_mapped(probe)
    m = resolve.map_of(frames.frame_of(probe).key[1])
    mp.setattr(m, "profile", Profile(rows=[ProfileRow(0.0,
                                                      radiation=radiation)]))
    s.SetName("Vesuvi4")
    region_hooks.mark_mapped(s)
    return s


def _radiation(mp):
    from engine.core import game
    before = game.Game_GetDifficulty()
    game.Game_SetDifficulty(2)
    try:
        return _radiation_run(mp)
    finally:
        game.Game_SetDifficulty(before)


def _radiation_run(mp):
    from engine.appc import effect_queue
    from engine.appc.radiation import RadiationDriver
    from engine.systems import profile
    w = pw.World(mp, None)
    s = _irradiated(mp, 1.0)
    w.labels.name(s, "Vesuvi4")
    g = w.ship("Galaxy", "Galaxy", pset=s)
    driver = RadiationDriver(profile.sample_for_object,
                             rng=random.Random(RADIATION_SEED))
    subs = {id(x): x for x in ps.tree(g)}
    rows = []
    env = App.ET_ENVIRONMENT_DAMAGE

    def run(tag, seconds, every=60):
        count = 0
        for k in range(int(seconds * 60)):
            w.tick()
            driver.update(s, TICK)
            effect_queue.boundary()
            count += sum(1 for e in w.take() if e[0] == env)
            if (k + 1) % every == 0:
                rows.append([tag, k + 1, count, [
                    ps.call(g.GetShields(), "GetCurShields", (f,))
                    for f in ps.FACES], ps.call(g.GetHull(), "GetCondition"),
                    [[ps.enc(subs.get(i), w.labels), cv.hexify(t)]
                     for i, t in driver.active_outages().items()]])
                count = 0

    run("shields up", 2)
    g.GetShields().TurnOff()
    run("shields down", 2)
    g.AddPythonFuncHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE,
                                      "MissionLib.IgnoreEvent")
    run("IgnoreEvent", 1)
    g.RemoveHandlerForInstance(App.ET_ENVIRONMENT_DAMAGE,
                               "MissionLib.IgnoreEvent")
    we = g.GetWarpEngineSubsystem()
    we.SetWarpState(App.WarpEngineSubsystem.WES_WARPING)
    run("warping", 1)
    we.SetWarpState(App.WarpEngineSubsystem.WES_NOT_WARPING)
    g.GetShields().TurnOn()
    g.GetHull().SetConditionPercentage(1.0)
    run("long", 90, every=300)
    return rows


SMALL_CASES = {"sensor_contacts": _sensor_contacts, "shuttles": _shuttles,
               "sim_restore": _sim_restore,
               "rock_promotion": _rock_promotion, "radiation": _radiation}

FIXTURES = {"p2_small_systems_vectors.json.gz": SMALL_CASES}


def run(mp, case):
    ps.seed(SEED)
    try:
        return case(mp)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        from engine.core.game import _set_current_game
        _set_current_game(None)


def check_p2_small_systems(doc):
    cases = doc["cases"]
    ident = App.ET_SENSORS_SHIP_IDENTIFIED
    assert any(e[0] == ident for r in cases["sensor_contacts"]
               if len(r) > 3 for e in r[2]), "nothing identified"
    phases = {r[3] for r in cases["shuttles"] if r[0] == "phase"}
    assert {"UNDOCKING", "DEPARTING"} <= phases, phases
    assert cases["sim_restore"][1][1] != cases["sim_restore"][0][1]
    first = cases["rock_promotion"][0]
    assert len(first[2]) == 8, first[2]
    rad = cases["radiation"]
    assert any(r[5] for r in rad), "no radiation outage"
    assert any(r[2] for r in rad), "no environment event"


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_b.py",
                             ",".join(FIXTURES), sys.argv[1:]))
