"""A pump over row records enters no Python frame (native App layer Stage
11+12 Task E1; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-
design.md §8.2 E1, ruling 15).

The attached-source table and its pump are C (``_h.audio_pump``,
native/src/host/audio_attach.h). A sound attached to a ship (an Object
row, the stock ``GetWorldLocation`` and ``GetContainingSet`` getters) is
pumped from the row: its liveness from the row object table, its position
from the transform store, its frame from the Set rows, the backend through
the host's AudioSystem. ``sys.setprofile`` sees every Python frame entered
while ``audio_pump`` runs: none. The control: a node with no Object row
(a plain Python object) is read through its ``GetWorldLocation``, which the
profile does see, and counted.
"""
from __future__ import annotations

import struct
import sys

import pytest

_h = pytest.importorskip("_dauntless_host")

import App  # noqa: E402

from engine.appc.sets import SetClass_Create  # noqa: E402
from engine.audio import attached_sources, scene_scope  # noqa: E402
from engine.audio.tg_sound import (  # noqa: E402
    TGSound, init_audio_for_tests, shutdown_audio_for_tests)
from engine.systems import frames  # noqa: E402


def _wav():
    data = struct.pack("<h", 0) * 8
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
            + b"fmt " + struct.pack("<I", 16)
            + struct.pack("<HHIIHH", 1, 1, 22050, 44100, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


@pytest.fixture
def sound():
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()
    attached_sources.reset_for_tests()
    scene_scope.reset_for_tests()
    init_audio_for_tests()
    assert _h.audio.load_sound("quiet.wav", "Quiet", _wav(), True)
    snd = TGSound("Quiet", True)
    assert snd.IsLoaded()
    yield snd
    attached_sources.reset_for_tests()
    scene_scope.reset_for_tests()
    shutdown_audio_for_tests()
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()


def _entered_during_pump(view):
    pump = _h.audio_pump
    inside = [False]
    entered = []

    def profile(frame, event, arg):
        if event == "c_call" and arg is pump:
            inside[0] = True
        elif event in ("c_return", "c_exception") and arg is pump:
            inside[0] = False
        elif event == "call" and inside[0]:
            entered.append(frame.f_code.co_name)

    sys.setprofile(profile)
    try:
        pump(1.0 / 60.0, view)
    finally:
        sys.setprofile(None)
    return entered


class _Duck:
    def __init__(self, xyz):
        self.xyz = xyz

    def GetWorldLocation(self):
        from engine.appc.math import TGPoint3
        return TGPoint3(*self.xyz)


def test_a_pump_over_row_records_enters_no_python_frame(sound):
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "Q")
    App.g_kSetManager.MakeRenderedSet("Q")
    ships = []
    for k in range(3):
        ship = App.ShipClass_Create()
        ship.SetName("Q%d" % k)
        s.AddObjectToSet(ship, "Q%d" % k)
        ship.SetTranslateXYZ(float(k), 2.0, 3.0)
        ships.append(ship)
        assert sound.Play(attach_node=ship.GetNode()) is not None
    view = frames.viewing_set()
    assert view is s
    _h.audio.clear_command_log()
    assert _entered_during_pump(view) == []
    assert _entered_during_pump(view) == []
    moved = [c for c in _h.audio.debug_command_log()
             if c["op"] == "set_position"]
    assert len(moved) == 6, "every row record was pumped, twice"
    assert _h.audio_attach_counts()["python_nodes"] == 0

    # The control: the profile sees a Python node's read.
    assert sound.Play(attach_node=_Duck((9.0, 9.0, 9.0))) is not None
    assert "GetWorldLocation" in _entered_during_pump(view)
    assert _h.audio_attach_counts()["python_nodes"] == 1
