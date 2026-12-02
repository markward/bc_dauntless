"""Tables for the persistent damage-decal store.

No host / renderer dependency: the decal classes, the hull damage that
makes a full-intensity decal, a visual radius scale per class, and a
guarded game-time reader. hit_feedback hands the tables to the native
hit-present path (native/src/host/hit_present.cc), which maps weapon type
-> decal class and hull damage -> intensity itself (the tests' reference:
tests/helpers/damage_decal_twins.py). The C++ DamageDecalRing owns the
actual records (see native/src/scenegraph/damage_decals.*).
"""

# Mirror of scenegraph::WeaponClass (native/src/scenegraph/damage_decals.h).
WEAPON_CLASS_HEAT_GLOW = 0   # phaser — transient emissive bloom
WEAPON_CLASS_SCORCH = 1      # torpedo / disruptor — persistent deposit + ember
WEAPON_CLASS_SCUFF = 2       # collision — procedural relief + bare-metal scratches, no ember

# Hull damage that maps to a full-intensity (1.0) decal. Tuning constant;
# spec §3.6 fixes only the contract (monotonic, clamped). Calibrated against
# the live renderer: per-tick phaser hull damage is ~0.28, so 8.0 gave ~3.5%
# intensity (invisible). 0.5 makes a single tick ~0.56 and a couple of merged
# ticks saturate to a clearly-visible glow; torpedoes saturate on one hit.
# Deliberately bold for visibility confirmation; dial up toward ~1-2 for subtlety.
INTENSITY_REFERENCE_DAMAGE = 0.5

# Visual-only radius multipliers per weapon class (gameplay r_hit unchanged).
# Calibrated against the live renderer: phaser glow reads better tight (0.5);
# torpedo scorch wants a broad deposit for the spread-B look. Scorch scale
# tuned by eye to 2.25 (= 1.5x the original 1.5); also scales the ember/flicker
# footprint, which share the decal radius.
_RADIUS_SCALE = {
    WEAPON_CLASS_HEAT_GLOW: 0.5,
    WEAPON_CLASS_SCORCH: 2.25,
    WEAPON_CLASS_SCUFF: 1.0,     # the contact chord IS the visual size (spec §3)
}


def decal_radius_scale(weapon_class: int) -> float:
    """Visual-only radius multiplier for the given weapon class."""
    return _RADIUS_SCALE.get(weapon_class, 0.5)


def _game_time_source() -> float:
    """Read the canonical game clock. Isolated so tests can monkeypatch it."""
    import App
    return float(App.g_kUtopiaModule.GetGameTime())


def current_game_time() -> float:
    """Game-time seconds for decal birth_time / aging, or 0.0 if unavailable.

    The decal clock must match the value passed to host.damage_decals_tick
    (host_loop uses the same App.g_kUtopiaModule.GetGameTime()).
    """
    try:
        return _game_time_source()
    except Exception:
        return 0.0
