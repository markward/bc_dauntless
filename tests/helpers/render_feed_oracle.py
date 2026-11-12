"""THE FROZEN ORACLE of the native render feed's cloak and running-light
items (native App layer, Stage 2, Task 4; spec docs/superpowers/specs/
2026-11-12-native-app-stage2-render-feed-design.md §3 items C and D, §4).

Verbatim copies, as they stood when the native items
(native/src/combat/src/render_feed.cc, driven by
engine/appc/native_render_feed.py) replaced them, after the hull-visibility
fix (spec §7, Task 1): ``engine.host_loop._push_cloak_refraction`` and
``_push_running_lights``, ``engine.appc.running_lights.level_for``,
``engine.appc.subsystem_glow.glow_state`` and
``engine.appc.light_emitters.emitter_flicker``. The articulated re-send
(``host_loop._resend_articulated_running_lights``) is not part of either
item and is imported, not copied.

FROZEN: nothing here is maintained alongside the engine. It is the reference
the bit-exact differential (tests/helpers/render_feed_diff.py,
tests/integration/test_native_render_feed_differential.py) compares the
native items against. ⚠️ A change to a native item's behaviour changes this
oracle IN THE SAME COMMIT, or the differential no longer proves anything.
"""
import math

from engine import dev_light_preview, hull_visibility
from engine.appc import glow_maps

_FLICKER_FLOOR = 0.05
HEALTHY = "healthy"
DISABLED = "disabled"
DESTROYED = "destroyed"


def emitter_flicker(now: float, phase: float) -> float:
    a = math.sin(now * 37.0 + phase)
    b = math.sin(now * 11.3 + phase * 2.0)
    v = 0.35 + 0.65 * max(0.0, a * b)
    return _FLICKER_FLOOR + (1.0 - _FLICKER_FLOOR) * max(0.0, min(1.0, v))


def glow_state(sub) -> str:
    forced = dev_light_preview.forced_glow_state()
    if forced is not None:
        return forced
    if sub is None:
        return HEALTHY
    if sub.IsDestroyed():
        return DESTROYED
    if sub.IsDisabled():
        return DISABLED
    return HEALTHY


def level_for(ship, cloak_frac: float, now: float, phase: float) -> float:
    """Brightness in [0, 1]: alive x power-plant state x (1 - cloak)."""
    if ship.IsDying() or ship.IsDead():
        return 0.0
    if glow_maps.is_dark(ship):
        return 0.0
    get_power = getattr(ship, "GetPowerSubsystem", None)
    power = get_power() if get_power is not None else None
    state = glow_state(power)
    if state == DESTROYED:
        return 0.0
    level = emitter_flicker(now, phase) if state == DISABLED else 1.0
    frac = min(1.0, max(0.0, float(cloak_frac)))
    return level * (1.0 - frac)


def push_running_lights(r, session, preview_iids=()) -> None:
    lit = getattr(session, "ship_running_lights", None)
    if not lit:
        return
    import App
    from engine import dev_mode
    from engine.appc import running_light_dials
    from engine.host_loop import _resend_articulated_running_lights
    now = App.g_kUtopiaModule.GetGameTime()
    by_iid = {iid: ship for ship, iid in session.ship_instances.items()}
    hidden = (set(getattr(session, "scope_hidden", ()))
              | hull_visibility.hidden_iids(exclude=("cloak", "spv")))
    levels = []
    for iid, phase in lit.items():
        ship = by_iid.get(iid)
        if ship is None or iid in hidden:
            levels.append((iid, 0.0))
            continue
        if iid not in preview_iids:
            try:
                _resend_articulated_running_lights(r, session, ship, iid, phase)
            except Exception as _e:
                dev_mode.log_swallowed("running light articulation", _e)
        frac = 0.0
        get_cloak = getattr(ship, "GetCloakingSubsystem", None)
        cloak = get_cloak() if get_cloak is not None else None
        if cloak is not None:
            frac = float(cloak.GetTransitionFraction())
        try:
            levels.append((iid, level_for(ship, frac, now, phase)))
        except Exception as _e:
            dev_mode.log_swallowed("running light level", _e)
            levels.append((iid, 0.0))
    r.set_running_light_levels(levels)
    d = running_light_dials.current()
    r.set_running_light_dials(d["size_gu_per_radius"], d["min_px"], d["intensity"])


def push_cloak_refraction(r, session, player) -> None:
    if session is None:
        return
    ships = getattr(session, "ship_instances", None)
    if not ships:
        r.set_cloak_ships([])
        return
    cloak_list = []
    scope_hidden = getattr(session, "scope_hidden", ())
    for ship, iid in list(ships.items()):
        if iid in scope_hidden:
            continue          # hidden by the render scope: no hull, no shell
        getter = getattr(ship, "GetCloakingSubsystem", None)
        if getter is None:
            continue
        cloak = getter()
        if cloak is None:
            continue
        frac = cloak.GetTransitionFraction()
        if frac <= 0.0:
            continue                          # fully decloaked: no shell
        hull_visibility.hide(iid, "cloak")
        if bool(cloak.IsCloaked()) and ship is not player:
            continue                          # fully-cloaked enemy: invisible
        cloak_list.append((iid, frac))
    r.set_cloak_ships(cloak_list)
