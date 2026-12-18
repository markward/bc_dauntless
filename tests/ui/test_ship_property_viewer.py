from tests.helpers.art_ship import ArtShip, place
from tests.helpers import sub_members as _sm
import math
from engine.appc.math import TGPoint3, TGMatrix3
from engine.ui.ship_property_viewer import subsystem_world_position


class _FakeShip(ArtShip):
    """A real ship posed through its record: the SPV's pin is THE MOUNT,
    which reads the record (T20 slice 20-Xb X-1b; Option A)."""
    def __init__(self, loc, rot):
        super().__init__()
        place(self, (loc.x, loc.y, loc.z), rot)


class _FakeSub:
    """Subsystem with a model-local mount and a parent ship."""
    def __init__(self, pos, ship):
        self._pos, self._ship = pos, ship
    def GetPosition(self):
        return None if self._pos is None else TGPoint3(*self._pos)
    def _climb_to_ship(self):
        return self._ship


def test_world_position_identity_rotation_adds_offset():
    ship = _FakeShip(TGPoint3(10.0, 0.0, 0.0), TGMatrix3())  # identity
    sub = _FakeSub((0.0, 1.0, 0.5), ship)
    w = subsystem_world_position(sub)
    assert (round(w.x, 5), round(w.y, 5), round(w.z, 5)) == (10.0, 1.0, 0.5)


def test_world_position_yaw_rotates_offset_columnvec():
    rot = TGMatrix3(); rot.MakeZRotation(math.pi / 2.0)  # +90 deg about Z
    ship = _FakeShip(TGPoint3(0.0, 0.0, 0.0), rot)
    sub = _FakeSub((0.0, 1.0, 0.0), ship)   # body +Y
    w = subsystem_world_position(sub)
    # Column-vector R.(0,1,0): +Y maps to -X for a +90 deg Z rotation.
    assert round(w.x, 5) == -1.0 and round(w.y, 5) == 0.0


def test_world_position_none_mount_returns_ship_location():
    ship = _FakeShip(TGPoint3(3.0, 4.0, 5.0), TGMatrix3())
    sub = _FakeSub(None, ship)
    w = subsystem_world_position(sub)
    assert (w.x, w.y, w.z) == (3.0, 4.0, 5.0)


def test_world_position_uses_explicit_ship_when_climb_returns_none():
    # The Hull/root subsystem's _climb_to_ship() returns None; passing the
    # known ship explicitly must still place it correctly (not at the origin).
    ship = _FakeShip(TGPoint3(43.9, 13.9, 0.0), TGMatrix3())   # identity rot
    hull = _FakeSub((0.0, -1.5, -0.5), None)                   # climb → None
    assert hull._climb_to_ship() is None
    w_climbed = subsystem_world_position(hull)                 # no ship → origin
    assert (w_climbed.x, w_climbed.y, w_climbed.z) == (0.0, 0.0, 0.0)
    w = subsystem_world_position(hull, ship)                   # explicit ship
    assert (round(w.x, 5), round(w.y, 5), round(w.z, 5)) == (43.9, 12.4, -0.5)


from engine.ui.ship_property_viewer import OrbitCamera, project


def test_orbit_camera_eye_in_front_at_zero_angles():
    cam = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0, yaw=0.0, pitch=0.0)
    eye = cam.eye()
    # At yaw=pitch=0 the eye sits on +/-Y (BC forward) looking back at origin,
    # distance 10 -> one axis is +/-10, others ~0.
    assert round(max(abs(eye[0]), abs(eye[1]), abs(eye[2])), 4) == 10.0


def test_project_point_at_target_lands_at_screen_centre():
    cam = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0, yaw=0.0, pitch=0.0)
    sx, sy, depth, visible = project((0.0, 0.0, 0.0), cam, (800, 600))
    assert visible is True
    assert abs(sx - 400.0) < 0.5 and abs(sy - 300.0) < 0.5


def test_project_point_behind_camera_not_visible():
    cam = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0, yaw=0.0, pitch=0.0)
    # A point far on the far side beyond the target, behind the eye direction.
    far_behind = tuple(c * 1000.0 for c in cam.eye())
    sx, sy, depth, visible = project(far_behind, cam, (800, 600))
    assert visible is False


