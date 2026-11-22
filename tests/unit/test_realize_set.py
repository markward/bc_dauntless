import pytest

import App
from engine.appc.sets import SetClass_Create


class _FakeRenderer:
    def __init__(self):
        self._next = 1
        self.live = set()
        self.atmospheres = []

    def load_model(self, path, search, texture_replacements=None, decals=None,
                   scale=1.0, geosphere=False):
        return 100

    def model_aabb(self, h):
        return ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))

    def create_instance(self, h):
        iid = self._next
        self._next += 1
        self.live.add(iid)
        return iid

    def destroy_instance(self, iid):
        self.live.discard(iid)

    def set_world_transform(self, iid, m):
        pass

    def set_rim_eligible(self, iid, b):
        pass

    def set_rim_strength(self, iid, s):
        pass

    def set_surface_rock(self, iid, rock):
        pass

    def set_instance_atmosphere(self, iid, params):
        self.atmospheres.append((iid, params))

    def set_instance_surface(self, iid, params):
        pass


def test_realize_then_teardown(monkeypatch):
    from engine import host_loop as hl
    # Force a NIF path so the ship is realizable without real assets.
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    ship = App.ShipClass_Create()
    ship.SetName("rock")
    s.AddObjectToSet(ship, "rock")

    hl.realize_set_objects(sess, s, r)
    assert ship in sess.ship_instances and len(r.live) == 1
    # idempotent
    hl.realize_set_objects(sess, s, r)
    assert len(r.live) == 1

    hl.teardown_set_objects(sess, s, r)
    assert ship not in sess.ship_instances and len(r.live) == 0


def test_rerealize_after_departure_uses_the_current_radius(monkeypatch):
    """Warping back into a set you left: departure tore its instances down,
    arrival re-realizes them. planet_natural_scale is cached per realize, so
    the re-realized planet must be scaled from its CURRENT radius -- the map's
    -- never a stale one. The failure this guards is a body DRAWN at one
    radius and TARGETED at another."""
    from engine import host_loop as hl
    monkeypatch.setattr(hl, "_planet_nif_path", lambda planet, **k: "fake.nif")
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    planet = App.Planet_Create(90.0, "data/models/environment/RedPlanet.nif")
    s.AddObjectToSet(planet, "Ona 1")

    hl.realize_set_objects(sess, s, r)
    scale_at_90 = sess.planet_natural_scale[planet]
    first_iid = sess.planet_instances[planet]
    assert any(iid == first_iid for iid, _params in r.atmospheres)
    hl.teardown_set_objects(sess, s, r)
    assert planet not in sess.planet_instances

    planet.SetRadius(1800.0)
    hl.realize_set_objects(sess, s, r)
    assert sess.planet_natural_scale[planet] == pytest.approx(20.0 * scale_at_90)


def test_scaled_planet_natural_scale_uses_the_base_radius(monkeypatch):
    """Realise reads the BASE radius: with GetRadius() simulated as base x
    scale, a planet scaled 2x must still get 90 / sphere, not 180 / sphere."""
    from engine import host_loop as hl
    from engine.appc.objects import ObjectClass
    monkeypatch.setattr(hl, "_planet_nif_path", lambda planet, **k: "fake.nif")
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    ref = App.Planet_Create(90.0, "data/models/environment/RedPlanet.nif")
    s.AddObjectToSet(ref, "Ref 1")
    sess0 = hl.MissionSession(mission_name="t")
    hl.realize_set_objects(sess0, s, _FakeRenderer())
    expected = sess0.planet_natural_scale[ref]

    s2 = SetClass_Create()
    App.g_kSetManager.AddSet(s2, "S2")
    planet = App.Planet_Create(90.0, "data/models/environment/RedPlanet.nif")
    planet.SetScale(2.0)
    s2.AddObjectToSet(planet, "Ona 1")
    monkeypatch.setattr(ObjectClass, "GetRadius",
                        lambda self: self.GetBaseRadius() * self.GetScale())
    sess = hl.MissionSession(mission_name="t")
    hl.realize_set_objects(sess, s2, _FakeRenderer())
    assert sess.planet_natural_scale[planet] == pytest.approx(expected)


