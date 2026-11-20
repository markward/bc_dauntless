"""The native VFX tables' own surface (native App layer Stage 9+10, Task D2;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§7.2 D2): native/src/host/vfx_tables.{h,cc}, vfx_bindings.{h,cc}.

The behaviour (every table, every feed, tick by tick) is the R10 vectors'
(tests/unit/test_presentation_feed_vectors.py). Here: the per-frame calls
are C bindings that run no Python at all, with every table full -- the
ageing, the explosion births, the camera decay and shake, and the feeds --
and the births read the store through the ship's row, never a Python
GetWorldLocation (the Appc contract: no override is honoured)."""
import sys

import pytest

import App
import _dauntless_host as _h
from engine.appc import (camera_shake, explosion_lights, hit_vfx,
                         native_combat, shockwaves, warp_in_flash)
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from tests.helpers.unresolved_frame import unresolve_frame
from tests.helpers.viewed_set import release_viewed_set, viewed_set


def _python_frames(fn):
    """The Python functions entered while fn() runs (sys.setprofile sees
    every Python frame; a C call is a 'c_call', not counted)."""
    entered = []
    own = getattr(fn, "__code__", None)

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code is not own:
            entered.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return entered


@pytest.fixture(autouse=True)
def _clean():
    def clear():
        hit_vfx.reset()
        shockwaves.reset()
        warp_in_flash.reset()
        explosion_lights.reset()
        camera_shake.reset()
    clear()
    yield
    clear()
    release_viewed_set()


def test_the_per_frame_entry_points_are_c_bindings():
    builtin = type(len)
    for fn in (hit_vfx.spawn, hit_vfx.update_ages, hit_vfx.reset,
               shockwaves.spawn, shockwaves.advance, shockwaves.reset,
               warp_in_flash.advance, warp_in_flash.reset,
               warp_in_flash.spawned_count,
               explosion_lights.register, explosion_lights.register_at,
               explosion_lights.advance, explosion_lights.reset,
               camera_shake.apply_kick, camera_shake.update,
               camera_shake.perturb, camera_shake.reset,
               camera_shake.get_energy, camera_shake.enabled,
               camera_shake.set_enabled):
        assert type(fn) is builtin, fn


def _full_tables():
    pSet = viewed_set()
    ship = App.ShipClass_Create()
    pSet.AddObjectToSet(ship, "Dying")
    ship.SetTranslateXYZ(3.0, 4.0, 5.0)
    hit_vfx.spawn(TGPoint3(1.0, 0.0, 0.0), normal=TGPoint3(0.0, 0.0, 1.0),
                  pSet=pSet)
    hit_vfx.spawn(TGPoint3(2.0, 0.0, 0.0), spark_count=4, pSet=pSet)
    shockwaves.spawn((0.0, 1.0, 0.0), 5.0, 1.4, pSet=pSet)
    warp_in_flash.spawn(pSet, (0.0, 0.0, 2.0), (0.0, 1.0, 0.0), 2.0, 1.5)
    explosion_lights.register(ship, size_gu=2.0, count=3, spacing_s=0.0,
                              life_s=1.0)
    explosion_lights.register_at((9.0, 0.0, 0.0), pSet, size_gu=1.0,
                                 life_s=1.0)
    camera_shake.apply_kick(40.0)
    return pSet, ship


def test_a_frame_of_the_vfx_tables_runs_no_python():
    _full_tables()
    ctx = native_combat._vfx_ctx({})    # built outside the probe

    def frame():
        for _ in range(3):
            hit_vfx.update_ages(1.0 / 60.0)
            shockwaves.advance(1.0 / 60.0)
            explosion_lights.advance(1.0 / 60.0)
            camera_shake.update(1.0 / 60.0)
            warp_in_flash.advance(1.0 / 60.0)
            camera_shake.perturb((0.0, 0.0, 50.0), (0.0, 0.0, 0.0),
                                 (0.0, 1.0, 0.0))
            _h.vfx_feed(ctx)

    assert _python_frames(frame) == []
    # Not vacuous: births happened and every feed carried something.
    assert len(_h.explosion_lights_rows()[1]) == 4   # 3 born + 1 fixed
    assert len(_h.hit_vfx_debug()) == 2
    assert len(_h.shockwaves_debug()) == 1
    assert len(_h.warp_in_flashes_debug()) == 1


