"""THE FROZEN ORACLE of the native render feed's items (native App layer,
Stage 2; spec docs/superpowers/specs/
2026-11-12-native-app-stage2-render-feed-design.md §3, §4): cloak and
running lights (items C and D, Task 4), the ship render feed (item A,
Task 5) and the subsystem glow controller (item B, Task 6: the bottom of
this file).

Verbatim copies, as they stood when the native items
(native/src/combat/src/render_feed.cc, driven by
engine/appc/native_render_feed.py) replaced them, after the hull-visibility
fix (spec §7, Task 1): ``engine.host_loop._push_cloak_refraction`` and
``_push_running_lights``, ``engine.appc.running_lights.level_for``,
``engine.appc.subsystem_glow.glow_state`` (as ``condition_state``: the
running lights' copy) and ``engine.appc.light_emitters.emitter_flicker``.
``glow_state`` itself was changed by Mark's ruling of 2026-11-13 (unpowered
subsystems go dark), with the native items, in one commit. The articulated re-send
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
from engine.core.ids import implements

_FLICKER_FLOOR = 0.05
HEALTHY = "healthy"
DISABLED = "disabled"
DESTROYED = "destroyed"


def emitter_flicker(now: float, phase: float) -> float:
    a = math.sin(now * 37.0 + phase)
    b = math.sin(now * 11.3 + phase * 2.0)
    v = 0.35 + 0.65 * max(0.0, a * b)
    return _FLICKER_FLOOR + (1.0 - _FLICKER_FLOOR) * max(0.0, min(1.0, v))


def condition_state(sub) -> str:
    """The running lights' plant state: ``glow_state`` as it stood before
    Mark's 2026-11-13 ruling (``subsystem_glow.condition_state``)."""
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


# Mark's ruling 2026-11-13 (a deliberate visible change, the glow item B and
# the emitter item E together): an unpowered subsystem -- its system's power
# slider at exactly 0.0, or a radiation outage on it or its system -- is
# OFFLINE, between DESTROYED and DISABLED. Copies of subsystem_glow's
# ``OFFLINE``, ``_power_off``, ``unpowered`` and ``glow_state``.
OFFLINE = "offline"


def _power_off(sub) -> bool:
    if getattr(sub, "_radiation_out", False) is True:
        return True
    return (implements(sub, "GetPowerPercentageWanted")
            and sub.GetPowerPercentageWanted() == 0.0)


def unpowered(sub) -> bool:
    if _power_off(sub):
        return True
    parent = getattr(sub, "_parent_subsystem", None)
    return parent is not None and _power_off(parent)


def glow_state(sub) -> str:
    forced = dev_light_preview.forced_glow_state()
    if forced is not None:
        return forced
    if sub is None:
        return HEALTHY
    if sub.IsDestroyed():
        return DESTROYED
    if unpowered(sub):
        return OFFLINE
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
    state = condition_state(power)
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


# ── Item B: the subsystem glow controller (Task 6) ──────────────────────────
#
# Verbatim copies, as they stood when render_feed.cc's render_feed_glow_update
# replaced ``engine.appc.subsystem_glow.ShipGlowController.update`` on the
# native path: the update and its helpers ``commanded_impulse_frac``,
# ``eased_frac``, ``warp_gain``, ``dim_and_flicker``, ``glow_edge``,
# ``damage_flicker_secs``, ``_condition_frac`` and ``_stagger_slot``, with
# their constants (``glow_state`` is the copy above). Region REGISTRATION is
# not part of the item (it stays Python, at spawn: SDK-forced input), so
# ``GlowController.from_live`` takes the regions a real ShipGlowController
# registered, each with its first-update state.

