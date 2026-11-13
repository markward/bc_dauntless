"""The native glow controller (native/src/combat/src/render_feed.cc, item B
of the native App layer Stage 2) holds its own copy of subsystem_glow's
tunables: it steps `ShipGlowController.update` for every ship it can; the
native emitter lights (item E) hold impulse_gain's. If the two drift, a
ship's glow or cast light depends on which path it took. Retuning one means
changing both and rebuilding."""
from engine.appc import subsystem_glow as sg

import _dauntless_host as _h   # no skip: a missing build must fail loudly

_NAMES = ("DAMAGE_FLICKER_SECS_PER_PERCENT", "IMPULSE_EASE_TAU",
          "IMPULSE_SETTLE_EPS", "WARP_GAIN_MAX", "WARP_BURST_GAIN",
          "WARP_PULSE_FREQ_HZ", "WARP_PULSE_AMP", "AI_GLOW_POLL_S",
          "IMPULSE_AFT_AXIS", "WARP_WHOLE_AXIS",
          # impulse_gain's, for the emitter lights (item E).
          "GAIN_IDLE", "GAIN_MAX", "PULSE_FREQ_HZ", "PULSE_AMP")


def test_native_glow_constants_match_python():
    assert hasattr(_h, "render_feed_glow_constants"), (
        "stale build: rebuild build/ (cmake --build build -j 6)")
    native = _h.render_feed_glow_constants()
    assert set(native) == set(_NAMES)
    for name in _NAMES:
        assert native[name] == getattr(sg, name), name


def test_native_power_rule_reads_the_classes_that_implement_the_getter():
    """subsystem_glow._power_off asks implements(sub,
    "GetPowerPercentageWanted"); render_feed.cc's power_off answers it from
    the row's power_kind (0-2: the PoweredSubsystem classes). The two must
    name the same engine classes (Mark's ruling 2026-11-13)."""
    import engine.appc.weapon_subsystems  # noqa: F401 - registers classes
    from engine.appc import native_combat
    from engine.appc.subsystems import ShipSubsystem

    seen, todo = set(), [ShipSubsystem]
    while todo:
        cls = todo.pop()
        if cls in seen:
            continue
        seen.add(cls)
        todo.extend(cls.__subclasses__())
    engine_classes = [c for c in seen
                      if c.__module__.startswith("engine.")]
    assert len(engine_classes) > 10
    for cls in engine_classes:
        native = native_combat._power_kind(cls) in (0, 1, 2)
        # implements()'s rule, on the class: defined somewhere in its MRO.
        has = any("GetPowerPercentageWanted" in k.__dict__
                  for k in cls.__mro__)
        assert has == native, cls