def test_the_probe_sees_a_readback_enter_python():
    """The probe above can see Python: snapshot() is a Python readback."""
    _full_tables()
    assert "snapshot" in _python_frames(lambda: hit_vfx.snapshot())


def test_a_birth_reads_the_store_not_a_python_get_world_location():
    """The Appc contract: a subclass's GetWorldLocation is not called; the
    birth reads the ship's store position through its row."""
    called = []

    class _Patched(ShipClass):
        def GetWorldLocation(self):
            called.append(1)
            return TGPoint3(-1.0, -1.0, -1.0)

    pSet = viewed_set()
    ship = _Patched()
    pSet.AddObjectToSet(ship, "Patched")
    ship.SetTranslateXYZ(7.0, 8.0, 9.0)
    explosion_lights.register(ship, size_gu=1.0, count=1, spacing_s=1.0,
                              life_s=1.0)
    assert _python_frames(lambda: explosion_lights.advance(0.1)) == []
    assert called == []
    (blast,) = _h.explosion_lights_rows()[1]
    assert blast[0] == (7.0, 8.0, 9.0) and blast[1] is pSet


def test_the_shake_perturbation_is_the_python_formula_bit_for_bit():
    """camera_shake.perturb's C body against the deleted Python body, kept
    here as the oracle (libm sin / cos / exp / sqrt, no contraction)."""
    import math

    def oracle(energy, phase, eye, target, up):
        amp = camera_shake.ANGULAR_GAIN * energy
        yaw = amp * (math.sin(phase * 47.1) +
                     0.5 * math.sin(phase * 113.7 + 1.3))
        pitch = amp * (math.sin(phase * 59.3 + 0.7) +
                       0.5 * math.sin(phase * 91.1 + 2.1))
        lat = camera_shake.LATERAL_GAIN * energy * math.sin(phase * 31.5)
        fx, fy, fz = (target[0] - eye[0], target[1] - eye[1],
                      target[2] - eye[2])
        flen = math.sqrt(fx * fx + fy * fy + fz * fz)
        fx, fy, fz = fx / flen, fy / flen, fz / flen
        rx = fy * up[2] - fz * up[1]
        ry = fz * up[0] - fx * up[2]
        rz = fx * up[1] - fy * up[0]
        rlen = math.sqrt(rx * rx + ry * ry + rz * rz)
        rx, ry, rz = rx / rlen, ry / rlen, rz / rlen
        cy, sy = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        f2 = (fx * cy - rx * sy, fy * cy - ry * sy, fz * cy - rz * sy)
        f3 = tuple(f2[k] * cp + up[k] * sp for k in range(3))
        t = tuple(eye[k] + f3[k] * flen for k in range(3))
        r = (rx, ry, rz)
        e = tuple(eye[k] + r[k] * lat for k in range(3))
        t = tuple(t[k] + r[k] * lat for k in range(3))
        return e, t

    eye, target, up = (1.5, -2.25, 80.0), (0.3, 0.7, -1.1), (0.0, 1.0, 0.0)
    camera_shake.apply_kick(33.0)
    for _ in range(25):
        camera_shake.update(1.0 / 60.0)
        energy, phase = _h.camera_shake_state()
        e, t, u = camera_shake.perturb(eye, target, up)
        assert (e, t) == oracle(energy, phase, eye, target, up)
        assert u is up


