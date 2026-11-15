"""Every campaign mission loads, Warp is pressed headlessly with a plotted
course and with none, and nothing raises (spec: Testing, Sweep).

A handler on the Warp button's instance chain raising escapes the event
dispatch (events.py dispatches destinations unguarded). Broadcast handlers and
warp-sequence actions are logged and swallowed instead, so every case also
reads the captured output (no_logged_failures): a swallowed traceback fails
it too. This catches crashes, not wrong behaviour (spec: Risks)."""
import sys

import pytest

import App
from tools import mission_harness
from engine.appc import warp_button
from tests.helpers import headless_mission as hm
from tests.helpers.headless_mission import no_logged_failures  # noqa: F401 (fixture)

MISSIONS = [m for m in mission_harness.discover_missions()
            if m.startswith("Maelstrom.")]


def test_the_sweep_covers_the_campaign():
    assert len(MISSIONS) >= 26


@pytest.mark.parametrize("name", MISSIONS)
def test_pressing_warp_never_raises(name, monkeypatch, no_logged_failures):
    def _press_without_course_and_check(btn):
        player = App.Game_GetCurrentPlayer()
        # The chain resolves each name at dispatch (sys.modules + getattr,
        # late-bound: spec R4), so each handler is recorded by rebinding its
        # module attribute for the press. (The bus's own resolver is C and
        # is not patched: spec R5.) Unresolvable names are skipped by the
        # chain, so they are left out of the expected order too.
        chain = list(reversed(btn._handlers.get(App.ET_WARP_BUTTON_PRESSED,
                                                [])))
        ran, saved, resolvable = [], [], []
        for qualified in chain:
            mod_name, dot, fn_name = qualified.rpartition(".")
            mod = sys.modules.get(mod_name) if dot else None
            real = getattr(mod, fn_name, None) if mod is not None else None
            if real is None:
                continue
            resolvable.append(qualified)
            if any(m is mod and n == fn_name for m, n, _r in saved):
                continue

            def _recording(*args, _q=qualified, _real=real, **kwargs):
                ran.append(_q)
                return _real(*args, **kwargs)
            saved.append((mod, fn_name, real))
            setattr(mod, fn_name, _recording)
        try:
            warp_button.press(btn)
        finally:
            for mod, fn_name, real in saved:
                setattr(mod, fn_name, real)
        # The chain ran newest-first and stopped either at the engine step,
        # which starts nothing without a course, or at a mission handler
        # that consumed the press (8 missions refuse a course-less Warp with
        # their own line, e.g. E1M2's WarpButtonHandler).
        assert ran and ran == resolvable[:len(ran)], (ran, chain)
        if ran[-1] == warp_button.ENGINE_STEP:
            assert player is None or not warp_button.is_warp_active(player)
        else:
            assert ran[-1].startswith("Maelstrom."), ran

    # With a course (the mission's own, else the first other region the
    # menu offers), then with none, checked above.
    hm.drive_warp(name, press_without_course=_press_without_course_and_check)
