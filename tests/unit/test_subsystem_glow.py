from tests.helpers import sub_members as _sm
import pytest

from engine.appc import subsystem_glow as sg


class _Sub:
    def __init__(self, disabled=False, destroyed=False):
        _tv = disabled, destroyed; self._disabled = _tv[0]; _sm.put(self, _destroyed=_tv[1])
    def IsDisabled(self):
        return self._disabled
    def IsDestroyed(self):
        return _sm.get(self, '_destroyed')


def test_glow_state_classifies_all_cases():
    assert sg.glow_state(None) == sg.HEALTHY
    assert sg.glow_state(_Sub()) == sg.HEALTHY
    assert sg.glow_state(_Sub(disabled=True)) == sg.DISABLED
    assert sg.glow_state(_Sub(destroyed=True)) == sg.DESTROYED
    # destroyed dominates even if also flagged disabled
    assert sg.glow_state(_Sub(disabled=True, destroyed=True)) == sg.DESTROYED


def test_dim_and_flicker_per_state():
    assert sg.dim_and_flicker(sg.HEALTHY) == (1.0, 0.0)
    assert sg.dim_and_flicker(sg.DISABLED) == (0.0, 1.0)
    assert sg.dim_and_flicker(sg.DESTROYED) == (0.0, 0.0)


def test_glow_edge_tracks_state_changes():
    # healthy -> -1
    assert sg.glow_edge(sg.HEALTHY, sg.HEALTHY, -1.0, 10.0) == -1.0
    # healthy -> disabled stamps now
    assert sg.glow_edge(sg.HEALTHY, sg.DISABLED, -1.0, 10.0) == 10.0
    # still disabled keeps stamp
    assert sg.glow_edge(sg.DISABLED, sg.DISABLED, 10.0, 12.0) == 10.0
    # disabled -> destroyed re-stamps (fresh blow-out)
    assert sg.glow_edge(sg.DISABLED, sg.DESTROYED, 10.0, 15.0) == 15.0
    # still destroyed keeps stamp
    assert sg.glow_edge(sg.DESTROYED, sg.DESTROYED, 15.0, 20.0) == 15.0
    # repaired -> clear
    assert sg.glow_edge(sg.DESTROYED, sg.HEALTHY, 15.0, 25.0) == -1.0


def test_impulse_engines_children_then_aggregator_then_empty():
    class _Agg:
        def __init__(self, kids): self._kids = kids
        def GetNumChildSubsystems(self): return len(self._kids)
        def GetChildSubsystem(self, i): return self._kids[i]
    kids = ["port", "star", "center"]
    assert sg.impulse_engines(_Agg(kids)) == kids
    agg = _Agg([])
    assert sg.impulse_engines(agg) == [agg]  # no children -> the parent itself
    assert sg.impulse_engines(None) == []


def test_warp_pods_children_then_aggregator_then_empty():
    class _Agg:
        def __init__(self, kids):
            self._kids = kids
        def GetNumChildSubsystems(self):
            return len(self._kids)
        def GetChildSubsystem(self, i):
            return self._kids[i]
    kids = ["port", "star"]
    assert sg.warp_pods(_Agg(kids)) == kids
    agg = _Agg([])
    assert sg.warp_pods(agg) == [agg]
    assert sg.warp_pods(None) == []


class _Point:
    def __init__(self, x, y, z):
        self._x, self._y, self._z = x, y, z
    def GetX(self): return self._x
    def GetY(self): return self._y
    def GetZ(self): return self._z


class _Pod:
    """Leaf pod. By default carries a standard baked aft-cylinder glow region
    (mirroring the bake-tool sections every stock ship has) — warp, impulse,
    AND sensor glow ONLY come from baked hardpoint data now. Pass baked=False
    for a pod whose hardpoint bakes nothing (=> no glow)."""
    def __init__(self, pos, radius=2.0, baked=True):
        _tv = pos, radius; self._pos = _tv[0]; _sm.put(self, _radius=_tv[1])
        self._baked = baked
        self.disabled = self.destroyed = False
    def GetPosition(self): return self._pos
    def GetRadius(self): return _sm.get(self, '_radius')
    def IsDisabled(self): return self.disabled
    def IsDestroyed(self): return self.destroyed
    def GetNumChildSubsystems(self): return 0  # leaf; impulse_engines -> [self]
    def GetName(self): return "pod"
    def GetProperty(self):
        if not self._baked:
            return None
        from engine.appc.properties import EngineProperty
        prop = EngineProperty("pod")
        prop.SetGlowRegionShape(0, "Cylinder")
        prop.SetGlowRegionAxis(0, 0.0, -1.0, 0.0)
        prop.SetGlowRegionRadius(0, _sm.get(self, '_radius'))
        prop.SetGlowRegionExtent(0, 0.0, 2.0)
        return prop


class _WarpAgg:
    def __init__(self, kids): self._kids = kids
    def GetNumChildSubsystems(self): return len(self._kids)
    def GetChildSubsystem(self, i): return self._kids[i]


class _Ship:
    def __init__(self, warp, impulse, sensor):
        self._warp, self._impulse, self._sensor = warp, impulse, sensor
    def GetWarpEngineSubsystem(self): return self._warp
    def GetImpulseEngineSubsystem(self): return self._impulse
    def GetSensorSubsystem(self): return self._sensor


