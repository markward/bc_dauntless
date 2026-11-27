import App
from engine.appc.combat import shields_block


def test_rock_class_create_derives_stats_from_size():
    from engine.rocks.rock import RockClass_Create, is_rock
    r = RockClass_Create(1.6, family="icy", seed="x", name="Asteroid 9-1")
    assert is_rock(r)
    assert r.GetName() == "Asteroid 9-1"
    assert r.GetGenus() == App.GENUS_ASTEROID
    assert r.GetRadius() == 1.6
    assert abs(r.GetHull().GetMaxCondition() - 10000.0) < 1e-6
    assert r.GetHull().GetCondition() == r.GetHull().GetMaxCondition()
    assert r.GetHull().IsCritical()
    assert abs(r.GetMass() - 3200.0) < 1e-6
    assert shields_block(r) is False
    from tests.helpers import rock_members
    assert rock_members.family(r) == "icy"


def test_rock_class_create_explicit_hull_and_mass_win():
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(1.6, hull=123.0, mass=7.0, name="p")
    assert r.GetHull().GetMaxCondition() == 123.0
    assert r.GetMass() == 7.0


def test_the_rocks_hull_is_written_by_the_exported_slot_constant():
    """rock.py names the hull slot by the C constant, never a number."""
    import ast
    import inspect
    from engine.rocks import rock
    calls = [n for n in ast.walk(ast.parse(inspect.getsource(rock)))
             if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute)
             and n.func.attr == "ship_set_slot"]
    assert [ast.unparse(c.args[1]) for c in calls] == ["_h.SHIP_SLOT_HULL"]


def test_rock_model_override_is_a_catalogue_fragment():
    from engine.rocks.rock import RockClass_Create, rock_model_override
    r = RockClass_Create(1.2, family="silicate", seed="abc", name="p")
    path, scale = rock_model_override(r)
    assert "/fragments/silicate_" in path.replace("\\", "/")
    assert path.endswith("lod0.gltf")
    # Renders at r GU: glTF metres * (1/1.75) MU * scale * BC_MODEL_SCALE (0.01).
    from engine.rocks import catalogue
    rock = next(r for r in catalogue.load()
                if path.replace("\\", "/").endswith(r.lod_paths[0]))
    assert abs(scale - 1.2 * 175.0 / rock.bound_radius_m) < 1e-9
    assert abs(rock.bound_radius_m / 1.75 * scale * 0.01 - 1.2) < 1e-9


def test_model_override_survives_catalogue_toggle_off():
    from engine.rocks import catalogue
    from engine.rocks.rock import RockClass_Create, rock_model_override
    catalogue.set_enabled(False)
    r = RockClass_Create(1.2, seed="abc", name="p")
    assert rock_model_override(r) is not None


def test_same_seed_same_model():
    from engine.rocks.rock import RockClass_Create, rock_model_override
    a = RockClass_Create(1.2, seed="Asteroid 5-1", name="a")
    b = RockClass_Create(1.2, seed="Asteroid 5-1", name="b")
    assert rock_model_override(a) == rock_model_override(b)


def test_damageable_object_create_asteroid_is_a_rock():
    import ships.Asteroid
    ships.Asteroid.LoadModel()
    obj = App.DamageableObject_Create("Asteroid")
    from engine.rocks.rock import is_rock, rock_model_override
    assert is_rock(obj)
    obj.SetMass(400.0)
    obj.SetScale(4.0)
    assert obj.GetMass() == 400.0
    assert rock_model_override(obj) is not None


def test_radius_is_quantised_but_hull_and_mass_use_the_exact_radius():
    from engine.rocks import stats
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(1.2345, seed="q", name="q")
    assert r.GetRadius() == 1.2
    assert r.GetHull().GetRadius() == 1.2
    assert abs(r.GetHull().GetMaxCondition() - stats.size_hull(1.2345)) < 1e-6
    assert abs(r.GetMass() - stats.size_mass(1.2345)) < 1e-6


