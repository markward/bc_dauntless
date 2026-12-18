"""A steady render-half frame runs no per-ship Python (native App layer
Stage 11+12 Task P, the plan's pin; spec docs/superpowers/specs/
2026-11-20-native-app-stage11-12-design.md §7.2 D1-D3 and §11).

After D1-D3 the reconcile diff, the instance sync's item A, the cloak item,
the hide-mask flush and the running-light item walk the render roster in C.
``sys.setprofile`` sees every Python frame entered below the four host-loop
entries (``_reconcile_runtime_instances``, ``_sync_instance_transforms``,
``_push_cloak_refraction``, ``_push_running_lights``) on a steady frame (the
render half's own frame driver, ``tests/helpers/render_half_scenes.py``).
Those entries still run a fixed handful of per-FRAME Python frames (a
forwarder, a lazy import, the current-game lookup), so the pin is that the
multiset of frames entered is the SAME for 3 ships and 9: no frame runs per
ship. Documented exclusions: the articulated running-light re-send
(``_resend`` -> ``_resend_articulated_running_lights`` and everything
under it, called for each lit ship every frame) stays Python BY
DESIGN for a mod ship with a ``BlinkingLightProperty`` on a rigged part
(its part poses are Python-owned, spec §7.2 D3), so it is excluded
explicitly. The control: a ship the mirror cannot answer for cloaks is the
counted fallback; its Python decision body runs per ship, and the profile
sees it. Boots nothing (the scenes are in-process).
"""
from __future__ import annotations

import sys
from collections import Counter

import pytest

import App


from tests.helpers import render_half_scenes as scenes
from tests.helpers import ship_members

ENTRIES = frozenset({"_reconcile_runtime_instances",
                     "_sync_instance_transforms",
                     "_push_cloak_refraction",
                     "_push_running_lights"})
#: Stays Python by design (module docstring): excluded with its callees.
EXCLUDED = frozenset({"_resend", "_resend_articulated_running_lights",
                      "_articulated_running_lights"})
FRAMES = 6
STEADY = 4          # a frame after the realize and the first pushes


class _DuckCloak:
    """A cloak slot the mirror cannot represent (a duck, not a stock
    subsystem): the kernel hands the ship back, and Python decides."""

    def GetTransitionFraction(self):
        return 0.0

    def IsCloaked(self):
        return False


def _scene(n, *, unanswerable=0):
    def build(w):
        s = scenes.make_set("Quiet")
        App.g_kSetManager.MakeRenderedSet("Quiet")
        p = scenes.add_ship(w, s, "Player", (0.0, 0.0, 0.0), cloak=True)
        scenes.set_player(w, p)
        for k in range(n):
            scenes.add_ship(w, s, "S%d" % k, (10.0 * k, 20.0, 0.0),
                            cloak=True, lights=((0.0, 1.0, 0.5),))
        for k in range(unanswerable):
            ship = scenes.add_ship(w, s, "U%d" % k, (0.0, 90.0 + k, 0.0))
            ship_members.put(ship, _cloaking_subsystem=_DuckCloak())
        return None
    return build, FRAMES


def _steady_frames(case):
    """The Counter of Python frames entered below the entries on the steady
    frame (the exclusions skipped)."""
    real = scenes.drive_frame
    seen = {}

    def drive(w, frame, beat):
        if frame != STEADY:
            return real(w, frame, beat)
        entered = Counter()
        state = {"depth": 0, "entry": None, "skip": None}

        def prof(fr, ev, arg):
            co = fr.f_code
            if ev == "call":
                state["depth"] += 1
                if state["skip"] is not None:
                    return
                if state["entry"] is None:
                    if (co.co_name in ENTRIES
                            and co.co_filename.endswith("host_loop.py")):
                        state["entry"] = (co.co_name, state["depth"])
                    return
                if co.co_name in EXCLUDED:
                    state["skip"] = state["depth"]
                    return
                if "/tests/" in co.co_filename:
                    return                    # the fake renderer, the seams
                entered[(state["entry"][0], co.co_name)] += 1
            elif ev == "return":
                d = state["depth"]
                state["depth"] -= 1
                if state["skip"] == d:
                    state["skip"] = None
                if state["entry"] is not None and state["entry"][1] == d:
                    state["entry"] = None

        sys.setprofile(prof)
        try:
            return real(w, frame, beat)
        finally:
            sys.setprofile(None)
            seen["entered"] = entered

    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(scenes, "drive_frame", drive)
        scenes.run(mp, case)
    finally:
        mp.undo()
    return seen["entered"]


def test_a_steady_frame_runs_no_per_ship_python():
    small = _steady_frames(_scene(3))
    large = _steady_frames(_scene(9))
    assert small, "the profile saw nothing: the probe is broken"
    assert small == large, (
        "frames entered below the render entries depend on the ship count: "
        + repr((small - large) + (large - small)))


def test_control_a_python_decision_runs_per_ship_and_is_seen():
    """The positive control: ships handed back to Python run their body
    once each, so the multiset DOES move with the count."""
    one = _steady_frames(_scene(3, unanswerable=1))
    three = _steady_frames(_scene(3, unanswerable=3))
    body = ("_push_cloak_refraction", "_cloak_decision_python")
    assert one[body] == 1 and three[body] == 3, (one[body], three[body])
