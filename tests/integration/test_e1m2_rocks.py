import App
import pytest
from engine import host_loop
from engine.core.loop import GameLoop
from tests.integration.test_sdk_bridge_load import _fresh_world

E1M2_MODULE = "Maelstrom.Episode1.E1M2.E1M2"


def _init_e1m2():
    _fresh_world()
    mission, episode, game, mod = host_loop._init_mission(E1M2_MODULE)
    return mod


def test_moving_asteroids_are_rocks_and_actually_move():
    from engine.rocks.rock import is_rock
    mod = _init_e1m2()
    pSet = App.g_kSetManager.GetSet("Vesuvi6")
    mod.CreateMovingAsteroids()
    names = sorted(mod.g_dAsteroidInfo.keys())
    rocks = [App.ShipClass_GetObject(pSet, n) for n in names]
    assert all(r is not None and is_rock(r) for r in rocks)
    start = [r.GetWorldLocation() for r in rocks]
    speeds = [r.GetVelocityTG().Length() for r in rocks]
    GameLoop().advance(120)            # 2 s of game time
    for r, p0, v in zip(rocks, start, speeds):
        p1 = r.GetWorldLocation()
        moved = ((p1.x - p0.x) ** 2 + (p1.y - p0.y) ** 2 + (p1.z - p0.z) ** 2) ** 0.5
        assert abs(moved - 2.0 * v) < 0.05 * v + 1e-3


def test_destroying_every_debris_rock_sets_debris_cleared():
    """E1M2.ObjectDestroyed (E1M2.py:1257) ShipClass_Casts the destroyed
    object; when the last debris rock is destroyed it sets g_bDebrisCleared.
    Destroy every debris rock through the real damage path."""
    mod = _init_e1m2()
    names = list(mod.g_lDebrisNames)
    assert names
    for n in names:
        obj = None
        for pSet in App.g_kSetManager._sets.values():
            obj = pSet.GetObject(n) or obj
        assert obj is not None
        obj.DamageSystem(obj.GetHull(), 1e9)
    GameLoop().advance(60)             # past kRockDeathLife; events dispatch
    assert mod.g_bDebrisCleared


class _Owner:
    def CallNextHandler(self, e):
        pass


def _haven_and_first_rock(mod):
    pSet = App.g_kSetManager.GetSet("Vesuvi6")
    mod.CreateMovingAsteroids()
    name = sorted(mod.g_dAsteroidInfo.keys())[0]
    return (App.Planet_GetObject(pSet, "Haven"),
            App.ShipClass_GetObject(pSet, name), name)


def test_planet_collision_handler_counts_a_rock(monkeypatch):
    """E1M2.PlanetCollision (E1M2.py:1308) ShipClass_Casts the destination:
    a rock must pass that cast for the asteroid-hit-Haven beat to count."""
    mod = _init_e1m2()
    haven, rock, name = _haven_and_first_rock(mod)
    assert haven is not None and rock is not None
    hit = []
    monkeypatch.setattr(mod, "AsteroidHitPlanet", lambda: hit.append(1))
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_PLANET_COLLISION)
    evt.SetSource(haven)
    evt.SetDestination(rock)
    mod.PlanetCollision(_Owner(), evt)
    assert hit == [1]
    assert name not in mod.g_dAsteroidInfo


def test_moving_asteroid_hitting_haven_counts(monkeypatch):
    """The whole beat through the real collision path: a moving asteroid
    driven into Haven reaches E1M2.PlanetCollision -> AsteroidHitPlanet.

    The contact is also lethal to the rock (it dies and breaks up), so it must
    count ONCE, as a planet hit: ET_PLANET_COLLISION is posted before the
    impact damage, and ObjectDestroyed then finds the name already gone."""
    from engine.appc import collisions
    mod = _init_e1m2()
    haven, rock, name = _haven_and_first_rock(mod)
    # Live, host realise sets GetRadius from the mesh; headless nothing does,
    # and a zero-radius object is not collidable at all.
    rock.SetRadius(1.0)
    hit, killed = [], []
    monkeypatch.setattr(mod, "AsteroidHitPlanet", lambda: hit.append(1))
    monkeypatch.setattr(mod, "AsteroidDestroyed", lambda: killed.append(1))
    hp = haven.GetWorldLocation()
    # Just outside the effective boundary (bounding spheres x the scale).
    r = (haven.GetRadius() + rock.GetRadius()) * collisions.COLLISION_RADIUS_SCALE
    rock.SetTranslateXYZ(hp.x + r + 0.5, hp.y, hp.z)
    rock.SetVelocity(App.TGPoint3(-5.0, 0.0, 0.0))
    before = len(mod.g_dAsteroidInfo)
    loop = GameLoop()
    for _ in range(60):
        loop.tick()
        collisions.tick_collisions(1.0 / 60.0)
    assert hit == [1]
    assert killed == []
    assert len(mod.g_dAsteroidInfo) == before - 1
    assert name not in mod.g_dAsteroidInfo
    assert rock.IsDying() or rock.IsDead()       # the contact was lethal


