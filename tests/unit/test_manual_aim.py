"""Manual Aim (BC "mouse pick fire", H key).

Spec: docs/superpowers/specs/2026-09-15-manual-aim-pick-fire-design.md
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math

from engine.appc.math import TGPoint3
from tests.helpers import obj_members  # noqa: E402


# ── Task 1: ShipClass target-offset state ────────────────────────────────────

def _ship_with_locked_subsystem():
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    ship = ShipClass()
    sub = ShipSubsystem("Warp Core")
    _sm.put(sub, _position=TGPoint3(0.5, -2.0, 1.5))
    ship.SetTargetSubsystem(sub)
    return ship


def test_manual_offset_overrides_the_subsystem_offset_while_in_use():
    ship = _ship_with_locked_subsystem()
    ship.set_manual_target_offset(TGPoint3(3.0, 4.0, 5.0))

    assert ship.is_using_target_offset() is True
    o = ship.GetTargetOffsetTG()
    assert (o.x, o.y, o.z) == (3.0, 4.0, 5.0)


def test_get_target_offset_returns_a_copy_not_the_stored_point():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.set_manual_target_offset(TGPoint3(1.0, 2.0, 3.0))
    o = ship.GetTargetOffsetTG()
    o.x = 99.0
    assert ship.GetTargetOffsetTG().x == 1.0


def test_use_target_offset_zero_reverts_to_the_locked_subsystem():
    """E3M1.FixTargeting: UseTargetOffsetTG(0) == 'fix the targeted
    location to match the targeted subsystem'."""
    ship = _ship_with_locked_subsystem()
    ship.set_manual_target_offset(TGPoint3(3.0, 4.0, 5.0))

    ship.UseTargetOffsetTG(0)

    assert ship.is_using_target_offset() is False
    o = ship.GetTargetOffsetTG()
    assert (o.x, o.y, o.z) == (0.5, -2.0, 1.5)


def test_use_target_offset_one_without_a_stored_offset_is_not_in_use():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.UseTargetOffsetTG(1)
    assert ship.is_using_target_offset() is False
    o = ship.GetTargetOffsetTG()
    assert (o.x, o.y, o.z) == (0.0, 0.0, 0.0)