def test_extreme_pitch_clamp_matches_near_limit_reference():
    """Any pitch beyond _MAX_PITCH (e.g. from mouse drag past vertical) flips
    cos(pitch) negative, mirroring the horizontal axis and placing off-center
    points hundreds of pixels from where the clamp-limited camera would put
    them.  The clamp in eye() must cap all such inputs at _MAX_PITCH, so an
    off-center point always projects to the same finite coords as the reference
    camera sitting exactly at the clamp limit.

    Note: cos(pi/2) in Python floats is ~6e-17, not 0, so the basis is not
    truly degenerate at pi/2 exactly; the real regression case is any value
    *past* pi/2, hence pitch = pi/2 + 0.01 here."""
    import math as _m
    from engine.ui.ship_property_viewer import _MAX_PITCH
    off_center = (3.0, 0.0, 0.0)
    over_pitch = _m.pi / 2.0 + 0.01   # past vertical — cos goes negative
    cam_extreme = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0,
                              yaw=0.0, pitch=over_pitch)
    cam_ref = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0,
                          yaw=0.0, pitch=_MAX_PITCH)
    ex = project(off_center, cam_extreme, (800, 600))
    ref = project(off_center, cam_ref, (800, 600))
    # Finite (not NaN) and identical to the clamp-limit reference.
    assert ex[0] == ex[0] and ex[1] == ex[1]   # not NaN
    assert ex[3] is True
    assert abs(ex[0] - ref[0]) < 1e-6 and abs(ex[1] - ref[1]) < 1e-6


from engine.ui.ship_property_viewer import build_descriptors


class _StubSubsystem:
    def __init__(self, name, pos, cls_icon, disabled=False, condition=1.0):
        self._name, self._pos, self._icon = name, pos, cls_icon
        _tv = disabled, condition; self._disabled = _tv[0]; _sm.put(self, _condition=_tv[1])
        self.parent_ship = None
    def GetName(self): return self._name
    def GetPosition(self):
        return None if self._pos is None else TGPoint3(*self._pos)
    def _climb_to_ship(self): return self.parent_ship
    def IsDisabled(self): return self._disabled
    def GetCondition(self): return _sm.get(self, '_condition')


class _StubShip(ArtShip):
    def __init__(self, subs):
        super().__init__()
        self._subs = subs
        for s in subs:
            s.parent_ship = self
    def GetWorldLocation(self): return TGPoint3(0.0, 0.0, 0.0)
    def GetWorldRotation(self): return TGMatrix3()
    def __iter__(self): return iter(self._subs)


def test_build_descriptors_skips_subsystems_without_mount(monkeypatch):
    import engine.ui.ship_property_viewer as spv
    monkeypatch.setattr(spv, "_icon_id_for", lambda sub: 2)        # Phaser
    monkeypatch.setattr(spv, "_iter_subsystems", lambda ship: list(ship))
    mounted = _StubSubsystem("Dorsal Phaser 1", (0.0, 1.0, 0.5), 2)
    floating = _StubSubsystem("Abstract System", None, 6)
    ship = _StubShip([mounted, floating])
    descs = build_descriptors(ship)
    assert [d["name"] for d in descs] == ["Dorsal Phaser 1"]
    d = descs[0]
    assert d["icon_id"] == 2
    assert d["world_pos"] == (0.0, 1.0, 0.5)
    assert d["state"] in ("healthy", "damaged", "disabled", "destroyed")
    assert d["properties"]["name"] == "Dorsal Phaser 1"


from engine.ui.ship_property_viewer import _state_for


class _StateStub:
    """Minimal subsystem stub for testing _state_for predicate ladder."""
    def __init__(self, destroyed=False, disabled=False, damaged=False):
        _tv = destroyed, disabled, damaged; _sm.put(self, _destroyed=_tv[0]); self._disabled = _tv[1]; _sm.put(self, _damaged=_tv[2])
    def IsDestroyed(self): return _sm.get(self, '_destroyed')
    def IsDisabled(self): return self._disabled
    def IsDamaged(self): return _sm.get(self, '_damaged')


def test_state_for_destroyed():
    assert _state_for(_StateStub(destroyed=True)) == "destroyed"


def test_state_for_disabled():
    assert _state_for(_StateStub(disabled=True)) == "disabled"


def test_state_for_damaged():
    assert _state_for(_StateStub(damaged=True)) == "damaged"


def test_state_for_healthy():
    assert _state_for(_StateStub()) == "healthy"


def test_state_for_destroyed_takes_priority_over_disabled():
    """IsDestroyed beats IsDisabled when both are True."""
    assert _state_for(_StateStub(destroyed=True, disabled=True)) == "destroyed"


from engine.ui.ship_property_viewer import pick_pin, PIN_RADIUS_PT


def test_pick_returns_nearest_pin_within_radius():
    cam = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0, yaw=0.0, pitch=0.0)
    descs = [
        {"name": "A", "world_pos": (0.0, 0.0, 0.0)},   # screen centre
        {"name": "B", "world_pos": (3.0, 0.0, 0.0)},   # off to one side
    ]
    idx = pick_pin(400.0, 300.0, descs, cam, (800, 600))
    assert idx == 0