class _FakeRenderer:
    def __init__(self, results):
        self._results = list(results)
        self.sphere_calls = []
        self.cylinder_calls = []
        self.box_calls = []
        self.dim_calls = []
        self.gain_calls = []
        self.impulse_calls = []
    def add_sphere_region(self, iid, center, radius):
        self.sphere_calls.append((iid, center, radius))
        return self._results.pop(0)
    def add_cylinder_region(self, iid, center, axis, radius, length):
        self.cylinder_calls.append((iid, center, axis, radius, length))
        return self._results.pop(0)
    def add_box_region(self, iid, center, half_extents,
                       forward=(0.0, 1.0, 0.0), up=(0.0, 0.0, 1.0)):
        self.box_calls.append((iid, center, half_extents, forward, up))
        return self._results.pop(0)
    def set_glow_region_dim(self, iid, idx, dim_target, edge_time, flicker):
        self.dim_calls.append((iid, idx, dim_target, edge_time, flicker))
    def set_glow_region_gain(self, iid, idx, gain, gate_axis=(0.0, 0.0, 0.0)):
        self.gain_calls.append((iid, idx, gain, gate_axis))
    def set_glow_region_impulse(self, iid, idx, start, target, t0, powered,
                                gate_axis=(0.0, 0.0, 0.0)):
        self.impulse_calls.append(
            (iid, idx, start, target, t0, powered, gate_axis))


def _impulse_gain_of(call, now):
    """The gain the renderer evaluates at `now` for a recorded
    set_glow_region_impulse call (renderer/glow_impulse.h's twin)."""
    _iid, _idx, start, target, t0, powered, _gate = call
    return sg.impulse_gain(sg.eased_frac(start, target, t0, now), now, powered)


def test_controller_registers_baked_warp_impulse_and_sensor():
    warp = _WarpAgg([_Pod(_Point(-3.0, 1.0, 0.0), radius=1.2)])
    impulse = _Pod(_Point(0.0, -0.98, -0.45), radius=0.25)
    sensor = _Pod(_Point(0.0, -0.45, -0.5), radius=0.28)
    ship = _Ship(warp, impulse, sensor)
    rend = _FakeRenderer(results=[0, 1, 2])  # warp cyl, impulse cyl, sensor cyl

    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)

    # Warp, impulse AND sensor all register their subsystems' BAKED regions
    # (no fit/derivation of any kind).
    assert rend.cylinder_calls == [
        (7, (-3.0, 1.0, 0.0), sg.IMPULSE_AFT_AXIS, 1.2, 2.0),
        (7, (0.0, -0.98, -0.45), sg.IMPULSE_AFT_AXIS, 0.25, 2.0),
        (7, (0.0, -0.45, -0.5), sg.IMPULSE_AFT_AXIS, 0.28, 2.0),
    ]
    assert rend.sphere_calls == []
    assert len(ctrl._regions) == 3
    # only the impulse region is a boost region
    assert [r["boost"] for r in ctrl._regions] == [False, True, False]


def test_controller_drives_three_state_across_edges():
    impulse = _Pod(_Point(0.0, -0.98, -0.45), radius=0.25)
    ship = _Ship(warp=None, impulse=impulse, sensor=None)
    rend = _FakeRenderer(results=[0])  # only the impulse sphere registers
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert len(ctrl._regions) == 1

    # healthy -> full, edge -1, flicker 0
    ctrl.update(now=10.0)
    assert rend.dim_calls[-1] == (7, 0, 1.0, -1.0, 0.0)

    # disabled -> dim 0, edge stamps 20, flicker 1
    impulse.disabled = True
    ctrl.update(now=20.0)
    assert rend.dim_calls[-1] == (7, 0, 0.0, 20.0, 1.0)

    # still disabled -> keep stamp 20
    ctrl.update(now=25.0)
    assert rend.dim_calls[-1] == (7, 0, 0.0, 20.0, 1.0)

    # destroyed -> dim 0, edge re-stamps 30, flicker 0
    impulse.disabled, impulse.destroyed = False, True
    ctrl.update(now=30.0)
    assert rend.dim_calls[-1] == (7, 0, 0.0, 30.0, 0.0)

    # repaired -> full, edge -1, flicker 0
    impulse.destroyed = False
    ctrl.update(now=40.0)
    assert rend.dim_calls[-1] == (7, 0, 1.0, -1.0, 0.0)


# ── impulse power/speed scaling + slow pulse ────────────────────────────────

class _ImpulseSub(_Pod):
    """Impulse sub with a power switch and a max speed (for AI frac)."""
    def __init__(self, pos, radius=0.25, on=True, max_speed=10.0):
        super().__init__(pos, radius)
        _tv = on, max_speed; self._on = _tv[0]; _sm.put(self, _max_speed=_tv[1])
    def IsOn(self): return self._on
    def GetAuthoredMaxSpeed(self): return _sm.get(self, '_max_speed')


class _AIShip(_Ship):
    """Ship exposing an AI speed setpoint (no player throttle override)."""
    def __init__(self, warp, impulse, sensor, setpoint=None):
        super().__init__(warp, impulse, sensor)
        self._setpoint = setpoint
    def GetSpeedSetpoint(self): return self._setpoint


def test_commanded_impulse_frac_override_wins_and_clamps():
    ship = _Ship(warp=None, impulse=None, sensor=None)
    assert sg.commanded_impulse_frac(ship, 0.5) == 0.5
    assert sg.commanded_impulse_frac(ship, 2.0) == 1.0   # clamped high
    assert sg.commanded_impulse_frac(ship, -1.0) == 0.0  # clamped low


