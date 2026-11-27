"""Subsystem glow-dimming driver (impulse, sensors, warp).

Pure mapping logic (state classification, edge tracking, dim/flicker mapping,
warp-pod enumeration) plus a thin per-ship orchestration object that registers
glow regions at construction and pushes state each frame. The C++ side owns the
region geometry and the shader attenuation; this module only decides *when* and
*how* a region dims. See
docs/superpowers/specs/2026-06-10-subsystem-glow-dimming-design.md.

ALL glow volumes (warp, impulse, sensor) are driven by BAKED hardpoint data:
each subsystem's property template carries indexed GlowRegion* fields
(authored in hardpoint files or engine/appc/hardpoint_overrides.py — see
README "Information for modders"). All state VFX (dim, flicker, impulse
throttle gain, warp-sequence gain) operate on whatever regions the
hardpoint defines. The
hardpoint is the single source of truth: a subsystem that bakes nothing gets
no glow VFX at all (the old runtime capsule fit / cylinder / sensor-sphere
derivations are gone). Sensor volumes are currently baked only for the five
federation ships (ambassador, akira, nebula, galaxy, sovereign).
"""

import logging
import math

from engine.appc.properties import read_indexed_setter_args
from engine.core.ids import implements
import _dauntless_host as _host

_log = logging.getLogger(__name__)

# Per-instance glow-region capacity: scenegraph::Instance::kMaxGlowRegions and
# opaque.frag's MAX_GLOW_REGIONS. Used only to word the overflow warning; the
# renderer enforces it (add_*_region returns -1 when full).
MAX_GLOW_REGIONS = 12

HEALTHY = "healthy"
DISABLED = "disabled"
DESTROYED = "destroyed"
# No power: the system's power slider at exactly 0.0 or a radiation outage,
# on the subsystem or its system (Mark's ruling 2026-11-13; glow_state). Looks
# destroyed (the sputter, then dark); no flicker, no impulse or warp gain.
OFFLINE = "offline"
# Not a subsystem state: a HEALTHY subsystem that just lost condition, shown
# with the disabled flicker until its damage window runs out. Tracked as the
# region's previous state so the next real edge still stamps a fresh time.
DAMAGED = "damaged"

# Damage flicker: seconds of flicker per 1% of max condition lost (1% -> 1 s,
# 10% -> 10 s). A hit during a flicker ADDS its time to what is left, so the
# total flicker is the total damage.
#
# TWINS: this constant, IMPULSE_EASE_TAU, IMPULSE_SETTLE_EPS, the WARP_*
# gains, AI_GLOW_POLL_S and the two gate axes are also held by the native
# glow controller (native/src/combat/src/render_feed.cc, item B of the
# native App layer Stage 2), which steps `ShipGlowController.update` for
# every ship it can. Retuning one means changing both and rebuilding;
# tests/unit/test_subsystem_glow_native_twin.py fails if they drift.
DAMAGE_FLICKER_SECS_PER_PERCENT = 1.0

# Impulse exhaust faces point aft = model -Y. The shader gates the impulse
# brightening to faces whose normal points this way, so only the aft engine
# faces glow (not the whole sphere around the hardpoint). The volume itself
# comes from the hardpoint's baked GlowRegion* fields (no in-engine default).
IMPULSE_AFT_AXIS = (0.0, -1.0, 0.0)

# Warp regions take no face gate: the whole nacelle lights up, not just its aft
# cap. The shader reads a zero gate axis as "whole region" (opaque.frag's
# `dot(gate, gate) > 1e-6` test), the same path the sensor volume uses.
WARP_WHOLE_AXIS = (0.0, 0.0, 0.0)

