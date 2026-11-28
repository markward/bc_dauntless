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
from tests.helpers.fight_vectors import canonical as fv_canonical


def _leafed(name="Leafed"):
    """A ship whose leaf is written: its row pending and leafed."""
    ship = App.ShipClass_Create(name)
    art_members.set_leaf(ship, "birdofprey")
    return ship


def test_configure_pushes_the_part_generation_under_its_new_name():
    """Decision G5-2 (T20 slice 20-G5a): the mirror's part generation is
    pushed at configure (`_push_mirror_state`) through combat_push_part_gen,
    the engine-called binding renamed off the generic combat_set_ prefix."""
    assert not hasattr(_h, "combat_set_part_gen")
    nc.bump_part_gen()
    nc.bump_part_gen()
    _h.combat_clear()                       # the mirror's own state emptied
    nc.configure({})
    assert _h.combat_part_gen() == nc.part_gen() > 1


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
    # (commit C2: the pose table, the resolution, the mount order.)
    ("push_posed_parts", lambda: _h.part_push_posed(object())),
    ("part_push_pose_table", lambda: _h.part_push_pose_table(object(), 1, 0)),
    ("test_push_pose_table", lambda: _h.test_push_pose_table(object(), 1, 0)),
    ("resolve_part_slots", lambda: _h.part_resolve(object())),
    ("push_mount_order", lambda: _h.part_push_mount_order(object())),
    ("part_after_step", lambda: _h.part_after_step(object(), 1, True)),
    # (commit C3: the sweep.)
    ("resolve_stale_part_slots", lambda: _h.part_resolve_stale([])),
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


def test_a_rigged_row_with_no_recorded_slot_names_is_transient(monkeypatch):
    """A rigged ship whose row has NO recorded slot names (THE SLOT NAMES
    hold None for it) is the Python path for that frame, quietly, as a
    disagreeing order is, and natively again once the names are back
    (T20 slice 20-Xa fix round 1; 20-Xa review X I-3: the null branch,
    `differ = !names`, was reached by no test, so its P5 mutant survived)."""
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
                _h.test_part_state(set_slot_names={h: None})
            elif f == 9 and names is None:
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


# ── THE POSE TABLE, THE RESOLUTION, THE MOUNT ORDER (commit C2) ─────────────
# CC-5: each order is pinned by a by-name spy on a real Python callout the C
# makes (hull_bounds.sync_native_pieces, physical_parents.property_of,
# engine.core.ids.implements), recording what it sees at that moment.

def _wing_pose(deg):
    from engine.appc import part_pose
    return part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), deg)


def _rigged(name="Rigged"):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    return ship, handle_of(ship)


def _spy(monkeypatch, module, name, see):
    if (module, name) == ("engine.appc.native_combat", "_log_once"):
        # THE ONCE TABLE is C (dev_log.h; T20 slice 20-Z): its TEST-ONLY
        # observer sees every call, then the body runs.
        from tests.helpers import once_log
        log = []
        once_log.observe(monkeypatch, lambda *args: log.append(see(*args)))
        return log
    import importlib
    mod = importlib.import_module(module)
    real = getattr(mod, name)
    log = []

    def spy(*args):
        log.append(see(*args))
        return real(*args)
    monkeypatch.setattr(mod, name, spy)
    return log


def test_the_c2_names_are_the_c_bodies():
    assert nc.push_posed_parts is _h.part_push_posed
    assert nc.resolve_part_slots is _h.part_resolve
    assert nc.push_mount_order is _h.part_push_mount_order
    for gone in ("_posed_flag", "_leaf_learned", "_repush_leaf_table",
                 "_leaf_known", "_pose_names", "_pose_table",
                 "_push_pose_table", "_slot_subsystems", "_part_slot",
                 "_mount_order", "art_after_step"):
        assert not hasattr(nc, gone), gone


