"""Every native table native App layer Stage 11+12 adds that holds objects
or iids is emptied by BOTH resets: ``engine.host_loop.reset_mission_state``
(the mission swap, and the per-test reset) and every entry of
``tests/helpers/in_flight.py`` ``IN_FLIGHT_RESETS`` (the per-test reset and
the headless harness's ``clear_in_flight``). One test per table (spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md, the
Global Constraint); later tasks add theirs.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import threading

import _dauntless_host as _h

from tests.helpers import driver_hooks


def _in_flight_resets():
    from tests.helpers.in_flight import IN_FLIGHT_RESETS
    for module, name in IN_FLIGHT_RESETS:
        getattr(importlib.import_module(module), name)()


def _queue_offmain_write(xi, xg):
    th = threading.Thread(
        target=lambda: _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0))
    th.start()
    th.join(10.0)
    assert not th.is_alive()
    assert _h.transform_offmain_pending() == 1


def test_store_offmain_queue_cleared_by_reset():
    """Task A2: the transform store's off-main queue (store_offmain.h)."""
    from engine import host_loop
    xi, xg = _h.transform_alloc()
    try:
        _queue_offmain_write(xi, xg)
        host_loop.reset_mission_state(None)
        assert _h.transform_offmain_pending() == 0
        _queue_offmain_write(xi, xg)
        _in_flight_resets()
        assert _h.transform_offmain_pending() == 0
        # Cleared, never applied.
        assert tuple(_h.transform_get_position(xi, xg)) == (0.0, 0.0, 0.0)
    finally:
        _h.transform_free(xi, xg)


def _held_proximity_table():
    """A built proximity table: set P, A anchoring a check that watches B
    (native/src/host/proximity_pass.cc holds it after the pass)."""
    import App
    from engine.appc import planet
    from engine.appc.ai import ProximityCheck_Create
    from engine.appc.objects import ObjectClass
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "P")
    a, b = ObjectClass(), ObjectClass()
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(b, "B")
    c = ProximityCheck_Create(900)
    c.SetRadius(1.0)
    s.GetProximityManager().AddObject(c)
    a.AttachObject(c)
    c.AddObjectToCheckList(b, 1)
    planet.evaluate_proximity_checks()
    assert _h.proximity_table_rows() is not None
    return s, a, b, c


def test_proximity_table_cleared_by_reset():
    """Task B3: the proximity pass's table (proximity_pass.cc), which holds
    the last build's sets, checks and watched objects, is dropped by both
    resets (it would otherwise keep a finished mission's objects alive
    until the next door)."""
    import App
    from engine import host_loop
    from engine.appc import planet
    try:
        held = _held_proximity_table()
        host_loop.reset_mission_state(None)
        assert _h.proximity_table_rows() is None
        planet.evaluate_proximity_checks()
        assert _h.proximity_table_rows() is not None
        _in_flight_resets()
        assert _h.proximity_table_rows() is None
        del held
    finally:
        App.g_kSetManager.DeleteSet("P")


def test_step_roster_dropped_by_reset():
    """Task B2 (Track A+B fix round 1, B-m2): the step scan's held Ships
    roster read (StepScan.roster, combat_step_roster: Object row handles)
    is dropped by both resets, so no later step reads an old mission's
    handles as the tick's roster."""
    from engine import host_loop
    from engine.appc import native_combat as nc
    from tests.helpers.sdk_ai_world import world
    world(n_ships=2)
    nc.tick_ships()
    assert _h.combat_step_roster_held()
    host_loop.reset_mission_state(None)
    assert not _h.combat_step_roster_held()
    nc.tick_ships()
    assert _h.combat_step_roster_held()
    _in_flight_resets()
    assert not _h.combat_step_roster_held()
    nc.clear_step()


def _spawned_chunk(parent):
    """One chunk through the production spawn (a real render instance)."""
    from engine.appc import debris_chunk
    return debris_chunk.spawn(_h.create_instance(0), parent, 5,
                              (0.5, 0.0, 0.0), 0.3, 100.0, 100)


