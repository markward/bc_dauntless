"""Stage 3e Task 4 (spec docs/superpowers/specs/2026-11-14-native-app-stage3e-
close-design.md §2.2, §2.5, §2.6; our design): no stale handle and no thread
can make an object lose its row.

- A stale handle (a row freed behind the object's back: only a test's
  combat_clear without forget_rows makes one) RAISES the binding's
  ValueError at the push; the object keeps its handle. Before 3e the
  push dropped the row.
- `register` off the main thread raises RuntimeError and gives no row.
- Every mirror push the spec lists, called off the main thread, is queued:
  it writes nothing on the thread, and at the drain the main thread makes
  exactly the binding calls a main-thread call makes.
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
from engine.appc.subsystems import ShipSubsystem  # noqa: E402
from tests.helpers import obj_members  # noqa: E402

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


class _Lists(ShipSubsystem):
    # A row is one kind (C runtime phase 2 Task 9): the float list is the
    # shields' `_charge_per_second` beside the shields' ramp (a tube's
    # `_reload_timers` is the tube's since Task 11).
    faces = nc.OwnedFloatList(key="_charge_per_second")
    ramp = nc.OwnedRampField(key="_ramp_fraction")
    tgt = nc.OwnedRef("Object", key="_target")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


def _lists():
    o = _Lists()
    nc.register(o, "Subsystem")
    o.faces = [1.0, 2.0]
    o.ramp = [0.5, None]
    return o


def _assert_kept(obj, h):
    """Python dropped nothing: the object keeps its handle (its native
    base). The row object table follows the MIRROR (Stage
    7e Task 3): a live row finds the object, a row freed behind the
    object's back names nothing (until then the Python `_registry` kept
    its entry either way)."""
    assert handle_of(obj) == h      # no drop
    assert nc.row_object(h) is (obj if nc._live(h) else None)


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


def test_stale_call_site_raises_and_keeps_the_handle():
    """`_call`, the funnel of the module-level pushes: push_cond_watch here
    (push_ids, this test's site until Stage 7b, is deleted: its containers
    are owned)."""
    from engine.appc import effect_queue
    sub = _sensors()
    h = _stale(sub)
    with pytest.raises(ValueError):
        nc.push_cond_watch(sub, effect_queue.WATCH_CONDITION)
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
    o = _lists()
    h = _stale(o)
    with pytest.raises(ValueError):
        o.faces = [3.0, 4.0]
    with pytest.raises(ValueError):
        type(o).faces.set_at(o, 0, 5.0)
    with pytest.raises(ValueError):
        type(o).ramp.set_at(o, 1, 0.25)
    _assert_kept(o, h)
    assert "faces" not in o.__dict__ and "ramp" not in o.__dict__


def test_stale_referent_of_an_owned_ref_raises_and_keeps_both():
    o = _lists()
    ho = _slot(o)
    ship = App.ShipClass_Create("Stale target")
    hs = _stale(ship)
    with pytest.raises(ValueError):
        o.tgt = ship
    _assert_kept(o, ho)
    _assert_kept(ship, hs)


def test_stale_owned_pose_map_raises_and_keeps_the_handle():
    ship = App.ShipClass_Create("Stale poses")
    h = _stale(ship)
    with pytest.raises(ValueError):
        ship._articulation_poses = {}
    _assert_kept(ship, h)


def test_unencodable_pose_table_keeps_the_row(monkeypatch):
    """`_push_pose_table`'s old drop=True: a pose table that cannot be
    encoded (OwnedPoseMap validates its values, so only a raising rig
    lookup reaches it) pushes nothing and keeps the row, as the mid-walk
    heal (drop=False) always did."""
    ship = App.ShipClass_Create("Bad table")
    h = _slot(ship)

    def boom(*_a):
        raise TypeError("no table")
    monkeypatch.setattr(nc, "_pose_table", boom)
    monkeypatch.setattr(nc, "_posed_flag", lambda _s: 1)
    gen = nc._part_gen
    assert nc._push_pose_table(ship, h, 1) is False
    # Slots resolved against the table last pushed read stale now.
    assert nc._part_gen == gen + 1
    nc.push_posed_parts(ship)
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
_NO_ARGS = {"combat_set_part_gen"}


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
# Task 3; push_set_members' only binding call).
_WRITE_PREFIXES = ("combat_set", "combat_push", "combat_register",
                   "combat_unregister", "combat_coll_set", "combat_torp_set",
                   "set_index_write_contacts")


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
    ship.__dict__["_articulation_leaf"] = "stage3e_no_such_leaf"
    ammo = TorpedoAmmoType("Queued photon", script="Tactical.Projectiles.PhotonTorpedo")
    tprop = TorpedoSystemProperty("Queued torpedoes")
    tsys = TorpedoSystem("Queued tubes")
    tsys.SetProperty(tprop)
    tprop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    # A pulse cannon: push_pulse_params writes a pulse weapon's record.
    from engine.appc.weapon_subsystems import PulseWeapon
    cannon = PulseWeapon("Queued cannon")
    return ship, sub, prop, pSet, ammo, tprop, cannon


# (function name = the label it queues under, its args from the scene)
_PUSHES = [
    ("push_mount_order", lambda s: (s[0],)),
    ("push_arriving", lambda s: (s[0],)),
    ("push_set_members", lambda s: (s[3],)),
    ("push_set_frame", lambda s: (s[3],)),
    # push_property is gone (C runtime phase 2 Task 7): a property
    # template's C setters write its record at the call (properties_native.h).
    # push_ids is gone (7b Task 6): its two containers (`_known_objects`,
    # `_probe_ids`) are owned since Stage 7b Task 4 (whole writes, no push).
    # push_field is not listed since Stage 7 (7c + 7d integrated): no
    # mirrored NativeField is left for it to re-push (the ledger,
    # test_mirrored_field_ledger.py, holds only the watcher slots and the
    # articulation leaf, which push through their own calls), so on the
    # main thread it writes nothing. The fields it last named are owned:
    # the subsystem `_radius` (7b Task 2), `_target_subsystem` (7c Task 2),
    # `_containing_set` (7d Task 5).
    ("reclassify", lambda s: (s[0],)),
    ("push_posed_parts", lambda s: (s[0],)),
    ("push_pulse_params", lambda s: (s[6],)),
    ("resolve_part_slots", lambda s: (s[0],)),
    ("push_globals", lambda s: ()),
    ("push_ammo_launch", lambda s: (s[4],)),
    ("_push_ammo_row", lambda s: (s[4],)),
    ("push_slot0_launch", lambda s: (s[5],)),
    ("_push_slot0_row", lambda s: (s[5],)),
]


@pytest.mark.parametrize("name,args", _PUSHES, ids=[p[0] for p in _PUSHES])
def test_each_listed_push_queues_off_the_main_thread(monkeypatch, name,
                                                      args):
    monkeypatch.setattr(nc, "_pulse_params", lambda _b: (0, 0.0, 0.0))
    scene = _ship_scene()
    try:
        fn = getattr(nc, name)
        gc.collect()
        nc.drain()
        rec = _Recorder(_h)
        monkeypatch.setattr(nc, "_h", rec)
        # The reference: the same call on the main thread.
        fn(*args(scene))
        main = _seq(_writes(rec.calls))
        assert main, "%s wrote nothing on the main thread" % name
        rec.calls.clear()
        out = _on_thread(lambda: fn(*args(scene)))
        assert "error" not in out, out
        assert _writes(rec.calls) == [], "%s wrote on the thread" % name
        assert [label for _o, label in nc.pending_pushes()] == [name]
        nc.drain()
        assert all(c[0] == _MAIN for c in rec.calls)
        # The drain applies pending frees first (an earlier test's garbage,
        # collected meanwhile): no listed push unregisters a row itself.
        assert _seq([c for c in _writes(rec.calls)
                     if c[1] != "combat_unregister"]) == main
        assert nc.pending_pushes() == []
    finally:
        App.g_kSetManager.DeleteSet("stage3e_offmain_set")


def test_a_queued_push_reads_the_state_at_the_drain(monkeypatch):
    """The drain re-runs the push, so it writes what the object holds THEN:
    a set member added after the thread's call is in the pushed list."""
    scene = _ship_scene()
    pSet = scene[3]
    try:
        _on_thread(lambda: nc.push_set_members(pSet))
        late = App.ShipClass_Create("Late")
        pSet.AddObjectToSet(late, "Late")
        nc.drain()
        assert _slot(late) in _h.combat_dump(_slot(pSet))["ships"]
    finally:
        App.g_kSetManager.DeleteSet("stage3e_offmain_set")