def test_a_table_push_records_and_pushes_before_it_syncs_the_pieces(
        monkeypatch):
    """_push_pose_table: the names recorded (a new order bumping the
    generation first) and the table pushed into the row BEFORE the hull
    pieces are synced (by name), which see both."""
    ship, h = _rigged()
    art_members.put(ship, poses={"left wing": _wing_pose(10.0)})
    names = _h.part_pose_names(ship)
    assert _h.test_part_state()["slot_names"][h] == names
    gen = nc.part_gen()
    new = tuple(reversed(names)) + ("zz",)
    log = _spy(monkeypatch, "engine.appc.hull_bounds", "sync_native_pieces",
               lambda s, n: (_h.test_part_state()["slot_names"].get(h),
                             nc.part_gen(),
                             len(_h.combat_dump(h)["part_poses"]), n))
    assert _h.test_push_pose_table(ship, h, 1, new) is True
    assert log == [(new, gen + 1, len(new), new)]


def test_push_posed_writes_the_flag_before_the_table(monkeypatch):
    ship, h = _rigged()
    assert _h.combat_dump(h)["has_posed_parts"] == 0
    _h.art_state_put(ship, poses={"left wing": _wing_pose(10.0)})
    log = _spy(monkeypatch, "engine.appc.hull_bounds", "sync_native_pieces",
               lambda s, n: (_h.combat_dump(h)["has_posed_parts"],
                             len(_h.combat_dump(h)["part_poses"]), n))
    nc.push_posed_parts(ship)
    names = _h.part_pose_names(ship)
    assert log == [(1, len(names), names)]


def test_an_unencodable_table_logs_bumps_and_pushes_nothing(monkeypatch):
    from engine.appc import part_pose
    ship, h = _rigged()
    art_members.put(ship, poses={"left wing": _wing_pose(10.0)})
    before = _h.combat_dump(h)["part_poses"]
    logged = _spy(monkeypatch, "engine.appc.native_combat", "_log_once",
                  lambda key, msg: (key, nc.part_gen()))
    synced = _spy(monkeypatch, "engine.appc.hull_bounds",
                  "sync_native_pieces", lambda s, n: n)
    monkeypatch.setattr(part_pose, "IDENTITY", 7)       # `R, t = 7`
    gen = nc.part_gen()
    assert _h.test_push_pose_table(ship, h, 1, ("left wing", "no pose")) \
        is False
    # Logged BEFORE the bump; nothing pushed, nothing synced.
    assert logged == [(("pose_table", "ShipClass"), gen)]
    assert nc.part_gen() == gen + 1
    assert _h.combat_dump(h)["part_poses"] == before and synced == []


def _rigged_with_hull(name="Hulled"):
    from engine.appc.subsystems import HullSubsystem
    ship, h = _rigged(name)
    hull = HullSubsystem("Hull")
    ship.SetHull(hull)                     # the ship holds it
    return ship, h


def test_a_resolution_reads_the_generation_after_its_push():
    """resolve_part_slots: a push whose names differ from the recorded ones
    bumps the generation; the slots and the stamp are the NEW generation's
    (`gen` is read after the push)."""
    ship, h = _rigged_with_hull()
    nc.resolve_stale_part_slots([ship])
    _h.test_part_state(set_slot_names={h: ("another", "order")})
    gen = nc.part_gen()
    nc.resolve_part_slots(ship)
    assert nc.part_gen() == gen + 1
    st = _h.test_part_state()
    assert st["resolved"][h] == gen + 1 and h not in st["pending"]
    subs = [s for s in _h.test_slot_subsystems(ship) if handle_of(s)]
    assert subs and all(_h.combat_dump(handle_of(s))["part_gen"] == gen + 1
                        for s in subs)


def test_a_bump_during_the_resolution_leaves_the_ship_unstamped(
        monkeypatch):
    """The `_part_gen == gen` re-test: a bump while the slots resolve (here,
    from inside physical_parents.property_of, called by name) leaves the
    ship pending and unstamped."""
    ship, h = _rigged_with_hull()
    nc.bump_part_gen()
    _h.test_part_state(add_pending=h)
    bumped = []

    def see(sub):
        if not bumped:
            bumped.append(nc.part_gen())
            nc.bump_part_gen()
        return None
    _spy(monkeypatch, "engine.appc.physical_parents", "property_of", see)
    nc.resolve_part_slots(ship)
    st = _h.test_part_state()
    assert bumped and st["resolved"].get(h) != nc.part_gen()
    assert h in st["pending"]