def test_chunks_cleared_by_reset():
    """Task C2: the debris chunk table (native/src/host/debris_chunks.h:
    the chunk objects, their render instances and their records) is emptied
    by both resets. A chunk dropped by a reset keeps answering its getters
    from its last record, and a chunk made afterwards gets a fresh key, so
    no later chunk's record is ever read through an old object."""
    import App
    from engine import host_loop
    from engine.appc.sets import SetClass_Create
    from engine.appc.ships import ShipClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "Chunks")
    iids = []
    try:
        parent = ShipClass_Create("Parent")
        parent.SetRadius(1.0)
        parent.SetMass(100.0)
        s.AddObjectToSet(parent, "Parent")
        old = _spawned_chunk(parent)
        iids.append(old.iid)
        key = _h.chunk_key(old)
        where = old.GetWorldLocation()
        assert _h.chunks_live() == [old]
        host_loop.reset_mission_state(None)
        assert _h.chunks_live() == []
        assert _h.chunk_key(old) is None
        assert _h.combat_test_coll_chunk(key) is None
        new = _spawned_chunk(parent)
        iids.append(new.iid)
        assert _h.chunk_key(new) != key
        new.SetTranslateXYZ(9.0, 9.0, 9.0)
        got = old.GetWorldLocation()
        assert (got.x, got.y, got.z) == (where.x, where.y, where.z)
        assert _h.chunks_live() == [new]
        _in_flight_resets()
        assert _h.chunks_live() == []
        assert _h.chunk_key(new) is None
    finally:
        App.g_kSetManager.DeleteSet("Chunks")
        for iid in iids:
            _h.destroy_instance(iid)


def test_ghosts_cleared_by_reset():
    """Task C3: the rock ghost pair table (native/src/host/rock_ghosts.h:
    each pair's two objects and its time left) is emptied by both resets,
    so no later tick unmasks (or keeps alive) an old mission's pieces."""
    import App
    from engine import host_loop
    from engine.rocks.rock import RockClass_Create
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "Ghosts")
    try:
        a = RockClass_Create(1.0, name="GA", hull=1.0e6, mass=100.0)
        b = RockClass_Create(1.0, name="GB", hull=1.0e6, mass=100.0)
        s.AddObjectToSet(a, "GA")
        s.AddObjectToSet(b, "GB")
        _h.ghosts_add([a, b])
        assert [(e["a"], e["b"]) for e in _h.ghosts_entries()] == [(a, b)]
        host_loop.reset_mission_state(None)
        assert _h.ghosts_entries() == []
        _h.ghosts_add([a, b])
        assert len(_h.ghosts_entries()) == 1
        _in_flight_resets()
        assert _h.ghosts_entries() == []
    finally:
        App.g_kSetManager.DeleteSet("Ghosts")


def test_render_roster_cleared_by_reset():
    """Task D1: the render roster (native/src/host/render_roster.h: each
    entry holds its ship and render instance) is emptied by both resets,
    so no later frame feeds (or keeps alive) an old mission's ships, and
    its counts, refusals and the frame's force-python set go with it."""
    from engine import host_loop
    from engine.appc import native_combat as nc
    from engine.appc import native_render_feed as nrf
    from engine.appc.ships import ShipClass
    from tests.helpers import fake_instances
    nc.configure({})
    iid = _h.create_instance(0)
    try:
        for reset in (lambda: host_loop.reset_mission_state(None),
                      _in_flight_resets):
            s = ShipClass()
            fake_instances.make({s: iid})
            assert _h.render_roster_entries() == [(handle_of(s), iid)]
            assert _h.render_roster_force_python([iid]) == [(s, iid)]
            _h.render_roster_note_path(s, "cloak", False)
            assert nrf.counts()["cloak"]["python_ships"] == 1
            reset()
            assert _h.render_roster_entries() == []
            assert _h.render_roster_force_python([]) == []
            assert nrf.counts()["cloak"]["python_ships"] == 0
            del s
    finally:
        fake_instances.make({})
        _h.destroy_instance(iid)


