"""Pure host-side helpers for the viewscreen RTT feed (step 5c). No renderer
or GL — they decide on/off and player-ship visibility from plain inputs."""
import _dauntless_host as _h

from engine.host_loop import _viewscreen_feed_on, _apply_bridge_player_visibility


class _FakeVS:
    def __init__(self, on):
        self._on = on
    def IsOn(self):
        return self._on


def test_feed_on_true_when_viewscreen_is_on():
    assert _viewscreen_feed_on(_FakeVS(1)) is True


def test_feed_off_when_viewscreen_off_or_missing():
    assert _viewscreen_feed_on(_FakeVS(0)) is False
    assert _viewscreen_feed_on(None) is False


def _hidden(**kw):
    """The hides the bridge writer records. The hide mask is on the render
    roster's entries (native App layer Stage 11+12 Task D2): the player's
    instance is a session-map entry, as in the host loop."""
    from engine import hull_visibility
    from tests.helpers import fake_instances
    m = fake_instances.make({object(): kw["player_iid"]})
    hull_visibility.clear()
    _apply_bridge_player_visibility(None, **kw)
    out = _h.hide_hidden_iids(())
    hull_visibility.clear()
    del m
    return out


def test_player_hidden_in_bridge_view():
    assert _hidden(player_iid=42, is_bridge=True, spv_open=False) == {42}


def test_player_visible_in_exterior_view():
    assert _hidden(player_iid=42, is_bridge=False, spv_open=False) == set()


def test_no_visibility_change_while_spv_owns_frame():
    assert _hidden(player_iid=42, is_bridge=True, spv_open=True) == set()


def test_no_op_without_player_instance():
    assert _hidden(player_iid=None, is_bridge=True, spv_open=False) == set()