def test_a_resolution_with_no_leaf_drops_the_pending_handle():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    h = handle_of(ship)
    _h.test_part_state(add_pending=h)
    nc.resolve_part_slots(ship)
    assert h not in _h.test_part_state()["pending"]


def test_the_mount_order_is_read_before_it_is_pushed_then_the_bump(
        monkeypatch):
    """push_mount_order: the order read (engine.core.ids.implements by name
    for each subsystem), pushed, the ship's stamp dropped, THEN the bump."""
    ship, h = _rigged()
    nc.resolve_stale_part_slots([ship])
    gen, pushes = nc.part_gen(), _h.test_part_state()["mount_pushes"]
    log = _spy(monkeypatch, "engine.core.ids", "implements",
               lambda obj, name: (nc.part_gen(),
                                  _h.test_part_state()["resolved"].get(h),
                                  _h.test_part_state()["mount_pushes"]))
    nc.push_mount_order(ship)
    assert log and set(log) == {(gen, gen, pushes)}
    st = _h.test_part_state()
    assert st["gen"] == gen + 1 and h not in st["resolved"]
    assert st["mount_pushes"] == pushes + 1


def test_a_leaf_written_marks_the_row_before_it_repushes_the_table(
        monkeypatch):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    h = handle_of(ship)
    log = _spy(monkeypatch, "engine.appc.hull_bounds", "sync_native_pieces",
               lambda s, n: (h in _h.test_part_state()["pending"],
                             _h.test_part_state()["slot_names"].get(h)))
    art_members.set_leaf(ship, "birdofprey")
    assert log == [(True, _h.part_pose_names(ship))]


def test_after_step_records_the_names_before_it_syncs_on_a_flip(
        monkeypatch):
    ship, h = _rigged()
    _h.part_forget(h)
    assert h not in _h.test_part_state()["slot_names"]
    log = _spy(monkeypatch, "engine.appc.hull_bounds", "sync_native_pieces",
               lambda s, n: (_h.test_part_state()["slot_names"].get(h), n))
    _h.part_after_step(ship, h, True)
    names = _h.part_pose_names(ship)
    assert log == [(names, ())]
    del log[:]
    _h.part_after_step(ship, h, False)           # recorded: no flip, no sync
    assert log == []
    _h.part_after_step(ship, h + 1, True)         # another row: nothing
    assert log == []


def test_after_step_syncs_the_pose_names_on_a_flip_to_posed(monkeypatch):
    """20-I3a review Y m1 (T20 slice 20-Xb fix round 1, Ruling T20-36):
    the flip sync's argument when the ship flipped TO posed (posed_flag 1)
    is its pose names, not `()`: the rig posed, part_after_step(ship, h,
    True) hands sync_native_pieces the recorded names and those names."""
    ship, h = _rigged("Flip posed")
    art_members.put(ship, poses={"left wing": _wing_pose(10.0)})
    assert _h.part_posed_flag(ship) == 1
    _h.part_forget(h)
    log = _spy(monkeypatch, "engine.appc.hull_bounds", "sync_native_pieces",
               lambda s, n: (_h.test_part_state()["slot_names"].get(h), n))
    _h.part_after_step(ship, h, True)
    names = _h.part_pose_names(ship)
    assert names
    assert log == [(names, names)]