def test_teardown_set_objects_leaves_another_sets_live_atmosphere_entries(monkeypatch):
    """Fix round 1 finding 1: the warp spine realizes the DESTINATION set
    before tearing down the SOURCE set, so teardown_set_objects must only
    drop ITS OWN set's live-registry entries (clear_live_for_set), never the
    whole registry (clear_live)."""
    from engine import host_loop as hl
    from engine.planets import atmosphere as atmo
    monkeypatch.setattr(hl, "_planet_nif_path", lambda planet, **k: "fake.nif")
    atmo.clear_live()
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()

    set_a = SetClass_Create()
    App.g_kSetManager.AddSet(set_a, "SetA")
    planet_a = App.Planet_Create(90.0, "data/models/environment/RedPlanet.nif")
    set_a.AddObjectToSet(planet_a, "Ona 1")

    set_b = SetClass_Create()
    App.g_kSetManager.AddSet(set_b, "SetB")
    planet_b = App.Planet_Create(90.0, "data/models/environment/RedPlanet.nif")
    set_b.AddObjectToSet(planet_b, "Ona 2")

    hl.realize_set_objects(sess, set_a, r)
    hl.realize_set_objects(sess, set_b, r)
    assert {lp.set_name for lp in atmo.live()} == {"SetA", "SetB"}

    hl.teardown_set_objects(sess, set_a, r)

    remaining = {lp.set_name for lp in atmo.live()}
    assert remaining == {"SetB"}, (
        "teardown_set_objects wiped another set's live atmosphere entries")


# ── live atmosphere registry vs instance destruction (final-review fix 4) ──


def _celestial_body(region="Region1", name="Albirea 3"):
    from engine.systems.celestial import CelestialBody
    return CelestialBody(key=("Albirea", region, name), name=name,
                         model="data/models/environment/PinkGasPlanet.nif",
                         radius_gu=100.0, position=(0.0, 0.0, 0.0))


def _drive_celestial(monkeypatch, drawn):
    """Point _reconcile_celestial_instances at a mutable draw list."""
    from engine import host_loop as hl
    from engine.systems import celestial
    monkeypatch.setattr(hl, "_planet_model_path", lambda rel, **k: f"/fake/{rel}")
    monkeypatch.setattr(hl._frames, "viewing_set", lambda: "VIEW")
    monkeypatch.setattr(celestial, "draw_list", lambda view: tuple(drawn))


def test_reconcile_removing_a_body_forgets_its_live_entry(monkeypatch):
    from engine import host_loop as hl
    from engine.planets import atmosphere as atmo
    atmo.clear_live()
    drawn = [_celestial_body()]
    _drive_celestial(monkeypatch, drawn)
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()

    hl._reconcile_celestial_instances(sess, r)
    (lp,) = atmo.live()
    assert lp.source == "celestial"

    drawn.clear()
    hl._reconcile_celestial_instances(sess, r)
    assert atmo.live() == (), "a destroyed map body left a stale live entry"


def test_teardown_set_objects_keeps_that_regions_celestial_entries(monkeypatch):
    """A map body's live entry carries its REGION as set_name; tearing down
    that region's set (warp spine) must not drop a body the celestial pass
    is still drawing."""
    from engine import host_loop as hl
    from engine.planets import atmosphere as atmo
    atmo.clear_live()
    _drive_celestial(monkeypatch, [_celestial_body(region="Region1")])
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()
    hl._reconcile_celestial_instances(sess, r)
    assert [lp.set_name for lp in atmo.live()] == ["Region1"]

    region = SetClass_Create()
    App.g_kSetManager.AddSet(region, "Region1")
    hl.teardown_set_objects(sess, region, r)

    assert [lp.source for lp in atmo.live()] == ["celestial"]


