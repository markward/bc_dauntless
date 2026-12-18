"""The drop hook's prunes (native App layer Stage 11+12 Task P, P-1): a
ship leaving ``session.ship_instances`` takes with it every per-instance
dict the sync pruned per frame before Task D1 (``ship_glow_controllers``,
``emissive_scales``, ``sim_sources``, ``interp_modes``), its emitter
registration (``native_render_feed._emit_reg``), and, at the roster's door,
its native ship cache and emitter store. One assertion each. Boots nothing.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import _dauntless_host as _h
import pytest

from engine import host_loop
from engine.appc import native_combat as nc
from engine.appc import native_render_feed as nrf
from engine.appc.ships import ShipClass


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    yield
    nc.reset()


def _populate(session, ship, iid):
    h = handle_of(ship)
    session.ship_instances[ship] = iid
    session.ship_glow_controllers[iid] = object()
    session.emissive_scales[iid] = 2.0
    session.sim_sources[iid] = ("x",)
    session.interp_modes[iid] = True
    nrf._emit_reg[iid] = object()
    _h.render_feed_interp_mode(h, iid, True)         # the ship cache entry
    _h.render_feed_emitters_set(h, iid, False, 0, [])  # the emitter store
    return h


@pytest.mark.parametrize("how", ["pop", "clear", "overwrite"])
def test_a_dropped_ship_is_pruned_everywhere(how):
    from engine.core import tracked_instances as ti
    session = host_loop.MissionSession(mission_name="t")
    assert ti.owner() is session.ship_instances
    s = ShipClass()
    iid = _h.create_instance(0)
    other = _h.create_instance(0)
    try:
        _populate(session, s, iid)
        assert _h.render_feed_ships_cached() == 1
        assert _h.render_feed_emitters_cached() == 1
        if how == "pop":
            session.ship_instances.pop(s)
        elif how == "clear":
            session.ship_instances.clear()
        else:
            session.ship_instances[s] = other     # another instance
        assert iid not in session.ship_glow_controllers
        assert iid not in session.emissive_scales
        assert iid not in session.sim_sources
        assert iid not in session.interp_modes
        assert iid not in nrf._emit_reg
        assert _h.render_feed_ships_cached() == 0
        assert _h.render_feed_emitters_cached() == 0
    finally:
        session.ship_instances.clear()
        nrf._emit_reg.clear()
        _h.destroy_instance(iid)
        _h.destroy_instance(other)