def test_a_pose_table_reads_the_poses_once_before_any_name():
    """The pose table reads the ship's poses ONCE, before the names are
    walked, as the Python did (`poses = art_poses(ship) or {}`): Python
    that runs during the walk (here the names' own iterator, rewriting the
    poses after its first name) does not reach the answer, which is the
    frozen Python's under the same walk (its answers recorded:
    tests/fixtures/part_pose_vectors.json.gz, hygiene slice 2.9). No C table
    is held across it (the poses are a fresh dict; CPA-66)."""
    from tests.helpers import beam_vectors as bv
    ship, _ = _rigged("Read table")
    art_members.put(ship, poses={"left wing": _wing_pose(10.0)})
    names = _h.part_pose_names(ship) + ("left wing01",)

    def walk():
        for i, n in enumerate(names):
            yield n
            if i == 0:
                _h.art_state_put(ship, poses={
                    "left wing": _wing_pose(40.0),
                    "left wing01": _wing_pose(5.0)})

    def frozen():
        from tests.helpers import oracle_part_slots as oracle
        art_members.put(ship, poses={"left wing": _wing_pose(10.0)})
        return [oracle._pose_table(ship, names),
                oracle._pose_table(ship, walk())]

    was, want = bv.reference("part_pose", bv.case_name(),
                             frozen if bv.recording("part_pose") else None)
    assert want == was
    art_members.put(ship, poses={"left wing": _wing_pose(10.0)})
    got = _h.test_part_pose_table(ship, walk())
    assert fv_canonical(got) == want
    assert fv_canonical(_h.test_part_pose_table(ship, names)) != was


def test_setup_properties_pushes_the_posed_flag_and_table():
    """SetupProperties' last step (ships_native.cc) is the part state's
    posed push: poses written with no push (a raw record write) reach the
    row's flag and table there."""
    ship, h = _rigged("Setup")
    _h.art_state_put(ship, poses={"left wing": _wing_pose(10.0)})
    assert _h.combat_dump(h)["has_posed_parts"] == 0
    ship.SetupProperties()
    assert _h.combat_dump(h)["has_posed_parts"] == 1
    assert len(_h.combat_dump(h)["part_poses"]) == len(_h.part_pose_names(ship))


def test_the_first_detached_read_pushes_the_posed_flag_and_table():
    """The severed-part set's first read (death_native.cc detached_parts:
    `_parts_detached` made) pushes the table's detached bits: the part
    state's posed push, with poses written since and not pushed."""
    from engine.appc import part_severance
    ship, h = _rigged("Detached")
    assert ship.__dict__.get("_parts_detached") is None
    _h.art_state_put(ship, poses={"left wing": _wing_pose(10.0)})
    assert _h.combat_dump(h)["has_posed_parts"] == 0
    assert part_severance.detached_parts(ship) == set()
    assert _h.combat_dump(h)["has_posed_parts"] == 1


# ── THE SEVERED NAMES (T20 slice 20-I3b, commit C6) ─────────────────────────
# push_art_detached is C (part_slots.h): death's first detached read,
# breakup's sever and reset_ship call it directly, each in the deleted
# by-name call's place. The order is pinned by a by-name spy on the real
# hull_bounds.push_native_pieces, gated on the C push's own counter.

def _pushes_of_names():
    return _h.test_part_state()["art_detached_pushes"]


def _spy_pieces(monkeypatch, h, seen):
    """hull_bounds.push_native_pieces (by name) records the row's severed
    names at its call, once a names push has run since it was armed."""
    from engine.appc import hull_bounds
    real = hull_bounds.push_native_pieces
    armed = _pushes_of_names()

    def spy(*a, **k):
        seen.append((_pushes_of_names() - armed,
                     _h.combat_dump(h)["art_detached"]))
        return real(*a, **k)
    monkeypatch.setattr(hull_bounds, "push_native_pieces", spy)


def test_the_first_detached_read_pushes_the_severed_names():
    from engine.appc import part_severance
    ship, h = _rigged("DetachedNames")
    # The row's names made stale through the engine's own push (T20 slice
    # 20-G5b: the generic combat_set_art_detached is gone).
    had = "_parts_detached" in ship.__dict__
    prev = ship.__dict__.get("_parts_detached")
    ship.__dict__["_parts_detached"] = {"stale"}
    _h.part_push_art_detached(ship)
    if had:
        ship.__dict__["_parts_detached"] = prev
    else:
        del ship.__dict__["_parts_detached"]
    assert _h.combat_dump(h)["art_detached"] == ["stale"]
    before = _pushes_of_names()
    assert part_severance.detached_parts(ship) == set()
    assert _pushes_of_names() == before + 1
    assert _h.combat_dump(h)["art_detached"] == []


