from tests.helpers import main_thread
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import os
import struct
import pytest

os.environ.setdefault("OPEN_STBC_AUDIO", "0")
_dauntless_host = pytest.importorskip("_dauntless_host")

from engine.audio import attached_sources
from engine.audio.tg_sound import (
    TGSound, TGSoundManager, init_audio_for_tests, shutdown_audio_for_tests,
)


def _wav():
    data = struct.pack("<h", 0) * 8
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
            + b"fmt " + struct.pack("<I", 16)
            + struct.pack("<HHIIHH", 1, 1, 22050, 44100, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


class _Loc:
    def __init__(self, x, y, z): self.x, self.y, self.z = x, y, z


class _FakeNode:
    """Stands in for _ObjectNodeRef: the only contract is GetWorldLocation()."""
    def __init__(self, loc): self._loc = loc
    def GetWorldLocation(self): return self._loc


class _ChainableStub:
    """Mimics TGObject.__getattr__ -> _Stub: truthy, and coerces to 0.0.

    This is the trap the whole task exists to close — a stub node must fall
    back to non-positional, never silently pin the sound to the world origin.
    """
    def __call__(self, *a, **k): return self
    def __getattr__(self, _n): return self
    def __float__(self): return 0.0


@pytest.fixture
def audio(tmp_path):
    attached_sources.reset_for_tests()
    init_audio_for_tests()
    wav = tmp_path / "x.wav"
    wav.write_bytes(_wav())
    TGSoundManager.instance().LoadSound(str(wav), "Torp", TGSound.LS_3D)
    yield TGSoundManager.instance()
    shutdown_audio_for_tests()
    attached_sources.reset_for_tests()


def test_node_world_position_reads_the_node():
    assert attached_sources.node_world_position(_FakeNode(_Loc(1.0, 2.0, 3.0))) == (1.0, 2.0, 3.0)


def test_node_world_position_rejects_stub_node():
    """A chainable stub must yield None, not (0.0, 0.0, 0.0)."""
    assert attached_sources.node_world_position(_ChainableStub()) is None
    assert attached_sources.node_world_position(None) is None
    assert attached_sources.node_world_position(_FakeNode(None)) is None


def test_attach_to_node_tracks_the_object_each_pump(audio):
    snd = audio.GetSound("Torp")
    loc = _Loc(10.0, 0.0, 0.0)
    snd.AttachToNode(_FakeNode(loc))
    handle = snd.Play()
    assert handle is not None

    _dauntless_host.audio.clear_command_log()
    loc.x = 25.0
    attached_sources.pump(dt=0.016)

    moves = [c for c in _dauntless_host.audio.debug_command_log()
             if c["op"] == "set_position"]
    assert moves, "AttachToNode must move the source when the object moves"
    assert moves[-1]["f"][0] == 25.0


def test_stopped_handle_is_dropped_from_the_pump(audio):
    snd = audio.GetSound("Torp")
    snd.AttachToNode(_FakeNode(_Loc(1.0, 1.0, 1.0)))
    handle = snd.Play()

    # Positive precondition: prove the sound really was being pumped BEFORE
    # Stop() -- otherwise the "no set_position after Stop()" assertion below
    # is vacuously true even if attach() never tracked anything at all.
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    moves = [c for c in _dauntless_host.audio.debug_command_log()
             if c["op"] == "set_position"]
    assert moves, "sound must be attached and pumping before Stop() is called"

    handle.Stop()

    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert not [c for c in _dauntless_host.audio.debug_command_log()
                if c["op"] == "set_position"]


def test_dead_object_is_dropped_from_the_pump(audio):
    """_ObjectNodeRef is weak — a GC'd ship must not keep the source pumping."""
    import weakref

    class _Owner:
        def GetWorldLocation(self): return _Loc(5.0, 5.0, 5.0)

    owner = _Owner()
    ref = weakref.ref(owner)

    class _WeakNode:
        def GetWorldLocation(self):
            o = ref()
            return None if o is None else o.GetWorldLocation()

    snd = audio.GetSound("Torp")
    snd.AttachToNode(_WeakNode())
    snd.Play()

    # Positive precondition: prove the sound really was being pumped WHILE
    # the owner was still alive -- otherwise the "no set_position after
    # del owner" assertion below is vacuously true even if attach() never
    # tracked anything at all.
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    moves = [c for c in _dauntless_host.audio.debug_command_log()
             if c["op"] == "set_position"]
    assert moves, "sound must be attached and pumping while the owner is alive"

    del owner

    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert not [c for c in _dauntless_host.audio.debug_command_log()
                if c["op"] == "set_position"]


def test_finished_one_shot_is_dropped_from_the_pump(audio):
    """A one-shot that finishes naturally must not pump a dead pid forever.

    The C++ AudioSystem reaps a finished one-shot's source, but nothing tells
    Python -- without this, every one-shot ever played (e.g. every phaser
    "Start" sound) would leave a permanent record in the table.
    """
    snd = audio.GetSound("Torp")
    snd.AttachToNode(_FakeNode(_Loc(1.0, 1.0, 1.0)))
    handle = snd.Play()
    assert handle is not None

    # Positive precondition: prove the sound really was being pumped before
    # it finishes.
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    moves = [c for c in _dauntless_host.audio.debug_command_log()
             if c["op"] == "set_position"]
    assert moves, "sound must be attached and pumping before it finishes"

    _dauntless_host.audio.debug_mark_finished(handle._pid)

    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert not [c for c in _dauntless_host.audio.debug_command_log()
                if c["op"] == "set_position"], \
        "a finished one-shot must be reaped from the pump"
    assert _dauntless_host.audio_attached() == [], \
        "the finished handle's record must be dropped, not just skipped"


def test_node_world_position_stub_still_rejected(audio):
    """Reaffirms the isinstance guard: a chainable-stub-shaped node still
    yields None even after relaxing `type(c) in (...)` back to isinstance."""
    assert attached_sources.node_world_position(_ChainableStub()) is None


def test_stub_node_falls_back_to_non_positional_play(audio):
    """A node that fails to resolve must not silently pin to world-origin.

    Play() must force a genuinely non-positional source (not merely omit the
    position argument, which would still play POSITIONAL at (0,0,0) for any
    sound loaded LS_3D).
    """
    snd = audio.GetSound("Torp")
    snd.AttachToNode(_ChainableStub())

    _dauntless_host.audio.clear_command_log()
    handle = snd.Play()
    assert handle is not None

    plays = [c for c in _dauntless_host.audio.debug_command_log()
             if c["op"] == "play"]
    assert plays, "Play() must have issued a play command"
    assert plays[-1]["b"][1] is False, \
        "a stub node must degrade to a non-positional source, not (0,0,0)"


def test_pump_feeds_source_velocity_from_position_delta(audio):
    """Guide §6: a moving emitter needs AL_VELOCITY or doppler is dead."""
    snd = audio.GetSound("Torp")
    loc = _Loc(0.0, 0.0, 0.0)
    snd.AttachToNode(_FakeNode(loc))
    snd.Play()

    attached_sources.pump(dt=0.5)   # first pump seeds prev_pos
    _dauntless_host.audio.clear_command_log()
    loc.x = 10.0
    attached_sources.pump(dt=0.5)   # 10 GU in 0.5 s -> 20 GU/s

    vels = [c for c in _dauntless_host.audio.debug_command_log()
            if c["op"] == "set_velocity"]
    assert vels, "attached sources must report velocity for doppler"
    assert vels[-1]["f"][0] == pytest.approx(20.0)


def test_first_pump_reports_zero_velocity(audio):
    """No prev_pos yet — must not invent a velocity from a null origin."""
    snd = audio.GetSound("Torp")
    snd.AttachToNode(_FakeNode(_Loc(500.0, 0.0, 0.0)))
    snd.Play()

    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.5)

    vels = [c for c in _dauntless_host.audio.debug_command_log()
            if c["op"] == "set_velocity"]
    assert vels, "first pump should still report a (zero) velocity"
    assert vels[-1]["f"][0] == pytest.approx(0.0)


