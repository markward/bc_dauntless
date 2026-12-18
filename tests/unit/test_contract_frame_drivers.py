"""The contract recorders' frame drivers mirror the production frame
(native App layer Stage 11+12, Task 0 review I4; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §9).

Each recorder (R1 ``render_half_scenes``, R2 ``collision_diff``, R3
``debris_ghost_scenes``, R4 ``audio_pump_scenes``, R5
``contact_refresh_scenes``, R6 ``proximity_build_scenes``' build, R7
``step_scan_scenes``) drives its frame through ONE function,
``drive_frame``, and lists the production steps it mirrors in
``PRODUCTION_STEPS``: (module, function, the production line's text, the
driver's line's text), in order, plus ``NESTED_STEPS`` (a call a mirrored
production step makes inside another function). This pins both sides:

* every production text appears in that function's source, in the listed
  order (the source parsed as text, the order by first occurrence after
  the previous step);
* every driver text appears in ``drive_frame``'s source in the same order.

So a task that changes the production frame (D2's ``begin_frame(frozen=
True)`` replacing the frozen branch's warp re-record, A3's per-frame
``frame_view_set`` push, a reordered stage) fails here until the recorder's
driver is changed to match, visibly, in the same commit. Our design (test
plumbing).
"""
import importlib
import inspect

import pytest

from tests.helpers import audio_pump_scenes
from tests.helpers import collision_diff
from tests.helpers import contact_refresh_scenes
from tests.helpers import debris_ghost_scenes
from tests.helpers import proximity_build_scenes
from tests.helpers import render_half_scenes
from tests.helpers import step_scan_scenes

#: R8 (frames_table_scenes) and R9 (subsystem_match_scenes) mirror no
#: production frame step: frame_of and the subsystem match are queries
#: their readers make on demand, and the recorders call them directly.
RECORDERS = {
    "render_half_scenes": render_half_scenes,
    "collision_diff": collision_diff,
    "debris_ghost_scenes": debris_ghost_scenes,
    "audio_pump_scenes": audio_pump_scenes,
    "contact_refresh_scenes": contact_refresh_scenes,
    "proximity_build_scenes": proximity_build_scenes,
    "step_scan_scenes": step_scan_scenes,
}


def _source(module, qualname):
    obj = importlib.import_module(module)
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return inspect.getsource(obj)


def _in_order(text, snippets):
    """None, or the first snippet not found after the previous one."""
    at = 0
    for snip in snippets:
        k = text.find(snip, at)
        if k < 0:
            return snip
        at = k + len(snip)
    return None


@pytest.mark.parametrize("name", sorted(RECORDERS))
def test_production_steps_are_in_order(name):
    steps = RECORDERS[name].PRODUCTION_STEPS
    by_fn = {}
    for module, fn, prod, _drv in steps:
        by_fn.setdefault((module, fn), []).append(prod)
    for (module, fn), snippets in by_fn.items():
        missing = _in_order(_source(module, fn), snippets)
        assert missing is None, (
            "%s: production %s.%s no longer has %r where the recorder's "
            "driver mirrors it (in order): change %s.drive_frame and its "
            "PRODUCTION_STEPS with it" % (name, module, fn, missing, name))


@pytest.mark.parametrize("name", sorted(RECORDERS))
def test_nested_steps_exist(name):
    for module, fn, snippet in RECORDERS[name].NESTED_STEPS:
        assert snippet in _source(module, fn), (
            "%s: %s.%s no longer calls %r" % (name, module, fn, snippet))


@pytest.mark.parametrize("name", sorted(RECORDERS))
def test_the_driver_runs_the_steps_in_that_order(name):
    mod = RECORDERS[name]
    drv = inspect.getsource(mod.drive_frame)
    missing = _in_order(drv, [d for _m, _f, _p, d in mod.PRODUCTION_STEPS])
    assert missing is None, (
        "%s.drive_frame no longer runs %r in PRODUCTION_STEPS' order"
        % (name, missing))


def test_the_recorders_drive_through_drive_frame():
    """The recording loops call the named driver (no second copy)."""
    assert "drive_frame(w, f, beat)" in inspect.getsource(
        render_half_scenes.run)
    assert "drive_frame(scene, f, dt, calls, label)" in inspect.getsource(
        collision_diff.record)
    assert "drive_frame(w, f, beat, ghost_dt)" in inspect.getsource(
        debris_ghost_scenes.run)
    assert "drive_frame(w, f, beat)" in inspect.getsource(
        audio_pump_scenes.run)
    assert "drive_frame(w, None, None)" in inspect.getsource(
        audio_pump_scenes.preroll)
    assert "drive_frame(w, f, beat)" in inspect.getsource(
        contact_refresh_scenes.run)
    assert "drive_frame(w, name, step, doors)" in inspect.getsource(
        proximity_build_scenes.run_build)
    assert "drive_frame(w, k, beat, serial0)" in inspect.getsource(
        step_scan_scenes.run)