def test_sever_pushes_the_names_before_the_hull_pieces(monkeypatch):
    from engine.appc import part_detach_render, part_severance
    monkeypatch.setattr(part_detach_render, "detach", lambda *a: None)
    ship, h = _rigged("Severed")
    part_severance.detached_parts(ship)
    seen = []
    _spy_pieces(monkeypatch, h, seen)
    assert part_severance.sever(ship, -1, "left wing") == "left wing"
    assert seen == [(1, ["left wing"])]


def test_reset_ship_syncs_the_hull_pieces_before_the_names(monkeypatch):
    from engine.appc import part_detach_render, part_severance
    monkeypatch.setattr(part_detach_render, "detach", lambda *a: None)
    ship, h = _rigged("Reset")
    part_severance.sever(ship, -1, "left wing")
    seen = []
    _spy_pieces(monkeypatch, h, seen)
    part_severance.reset_ship(ship)
    assert seen == [(0, ["left wing"])]
    assert _h.combat_dump(h)["art_detached"] == []


def _stale_row(ship, h):
    """Free `ship`'s row behind its back (a test's bug, made on purpose):
    its next row write raises the binding's ValueError."""
    _h.combat_unregister(h)


def test_the_first_detached_read_pushes_the_posed_parts_before_the_names():
    """death_native.cc detached_parts: the posed push, THEN the names push
    (fix round 1, review Y M-2): a posed push that raises leaves the names
    push unrun."""
    from engine.appc import part_severance
    ship, h = _rigged("DetachedOrder")
    _stale_row(ship, h)
    before = _pushes_of_names()
    with pytest.raises(ValueError):
        part_severance.detached_parts(ship)
    assert _pushes_of_names() == before
    ship.__dict__["_parts_detached"] = None


def test_sever_pushes_the_posed_parts_before_the_names(monkeypatch):
    from engine.appc import part_detach_render, part_severance
    monkeypatch.setattr(part_detach_render, "detach", lambda *a: None)
    ship, h = _rigged("SeverOrder")
    ship.__dict__["_parts_detached"] = set()        # read: no first push
    _stale_row(ship, h)
    before = _pushes_of_names()
    with pytest.raises(ValueError):
        part_severance.sever(ship, -1, "left wing")
    assert _pushes_of_names() == before
    ship.__dict__["_parts_detached"] = None


def test_reset_ship_pushes_the_posed_parts_before_the_names(monkeypatch):
    from engine.appc import hull_bounds, part_severance
    monkeypatch.setattr(hull_bounds, "push_native_pieces", lambda *a, **k: None)
    ship, h = _rigged("ResetOrder")
    _stale_row(ship, h)
    before = _pushes_of_names()
    with pytest.raises(ValueError):
        part_severance.reset_ship(ship)
    assert _pushes_of_names() == before


class _Names:
    """A severed-part collection whose iteration raises TypeError."""

    def __bool__(self):
        return True

    def __iter__(self):
        raise TypeError("not names")


def test_push_art_detached_writes_the_names_as_strs():
    ship, h = _rigged("Names")
    ship.__dict__["_parts_detached"] = {"b wing", 7}
    _h.part_push_art_detached(ship)
    assert _h.combat_dump(h)["art_detached"] == ["7", "b wing"]
    ship.__dict__["_parts_detached"] = _Names()        # TypeError: []
    _h.part_push_art_detached(ship)
    assert _h.combat_dump(h)["art_detached"] == []
    ship.__dict__["_parts_detached"] = {"a"}
    _h.part_push_art_detached(ship)
    ship.__dict__["_parts_detached"] = None            # None: ()
    _h.part_push_art_detached(ship)
    assert _h.combat_dump(h)["art_detached"] == []
    ship.__dict__["_parts_detached"] = None


def test_push_art_detached_checks_the_thread_before_its_handle():
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^push_art_detached: off the main thread"):
            _h.part_push_art_detached(object())     # no row: the early out
        with pytest.raises(RuntimeError,
                           match="^push_player: off the main thread"):
            nc.push_player()                        # unconfigured
    finally:
        _h.test_set_main_ident(None)


