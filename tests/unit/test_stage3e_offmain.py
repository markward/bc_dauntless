"""Stage 3e Task 4 (spec docs/superpowers/specs/2026-11-14-native-app-stage3e-
close-design.md §2.2, §2.5, §2.6; our design): no stale handle and no thread
can make an object lose its row.

- A stale handle (a row freed behind the object's back: only a test's
  combat_clear without forget_rows makes one) RAISES the binding's
  ValueError at the push; the object keeps its handle. Before 3e the
  push dropped the row.
- `register` off the main thread raises RuntimeError and gives no row.
- Every mirror push the spec lists, called off the main thread, is REFUSED
  (T20 slice 20-F1; until then it was queued): RuntimeError, nothing
  written. The writes with a real off-main caller are native records
  (tests/unit/test_offmain_queue.py).
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import threading

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import row_read  # noqa: E402
from engine.appc.subsystems import ShipSubsystem  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import art_members

_MAIN = threading.main_thread().ident


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _slot(obj):
    return handle_of(obj)


def _stale(obj) -> int:
    """Free `obj`'s row behind its back (a test bug, made on purpose)."""
    h = _slot(obj)
    _h.combat_unregister(h)
    return h


def _sensors(name="S"):
    from engine.appc.subsystems import SensorSubsystem
    return SensorSubsystem(name)


def _shields():
    """A real shield subsystem holding a float list and a ramp (the stale
    writes below are the record's raw writes, tests/helpers/sub_members)."""
    from engine.appc.subsystems import ShieldSubsystem
    o = ShieldSubsystem("Stale shields")
    _sm.put(o, _charge_per_second=[1.0, 2.0, 0.0, 0.0, 0.0, 0.0],
            _ramp_fraction=[0.5, None, None, None, None, None])
    return o


def _assert_kept(obj, h):
    """Python dropped nothing: the object keeps its handle (its native
    base). The row object table follows the MIRROR (Stage
    7e Task 3): a live row finds the object, a row freed behind the
    object's back names nothing (until then the Python `_registry` kept
    its entry either way)."""
    assert handle_of(obj) == h      # no drop
    assert nc.row_object(h) is (obj if row_read.live(h) else None)


# ── A stale handle raises (spec §2.2) ────────────────────────────────────────

def test_stale_scalar_native_field_raises_and_keeps_the_handle():
    sub = _sensors()
    h = _stale(sub)
    with pytest.raises(ValueError):
        obj_members.put(sub, _radius=2.0)
    _assert_kept(sub, h)


def test_stale_owned_scalar_raises_and_keeps_the_handle():
    sub = _sensors()
    h = _stale(sub)
    with pytest.raises(ValueError):
        _sm.put(sub, _destroyed=True)
    _assert_kept(sub, h)


def test_stale_holder_of_a_native_ref_raises():
    sub, other = _sensors("A"), _sensors("B")
    h = _stale(sub)
    with pytest.raises(ValueError):
        _sm.put(sub, _parent_subsystem=other)
    _assert_kept(sub, h)


def test_stale_referent_of_a_native_ref_raises_and_keeps_both():
    sub, other = _sensors("A"), _sensors("B")
    hs = _slot(sub)
    ho = _stale(other)
    with pytest.raises(ValueError):
        _sm.put(sub, _parent_subsystem=other)
    _assert_kept(sub, hs)
    _assert_kept(other, ho)


def test_stale_owned_lists_raise_and_keep_the_handle():
    o = _shields()
    h = _stale(o)
    with pytest.raises(ValueError):
        _sm.put(o, _charge_per_second=[3.0, 4.0, 0.0, 0.0, 0.0, 0.0])
    with pytest.raises(ValueError):
        _sm.put(o, _ramp_fraction=[None, 0.25, None, None, None, None])
    _assert_kept(o, h)
    assert "_charge_per_second" not in o.__dict__
    assert "_ramp_fraction" not in o.__dict__


def test_stale_referent_of_an_owned_ref_raises_and_keeps_both():
    from engine.appc.weapon_subsystems import PhaserSystem
    o = PhaserSystem("Stale holder")
    ho = _slot(o)
    ship = App.ShipClass_Create("Stale target")
    hs = _stale(ship)
    with pytest.raises(ValueError):
        _sm.put(o, _target=ship)
    _assert_kept(o, ho)
    _assert_kept(ship, hs)