def test_the_gil_release_checklist_names_no_unqueued_push():
    """THE GIL RELEASE checklist (host_bindings.cc) ticks only what is
    queued; register is guarded now, not an open item."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[2]
           / "native/src/host/host_bindings.cc").read_text()
    start = src.index("// THE GIL RELEASE")
    block = src[start:src.index("enum class ComputeSite")]
    assert "_main_or_queue" in block
    assert "[ ] register" not in block


# ── The torpedo table's writers (review I2) ──────────────────────────────────

_TSET = "stage3e_offmain_torps"


@pytest.fixture
def torps():
    from engine.appc import projectiles
    from engine.appc.sets import SetClass
    nc.torpedo_table_rebuild(projectiles._active)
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
    t._source_ship = src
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


def test_a_queued_torpedo_field_pushes_the_value_it_carries_at_the_drain(
        torps, monkeypatch):
    """`_damage` is owned by the torpedo row since Stage 7b Task 5: an
    off-main write is queued WITH its value, so a later main-thread write
    is overwritten by it at the drain (the owned rule, spec 2026-11-18 §8
    item 7; the mirrored TorpedoField re-pushed what the torpedo held at
    the drain, 7.0)."""
    projectiles, src = torps
    t = _torpedo(projectiles, src)
    rec = _recording(monkeypatch)
    out = _on_thread(lambda: setattr(t, "_damage", 5.0))
    assert "error" not in out, out
    assert _thread_writes(rec) == []
    t._damage = 7.0                         # main thread, before the drain
    assert _torp_row(t)["damage"] == 7.0
    nc.drain()
    assert _thread_writes(rec) == []
    assert _torp_row(t)["damage"] == 5.0


def test_a_queued_push_torpedo_field_pushes_the_value_held_at_the_drain(
        torps, monkeypatch):
    projectiles, src = torps
    t = _torpedo(projectiles, src)
    other = App.ShipClass_Create("TorpSrc2")
    rec = _recording(monkeypatch)
    out = _on_thread(lambda: setattr(t, "_source_ship", other))
    assert "error" not in out, out
    assert _thread_writes(rec) == []
    assert [label for _o, label in nc.pending_pushes()] == [
        "push_torpedo_field"]
    nc.drain()
    assert _torp_row(t)["source"] == _slot(other)


@pytest.mark.parametrize("op", ["append", "remove"])
def test_an_off_main_table_append_or_remove_rebuilds_at_the_next_read(
        torps, monkeypatch, op):
    """torpedo_row_add / torpedo_row_drop off the main thread write nothing
    there; the drain marks the table dirty, and the next read rebuilds it
    from `_active` as it is then: the rows a main-thread call gives."""
    projectiles, src = torps
    a = _torpedo(projectiles, src)
    from engine.appc.math import TGPoint3
    from engine.appc.projectiles import Torpedo
    b = Torpedo()
    b._source_ship = src
    obj_members.put(b, _velocity=TGPoint3(0.0, 5.0, 0.0))
    if op == "remove":
        projectiles.register(b)
    nc._k3_table_current()
    rec = _recording(monkeypatch)
    if op == "append":
        out = _on_thread(lambda: projectiles._active.append(b))
    else:
        out = _on_thread(lambda: projectiles._active.remove(b))
    assert "error" not in out, out
    assert _thread_writes(rec) == []
    assert [label for _o, label in nc.pending_pushes()] == [
        "torpedo_row_add" if op == "append" else "torpedo_row_drop"]
    nc.drain()
    assert nc._k3_dirty
    nc._k3_table_current()
    assert not nc._k3_dirty
    want = [t.__dict__["_k3_row"] for t in projectiles._active]
    assert list(_h.combat_torp_handles()) == want
    assert (a in projectiles._active, b in projectiles._active) == (
        True, op == "append")
    if op == "remove":
        assert "_k3_row" not in b.__dict__
