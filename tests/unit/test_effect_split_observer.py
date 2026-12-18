"""effect_split.Queued's lost-observer guard (minors triage E10; hygiene
slice 2.9 fix round 1): `assert_observed` fails when the watcher fire
observer a Queued installed was dropped before the Queued's own undo -- a
clear_in_flight after it was built, or another observer set over it -- for
a scene that fires no owned watcher as much as for one that does. Its own
undo is no loss."""
import pytest

import _dauntless_host as _h

from tests.helpers import effect_split, headless_mission


def _queued(mp):
    return effect_split.Queued(mp, str, lambda: 0)


def test_an_attached_observer_passes():
    with pytest.MonkeyPatch.context() as mp:
        q = _queued(mp)
        q.assert_observed(owned=False)
    # Its own undo dropped the observer: no loss.
    assert not q.lost
    q.assert_observed(owned=False)


def test_a_clear_in_flight_after_the_build_is_a_loss():
    with pytest.MonkeyPatch.context() as mp:
        q = _queued(mp)
        headless_mission.clear_in_flight()
        assert q.lost
        with pytest.raises(AssertionError, match="fire observer was dropped"):
            q.assert_observed(owned=False)
        with pytest.raises(AssertionError, match="fire observer was dropped"):
            q.assert_observed(owned=True)


def test_another_observer_over_it_is_a_loss():
    with pytest.MonkeyPatch.context() as mp:
        q = _queued(mp)
        _h.watcher_set_fire_observer(lambda w, old, new, body: body())
        assert q.lost
        with pytest.raises(AssertionError, match="fire observer was dropped"):
            q.assert_observed(owned=False)
