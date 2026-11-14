"""Stage 3e Task 4 (spec docs/superpowers/specs/2026-11-14-native-app-stage3e-
close-design.md §2.2, §2.5, §2.6; our design): no stale handle and no thread
can make an object lose its row.

- A stale handle (a row freed behind the object's back: only a test's
  combat_clear without forget_rows makes one) RAISES the binding's
  ValueError at the push; the object keeps its `_nslot`. Before 3e the
  push dropped the row.
- `register` off the main thread raises RuntimeError and gives no row.
- Every mirror push the spec lists, called off the main thread, is queued:
  it writes nothing on the thread, and at the drain the main thread makes
  exactly the binding calls a main-thread call makes.
"""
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
    return obj.__dict__["_nslot"]


def _stale(obj) -> int:
    """Free `obj`'s row behind its back (a test bug, made on purpose)."""
    h = _slot(obj)
    _h.combat_unregister(h)
    return h


def _sensors(name="S"):
    from engine.appc.subsystems import SensorSubsystem
    return SensorSubsystem(name)


class _Lists(ShipSubsystem):
    faces = nc.OwnedFloatList(key="_reload_timers")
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
    assert obj.__dict__["_nslot"] == h      # no drop
    assert nc._registry.get(h) is obj


# ── A stale handle raises (spec §2.2) ────────────────────────────────────────

def test_stale_scalar_native_field_raises_and_keeps_the_handle():
    sub = _sensors()
    h = _stale(sub)
    with pytest.raises(ValueError):
        sub._radius = 2.0
    _assert_kept(sub, h)


def test_stale_owned_scalar_raises_and_keeps_the_handle():
    sub = _sensors()
    h = _stale(sub)
    with pytest.raises(ValueError):
        sub._destroyed = True
    _assert_kept(sub, h)


def test_stale_call_site_raises_and_keeps_the_handle():
    """`_call`, the funnel of 58 pushes: push_ids here."""
    sub = _sensors()
    h = _stale(sub)
    with pytest.raises(ValueError):
        nc.push_ids(sub, "_known_objects", [1, 2])
    _assert_kept(sub, h)


def test_stale_holder_of_a_native_ref_raises():
    sub, other = _sensors("A"), _sensors("B")
    h = _stale(sub)
    with pytest.raises(ValueError):
        sub._parent_subsystem = other
    _assert_kept(sub, h)


def test_stale_referent_of_a_native_ref_raises_and_keeps_both():
    sub, other = _sensors("A"), _sensors("B")
    hs = _slot(sub)
    ho = _stale(other)
    with pytest.raises(ValueError):
        sub._parent_subsystem = other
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
    assert nc._push_pose_table(ship, h, 1) is False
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
    before = dict(nc._registry)
    out = _on_thread(lambda: nc.register(o, "Subsystem"))
    assert isinstance(out.get("error"), RuntimeError), out
    assert "main thread" in str(out["error"])
    assert "_nslot" not in o.__dict__
    assert nc._registry == before
    nc.register(o, "Subsystem")             # the main thread still can
    assert "_nslot" in o.__dict__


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
_WRITE_PREFIXES = ("combat_set", "combat_push", "combat_register",
                   "combat_unregister", "combat_coll_set", "combat_torp_set")


def _writes(calls):
    return [c for c in calls if c[1].startswith(_WRITE_PREFIXES)]


def _ship_scene():
    from engine.appc.properties import SensorProperty
    ship = App.ShipClass_Create("Queued")
    sub = _sensors("Queued sensors")
    prop = SensorProperty("Queued array")
    sub.SetProperty(prop)
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "stage3e_offmain_set")
    pSet.AddObjectToSet(ship, "Queued")
    ship.__dict__["_articulation_leaf"] = "stage3e_no_such_leaf"
    return ship, sub, prop, pSet


# (function name = the label it queues under, its args from the scene)
_PUSHES = [
    ("push_mount_order", lambda s: (s[0],)),
    ("push_arriving", lambda s: (s[0],)),
    ("push_set_members", lambda s: (s[3],)),
    ("push_set_frame", lambda s: (s[3],)),
    ("push_property", lambda s: (s[2],)),
    ("push_ids", lambda s: (s[1], "_known_objects", [7, 8])),
    ("push_field", lambda s: (s[1], "_radius")),
    ("reclassify", lambda s: (s[0],)),
    ("push_posed_parts", lambda s: (s[0],)),
    ("push_pulse_params", lambda s: (s[1],)),
    ("resolve_part_slots", lambda s: (s[0],)),
    ("push_globals", lambda s: ()),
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