def test_stale_owned_pose_map_raises_and_keeps_the_handle():
    ship = App.ShipClass_Create("Stale poses")
    h = _stale(ship)
    with pytest.raises(ValueError):
        art_members.put(ship, poses={})
    _assert_kept(ship, h)


def test_unencodable_pose_table_keeps_the_row(monkeypatch):
    """`_push_pose_table`'s old drop=True: a pose table that cannot be
    encoded pushes nothing and keeps the row, as the mid-walk heal
    (drop=False) always did. The table is C (part_slots.h; T20 slice
    20-I3a): a name of the table with no pose reads part_pose.IDENTITY BY
    NAME, so an IDENTITY that is no pose makes it unencodable."""
    from engine.appc import part_pose
    from tests.helpers import art_members
    ship = App.ShipClass_Create("Bad table")
    h = _slot(ship)
    art_members.put(ship, poses={"wing": part_pose.hinge_pose(
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 10.0)})
    assert _h.part_posed_flag(ship) == 1
    monkeypatch.setattr(part_pose, "IDENTITY", None)    # `R, t = None`
    gen = nc.part_gen()
    assert _h.test_push_pose_table(ship, h, 1, ("wing", "no pose")) is False
    # Slots resolved against the table last pushed read stale now.
    assert nc.part_gen() == gen + 1
    _h.part_push_posed(ship)
    _assert_kept(ship, h)
    assert _h.combat_dump(h)["has_posed_parts"] == 1


# ── register off the main thread raises (spec §2.5) ──────────────────────────

class _Bare(ShipSubsystem):
    def __init__(self) -> None:
        pass


def _on_thread(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:      # reported on the main thread
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join(10.0)
    assert not t.is_alive()
    return out


def test_register_off_the_main_thread_raises_and_gives_no_row():
    o = _Bare()
    before = nc.row_objects()
    out = _on_thread(lambda: nc.register(o, "Subsystem"))
    assert isinstance(out.get("error"), RuntimeError), out
    assert "main thread" in str(out["error"])
    assert handle_of(o) is None
    assert nc.row_objects() == before
    nc.register(o, "Subsystem")             # the main thread still can
    assert handle_of(o) is not None


# ── Every listed push is queued off the main thread (spec §2.6) ─────────────

class _Recorder:
    """Stands in for nc._h: records every binding call (thread, name,
    args) and forwards it."""

    def __init__(self, real):
        self._real = real
        self.calls = []

    def __getattr__(self, name):
        fn = getattr(self._real, name)
        if not callable(fn):
            return fn

        def call(*a, **kw):
            self.calls.append((threading.get_ident(), name, a, kw))
            return fn(*a, **kw)
        return call


# The part-map generation moves on with every bump: compared by name only.
_NO_ARGS = {"combat_push_part_gen"}


def _seq(calls):
    out = []
    for ident, name, a, kw in calls:
        if name in _NO_ARGS:
            out.append((name,))
        else:
            out.append((name, repr(a), repr(sorted(kw.items()))))
    return out


# The bindings that write native state (the rest -- dumps, gets, the
# drain's session checks -- only read, and reads are not this file's topic).
# set_index_write_contacts: the Set row's ids, written natively (Stage 7d
# Task 3; push_set_members' only binding call). class_facts_write: a row's
# class facts, written natively (T20 slice 20-G5a: the deleted `_flags`
# loop's combat_set_i calls).
_WRITE_PREFIXES = ("combat_set", "combat_push", "combat_register",
                   "combat_unregister", "combat_coll_set", "combat_torp_set",
                   "set_index_write_contacts", "class_facts_write")


def _writes(calls):
    return [c for c in calls if c[1].startswith(_WRITE_PREFIXES)]


def _ship_scene():
    from engine.appc.properties import SensorProperty, TorpedoSystemProperty
    from engine.appc.weapon_subsystems import TorpedoAmmoType, TorpedoSystem
    ship = App.ShipClass_Create("Queued")
    sub = _sensors("Queued sensors")
    prop = SensorProperty("Queued array")
    sub.SetProperty(prop)
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "stage3e_offmain_set")
    pSet.AddObjectToSet(ship, "Queued")
    art_members.set_leaf(ship, "stage3e_no_such_leaf")
    ammo = TorpedoAmmoType("Queued photon", script="Tactical.Projectiles.PhotonTorpedo")
    tprop = TorpedoSystemProperty("Queued torpedoes")
    tsys = TorpedoSystem("Queued tubes")
    tsys.SetProperty(tprop)
    tprop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    # A pulse cannon (its launch push is C since T20 slice 20-I2a).
    from engine.appc.weapon_subsystems import PulseWeapon
    cannon = PulseWeapon("Queued cannon")
    return ship, sub, prop, pSet, ammo, tprop, cannon