def test_teardown_set_objects_forgets_each_destroyed_planet(monkeypatch):
    from engine import host_loop as hl
    from engine.planets import atmosphere as atmo
    monkeypatch.setattr(hl, "_planet_nif_path", lambda planet, **k: "x/PinkGasPlanet.nif")
    atmo.clear_live()
    forgotten = []
    real_forget = atmo.forget_live
    monkeypatch.setattr(atmo, "forget_live",
                        lambda iid: (forgotten.append(iid), real_forget(iid)))
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    planet = App.Planet_Create(90.0, "data/models/environment/PinkGasPlanet.nif")
    s.AddObjectToSet(planet, "Albirea 3")
    hl.realize_set_objects(sess, s, r)
    iid = sess.planet_instances[planet]

    hl.teardown_set_objects(sess, s, r)
    assert forgotten == [iid]
    assert atmo.live() == ()


def test_realize_marks_rock_surface_rock_true(monkeypatch):
    """set_surface_rock is called for a genus-3 rock (rock-class spec §2); a
    normal ship must never receive the call."""
    from tests.unit.test_rock_class import _make
    from engine import host_loop as hl

    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")

    class _Recording(_FakeRenderer):
        def __init__(self):
            super().__init__()
            self.surface_rock_calls = []

        def set_surface_rock(self, iid, rock):
            self.surface_rock_calls.append((iid, rock))

    sess = hl.MissionSession(mission_name="t")
    r = _Recording()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")

    rock = _make(App.GENUS_ASTEROID)
    normal_ship = App.ShipClass_Create()
    normal_ship.SetName("normal")
    s.AddObjectToSet(rock, "rock")
    s.AddObjectToSet(normal_ship, "normal")

    hl.realize_set_objects(sess, s, r)

    rock_iid = sess.ship_instances[rock]
    normal_iid = sess.ship_instances[normal_ship]
    assert (rock_iid, True) in r.surface_rock_calls
    assert not any(iid == normal_iid for iid, _ in r.surface_rock_calls)


def test_script_less_rock_realises_its_catalogue_fragment(monkeypatch):
    """A RockClass_Create rock has no ship script, so _ship_nif_path finds no
    model for it; realize_set_objects must load its catalogue fragment
    (rock_model_override) and create an instance of that model instead of
    skipping it."""
    from engine import host_loop as hl
    from engine.rocks.rock import RockClass_Create, rock_model_override
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: None)

    class _Recording(_FakeRenderer):
        def __init__(self):
            super().__init__()
            self.handles = {}
            self.instanced = []

        def load_model(self, path, search, texture_replacements=None, decals=None, **kw):
            h = 200 + len(self.handles)
            self.handles[h] = (path, kw)
            return h

        def create_instance(self, h):
            self.instanced.append(self.handles[h])
            return super().create_instance(h)

    sess = hl.MissionSession(mission_name="t")
    r = _Recording()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    rock = RockClass_Create(1.5, seed="Asteroid 1-1", name="Asteroid 1-1")
    s.AddObjectToSet(rock, "Asteroid 1-1")

    hl.realize_set_objects(sess, s, r)

    frag_path, frag_scale = rock_model_override(rock)
    assert rock in sess.ship_instances
    assert r.instanced == [(frag_path, {"scale": frag_scale})]
    assert frag_path.endswith("lod0.gltf") and frag_scale != 1.0
    assert rock.GetRadius() == 1.5