DAMAGED = "damaged"
DAMAGE_FLICKER_SECS_PER_PERCENT = 1.0
IMPULSE_AFT_AXIS = (0.0, -1.0, 0.0)
WARP_WHOLE_AXIS = (0.0, 0.0, 0.0)
IMPULSE_EASE_TAU = 0.35
IMPULSE_SETTLE_EPS = 1e-3
WARP_GAIN_MAX = 1.8
WARP_BURST_GAIN = 10.0
WARP_PULSE_FREQ_HZ = 0.8
WARP_PULSE_AMP = 0.05
AI_GLOW_POLL_S = 0.05


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def commanded_impulse_frac(ship, throttle_override=None) -> float:
    if throttle_override is not None:
        return _clamp01(float(throttle_override))
    sp = ship.GetSpeedSetpoint() if hasattr(ship, "GetSpeedSetpoint") else None
    if not sp:
        return 0.0
    commanded = abs(float(sp[0]))
    ies = (ship.GetImpulseEngineSubsystem()
           if hasattr(ship, "GetImpulseEngineSubsystem") else None)
    max_speed = float(ies.GetAuthoredMaxSpeed()) if ies is not None else 0.0
    if max_speed <= 0.0:
        return 0.0
    return _clamp01(commanded / max_speed)


def eased_frac(start: float, target: float, t0: float, now: float) -> float:
    if now <= t0:
        e = start
    else:
        e = target + (start - target) * math.exp(-(now - t0) / IMPULSE_EASE_TAU)
    if target == 0.0 and e < IMPULSE_SETTLE_EPS:
        return 0.0
    return e


def warp_gain(drive: float, burst: float, now: float) -> float:
    drive = _clamp01(drive)
    burst = _clamp01(burst)
    base = 1.0 + (WARP_GAIN_MAX - 1.0) * drive
    amp = WARP_PULSE_AMP * drive
    gain = base * (1.0 + amp * math.sin(2.0 * math.pi * WARP_PULSE_FREQ_HZ * now))
    return gain + (WARP_BURST_GAIN - gain) * burst


def dim_and_flicker(state) -> tuple:
    if state == DISABLED:
        return (0.0, 1.0)
    if state == DESTROYED or state == OFFLINE:   # 2026-11-13 ruling
        return (0.0, 0.0)
    return (1.0, 0.0)


def glow_edge(prev_state, cur_state, prev_time, now) -> float:
    if cur_state == HEALTHY:
        return -1.0
    if cur_state != prev_state:
        return now
    return prev_time


def damage_flicker_secs(lost_frac: float) -> float:
    return max(0.0, lost_frac) * 100.0 * DAMAGE_FLICKER_SECS_PER_PERCENT


def _condition_frac(sub):
    fn = getattr(sub, "GetConditionPercentage", None)
    if fn is None:
        return None
    try:
        return float(fn())
    except Exception:  # noqa: BLE001 - glow is best-effort VFX
        return None


def _stagger_slot(instance_id) -> int:
    idx = getattr(instance_id, "index", instance_id)
    try:
        return int(idx) % 4
    except (TypeError, ValueError):
        return 0


