"""Torpedo state never outlives the mission whose sets it names (native App
layer Stage 4c fixes, spec
docs/superpowers/specs/2026-11-15-native-app-stage4c-fixes-design.md §3).

Two holders, found by a referrer BFS from an AI node that survived
test_native_motion_driver's combat_stress run (task 3 report):

- `_h.torpedo_registry_probe()["groups"]`, the incoming-torpedo scan's set-per-group table,
  held each set strongly. While the scan is dirty, a torpedo leaving
  `_active` does not leave its group (the rebuild redoes them), but only the
  next incoming-torpedo QUERY rebuilt: until one ran, the table kept the old
  set, its ships and their AI trees alive -- across a mission swap, for as
  long as the next mission's AI asked nothing.
- `projectiles._active`: a mission swap drops its sets without deleting
  their objects (the dev swap clears the set manager, a campaign change
  DeleteSets the doomed ones), so a torpedo still in flight flew on into the
  next mission, holding its source and target ships until its TTL.
"""
from tests.helpers import sub_members as _sm
from tests.helpers import obj_ids  # noqa: E402
import gc
import weakref

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k3_begin"),
    reason="native K3 bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import ship_lifecycle  # noqa: E402
from engine.appc import torpedo_scan  # noqa: E402
from engine.appc import projectiles  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.projectiles import Torpedo  # noqa: E402
from engine.appc.sets import SetClass_Create  # noqa: E402
from engine.core import ids, mission_change  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers.mission_change_fixtures import (  # noqa: E402
    _forget_world, _install, _world)
from tests.helpers import obj_members  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    projectiles._active.clear()
    yield
    projectiles._active.clear()
    _forget_world()


def _collect():
    gc.collect()
    nc.drain()
    gc.collect()


def _ship(pSet, name, y):
    ship = App.ShipClass_Create(name)
    ship.SetTranslateXYZ(0.0, y, 0.0)
    pSet.AddObjectToSet(ship, name)
    return ship


def _fire(src, target):
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    p = src.GetWorldLocation()
    t.SetTranslateXYZ(p.x, p.y + 1.0, p.z)
    obj_members.put(t, _velocity=TGPoint3(0.0, 5.0, 0.0))
    _sm.put(t, _target_ship=target)
    projectiles.register(t)
    return t


def _region(name):
    """A region set with a ship firing a torpedo at another, in flight."""
    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, name)
    a = _ship(pSet, name + " A", 0.0)
    b = _ship(pSet, name + " B", 50.0)
    t = _fire(a, b)
    assert t.GetContainingSet() is pSet
    return pSet, [weakref.ref(o) for o in (pSet, a, b, t)]


def _alive(refs):
    return [r() for r in refs if r() is not None]


def test_a_dirty_scan_holds_no_set():
    """The scan's group table goes with its torpedoes: a torpedo that leaves
    while the table is dirty (a store change, a reshaped list) leaves no
    set behind for a query that may never come."""
    pSet, refs = _region("Gone")
    projectiles._scan_rebuild()    # table live
    assert list(_h.torpedo_registry_probe()["groups"]) == [id(pSet)]
    projectiles._scan_reset()           # the store was replaced: dirty
    projectiles.expire(refs[3]())
    App.g_kSetManager._sets.clear()
    del pSet
    ship_lifecycle.reset()      # the ships' other holders, as a swap
    obj_ids.strong_clear()       # drops them (the scan's table is not one)
    _collect()
    assert _h.torpedo_registry_probe()["groups"] == {}
    assert _alive(refs) == []


def test_a_set_change_that_finds_the_table_replaced_adds_no_group():
    """A torpedo changing set reads the scan table first: a replaced store
    gives a new, dirty table (torpedo_scan.get_scan), and the set must not
    then be joined to the group table the dirty mark just emptied."""
    pSet, refs = _region("First")
    projectiles._scan_rebuild()    # table live
    other = SetClass_Create()
    torpedo_scan._SCAN_STORE = None     # as a replaced transform store
    obj_members.set_containing_set(refs[3](), other)
    assert _h.torpedo_registry_probe()["scan_dirty"]
    assert _h.torpedo_registry_probe()["groups"] == {}


def _dev_swap():
    from engine.host_loop import HostController, MissionSession

    class _StubLoader:
        def load(self, name):
            return MissionSession(mission_name=name)

    class _FakeRenderer:
        def destroy_instance(self, iid):
            pass

    h = HostController()
    h.renderer = _FakeRenderer()
    h.loader = _StubLoader()
    h.session = MissionSession(mission_name="prev")
    h.swap_mission("Next.Mission")
    h._drain_pending_swap()


def test_the_dev_mission_swap_forgets_torpedoes_in_flight():
    """Every set goes on the dev swap, and with them every torpedo still in
    flight: none flies on into the next mission, and none holds a ship --
    native combat's K3 row table included (a row holds its torpedo, and
    only a K3 step, which needs a torpedo in flight, would reconcile a
    table merely marked dirty)."""
    pSet, refs = _region("Old")
    projectiles._scan_rebuild()
    _h.torpedo_table_rebuild(projectiles._active, dedupe=True)
    assert len(nc._h.torpedo_registry_probe()["k3_rows"]) == 1 and not nc._h.torpedo_table_is_dirty()
    del pSet
    _dev_swap()
    _set_current_game(None)
    assert list(projectiles._active) == []
    assert _h.torpedo_registry_probe()["groups"] == {}
    assert nc._h.torpedo_registry_probe()["k3_rows"] == {}
    _collect()
    assert _alive(refs) == []


def test_a_mission_change_forgets_the_deleted_sets_torpedoes():
    """A campaign change deletes every set but the bridge and "warp": the
    torpedoes in the deleted sets stop flying and their ids stop resolving;
    one in a kept set flies on. (The deleted set's ships are released with
    it -- tests/unit/test_ships_freed_on_mission_swap.py; "Beol A" is not
    checked freed here, the kept torpedo still targets it.)"""
    _game, player, _bridge = _world()
    _install("_t.Old", Terminate=lambda m: None)
    _install("_t.New", Initialize=lambda m: None)
    old = App.g_kSetManager.GetSet("Beol4")
    a = _ship(old, "Beol A", 0.0)
    gone = _fire(a, player)
    kept = _fire(player, a)
    assert gone.GetContainingSet() is old
    assert kept.GetContainingSet() is App.WarpSequence_GetWarpSet()
    gone_id, kept_id = gone.GetObjID(), kept.GetObjID()
    assert mission_change.change(mission="_t.New") is True
    assert list(projectiles._active) == [kept]
    assert projectiles.get_by_id(gone_id) is None
    assert ids.get_object_by_id(gone_id) is None
    assert projectiles.get_by_id(kept_id) is kept
    assert ids.get_object_by_id(kept_id) is kept