def test_commanded_impulse_frac_from_ai_setpoint():
    impulse = _ImpulseSub(_Point(0.0, 0.0, 0.0), max_speed=10.0)
    # commanded 5 / max 10 -> 0.5; direction/frame slots ignored
    ship = _AIShip(None, impulse, None, setpoint=(5.0, (0, 1, 0), 0))
    assert sg.commanded_impulse_frac(ship) == 0.5
    # over max clamps to 1.0; reverse (negative) uses magnitude
    ship._setpoint = (25.0, (0, 1, 0), 0)
    assert sg.commanded_impulse_frac(ship) == 1.0
    ship._setpoint = (-5.0, (0, -1, 0), 0)
    assert sg.commanded_impulse_frac(ship) == 0.5


def test_commanded_impulse_frac_missing_or_zero_max_is_zero():
    # no setpoint, no override -> 0
    ship = _AIShip(None, _ImpulseSub(_Point(0, 0, 0)), None, setpoint=None)
    assert sg.commanded_impulse_frac(ship) == 0.0
    # zero max speed -> no divide-by-zero, 0
    ship2 = _AIShip(None, _ImpulseSub(_Point(0, 0, 0), max_speed=0.0), None,
                    setpoint=(5.0, (0, 1, 0), 0))
    assert sg.commanded_impulse_frac(ship2) == 0.0


def test_impulse_gain_ramps_idle_to_max_when_powered():
    # now=0 -> sin term is 0, so gain == base (no pulse contribution)
    assert sg.impulse_gain(0.0, 0.0, powered=True) == sg.GAIN_IDLE
    assert sg.impulse_gain(1.0, 0.0, powered=True) == sg.GAIN_MAX
    mid = sg.impulse_gain(0.5, 0.0, powered=True)
    assert sg.GAIN_IDLE < mid < sg.GAIN_MAX


def test_impulse_gain_unpowered_is_exactly_one():
    # unpowered / disabled / destroyed never boost, at any throttle or phase
    for now in (0.0, 1.3, 7.7):
        for frac in (0.0, 0.5, 1.0):
            assert sg.impulse_gain(frac, now, powered=False) == 1.0


def test_impulse_gain_pulse_bounded_and_steady_at_rest():
    # at rest (frac 0) the pulse amplitude is 0 -> perfectly steady
    for now in (0.0, 0.6, 1.25, 3.3):
        assert sg.impulse_gain(0.0, now, powered=True) == sg.GAIN_IDLE
    # under way the gain stays within base*(1 +/- amp) across a phase sweep
    frac = 1.0
    base = sg.GAIN_IDLE + (sg.GAIN_MAX - sg.GAIN_IDLE) * frac
    amp = sg.PULSE_AMP * frac
    lo, hi = base * (1.0 - amp), base * (1.0 + amp)
    for k in range(40):
        now = k * 0.1
        g = sg.impulse_gain(frac, now, powered=True)
        assert lo - 1e-9 <= g <= hi + 1e-9


def test_warp_gain_is_exactly_one_when_not_warping():
    # The whole effect must be inert outside a warp: a ship sitting in normal
    # flight has to render byte-identically to before this feature existed.
    for now in (0.0, 1.3, 7.7, 100.0):
        assert sg.warp_gain(0.0, 0.0, now) == 1.0


def test_warp_gain_ramps_to_max_with_drive():
    # now=0 zeroes the pulse term, so this isolates the base ramp.
    assert sg.warp_gain(0.0, 0.0, 0.0) == 1.0
    mid = sg.warp_gain(0.5, 0.0, 0.0)
    full = sg.warp_gain(1.0, 0.0, 0.0)
    assert 1.0 < mid < full
    assert full == pytest.approx(sg.WARP_GAIN_MAX)


def test_warp_gain_burst_peaks_at_the_burst_ceiling():
    # burst=1 pins the gain to WARP_BURST_GAIN exactly — it is a CEILING the
    # jump reaches, not an amount added on top of the sustained level, so the
    # brightest the nacelles ever get is exactly this constant.
    assert sg.warp_gain(1.0, 1.0, 0.0) == pytest.approx(sg.WARP_BURST_GAIN)
    # ...and it dominates even from a cold drive (the jump can't be dimmer).
    assert sg.warp_gain(0.0, 1.0, 0.0) == pytest.approx(sg.WARP_BURST_GAIN)
    # partway through the decay it sits between the sustained level and the peak
    half = sg.warp_gain(1.0, 0.5, 0.0)
    assert sg.WARP_GAIN_MAX < half < sg.WARP_BURST_GAIN


def test_warp_gain_pulse_bounded_and_steady_when_cold():
    # Pulse amplitude scales with drive: no throb at all when cold, bounded
    # throb at full drive (so the nacelles never flicker to black or blow out).
    cold = [sg.warp_gain(0.0, 0.0, t * 0.05) for t in range(60)]
    assert set(cold) == {1.0}
    hot = [sg.warp_gain(1.0, 0.0, t * 0.05) for t in range(60)]
    lo = sg.WARP_GAIN_MAX * (1.0 - sg.WARP_PULSE_AMP)
    hi = sg.WARP_GAIN_MAX * (1.0 + sg.WARP_PULSE_AMP)
    assert all(lo - 1e-9 <= v <= hi + 1e-9 for v in hot)
    assert len(set(round(v, 6) for v in hot)) > 1      # it really does throb


