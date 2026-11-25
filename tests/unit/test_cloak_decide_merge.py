"""Item C's Python merge (native App layer Stage 11+12 Task P, P-10):
``render_feed_cloak`` hands a ship the mirror cannot answer to ``decide``
and merges its answer: ``None`` (no cloak, or fully decloaked: nothing),
``(frac, True)`` (cloak bit + a pushed shell at ``frac``) and
``(frac, False)`` (the cloak bit, hidden and not pushed). Boots nothing.
"""
import _dauntless_host as _h
import pytest

import App  # noqa: F401  (loads the engine shim)

from engine import hull_visibility
from engine.appc import native_combat as nc
from engine.appc import native_render_feed as nrf
from engine.appc.ships import ShipClass
from tests.helpers import fake_instances
from tests.helpers import ship_members


@pytest.fixture(autouse=True)
def _fresh():
    nc.reset()
    hull_visibility.clear()
    yield
    hull_visibility.clear()
    nc.reset()


def _unanswerable():
    """A ship whose cloak slot the mirror cannot represent, so the kernel
    hands it back to Python."""
    s = ShipClass()
    ship_members.put(s, _cloaking_subsystem=object())
    return s


@pytest.mark.parametrize("answer, hidden, pushed", [
    (None, False, None),
    ((0.4, True), True, 0.4),
    ((1.0, False), True, None),
])
def test_the_python_decision_is_merged(answer, hidden, pushed):
    s = _unanswerable()
    iid = _h.create_instance(0)
    m = fake_instances.make({s: iid})
    calls = []
    try:
        hull_visibility.begin_frame()
        serial = _h.cloak_last_push()[0]

        def decide(ship, player):
            calls.append(ship)
            return answer
        nrf.cloak(None, decide)
        assert calls == [s]
        assert (hull_visibility.hidden_for("cloak") ==
                (frozenset({iid}) if hidden else frozenset()))
        got, ships = _h.cloak_last_push()
        assert got == serial + 1
        assert ships == ([] if pushed is None else [(iid, pushed)])
    finally:
        del m
        fake_instances.make({})
        _h.destroy_instance(iid)
