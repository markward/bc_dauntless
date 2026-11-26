"""THE OFF-MAIN QUEUE (native/src/host/offmain_queue.h; T20 slice 20-F1,
commit 2; Rulings T20-3 F-5, CPA-82): the six writes a thread other than
the main thread may really make (the Set row's contact ids, the id
registry's findable write, SetCollisionsOn, EnableCollisionsWith, the set's
frame, the damage entries) are recorded natively and applied by the main
thread's drain in recorded order; every other mirror push refuses off the
main thread and writes nothing."""
import gc
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of
from engine.appc import native_combat as nc
from tests.helpers import main_thread


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    _h.offmain_queue_clear()
    nc.drain()
    nc.reset()


class _Owner:
    pass


def _on_thread(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:  # noqa: BLE001 -- handed to the caller
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join(10.0)
    assert not t.is_alive()
    return out


def test_the_python_queue_is_gone():
    # (T20 slice 20-F2: the drain is C, combat_drain.h, and with it went
    # the Python session check, the frees' appliers and their bound.)
    for name in ("_pending_pushes", "_queue_push", "_NO_OBJECT", "_NoObject",
                 "_obj_id_findable", "_push_obj_id_findable",
                 "_session_open", "_apply_free", "_apply_batch",
                 "_free_entry", "_discard_pending_rows",
                 "_warn_pending_frees", "PENDING_FREES_WARN"):
        assert not hasattr(nc, name), name
    assert not hasattr(_h, "ids_set_findable_hook")


def test_records_apply_in_recorded_order_across_kinds_and_leave_after():
    owner, seen = _Owner(), []
    pSet = App.SetClass_Create()
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append((o, a)), 1, "first")
    _h.set_index_defer_contacts(pSet)
    _h.test_offmain_enqueue(
        owner,
        lambda o, a: seen.append((a, [n for _o, n in _h.offmain_pending()])),
        2, "last")
    assert _h.offmain_pending() == [
        (owner, "first"), (pSet, "push_set_members"), (owner, "last")]
    assert _h.offmain_queue_size() == 3
    assert nc.pending_pushes() == _h.offmain_pending()
    nc.drain()
    # The last one saw itself still queued (a record leaves AFTER it ran)
    # and the two before it gone.
    assert seen == [(owner, 1), (2, ["last"])]
    assert _h.offmain_pending() == [] and _h.offmain_queue_size() == 0


def test_a_collected_owners_record_is_skipped():
    seen = []
    owner = _Owner()
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 1, "gone")
    del owner
    gc.collect()
    assert _h.offmain_pending() == [(None, "gone")]
    nc.drain()
    assert seen == [] and _h.offmain_pending() == []


def test_an_owner_no_weak_reference_can_hold_is_a_type_error():
    with pytest.raises(TypeError):
        _h.test_offmain_enqueue(object(), lambda o, a: None, None, "x")
    with pytest.raises(TypeError):
        _h.offmain_defer_call(_Owner(), lambda o, a: None, None, 7)
    assert _h.offmain_pending() == []


def test_a_record_that_raises_is_reported_and_the_drain_carries_on(capsys):
    owner, seen = _Owner(), []

    def boom(o, a):
        raise ValueError("boom %d" % a)
    _h.test_offmain_enqueue(owner, boom, 1, "boom")
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 2, "ok")
    reports = []
    assert _h.offmain_queue_drain(
        lambda site, label, e: reports.append((site, label, e))) == 1
    assert seen == [2] and _h.offmain_pending() == []
    (site, label, e), = reports
    assert site.endswith("boom") and label == "boom"
    assert type(e) is ValueError and e.__traceback__ is not None


def test_a_base_exception_propagates_and_the_queue_stays_consistent():
    owner, seen = _Owner(), []

    def stop(o, a):
        raise KeyboardInterrupt()
    _h.test_offmain_enqueue(owner, stop, None, "stop")
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 2, "later")
    with pytest.raises(KeyboardInterrupt):
        _h.offmain_queue_drain(lambda *a: seen.append("reported"))
    # The raising record was consumed; the later one waits.
    assert seen == [] and _h.offmain_pending() == [(owner, "later")]
    nc.drain()
    assert seen == [2]