def test_controller_pushes_gain_only_for_impulse_region():
    warp = _WarpAgg([_Pod(_Point(-3.0, 1.0, 0.0))])
    impulse = _ImpulseSub(_Point(0.0, -0.98, -0.45), on=True, max_speed=10.0)
    sensor = _Pod(_Point(0.0, -0.45, -0.5), radius=0.28)
    ship = _AIShip(warp, impulse, sensor, setpoint=(10.0, (0, 1, 0), 0))
    rend = _FakeRenderer(results=[0, 1, 2])  # capsule, impulse sphere, sensor sphere

    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0)

    # exactly one impulse push, on the impulse region index (1), at full
    # throttle, gated to the aft axis so only exhaust faces brighten; no plain
    # gain push anywhere (the warp region is not warping)
    assert rend.gain_calls == []
    assert len(rend.impulse_calls) == 1
    call = rend.impulse_calls[0]
    assert call[:2] == (7, 1)
    assert abs(_impulse_gain_of(call, 0.0) - sg.GAIN_MAX) < 1e-9
    assert call[6] == sg.IMPULSE_AFT_AXIS


def _warp_impulse_sensor_ship():
    """Ship + renderer whose regions register as warp=0, impulse=1, sensor=2."""
    warp = _WarpAgg([_Pod(_Point(-3.0, 1.0, 0.0), radius=1.2)])
    impulse = _Pod(_Point(0.0, -0.98, -0.45), radius=0.25)
    sensor = _Pod(_Point(0.0, -0.45, -0.5), radius=0.28)
    ship = _Ship(warp, impulse, sensor)
    return ship, _FakeRenderer(results=[0, 1, 2])


def _gains_for(rend, idx):
    return [c for c in rend.gain_calls if c[1] == idx]


def test_controller_marks_warp_regions_as_warp_driven():
    ship, rend = _warp_impulse_sensor_ship()
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    # warp pod is warp-driven; impulse pod is throttle-boosted; sensor neither
    assert [r["warp"] for r in ctrl._regions] == [True, False, False]
    assert [r["boost"] for r in ctrl._regions] == [False, True, False]


def test_controller_pushes_no_warp_gain_while_not_warping():
    # Byte-identical to pre-feature behaviour: a ship that isn't warping must
    # not get a single gain push on its warp region.
    ship, rend = _warp_impulse_sensor_ship()
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0)
    ctrl.update(now=1.0)
    assert _gains_for(rend, 0) == []          # warp region untouched
    # The impulse region drives as always, but an idle (unchanged) ease is
    # pushed once, not every update (phase 3b change guard).
    assert _gains_for(rend, 1) == []
    assert len([c for c in rend.impulse_calls if c[1] == 1]) == 1


def test_controller_pushes_warp_gain_over_the_whole_volume():
    # Warp gain is NOT aft-gated the way impulse is — the whole nacelle lights
    # up, so the gate axis must be zero (the shader reads that as whole-region).
    ship, rend = _warp_impulse_sensor_ship()
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0, warp_glow=(1.0, 0.0))
    calls = _gains_for(rend, 0)
    assert len(calls) == 1
    iid, idx, gain, gate = calls[0]
    assert (iid, idx) == (7, 0)
    assert gate == (0.0, 0.0, 0.0)
    assert gain == pytest.approx(sg.WARP_GAIN_MAX)


def test_controller_warp_burst_reaches_the_burst_ceiling():
    ship, rend = _warp_impulse_sensor_ship()
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0, warp_glow=(1.0, 1.0))
    assert _gains_for(rend, 0)[0][2] == pytest.approx(sg.WARP_BURST_GAIN)


def test_controller_resets_warp_gain_exactly_once_after_the_warp():
    # The last frame of the warp leaves the region bright; without a trailing
    # push it would stay bright forever. But it must reset ONCE, not re-push
    # 1.0 every frame for the rest of the mission.
    ship, rend = _warp_impulse_sensor_ship()
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0, warp_glow=(1.0, 0.0))
    ctrl.update(now=1.0)                      # warp over
    ctrl.update(now=2.0)
    ctrl.update(now=3.0)
    gains = [c[2] for c in _gains_for(rend, 0)]
    assert gains == [pytest.approx(sg.WARP_GAIN_MAX), 1.0]


def test_controller_no_warp_gain_when_the_pod_is_destroyed():
    # Mirrors the impulse rule: the dim/flicker state machine owns disabled and
    # destroyed pods, so a blown nacelle must not brighten at warp.
    ship, rend = _warp_impulse_sensor_ship()
    ship._warp._kids[0].destroyed = True
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0, warp_glow=(1.0, 1.0))
    assert _gains_for(rend, 0) == []


def test_controller_boost_ignores_ison_flag():
    # ImpulseEngineSubsystem.IsOn() is always False in practice, so the boost
    # must NOT depend on it: a healthy engine at full throttle still brightens.
    impulse = _ImpulseSub(_Point(0.0, -0.98, -0.45), on=False, max_speed=10.0)
    ship = _AIShip(None, impulse, None, setpoint=(10.0, (0, 1, 0), 0))
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0)
    call = rend.impulse_calls[0]
    assert call[:2] == (7, 0)
    assert abs(_impulse_gain_of(call, 0.0) - sg.GAIN_MAX) < 1e-9