def test_zero_dt_does_not_divide_by_zero(audio):
    snd = audio.GetSound("Torp")
    loc = _Loc(0.0, 0.0, 0.0)
    snd.AttachToNode(_FakeNode(loc))
    snd.Play()
    attached_sources.pump(dt=0.016)
    loc.x = 1.0
    attached_sources.pump(dt=0.0)   # paused frame — must not raise


def test_speed_of_sound_gu_is_derived_from_the_native_binding():
    """Review #2: SPEED_OF_SOUND_GU must not be a second, independently
    editable literal -- it must come from the one C++ source of truth.

    The float32→float64 promotion artifact (343.3f becomes
    343.29998779296875) is the fingerprint proving derivation from C++. An
    exact == fails on hardcoded 343.3, which approx silently accepts. Future
    readers: do not "helpfully" relax this back to approx.
    """
    native_value = _dauntless_host.audio.speed_of_sound()
    assert attached_sources.SPEED_OF_SOUND_GU == native_value, \
        "SPEED_OF_SOUND_GU must be exactly equal to the C++ value, not hardcoded"
    # Prove it's not a second independent literal: the float32 promotion
    # artifact differs from Python's 343.3 literal.
    assert attached_sources.SPEED_OF_SOUND_GU != 343.3, \
        "SPEED_OF_SOUND_GU must not be Python's 343.3 literal; " \
        "the float32→float64 artifact proves derivation from C++"