# (function name = the label it queues under, its args from the scene)
_PUSHES = [
    # (push_mount_order, push_posed_parts and resolve_part_slots left with
    # T20 slice 20-I3a: they are C, part_slots.h, and each refuses off the
    # main thread first -- tests/unit/test_kernel_drivers_native.py
    # test_every_writer_and_driver_refuses_off_the_main_thread_first.)
    # (push_arriving left with T20 slice 20-WE: it is C and refuses off the
    # main thread, test_push_arriving_is_refused_off_the_main_thread.)
    # (push_set_members left with T20 slice 20-I3b: a Set's registration
    # calls the binding set_index_write_contacts, and an off-main door's
    # write is a native record, test_a_deferred_set_row_reads_the_state_at_
    # the_drain.)
    # (push_set_frame is not here: a mod thread's AddSet reaches it, so it
    # is queued, test_push_set_frame_is_queued_off_the_main_thread.)
    # push_property is gone (C runtime phase 2 Task 7): a property
    # template's C setters write its record at the call (properties_native.h).
    # push_ids is gone (7b Task 6): its two containers (`_known_objects`,
    # `_probe_ids`) are owned since Stage 7b Task 4 (whole writes, no push).
    # push_field is gone (T20 slice 20-G1, with the descriptors it
    # re-pushed through): the fields it last named -- the subsystem
    # `_radius`, `_target_subsystem`, `_containing_set` -- are native record
    # members.
    # (reclassify left with T20 slice 20-Xb X-6: deleted, no engine caller.)
    # (push_globals left with T20 slice 20-I3b: it is C, mirror_globals.h,
    # and refuses off the main thread first --
    # tests/unit/test_kernel_drivers_native.py
    # test_every_writer_and_driver_refuses_off_the_main_thread_first.)
    # (push_pulse_params, push_ammo_launch, _push_ammo_row,
    # push_slot0_launch and _push_slot0_row left with T20 slice 20-I2a: the
    # launch cache is C, launch_cache.h, and each of its doors refuses off
    # the main thread first --
    # tests/unit/test_kernel_drivers_native.py
    # test_every_writer_and_driver_refuses_off_the_main_thread_first.)
]


@pytest.mark.parametrize("name,args", _PUSHES, ids=[p[0] for p in _PUSHES])
def test_each_listed_push_is_refused_off_the_main_thread(monkeypatch, name,
                                                         args):
    """T20 slice 20-F1 (Ruling T20-3 F-5): none of these has a real
    off-main caller (its C callers refuse first), so called off the main
    thread it raises RuntimeError before anything is written or queued.
    (Until 20-F1 each was queued and re-run at the drain.)"""
    scene = _ship_scene()
    try:
        fn = getattr(nc, name)
        gc.collect()
        nc.drain()
        rec = _Recorder(_h)
        monkeypatch.setattr(nc, "_h", rec)
        # The reference: the same call on the main thread writes.
        fn(*args(scene))
        main = _seq(_writes(rec.calls))
        assert main, "%s wrote nothing on the main thread" % name
        rec.calls.clear()
        out = _on_thread(lambda: fn(*args(scene)))
        assert type(out.get("error")) is RuntimeError, out
        assert "off the main thread" in str(out["error"]), out
        assert name in str(out["error"]), out
        # The check is FIRST: not one binding was called on the thread.
        assert rec.calls == [], "%s reached the bindings on the thread" % name
        assert _h.offmain_pending() == []
        nc.drain()
        # (THE DRAIN is C, T20 slice 20-F2: its frees' unregisters never
        # pass through native_combat._h, so no filter is needed.)
        assert _writes(rec.calls) == []
    finally:
        App.g_kSetManager.DeleteSet("stage3e_offmain_set")


def _frames_row(pSet):
    """The Set row's two frames as push_set_frame writes them: its
    frames.frame_of (system id, anchor) and its profile frame."""
    row = _h.combat_dump(_slot(pSet))
    return (_h.frame_of_set(_slot(pSet)), row["profile"], row["mapped"],
            row["anchor"], row["star"])


