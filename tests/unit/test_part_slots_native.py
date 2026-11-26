"""THE PART STATE is C (native/src/host/part_slots.h; T20 slice 20-I3a):
the generation (one source, counted before configure: Ruling T20-13 I3-4),
the epoch, the slot names, the resolved stamps and THE PENDING SET, and
their transitions. The posed-part behaviour is pinned by
test_native_part_slots.py, test_stage4d_part_sweep_fight.py and the
vectors; this file holds what is the C state's own: the aliases (CC-1),
the counted-before-configure rule, the weak leafed table, the reads'
copy-first rule (CPA-66) and the thread check's place."""
import gc
import sys
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc
from tests.helpers import art_members


def _leafed(name="Leafed"):
    """A ship whose leaf is written: its row pending and leafed."""
    ship = App.ShipClass_Create(name)
    art_members.set_leaf(ship, "birdofprey")
    return ship


def test_the_names_are_the_c_entries_and_the_python_state_is_gone():
    """CC-1: part_gen and bump_part_gen stay bound to the C entries; the
    module state and the transitions it held are gone."""
    assert nc.part_gen is _h.part_gen
    assert nc.bump_part_gen is _h.part_bump_gen
    for gone in ("_part_gen", "_slot_names", "_resolved_gen", "_part_pending",
                 "_part_leafed", "_part_swept", "_part_epoch",
                 "_forget_part_caches", "_part_mark", "_part_registered",
                 "_part_prune", "_art_leaf_written"):
        assert not hasattr(nc, gone), gone


def test_the_generation_is_counted_before_configure_and_pushed_by_it():
    """I3-4: before configure() a bump moves THE GENERATION (one source)
    but not the mirror's copy; configure() pushes it."""
    nc._unconfigure()
    try:
        assert _h.combat_part_gen() == 1        # the cleared mirror's
        gen = nc.part_gen()
        assert gen > 1
        nc.bump_part_gen()
        assert nc.part_gen() == gen + 1
        assert _h.test_part_state()["gen"] == gen + 1
        assert _h.combat_part_gen() == 1        # not pushed
    finally:
        nc.configure({})
    assert _h.combat_part_gen() == nc.part_gen()
    nc.bump_part_gen()                          # live: pushed at once
    assert _h.combat_part_gen() == nc.part_gen()


def test_a_bump_moves_the_generation_and_the_epoch():
    st = _h.test_part_state()
    nc.bump_part_gen()
    after = _h.test_part_state()
    assert (after["gen"], after["epoch"]) == (st["gen"] + 1, st["epoch"] + 1)


def test_a_leaf_written_makes_the_row_pending_and_leafed():
    ship = _leafed()
    h = handle_of(ship)
    st = _h.test_part_state()
    assert h in st["pending"] and st["leafed"][h] is ship


def test_forget_one_drops_that_handle_everywhere_and_moves_the_epoch():
    ship = _leafed()
    h = handle_of(ship)
    _h.test_part_state(set_slot_names={h: ("a",)})
    st = _h.test_part_state()
    assert h in st["slot_names"] and h in st["pending"] and h in st["leafed"]
    _h.part_forget(h)
    after = _h.test_part_state()
    for k in ("slot_names", "resolved", "pending", "leafed"):
        assert h not in after[k], k
    assert after["epoch"] == st["epoch"] + 1
    assert after["swept"] == st["swept"]


def test_forget_all_keeps_the_pending_set_and_unsweeps():
    """_forget_part_caches(): names and stamps go, the last prune's
    generation goes back to 0; the pending set and the leafed table stay
    (only forget_rows empties them)."""
    ship = _leafed()
    h = handle_of(ship)
    _h.test_part_state(set_slot_names={h: ("a",)})
    st = _h.test_part_state()
    _h.part_forget()
    after = _h.test_part_state()
    assert after["slot_names"] == {} and after["resolved"] == {}
    assert after["swept"] == 0 and after["epoch"] == st["epoch"] + 1
    assert h in after["pending"] and after["leafed"][h] is ship


def test_forget_rows_empties_the_state_then_bumps():
    ship = _leafed()
    h = handle_of(ship)
    st = _h.test_part_state()
    _h.part_forget_rows()
    after = _h.test_part_state()
    assert after["pending"] == set() and after["leafed"] == {}
    assert after["slot_names"] == {} and after["resolved"] == {}
    assert after["swept"] == 0
    assert after["gen"] == st["gen"] + 1
    assert after["epoch"] == st["epoch"] + 2      # the forget, the bump
    del ship
    assert h is not None