def test_pump_zeroes_velocity_on_discontinuity(audio):
    """Review #1: a teleport (e.g. a warp set-swap) must not be
    differentiated as motion. A jump whose implied speed is >= c is
    definitionally a cut, not real motion -- report zero, not a spike."""
    snd = audio.GetSound("Torp")
    loc = _Loc(0.0, 0.0, 0.0)
    snd.AttachToNode(_FakeNode(loc))
    snd.Play()

    attached_sources.pump(dt=0.5)   # first pump seeds prev_pos
    _dauntless_host.audio.clear_command_log()
    loc.x = 1000.0                  # 1000 GU in 0.5 s -> 2000 GU/s >= c
    attached_sources.pump(dt=0.5)

    vels = [c for c in _dauntless_host.audio.debug_command_log()
            if c["op"] == "set_velocity"]
    assert vels, "a teleport must still report a (zeroed) velocity"
    assert vels[-1]["f"][0] == pytest.approx(0.0)
    assert vels[-1]["f"][1] == pytest.approx(0.0)
    assert vels[-1]["f"][2] == pytest.approx(0.0)


# ── The native table (native App layer Stage 11+12 Task E1) ──────────────────
# native/src/host/audio_attach.h: the records live in C; a node whose owner
# has an Object row is a ROW record (the owner by row handle + generation,
# its position from the transform store), any other node is read through
# its GetWorldLocation by the C pump, counted (python_nodes).

import App  # noqa: E402
from engine.appc.sets import SetClass_Create  # noqa: E402


def _plain_set(name):
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def _ship(pSet, name, xyz):
    s = App.ShipClass_Create()
    s.SetName(name)
    pSet.AddObjectToSet(s, name)
    s.SetTranslateXYZ(*xyz)
    return s


@pytest.fixture
def scene():
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()
    yield
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()


def _set_positions():
    return [tuple(c["f"][:3]) for c in _dauntless_host.audio.debug_command_log()
            if c["op"] == "set_position"]