def test_push_set_frame_is_queued_off_the_main_thread():
    """The one listed push with a real off-main caller (SetManager.AddSet
    renames the set: ruling AB-2's mod-thread call; Ruling CPA-82): off the
    main thread it writes nothing there and queues ONE record; the main
    thread's drain replays it through the C body (set_frames.h; T20 slice
    20-I3b), which writes what a main-thread push writes."""
    scene = _ship_scene()
    pSet = scene[3]
    h = _slot(pSet)
    try:
        gc.collect()
        nc.drain()
        nc.push_set_frame(pSet)
        main = _frames_row(pSet)
        # The row disturbed, so only a body that runs can restore it.
        _h.test_set_row_put(
            pSet, frame=(_h.FRAME_UNRESOLVED, (0.0, 0.0, 0.0)),
            profile_frame=(nc.REF_UNREPRESENTABLE, (0.0, 0.0, 0.0),
                           (0.0, 0.0, 0.0)))
        disturbed = _frames_row(pSet)
        assert disturbed != main
        counts = _h.test_set_frame_counts()
        out = _on_thread(lambda: nc.push_set_frame(pSet))
        assert "error" not in out, out
        after = _h.test_set_frame_counts()
        # Recorded, not run: no body ran, nothing written.
        assert after["queued"] == counts["queued"] + 1
        assert after["pushes"] == counts["pushes"]
        assert _frames_row(pSet) == disturbed
        assert _h.offmain_pending() == [(pSet, "push_set_frame")]
        nc.drain()
        # The drain ran the body once, on the main thread.
        assert _h.test_set_frame_counts()["pushes"] == after["pushes"] + 1
        assert _frames_row(pSet) == main
        assert _h.offmain_pending() == []
        # The real caller: a rename on another thread.
        out = _on_thread(lambda: pSet.SetName("stage3e_offmain_set"))
        assert "error" not in out, out
        assert _h.offmain_pending() == [(pSet, "push_set_frame")]
        nc.drain()
        assert _h.offmain_pending() == []
    finally:
        App.g_kSetManager.DeleteSet("stage3e_offmain_set")


def test_push_arriving_is_refused_off_the_main_thread():
    """T20 slice 20-WE: push_arriving is C (travel_native.h); off the main
    thread it raises RuntimeError and queues nothing (the deleted Python
    push queued); the row's flag is unchanged until a main-thread push."""
    from engine.appc.subsystems import WarpEngineSubsystem
    scene = _ship_scene()
    ship = scene[0]
    try:
        warp = WarpEngineSubsystem("Queued warp")
        ship.SetWarpEngineSubsystem(warp)
        _sm.put(warp, _dewarp_drive=(0.0,) * 6 + (
            1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0) + (0.0,))
        nc.drain()
        out = _on_thread(lambda: _h.warp_push_arriving(ship))
        assert type(out.get("error")) is RuntimeError, out
        assert _h.offmain_pending() == []
        assert _h.combat_dump(_slot(ship))["arriving"] == 0
        _h.warp_push_arriving(ship)
        assert _h.combat_dump(_slot(ship))["arriving"] == 1
    finally:
        App.g_kSetManager.DeleteSet("stage3e_offmain_set")


def test_a_deferred_set_row_reads_the_state_at_the_drain(monkeypatch):
    """The one set write with a real off-main caller (a door or hide on a
    mod's thread: set_index's DEFERRED) is a native record, and the drain
    writes what the set holds THEN: a member added after the thread's call
    is in the written list."""
    from engine.appc import set_index
    scene = _ship_scene()
    pSet = scene[3]
    try:
        out = _on_thread(lambda: set_index._follow(pSet, set_index.DEFERRED))
        assert "error" not in out, out
        assert [label for o, label in _h.offmain_pending() if o is pSet] == [
            "push_set_members"]
        late = App.ShipClass_Create("Late")
        pSet.AddObjectToSet(late, "Late")
        nc.drain()
        assert _slot(late) in _h.combat_dump(_slot(pSet))["ships"]
        assert _h.offmain_pending() == []
    finally:
        App.g_kSetManager.DeleteSet("stage3e_offmain_set")


# (test_the_gil_release_checklist_names_no_unqueued_push left with T20 slice
# 20-F1: it read host_bindings.cc's checklist comment for a decorator's
# name. The behaviour is pinned above (every listed push refuses off the
# main thread) and in tests/unit/test_offmain_queue.py.)