# ── THE SWEEP (commit C3) ───────────────────────────────────────────────────

def test_the_sweep_is_the_c_entry_and_the_python_scan_is_gone():
    assert nc.resolve_stale_part_slots is _h.part_resolve_stale
    for gone in ("part_tx_epoch", "part_tx_stale_ships", "part_tx_resolved",
                 "part_tx_sweep_end", "combat_part_stale_ships"):
        assert not hasattr(_h, gone), gone


def test_a_ship_listed_twice_is_resolved_once(monkeypatch):
    """The sweep re-tests each candidate as the old scan did
    (`_resolved_gen.get(h) != _part_gen`): the second entry of a ship the
    first entry's resolution stamped is passed over."""
    from tests.helpers import driver_hooks
    ship, h = _rigged_with_hull("Twice")
    nc.bump_part_gen()
    seen = []
    real = nc.resolve_part_slots

    def spy(s):
        seen.append(s)
        return real(s)
    driver_hooks.hook(monkeypatch, "parts.resolve", spy)
    nc.resolve_stale_part_slots([ship, ship])
    assert seen == [ship]
    assert _h.test_part_state()["resolved"][h] == nc.part_gen()


def test_the_sweep_takes_any_iterable_as_a_list():
    ship, h = _rigged_with_hull("Iterable")
    nc.bump_part_gen()
    nc.resolve_stale_part_slots(iter([ship]))
    assert _h.test_part_state()["resolved"][h] == nc.part_gen()


def test_the_drivers_count_each_resolve_and_the_k1_entry_its_own():
    """test_part_resolve_sites counts each native driver's step-boundary
    resolve: the K1 entry's (made only when parts are stale) among them."""
    nc.bump_part_gen()
    before = _h.test_part_resolve_sites()
    nc._k1_entry([])
    after = _h.test_part_resolve_sites()
    assert after["k1_entry"] == before["k1_entry"] + 1
    assert {k: v for k, v in after.items() if k != "k1_entry"} == \
        {k: v for k, v in before.items() if k != "k1_entry"}