def test_radii_equal_after_quantisation_share_one_override():
    from engine.rocks.rock import RockClass_Create, rock_model_override
    a = RockClass_Create(1.2345, seed="same", name="a")
    b = RockClass_Create(1.2049, seed="same", name="b")
    assert rock_model_override(a) == rock_model_override(b)


def test_render_scale_constant_matches_host_loop():
    from engine import host_loop
    from engine.rocks import rock
    assert rock._BC_MODEL_SCALE == host_loop.BC_MODEL_SCALE


import pytest
from engine.rocks import catalogue, rock as rockmod


def _major_index():
    for i, r in enumerate(catalogue.load()):
        if r.kind == "major":
            return i
    pytest.skip("catalogue has no majors")


def test_catalogue_index_forces_that_model():
    i = _major_index()
    want = catalogue.load()[i]
    rk = rockmod.RockClass_Create(4.37, name="Field Rock 0001", kind="major", catalogue_index=i)
    assert rk._model_override[0] == str(want.lod_paths[0])
    from tests.helpers import rock_members
    assert rock_members.family(rk) == want.family


def test_exact_radius_scales_the_quantised_model():
    rk = rockmod.RockClass_Create(4.37, name="Field Rock 0002", kind="major", exact_radius=True)
    assert rk.GetBaseRadius() == pytest.approx(4.4)      # 2 significant figures
    assert rk.GetScale() == pytest.approx(4.37 / 4.4)
    assert rockmod.effective_radius(rk) == pytest.approx(4.37, abs=1e-9)


def test_defaults_unchanged():
    rk = rockmod.RockClass_Create(4.37, name="Rock X")
    assert rk.GetScale() == pytest.approx(1.0)
    assert rk.GetRadius() == pytest.approx(4.4)


def test_bad_catalogue_index_falls_back_to_the_pick():
    rk = rockmod.RockClass_Create(2.0, name="Rock Y", kind="major", catalogue_index=10 ** 6)
    assert rk._model_override is not None


def test_rock_class_create_carries_a_ship_property():
    # Live crash, E1M2: targeting a breakup remnant ran the SDK's
    # ScienceCharacterHandlers.AnnounceHull, which does
    # pTarget.GetShipProperty().GetGenus() unguarded -- every ShipClass in BC
    # has a ShipProperty, and a script-less rock had none (None.GetGenus).
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(2.0, name="Asteroid 9 - Remnant")
    prop = r.GetShipProperty()
    assert prop is not None
    assert prop.GetGenus() == App.GENUS_ASTEROID
    assert prop.GetSpecies() == App.SPECIES_ASTEROID
    assert prop.GetMass() == r.GetMass()
    # Effects.GetDeathExplosionSound reads it the same unguarded way.
    assert prop.GetDeathExplosionSound() == "g_lsDeathExplosions"


def test_damageable_object_create_accepts_the_h_variant_asteroid_nifs():
    # Every SDK ships/Asteroid*.py registers its LOD under the SAME name
    # "Asteroid" (first LoadModel wins), so once Asteroidh1 has loaded,
    # DamageableObject_Create("Asteroid") resolves to asteroidh1.NIF.
    # Radii are the hardpoints' (ships/Hardpoints/asteroidh{1,2,3}.py).
    from engine.rocks.rock import is_rock, effective_radius
    for nif, radius in (("asteroidh1.NIF", 0.24), ("asteroidh2.NIF", 0.744),
                        ("asteroidh3.NIF", 5.0)):
        name = "HVariantProbe " + nif
        lod = App.g_kLODModelManager.Create(name)
        lod.AddLOD("data/Models/Misc/Asteroids/" + nif,
                   10, 1000.0, 1.0, 1.0, 499, 500, None, None, None)
        obj = App.DamageableObject_Create(name)
        assert is_rock(obj), nif
        assert abs(effective_radius(obj) - radius) < 0.05, nif


def test_promoted_rock_reports_its_exact_radius():
    rk = rockmod.RockClass_Create(4.37, name="Field Rock 0003", kind="major",
                                  exact_radius=True)
    assert rk.GetRadius() == pytest.approx(4.37)
    assert rk.GetBaseRadius() == pytest.approx(4.4)