def test_pick_returns_none_when_click_misses_all_pins():
    cam = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0, yaw=0.0, pitch=0.0)
    descs = [{"name": "A", "world_pos": (0.0, 0.0, 0.0)}]
    idx = pick_pin(400.0 + PIN_RADIUS_PT + 50.0, 300.0, descs, cam, (800, 600))
    assert idx is None


def test_pick_radius_scales_with_device_pixel_ratio():
    """A cursor just outside the 1x click radius lands inside it at 2x DPR,
    matching the GL pin which also scales its size by the device-pixel ratio."""
    cam = OrbitCamera(target=(0.0, 0.0, 0.0), distance=10.0, yaw=0.0, pitch=0.0)
    descs = [{"name": "A", "world_pos": (0.0, 0.0, 0.0)}]
    offset = PIN_RADIUS_PT + 5.0  # between 1x (18) and 2x (36) radii
    assert pick_pin(400.0 + offset, 300.0, descs, cam, (800, 600)) is None
    assert pick_pin(400.0 + offset, 300.0, descs, cam, (800, 600),
                    device_scale_factor=2.0) == 0


def test_selected_name_returns_selected_descriptor_name():
    from engine.ui.ship_property_viewer_panel import ShipPropertyViewerPanel
    p = ShipPropertyViewerPanel(ship_getter=lambda: None)
    p._descriptors = [{"name": "DorsalPhaser1"}, {"name": "VentralPhaser1"}]
    assert p.selected_name() is None          # nothing selected
    p.selected_index = 1
    assert p.selected_name() == "VentralPhaser1"
    p.selected_index = 99                     # out of range → None
    assert p.selected_name() is None


def test_build_descriptors_carries_targetable_and_condition(monkeypatch):
    import engine.ui.ship_property_viewer as spv
    monkeypatch.setattr(spv, "_icon_id_for", lambda sub: 2)
    monkeypatch.setattr(spv, "_iter_subsystems", lambda ship: list(ship))

    class _Full(_StubSubsystem):
        def IsTargetable(self): return 1
        def GetConditionPercentage(self): return 0.42

    class _Hidden(_StubSubsystem):
        def IsTargetable(self): return 0
        def GetConditionPercentage(self): return 1.0

    ship = _StubShip([_Full("Phaser", (0, 1, 0), 2),
                      _Hidden("Power Plant", (0, 0, 0), 6)])
    descs = build_descriptors(ship)
    assert descs[0]["targetable"] is True
    assert descs[0]["condition_pct"] == 42
    assert descs[1]["targetable"] is False
    assert descs[1]["condition_pct"] == 100
    # Stub without either method: safe defaults, still listed.
    plain = _StubShip([_StubSubsystem("Bare", (0, 0, 0), 6)])
    d = build_descriptors(plain)[0]
    assert d["targetable"] is False
    assert d["condition_pct"] is None


def test_build_descriptors_links_children_to_parent(monkeypatch):
    import engine.ui.ship_property_viewer as spv
    monkeypatch.setattr(spv, "_icon_id_for", lambda sub: 2)

    parent = _StubSubsystem("Warp Engines", (0.0, -2.0, 0.0), 4)
    port = _StubSubsystem("Port Nacelle", (-3.0, -2.0, 0.0), 4)
    star = _StubSubsystem("Star Nacelle", (3.0, -2.0, 0.0), 4)
    orphan = _StubSubsystem("Sensor Array", (0.0, 2.0, 0.0), 5)
    for child in (port, star):
        child.GetParentSubsystem = lambda p=parent: p
    # Enumeration yields parents before their children (mirrors
    # _iter_damage_subsystems).
    monkeypatch.setattr(spv, "_iter_subsystems",
                        lambda ship: [parent, port, star, orphan])
    ship = _StubShip([parent, port, star, orphan])
    descs = build_descriptors(ship)
    assert descs[0]["parent_index"] is None          # aggregator
    assert descs[1]["parent_index"] == 0             # port -> Warp Engines
    assert descs[2]["parent_index"] == 0             # star -> Warp Engines
    assert descs[3]["parent_index"] is None          # unrelated top-level


from engine.ui.ship_property_viewer import region_spec_to_calls