# Impulse-glow power/speed scaling (Mark's "sell the movement" pass). Driven by
# the *commanded* impulse throttle (player notch / AI speed setpoint), NOT
# measured velocity, so warp/collision/drift never brighten the engines.
# Biased slightly strong (calibrate up then down). The renderer evaluates the
# eased, pulsing gain itself (renderer/glow_impulse.h mirrors GAIN_IDLE,
# GAIN_MAX, PULSE_FREQ_HZ, PULSE_AMP, IMPULSE_EASE_TAU and IMPULSE_SETTLE_EPS),
# so retuning one of those means changing both and rebuilding;
# tests/unit/test_glow_impulse_twin.py fails if they drift. The four gain
# constants are ALSO twins of the native emitter lights' impulse_gain
# (native/src/combat/src/render_feed.cc, item E):
# tests/unit/test_subsystem_glow_native_twin.py fails if those drift.
GAIN_IDLE = 1.0      # powered but stopped -> base glow (matches legacy brightness)
GAIN_MAX = 3.0       # full throttle -> 3x brighter (feeds HDR bloom)
PULSE_FREQ_HZ = 0.4  # slow throb rate
PULSE_AMP = 0.15     # peak pulse fraction at full throttle (scales with speed)
# GAIN_MAX raised 50% (2.0 -> 3.0) in the HDR brightness pass; 4.0 was tried
# first and read as too hot in game. Only the CEILING
# moved: the ramp is still anchored at GAIN_IDLE, so a stopped-but-powered ship
# is unchanged and every throttle > 0 gets a proportionally larger boost. This
# also feeds impulse-parented dynamic lights via
# light_emitters.resolve_emitter_intensity.
# Time constant (s) for easing the commanded throttle, so stepping between
# impulse notches ramps the glow smoothly instead of jumping. Larger = slower.
IMPULSE_EASE_TAU = 0.35
# Below this the eased throttle snaps to exactly 0 once the target is 0, so a
# stopped ship's gain settles on GAIN_IDLE and stops being re-pushed (an
# exponential ease never reaches 0 on its own, and every tiny residue moves the
# pulse).
IMPULSE_SETTLE_EPS = 1e-3

# Warp-engine glow (the nacelle analogue of the impulse boost above). Driven by
# the cross-system warp sequence's own clock via WarpVFX.engine_glow(), NOT by
# any speed or throttle — a ship that is not warping gets gain exactly 1.0 and
# renders as it did before this existed. Twins of render_feed.cc (above).
WARP_GAIN_MAX = 1.8       # sustained gain at full drive -> throbs 1.71..1.89
WARP_BURST_GAIN = 10.0    # CEILING the jump reaches; the brightest it ever gets
WARP_PULSE_FREQ_HZ = 0.8  # faster than the impulse throb — a drive spooling up
WARP_PULSE_AMP = 0.05     # peak pulse fraction at full drive (scales with it)

# AI ships run the region state poll (glow_state, condition, commanded
# throttle) at 20 Hz of game time, staggered across ships; the player polls
# every frame. Consequence, accepted (perf tier 1, spec 2026-11-08 §2.3): an AI
# ship's damage flicker, disabled/destroyed blow-out and throttle ease start up
# to this late, because the edge time is the detection time.
AI_GLOW_POLL_S = 0.05


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def commanded_impulse_frac(ship, throttle_override=None) -> float:
    """Commanded impulse throttle as a 0..1 fraction.

    `throttle_override` (the player's notch fraction, supplied by the host loop)
    wins when given. Otherwise derive from the AI speed setpoint
    (`GetSpeedSetpoint()[0]`) over the impulse subsystem's max speed. Returns 0.0
    when there is no command or no usable max speed (never divides by zero). This
    is the *commanded* throttle, so it excludes warp/collision/drift velocity.
    """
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
    """Commanded throttle eased from `start` (at game time `t0`) toward
    `target`: target + (start - target) * exp(-(now - t0) / IMPULSE_EASE_TAU),
    snapped to exactly 0 once the target is 0 and the value is below
    IMPULSE_SETTLE_EPS. At or before t0 it is `start` (still snapped).

    For a target held since t0 this equals the old per-frame integration (the
    product of exp(-dt_i/tau) is exp(-sum dt_i/tau)). TWIN of
    renderer/glow_impulse.h `eased`, which the renderer evaluates at upload --
    change both (tests/unit/test_glow_impulse_twin.py).
    """
    if now <= t0:
        e = start
    else:
        e = target + (start - target) * math.exp(-(now - t0) / IMPULSE_EASE_TAU)
    if target == 0.0 and e < IMPULSE_SETTLE_EPS:
        return 0.0
    return e