def test_the_decay_is_the_python_formula_bit_for_bit():
    import math
    camera_shake.apply_kick(17.0)
    energy, phase = 17.0 / 50.0, 0.0
    for dt in (1.0 / 60.0, 0.013, 0.25, 1.0 / 144.0):
        camera_shake.update(dt)
        energy *= math.exp(-dt / camera_shake.TAU)
        phase += dt
        assert _h.camera_shake_state() == (energy, phase)


def test_the_tables_hold_no_python_reference():
    """A table entry names its set and ship by row handle: adding entries
    takes no reference to either (nothing for the collector to traverse)."""
    pSet = App.SetClass_Create()
    ship = App.ShipClass_Create()
    pSet.AddObjectToSet(ship, "Dying")
    before = sys.getrefcount(pSet), sys.getrefcount(ship)
    hit_vfx.spawn(TGPoint3(1.0, 0.0, 0.0), pSet=pSet)
    shockwaves.spawn((0.0, 1.0, 0.0), 5.0, 1.4, pSet=pSet)
    warp_in_flash.spawn(pSet, (0.0, 0.0, 2.0), (0.0, 1.0, 0.0), 2.0, 1.5)
    explosion_lights.register(ship, size_gu=2.0, count=2, spacing_s=0.05,
                              life_s=1.0)
    explosion_lights.register_at((9.0, 0.0, 0.0), pSet, size_gu=1.0,
                                 life_s=1.0)
    explosion_lights.advance(0.01)
    assert (sys.getrefcount(pSet), sys.getrefcount(ship)) == before
    # ... and reads them back through the row object table.
    assert _h.hit_vfx_rows()[0][9] is pSet
    assert _h.explosion_lights_rows()[0][0][0] is ship


def _unresolved_set(monkeypatch):
    """A live set whose row frame is UNRESOLVED: frames.frame_of raised at
    its door (native_combat.push_set_frame; Stage 11+12 Task A3)."""
    stray = App.SetClass_Create()
    unresolve_frame(monkeypatch, stray)
    return stray


def test_a_set_outside_the_manager_is_framed_as_frames_py_frames_it():
    """Since the frames moved onto the Set rows (Stage 11+12 Task A3), a
    live set outside the set manager has its frame like any other: an
    unmapped one is its own frame, outside the view's, so its hit,
    shockwave, flash and explosion light are dropped UNCOUNTED, exactly as
    frames.to_render drops them; the rest drawn."""
    viewed = viewed_set()
    stray = App.SetClass_Create()              # never added to the manager
    native_combat.reset_vfx_feed_counts()
    for pSet in (viewed, stray):
        hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), pSet=pSet)
        shockwaves.spawn((0.0, 0.0, 0.0), 1.0, 1.0, pSet=pSet)
        warp_in_flash.spawn(pSet, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 1.0, 1.0)
        explosion_lights.register_at((0.0, 0.0, 0.0), pSet, size_gu=1.0,
                                     life_s=1.0)
    explosion_lights.advance(0.05)             # out of the dark first frame
    assert native_combat.vfx_feed() is True
    assert native_combat.torpedo_feed(None, {}, None) is True
    assert len(_h.hit_vfx_debug()) == len(_h.shockwaves_debug()) == \
        len(_h.warp_in_flashes_debug()) == len(_h.dynamic_lights_debug()) == 1
    assert not any(native_combat.vfx_feed_counts()["skips"].values())