def test_moving_asteroid_striking_the_facility_counts_as_a_station_hit(monkeypatch):
    """A group-"e" asteroid driven into the Facility reaches
    E1M2.ObjectCollision -> AsteroidHitStation, through the real collision
    path. The strike is lethal (Asteroid 9e: ~14,500 impact damage against
    3,000 HP), so ET_OBJECT_COLLISION must be posted before the damage, or the
    ET_OBJECT_EXPLODING handler runs first and the beat never fires.

    The asteroid is ALSO counted once by ObjectDestroyed, and must be:
    AsteroidHitStation (E1M2.py:3227) never removes the name from
    g_dAsteroidInfo, and CheckAllDone (E1M2.py:3478) needs
    g_iAsteroidsDestroyed + g_iNumberAsteroidsHit == 5, so an asteroid that
    struck the station and was not counted would leave the mission unwinnable.
    What the ordering fixes is that the station hit is seen FIRST.

    Out of scope: whether the Facility's own scripted SetVelocity toward the
    planet actually moves it (it does, via kernel M's drift step -- see
    test_e1m2_station_drift.py) -- this test only checks the event beats."""
    from engine.appc import collisions
    mod = _init_e1m2()
    pSet = App.g_kSetManager.GetSet("Vesuvi6")
    mod.CreateMovingAsteroids()
    name = "Asteroid 9e"
    assert mod.g_dAsteroidInfo[name][1] == "e"       # ASTER_GROUP
    fac = App.ShipClass_GetObject(pSet, "Facility")
    rock = App.ShipClass_GetObject(pSet, name)
    # Headless nothing realises a mesh radius (see the Haven test).
    fac.SetRadius(3.0)
    rock.SetRadius(0.744)
    beats = []
    monkeypatch.setattr(mod, "AsteroidHitStation", lambda: beats.append("station"))
    monkeypatch.setattr(mod, "AsteroidDestroyed", lambda: beats.append("destroyed"))
    fp = fac.GetWorldLocation()
    # Clear of the widest boundary any radius rule gives (GetRadius() is already base x scale), so
    # the rock is approaching, not born overlapping.
    r = fac.GetRadius() + rock.GetRadius()
    rock.SetTranslateXYZ(fp.x + r + 0.3, fp.y, fp.z)
    rock.SetVelocity(App.TGPoint3(-6.6, 0.0, 0.0))
    loop = GameLoop()
    for _ in range(90):
        loop.tick()
        collisions.tick_collisions(1.0 / 60.0)
    assert rock.IsDying() or rock.IsDead()       # the contact was lethal
    assert beats == ["station", "destroyed"]
    assert name not in mod.g_dAsteroidInfo


def test_asteroid_killed_against_haven_does_not_cascade():
    """A moving asteroid driven into Haven dies on contact and breaks up.
    Its pieces are born inside Haven's boundary; before the fix they kept the
    parent's inward velocity and were not ghosted against Haven, so every
    piece's next contact was lethal too (probe: 87 rocks in 2 s, 230
    ET_PLANET_COLLISIONs). Within 2 s of the strike there must be only the
    parent and its first-generation pieces -- no "-1-1" names."""
    from engine.appc import collisions
    from tests.helpers.rosters import iter_rocks
    from engine.rocks import breakup
    mod = _init_e1m2()
    haven, rock, name = _haven_and_first_rock(mod)
    rock.SetRadius(1.0)                 # headless: no mesh radius (see above)
    hp = haven.GetWorldLocation()
    # Haven is 1800 GU: start at the narrowest boundary any radius rule
    # gives (0.8 x the raw sum), which is at or inside contact under all of
    # them; the loop below waits for the strike either way.
    r = (haven.GetRadius() + rock.GetRadius()) * collisions.COLLISION_RADIUS_SCALE
    rock.SetTranslateXYZ(hp.x + r + 0.5, hp.y, hp.z)
    rock.SetVelocity(App.TGPoint3(-6.0, 0.0, 0.0))
    strikes = []
    real = collisions._emit_planet_collision

    def spy(a, b):
        strikes.append(1)
        real(a, b)

    collisions._emit_planet_collision = spy
    try:
        loop = GameLoop()
        for _ in range(600):            # until the strike
            loop.tick()
            collisions.tick_collisions(1.0 / 60.0)
            if strikes:
                break
        assert strikes, "the asteroid never reached Haven"
        from engine.appc import effect_queue
        effect_queue.boundary()             # the death check's boundary (M5)
        assert rock.IsDying() or rock.IsDead()
        seen = set()
        for _ in range(120):            # 2 s after it
            loop.tick()
            collisions.tick_collisions(1.0 / 60.0)
            seen.update(x.GetName() for x in iter_rocks()
                        if x.GetName().startswith(name))
    finally:
        collisions._emit_planet_collision = real
    pieces = seen - {name}
    assert 1 <= len(pieces) <= 1 + breakup.kSmallMaxCount    # remnant + smalls
    assert all(p.count("-") == 1 for p in pieces), sorted(pieces)
    assert len(strikes) == 1