def test_a_collected_ship_drops_out_of_the_leafed_table():
    """The leafed table holds its ships WEAKLY (a WeakValueDictionary's
    rule): a collected ship is no entry, before any drain forgets its
    row."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()              # no factory holds it
    art_members.set_leaf(ship, "birdofprey")
    h = handle_of(ship)
    assert _h.test_part_state()["leafed"][h] is ship
    from engine.core import ids
    ids.unregister(ship.GetObjID())
    del ship
    gc.collect()
    assert h not in _h.test_part_state()["leafed"]
    nc.drain()
    assert h not in _h.test_part_state()["pending"]


def test_a_row_registered_with_a_known_leaf_is_pending():
    """register (row_register.cc, the deleted _part_registered): a row made
    for a ship whose leaf is already known joins THE PENDING SET and the
    leafed table at once (here: a ship made and given its leaf before
    configure(), registered by it)."""
    from engine.appc.ships import ShipClass
    nc._unconfigure()
    try:
        ship = ShipClass()                  # pending: no row yet
        art_members.set_leaf(ship, "birdofprey")
        assert handle_of(ship) is None
        st = _h.test_part_state()
        assert st["pending"] == set() and st["leafed"] == {}
    finally:
        nc.configure({})
    h = handle_of(ship)
    assert h is not None
    st = _h.test_part_state()
    assert h in st["pending"] and st["leafed"][h] is ship


def test_clear_resolved_makes_a_resolved_ship_stale_again():
    """test_part_state(clear_resolved=True): every stamp forgotten, nothing
    else touched (test_native_k1_no_fire's "resolved at load: resolve
    again")."""
    ship = _leafed("Stamped")
    h = handle_of(ship)
    nc.resolve_stale_part_slots([ship])
    assert _h.test_part_state()["resolved"].get(h) == nc.part_gen()
    st = _h.test_part_state()
    _h.test_part_state(clear_resolved=True)
    after = _h.test_part_state()
    assert after["resolved"] == {}
    assert {k: v for k, v in after.items() if k != "resolved"} == \
        {k: v for k, v in st.items() if k != "resolved"}


def test_the_test_writes_are_forgotten_by_the_seam_clear():
    """tests/helpers/in_flight.py TEST_SEAMS clears what the setters
    wrote: the named handles' names and pending entries."""
    _h.test_part_state(set_slot_names={987654320: ("x",)},
                       add_pending=987654321)
    st = _h.test_part_state()
    assert 987654320 in st["slot_names"] and 987654321 in st["pending"]
    from tests.helpers import in_flight
    in_flight.clear_test_seams()
    st = _h.test_part_state()
    assert 987654320 not in st["slot_names"]
    assert 987654321 not in st["pending"]


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_part_state_read_is_the_record_before_any_python_runs():
    """CPA-66: test_part_state copies THE PART STATE before it allocates;
    a collection's callback that writes the state meanwhile does not reach
    the answer, which is the state as the read began. Called bare."""
    ship = _leafed("Read")
    h = handle_of(ship)
    _h.test_part_state(set_slot_names={h: ("was",)})
    was = _h.test_part_state()
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.part_forget(h)
            _h.part_bump_gen()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_part_state()
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert got == was
    now = _h.test_part_state()
    assert now["gen"] == was["gen"] + 1 and h not in now["slot_names"]


# The part state's writers: (door, call). Each refuses off the main thread
# FIRST, before the configure state is looked at (bump reads
# native_combat._enabled only past its check).
PART_DOORS = [
    ("bump_part_gen", lambda: _h.part_bump_gen()),
    ("part_forget", lambda: _h.part_forget()),
    ("part_forget_rows", lambda: _h.part_forget_rows()),
    ("part_leaf_written", lambda: _h.part_leaf_written(object())),
    ("test_part_state", lambda: _h.test_part_state(clear_resolved=True)),
]


@pytest.mark.parametrize("door, call", PART_DOORS,
                         ids=[d for d, _c in PART_DOORS])
def test_a_part_door_checks_the_thread_before_configure(door, call):
    nc._unconfigure()
    st = _h.test_part_state()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^%s: off the main thread" % door):
            call()
    finally:
        _h.test_set_main_ident(None)
    assert _h.test_part_state() == st


def test_the_emitter_feed_reads_the_slot_names_at_each_row(monkeypatch):
    """render_feed_emitter_lights reads THE SLOT NAMES per row (its
    `slot_names` argument went with T20 slice 20-I3a): a rigged ship whose
    recorded names are not its registration's order runs the Python path
    for that frame (quietly), and natively again once they agree."""
    from tests.helpers import render_half_scenes as scenes
    seen = {}

    def build(w):
        beat = scenes._lights(w)

        def wrapped(w, f):
            beat(w, f)
            bop = App.g_kSetManager.GetSet("Lights").GetObject("BoP")
            h = handle_of(bop)
            names = _h.test_part_state()["slot_names"].get(h)
            if f == 8:
                seen["names"] = names
                _h.test_part_state(set_slot_names={h: ("not", "its", "order")})
            elif f == 9 and names == ("not", "its", "order"):
                _h.test_part_state(set_slot_names={h: seen["names"]})
        return wrapped

    rows = scenes.run(monkeypatch, (build, 11))[1:]
    paths = [r["counts"]["emitters"] for r in rows]
    assert seen["names"], seen
    assert paths[7]["python_ships"] == 0, paths[7]
    assert paths[8]["python_ships"] == 1, paths[8]
    assert paths[9]["python_ships"] == 0, paths[9]
    _h.test_part_state(forget_test_writes=True)


def test_the_emitter_feed_reads_the_generation_once_per_call(monkeypatch):
    """render_feed_emitter_lights reads THE GENERATION as the call begins
    (its `part_gen` argument went with T20 slice 20-I3a): a registration
    is redone only when the generation moved past the one it was made at,
    so frames with no bump redo none."""
    from engine.appc import native_render_feed as nrf
    from tests.helpers import render_half_scenes as scenes
    refreshes = {}
    frame = [None]
    real = nrf._emit_refresh

    def spy(ship, iid, h, entries):
        refreshes[frame[0]] = refreshes.get(frame[0], 0) + 1
        return real(ship, iid, h, entries)
    monkeypatch.setattr(nrf, "_emit_refresh", spy)

    def build(w):
        beat = scenes._lights(w)

        def wrapped(w, f):
            frame[0] = f
            beat(w, f)
        return wrapped

    scenes.run(monkeypatch, (build, 10))
    assert refreshes.get(1), refreshes        # the emitters registered
    assert all(refreshes.get(f, 0) == 0 for f in (7, 8, 9)), refreshes