class GlowController:
    """ShipGlowController's per-frame half: its state and ``update``."""

    @classmethod
    def from_live(cls, live, renderer=None):
        """The regions `live` (a ShipGlowController) registered, fresh."""
        self = cls()
        self._r = renderer
        self._iid = live._iid
        self._ship = live._ship
        self._regions = []
        for reg in live._regions:
            self._regions.append(
                {"sub": reg["sub"], "idx": reg["idx"], "prev": HEALTHY,
                 "etime": -1.0, "boost": reg["boost"], "warp": reg["warp"],
                 "wgain": 1.0, "pushed_dim": None, "pushed_imp": None,
                 "cond": None, "dmg_start": -1.0, "dmg_until": -1.0})
        self._imp_start = 0.0
        self._imp_target = 0.0
        self._imp_t0 = 0.0
        self._last_now = None
        self._next_poll = None
        self._warp_live = False
        return self

    def eased_frac(self, now: float) -> float:
        return eased_frac(self._imp_start, self._imp_target, self._imp_t0, now)

    def update(self, now: float, throttle_frac=None, warp_glow=None, *,
               is_player: bool = False) -> None:
        reset = self._last_now is None or now < self._last_now
        self._last_now = now
        if reset:
            self._next_poll = now + AI_GLOW_POLL_S * (
                _stagger_slot(self._iid) + 1) / 4.0
        elif not (is_player or warp_glow is not None or self._warp_live):
            if now < self._next_poll:
                return
            self._next_poll += AI_GLOW_POLL_S
            if self._next_poll <= now:
                self._next_poll = now + AI_GLOW_POLL_S

        target = commanded_impulse_frac(self._ship, throttle_frac)
        if reset:
            self._imp_start, self._imp_target, self._imp_t0 = target, target, now
        elif target != self._imp_target:
            self._imp_start = self.eased_frac(now)
            self._imp_target, self._imp_t0 = target, now

        warp_live = False
        for reg in self._regions:
            sub = reg["sub"]
            state = glow_state(sub)
            cond = _condition_frac(sub)
            if cond is not None:
                last = reg["cond"]
                if last is not None and cond < last:
                    if now >= reg["dmg_until"]:
                        reg["dmg_start"] = reg["dmg_until"] = now
                    reg["dmg_until"] += damage_flicker_secs(last - cond)
                reg["cond"] = cond
            if state == HEALTHY and now < reg["dmg_until"]:
                state = DAMAGED
                etime = reg["dmg_start"]
                dim, flick = dim_and_flicker(DISABLED)
            else:
                etime = glow_edge(reg["prev"], state, reg["etime"], now)
                dim, flick = dim_and_flicker(state)
            if (dim, etime, flick) != reg["pushed_dim"]:
                self._r.set_glow_region_dim(
                    self._iid, reg["idx"], dim, etime, flick)
                reg["pushed_dim"] = (dim, etime, flick)
            reg["prev"] = state
            reg["etime"] = etime
            if reg["boost"]:
                if state == HEALTHY:
                    key = (self._imp_start, self._imp_target, self._imp_t0,
                           True)
                else:
                    key = (0.0, 0.0, 0.0, False)
                if key != reg["pushed_imp"]:
                    self._r.set_glow_region_impulse(
                        self._iid, reg["idx"], *key, IMPULSE_AFT_AXIS)
                    reg["pushed_imp"] = key
            elif reg["warp"]:
                drive, burst = warp_glow if warp_glow else (0.0, 0.0)
                gain = (warp_gain(drive, burst, now)
                        if state == HEALTHY else 1.0)
                if gain != 1.0 or reg["wgain"] != 1.0:
                    self._r.set_glow_region_gain(self._iid, reg["idx"], gain,
                                                 WARP_WHOLE_AXIS)
                    reg["wgain"] = gain
                    warp_live = warp_live or gain != 1.0
        self._warp_live = warp_live


# ── Item E: the subsystem emitter lights (Task 7) ───────────────────────────
#
# Verbatim copies, as they stood when render_feed.cc's item E replaced
# them: ``engine.host_loop._build_emitter_light_render_data``,
# ``_articulate_emitter_light``, ``_part_pose_at`` and
# ``_camera_distance_fade``, ``engine.appc.light_emitters.
# resolve_emitter_intensity`` and ``engine.appc.subsystem_glow.
# impulse_gain`` (commanded_impulse_frac, warp_gain, glow_state and
# emitter_flicker are the copies above). Imported, not copied: the frame
# helpers (engine.systems.frames), glow_maps.is_dark, light_emitters.
# enabled, host_loop._warp_glow_envelope and the knobs it reads
# (_last_camera_eye, DYN_LIGHT_*), and the part rules they call
# (hull_breakup's severed mask and labels, articulation, part_severance,
# part_pose): those are not part of the item.

GAIN_IDLE = 1.0
GAIN_MAX = 3.0
PULSE_FREQ_HZ = 0.4
PULSE_AMP = 0.15
_PART_SEVERED = object()


def impulse_gain(frac: float, now: float, powered: bool) -> float:
    if not powered:
        return 1.0
    frac = _clamp01(frac)
    base = GAIN_IDLE + (GAIN_MAX - GAIN_IDLE) * frac
    amp = PULSE_AMP * frac
    pulse = 1.0 + amp * math.sin(2.0 * math.pi * PULSE_FREQ_HZ * now)
    return base * pulse


def resolve_emitter_intensity(spec, sub, now, throttle_frac=0.0,
                              is_impulse=False, powered=True, phase=0.0,
                              is_warp=False, warp_glow=None):
    base = float(spec["intensity"])
    state = glow_state(sub)
    if state == DESTROYED or state == OFFLINE:      # 2026-11-13 ruling
        return None
    out = base
    if state == DISABLED:
        out = base * emitter_flicker(now, phase)
    if is_impulse:
        out *= impulse_gain(
            throttle_frac, now, powered and (state == HEALTHY))
    if is_warp and warp_glow and state == HEALTHY:
        out *= warp_gain(warp_glow[0], warp_glow[1], now)
    if out <= 0.0:
        return None
    return out