def test_region_spec_to_calls_cylinder():
    spec = {"shape": "Cylinder", "position": (1.0, 0.0, 0.0),
            "axis": (0.0, -1.0, 0.0), "radius": (0.25,), "extent": (0.0, 2.0),
            "scale": (0.25, 0.25, 0.25)}
    assert region_spec_to_calls(0, spec) == [
        ("SetGlowRegionShape", (0, "Cylinder")),
        ("SetGlowRegionPosition", (0, 1.0, 0.0, 0.0)),
        ("SetGlowRegionAxis", (0, 0.0, -1.0, 0.0)),
        ("SetGlowRegionRadius", (0, 0.25)),
        ("SetGlowRegionExtent", (0, 0.0, 2.0)),
    ]


def test_region_spec_to_calls_box():
    spec = {"shape": "Box", "position": (0.0, 0.0, 0.0), "axis": (0.0, -1.0, 0.0),
            "radius": (0.25,), "extent": (0.0, 2.0), "scale": (0.5, 0.6, 0.7)}
    assert region_spec_to_calls(0, spec) == [
        ("SetGlowRegionShape", (0, "Box")),
        ("SetGlowRegionPosition", (0, 0.0, 0.0, 0.0)),
        ("SetGlowRegionScale", (0, 0.5, 0.6, 0.7)),
    ]


def test_region_spec_to_calls_sphere():
    spec = {"shape": "Sphere", "position": (0.0, 0.0, 0.0), "axis": (0.0, -1.0, 0.0),
            "radius": (0.3,), "extent": (0.0, 2.0), "scale": (0.25, 0.25, 0.25)}
    assert region_spec_to_calls(0, spec) == [
        ("SetGlowRegionShape", (0, "Sphere")),
        ("SetGlowRegionPosition", (0, 0.0, 0.0, 0.0)),
        ("SetGlowRegionRadius", (0, 0.3)),
    ]


from engine.ui.ship_property_viewer import emitter_spec_to_calls


def test_emitter_spec_to_calls_point_omits_axis_length():
    spec = {"kind": "point", "position": (1.0, 0.0, 0.0), "axis": (0.0, 1.0, 0.0),
            "length": 1.0, "radius": 0.5, "color": (1.0, 1.0, 1.0), "intensity": 2.0}
    assert emitter_spec_to_calls(0, spec) == [
        ("SetLightEmitterKind", (0, "point")),
        ("SetLightEmitterPosition", (0, 1.0, 0.0, 0.0)),
        ("SetLightEmitterRadius", (0, 0.5)),
        ("SetLightEmitterColor", (0, 1.0, 1.0, 1.0)),
        ("SetLightEmitterIntensity", (0, 2.0)),
    ]


def test_emitter_spec_to_calls_strip_and_cone_include_axis_length():
    spec = {"kind": "strip", "position": (0.0, 0.0, 0.0), "axis": (0.0, -1.0, 0.0),
            "length": 2.0, "radius": 0.25, "color": (0.2, 0.4, 0.6), "intensity": 1.5}
    calls = emitter_spec_to_calls(1, spec)
    assert ("SetLightEmitterAxis", (1, 0.0, -1.0, 0.0)) in calls
    assert ("SetLightEmitterLength", (1, 2.0)) in calls
    assert calls[0] == ("SetLightEmitterKind", (1, "strip"))

    spec["kind"] = "cone"
    calls = emitter_spec_to_calls(1, spec)
    assert ("SetLightEmitterAxis", (1, 0.0, -1.0, 0.0)) in calls
    assert ("SetLightEmitterLength", (1, 2.0)) in calls


from engine.ui.ship_property_viewer import _light_annotation


def test_light_annotation_baked_region_present(monkeypatch):
    import engine.ui.ship_property_viewer as spv
    monkeypatch.setattr(spv, "baked_glow_regions",
                        lambda prop: [{"shape": "Cylinder", "position": (1.0, 0.0, 0.0),
                                       "axis": (0.0, -1.0, 0.0), "radius": (0.25,),
                                       "extent": (0.0, 2.0), "scale": None}])

    class _Sub:
        def GetProperty(self): return object()
        def GetName(self): return "Lit"
    has, region = _light_annotation(_Sub())
    assert has is True
    assert region["shape"] == "Cylinder"
    assert region["radius"] == (0.25,)


def test_light_annotation_no_baked_region_default(monkeypatch):
    import engine.ui.ship_property_viewer as spv
    monkeypatch.setattr(spv, "baked_glow_regions", lambda prop: [])

    class _Sub:
        def GetProperty(self): return object()
        def GetName(self): return "Dark"
        def GetPosition(self):
            from engine.appc.math import TGPoint3
            return TGPoint3(0.0, 0.0, 0.0)
    has, region = _light_annotation(_Sub())
    assert has is False
    assert region["shape"] == "Sphere"          # from-scratch default for Add
