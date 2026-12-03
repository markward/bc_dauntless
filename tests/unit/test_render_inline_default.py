"""pytest draws inline by default; a test opts into the render thread.

Render-thread spec 2026-12-03 §6.11 (plan Task 11). Every real process runs
the render thread; a test that reads back after frame() wants the draw done
when frame() returns, which only inline (DAUNTLESS_RENDER_INLINE=1) gives.
So tests/conftest.py sets it for the session (children inherit it), and the
`render_threaded` marker gives a test the threaded path back.

tools/mission_harness.py is conftest's twin and is also used by tools and
headless game runs, which stay threaded: it defaults inline ONLY when
conftest's session marker (DAUNTLESS_UNDER_PYTEST) is in the environment.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import mission_harness

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_a_test_draws_inline_by_default():
    assert os.environ.get("DAUNTLESS_RENDER_INLINE") == "1"


@pytest.mark.render_threaded
def test_the_render_threaded_marker_gives_the_threaded_path():
    assert os.environ.get("DAUNTLESS_RENDER_INLINE") == "0"


def test_conftest_names_the_session_for_its_twin():
    assert os.environ.get("DAUNTLESS_UNDER_PYTEST") == "1"


def test_harness_defaults_inline_under_pytest():
    env = {"DAUNTLESS_UNDER_PYTEST": "1"}
    mission_harness.default_render_inline_for_tests(env)
    assert env["DAUNTLESS_RENDER_INLINE"] == "1"


def test_harness_keeps_an_explicit_threaded_choice():
    env = {"DAUNTLESS_UNDER_PYTEST": "1", "DAUNTLESS_RENDER_INLINE": "0"}
    mission_harness.default_render_inline_for_tests(env)
    assert env["DAUNTLESS_RENDER_INLINE"] == "0"


def test_harness_leaves_tool_and_game_runs_threaded():
    env = {}
    mission_harness.default_render_inline_for_tests(env)
    assert "DAUNTLESS_RENDER_INLINE" not in env


def test_importing_the_harness_outside_pytest_stays_threaded():
    env = {k: v for k, v in os.environ.items()
           if k not in ("DAUNTLESS_UNDER_PYTEST", "DAUNTLESS_RENDER_INLINE")}
    code = ("import os, tools.mission_harness; "
            "print(os.environ.get('DAUNTLESS_RENDER_INLINE', '<unset>'))")
    out = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT,
                         env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "<unset>"