def test_controller_registers_boost_region_per_impulse_pod():
    class _ImpAgg:
        # Parent category node: holds max speed; pods are its children.
        def __init__(self, kids): self._kids = kids
        def GetNumChildSubsystems(self): return len(self._kids)
        def GetChildSubsystem(self, i): return self._kids[i]
        def GetAuthoredMaxSpeed(self): return 10.0
    port = _ImpulseSub(_Point(-1.22, -0.20, 0.32), max_speed=10.0)
    star = _ImpulseSub(_Point(1.22, -0.20, 0.32), max_speed=10.0)
    center = _ImpulseSub(_Point(0.0, -1.10, -0.08), max_speed=10.0)
    impulse = _ImpAgg([port, star, center])
    ship = _AIShip(None, impulse, None, setpoint=(10.0, (0, 1, 0), 0))
    rend = _FakeRenderer(results=[0, 1, 2])  # three impulse cylinders
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    # one baked aft-running boost cylinder per pod, at each pod position + radius
    ln = 2.0
    ax = sg.IMPULSE_AFT_AXIS
    assert rend.cylinder_calls == [
        (7, (-1.22, -0.20, 0.32), ax, 0.25, ln),
        (7, (1.22, -0.20, 0.32), ax, 0.25, ln),
        (7, (0.0, -1.10, -0.08), ax, 0.25, ln),
    ]
    assert sum(1 for r in ctrl._regions if r["boost"]) == 3
    # driving at full throttle pushes a full-gain call per pod
    ctrl.update(now=0.0)
    assert len(rend.impulse_calls) == 3
    assert all(abs(_impulse_gain_of(c, 0.0) - sg.GAIN_MAX) < 1e-9
               for c in rend.impulse_calls)


def test_controller_no_boost_when_impulse_disabled():
    # Disabled/destroyed -> the dim state machine owns it; no brightness boost.
    impulse = _ImpulseSub(_Point(0.0, -0.98, -0.45), max_speed=10.0)
    impulse.disabled = True
    ship = _AIShip(None, impulse, None, setpoint=(10.0, (0, 1, 0), 0))
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    ctrl.update(now=0.0)
    assert rend.gain_calls == []
    assert rend.impulse_calls == [
        (7, 0, 0.0, 0.0, 0.0, False, sg.IMPULSE_AFT_AXIS)]
    assert _impulse_gain_of(rend.impulse_calls[0], 0.0) == 1.0


# ---------------------------------------------------------------------------
# Baked hardpoint glow regions (impulse pods driven by GlowRegion* fields)
# ---------------------------------------------------------------------------

from engine.appc.properties import EngineProperty, read_indexed_setter_args


def _baked_prop(*calls):
    """EngineProperty authored with raw schema calls: (method, *args) tuples."""
    prop = EngineProperty("Center Impulse")
    for method, *args in calls:
        getattr(prop, method)(*args)
    return prop


class _BakedPod(_Pod):
    def __init__(self, pos, radius=2.0, prop=None, name="pod"):
        super().__init__(pos, radius)
        self._prop, self._name = prop, name
    def GetProperty(self): return self._prop
    def GetName(self): return self._name


def test_read_indexed_setter_args_round_trips_schema():
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Cylinder"),
        ("SetGlowRegionPosition", 0, 1.0, -2.0, 0.5),
        ("SetGlowRegionAxis", 0, 0.0, -1.0, 0.0),
        ("SetGlowRegionRadius", 0, 0.4),
        ("SetGlowRegionExtent", 0, -1.0, 2.0),
    )
    assert read_indexed_setter_args(prop, "GlowRegionShape", 0) == ("Cylinder",)
    assert read_indexed_setter_args(prop, "GlowRegionPosition", 0) == (1.0, -2.0, 0.5)
    assert read_indexed_setter_args(prop, "GlowRegionAxis", 0) == (0.0, -1.0, 0.0)
    assert read_indexed_setter_args(prop, "GlowRegionRadius", 0) == (0.4,)
    assert read_indexed_setter_args(prop, "GlowRegionExtent", 0) == (-1.0, 2.0)
    assert read_indexed_setter_args(prop, "GlowRegionScale", 0) is None
    assert read_indexed_setter_args(None, "GlowRegionShape", 0) is None


def test_baked_glow_regions_stop_at_first_unset_index():
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Sphere"),
        ("SetGlowRegionRadius", 0, 0.3),
        ("SetGlowRegionShape", 2, "Sphere"),  # index 1 missing -> 2 unreachable
        ("SetGlowRegionRadius", 2, 0.3),
    )
    assert [r["index"] for r in sg.baked_glow_regions(prop)] == [0]
    assert sg.baked_glow_regions(None) == []


def test_resolve_baked_cylinder_shifts_centre_by_aft_extent():
    raw = {"shape": "Cylinder", "position": (1.0, -2.0, 0.5),
           "axis": (0.0, -2.0, 0.0),  # non-unit on purpose
           "radius": (0.4,), "extent": (-1.0, 2.0), "scale": None}
    op = sg.resolve_baked_region(raw, None)
    # unit axis (0,-1,0); centre = pos + axis*aft = (1, -2, 0.5) + (0, 1, 0)
    assert op == ("cylinder", (1.0, -1.0, 0.5), (0.0, -1.0, 0.0), 0.4, 3.0)


def test_resolve_baked_position_defaults_to_hardpoint():
    raw = {"shape": "Sphere", "position": None, "radius": (0.3,),
           "axis": None, "extent": None, "scale": None}
    assert sg.resolve_baked_region(raw, (4.0, 5.0, 6.0)) == \
        ("sphere", (4.0, 5.0, 6.0), 0.3)
    assert sg.resolve_baked_region(raw, None) is None  # nowhere to anchor