@pytest.mark.parametrize("ghosted", [True, False],
                         ids=["ghosted", "unghosted-twin"])
def test_isolated_rock_breakup_does_not_grind_its_siblings(monkeypatch,
                                                           ghosted):
    """Scenario A of the 2026-10-01 cascade probe: E1M2's largest moving
    asteroid, alone in space, destroyed outright. Its pieces are born
    overlapping and drift apart over 1-8 s; with a fixed 1 s ghost every
    still-overlapping sibling pair ground every frame afterwards (3,520
    float-noise hit-VFX spawns in 10 s, live: every render frame). Ghosted
    until separated, there must be no sibling grind at all and no death
    beyond the parent.

    kGrindMinDamageRate is pinned to 0 so this guards the ghosting ALONE:
    the grind-rate cutoff would otherwise hide those noise grinds too.

    The grind is the native collision stop's (collision_stops.cc), which
    never calls the Python hit_vfx.spawn (nor any Python grind body: T20
    slice 20-J deleted the Python pair loop), so
    the live signal is the native step's own GRIND count
    (native_collisions.counts()["grinds"]; nothing else is within reach of
    the pieces). The unghosted twin (the ghosting a no-op) must grind
    (checkpoint A sweep A4, CPA-11)."""
    import _dauntless_host as _h
    from engine.appc import collisions
    from engine.appc.ship_iter import iter_ships
    from engine.rocks import death
    from engine.systems import frames
    mod = _init_e1m2()
    pSet = App.g_kSetManager.GetSet("Vesuvi6")
    mod.CreateMovingAsteroids()
    rocks = [App.ShipClass_GetObject(pSet, n) for n in mod.g_dAsteroidInfo]
    for s in iter_ships():              # host realise: hull radius when unset
        if s.GetRadius() <= 0.0 and s.GetHull() is not None:
            s.SetRadius(s.GetHull().GetRadius())
    rocks.sort(key=lambda r: -r.GetScale())
    target = rocks[0]
    p0 = target.GetWorldLocation()      # isolate it: everything else far off
    target.SetTranslateXYZ(p0.x, p0.y, p0.z + 3000.0)
    for i, r in enumerate(rocks[1:]):
        q = r.GetWorldLocation()
        r.SetTranslateXYZ(q.x, q.y, q.z - 3000.0 - 50 * i)
    tl = target.GetWorldLocation()
    player = App.Game_GetCurrentGame().GetPlayer()
    if player is not None:
        player.SetTranslateXYZ(tl.x + 500, tl.y, tl.z)
        player.SetVelocity(App.TGPoint3(0, 0, 0))

    # Every rock death that breaks up: the break-up observer (T20 slice
    # 20-R0, rocks_native.h THE ROCK-DEATH OBSERVERS) records it, then runs
    # the break-up. begin() reaches it once per death (a re-begin of a
    # dying or dead rock returns first), and every rock here sits in a set.
    deaths = []

    def breakup(rock, pSet, name, killer, body):
        deaths.append(name)
        return body(rock, pSet, name, killer)

    # The native step reads its constants from the table pushed at import
    # (Stage 11+12 Task C1): a patched constant is pushed after the patch,
    # and the module's value pushed back after the run.
    from engine.appc import native_collisions
    real_rate = collisions.kGrindMinDamageRate
    monkeypatch.setattr(collisions, "kGrindMinDamageRate", 0.0)
    native_collisions.push_constants()
    from tests.helpers import rock_breakup_seam
    rock_breakup_seam.install_breakup(monkeypatch, breakup)
    if not ghosted:
        rock_breakup_seam.ghost(monkeypatch, lambda objs: None)
    grinds0 = native_collisions.counts()["grinds"]
    python0 = native_collisions.counts()["python_frames"]
    native0 = native_collisions.counts()["native_frames"]
    target.DamageSystem(target.GetHull(), 1e9)
    loop = GameLoop()
    dt = 1.0 / 60.0
    try:
        for _ in range(600):                # 10 s
            loop.tick()
            # The chunks' frame (native since Stage 11+12 Task C2): the
            # viewed set pushed, then the tick.
            _h.frame_view_set(frames.viewing_set())
            _h.chunks_tick(dt)
            collisions.tick_collisions(dt)
            death.drain_death_vfx()
    finally:
        collisions.kGrindMinDamageRate = real_rate
        native_collisions.push_constants()
    grinds = native_collisions.counts()["grinds"] - grinds0
    # Every frame of the run was a native one: a frame that fell back to
    # Python grinds without counting, so "0 grinds" would say nothing.
    assert native_collisions.counts()["python_frames"] - python0 == 0
    assert native_collisions.counts()["native_frames"] - native0 == 600
    if not ghosted:
        assert grinds > 0          # the twin: the signal is live
        return
    assert deaths == [target.GetName()]
    assert grinds == 0


