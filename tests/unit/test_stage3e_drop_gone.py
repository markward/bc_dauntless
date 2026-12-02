"""Stage 3e Task 5 (spec docs/superpowers/specs/2026-11-14-native-app-stage3e-
close-design.md §4; our design): `native_combat._drop` and its hand-back
machinery are deleted. Nothing in the engine takes a live object's row
away any more (a bad value raises TypeError at the setter, a stale handle
raises ValueError, Property rows refuse with ok flags), so nothing is
handed back to Python one object at a time. (`hand_back_owned` went with
the descriptors in T20 slice 20-G1: a test's `forget_rows` parks each
record, objects_native.h THE PARKED RECORD; asserted below.)
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from tests.helpers import collision_twins  # noqa: E402
from engine.appc import collision_state as cs  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402

_DELETED = ("_drop", "_drop_queued", "_hand_latch_to_python",
            "_hand_collision_state_to_python", "_repush_referrers",
            "_unname_owned_referrers", "_k2_drop_epoch")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def test_drop_is_gone():
    for name in _DELETED:
        assert not hasattr(nc, name), name
    # The descriptor classes `_unname` lived on are gone themselves (T20
    # slice 20-G1), and the hand-back with them: a record parks itself.
    assert not hasattr(nc, "OwnedRef") and not hasattr(nc, "OwnedRefList")
    # (The spec §6 sentence that kept the sensor `_py_*` bodies for a
    # row-less pair is superseded by Ruling T20-1 / T20 slice 20k-c: a
    # row-less pair has no latch; tests/unit/test_sensor_rowless_counter.py.)
    assert not hasattr(_h, "combat_effect_rebind")
    assert "combat_effect_rebind" not in nc._REQUIRED_BINDINGS
    assert "dropped" not in nc.counts()["k1_no_fire"]
    assert not hasattr(nc, "hand_back_owned")


def test_forget_rows_resends_the_kernels_iids_tables():
    """The iids tables are keyed on (the map, its version): a handle used
    to change only through _drop (its epoch). forget_rows changes every
    handle and combat_clear empties the kernels' tables, so it marks each
    one unsent. THE IIDS CACHE and the three keys are C since T20 slice
    20-I1a (native/src/host/kernel_drivers.h): armed and read through its
    TEST-ONLY state seam."""
    import _dauntless_host as _h
    armed = {"cache_version": 3, "k2_sent": 7, "k3_sent": 7, "beam_sent": 7}
    assert _h.test_iids_state(set=armed) == armed
    nc.forget_rows()
    assert _h.test_iids_state() == {"cache_version": -1, "k2_sent": None,
                                    "k3_sent": None, "beam_sent": None}


def test_obj_id_findable_on_a_stale_handle_raises():
    """The id registry's hook pushes to the row like every other push: a
    stale handle (only a test's combat_clear without forget_rows makes
    one) raises, never passes silently (Task 4 review)."""
    from engine.core import ids
    ship = App.ShipClass_Create("Stale")
    h = handle_of(ship)
    _h.combat_unregister(h)
    with pytest.raises(ValueError):
        ids.unregister(ship.GetObjID())
    assert handle_of(ship) == h


def test_keyless_object_reads_defaults_and_refuses_writes(capsys):
    """An object with neither a mirror row nor a chunk key (a duck-typed
    test double; Torpedo, row-less by design, has no collision state)
    keeps no collision state: it reads the defaults, and each write is a
    refusal, counted and logged once (our design). Before 3e it kept the
    values in its own __dict__ for _drop's hand-back."""
    class Bare:
        pass
    o = Bare()
    assert cs.key_of(o) is None
    cs.clear()
    cs.add_overlay(o, 1.0, 0.0, 0.0)
    collision_twins.set_overlay(o, None)
    _h.coll_set_collisions_on(o, False)
    _h.coll_set_collision_with(o, 7, False)
    assert o.__dict__ == {}
    assert cs.overlay(o) is None
    assert cs.collisions_on(o) is True
    assert cs.disabled_ids(o) == frozenset()
    assert cs.refusals() == {"keyless": 4}
    err = capsys.readouterr().err
    assert err.count("collision state") == 1, err
    cs.clear()
    assert cs.refusals() == {"keyless": 0}
