"""Source-level ordering guard for attached dynamic lights.

`resolve_attached_dynamic_lights` rewrites body-frame lights to world space
through each instance's CURRENT `world` matrix. That is only the hull's
matrix if it runs AFTER `sync_instance_transforms_from_store()` (which
recomposes every store-bound instance at the top of frame()) and never at
`set_dynamic_lights` time (which would read last frame's matrices — the
hull/light jitter this feature removes). frame() lives in the pybind host
and needs a GL window, so this is a source-order guard in the style of
tests/host/test_camera_dt_wiring.py.
"""
import re
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[2] / "native" / "src" / "host" / "host_bindings.cc"


def _frame_body() -> str:
    src = _SRC.read_text(encoding="utf-8")
    # The sweep call inside frame() is the one preceded by the xform_sync scope.
    m = re.search(r'DAUNTLESS_FRAME_SCOPE\("xform_sync"\);(.*?)DAUNTLESS_FRAME_SCOPE\("anim"\)',
                  src, re.S)
    assert m, "frame()'s xform_sync scope not found"
    return m.group(1)


def test_resolve_runs_inside_xform_sync_after_the_store_sweep():
    body = _frame_body()
    sweep = body.find("sync_instance_transforms_from_store();")
    resolve = body.find("renderer::resolve_attached_dynamic_lights(g_world, g_dynamic_lights);")
    assert sweep >= 0, "store sweep missing from xform_sync scope"
    assert resolve >= 0, "resolve_attached_dynamic_lights not called in xform_sync scope"
    assert resolve > sweep, "resolve must run AFTER the store sweep"


def test_render_origin_resolves_after_the_sweep_and_before_the_lights():
    """The floating render origin's one subtraction (World::resolve_render_space)
    rebuilds every instance's float `world` from its double translation. It
    must follow the store sweep (which fills that translation) and precede the
    attached-light resolve and every pass (which read `world`)."""
    body = _frame_body()
    sweep = body.find("sync_instance_transforms_from_store();")
    origin = body.find("g_world.resolve_render_space(g_render_origin);")
    lights = body.find("renderer::resolve_attached_dynamic_lights(g_world, g_dynamic_lights);")
    assert origin >= 0, "resolve_render_space not called in xform_sync scope"
    assert sweep < origin < lights


@pytest.mark.parametrize("name", ["set_dynamic_lights",
                                  # the native torpedo feed's pair
                                  "set_dynamic_lights_budgeted",
                                  "combat_torpedo_feed"])
def test_resolve_is_not_called_from_the_set_dynamic_lights_binding(name):
    src = _SRC.read_text(encoding="utf-8")
    start = src.find('m.def("%s"' % name)
    assert start >= 0
    end = src.find("m.def(", start + 1)
    binding = src[start:end]
    assert "resolve_attached_dynamic_lights" not in binding
    # A binding that IS a kbind function (its body moved out of the lambda
    # so the native torpedo feed calls it, T20 slice 20-I1b): that body.
    m = re.match(r'm\.def\("%s",\s*&dauntless::host::kbind::(\w+),' % name,
                 binding)
    if m is not None:
        body = re.search(r"\n\S[^\n]*\b%s\([^)]*\) \{\n(.*?)\n\}\n" % m.group(1),
                         src, re.S)
        assert body is not None, m.group(1)
        assert "resolve_attached_dynamic_lights" not in body.group(1)
    helper = src.find("dynamic_light_from_dict(const py::dict& d)")
    assert helper >= 0
    assert "resolve_attached_dynamic_lights" not in src[
        helper:src.find("\n}\n", helper)]


def test_interp_compose_is_not_called_inside_frame():
    """Interpolated hulls are composed by interp_compose, run from Python at
    the end of _sync_instance_transforms, BEFORE frame() (native motion phase
    3c, contradiction 10). frame() must never compose them itself: every
    Python reader between the sync and frame() would then see a different
    pose from the one drawn, and the store sweep would race the compose."""
    body = _frame_body()
    assert "interp_compose" not in body
    assert "g_interp" not in body
    src = _SRC.read_text(encoding="utf-8")
    assert 'm.def("interp_compose"' in src, "interp_compose binding missing"
