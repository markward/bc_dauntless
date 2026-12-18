"""A direct load from a script action keeps the sequence it runs in (native
App layer Stage 4c fixes, final re-review).

A swap stops the old mission's playing actions (host_loop.
_stop_orphaned_actions): their timers are gone and they could never
complete. A campaign change keeps the player's warp. A DIRECT load --
Game.LoadEpisode / Episode.LoadMission called from a TGScriptAction inside a
sequence, as SDK E2M6 StartEpisode3 (E2M6.py:2727-2755) and E5M4 LoadNext
do -- runs the change from inside that sequence, so the running action and
every sequence holding it are kept too: the steps after the load still run
and the sequence still completes, as before. An unrelated old-mission
sequence is still stopped.
"""
import sys
import types

import App

from engine.appc.actions import TGScriptAction_Create, TGSequence_Create
from engine.core import ids
from tests.helpers.mission_change_fixtures import (
    _forget_world, _install, _world)

_MOD = "_t_direct_load_actions"


def teardown_function(_):
    sys.modules.pop(_MOD, None)
    _forget_world()


def _advance(seconds, step=1.0 / 60.0):
    for _ in range(int(round(seconds / step))):
        App.g_kTimerManager.tick(step)


def test_a_direct_load_keeps_its_sequence_and_stops_the_rest():
    game, _player, _bridge = _world()
    _install("_t.Old", Terminate=lambda m: None)
    _install("_t.New", Initialize=lambda m: None)
    log = []
    mod = types.ModuleType(_MOD)

    def load_next(_action):
        game.GetCurrentEpisode().LoadMission("_t.New")
        return 0

    def trailing(_action):
        log.append("trailing")
        return 0
    mod.load_next = load_next
    mod.trailing = trailing
    mod.unrelated = lambda _a: log.append("unrelated") or 0
    sys.modules[_MOD] = mod

    # An old-mission sequence waiting on a timer: nothing carries it over.
    other = TGSequence_Create()
    other.AppendAction(TGScriptAction_Create(_MOD, "unrelated"), 5.0)
    other.Play()
    assert other.IsPlaying()

    seq = TGSequence_Create()
    loader = TGScriptAction_Create(_MOD, "load_next")
    seq.AppendAction(loader)
    seq.AppendAction(TGScriptAction_Create(_MOD, "trailing"), 1.0)
    seq.Play()
    assert game.GetCurrentEpisode().GetCurrentMission()._module_name == "_t.New"
    assert seq.IsPlaying()
    assert ids.get_object_by_id(seq.GetObjID()) is seq
    assert not other.IsPlaying()
    assert ids.get_object_by_id(other.GetObjID()) is None
    _advance(1.5)
    assert log == ["trailing"]
    assert not seq.IsPlaying()          # completed after the load