def test_a_ship_node_is_a_row_record_and_a_duck_is_counted(audio, scene):
    """A ship's node is pumped from its row (no Python read, nothing
    counted); a node with no Object row is read through its
    GetWorldLocation each pump, counted."""
    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    ship = _ship(s, "Row", (1.0, 2.0, 3.0))
    snd = audio.GetSound("Torp")
    h_ship = snd.Play(attach_node=ship.GetNode())
    h_duck = snd.Play(attach_node=_FakeNode(_Loc(4.0, 5.0, 6.0)))
    assert _dauntless_host.audio_attached() == [h_ship._pid, h_duck._pid]
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    attached_sources.pump(dt=0.016)
    assert _set_positions() == [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)] * 2
    assert _dauntless_host.audio_attach_counts()["python_nodes"] == 2


def test_audio_record_owner_row_recycled_drops(audio, scene):
    """Review Focus 4: a record whose owner's row is freed and reused by a
    NEW object reads as gone (dropped), never follows the new object (the
    handle's generation)."""
    import gc
    from engine.appc import native_combat as nc
    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    old = _ship(s, "Old", (1.0, 2.0, 3.0))
    old_slot = handle_of(old)
    handle = audio.GetSound("Torp").Play(attach_node=old.GetNode())
    assert _dauntless_host.audio_attached() == [handle._pid]
    s.DeleteObjectFromSet("Old")
    del old
    gc.collect()
    nc.drain()
    new = _ship(s, "New", (50.0, 60.0, 70.0))
    new_slot = handle_of(new)
    # The precondition: the new ship took the freed row's index.
    assert (new_slot & 0xFFFFFFFF) == (old_slot & 0xFFFFFFFF)
    assert new_slot != old_slot
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert _set_positions() == [], "the record followed the row's new object"
    assert _dauntless_host.audio_attached() == []
    assert attached_sources.owner_frame(handle) is None


def test_reattach_keeps_position(audio, scene):
    """A re-attach replaces the record IN PLACE: its place in the order is
    kept, its previous position forgotten (dict order, a new _Entry)."""
    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    a = _ship(s, "A1", (1.0, 0.0, 0.0))
    b = _ship(s, "B1", (2.0, 0.0, 0.0))
    c = _ship(s, "C1", (3.0, 0.0, 0.0))
    snd = audio.GetSound("Torp")
    h1 = snd.Play(attach_node=a.GetNode())
    h2 = snd.Play(attach_node=b.GetNode())
    attached_sources.pump(dt=0.016)
    assert _dauntless_host.audio_attached_prev(h1._pid) == (1.0, 0.0, 0.0)
    attached_sources.attach(h1, c.GetNode())
    assert _dauntless_host.audio_attached() == [h1._pid, h2._pid]
    assert _dauntless_host.audio_attached_prev(h1._pid) is None
    assert _dauntless_host.audio_attached_prev(h2._pid) == (2.0, 0.0, 0.0)
    assert attached_sources.attached_node(h1)._owner() is c
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert _set_positions() == [(3.0, 0.0, 0.0), (2.0, 0.0, 0.0)]


def test_cross_frame_node_dropped(audio, scene):
    """A ship whose set is a real, DIFFERENT frame from the viewed one is
    dropped by the pump (frames.offset_between None); its owner frame is
    then no longer asked."""
    a = _plain_set("A")
    b = _plain_set("B")
    App.g_kSetManager.MakeRenderedSet("A")
    ship = _ship(a, "Mover", (1.0, 1.0, 1.0))
    handle = audio.GetSound("Torp").Play(attach_node=ship.GetNode())
    a.RemoveObjectFromSet("Mover")
    b.AddObjectToSet(ship, "Mover")
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert _set_positions() == []
    assert _dauntless_host.audio_attached() == []
    assert handle.is_live(), "dropped from the pump, not stopped"


