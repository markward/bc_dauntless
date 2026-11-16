"""A scene's ships are freed when the scene is dropped, without
native_combat.reset() (native App layer Stage 4c fixes, spec
docs/superpowers/specs/2026-11-15-native-app-stage4c-fixes-design.md §2).

Stage 3c found ships kept alive until `nc.reset()` and worked around it in
the motion differential. The holders, found by a refcount-gap bisect
(task report):

- the iids pins: `_k2_iids_cache` and the kernels' sent keys
  (`_k2_iids_sent`, `_k3_iids_sent`, `_beam_iids_sent`) held the ship ->
  instance map (a TrackedInstances keyed by ships) strongly, so a scene's
  ships lived until a reset, forget_rows or a later step with another map.
  They now hold it by weakref.ref (our design): the kernels keep their own
  handle -> iid tables, so nothing needs the map itself alive.
- the combat effect queue: a damage kind produced outside a tick scope (a
  pod's SetCondition) is held, with its subject, for the next tick boundary
  (effect_queue THE DAMAGE KINDS; our design). The game runs a boundary
  every tick, and a mission swap's reset_mission_state drops what is left;
  a harness that never runs either keeps the subject alive. Not a leak:
  `test_the_effect_queue_holds_a_subject_until_the_boundary` pins that it
  is the only holder.

"Dropped" is what a mission swap does (engine.host_loop.reset_mission_state,
the list the swap and the per-test reset share) plus the per-test id
registry clear (in the game a deleted object's ids are released one by one,
objects.release_ids), then a collection and the drain the tick boundary
runs (pending row frees). Never nc.reset().
"""
import gc
import random
import weakref

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native combat bindings not built")

from engine import host_loop  # noqa: E402
from engine.appc import effect_queue  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import ship_motion  # noqa: E402
from engine.core import ids  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.unit import test_native_k2_dispatch as k2  # noqa: E402
from tests.unit import test_native_motion_differential as md  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()
    _set_current_game(None)


def _collect():
    gc.collect()
    nc.drain()          # the finalizers' pending row frees (tick boundary)
    gc.collect()


def _drop_scene():
    """Drop the scene as a mission swap does (no nc.reset):
    reset_mission_state, then reset_sdk_globals' DeleteAllSets."""
    # The scene's Game (Game_SetCurrentPlayer made it) still holds its
    # player: a swap leaves the old Game registered as well (fix-wave
    # report, finding), so this one stand-in stays.
    game = App.Game_GetCurrentGame()
    _set_current_game(None)
    if game is not None:
        ids.unregister(game.GetObjID())
    del game
    host_loop.reset_mission_state(None)
    App.g_kSetManager.DeleteAllSets()
    _collect()


def _alive(refs):
    return [r().GetName() for r in refs if r() is not None]


def _motion_scene(seed=20261104, ticks=30):
    """The 3c motion differential's scene: ten scripted ships in one set,
    random beats (pod conditions among them) and the motion stage."""
    rng = random.Random(seed)
    ships = md._build(rng)
    nm.reset()
    nan_left = [True]
    for _ in range(ticks):
        for _ in range(rng.randrange(4)):
            md._beat(rng, ships, nan_left)
        ship_motion.tick_all_ship_motion(rng.choice(md.DTS))
    return [weakref.ref(s) for s in ships]


def _k2_scene(monkeypatch, keep=None, ticks=40):
    """The K2 dispatch world (Galaxy firing on the Vor'cha, with a
    TrackedInstances ship -> instance map, so K2 and K3 send and pin their
    iids tables), closed. Returns the ships' weakrefs and, when `keep`
    names a ship, that ship (held) and what was read off it before the
    drop."""
    held = None
    with monkeypatch.context() as mp:
        w = k2.World(mp, True, k2.GALAXY_VORCHA, "frees_ships",
                     instances=k2._tracked)
        w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])
        for _ in range(ticks):
            w.tick()
        assert nc._k2_iids_cache[1] != -1, "K2 never pinned an iids table"
        refs = [weakref.ref(s) for s in w.ships.values()]
        if keep is not None:
            held = w.ships[keep]
        w.close()
        del w
    return refs, held


def test_a_dropped_motion_scene_frees_its_ships():
    """Spec §2: the 3c motion differential's scene, dropped, is freed
    without nc.reset(), and its rows' frees are drained."""
    refs = _motion_scene()
    assert len(_alive(refs)) == md.SHIPS
    _drop_scene()
    assert _alive(refs) == []
    assert nc.pending_frees() == []


def test_the_effect_queue_holds_a_subject_until_the_boundary():
    """The motion scene's beats queue damage kinds outside a tick scope
    (COND_WATCH, SUBSYS_EVENT, REPAIR_ADD of a pod): the queue holds each
    subject for the next boundary, by design. Dropped WITHOUT the swap's
    reset of the queue, the ships live -- and the queue is the only thing
    holding them: its boundary frees every one."""
    refs = _motion_scene()
    assert effect_queue._q.combat_effect_size() > 0
    # The scene's Game (Game_SetCurrentPlayer made it) still holds its
    # player: a swap leaves the old Game registered as well (fix-wave
    # report, finding), so this one stand-in stays.
    game = App.Game_GetCurrentGame()
    _set_current_game(None)
    if game is not None:
        ids.unregister(game.GetObjID())
    del game
    App.g_kSetManager.DeleteAllSets()
    _collect()
    assert len(_alive(refs)) > 0
    effect_queue.boundary()
    _collect()
    assert _alive(refs) == []


def test_a_dropped_k2_scene_frees_its_ships(monkeypatch):
    """The iids pins (K2's cache and the kernels' sent keys) no longer keep
    the scene's ship -> instance map, and through it its ships, alive."""
    refs, _ = _k2_scene(monkeypatch)
    _drop_scene()
    assert _alive(refs) == []
    assert nc.pending_frees() == []


def test_a_ship_the_test_still_holds_stays_alive_and_readable(monkeypatch):
    """Review Focus 3: dropping the scene frees only what nothing holds. A
    ship the test keeps survives the drop with its row: still registered
    under its handle, and its values read the same through the row."""
    refs, vorcha = _k2_scene(monkeypatch, keep="Vorcha")
    h = vorcha.__dict__["_nslot"]
    before = (vorcha.GetWorldLocation(), vorcha.GetHull().GetCondition(),
              vorcha.GetVelocityTG(), vorcha.GetName())
    before = (_xyz(before[0]), before[1], _xyz(before[2]), before[3])
    _drop_scene()
    assert "Vorcha" in _alive(refs)
    assert nc._registry.get(h) is vorcha
    assert vorcha.__dict__["_nslot"] == h
    after = (_xyz(vorcha.GetWorldLocation()), vorcha.GetHull().GetCondition(),
             _xyz(vorcha.GetVelocityTG()), vorcha.GetName())
    assert after == before
    nc.audit_mirror()
    assert nc.audit_failures() == []
    del vorcha
    _collect()
    assert _alive(refs) == []


def _xyz(p):
    return (p.x, p.y, p.z)