def impulse_gain(frac: float, now: float, powered: bool) -> float:
    """Glow brightness gain for the impulse region.

    Unpowered / disabled / destroyed -> 1.0 (no boost; the dim state machine owns
    those). Powered -> base ramps GAIN_IDLE..GAIN_MAX with commanded throttle,
    times a slow pulse whose amplitude grows with speed (steady at rest).
    """
    if not powered:
        return 1.0
    frac = _clamp01(frac)
    base = GAIN_IDLE + (GAIN_MAX - GAIN_IDLE) * frac
    amp = PULSE_AMP * frac
    pulse = 1.0 + amp * math.sin(2.0 * math.pi * PULSE_FREQ_HZ * now)
    return base * pulse


def warp_gain(drive: float, burst: float, now: float) -> float:
    """Glow brightness gain for a warp-nacelle region.

    `drive` and `burst` are the 0..1 envelopes from `WarpVFX.engine_glow()`.
    Base ramps 1.0..WARP_GAIN_MAX with drive, times a pulse whose amplitude
    grows with drive (dead steady when cold). The burst then lerps that toward
    WARP_BURST_GAIN, so burst=1 lands on exactly WARP_BURST_GAIN — a ceiling
    the jump reaches rather than an amount piled on top.

    drive=burst=0 returns exactly 1.0: not warping means not touched.
    """
    drive = _clamp01(drive)
    burst = _clamp01(burst)
    base = 1.0 + (WARP_GAIN_MAX - 1.0) * drive
    amp = WARP_PULSE_AMP * drive
    gain = base * (1.0 + amp * math.sin(2.0 * math.pi * WARP_PULSE_FREQ_HZ * now))
    return gain + (WARP_BURST_GAIN - gain) * burst


_dev_light_preview = None  # engine.dev_light_preview, imported on first use


def _power_off(sub) -> bool:
    """`sub`'s power slider is at exactly 0.0 (the SDK slider's TurnOff
    threshold, Bridge/EngineerMenuHandlers.SetPowerToSubsystem) or a
    radiation outage is on it (`is True`: the radiation half of
    subsystems._is_offline). `implements`, never hasattr: TGObject vends a
    truthy _Stub for an unknown name. NOT IsOn(): ImpulseEngineSubsystem is
    never turned on."""
    from engine.appc.subsystems import radiation_outage
    if radiation_outage(sub):
        return True
    return (implements(sub, "GetPowerPercentageWanted")
            and sub.GetPowerPercentageWanted() == 0.0)


def unpowered(sub) -> bool:
    """Mark's ruling 2026-11-13: `sub` or the system it belongs to (the
    slider targets the SYSTEM; pods and banks are its children) has no
    power. Power starvation (plant, batteries) is not read."""
    if _power_off(sub):
        return True
    parent = _host.subsystem_parent_subsystem(sub)
    return parent is not None and _power_off(parent)


def glow_state(sub) -> str:
    """Four-state classification: destroyed, then offline (no power, see
    `unpowered`: no power, no flicker), then disabled; None=healthy.
    A dev-only forced-state preview (Developer Options -> Lighting) overrides
    this for ALL subsystems when set -- purely visual, gated on dev mode."""
    global _dev_light_preview
    if _dev_light_preview is None:
        # Lazy (import cycle), cached: this runs per region per frame.
        from engine import dev_light_preview as _dev_light_preview
    forced = _dev_light_preview.forced_glow_state()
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


def condition_state(sub) -> str:
    """`glow_state` without the power rule: the running lights' power-plant
    state (running_lights.level_for), which the 2026-11-13 ruling leaves
    alone. Same forced preview."""
    global _dev_light_preview
    if _dev_light_preview is None:
        from engine import dev_light_preview as _dev_light_preview
    forced = _dev_light_preview.forced_glow_state()
    if forced is not None:
        return forced
    if sub is None:
        return HEALTHY
    if sub.IsDestroyed():
        return DESTROYED
    if sub.IsDisabled():
        return DISABLED
    return HEALTHY