def test_resolve_baked_rejects_malformed_and_unsupported():
    base = {"position": (0.0, 0.0, 0.0), "axis": (0.0, -1.0, 0.0),
            "radius": (0.4,), "extent": (0.0, 2.0), "scale": None}
    assert sg.resolve_baked_region({**base, "shape": "Cylinder", "extent": None}, None) is None
    assert sg.resolve_baked_region({**base, "shape": "Cylinder", "extent": (2.0, 2.0)}, None) is None
    assert sg.resolve_baked_region({**base, "shape": "Cylinder", "axis": (0.0, 0.0, 0.0)}, None) is None
    assert sg.resolve_baked_region({**base, "shape": "Sphere", "radius": (0.0,)}, None) is None
    assert sg.resolve_baked_region({**base, "shape": "Warble"}, None) is None
    # Box with no scale authored has nothing to size the region with.
    assert sg.resolve_baked_region({**base, "shape": "Box", "scale": None}, None) is None


def test_controller_uses_baked_cylinder_over_legacy_derivation():
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Cylinder"),
        ("SetGlowRegionAxis", 0, 0.0, -1.0, 0.0),
        ("SetGlowRegionRadius", 0, 0.5),        # != pod radius 0.25
        ("SetGlowRegionExtent", 0, -1.0, 3.0),  # != legacy (0, 2)
    )
    impulse = _BakedPod(_Point(0.0, -1.0, -0.45), radius=0.25, prop=prop)
    ship = _Ship(None, impulse, None)
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    # centre shifted forward by aft=-1 along (0,-1,0) => +1 on Y; length 4.
    assert rend.cylinder_calls == [(7, (0.0, 0.0, -0.45), (0.0, -1.0, 0.0), 0.5, 4.0)]
    assert ctrl._regions[0]["boost"] is True


def test_controller_baked_sphere_still_boosts_with_gain():
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Sphere"),
        ("SetGlowRegionRadius", 0, 0.6),
    )
    impulse = _BakedPod(_Point(1.0, 2.0, 3.0), prop=prop)
    ship = _Ship(None, impulse, None)
    rend = _FakeRenderer(results=[4])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert rend.sphere_calls == [(7, (1.0, 2.0, 3.0), 0.6)]
    assert rend.cylinder_calls == []
    ctrl.update(now=0.0)
    assert rend.gain_calls == []
    assert rend.impulse_calls == [
        (7, 4, 0.0, 0.0, 0.0, True, sg.IMPULSE_AFT_AXIS)]
    assert _impulse_gain_of(rend.impulse_calls[0], 0.0) == sg.GAIN_IDLE


def test_controller_multiple_baked_regions_all_boost():
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Cylinder"),
        ("SetGlowRegionAxis", 0, 0.0, -1.0, 0.0),
        ("SetGlowRegionRadius", 0, 0.25),
        ("SetGlowRegionExtent", 0, 0.0, 2.0),
        ("SetGlowRegionShape", 1, "Sphere"),
        ("SetGlowRegionRadius", 1, 0.3),
    )
    impulse = _BakedPod(_Point(0.0, 0.0, 0.0), prop=prop)
    ship = _Ship(None, impulse, None)
    rend = _FakeRenderer(results=[0, 1])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert len(ctrl._regions) == 2
    assert all(r["boost"] for r in ctrl._regions)
    ctrl.update(now=0.0)
    assert [c[1] for c in rend.impulse_calls] == [0, 1]


def test_controller_box_pod_registers_box_region():
    """Box now resolves to a real renderer op: an impulse pod baking a Box
    region registers via add_box_region, same as any other baked shape."""
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Box"),
        ("SetGlowRegionScale", 0, 0.3, 1.0, 0.12),
    )
    impulse = _BakedPod(_Point(0.0, -0.98, -0.45), radius=0.25, prop=prop,
                        name="Center Impulse")
    ship = _Ship(None, impulse, None)
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert rend.box_calls == [(7, (0.0, -0.98, -0.45), (0.3, 1.0, 0.12),
                               (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))]
    assert rend.cylinder_calls == [] and rend.sphere_calls == []
    assert len(ctrl._regions) == 1
    assert ctrl._regions[0]["boost"] is True


def test_controller_unbaked_pod_gets_no_glow_vfx():
    """The hardpoint is the single source of truth — a pod whose property
    bakes nothing gets no impulse glow region at all; a baked sibling on the
    same ship is unaffected."""
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Cylinder"),
        ("SetGlowRegionAxis", 0, 0.0, -1.0, 0.0),
        ("SetGlowRegionRadius", 0, 0.5),
        ("SetGlowRegionExtent", 0, 0.0, 2.0),
    )
    baked = _BakedPod(_Point(-1.0, 0.0, 0.0), prop=prop)
    unbaked = _Pod(_Point(1.0, 0.0, 0.0), radius=0.25, baked=False)
    agg = _WarpAgg([baked, unbaked])  # generic children container
    ship = _Ship(None, agg, None)
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert rend.cylinder_calls == [
        (7, (-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), 0.5, 2.0),
    ]
    assert len(ctrl._regions) == 1


def test_controller_survives_garbage_baked_values(caplog):
    """Modder-supplied hardpoints must never crash ship spawn: non-numeric
    baked values drop that region with a warning; a valid sibling region on
    the same pod still registers."""
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Sphere"),
        ("SetGlowRegionRadius", 0, "big"),      # garbage -> skipped
        ("SetGlowRegionShape", 1, "Sphere"),
        ("SetGlowRegionRadius", 1, 0.3),        # valid -> registers
    )
    impulse = _BakedPod(_Point(0.0, 0.0, 0.0), prop=prop, name="Center Impulse")
    ship = _Ship(None, impulse, None)
    rend = _FakeRenderer(results=[0])
    with caplog.at_level("WARNING", logger="engine.appc.subsystem_glow"):
        ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert "Center Impulse" in caplog.text and "skipped" in caplog.text
    assert rend.sphere_calls == [(7, (0.0, 0.0, 0.0), 0.3)]
    assert len(ctrl._regions) == 1