def test_a_nested_drain_takes_the_running_record_once():
    owner, seen = _Owner(), []

    def nested(o, a):
        seen.append("outer")
        nc.drain()                  # re-enters: runs every record again...
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append("first"), None, "a")
    _h.test_offmain_enqueue(owner, nested, None, "b")
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append("last"), None, "c")
    nc.drain()
    # ...from the front, which is the nested record itself (it has not
    # left): Python's deque drain did the same, bounded by the entry count.
    assert seen[0] == "first" and seen.count("last") == 1
    assert _h.offmain_pending() == []


def test_the_drain_is_the_main_threads():
    owner, seen = _Owner(), []
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 1, "x")
    out = _on_thread(lambda: _h.offmain_queue_drain(lambda *a: None))
    assert type(out.get("error")) is RuntimeError, out
    assert "main thread" in str(out["error"])
    out = _on_thread(nc.drain)                  # native_combat's: a no-op
    assert "error" not in out and seen == []
    assert _h.offmain_pending() == [(owner, "x")]
    nc.drain()
    assert seen == [1]


def test_forget_rows_drops_the_queue_unapplied():
    owner, seen = _Owner(), []
    _h.test_offmain_enqueue(owner, lambda o, a: seen.append(a), 1, "x")
    nc.forget_rows()
    assert _h.offmain_pending() == []
    nc.configure({})
    nc.drain()
    assert seen == []


# ── Findable: an id leaving the registry on another thread ──────────────────

def _findable(ship):
    return _h.combat_find_by_obj_id(ship.GetObjID()) == handle_of(ship)


def test_an_id_leaving_the_registry_writes_the_row_on_the_main_thread():
    from engine.core import ids
    ship = App.ShipClass_Create("Findable")
    assert _findable(ship)
    ids.unregister(ship.GetObjID())
    assert not _findable(ship)
    ids.register(ship)
    assert _findable(ship)
    assert _h.offmain_pending() == []


def test_an_id_leaving_the_registry_off_main_is_recorded_for_the_drain():
    from engine.core import ids
    ship = App.ShipClass_Create("Findable off main")
    out = _on_thread(lambda: ids.unregister(ship.GetObjID()))
    assert "error" not in out, out
    assert _findable(ship)                      # nothing written there
    assert _h.offmain_pending() == [(ship, "obj_id_findable")]
    nc.drain()
    assert not _findable(ship)
    # The drain writes what the registry holds THEN: left and rejoined
    # before it, the row reads findable.
    ids.register(ship)
    assert _findable(ship)
    out = _on_thread(lambda: ids.unregister(ship.GetObjID()))
    assert "error" not in out, out
    ids.register(ship)
    assert _h.offmain_pending() == [(ship, "obj_id_findable")]
    assert _findable(ship)
    nc.drain()
    assert _findable(ship)


def test_a_rowless_objects_id_records_nothing():
    from engine.core import ids
    from engine.core.ids import TGObject
    o = TGObject()
    out = _on_thread(lambda: ids.unregister(o.GetObjID()))
    assert "error" not in out, out
    assert _h.offmain_pending() == []


# ── The explicit pushes refuse off the main thread, the check first ─────────

def _refused(fn):
    out = _on_thread(fn)
    assert type(out.get("error")) is RuntimeError, out
    assert "off the main thread" in str(out["error"]), out
    assert "nothing was written" in str(out["error"]), out
    assert _h.offmain_pending() == []


def _gen_epoch():
    st = _h.test_part_state()       # THE PART STATE (part_slots.h)
    return st["gen"], st["epoch"]


def test_bump_part_gen_is_refused_off_main_and_counts_nothing():
    gen, epoch = _gen_epoch()
    _refused(nc.bump_part_gen)
    assert _gen_epoch() == (gen, epoch)
    nc.bump_part_gen()
    assert nc.part_gen() == gen + 1


class _Recorder:
    """Stands in for nc._h: records every binding call's name and forwards
    it. (The main-thread test is bound once, native_combat._is_main_thread,
    so it is not one of them.)"""

    def __init__(self, real):
        self._real = real
        self.calls = []

    def __getattr__(self, name):
        fn = getattr(self._real, name)
        if not callable(fn):
            return fn

        def call(*a, **kw):
            self.calls.append(name)
            return fn(*a, **kw)
        return call


def _refused_before_any_binding(monkeypatch, fn):
    """`fn` off the main thread: refused, with not one binding called (the
    check is the first statement, before a handle or a leaf is read)."""
    with monkeypatch.context() as mp:
        rec = _Recorder(_h)
        mp.setattr(nc, "_h", rec)
        out = _on_thread(fn)
        calls = list(rec.calls)
    assert type(out.get("error")) is RuntimeError, out
    assert "off the main thread" in str(out["error"]), out
    assert calls == [], calls
    assert _h.offmain_pending() == []


