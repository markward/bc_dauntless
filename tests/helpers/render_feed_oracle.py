"""THE FROZEN ORACLE of the native render feed's items (native App layer,
Stage 2; spec docs/superpowers/specs/
2026-11-12-native-app-stage2-render-feed-design.md §3, §4): cloak and
running lights (items C and D, Task 4) and the ship render feed (item A,
Task 5: the bottom of this file).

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


# ── Item A: the ship render feed (Task 5) ───────────────────────────────────
#
# Verbatim copies, as they stood when render_feed.cc's render_feed_ships
# replaced the per-ship body of engine.host_loop._sync_instance_transforms
# (post Task 1, the warp hide a hull_visibility reason):
# ``_sync_instance_transforms`` (its planet / celestial tail calls the
# engine's own helpers), ``_emissive_scale_for``,
# ``engine.appc.ship_death._out_of_action``, ``_push_sim_source`` and
# ``_set_interp_mode``. ``_warp_hidden`` is this module's own.

_warp_hidden = False


def out_of_action(ship) -> bool:
    from engine.core.ids import implements
    if ship is None:
        return False
    dying = bool(ship.IsDying()) if implements(ship, "IsDying") else False
    dead = bool(ship.IsDead()) if implements(ship, "IsDead") else False
    return dying or dead


def emissive_scale_for(ship, is_player: bool, hd_boost: float) -> float:
    if out_of_action(ship) or glow_maps.is_dark(ship):
        return 0.0
    return hd_boost if is_player else 1.0


def push_sim_source(session, ship, iid, scale: float, view_offset) -> None:
    from engine import host_io
    handle = getattr(ship, "_xform", None)
    if handle is None:
        return
    off = (0.0, 0.0, 0.0) if view_offset is None else tuple(view_offset)
    want = (handle[0], handle[1], scale, off)
    last = session.sim_sources.get(iid)
    if last == want:
        return
    if host_io.set_instance_sim_source(iid, handle[0], handle[1], scale, off):
        session.sim_sources[iid] = want
        if (last is not None and last[:2] != want[:2]
                and iid in session.interp_modes):
            host_io.interp_snap(iid)


def set_interp_mode(session, xform_buf, iid, live: bool) -> None:
    from engine import host_io
    mode = session.interp_modes.get(iid)
    if mode is None:
        xform_buf.track(iid, compose=True)
    if mode is None and not live:
        session.interp_modes[iid] = False   # the native default
        return
    if mode != live:
        host_io.interp_set_live(iid, live)
        session.interp_modes[iid] = live


def sync_instance_transforms(r, session, player, xform_buf, interp_alpha,
                             game_time, model_scale, player_control=None,
                             player_is_interpolated=None) -> None:
    from engine import host_io
    from engine import host_loop as hl
    _frames = hl._frames
    _player_iid = session.ship_instances.get(player)
    _view = _frames.viewing_set()
    _offsets = {}

    def _view_offset(obj):
        pSet = _frames.containing_set(obj)
        if pSet not in _offsets:
            off = (_frames.offset_between(_view, pSet)
                   if _view is not None and pSet is not None else None)
            _offsets[pSet] = off if off is not None and any(off) else None
        return _offsets[pSet]
    global _warp_hidden
    _wh = hl._warp_vfx_mod.get()
    _warp_hide = _wh.is_active() and _wh.streak_intensity() > 0.0
    _warp_apply_vis = _warp_hide or _warp_hidden
    _warp_hidden = _warp_hide
    _warp_hid_iids = set()
    _live_ship_iids = []
    _hd_boost = (hl._hull_discharge.emissive_boost()
                 if (hl._hull_discharge is not None
                     and r.nebula_lightning_enabled())
                 else 1.0)
    _player_throttle_frac = None
    if player_control is not None:
        _lvl = getattr(player_control, "impulse_level", 0) or 0
        _player_throttle_frac = min(abs(int(_lvl)), 9) / 9.0
    _player_warp_glow = hl._warp_glow_envelope(player)
    for ship, iid in session.ship_instances.items():
        _wg = session.ship_glow_controllers.get(iid)
        if _wg is not None:
            _wg.update(game_time,
                       _player_throttle_frac if ship is player else None,
                       _player_warp_glow if ship is player else None,
                       is_player=ship is player)
        _es = emissive_scale_for(ship, ship is player, _hd_boost)
        if session.emissive_scales.get(iid) != _es:
            r.set_emissive_scale(iid, _es)
            session.emissive_scales[iid] = _es
        _off = _view_offset(ship)
        try:
            _ps = float(ship.GetScale())
        except Exception:
            _ps = 1.0
        push_sim_source(session, ship, iid, model_scale * _ps, _off)
        set_interp_mode(session, xform_buf, iid,
                        iid == _player_iid and not player_is_interpolated)
        _live_ship_iids.append(iid)
        if iid == _player_iid and _off is None:
            continue
        if _warp_hide:
            hull_visibility.hide(iid, "warp")
            _warp_hid_iids.add(iid)
    host_io.interp_compose(interp_alpha)
    xform_buf.prune(_live_ship_iids)
    session.warp_hidden_iids = _warp_hid_iids
    _wg_live_iids = set(session.ship_instances.values())
    for _dead in list(session.ship_glow_controllers.keys()):
        if _dead not in _wg_live_iids:
            del session.ship_glow_controllers[_dead]
    for _dead in list(session.emissive_scales.keys()):
        if _dead not in _wg_live_iids:
            del session.emissive_scales[_dead]
    for _dead in list(session.sim_sources.keys()):
        if _dead not in _wg_live_iids:
            del session.sim_sources[_dead]
    for _dead in list(session.interp_modes.keys()):
        if _dead not in _wg_live_iids:
            del session.interp_modes[_dead]
    for planet, iid in session.planet_instances.items():
        ns = session.planet_natural_scale.get(planet, 1.0)
        hl._apply_live_world_transform(r, session, planet, iid, ns)
        if _warp_apply_vis:
            r.set_visible(iid, not _warp_hide)
    if _warp_apply_vis:
        for iid in session.celestial_instances.values():
            r.set_visible(iid, not _warp_hide)