def test_attach_from_another_thread_lands_at_once(audio, scene):
    """Ruling AB-2 applied: TGSound.Play / Stop reach attach / detach from
    any thread a mod runs (a real off-main caller), and no released
    compute reads the table (the pump runs on the main thread with the GIL
    held), so a write from another thread lands at once, as the deleted
    dict's did. The pump itself is host-only: off the main thread it
    raises."""
    import threading
    snd = audio.GetSound("Torp")
    got = []

    def play():
        got.append(snd.Play(attach_node=_FakeNode(_Loc(1.0, 1.0, 1.0))))
        try:
            _dauntless_host.audio_pump(0.016, None)
        except RuntimeError as e:
            got.append(str(e))

    th = threading.Thread(target=play)
    th.start()
    th.join(10.0)
    assert not th.is_alive()
    assert got[0] is not None
    assert _dauntless_host.audio_attached() == [got[0]._pid]
    assert "off the main thread" in got[1]


def test_a_sound_follows_its_owner_through_reset_mission_state(audio, scene):
    """The table survives a mission swap's reset_mission_state, as the
    deleted Python dict did: an owner the swap keeps (the in-transit player
    carried in the "warp" set across a warp mission change) keeps its
    attached sound following it; a record whose owner the swap freed drops
    at the next pump by the owner-gone rule."""
    import gc
    from engine import host_loop
    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    kept = _ship(s, "Kept", (1.0, 2.0, 3.0))
    freed = _ship(s, "Freed", (4.0, 5.0, 6.0))
    snd = audio.GetSound("Torp")
    h_kept = snd.Play(attach_node=kept.GetNode())
    h_freed = snd.Play(attach_node=freed.GetNode())
    attached_sources.pump(dt=0.016)
    host_loop.reset_mission_state(None)
    assert _dauntless_host.audio_attached() == [h_kept._pid, h_freed._pid]
    s.DeleteObjectFromSet("Freed")
    del freed
    gc.collect()
    kept.SetTranslateXYZ(7.0, 8.0, 9.0)
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert _set_positions() == [(7.0, 8.0, 9.0)]
    assert _dauntless_host.audio_attached() == [h_kept._pid]
    assert attached_sources.attached_node(h_kept)._owner() is kept


# ── The counted fallbacks of a ROW record (Task P, P-24) ─────────────────────
# audio_attach.h: a ROW record's owner's location is the transform store's
# (since C runtime phase 2 Task 8 no override is called; since checkpoint A
# sweep A6-4d the owner is routed by type and no attribute path is counted);
# the pump is a host-only door that refuses inside a released compute.

def test_an_owners_own_location_override_is_never_called(audio, scene):
    """C runtime phase 2 Task 8: the pump reads every ObjectClass owner's
    location from the transform store (frames_rows.cc calls the C function,
    programme spec §3.2), so an instance-level GetWorldLocation -- a real
    point, or the chainable stub that once dropped the record -- changes
    Python callers only: the source follows the stored position and stays
    attached."""
    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    own = _ship(s, "Own", (1.0, 2.0, 3.0))
    own.GetWorldLocation = lambda: _Loc(9.0, 8.0, 7.0)    # instance-level
    stub = _ship(s, "Stub", (4.0, 5.0, 6.0))
    stub.GetWorldLocation = lambda: _ChainableStub()
    handles = [audio.GetSound("Torp").Play(attach_node=o.GetNode())
               for o in (own, stub)]
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert sorted(_set_positions()) == [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)]
    assert "python_locations" not in _dauntless_host.audio_attach_counts()
    assert sorted(_dauntless_host.audio_attached()) == sorted(
        h._pid for h in handles)


def test_a_class_level_location_patch_is_never_called(audio, scene,
                                                      monkeypatch):
    """ShipClass.GetWorldLocation patched on the class itself (checkpoint A
    sweep A6-4d): the pump routes a row owner by TYPE to the transform
    store, so the patch is neither called nor believed."""
    asked = []

    def elsewhere(self):
        asked.append(self)
        return _Loc(9.0, 8.0, 7.0)

    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    own = _ship(s, "Own", (1.0, 2.0, 3.0))
    handle = audio.GetSound("Torp").Play(attach_node=own.GetNode())
    monkeypatch.setattr(type(own), "GetWorldLocation", elsewhere)
    _dauntless_host.audio.clear_command_log()
    attached_sources.pump(dt=0.016)
    assert _set_positions() == [(1.0, 2.0, 3.0)]
    assert asked == []
    assert _dauntless_host.audio_attached() == [handle._pid]