class _CountedGame:
    """A current game whose `_player` field read is counted (the push's
    first read after its checks: engine.core.game._current_game, by name)."""

    def __init__(self, player):
        self._p, self.reads = player, 0

    @property
    def _player(self):
        self.reads += 1
        return self._p


def test_push_player_is_refused_off_main_before_any_read(monkeypatch):
    """push_player is C (mirror_globals.h; T20 slice 20-I3b): off the main
    thread it refuses FIRST -- the game's player field is never read, the
    mirror's player global unchanged; on it, the field is read once and
    the handle written."""
    from engine.core import game
    ship = App.ShipClass_Create("Pushed player")
    g = _CountedGame(ship)
    # The player global -1 first (the push with no current game; T20 slice
    # 20-G5b: the generic combat_set_player is gone).
    monkeypatch.setattr(game, "_current_game", None)
    nc.push_player()
    assert _h.combat_dump_globals()["player_handle"] == -1
    monkeypatch.setattr(game, "_current_game", g)
    out = _on_thread(nc.push_player)
    assert type(out.get("error")) is RuntimeError, out
    assert str(out["error"]).startswith("push_player: off the main thread")
    assert g.reads == 0
    assert _h.combat_dump_globals()["player_handle"] == -1
    assert _h.offmain_pending() == []
    nc.push_player()                            # the main thread: it writes
    assert g.reads == 1
    assert _h.combat_dump_globals()["player_handle"] == handle_of(ship)


def _game_with_player(name):
    from engine.core import game
    g = game.Game()
    ship = App.ShipClass_Create(name)
    g.SetPlayer(ship)
    return g, ship


def test_set_player_off_main_is_refused_before_anything_changes(monkeypatch):
    """Ruling CPA-84: Game.SetPlayer has no real off-main caller, so it
    refuses there FIRST -- the player field, the contact mark and the
    cameras are untouched."""
    from engine.appc import contact_refresh
    from engine.core import game
    g, ship = _game_with_player("Player A")
    other = App.ShipClass_Create("Player B")
    monkeypatch.setattr(game, "_current_game", g)
    marks = []
    monkeypatch.setattr(contact_refresh, "mark_dirty", marks.append)
    for value in (other, None):
        out = _on_thread(lambda: g.SetPlayer(value))
        assert type(out.get("error")) is RuntimeError, out
        assert "SetPlayer" in str(out["error"]), out
        assert "off the main thread" in str(out["error"]), out
        assert g.GetPlayer() is ship
    assert marks == []
    assert _h.offmain_pending() == []
    g.SetPlayer(other)                          # the main thread still can
    assert g.GetPlayer() is other and marks == ["set_player"]


def test_the_current_game_switch_off_main_is_refused_first(monkeypatch):
    from engine.core import game
    g, _ship = _game_with_player("Current A")
    h, _other = _game_with_player("Current B")
    monkeypatch.setattr(game, "_current_game", g)
    for value in (h, None):
        out = _on_thread(lambda: game._set_current_game(value))
        assert type(out.get("error")) is RuntimeError, out
        assert "off the main thread" in str(out["error"]), out
        assert game.Game_GetCurrentGame() is g
    game._set_current_game(h)
    assert game.Game_GetCurrentGame() is h
    game._set_current_game(g)


def test_setting_the_first_player_off_main_builds_no_game(monkeypatch):
    """Game_SetCurrentPlayer with no current game makes one: off the main
    thread it refuses BEFORE the Game is built (T20 slice 20-Xa; 20-F1
    re-review O-3: it built one, an id-registry entry, then the switch
    refused)."""
    from engine.core import game
    monkeypatch.setattr(game, "_current_game", None)
    built = []
    real = game.Game
    monkeypatch.setattr(game, "Game", lambda: built.append(1) or real())
    ship = App.ShipClass_Create("First Player")
    out = _on_thread(lambda: game.Game_SetCurrentPlayer(ship))
    assert type(out.get("error")) is RuntimeError, out
    assert "off the main thread" in str(out["error"]), out
    assert built == [] and game.Game_GetCurrentGame() is None
    game.Game_SetCurrentPlayer(ship)            # the main thread still can
    assert built == [1] and game.Game_GetCurrentPlayer() is ship


# ── far_tier's field pushes (Ruling CPA-85): C refuses, the check first ─────