def dim_and_flicker(state) -> tuple:
    """(dim_target, flicker) pushed to the shader for a state.

    healthy   -> (1.0, 0.0)  region is inert (edge_time -1 also set)
    disabled  -> (0.0, 1.0)  continuous flicker (shader ignores dim_target)
    destroyed -> (0.0, 0.0)  blow-out then settle to 0 (off)
    offline   -> (0.0, 0.0)  the destroyed look (no shader change)
    """
    if state == DISABLED:
        return (0.0, 1.0)
    if state == DESTROYED or state == OFFLINE:
        return (0.0, 0.0)
    return (1.0, 0.0)


def glow_edge(prev_state, cur_state, prev_time, now) -> float:
    """Game-time of the most recent state-change edge.

    -1.0 while healthy; `now` whenever the state changes to a different
    non-healthy state (healthy->disabled, healthy->destroyed, disabled->
    destroyed); otherwise keep prev_time (same non-healthy state persists).
    """
    if cur_state == HEALTHY:
        return -1.0
    if cur_state != prev_state:
        return now
    return prev_time


def damage_flicker_secs(lost_frac: float) -> float:
    """Seconds of damage flicker for losing `lost_frac` (0..1) of max
    condition."""
    return max(0.0, lost_frac) * 100.0 * DAMAGE_FLICKER_SECS_PER_PERCENT


def _condition_frac(sub):
    """0..1 condition of `sub`, or None when it has none to read."""
    fn = getattr(sub, "GetConditionPercentage", None)
    if fn is None:
        return None
    try:
        return float(fn())
    except Exception:  # noqa: BLE001 - glow is best-effort VFX
        return None


def warp_pods(warp_subsystem):
    """Per-nacelle pods to drive: children, else [aggregator], else []."""
    if warp_subsystem is None:
        return []
    n = warp_subsystem.GetNumChildSubsystems()
    if n > 0:
        return [warp_subsystem.GetChildSubsystem(i) for i in range(n)]
    return [warp_subsystem]


def impulse_engines(impulse_subsystem):
    """Per-engine pods to glow-boost.

    The parent `ImpulseEngineSubsystem` is a *category* node sitting near the
    saucer centre; the real engines (Port/Star/Center) are attached as its
    children (ships.py SetupProperties Pass 5), exactly like warp nacelles.
    Return the children when present, else the aggregator itself, else [].
    """
    if impulse_subsystem is None:
        return []
    n = impulse_subsystem.GetNumChildSubsystems()
    if n > 0:
        return [impulse_subsystem.GetChildSubsystem(i) for i in range(n)]
    return [impulse_subsystem]


def _position_tuple(sub):
    """Body-frame (x, y, z) of a subsystem's hardpoint, or None."""
    if sub is None or not hasattr(sub, "GetPosition"):
        return None
    p = sub.GetPosition()
    if p is None:
        return None
    return (p.GetX(), p.GetY(), p.GetZ())


def _radius(sub) -> float:
    """Hardpoint radius in game units (default 1.0 if unspecified)."""
    if hasattr(sub, "GetRadius"):
        r = sub.GetRadius()
        if r:
            return float(r)
    return 1.0


def _pair_or_none(raw):
    """Flat 6-tuple (fx,fy,fz,ux,uy,uz) -> ((fx,fy,fz),(ux,uy,uz)), or None.

    Tolerant of a malformed (wrong-arity) hand-authored orientation -> None, so
    a bad override can't raise out of baked_glow_regions (which is called
    OUTSIDE baked_region_ops' never-raises try/except)."""
    if raw is None or len(raw) != 6:
        return None
    fx, fy, fz, ux, uy, uz = raw
    return ((fx, fy, fz), (ux, uy, uz))


def _orientation_or_identity(raw):
    """Already-paired ((fx,fy,fz),(ux,uy,uz)) or None -> pair, identity default."""
    if raw is None:
        return ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    return raw