def test_an_entry_in_an_unresolved_frame_is_skipped_and_counted(monkeypatch):
    """A live set whose row frame is unresolved (frames.frame_of raised at
    its door, where Python's to_render would raise): its hit, shockwave,
    flash and explosion light are dropped and counted, the rest drawn."""
    viewed = viewed_set()
    stray = _unresolved_set(monkeypatch)
    native_combat.reset_vfx_feed_counts()
    for pSet in (viewed, stray):
        hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), pSet=pSet)
        shockwaves.spawn((0.0, 0.0, 0.0), 1.0, 1.0, pSet=pSet)
        warp_in_flash.spawn(pSet, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 1.0, 1.0)
        explosion_lights.register_at((0.0, 0.0, 0.0), pSet, size_gu=1.0,
                                     life_s=1.0)
    explosion_lights.advance(0.05)             # out of the dark first frame
    assert native_combat.vfx_feed() is True
    assert native_combat.torpedo_feed(None, {}, None) is True
    assert len(_h.hit_vfx_debug()) == len(_h.shockwaves_debug()) == \
        len(_h.warp_in_flashes_debug()) == len(_h.dynamic_lights_debug()) == 1
    skips = native_combat.vfx_feed_counts()["skips"]
    assert {k: v for k, v in skips.items() if v} == {
        "hit_vfx_frames": 1, "shockwaves_frames": 1, "warp_in_frames": 1,
        "explosion_frames": 1}
    native_combat.reset_vfx_feed_counts()
    assert not any(native_combat.vfx_feed_counts()["skips"].values())


def test_the_frames_skip_is_logged_as_an_unresolved_frame(capsys,
                                                          monkeypatch):
    """The "frames" skip's one stderr line says what it is (an entry in a
    set whose frame is unresolved), not "the mirror cannot answer"."""
    viewed_set()
    stray = _unresolved_set(monkeypatch)
    native_combat.reset_vfx_feed_counts()
    native_combat._logged_once.discard(("vfx feed", "hit_vfx_frames"))
    hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), pSet=stray)
    capsys.readouterr()
    assert native_combat.vfx_feed() is True
    err = capsys.readouterr().err
    line = [ln for ln in err.splitlines() if "hit_vfx_frames" in ln]
    assert len(line) == 1, err
    assert "cannot answer" not in line[0], line
    assert "frame is unresolved" in line[0], line


class _BadBool:
    def __bool__(self):
        raise ValueError("no truth here")


def test_set_enabled_raises_the_argument_s_bool_error_and_changes_nothing():
    """D2 review Low-2: bool(on) raising is that error, raised cleanly
    (Python's `bool(on)`), and the shake keeps its setting -- not a
    disabled shake and a pending error."""
    camera_shake.set_enabled(True)
    with pytest.raises(ValueError, match="no truth here"):
        camera_shake.set_enabled(_BadBool())
    assert camera_shake.enabled() is True


def test_a_fractional_severity_is_compared_before_it_is_truncated():
    """D2 review Nit-3: the deleted spawn compared `severity ==
    Severity.SHIELD` first, then stored int(severity): 0.5 is not SHIELD,
    so it is a stored entry of severity 0; 0 and 0.0 are SHIELD (no-ops)."""
    hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), severity=0)
    hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), severity=0.0)
    assert _h.hit_vfx_rows() == []
    hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), severity=0.5)
    rows = _h.hit_vfx_rows()
    assert len(rows) == 1 and rows[0][2] == 0


def test_warp_in_spawn_returns_its_own_row_without_reading_the_table(
        monkeypatch):
    """D2 review Nit-5: spawn returns the one flash it made (a value), and
    reads no table back to find it."""
    pSet = viewed_set()
    first = warp_in_flash.spawn(pSet, (1.0, 2.0, 3.0), (0.0, 1.0, 0.0), 2.0,
                                1.5)
    monkeypatch.setattr(_h, "warp_in_flash_rows", None)   # not called
    second = warp_in_flash.spawn(pSet, (4.0, 5.0, 6.0), (0.0, 0.0, 1.0), 3.0,
                                 2.5)
    monkeypatch.undo()
    assert first.center == (1.0, 2.0, 3.0) and first.radius == 2.0
    assert (second.set_name, second.center, second.forward, second.radius,
            second.age, second.lifetime) == (
        pSet.GetName(), (4.0, 5.0, 6.0), (0.0, 0.0, 1.0), 3.0, 0.0, 2.5)
    assert warp_in_flash.active()[-1] == second