class _NotAnObject(App.TGEventHandlerObject):
    """A native-base class that is no ObjectClass (the layout a ship's
    `__class__` can be set to)."""


def test_a_row_owner_that_is_no_object_class_is_refused(audio, scene):
    """What A6-4d changed for the pump: a row owner is routed by TYPE, not
    by "has a record". One that is no ObjectClass has no Python path, so
    the pump refuses by name (RuntimeError, the entry leading the message),
    even though this one still HAS its record (before, a record sent it to
    the store read). Nothing in the engine attaches one: here an attached
    ship's class is swapped under the record."""
    s = _plain_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    own = _ship(s, "Own", (1.0, 2.0, 3.0))
    handle = audio.GetSound("Torp").Play(attach_node=own.GetNode())
    _dauntless_host.audio.clear_command_log()
    real = type(own)
    own.__class__ = _NotAnObject
    try:
        with pytest.raises(RuntimeError) as e:
            _dauntless_host.audio_pump(0.016, s)
    finally:
        own.__class__ = real
    assert str(e.value).startswith("audio_pump:"), e.value
    assert _set_positions() == []
    # The control: an ObjectClass again, the same record is pumped.
    attached_sources.pump(dt=0.016)
    assert _set_positions() == [(1.0, 2.0, 3.0)]
    assert _dauntless_host.audio_attached() == [handle._pid]


def test_the_pump_refuses_inside_a_released_compute(audio, scene):
    """cb::refuse_during_compute("audio_pump"): called on the (patched) main
    thread while a released compute holds row references, it raises."""
    import threading
    from engine.appc import native_combat as nc
    from tests.helpers.sdk_ai_world import world
    from tests.unit import test_stage1112_offmain_writers as ow
    ships, _target = world(n_ships=2)
    def during():
        main_thread.set_ident(threading.get_ident())
        try:
            _dauntless_host.audio_pump(0.016, None)
        except BaseException as e:      # noqa: BLE001 - asserted below
            return e
        finally:
            main_thread.set_ident(None)
        return None

    got = ow._held(lambda: _dauntless_host.combat_motion_step_rows(
        [handle_of(s) for s in ships], -1, 1.0 / 60.0, 0, False),
        during, ow.MOTION_TIMER)
    assert got is not None and "audio_pump" in str(got), got
    assert "released compute" in str(got), got


def test_a_record_a_callout_detaches_or_replaces_is_skipped_this_pump(audio):
    """P-27 (the O(1) liveness flag keeps the scan's answer): the pump walks
    a snapshot; a record a callout detaches, or replaces by re-attaching its
    id, is skipped (a replacement waits for the next pump)."""
    snd = audio.GetSound("Torp")
    log = []

    class _Hook:
        def __init__(self, tag, act=None):
            self.tag, self.act = tag, act

        def GetWorldLocation(self):
            log.append(self.tag)
            if self.act:
                self.act()
            return _Loc(1.0, 2.0, 3.0)

    first = _Hook("first")           # (Play reads each node once: no action yet)
    h1 = snd.Play(attach_node=first)
    h2 = snd.Play(attach_node=_Hook("second"))
    h3 = snd.Play(attach_node=_Hook("third"))
    first.act = lambda: attached_sources.detach(h2)
    del log[:]
    attached_sources.pump(dt=0.016)
    assert log == ["first", "third"]
    assert _dauntless_host.audio_attached() == [h1._pid, h3._pid]

    del log[:]
    replacement = _Hook("replacement")
    first.act = lambda: attached_sources.attach(h3, replacement)
    attached_sources.pump(dt=0.016)
    assert log == ["first"], "the replaced record ran, or its new one did"
    first.act = None
    attached_sources.pump(dt=0.016)
    assert log[1:] == ["first", "replacement"]