def baked_glow_regions(prop) -> list:
    """Raw baked GlowRegion entries from a property template's data-bag.

    Indexed 0..N; iteration stops at the first index with no
    ``SetGlowRegionShape(i, ...)`` call. Returns [] for None/unbaked props.
    """
    if prop is None:
        return []
    out = []
    i = 0
    while True:
        shape = read_indexed_setter_args(prop, "GlowRegionShape", i)
        if shape is None:
            return out
        out.append({
            "index": i,
            "shape": shape[0],
            "position": read_indexed_setter_args(prop, "GlowRegionPosition", i),
            "axis": read_indexed_setter_args(prop, "GlowRegionAxis", i),
            "radius": read_indexed_setter_args(prop, "GlowRegionRadius", i),
            "extent": read_indexed_setter_args(prop, "GlowRegionExtent", i),
            "scale": read_indexed_setter_args(prop, "GlowRegionScale", i),
            "orientation": _pair_or_none(
                read_indexed_setter_args(prop, "GlowRegionOrientation", i)),
        })
        i += 1


def resolve_baked_region(raw: dict, default_pos):
    """Normalize one raw baked entry to a renderer op, or None if unusable.

    Ops: ('sphere', center, radius)
         ('box', center, half_extents, forward, up)
         ('cylinder', center, unit_axis, radius, length)  # centre pre-shifted
                                                          # by the aft extent
    Position defaults to the pod's hardpoint position. Shape names are
    case-insensitive. Box orientation (forward, up) defaults to identity
    ((0,1,0), (0,0,1)) when the hardpoint never authored one.
    """
    shape = str(raw.get("shape", "")).lower()
    pos = raw.get("position") or default_pos
    if pos is None or len(pos) != 3:
        return None
    if shape == "sphere":
        r = raw.get("radius")
        if not r or float(r[0]) <= 0.0:
            return None
        return ("sphere", tuple(pos), float(r[0]))
    if shape == "cylinder":
        axis, r, extent = raw.get("axis"), raw.get("radius"), raw.get("extent")
        if axis is None or len(axis) != 3 or not r or float(r[0]) <= 0.0 \
                or extent is None or len(extent) != 2:
            return None
        aft, fore = float(extent[0]), float(extent[1])
        norm = math.sqrt(sum(float(a) * float(a) for a in axis))
        if fore <= aft or norm <= 0.0:
            return None
        u = tuple(float(a) / norm for a in axis)
        center = tuple(float(p) + u[k] * aft for k, p in enumerate(pos))
        return ("cylinder", center, u, float(r[0]), fore - aft)
    if shape == "box":
        scale = raw.get("scale")
        if scale is None or len(scale) != 3:
            return None
        try:
            hx, hy, hz = (float(scale[0]), float(scale[1]), float(scale[2]))
        except (TypeError, ValueError):
            return None
        if hx <= 0.0 or hy <= 0.0 or hz <= 0.0:
            return None
        forward, up = _orientation_or_identity(raw.get("orientation"))
        return ("box", tuple(pos), (hx, hy, hz), forward, up)
    return None


def baked_region_ops(prop, default_pos, pod_name="") -> list:
    """Resolved renderer ops for a property's baked regions.

    Unusable entries (malformed, unsupported shape, or values that don't even
    coerce to numbers — hardpoints are modder-supplied) are dropped with one
    warning each and can never raise; an empty result simply means no glow
    VFX for this pod.
    """
    return region_ops(baked_glow_regions(prop), default_pos, pod_name)


def region_ops(raws, default_pos, pod_name="") -> list:
    """`baked_region_ops` over an explicit list of raw (baked-shaped) region
    entries rather than a property's -- the SPV refresh supplies specs saved
    this session, which have not reached the live property yet."""
    ops = []
    for n, raw in enumerate(raws):
        raw = dict(raw)
        raw.setdefault("index", n)
        try:
            op = resolve_baked_region(raw, default_pos)
        except Exception:  # noqa: BLE001 - bad authored values must not raise
            op = None
        if op is None:
            _log.warning(
                "glow region %s[%d] (%r) skipped: malformed or unsupported "
                "shape", pod_name, raw["index"], raw.get("shape"))
            continue
        ops.append(op)
    return ops