def test_a_driver_resolve_is_interposed_and_a_direct_call_is_not(
        monkeypatch):
    """The interpose point "parts.resolve_stale" stands in for a DRIVER's
    sweep (the K1 entry's here) and is never reached from the alias, which
    the spy calls through."""
    from tests.helpers import driver_hooks
    calls = []

    def spy(ships):
        calls.append(list(ships))
        return nc.resolve_stale_part_slots(ships)
    driver_hooks.hook(monkeypatch, "parts.resolve_stale", spy)
    nc.bump_part_gen()
    nc.resolve_stale_part_slots([])
    assert calls == []
    nc.bump_part_gen()
    nc._k1_entry([])
    assert calls == [[]]


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_resolve_sites_read_is_the_record_before_any_python_runs():
    """CPA-66 (20-I2b review X): test_part_resolve_sites copies every
    counter before it builds the dict; a collection's callback that moves
    one meanwhile does not reach the answer. Called bare."""
    was = _h.test_part_resolve_sites()
    ran = []

    def resolve_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            nc.bump_part_gen()
            nc._k1_entry([])           # the K1 entry's counter moves

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(resolve_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_part_resolve_sites()
    finally:
        gc.disable()
        if resolve_meanwhile in gc.callbacks:
            gc.callbacks.remove(resolve_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == ["start"]
    assert got == was
    assert _h.test_part_resolve_sites()["k1_entry"] == was["k1_entry"] + 1


def test_the_sweep_checks_the_thread_before_its_early_out():
    """The sweep's thread check is its FIRST statement: off the main thread
    it refuses even when nothing is stale (its early out would have
    returned; the Python sweep returned there, with no check)."""
    nc.resolve_stale_part_slots([])                  # the generation swept
    for h in list(_h.test_part_state()["pending"]):
        _h.test_part_state(discard_pending=h)
    st = _h.test_part_state()
    assert st["swept"] == st["gen"] and st["pending"] == set()
    nc.resolve_stale_part_slots([])                  # nothing stale: a no-op
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^resolve_stale_part_slots: off the main thread"):
            nc.resolve_stale_part_slots([])
    finally:
        _h.test_set_main_ident(None)


# ── The part slot's by-name callout position (fix round 1, review Y I-2) ────
# The deleted _part_slot returned -1 for a mount with no point position (no
# GetPosition, or one that is no TGPoint3) without asking
# physical_parents.property_of, and asked it only after GetPosition ran.
# Each spy is gated on part_slot's own C entry counter.

def _spy_property_of(monkeypatch, log, record):
    from engine.appc import physical_parents
    start = _h.test_part_state()["part_slot_calls"]

    def spy(sub):
        if _h.test_part_state()["part_slot_calls"] > start:
            log.append(record(sub))
        return None                         # Auto: the mount rule answers
    monkeypatch.setattr(physical_parents, "property_of", spy)


class _NotAPoint:
    def GetPosition(self):
        return (1.0, 2.0, 3.0)              # no TGPoint3


class _NoPosition:
    pass


def test_a_mount_that_is_no_point_never_asks_property_of(monkeypatch):
    log = []
    _spy_property_of(monkeypatch, log, lambda sub: sub)
    names = ("left wing", "left wing01")
    assert _h.test_part_slot("birdofprey", names, _NotAPoint()) == -1
    assert log == []


def test_a_subsystem_with_no_position_never_asks_property_of(monkeypatch):
    log = []
    _spy_property_of(monkeypatch, log, lambda sub: sub)
    names = ("left wing", "left wing01")
    assert _h.test_part_slot("birdofprey", names, _NoPosition()) == -1
    assert log == []


def test_property_of_is_asked_after_the_position_is_read(monkeypatch):
    from engine.appc.math import TGPoint3
    calls = []

    class _Recorded:
        def GetPosition(self):
            calls.append("GetPosition")
            return TGPoint3(0.0, 0.0, 0.0)
    log = []
    _spy_property_of(monkeypatch, log, lambda sub: list(calls))
    _h.test_part_slot("birdofprey", ("left wing", "left wing01"), _Recorded())
    assert log == [["GetPosition"]]


def test_the_pose_table_reads_each_row_once_per_entry():
    """_pose_table's `float(R[i][j]) for i ... for j ...` reads R[i] once per
    ENTRY (nine reads, row-major), then t[0..2] (fix round 1, review X
    m-1): the C reads them alike, in that order, and the identity test's
    reads after them (the frozen Python's reads recorded:
    tests/fixtures/part_pose_vectors.json.gz, hygiene slice 2.9)."""
    from tests.helpers import beam_vectors as bv
    ship, _ = _rigged("Rows")
    reads = []

    class Rows:
        def __init__(self, rows, tag):
            self.rows, self.tag = rows, tag

        def __getitem__(self, i):
            reads.append((self.tag, i))
            return self.rows[i]

        def __iter__(self):
            return iter(self.rows)

    def pose():
        return (Rows(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), "R"),
                Rows((0.0, 0.0, 0.0), "t"))
    from engine.appc import part_pose
    import pytest as _pt

    def frozen():
        from tests.helpers import oracle_part_slots as oracle
        with _pt.MonkeyPatch.context() as mp:
            mp.setattr(part_pose, "IDENTITY", pose())
            oracle._pose_table(ship, ("no pose",))
        out = list(reads)
        del reads[:]
        return out

    want = bv.reference("part_pose", bv.case_name(),
                        frozen if bv.recording("part_pose") else None)
    with _pt.MonkeyPatch.context() as mp:
        mp.setattr(part_pose, "IDENTITY", pose())
        _h.test_part_pose_table(ship, ("no pose",))
        got = fv_canonical(reads)
    # The table's own reads first (is_identity's reads of the same pose
    # follow, the frozen Python's and the C's alike).
    assert want[:12] == [["R", i] for i in range(3) for _ in range(3)] + \
        [["t", 0], ["t", 1], ["t", 2]], want
    assert got == want