def test_largest_asteroid_breaks_into_one_target_small_rocks_and_debris():
    """Remnant + capped small rocks (live test 2026-10-01, third): E1M2's
    largest moving asteroid breaks into one remnant -- the only target, when
    built at >= 2 GU -- at most 12 untargetable small rocks (the >= 1 GU
    ones as rocks, the rest debris minors in its free cloud)."""
    from engine.appc.ship_iter import iter_ships
    from tests.helpers.rosters import iter_rocks
    import zlib
    from engine.rocks import breakup, minors
    from engine.rocks import minor_dials as md
    from engine.rocks.rock import effective_radius
    mod = _init_e1m2()
    pSet = App.g_kSetManager.GetSet("Vesuvi6")
    mod.CreateMovingAsteroids()
    for s in iter_ships():              # host realise: hull radius when unset
        if s.GetRadius() <= 0.0 and s.GetHull() is not None:
            s.SetRadius(s.GetHull().GetRadius())
    rocks = [App.ShipClass_GetObject(pSet, n) for n in mod.g_dAsteroidInfo]
    target = max(rocks, key=lambda r: r.GetScale())
    name = target.GetName()
    assert target.IsTargetable()
    minors._pending_free.clear()
    target.DamageSystem(target.GetHull(), 1e9)
    from engine.appc import effect_queue
    effect_queue.boundary()                 # the death check's boundary (M5)
    remnant_name = name + " - Remnant"
    remnant = next((x for x in iter_rocks() if x.GetName() == remnant_name),
                   None)
    assert remnant is not None
    smalls = sorted((x for x in iter_rocks()
                     if x.GetName().startswith(name + "-")),
                    key=lambda x: int(x.GetName().rsplit("-", 1)[1]))
    targetable = [x for x in [remnant] + smalls if x.IsTargetable()]
    assert [x.GetName() for x in targetable] == [remnant_name]
    assert remnant.GetRadius() >= breakup.kTargetableMinRadiusGU
    [cloud] = minors._pending_free
    assert cloud.rock_name == name
    gravel = {zlib.crc32(("%s#g%d" % (name, j)).encode("utf-8"))
              for j in range(int(round(md.get("debris_gravel_per_gu")
                                       * effective_radius(target))))}
    chunk_debris = [d for d in cloud.debris if d["seed"] not in gravel]
    n_chunk = sum(1 for p in breakup.plan(name, effective_radius(target))
                  if p.tier == "chunk")
    assert len(chunk_debris) == n_chunk
    assert len(smalls) + len(chunk_debris) <= breakup.kSmallMaxCount
    assert all(breakup.kMajorMinRadiusGU <= m.GetRadius()
               <= breakup.kSmallRadiusMaxGU for m in smalls)
    assert 1 <= len(cloud.debris) <= md.get("max_debris_per_death")


def test_destroying_an_e1m2_debris_rock_leaves_a_free_cloud_and_zero_rock_chunks():
    """Minor-rocks spec §4: a debris rock's breakup debris is a free minor
    cloud registered with engine.rocks.minors -- no debris_chunk body is
    made for it any more."""
    from engine.appc import debris_chunk
    from engine.rocks import minors
    mod = _init_e1m2()
    name = list(mod.g_lDebrisNames)[0]
    obj, home = None, None
    for pSet in App.g_kSetManager._sets.values():
        if pSet.GetObject(name) is not None:
            obj, home = pSet.GetObject(name), pSet
    assert obj is not None
    minors._pending_free.clear()
    live_before = debris_chunk.live()
    obj.DamageSystem(obj.GetHull(), 1e9)
    GameLoop().advance(60)
    assert debris_chunk.live() == live_before
    clouds = [s for s in minors._pending_free if s.rock_name == name]
    assert len(clouds) == 1
    assert clouds[0].pSet is home