# ── The torpedo table's writers (review I2) ──────────────────────────────────

_TSET = "stage3e_offmain_torps"


@pytest.fixture
def torps():
    from engine.appc import projectiles
    from engine.appc.sets import SetClass
    _h.torpedo_table_rebuild(projectiles._active)
    s = SetClass()
    s.SetName(_TSET)
    App.g_kSetManager._sets[_TSET] = s
    ship = App.ShipClass_Create("TorpSrc")
    s.AddObjectToSet(ship, "TorpSrc")
    yield projectiles, ship
    for t in list(projectiles._active):
        projectiles.expire(t)
    App.g_kSetManager._sets.pop(_TSET, None)


def _torpedo(projectiles, src):
    from engine.appc.math import TGPoint3
    from engine.appc.projectiles import Torpedo
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    obj_members.put(t, _velocity=TGPoint3(0.0, 10.0, 0.0))
    projectiles.register(t)
    return t


def _torp_row(t):
    return _h.combat_torp_dump(t.__dict__["_k3_row"])


def _recording(monkeypatch):
    rec = _Recorder(_h)
    monkeypatch.setattr(nc, "_h", rec)
    return rec


def _thread_writes(rec):
    return [c for c in _writes(rec.calls) if c[0] != _MAIN]


@pytest.mark.parametrize("member, value", [
    ("_damage", 5.0), ("_source_ship", "other")])
def test_an_off_main_torpedo_write_is_refused_nothing_queued(
        torps, monkeypatch, member, value):
    """C runtime phase 2 Task 11c: a torpedo's members are its native
    record's (torpedoes_native.h), and a write off the main thread is
    refused first (RuntimeError), nothing written and nothing queued --
    the deleted owned descriptors and push_torpedo_field queued it with its
    value for the drain (the retired
    test_a_queued_torpedo_field_pushes_the_value_it_carries_at_the_drain and
    test_a_queued_push_torpedo_field_pushes_the_value_held_at_the_drain)."""
    projectiles, src = torps
    t = _torpedo(projectiles, src)
    if value == "other":
        value = App.ShipClass_Create("TorpSrc2")
    before = _torp_row(t)
    rec = _recording(monkeypatch)
    out = _on_thread(lambda: _sm.put(t, **{member: value}))
    assert isinstance(out.get("error"), RuntimeError), out
    assert "main thread" in str(out["error"])
    assert _thread_writes(rec) == []
    assert _h.offmain_pending() == []
    nc.drain()
    assert _torp_row(t) == before


@pytest.mark.parametrize("op", ["append", "remove"])
def test_an_off_main_table_append_or_remove_is_refused(
        torps, monkeypatch, op):
    """`_active`'s append / remove off the main thread is refused (the
    registry is C: torpedoes_native.h THE REGISTRY; AB-2), checked FIRST:
    RuntimeError, nothing written -- the list, the K3 table and the
    incoming-torpedo scan as they were. The retired
    test_an_off_main_table_append_or_remove_rebuilds_at_the_next_read pinned
    the deleted Python hooks' queue (torpedo_row_add / _drop) and its drain."""
    projectiles, src = torps
    a = _torpedo(projectiles, src)
    from engine.appc.math import TGPoint3
    from engine.appc.projectiles import Torpedo
    b = Torpedo()
    _sm.put(b, _source_ship=src)
    obj_members.put(b, _velocity=TGPoint3(0.0, 5.0, 0.0))
    if op == "remove":
        projectiles.register(b)
    _h.torpedo_table_current()
    projectiles.incoming_ids(src, 1.0, 0, False)     # the scan live
    before = (list(projectiles._active), list(_h.combat_torp_handles()),
              _h.torpedo_registry_probe())
    rec = _recording(monkeypatch)
    if op == "append":
        out = _on_thread(lambda: projectiles._active.append(b))
    else:
        out = _on_thread(lambda: projectiles._active.remove(b))
    assert isinstance(out.get("error"), RuntimeError), out
    assert "main thread" in str(out["error"])
    assert _thread_writes(rec) == []
    assert _h.offmain_pending() == []
    after = (list(projectiles._active), list(_h.combat_torp_handles()),
             _h.torpedo_registry_probe())
    assert after == before
    assert (a in projectiles._active, b in projectiles._active) == (
        True, op == "remove")
