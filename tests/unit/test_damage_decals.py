from engine.appc import damage_decals as dd
from tests.helpers import damage_decal_twins as twin


def test_phaser_maps_to_heat_glow():
    assert twin.weapon_class_for("phaser") == dd.WEAPON_CLASS_HEAT_GLOW


def test_torpedo_maps_to_scorch():
    assert twin.weapon_class_for("torpedo") == dd.WEAPON_CLASS_SCORCH


def test_unknown_and_none_default_to_scorch():
    assert twin.weapon_class_for(None) == dd.WEAPON_CLASS_SCORCH
    assert twin.weapon_class_for("disruptor") == dd.WEAPON_CLASS_SCORCH


def test_intensity_is_monotonic_and_clamped():
    assert twin.decal_intensity(0.0) == 0.0
    assert twin.decal_intensity(-5.0) == 0.0          # negative clamps to 0
    low = twin.decal_intensity(1.0)
    high = twin.decal_intensity(50.0)
    assert 0.0 < low <= high <= 1.0
    assert twin.decal_intensity(1e9) == 1.0           # saturates


def test_current_game_time_is_float_and_safe_without_app(monkeypatch):
    # With no usable App clock, returns 0.0 rather than raising.
    monkeypatch.setattr(dd, "_game_time_source", lambda: (_ for _ in ()).throw(RuntimeError()))
    assert dd.current_game_time() == 0.0


def test_collision_maps_to_scuff():
    assert twin.weapon_class_for("collision") == dd.WEAPON_CLASS_SCUFF == 2


def test_none_still_maps_to_scorch_so_splash_and_breach_callers_are_unchanged():
    assert twin.weapon_class_for(None) == dd.WEAPON_CLASS_SCORCH


def test_scuff_radius_scale_is_identity():
    # The contact chord IS the visual size (spec §3).
    assert dd.decal_radius_scale(dd.WEAPON_CLASS_SCUFF) == 1.0