def test_controller_unbaked_warp_pod_gets_no_glow_vfx():
    """Warp glow is hardpoint-only too: no baked regions -> no warp glow, and
    no capsule fit exists anymore."""
    warp = _WarpAgg([_Pod(_Point(-3.0, 1.0, 0.0), baked=False)])
    ship = _Ship(warp, None, None)
    rend = _FakeRenderer(results=[])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert rend.cylinder_calls == [] and rend.sphere_calls == []
    assert ctrl._regions == []


def test_controller_unbaked_sensor_gets_no_glow_vfx():
    """Sensor glow is hardpoint-only too (baked for the five federation ships;
    everyone else bakes nothing => no sensor glow, no derivation)."""
    sensor = _Pod(_Point(0.0, -0.45, -0.5), radius=0.28, baked=False)
    ship = _Ship(None, None, sensor)
    rend = _FakeRenderer(results=[])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert rend.sphere_calls == [] and rend.cylinder_calls == []
    assert ctrl._regions == []


def test_controller_baked_sensor_sphere_dims_but_never_boosts():
    prop = _baked_prop(
        ("SetGlowRegionShape", 0, "Sphere"),
        ("SetGlowRegionRadius", 0, 0.28),
    )
    sensor = _BakedPod(_Point(0.0, -0.45, -0.5), prop=prop, name="Sensor Array")
    ship = _Ship(None, None, sensor)
    rend = _FakeRenderer(results=[3])
    ctrl = sg.ShipGlowController(rend, instance_id=7, ship=ship)
    assert rend.sphere_calls == [(7, (0.0, -0.45, -0.5), 0.28)]
    assert ctrl._regions[0]["boost"] is False
    ctrl.update(now=0.0)
    assert rend.dim_calls == [(7, 3, 1.0, -1.0, 0.0)]
    assert rend.gain_calls == []   # sensors never get the throttle boost