def camera_distance_fade(position):
    from engine import host_loop
    eye = host_loop._last_camera_eye
    if eye is None:
        return 1.0
    dx = position[0] - eye[0]
    dy = position[1] - eye[1]
    dz = position[2] - eye[2]
    d2 = dx * dx + dy * dy + dz * dz
    cull = host_loop.DYN_LIGHT_CULL_GU
    start = host_loop.DYN_LIGHT_FADE_START_GU
    if d2 >= cull * cull:
        return None
    if d2 <= start * start:
        return 1.0
    t = ((math.sqrt(d2) - start)
         / (cull - start))
    return 1.0 - t * t * (3.0 - 2.0 * t)   # 1 - smoothstep(t)


def part_pose_at(ship, iid, position, prop=None, severed_mask=None):
    from engine.appc import articulation, hull_breakup
    if hull_breakup.on_severed_part(ship, iid, position, severed_mask):
        return _PART_SEVERED
    names = articulation.posed_part_names(ship)
    if not names:
        return None
    leaf = articulation.leaf_for(ship)
    from engine.appc.part_severance import part_for_mount, is_detached
    if prop is None:
        name = part_for_mount(leaf, tuple(position), iid)
    else:
        from engine.appc import physical_parents
        name = physical_parents.part_for_property(
            leaf, prop, tuple(position), iid)
    if name is None:
        return None
    if is_detached(ship, name):
        return _PART_SEVERED
    if name not in names:
        return None
    from engine.appc import part_pose
    pose = articulation.pose_for_part(ship, name)
    if part_pose.is_identity(pose):
        return None
    return pose


def articulate_emitter_light(ship, iid, spec, d, severed_mask=None):
    pose = part_pose_at(ship, iid, spec["position"],
                        severed_mask=severed_mask)
    if pose is _PART_SEVERED:
        return None
    if pose is None:
        return d
    from engine.appc import part_pose
    for key in ("position", "position_b"):
        if key in d:
            d[key] = part_pose.apply(pose, d[key])
    for key in ("direction", "up"):
        if key in d:
            d[key] = part_pose.apply_vector(pose, d[key])
    return d


def build_emitter_light_render_data(ship_instances, ship_emitters,
                                    player=None):
    from engine import dev_mode
    from engine import host_loop
    from engine.systems import frames as _frames
    out = []
    if not ship_instances or not ship_emitters:
        return out
    import App
    from engine.appc import hull_breakup, light_emitters
    if not light_emitters.enabled():
        return out

    view = _frames.viewing_set()
    if view is None:
        return out
    now = App.g_kUtopiaModule.GetGameTime()
    warp_glow = host_loop._warp_glow_envelope(player)
    for ship, iid in ship_instances.items():
        entries = ship_emitters.get(iid)
        if not entries:
            continue
        if glow_maps.is_dark(ship):
            continue
        try:
            loc = ship.GetWorldLocation()
            frac = commanded_impulse_frac(ship)
        except Exception as _e:
            dev_mode.log_swallowed("emitter light ship loc/throttle", _e)
            continue
        hull = _frames.in_view(view, _frames.containing_set(ship),
                               loc.x, loc.y, loc.z)
        if hull is None:
            continue
        fade = camera_distance_fade(hull)
        if fade is None:
            continue
        _wg = warp_glow if ship is player else None
        severed = hull_breakup.severed_mask(iid)
        for (sub, is_impulse, is_warp, phase, spec, struct) in entries:
            try:
                inten = resolve_emitter_intensity(
                    spec, sub, now, throttle_frac=frac, is_impulse=is_impulse,
                    powered=True, phase=phase, is_warp=is_warp, warp_glow=_wg)
                if inten is None:
                    continue
                d = articulate_emitter_light(ship, iid, spec, dict(struct),
                                             severed_mask=severed)
                if d is None:
                    continue
                d["intensity"] = inten * fade
                d["instance_id"] = iid
                out.append(d)
            except Exception as _e:
                dev_mode.log_swallowed("emitter light produce", _e)
                continue
    return out