def _stagger_slot(instance_id) -> int:
    """0..3 poll phase for an instance. The host's ids are pybind
    `_dauntless_host.InstanceId`s, which expose a readonly integer `index`
    (and no int conversion); tests pass plain ints. Anything else gets
    phase 0."""
    idx = getattr(instance_id, "index", instance_id)
    try:
        return int(idx) % 4
    except (TypeError, ValueError):
        return 0


class ShipGlowController:
    """Per-ship: register glow regions once, push state when it changes.

    Warp pods, impulse pods, and the sensor array all register their BAKED
    hardpoint regions (no in-engine derivation). Holds
    (subsystem, region_index, prev_state, edge_time) per region.
    `renderer` is engine.renderer (injected for testability).

    The native render feed (engine/appc/native_render_feed.glow, item B of
    the native App layer Stage 2) steps this controller's regions in C++ for
    every ship it can, from the regions registered here; `update` is then
    the per-ship Python path (and the reference). `_native_reg` is None
    until the native item first sees the controller, True once its regions
    are registered there, False when they cannot be (that controller stays
    Python for its lifetime, also when a child added under a region's weapon
    aggregate later fails the class check).
    """

    def __init__(self, renderer, instance_id, ship, regions_of=None):
        """`regions_of(sub)`, when given, returns the raw (baked-shaped)
        region list to register for `sub` in place of its property's baked
        regions -- the SPV refresh passes its saved-this-session specs, which
        do not reach the live property until the next ship build."""
        self._r = renderer
        self._iid = instance_id
        self._ship = ship
        self._regions_of = regions_of
        self._regions = []  # dicts: sub, idx, prev, etime, boost
        # The native glow item's view of this controller (see the class
        # docstring): registered?, its region list.
        self._native_reg = None
        self._native_regs = None
        # The children generation (_dauntless_host.children_gen()) at the
        # last class check.
        self._native_cgen = None
        self._registered = set()  # id() of every subsystem already walked
        # Impulse ease (start at t0 -> target), evaluated in closed form by
        # eased_frac here and by the renderer at upload (glow_impulse.h).
        self._imp_start = 0.0
        self._imp_target = 0.0
        self._imp_t0 = 0.0
        self._last_now = None     # game-time of the previous update
        self._next_poll = None    # AI only: game time of the next state poll
        self._warp_live = False   # a warp region holds a gain != 1.0

        # Warp nacelles, impulse engines, and the sensor array ALL take their
        # glow volumes ONLY from baked hardpoint data (GlowRegion* fields;
        # see baked_region_ops). The hardpoint is the single source of truth:
        # a subsystem that bakes nothing gets NO glow VFX (the old runtime
        # capsule fit / cylinder / sensor-sphere derivations are gone).
        # Impulse regions are boost regions — dim/flicker AND the throttle
        # gain drive the authored volume, with the shader gating gain to
        # aft-facing faces (IMPULSE_AFT_AXIS). Warp regions dim/flicker AND
        # take the warp-sequence gain over the WHOLE volume (no face gate).
        # Sensor regions dim/flicker only.
        for pod in warp_pods(ship.GetWarpEngineSubsystem()):
            self._register_baked(pod, boost=False, warp=True)

        for pod in impulse_engines(ship.GetImpulseEngineSubsystem()):
            self._register_baked(pod, boost=True)

        _sensor = ship.GetSensorSubsystem()
        if _sensor is not None:
            self._register_baked(_sensor, boost=False)

        # EVERY other subsystem the Ship Property Viewer can show, since the
        # SPV lets a region be authored on any of them. Only warp, impulse and
        # sensor used to register, so a region on e.g. a disruptor cannon was
        # saved but never reached the renderer: its glow stayed lit while the
        # cannon was disabled or destroyed. Walked AFTER the pods above, which
        # keep their boost/warp roles and are skipped here by identity. Same
        # walker as the cast-light cache (host_loop._build_ship_emitter_cache).
        try:
            from engine.ui.ship_property_viewer import _iter_subsystems
            subs = list(_iter_subsystems(ship))
        except Exception as _e:  # noqa: BLE001 - glow is best-effort VFX
            _log.warning("glow regions: could not walk subsystems: %s", _e)
            subs = []
        for sub in subs:
            self._register_baked(sub, boost=False)

    def _register_baked(self, pod, boost: bool, warp: bool = False) -> None:
        """Register every glow region on `pod`: its property's baked regions,
        or `regions_of(pod)` when the caller supplied one. A subsystem is
        registered at most once, whichever role reached it first."""
        if id(pod) in self._registered:
            return
        self._registered.add(id(pod))
        pos = _position_tuple(pod)
        if pos is None:
            return
        name = getattr(pod, "GetName", str)()
        if self._regions_of is not None:
            ops = region_ops(self._regions_of(pod) or [], pos, name)
        else:
            prop = pod.GetProperty() if hasattr(pod, "GetProperty") else None
            ops = baked_region_ops(prop, pos, name)
        for op in ops:
            if op[0] == "sphere":
                idx = self._r.add_sphere_region(self._iid, op[1], op[2])
            elif op[0] == "box":
                # op = ("box", center, half, forward, up); older ops without
                # orientation default to the identity (axis-aligned) box.
                if len(op) >= 5:
                    idx = self._r.add_box_region(
                        self._iid, op[1], op[2], op[3], op[4])
                else:
                    idx = self._r.add_box_region(self._iid, op[1], op[2])
            else:  # cylinder
                idx = self._r.add_cylinder_region(
                    self._iid, op[1], op[2], op[3], op[4])
            if idx < 0:
                # The instance is full (kMaxGlowRegions = 12, matched by the
                # shader's MAX_GLOW_REGIONS) or gone. Say so: now that any
                # subsystem can carry a region, a ship can outgrow the cap.
                _log.warning(
                    "glow region on %s dropped: the ship already has the "
                    "maximum of %d glow regions", name, MAX_GLOW_REGIONS)
                continue
            self._regions.append(
                {"sub": pod, "idx": idx, "prev": HEALTHY, "etime": -1.0,
                 "boost": boost, "warp": warp, "wgain": 1.0,
                 # Last (dim, etime, flick) / impulse (start, target, t0,
                 # powered) sent; None until
                 # the first update, which therefore always pushes.
                 "pushed_dim": None, "pushed_imp": None,
                 # Damage flicker: last condition seen (None until the first
                 # update, so damage present at spawn never flickers) and the
                 # current window [dmg_start, dmg_until) in game time.
                 "cond": None, "dmg_start": -1.0, "dmg_until": -1.0})

    def _reset_state(self) -> None:
        """The ship's glow changed path from native to Python (spec §6 call
        8 of the native render feed): start `update` from the constructor's
        state, so the first update pushes every region. A warp region's gain
        is unknown (the native path may have left the renderer off 1.0), so
        it is sent once. No state moves between the paths."""
        self._imp_start = self._imp_target = self._imp_t0 = 0.0
        self._last_now = None
        self._next_poll = None
        self._warp_live = False
        for reg in self._regions:
            reg.update(prev=HEALTHY, etime=-1.0, pushed_dim=None,
                       pushed_imp=None, cond=None, dmg_start=-1.0,
                       dmg_until=-1.0,
                       wgain=None if reg["warp"] else 1.0)

    def eased_frac(self, now: float) -> float:
        """The eased commanded throttle at game time `now` (0..1)."""
        return eased_frac(self._imp_start, self._imp_target, self._imp_t0, now)

    def update(self, now: float, throttle_frac=None, warp_glow=None, *,
               is_player: bool = False) -> None:
        """The Python path of the glow controller (the native render feed
        steps the rest, see the class docstring).

        Push dim/edge/flicker on change; drive the impulse regions' gain by
        the (time-eased) commanded throttle + slow pulse, which the renderer
        evaluates itself from (start, target, t0, powered) -- pushed only when
        one of those changes. `throttle_frac` is the player's notch fraction
        from the host loop; None -> derive from the AI speed setpoint.

        `is_player` polls the region state every frame; any other ship polls
        it at 20 Hz of game time (AI_GLOW_POLL_S), staggered by instance id,
        so its damage flicker, blow-out and throttle ease start up to that
        late (accepted, spec 2026-11-08 §2.3).

        `warp_glow` is the `(drive, burst)` envelope from
        `WarpVFX.engine_glow()`, supplied by the host loop ONLY for the ship
        actually flying a cross-system warp. None (every other ship, every
        other frame) leaves the warp regions alone entirely. The warp gain
        stays per-frame Python: a frame with a warp envelope, or a warp gain
        still to reset, always polls."""
        reset = self._last_now is None or now < self._last_now
        self._last_now = now
        if reset:
            # First frame, or the clock went back (mission reset): poll now
            # and start the stagger afresh. ((iid % 4) + 1) / 4 of a poll
            # spreads ships spawned together over four phases without ever
            # making the first interval longer than one poll.
            self._next_poll = now + AI_GLOW_POLL_S * (
                _stagger_slot(self._iid) + 1) / 4.0
        elif not (is_player or warp_glow is not None or self._warp_live):
            if now < self._next_poll:
                return
            # Fixed 20 Hz schedule (no drift to 15 Hz at 60 fps); re-anchor
            # after a long gap instead of polling every frame to catch up.
            self._next_poll += AI_GLOW_POLL_S
            if self._next_poll <= now:
                self._next_poll = now + AI_GLOW_POLL_S

        # "Powered up" = commanded throttle, NOT the subsystem IsOn()
        # (ImpulseEngineSubsystem never gets turned on -> IsOn() is always
        # False). A new target re-bases the ease at the value it had reached;
        # the first frame / a reset snaps straight to the target.
        target = commanded_impulse_frac(self._ship, throttle_frac)
        if reset:
            self._imp_start, self._imp_target, self._imp_t0 = target, target, now
        elif target != self._imp_target:
            self._imp_start = self.eased_frac(now)
            self._imp_target, self._imp_t0 = target, now

        warp_live = False   # a warp gain still to reset next frame
        for reg in self._regions:
            sub = reg["sub"]
            state = glow_state(sub)
            cond = _condition_frac(sub)
            if cond is not None:
                last = reg["cond"]
                if last is not None and cond < last:
                    if now >= reg["dmg_until"]:   # no flicker running: start one
                        reg["dmg_start"] = reg["dmg_until"] = now
                    reg["dmg_until"] += damage_flicker_secs(last - cond)
                reg["cond"] = cond
            if state == HEALTHY and now < reg["dmg_until"]:
                # Recently damaged: the disabled flicker, phased from the
                # start of this window so a further hit doesn't restart it.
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
                # Gate only on health; the dim state machine owns disabled/
                # destroyed (and the damage flicker): unpowered pins the gain
                # to 1.0, so the ease is irrelevant and is not re-pushed. The
                # eased frac drives brightness: 0 at full-stop -> GAIN_IDLE
                # (no visible change), up to GAIN_MAX at full throttle.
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
                # Same health gate as the impulse boost: the dim state machine
                # owns disabled/destroyed pods, so a blown nacelle never
                # brightens. Push only when the gain actually differs from
                # neutral, plus ONE trailing 1.0 to reset the region after the
                # warp ends -- so a ship that never warps costs nothing and
                # renders exactly as it did before this existed.
                drive, burst = warp_glow if warp_glow else (0.0, 0.0)
                gain = (warp_gain(drive, burst, now)
                        if state == HEALTHY else 1.0)
                if gain != 1.0 or reg["wgain"] != 1.0:
                    self._r.set_glow_region_gain(self._iid, reg["idx"], gain,
                                                 WARP_WHOLE_AXIS)
                    reg["wgain"] = gain
                    warp_live = warp_live or gain != 1.0
        self._warp_live = warp_live