def test_resolve_box_region_returns_box_op():
    raw = {"shape": "Box", "position": (1.0, 2.0, 3.0),
           "scale": (0.5, 0.6, 0.7), "axis": None, "radius": None, "extent": None}
    op = sg.resolve_baked_region(raw, default_pos=(0.0, 0.0, 0.0))
    assert op == ("box", (1.0, 2.0, 3.0), (0.5, 0.6, 0.7),
                  (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def test_resolve_box_defaults_position_to_hardpoint():
    raw = {"shape": "Box", "position": None, "scale": (0.5, 0.5, 0.5)}
    op = sg.resolve_baked_region(raw, default_pos=(4.0, 0.0, 0.0))
    assert op == ("box", (4.0, 0.0, 0.0), (0.5, 0.5, 0.5),
                  (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def test_resolve_box_rejects_nonpositive_scale():
    raw = {"shape": "Box", "position": (0.0, 0.0, 0.0), "scale": (0.5, 0.0, 0.5)}
    assert sg.resolve_baked_region(raw, default_pos=(0.0, 0.0, 0.0)) is None


class _RecRenderer:
    def __init__(self): self.calls = []
    def add_box_region(self, iid, center, half):
        self.calls.append((iid, center, half)); return 0
    def add_sphere_region(self, *a): return -1
    def add_cylinder_region(self, *a): return -1
    def set_glow_region_dim(self, *a, **k): pass
    def set_glow_region_gain(self, *a, **k): pass


def test_register_baked_dispatches_box(monkeypatch):
    rr = _RecRenderer()
    monkeypatch.setattr(sg, "baked_region_ops",
                        lambda prop, pos, name="": [("box", (0.0, 0.0, 0.0), (1.0, 2.0, 3.0))])
    monkeypatch.setattr(sg, "_position_tuple", lambda pod: (0.0, 0.0, 0.0))

    class _Pod:
        def GetProperty(self): return object()
        def GetName(self): return "Box Pod"
    ctrl = sg.ShipGlowController.__new__(sg.ShipGlowController)
    ctrl._r = rr; ctrl._iid = 7; ctrl._regions = []
    ctrl._registered = set(); ctrl._regions_of = None
    ctrl._register_baked(_Pod(), boost=False)
    assert rr.calls == [(7, (0.0, 0.0, 0.0), (1.0, 2.0, 3.0))]


# ── unpowered subsystems go dark (Mark's ruling 2026-11-13) ─────────────────
#
# A subsystem with no power (its system's power slider at exactly 0.0, or a
# radiation outage on it or its system) is OFFLINE: the destroyed look, no
# flicker, no impulse boost or warp gain. Real engine subsystems, so the rule
# reads the same surface the game does.

from engine.appc import subsystems as _ss  # noqa: E402
from engine.appc import weapon_subsystems as _ws  # noqa: E402


def _real(sub):
    sub.SetMaxCondition(100.0)
    sub.SetCondition(100.0)
    sub.SetDisabledPercentage(0.5)
    return sub


def _system_with_pods(system, names):
    system = _real(system)
    pods = [_real(_ss.ShipSubsystem(n)) for n in names]
    for p in pods:
        system.AddChildSubsystem(p)
    return system, pods


def test_sensor_slider_zero_is_offline_and_back_to_one_healthy():
    sensors = _real(_ss.SensorSubsystem("Sensors"))
    sensors.SetPowerPercentageWanted(0.0)
    assert sg.glow_state(sensors) == sg.OFFLINE
    sensors.SetPowerPercentageWanted(1.0)
    assert sg.glow_state(sensors) == sg.HEALTHY


def test_impulse_slider_zero_takes_its_pods_offline():
    ies, pods = _system_with_pods(_ss.ImpulseEngineSubsystem("Impulse"),
                                  ("Port Impulse", "Star Impulse"))
    ies.SetPowerPercentageWanted(0.0)
    assert [sg.glow_state(p) for p in pods] == [sg.OFFLINE, sg.OFFLINE]
    assert sg.glow_state(ies) == sg.OFFLINE


def test_warp_slider_zero_takes_its_pods_offline():
    warp, pods = _system_with_pods(_ss.WarpEngineSubsystem("Warp"),
                                   ("Port Nacelle", "Star Nacelle"))
    warp.SetPowerPercentageWanted(0.0)
    assert [sg.glow_state(p) for p in pods] == [sg.OFFLINE, sg.OFFLINE]


def test_radiation_outage_on_the_system_is_offline():
    warp, pods = _system_with_pods(_ss.WarpEngineSubsystem("Warp"),
                                   ("Port Nacelle",))
    sensors = _real(_ss.SensorSubsystem("Sensors"))
    _sm.put(sensors, _radiation_out=True)
    _sm.put(warp, _radiation_out=True)
    assert sg.glow_state(sensors) == sg.OFFLINE
    assert sg.glow_state(pods[0]) == sg.OFFLINE, "the parent's outage"
    _sm.put(sensors, _radiation_out=False)
    assert sg.glow_state(sensors) == sg.HEALTHY


def test_partial_power_and_turn_off_change_nothing():
    sensors = _real(_ss.SensorSubsystem("Sensors"))
    sensors.SetPowerPercentageWanted(0.5)
    assert sg.glow_state(sensors) == sg.HEALTHY
    # IsOn() is NOT the rule (ImpulseEngineSubsystem is never turned on).
    sensors.SetPowerPercentageWanted(1.0)
    sensors.TurnOff()
    assert sg.glow_state(sensors) == sg.HEALTHY


def test_destroyed_dominates_offline_and_offline_dominates_disabled():
    sensors = _real(_ss.SensorSubsystem("Sensors"))
    sensors.SetPowerPercentageWanted(0.0)
    sensors.SetCondition(40.0)          # disabled at 50%
    assert sensors.IsDisabled()
    assert sg.glow_state(sensors) == sg.OFFLINE
    sensors.SetCondition(0.0)
    assert sg.glow_state(sensors) == sg.DESTROYED


def test_offline_looks_destroyed():
    assert sg.dim_and_flicker(sg.OFFLINE) == (0.0, 0.0)


def test_offline_suppresses_the_damage_flicker_and_snaps_back():
    sensors = _real(_ss.SensorSubsystem("Sensors"))
    ship = _Ship(warp=None, impulse=None, sensor=sensors)
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(
        rend, instance_id=7, ship=ship,
        regions_of=lambda sub: [{"shape": "Sphere",
                                 "position": (0.0, 0.0, 0.0),
                                 "radius": (0.5,)}]
        if sub is sensors else [])
    assert len(ctrl._regions) == 1
    ctrl.update(now=10.0, is_player=True)
    assert rend.dim_calls[-1] == (7, 0, 1.0, -1.0, 0.0)
    sensors.SetCondition(90.0)          # a hit: 10 s of damage flicker
    sensors.SetPowerPercentageWanted(0.0)
    ctrl.update(now=11.0, is_player=True)
    assert rend.dim_calls[-1] == (7, 0, 0.0, 11.0, 0.0), \
        "offline: the destroyed sputter, not the damage flicker"
    sensors.SetPowerPercentageWanted(1.0)
    ctrl.update(now=30.0, is_player=True)
    assert rend.dim_calls[-1] == (7, 0, 1.0, -1.0, 0.0), "snaps back on"


def test_offline_impulse_region_gets_no_boost():
    ies = _real(_ss.ImpulseEngineSubsystem("Impulse"))
    ship = _Ship(warp=None, impulse=ies, sensor=None)
    rend = _FakeRenderer(results=[0])
    ctrl = sg.ShipGlowController(
        rend, instance_id=7, ship=ship,
        regions_of=lambda sub: [{"shape": "Sphere",
                                 "position": (0.0, 0.0, 0.0),
                                 "radius": (0.5,)}]
        if sub is ies else [])
    ctrl.update(now=1.0, throttle_frac=1.0, is_player=True)
    assert rend.impulse_calls[-1][5] is True
    ies.SetPowerPercentageWanted(0.0)
    ctrl.update(now=2.0, throttle_frac=1.0, is_player=True)
    assert rend.impulse_calls[-1][2:6] == (0.0, 0.0, 0.0, False)


def test_running_lights_keep_the_plant_rule():
    """Running lights read the power plant's condition only: the unpowered
    rule is for glow regions and emitter lights (the ruling's scope)."""
    from engine.appc import running_lights

    class _Plant:
        _radiation_out = True
        def IsDestroyed(self): return False
        def IsDisabled(self): return False

    class _LitShip:
        def IsDying(self): return False
        def IsDead(self): return False
        def GetPowerSubsystem(self): return _Plant()
    assert running_lights.level_for(_LitShip(), 0.0, 1.0, 0.0) == 1.0