def test_script_less_rock_realises_in_mission_loader_session(monkeypatch):
    """Seam 2 (_MissionLoader._realize_session, the mission-load path) takes
    the same rock_model_override branch as realize_set_objects."""
    from engine import host_loop as hl
    from engine.rocks.rock import RockClass_Create, rock_model_override
    rock = RockClass_Create(1.5, seed="Asteroid 1-1", name="Asteroid 1-1")
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: None)
    monkeypatch.setattr(hl, "_iter_active_ships", lambda **k: [rock])
    monkeypatch.setattr(hl, "_iter_active_planets", lambda **k: [], raising=False)

    loaded = []

    class _Recording(_FakeRenderer):
        def load_model(self, path, search, texture_replacements=None, decals=None, **kw):
            loaded.append(path)
            return 100

    controller = hl.HostController()
    controller.renderer = _Recording()
    controller.loader = hl._MissionLoader(controller, verbose=False)
    sess = controller.loader._realize_session(hl.MissionSession(mission_name="t"))

    assert rock in sess.ship_instances
    assert loaded == [rock_model_override(rock)[0]]


# ── running lights at spawn (running-lights final review I4 / M5) ──────────


class _LightRecorder(_FakeRenderer):
    def __init__(self):
        super().__init__()
        self.running_lights = []

    def set_running_lights(self, iid, lights, phase):
        self.running_lights.append((iid, list(lights), phase))


def _lit_ship(name="Lit"):
    from engine.appc.math import TGPoint3
    ship = App.ShipClass_Create()
    ship.SetName(name)
    p = App.BlinkingLightProperty_Create("Dorsal For Blinker")
    pt = TGPoint3()
    pt.SetXYZ(0.0, 1.69, 0.044)
    p.SetPosition(pt)
    ship.GetPropertySet().AddToSet("Scene Root", p)
    return ship


def test_realize_set_objects_registers_a_ships_running_lights(monkeypatch):
    """Site 1: realize_set_objects' call is wrapped in log_swallowed, so only
    a test through it can see the call going missing."""
    from engine import host_loop as hl
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")
    sess = hl.MissionSession(mission_name="t")
    r = _LightRecorder()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    ship = _lit_ship()
    s.AddObjectToSet(ship, "Lit")

    hl.realize_set_objects(sess, s, r)

    iid = sess.ship_instances[ship]
    assert [c[0] for c in r.running_lights] == [iid]
    assert len(r.running_lights[0][1]) == 1
    assert iid in sess.ship_running_lights
    assert iid in sess.ship_running_light_specs


def test_realize_session_registers_a_ships_running_lights(monkeypatch):
    """Site 2: _MissionLoader._realize_session (mission load / QuickBattle
    boot) -- the harness of test_script_less_rock_realises_in_mission_loader_
    session."""
    from engine import host_loop as hl
    ship = _lit_ship()
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")
    monkeypatch.setattr(hl, "_iter_active_ships", lambda **k: [ship])
    monkeypatch.setattr(hl, "_iter_active_planets", lambda **k: [], raising=False)

    controller = hl.HostController()
    controller.renderer = _LightRecorder()
    controller.loader = hl._MissionLoader(controller, verbose=False)
    sess = controller.loader._realize_session(hl.MissionSession(mission_name="t"))

    iid = sess.ship_instances[ship]
    assert [c[0] for c in controller.renderer.running_lights] == [iid]
    assert iid in sess.ship_running_lights
    assert iid in sess.ship_running_light_specs


def test_teardown_set_objects_forgets_running_lights_and_emitters(monkeypatch):
    """The set-to-set warp teardown destroys the instance, so its per-iid
    running-light and emitter-light entries must go too (a recycled iid
    must not inherit them)."""
    from engine import host_loop as hl
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")
    sess = hl.MissionSession(mission_name="t")
    r = _LightRecorder()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "S")
    ship = _lit_ship()
    s.AddObjectToSet(ship, "Lit")
    hl.realize_set_objects(sess, s, r)
    iid = sess.ship_instances[ship]
    sess.ship_emitters[iid] = ["premise: an emitter cache entry"]
    assert iid in sess.ship_running_lights
    assert iid in sess.ship_running_light_specs

    hl.teardown_set_objects(sess, s, r)

    assert iid not in sess.ship_running_lights
    assert iid not in sess.ship_running_light_specs
    assert iid not in sess.ship_emitters