def test_changing_target_clears_the_manual_offset():
    """The offset is target-local; it cannot survive a retarget."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    a = ShipClass()
    b = ShipClass()
    ship.SetTarget(a)
    ship.set_manual_target_offset(TGPoint3(1.0, 1.0, 1.0))

    ship.SetTarget(a)                       # same object: keeps it
    assert ship.is_using_target_offset() is True
    ship.SetTarget(b)                       # different object: clears
    assert ship.is_using_target_offset() is False


# ── Task 2: weapon systems read the live offset ──────────────────────────────

def test_weapon_system_uses_the_ships_live_offset_while_manual_aim_is_on():
    """StartFiring captures the offset ONCE (_held_offset); with the cursor
    moving every frame, a torpedo fired mid-hold must read the ship's
    CURRENT offset, not the one captured at keydown."""
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import TorpedoSystem
    assert nc._h.combat_live()                  # the mirror live (conftest)
    ship = ShipClass()
    sys_ = TorpedoSystem("Torpedoes")
    sys_.SetParentShip(ship)

    def walk_offset():
        # The walk's offset, as the native walk computes it (fire control
        # native only, M3; the deleted _live_held_offset's rule).
        return _h.combat_k1_walk_offset(handle_of(sys_))

    _sm.put(sys_, _held_offset=TGPoint3(0.0, 0.0, 0.0))          # captured at keydown
    assert walk_offset() == (0.0, 0.0, 0.0)               # off: held wins

    ship.set_manual_target_offset(TGPoint3(2.0, 0.0, 7.0))
    assert walk_offset() == (2.0, 0.0, 7.0)

    ship.UseTargetOffsetTG(0)
    assert walk_offset() == (0.0, 0.0, 0.0)


def _phaser_aim_point(ship, target):
    """K2's phaser aim point, the C answer (the kernel's
    combat_test_phaser_aim_point): (the world point, the locked
    subsystem's handle or None)."""
    import _dauntless_host as _h
    p, sub = _h.combat_test_phaser_aim_point(
        handle_of(ship), handle_of(target), False)
    return TGPoint3(*p), (None if sub == -1 else sub)


def _galaxy_target_at(x, y, z):
    from engine.appc.ships import ShipClass_Create
    t = ShipClass_Create("Galaxy")
    t.SetTranslateXYZ(x, y, z)
    return t


def test_phaser_aim_point_is_the_locked_subsystem_when_no_manual_offset():
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    ship = ShipClass()
    target = _galaxy_target_at(0.0, 100.0, 0.0)
    sub = ShipSubsystem("Bridge")
    _sm.put(sub, _position=TGPoint3(0.0, 0.0, 4.0))
    sub.SetParentShip(target)
    ship.SetTarget(target)
    ship.SetTargetSubsystem(sub)

    point, from_sub = _phaser_aim_point(ship, target)

    assert from_sub == handle_of(sub)
    expect = sub.GetWorldLocation()
    assert (point.x, point.y, point.z) == (expect.x, expect.y, expect.z)


def test_phaser_aim_point_is_target_centre_with_no_lock():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    target = _galaxy_target_at(0.0, 100.0, 0.0)
    point, from_sub = _phaser_aim_point(ship, target)
    assert from_sub is None
    assert (point.x, point.y, point.z) == (0.0, 100.0, 0.0)


def test_phaser_aim_point_uses_the_manual_offset_rotated_and_scaled():
    """Manual offset is target-local & unscaled: world = pos + R·(o·scale).
    Yaw the target 90° about Z so a body +X offset lands on world +Y."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    from engine.appc.math import TGMatrix3
    ship = ShipClass()
    target = _galaxy_target_at(0.0, 100.0, 0.0)
    rot = TGMatrix3()
    rot.MakeZRotation(math.pi / 2.0)
    target.SetMatrixRotation(rot)               # copied into the transform store
    sub = ShipSubsystem("Bridge")
    _sm.put(sub, _position=TGPoint3(0.0, 0.0, 4.0))
    sub.SetParentShip(target)
    ship.SetTarget(target)
    ship.SetTargetSubsystem(sub)
    ship.set_manual_target_offset(TGPoint3(2.0, 0.0, 0.0))

    point, from_sub = _phaser_aim_point(ship, target)

    assert from_sub is None                       # cursor pick, not the lock
    scale = float(target.GetScale())
    assert abs(point.x - 0.0) < 1e-6
    assert abs(point.y - (100.0 + 2.0 * scale)) < 1e-6
    assert abs(point.z - 0.0) < 1e-6


def test_advance_combat_routes_phaser_damage_at_the_manual_offset(monkeypatch):
    """End-to-end through the damage tick: the hit lands at the manual
    offset's world position. Observed through the hit's presentation
    (hit_feedback.present, its HIT_PRESENT delivered): a patched
    combat.apply_hit or _resolve_hit_point is not honoured (spec Part A;
    Stage 3b §4.2), so neither can be spied on."""
    from engine import host_loop
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import PhaserSystem, PhaserBank
    ship = ShipClass()
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    sys_ = PhaserSystem("Phasers")
    _sm.put(sys_, _max_condition=100.0)
    _sm.put(sys_, _condition=100.0)
    _sm.put(sys_, _disabled_percentage=0.75)
    sys_.TurnOn()
    b = PhaserBank("Bank0")
    _sm.put(b, _max_charge=5.0); _sm.put(b, _charge_level=5.0); _sm.put(b, _min_firing_charge=3.0)
    _sm.put(b, _max_damage=1.0); _sm.put(b, _max_damage_distance=1000.0)
    _sm.put(b, _max_condition=100.0); _sm.put(b, _condition=100.0); _sm.put(b, _disabled_percentage=0.25)
    sys_.AddChildSubsystem(b)
    ship.SetPhaserSystem(sys_)
    target = _galaxy_target_at(0.0, 100.0, 0.0)
    # One set: the interim cross-set weapon guard (system-frames Plan 2
    # Ruling 5) puts a setless target out of range.
    import App
    _v = App.SetClass_Create()
    obj_members.set_containing_set(ship, _v)
    obj_members.set_containing_set(target, _v)
    ship.SetTarget(target)
    ship.set_manual_target_offset(TGPoint3(0.0, 0.0, 5.0))
    sys_.StartFiring(target=target, offset=ship.GetTargetOffsetTG())
    assert b.IsFiring() == 1
    from tests.helpers.beams import prime_lit_banks
    prime_lit_banks(sys_)

    # Each hit's HIT_PRESENT inputs (native since Stage 9+10 Task D5).
    from tests.helpers.hit_present_spy import observe
    calls = observe(monkeypatch)

    host_loop._advance_combat([ship, target], dt=1.0 / 60, ship_instances=None)
    host_loop._combat_tick_boundary()

    seen = [(kw["ship"], kw["point"]) for kw in calls.hits]
    assert seen, "damage tick never landed a hit"
    assert seen[0][0] is target
    fp = seen[0][1]
    scale = float(target.GetScale())
    assert abs(fp.x) < 1e-6 and abs(fp.y - 100.0) < 1e-6
    assert abs(fp.z - 5.0 * scale) < 1e-6


# ── Task 4: cursor ray ───────────────────────────────────────────────────────

def _dist_point_to_ray(p, origin, d):
    v = (p[0] - origin[0], p[1] - origin[1], p[2] - origin[2])
    t = v[0] * d[0] + v[1] * d[1] + v[2] * d[2]
    c = (origin[0] + d[0] * t, origin[1] + d[1] * t, origin[2] + d[2] * t)
    return math.sqrt(sum((p[i] - c[i]) ** 2 for i in range(3)))


def test_cursor_ray_inverts_project_for_off_centre_points():
    """Round trip: project a world point with the SPV projection the reticle
    uses, feed the pixel back through cursor_ray, and the ray must pass
    through the point (this is what makes the pick land where the cursor
    is drawn). Off-axis camera so no axis-aligned shortcut passes."""
    from engine.manual_aim import AimCamera, cursor_ray
    from engine.ui.ship_property_viewer import project
    cam = AimCamera(eye=(10.0, -50.0, 20.0), target=(0.0, 100.0, 0.0),
                    up=(0.0, 0.0, 1.0), fov_y_rad=math.radians(60.0),
                    near=1.0, far=5000.0)
    viewport = (1600, 900)
    for world in ((0.0, 100.0, 0.0), (30.0, 140.0, -12.0), (-25.0, 80.0, 18.0)):
        sx, sy, _d, visible = project(world, cam, viewport)
        assert visible
        origin, direction = cursor_ray((sx, sy), viewport, cam)
        assert origin == cam.eye()
        assert abs(math.sqrt(sum(c * c for c in direction)) - 1.0) < 1e-9
        assert _dist_point_to_ray(world, origin, direction) < 1e-6


def test_cursor_ray_centre_pixel_is_the_camera_forward():
    from engine.manual_aim import AimCamera, cursor_ray
    cam = AimCamera(eye=(0.0, 0.0, 0.0), target=(0.0, 100.0, 0.0),
                    up=(0.0, 0.0, 1.0), fov_y_rad=math.radians(45.0),
                    near=1.0, far=5000.0)
    _o, d = cursor_ray((400.0, 300.0), (800, 600), cam)
    assert abs(d[0]) < 1e-9 and abs(d[1] - 1.0) < 1e-9 and abs(d[2]) < 1e-9


def test_cursor_ray_rejects_degenerate_inputs():
    from engine.manual_aim import AimCamera, cursor_ray
    cam = AimCamera(eye=(0.0, 0.0, 0.0), target=(0.0, 100.0, 0.0),
                    up=(0.0, 0.0, 1.0), fov_y_rad=math.radians(45.0),
                    near=1.0, far=5000.0)
    assert cursor_ray((1.0, 1.0), (0, 600), cam) is None
    same = AimCamera(eye=(0.0, 0.0, 0.0), target=(0.0, 0.0, 0.0),
                     up=(0.0, 0.0, 1.0), fov_y_rad=1.0, near=1.0, far=10.0)
    assert cursor_ray((1.0, 1.0), (800, 600), same) is None


# ── Task 5: per-tick pick / revert ───────────────────────────────────────────

class _Tcw:
    def __init__(self, on): self._on = on
    def GetMousePickFire(self): return 1 if self._on else 0


def _aim_fixture():
    """Player at origin looking +Y (camera = chase, behind the player), a
    Galaxy 100 GU ahead, cursor at screen centre, camera noted."""
    from engine import manual_aim
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    manual_aim.reset()
    player = ShipClass()
    target = _galaxy_target_at(0.0, 100.0, 0.0)
    sub = ShipSubsystem("Bridge")
    _sm.put(sub, _position=TGPoint3(0.0, 0.0, 4.0))
    sub.SetParentShip(target)
    player.SetTarget(target)
    player.SetTargetSubsystem(sub)
    cam = manual_aim.AimCamera(eye=(0.0, -20.0, 5.0), target=(0.0, 100.0, 0.0),
                               up=(0.0, 0.0, 1.0), fov_y_rad=math.radians(45.0),
                               near=1.0, far=5000.0)
    return manual_aim, player, target, cam


def test_update_stores_the_hull_hit_as_a_target_local_unscaled_offset():
    manual_aim, player, target, cam = _aim_fixture()
    traced = []
    def ray_trace(iid, origin, direction, max_dist):
        traced.append((iid, origin, direction, max_dist))
        return ((0.0, 90.0, 5.0), (0.0, -1.0, 0.0), 90.0)   # hull hit, world

    live = manual_aim.update(player=player, tcw=_Tcw(True),
                             ship_instances={target: 7}, is_exterior=True,
                             cursor_fb=(400.0, 300.0), viewport_fb=(800, 600),
                             cam=cam, ray_trace=ray_trace)

    assert live is True
    assert traced[0][0] == 7                       # traced the TARGET's hull
    assert traced[0][1] == cam.eye()
    assert traced[0][3] == cam.far
    assert player.is_using_target_offset()
    o = player.GetTargetOffsetTG()
    scale = float(target.GetScale())
    assert abs(o.x - 0.0) < 1e-6
    assert abs(o.y - (-10.0 / scale)) < 1e-6         # 90 - 100, unscaled
    assert abs(o.z - (5.0 / scale)) < 1e-6


def test_manual_pick_stored_as_hit_point():
    """Fire control native only, R5: a pick on a POSED hull is stored as the
    body point the ray hit -- not pulled back through the wing's hinge to
    the rest frame -- since aim points no longer follow articulated parts."""
    import importlib
    import sys
    import App
    from engine import manual_aim
    from engine.appc import articulation, combat, part_severance
    from _dauntless_host import combat_test_target_offset_world, handle_of
    manual_aim.reset()
    bop = App.ShipClass_Create("BoP")
    bop.SetScript("ships.BirdOfPrey")
    mod_name = "ships.Hardpoints.birdofprey"
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(bop.GetPropertySet())
    bop.SetupProperties()
    try:
        bop.SetTranslateXYZ(0.0, 100.0, 0.0)
        bop.SetScale(2.0)
        articulation.force_pose(bop, "cruise")
        lo, hi = articulation.part_boxes_for("birdofprey")["left wing"]
        pick = tuple(0.5 * (a + b) for a, b in zip(lo, hi))
        # The pick's world point, a plain body point (no mount): C's
        # target_offset_world (weapon_geometry.cc body_point_world).
        hit = TGPoint3(*combat_test_target_offset_world(
            handle_of(bop), pick, None))
        # The wing is posed, so a pull-back to rest would move the pick.
        assert part_severance.part_for_point("birdofprey", pick) \
            == "left wing"
        assert tuple(articulation.part_transform_point(
            bop, pick, authored=False)) != pick
        _m, player, _galaxy, cam = _aim_fixture()
        player.SetTarget(bop)

        def ray_trace(iid, origin, direction, max_dist):
            return ((hit.x, hit.y, hit.z), (0.0, -1.0, 0.0), 90.0)

        assert manual_aim.update(player=player, tcw=_Tcw(True),
                                 ship_instances={bop: 7}, is_exterior=True,
                                 cursor_fb=(400.0, 300.0),
                                 viewport_fb=(800, 600), cam=cam,
                                 ray_trace=ray_trace) is True
        dx, dy, dz = combat._body_frame_delta(bop, hit)
        o = player.GetTargetOffsetTG()
        assert (o.x, o.y, o.z) == (dx / 2.0, dy / 2.0, dz / 2.0)
        assert all(abs(a - b) < 1e-9 for a, b in zip((o.x, o.y, o.z), pick))
    finally:
        App.g_kModelPropertyManager.ClearLocalTemplates()


def test_update_reverts_to_the_subsystem_when_the_cursor_leaves_the_hull():
    manual_aim, player, target, cam = _aim_fixture()
    kw = dict(player=player, tcw=_Tcw(True), ship_instances={target: 7},
              is_exterior=True, cursor_fb=(400.0, 300.0),
              viewport_fb=(800, 600), cam=cam)
    manual_aim.update(ray_trace=lambda *a: ((0.0, 90.0, 5.0), (0.0, -1.0, 0.0), 90.0), **kw)
    assert player.is_using_target_offset()

    live = manual_aim.update(ray_trace=lambda *a: None, **kw)   # miss

    assert live is False
    assert player.is_using_target_offset() is False
    o = player.GetTargetOffsetTG()
    assert (o.x, o.y, o.z) == (0.0, 0.0, 4.0)      # back on the lock


def test_update_is_inert_when_the_flag_is_off_or_the_view_is_not_exterior():
    manual_aim, player, target, cam = _aim_fixture()
    calls = []
    hit = lambda *a: (calls.append(a) or ((0.0, 90.0, 5.0), (0.0, -1.0, 0.0), 90.0))
    base = dict(player=player, ship_instances={target: 7},
                cursor_fb=(400.0, 300.0), viewport_fb=(800, 600), cam=cam,
                ray_trace=hit)
    assert manual_aim.update(tcw=_Tcw(False), is_exterior=True, **base) is False
    assert manual_aim.update(tcw=_Tcw(True), is_exterior=False, **base) is False
    assert calls == []                              # never traced
    assert player.is_using_target_offset() is False


def test_update_drops_a_live_offset_when_the_flag_turns_off():
    manual_aim, player, target, cam = _aim_fixture()
    player.set_manual_target_offset(TGPoint3(1.0, 1.0, 1.0))
    manual_aim.update(player=player, tcw=_Tcw(False), ship_instances={target: 7},
                      is_exterior=True, cursor_fb=(0.0, 0.0), viewport_fb=(800, 600),
                      cam=cam, ray_trace=lambda *a: None)
    assert player.is_using_target_offset() is False


def test_update_only_picks_the_targeted_ship_never_a_bystander():
    """Assumption 2 in the spec: no retarget on hover. A hit on another
    ship's instance is not even attempted -- only the target's iid is traced."""
    manual_aim, player, target, cam = _aim_fixture()
    other = _galaxy_target_at(0.0, 60.0, 0.0)
    traced = []
    def ray_trace(iid, *a):
        traced.append(iid)
        return None
    manual_aim.update(player=player, tcw=_Tcw(True),
                      ship_instances={target: 7, other: 8}, is_exterior=True,
                      cursor_fb=(400.0, 300.0), viewport_fb=(800, 600),
                      cam=cam, ray_trace=ray_trace)
    assert traced == [7]
    assert player.GetTarget() is target


def test_update_with_no_target_or_no_instance_reverts_without_tracing():
    manual_aim, player, target, cam = _aim_fixture()
    player.set_manual_target_offset(TGPoint3(1.0, 1.0, 1.0))
    traced = []
    manual_aim.update(player=player, tcw=_Tcw(True), ship_instances={},
                      is_exterior=True, cursor_fb=(400.0, 300.0),
                      viewport_fb=(800, 600), cam=cam,
                      ray_trace=lambda *a: traced.append(a))
    assert traced == [] and player.is_using_target_offset() is False
    player.SetTarget(None)
    assert manual_aim.update(player=player, tcw=_Tcw(True), ship_instances={target: 7},
                             is_exterior=True, cursor_fb=(400.0, 300.0),
                             viewport_fb=(800, 600), cam=cam,
                             ray_trace=lambda *a: traced.append(a)) is False
    assert traced == []


def test_note_camera_is_data_only_and_read_by_update_by_default():
    manual_aim, player, target, cam = _aim_fixture()
    assert manual_aim.last_camera() is None
    manual_aim.note_camera(cam.eye(), cam.target, cam.up(), cam.fov_y_rad, cam.near, cam.far)
    noted = manual_aim.last_camera()
    assert noted.eye() == cam.eye() and noted.far == cam.far
    assert player.is_using_target_offset() is False           # no mutation
    seen = []
    manual_aim.update(player=player, tcw=_Tcw(True), ship_instances={target: 7},
                      is_exterior=True, cursor_fb=(400.0, 300.0),
                      viewport_fb=(800, 600),
                      ray_trace=lambda iid, o, d, m: seen.append(o) or None)
    assert seen == [cam.eye()]                                 # used the noted cam


def test_host_io_cursor_pos_is_none_headless(monkeypatch):
    from engine import host_io
    monkeypatch.setattr(host_io, "_h", None)
    assert host_io.cursor_pos() is None


# ── Task 6: host-loop wiring (source-level guard; the loop body is not
#    unit-callable). Ordering is the point: the pick is a SIM-side mutation
#    that runs next to the key pollers, and the camera note is RENDER-side
#    data only, after r.set_camera.

def _host_loop_src():
    import inspect
    from engine import host_loop
    return inspect.getsource(host_loop)


def test_host_loop_runs_manual_aim_update_in_the_sim_block():
    src = _host_loop_src()
    i_poll = src.index("_poll_fire_keys(_h, input_map)")
    i_upd = src.index("manual_aim.update(")
    i_weap = src.index("_advance_weapons(_ships_this_tick, TICK_DT)")
    assert i_poll < i_upd < i_weap, "update must run after the key pollers and before the weapon tick"
    body = src[i_upd: i_upd + 400]
    assert "is_exterior=view_mode.is_exterior" in body
    assert "tcw=" in body and "player=player" in body


# The note reads the same lens local as the exterior _push_space_camera.
_NOTE_CAMERA_CALL = "manual_aim.note_camera(eye, target, up_vec, _scene_fov,"


def _assert_scene_fov_is_the_exterior_lens(src):
    """`_scene_fov` is assigned once, falling back to the speed-linked
    effective FOV whenever the cinematic director is not drawing."""
    import re
    flat = re.sub(r"\s+", " ", src)
    assert ("_scene_fov = (_cine_pose[3] if _cine_pose is not None "
            "else director.effective_fov_y_rad)") in flat
    assert flat.count("_scene_fov =") == 1


def test_host_loop_notes_the_camera_after_the_exterior_set_camera():
    src = _host_loop_src()
    # The exterior camera goes to the renderer through _push_space_camera
    # (render space, system-frames Plan 3 Task 6) -- same arguments, in view
    # coordinates, which is what note_camera must see too.
    # Both read the frame's lens `_scene_fov` (the cinematic director's fov
    # while it draws, else director.effective_fov_y_rad; pinned by
    # _assert_scene_fov_is_the_exterior_lens).
    _assert_scene_fov_is_the_exterior_lens(src)
    anchor = ("_push_space_camera(r, eye, target, up_vec, _scene_fov,\n"
              "                                   SCENE_NEAR_GU, SCENE_FAR_GU)")
    i_cam = src.index(anchor)
    i_note = src.index(_NOTE_CAMERA_CALL)
    # A 600-character proximity budget, which is a proxy for "these two calls
    # sit together". Keep prose out of the gap: the note_camera argument-order
    # contract lives in note_camera's own docstring, where every call site
    # reads it, not here where only this one does.
    assert i_cam < i_note < i_cam + 600


def test_host_loop_notes_the_camera_with_the_same_frustum_in_the_same_order():
    """note_camera(eye, target, up, fov_y_rad, near, far) is POSITIONAL, so
    naming the right two constants is not enough -- they have to be in the
    right order. Swapping them sets cam.far = 1.0, and cam.far is the ray's
    max_dist (manual_aim.update -> ray_trace(..., cam.far)), so every pick
    TRUNCATES at 1 GU and Manual Aim misses every hull at every range while
    still reporting itself live. Hence the ordered substring, not two
    independent `in` checks."""
    src = _host_loop_src()
    _assert_scene_fov_is_the_exterior_lens(src)
    i_note = src.index(_NOTE_CAMERA_CALL)
    call = src[i_note: src.index(")", i_note) + 1]
    assert "SCENE_NEAR_GU, SCENE_FAR_GU" in call


def test_host_loop_resets_manual_aim_on_tcw_reset():
    src = _host_loop_src()
    i_tcw = src.index("_TCW._instance = None")
    i_reset = src.index("manual_aim.reset()")
    assert i_tcw < i_reset < i_tcw + 400


# ── Task 7: the H key ────────────────────────────────────────────────────────

def _tcw_with_tactical_menu():
    """Minimal Felix menu with the 'Manual Aim' button, registered on a fresh
    TCW -- the shape Bridge.TacticalMenuHandlers.CreateMenus produces live
    (see tests/unit/test_cutscene_menu_drop.py::_wired_officer)."""
    import App
    from engine.appc.windows import TacticalControlWindow
    from engine.appc.characters import STTopLevelMenu_CreateW
    TacticalControlWindow._instance = None
    tcw = TacticalControlWindow.GetInstance()
    db = App.g_kLocalizationManager.Load("data/TGL/Bridge Menus.tgl")
    menu = STTopLevelMenu_CreateW(db.GetString("Tactical"))
    btn = App.STButton_CreateW(db.GetString("Manual Aim"))
    btn.SetAutoChoose(1)
    btn.SetChosen(0)
    btn.SetChoosable(1)
    menu.AddChild(btn)
    tcw.SetTacticalMenu(menu)
    App.g_kLocalizationManager.Unload(db)
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)
    return tcw, btn


def test_h_keydown_toggles_mouse_pick_fire_end_to_end(monkeypatch):
    """OnKeyDown(WC_H) -> DefaultKeyboardBinding (WC_H -> ET_INPUT_TOGGLE_
    PICK_FIRE) -> SDK TacticalControlHandlers.TogglePickFire on the TCW ->
    button chosen + SetMousePickFire(1). Second press turns it off."""
    import App
    from engine import manual_aim
    import Bridge.TacticalMenuHandlers as T
    monkeypatch.setattr(T, "UpdateOrders", lambda *a, **k: None)  # needs the full order panes
    # tests/conftest.py's autouse fixture already registers the keyboard-binding
    # handler; a second registration dispatches TogglePickFire twice per press.
    tcw, btn = _tcw_with_tactical_menu()
    App.TopWindow_GetTopWindow().ForceTacticalVisible()
    manual_aim.register_toggle_handler(tcw)
    import KeyConfig, DefaultKeyboardBinding
    KeyConfig.MapScancodes()
    DefaultKeyboardBinding.Initialize()

    App.g_kInputManager.OnKeyDown(App.WC_H)
    assert tcw.GetMousePickFire() == 1
    assert btn.IsChosen() == 1

    App.g_kInputManager.OnKeyDown(App.WC_H)
    assert tcw.GetMousePickFire() == 0
    assert btn.IsChosen() == 0


def test_register_toggle_handler_is_idempotent(monkeypatch):
    """TCW reset runs once per mission (re)load; a double registration
    would toggle twice per press and never turn the mode on."""
    import App
    from engine import manual_aim
    import Bridge.TacticalMenuHandlers as T
    monkeypatch.setattr(T, "UpdateOrders", lambda *a, **k: None)
    # tests/conftest.py's autouse fixture already registers the keyboard-binding
    # handler; a second registration dispatches TogglePickFire twice per press.
    tcw, btn = _tcw_with_tactical_menu()
    App.TopWindow_GetTopWindow().ForceTacticalVisible()
    manual_aim.register_toggle_handler(tcw)
    manual_aim.register_toggle_handler(tcw)
    import KeyConfig, DefaultKeyboardBinding
    KeyConfig.MapScancodes()
    DefaultKeyboardBinding.Initialize()
    App.g_kInputManager.OnKeyDown(App.WC_H)
    assert tcw.GetMousePickFire() == 1


def test_fire_key_poller_forwards_h_as_wc_h(monkeypatch):
    """_poll_fire_keys owns the H row (edge-detected like F/X/G) and
    _owned_glfw_keys lists it so the raw poller never double-delivers."""
    from engine import host_loop, host_io, input_map as im
    import App
    imap = im.InputMap()
    down = {imap.code("manual_aim"): True}
    monkeypatch.setattr(host_io, "key_state", lambda k: down.get(k, False))
    monkeypatch.setattr(host_loop, "_modifier_state", lambda h: (False, False, False))
    host_loop._fn_key_prev.clear()
    got = []
    monkeypatch.setattr(App.g_kInputManager, "OnKeyDown", lambda wc: got.append(wc))
    monkeypatch.setattr(App.g_kInputManager, "OnKeyUp", lambda wc: None)

    host_loop._poll_fire_keys(None, imap)

    assert App.WC_H in got
    assert imap.code("manual_aim") in host_loop._owned_glfw_keys(imap)


def test_host_loop_registers_the_toggle_on_tcw_reset():
    src = _host_loop_src()
    i_init = src.index("TacticalInterfaceHandlers.Initialize(_fresh_tcw)")
    i_reg = src.index("manual_aim.register_toggle_handler(_fresh_tcw)")
    assert i_init < i_reg < i_init + 900


# ── Task 8: Felix's button ───────────────────────────────────────────────────

def test_clicking_manual_aim_in_felixs_menu_sets_mouse_pick_fire(monkeypatch):
    """The SDK path with no keyboard: crew-menu click -> ET_FIRE at the
    Tactical menu -> Bridge.TacticalMenuHandlers.Fire -> UpdateManualAim ->
    SetMousePickFire(IsChosen())."""
    import App
    import json
    from engine.ui.crew_menu_panel import CrewMenuPanel
    from engine.appc.tg_ui.widgets import ensure_widget_id
    import Bridge.TacticalMenuHandlers as T
    from engine.core.game import Game, _set_current_game
    from engine.appc.ships import ShipClass
    monkeypatch.setattr(T, "UpdateOrders", lambda *a, **k: None)
    monkeypatch.setattr(T, "UpdateOrderMenus", lambda *a, **k: None)
    monkeypatch.setattr(T, "CheckFiring", lambda *a, **k: None)
    # TacticalMenuHandlers.Fire returns early with no current player.
    game = Game()
    game.SetPlayer(ShipClass())
    _set_current_game(game)
    tcw, btn = _tcw_with_tactical_menu()
    menu = tcw.GetTacticalMenu()
    evt = App.TGIntEvent_Create()
    evt.SetEventType(App.ET_FIRE)
    evt.SetDestination(menu)
    btn.SetActivationEvent(evt)
    menu.AddPythonFuncHandlerForInstance(App.ET_FIRE, "Bridge.TacticalMenuHandlers.Fire")
    tcw.AddMenuToList(menu)
    panel = CrewMenuPanel()
    panel.render_payload()

    panel.dispatch_event(f"click:{ensure_widget_id(btn)}")
    assert tcw.GetMousePickFire() == 1
    data = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    assert data["menus"][0]["children"][0]["chosen"] is True

    panel.dispatch_event(f"click:{ensure_widget_id(btn)}")
    assert tcw.GetMousePickFire() == 0
    _set_current_game(None)


# ── Task 9: drop on the bridge ───────────────────────────────────────────────

def _armed_manual_aim():
    import App
    tcw, btn = _tcw_with_tactical_menu()
    btn.SetChosen(1)
    tcw.SetMousePickFire(1)
    return App.TopWindow_GetTopWindow(), tcw, btn


def test_drop_mode_clears_flag_and_button_only_when_bridge_visible():
    from engine import manual_aim
    top, tcw, btn = _armed_manual_aim()
    top.ForceTacticalVisible()
    manual_aim.drop_mode()
    assert tcw.GetMousePickFire() == 1 and btn.IsChosen() == 1    # tactical: untouched
    top._bridge_visible, top._tactical_visible = True, False       # flip flags silently
    manual_aim.drop_mode()
    assert tcw.GetMousePickFire() == 0 and btn.IsChosen() == 0


def test_drop_mode_survives_a_tcw_without_a_tactical_menu():
    from engine import manual_aim
    from engine.appc.windows import TacticalControlWindow
    import App
    TacticalControlWindow._instance = None
    tcw = TacticalControlWindow.GetInstance()
    tcw.SetMousePickFire(1)
    App.TopWindow_GetTopWindow().ForceBridgeVisible()
    manual_aim.drop_mode()                       # must not raise (GetTacticalMenu() is None)
    assert tcw.GetMousePickFire() == 0


def test_flipping_to_the_bridge_drops_manual_aim():
    """BridgeHandlers.GotFocus (:336) -> DropOutOfManualFireMode on every
    tactical -> bridge flip; the reverse flip leaves it alone."""
    top, tcw, btn = _armed_manual_aim()
    top.ForceTacticalVisible()
    top.ToggleBridgeAndTactical()                # -> bridge
    assert top.IsBridgeVisible() and tcw.GetMousePickFire() == 0 and btn.IsChosen() == 0
    btn.SetChosen(1); tcw.SetMousePickFire(1)
    top.ToggleBridgeAndTactical()                # -> tactical
    assert tcw.GetMousePickFire() == 1
    top.ForceBridgeVisible()
    assert tcw.GetMousePickFire() == 0


def test_cutscene_start_on_the_bridge_drops_manual_aim():
    top, tcw, btn = _armed_manual_aim()
    top.ForceBridgeVisible()
    btn.SetChosen(1); tcw.SetMousePickFire(1)
    top.StartCutscene(1.0, 0.125, 1)
    assert tcw.GetMousePickFire() == 0 and btn.IsChosen() == 0
    top.EndCutscene(1.0)


# ── Regression: SWIG's two-arg SetChosen, reached through the real SDK ──────

def test_h_press_through_real_update_orders_does_not_raise(capsys):
    """CRITICAL: turning Manual Aim ON makes Bridge.TacticalMenuHandlers.
    UpdateOrderMenus' bAttackToggle branch reachable, and that branch calls
    the SWIG two-arg form `pDestroyButton.SetChosen(0, 0)`
    (TacticalMenuHandlers.py:1499). Runs the SDK COMPLETELY UNPATCHED --
    UpdateOrders, UpdateOrderMenus and CheckFiring all execute for real --
    against a bridge built by the real LoadBridge.Load, so this proves the
    fix against the actual call site, not a stand-in.

    Reuses tests/integration/test_warp_clears_target_on_arrival.py's
    _bridge_world/_combat_scene fixtures: they are the only helpers in the
    suite that load a real bridge with the real Bridge.TacticalMenuHandlers
    order panes populated (_tcw_with_tactical_menu() above builds a bare
    menu with none of that, which is why the existing end-to-end test needs
    UpdateOrders monkeypatched)."""
    import App
    from engine import manual_aim
    from engine.appc.input import register_input_handlers
    from engine.appc.windows import TacticalControlWindow
    from engine.core.game import _set_current_game
    from tests.integration.test_warp_clears_target_on_arrival import (
        _bridge_world, _combat_scene)

    try:
        mission = _bridge_world()
        _combat_scene(mission)  # player + enemy in a set, player targeting enemy
        # _bridge_world() clears App.g_kEventManager's broadcast-handler tables
        # (including the conftest autouse fixture's own input registration)
        # AFTER LoadBridge -- pressing H below needs it back, exactly once.
        register_input_handlers(App.g_kEventManager)

        top = App.TopWindow_GetTopWindow()
        top.ForceTacticalVisible()
        tcw = TacticalControlWindow.GetInstance()
        manual_aim.register_toggle_handler(tcw)
        App.g_kKeyboardBinding.SetDefaultDestination(tcw)
        import KeyConfig, DefaultKeyboardBinding
        KeyConfig.MapScancodes()
        DefaultKeyboardBinding.Initialize()

        db = App.g_kLocalizationManager.Load("data/TGL/Bridge Menus.tgl")
        btn = App.STButton_Cast(tcw.GetTacticalMenu().GetButtonW(db.GetString("Manual Aim")))
        App.g_kLocalizationManager.Unload(db)

        App.g_kInputManager.OnKeyDown(App.WC_H)   # turn Manual Aim ON
        assert tcw.GetMousePickFire() == 1
        assert btn.IsChosen() == 1

        App.g_kInputManager.OnKeyDown(App.WC_H)   # turn Manual Aim OFF
        assert tcw.GetMousePickFire() == 0
        assert btn.IsChosen() == 0

        captured = capsys.readouterr()
        assert "TypeError" not in captured.err, captured.err
    finally:
        # This is the only test in the suite that loads a REAL bridge (via
        # _bridge_world) from outside tests/integration/test_warp_clears_
        # target_on_arrival.py, whose own tests always call _bridge_world()
        # again before touching TacticalControlWindow.GetInstance() -- so
        # nothing there ever observes this file's leftover singleton. This
        # file's neighbours (and test_crew_menu_panel.py, collected right
        # after it in a full run) build their own bare TCW via GetInstance()
        # and assume a fresh one; without this reset the leaked real
        # "Tactical" menu shadows their synthetic one (proven live: it made
        # test_opening_menu_fires_acknowledgement resolve speaker "Felix"
        # instead of the synthetic menu's own "Tactical"). Mirrors the reset
        # _bridge_world() itself runs at ITS start.
        TacticalControlWindow._instance = None
        App.g_kSetManager._sets.clear()
        _set_current_game(None)
        manual_aim.reset()


# ── Cursor shape: crosshair while Manual Aim is live in the exterior view ────

def test_desired_cursor_shape_is_crosshair_only_in_exterior_with_flag_on():
    from engine import manual_aim
    assert manual_aim.desired_cursor_shape(tcw=_Tcw(True), is_exterior=True, ui_open=False) == "crosshair"
    assert manual_aim.desired_cursor_shape(tcw=_Tcw(False), is_exterior=True, ui_open=False) == "arrow"
    assert manual_aim.desired_cursor_shape(tcw=_Tcw(True), is_exterior=False, ui_open=False) == "arrow"
    assert manual_aim.desired_cursor_shape(tcw=_Tcw(True), is_exterior=True, ui_open=True) == "arrow"
    assert manual_aim.desired_cursor_shape(tcw=None, is_exterior=True, ui_open=False) == "arrow"


def test_sync_cursor_shape_only_calls_the_host_on_a_change():
    from engine import manual_aim
    manual_aim.reset()
    calls = []
    kw = dict(is_exterior=True, ui_open=False, set_shape=calls.append)
    manual_aim.sync_cursor_shape(tcw=_Tcw(True), **kw)
    manual_aim.sync_cursor_shape(tcw=_Tcw(True), **kw)     # unchanged: no call
    manual_aim.sync_cursor_shape(tcw=_Tcw(False), **kw)
    assert calls == ["crosshair", "arrow"]


def test_reset_forgets_the_last_cursor_shape_so_the_next_sync_reapplies():
    from engine import manual_aim
    manual_aim.reset()
    calls = []
    manual_aim.sync_cursor_shape(tcw=_Tcw(True), is_exterior=True, ui_open=False, set_shape=calls.append)
    manual_aim.reset()
    manual_aim.sync_cursor_shape(tcw=_Tcw(False), is_exterior=True, ui_open=False, set_shape=calls.append)
    assert calls == ["crosshair", "arrow"]


def test_host_io_set_cursor_shape_is_soft_guarded(monkeypatch):
    """A stale .so without the binding must degrade to a no-op, not raise."""
    import types
    from engine import host_io
    monkeypatch.setattr(host_io, "_h", types.SimpleNamespace())
    host_io.set_cursor_shape("crosshair")          # no attribute: silent
    seen = []
    monkeypatch.setattr(host_io, "_h", types.SimpleNamespace(set_cursor_shape=seen.append))
    host_io.set_cursor_shape("crosshair")
    assert seen == ["crosshair"]


def test_host_loop_syncs_the_cursor_shape_every_frame():
    src = _host_loop_src()
    i_mark = src.index('frame_profiler.mark("ui_panels")')
    i_sync = src.index("manual_aim.sync_cursor_shape(")
    assert i_mark < i_sync < i_mark + 700
    body = src[i_sync: i_sync + 300]
    assert "ui_open=pause.is_open" in body and "is_exterior=view_mode.is_exterior" in body


def test_update_reverts_on_a_planet_target_without_the_catch_all(monkeypatch):
    """Stage 4d (R1): a target with no IsDead of its own (a planet) reads as
    dead and drops Manual Aim without tracing, as when TGObject's catch-all
    answered IsDead() with a truthy stub (the native fire-control kernels
    answer the same: k1_fire_control.cc object_dead)."""
    from engine.appc.planet import Planet
    manual_aim, player, target, cam = _aim_fixture()
    planet = Planet(90.0, "planet.nif")
    player.SetTarget(planet)
    player.set_manual_target_offset(TGPoint3(1.0, 1.0, 1.0))
    traced = []
    live = manual_aim.update(player=player, tcw=_Tcw(True),
                             ship_instances={planet: 9}, is_exterior=True,
                             cursor_fb=(400.0, 300.0), viewport_fb=(800, 600),
                             cam=cam, ray_trace=lambda *a: traced.append(a))
    assert live is False
    assert traced == []
    assert player.is_using_target_offset() is False