def _field_dump():
    d = _h.combat_field_dump()
    return {k: (id(v) if k in ("tiles", "belt") and v is not None else repr(v))
            for k, v in d.items()}


@pytest.mark.parametrize("which", ["tiles", "tiles_none", "belt", "clear"])
def test_a_field_push_off_main_is_refused_and_writes_nothing(which):
    tiles, belt = [], []
    _h.combat_field_clear()
    _h.combat_field_push_tiles(tiles)
    _h.combat_field_push_belt("OffMainSystem", belt)
    before = _field_dump()
    assert _h.combat_field_dump()["tiles"] is tiles
    assert _h.combat_field_dump()["belt"] is belt
    calls = {
        "tiles": lambda: _h.combat_field_push_tiles([]),
        "tiles_none": lambda: _h.combat_field_push_tiles(None),
        "belt": lambda: _h.combat_field_push_belt("Another", []),
        "clear": _h.combat_field_clear,
    }
    try:
        out = _on_thread(calls[which])
        assert type(out.get("error")) is RuntimeError, out
        assert "off the main thread" in str(out["error"]), out
        assert _field_dump() == before
        # far_tier's own writers call the bindings (T20 slice 20-I3b: the
        # native_combat forwarders went): off the main thread they swallow
        # the refusal and log it (native then finds its copy stale and asks
        # the Python), writing nothing.
        from engine.rocks import far_tier
        far_tier._belt_cache["Another"] = []
        py = {
            "tiles": lambda: far_tier._push_native_tiles([]),
            "tiles_none": lambda: far_tier._push_native_tiles(far_tier._UNSET),
            "belt": lambda: far_tier._push_belt("Another"),
            "clear": far_tier._clear_native_field,
        }
        swallowed = []
        real_swallow = far_tier._swallow
        far_tier._swallow = lambda what, e: swallowed.append(type(e))
        try:
            out = _on_thread(py[which])
        finally:
            far_tier._swallow = real_swallow
            far_tier._belt_cache.pop("Another", None)
        assert "error" not in out, out
        assert swallowed == [RuntimeError]
        assert _field_dump() == before
        calls[which]()                          # the main thread still can
        assert _field_dump() != before
    finally:
        _h.combat_field_clear()


def test_push_art_detached_is_refused_off_main():
    ship = App.ShipClass_Create("Detached")
    before = repr(_h.combat_dump(handle_of(ship)))
    ship.__dict__["_parts_detached"] = {"wing"}
    _refused(lambda: _h.part_push_art_detached(ship))
    assert repr(_h.combat_dump(handle_of(ship))) == before
    ship.__dict__["_parts_detached"] = None


def _part_bookkeeping():
    st = _h.test_part_state()       # THE PART STATE (part_slots.h)
    return st["pending"], st["leafed"], st["epoch"], st["slot_names"]


# The leaf's bookkeeping: the part state's C door (the deleted
# native_combat._art_leaf_written and _leaf_learned: part_slots.h, which
# articulation_native.cc write_leaf calls; its table re-push is C too).
_LEAF_DOORS = {"part_leaf_written": lambda: _h.part_leaf_written}


@pytest.mark.parametrize("name", sorted(_LEAF_DOORS))
def test_a_leaf_learned_off_main_is_refused_before_anything(monkeypatch, name):
    """A KNOWN leaf (a no-such-leaf would write nothing either way): off
    the main thread the part-slot bookkeeping (the pending set, the leafed
    table, the epoch, the slot names) and the row are untouched."""
    from tests.helpers import art_members
    ship = App.ShipClass_Create("Leaf")
    art_members.set_leaf(ship, "birdofprey")
    h = handle_of(ship)
    assert _h.test_part_leaf_known(ship) == "birdofprey"
    # As a ship whose slots were resolved since and whose names went: no
    # longer pending, leafed or recorded.
    _h.part_forget(h)
    state = _part_bookkeeping()
    assert h not in state[0] and h not in state[1] and h not in state[3]
    row = repr(_h.combat_dump(h))
    fn = _LEAF_DOORS[name]()
    _refused_before_any_binding(monkeypatch, lambda: fn(ship))
    assert _part_bookkeeping() == state
    assert repr(_h.combat_dump(h)) == row
    # The main thread: the table push runs (the names recorded), and the
    # door's bookkeeping too.
    fn(ship)
    after = _part_bookkeeping()
    assert h in after[3]
    if name == "part_leaf_written":
        assert h in after[0] and after[1][h] is ship
        assert after[2] == state[2] + 1