def test_hide_mask_cleared_by_reset():
    """Task D2: the hide mask (native/src/host/hide_mask.h: per roster
    entry its reason bits, last pushed visibility, held warp decision and
    cloak fraction; the readbacks of the last flush's pushes and the last
    cloak-pass push, which hold instances) is emptied by both resets, so no
    old mission's hide, pushed flag or instance outlives the swap."""
    from engine import host_loop, hull_visibility
    from engine.appc.ships import ShipClass
    from tests.helpers import fake_instances
    iid = _h.create_instance(0)
    try:
        for reset in (lambda: host_loop.reset_mission_state(None),
                      _in_flight_resets):
            s = ShipClass()
            m = fake_instances.make({s: iid})
            hull_visibility.begin_frame()
            _h.hide_set(iid, "scope", True)
            _h.hide_warp(True, None)
            hull_visibility.hide(iid, "bridge")
            hull_visibility.flush()
            host_loop._push_cloak_refraction(None, _Owner(m), None)
            assert _h.hide_last_flush() == [(iid, False)]
            assert _h.hide_hidden_iids(()) == frozenset({iid})
            assert _h.cloak_last_push()[1] == []
            reset()
            assert _h.hide_hidden_iids(()) == frozenset()
            assert hull_visibility.hidden_for("warp") == frozenset()
            assert _h.hide_last_flush() == []
            assert _h.cloak_last_push() == (0, [])
            # The entry back through the door: a first sighting (pushed),
            # no bit, no held warp decision kept.
            m = fake_instances.make({s: iid})
            hull_visibility.begin_frame(frozen=True)
            hull_visibility.flush()
            assert _h.hide_last_flush() == [(iid, True)]
            del s, m
    finally:
        fake_instances.make({})
        _h.destroy_instance(iid)


class _Owner:
    """A session holding the owning map (the cloak item walks its roster)."""

    def __init__(self, ship_instances):
        self.ship_instances = ship_instances


def test_audio_records_cleared_by_reset():
    """Task E1: the attached-source table (audio_attach.h) is emptied by
    the per-test reset (IN_FLIGHT_RESETS: each record holds its node; left
    held, an old test's sounds would be pumped in the next one), with its
    python-node count. NOT by reset_mission_state: the deleted Python dict
    survived a mission swap, so a sound keeps following an owner the swap
    keeps (tests/audio/test_attached_sources.py
    test_a_sound_follows_its_owner_through_reset_mission_state)."""
    from engine.audio import attached_sources

    class _Node:
        def GetWorldLocation(self):
            return None

    node = _Node()
    _h.audio_attach_node(7, node)
    assert _h.audio_attached() == [7]
    assert attached_sources.attached_node(_playing(7)) is node
    _in_flight_resets()
    assert _h.audio_attached() == []
    assert _h.audio_attach_counts()["python_nodes"] == 0


def _playing(pid):
    from engine.audio.tg_sound import _PlayingSound
    return _PlayingSound(pid)


def test_a_raising_step_scan_leaves_no_held_roster(monkeypatch):
    """Final review W-4: the combat step's ``finally`` drops the tick's
    roster read even when the step scan raises before it records its scan
    (``_step`` still None): neither ``_tick_ships`` nor the native held
    roster outlives the step."""
    import pytest

    from engine import host_loop
    from engine.appc import native_combat as nc
    from tests.helpers.sdk_ai_world import world
    ships, _target = world(n_ships=2)
    nc.clear_step()
    nc.tick_ships()                     # the host loop's list point
    assert _h.combat_step_roster_held()

    def boom(_ships):
        raise RuntimeError("scan failed")

    driver_hooks.hook(monkeypatch, "parts.resolve_stale", boom)
    try:
        with pytest.raises(RuntimeError, match="scan failed"):
            host_loop._advance_combat_step(ships, 1.0 / 60.0,
                                           push_render_data=False)
        state = _h.test_step_state()
        assert state["step"] is None
        assert state["ships"] is None
        assert not _h.combat_step_roster_held()
    finally:
        nc.clear_step()
