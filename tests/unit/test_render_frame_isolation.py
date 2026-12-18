"""The draw's translation unit names no host global (render-thread spec 6.3).

render_frame.cc draws from the frame packet and the render-owned objects
only, never the host's main-side state: a line naming host_globals.h, g_world
or g_settings would let the render thread read what main is writing. The
same rule as the cmake-script ctest RenderFrameIsolation.NoHostGlobals
(native/tests/host/check_render_frame_isolation.cmake), which only the full
gate runs; this copy keeps it in the merge gate. Keep the two patterns the
same.
"""
import re

from tests.helpers import host_sources

#: check_render_frame_isolation.cmake's pattern: any line, comments included.
_HOST_STATE = re.compile(r"host_globals\.h|g_world|g_settings")


def test_render_frame_names_no_host_global():
    text = host_sources.read("render_frame.cc")
    hits = ["%d: %s" % (n, line)
            for n, line in enumerate(text.splitlines(), 1)
            if _HOST_STATE.search(line)]
    assert not hits, "render_frame.cc reads host state:\n  " + "\n  ".join(hits)
