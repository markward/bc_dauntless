"""CPA-53 for the last writers the off-main ratchet listed UNCHECKED
(tests/unit/test_offmain_ratchet.py; the hygiene phase, slice 1.3): the C
writers outside host_bindings.cc. Off the main thread each refuses FIRST,
with its door's RuntimeError, before any arity check, conversion or
write: the state each one writes is armed so the write would show, and it
reads back as armed. On the main thread the same call lands (the readback
moves), which proves the readback sees the write.

A door whose write no readback here can see (a counter with no cheap
arm, a write that refuses at its own record first) has only its
source-order entry (tests/unit/test_native_k1_holds_gil.py) and the
ratchet's REFUSES shape.

Off the main thread is faked through tests/helpers/main_thread.py: the C
test reads it at each call."""
import contextlib
import threading

import pytest

import App
import _dauntless_host as _h
from tests.helpers import main_thread


@contextlib.contextmanager
def _off_main(monkeypatch):
    """Inside: every thread is off the main one, this one included."""
    with monkeypatch.context() as mp:
        main_thread.name_main(mp, threading.get_ident() + 1)
        yield


def _refused(monkeypatch, door, call, readback, message=None):
    """`call()` off the main thread: RuntimeError led by `door` (and
    `message`, default the shared "off the main thread"), `readback()`
    unchanged; then on the main thread `call()` lands: `readback()`
    moves."""
    before = readback()
    with _off_main(monkeypatch):
        with pytest.raises(RuntimeError) as e:
            call()
    want = "%s: %s" % (door, message or "off the main thread (the main thread)")
    assert str(e.value).startswith(want), e.value
    assert readback() == before, door
    call()                                        # the main thread: it lands
    assert readback() != before, door


# ── the articulation attribution seams (articulation_native.cc) ────────────

_ART = "articulation's state is written on the main thread only"


def test_the_attribution_seams_refuse_off_the_main_thread_first(monkeypatch):
    """art_set_mount_part (an authored point's answer) and
    art_attribution_forget (the per-test reset) check before their arity
    check and parse: the armed table (one answer, a leaf's model) is as it
    was."""
    leaf = "offmainattribution"
    try:
        _h.art_set_mount_part(leaf, (1.0, 2.0, 3.0), "armed")
        _h.art_set_leaf_model(leaf, 41)

        def table():
            return (dict(_h.art_mount_parts()), _h.art_leaf_model(leaf))
        _refused(monkeypatch, "art_set_mount_part",
                 lambda: _h.art_set_mount_part(leaf, (4.0, 5.0, 6.0), "x"),
                 table, _ART)
        _refused(monkeypatch, "art_attribution_forget",
                 lambda: _h.art_attribution_forget(leaf=leaf), table, _ART)
    finally:
        _h.art_attribution_forget(models=True, mounts=True, leaf=leaf)


# ── the contact refresh and its count (contacts_refresh.cc) ─────────────────

def test_the_contact_refresh_and_its_reset_refuse_off_the_main_thread_first(
        monkeypatch):
    """The armed count (one position read through Python: an observer that
    is no ObjectClass): a refresh would count another, the reset zero it."""
    from tests.helpers import contact_refresh_scenes as scenes
    from tests.unit.test_contacts_refresh_quiet import _fleet, _Observer
    w = scenes.World()
    try:
        obs, ships = _fleet(w)
        contacts = tuple(scenes.contact(s, k) for k, s in enumerate(ships))
        double = _Observer(obs.GetContainingSet())
        _h.contacts_refresh_reset_counts()
        _h.contacts_refresh(contacts, double)
        assert _h.contacts_refresh_counts() == {"python_positions": 1}
        _refused(monkeypatch, "contacts_refresh",
                 lambda: _h.contacts_refresh(contacts, double),
                 _h.contacts_refresh_counts)
        _refused(monkeypatch, "contacts_refresh_reset_counts",
                 _h.contacts_refresh_reset_counts, _h.contacts_refresh_counts)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        _h.contacts_refresh_reset_counts()


# ── the countdown walks (countdown_walks.cc) ────────────────────────────────

class _Ship:
    def IsDestroyBrokenSystems(self):
        return 1


def test_the_countdown_doors_refuse_off_the_main_thread_first(monkeypatch):
    """The three tables armed (a lifetime, a cascade, a dying rock): each
    register, advance and reset would add, count down or empty one."""
    from engine.appc import object_lifetime, subsystem_cascade
    from engine.appc.objects import DamageableObject
    from engine.rocks import death as rock_death
    from tests.unit.test_native_countdown_walks import _rock, _set
    object_lifetime.reset()
    subsystem_cascade.reset()
    rock_death.reset()
    try:
        a, b = DamageableObject(), DamageableObject()
        a.SetLifeTime(4.0)
        ship, other = _Ship(), _Ship()
        subsystem_cascade.schedule(ship)
        pset = _set()
        rock, rock2 = _rock("A", pset), _rock("B", pset)
        _h.rock_death_begin(rock, 0.5)

        def tables():
            return ([(o, o.GetLifeTime()) for o in object_lifetime.entries()],
                    _h.subsys_cascade_entries(), _h.rock_death_entries())
        for door, call in (
                ("lifetime_register", lambda: _h.lifetime_register(b)),
                ("lifetime_advance", lambda: _h.lifetime_advance(0.25)),
                ("subsys_cascade_schedule",
                 lambda: _h.subsys_cascade_schedule(other)),
                ("subsys_cascade_advance",
                 lambda: _h.subsys_cascade_advance(0.25)),
                ("rock_death_begin", lambda: _h.rock_death_begin(rock2, 1.0)),
                ("rock_death_advance", lambda: _h.rock_death_advance(0.125)),
                ("lifetime_reset", _h.lifetime_reset),
                ("subsys_cascade_reset", _h.subsys_cascade_reset)):
            _refused(monkeypatch, door, call, tables)
    finally:
        object_lifetime.reset()
        subsystem_cascade.reset()
        rock_death.reset()


# ── the native base's handle and slot (native_base.cc) ──────────────────────

def test_the_native_base_doors_refuse_off_the_main_thread_first(monkeypatch):
    """An object's handle and transform slot armed (its own): owning
    another slot, naming no row and the release would each change one. The
    release runs last (it leaves the object with neither; the row the
    TEST-ONLY setter let go of is freed by the test's combat_clear)."""
    from engine.appc.objects import ObjectClass
    o = ObjectClass()
    h, xf = _h.handle_of(o), _h.native_xform_of(o)
    assert h is not None and xf is not None

    def state():
        return _h.handle_of(o), _h.native_xform_of(o)
    _refused(monkeypatch, "native_own_xform",
             lambda: _h.native_own_xform(o, xf[0], xf[1] + 1), state)
    _h.native_own_xform(o, *xf)                   # its own slot again
    _refused(monkeypatch, "native_set_handle",
             lambda: _h.native_set_handle(o, -1), state)   # (TEST ONLY)
    _refused(monkeypatch, "native_release", lambda: _h.native_release(o),
             state)


# ── the deletion bookkeeping (objects_native.cc) ────────────────────────────

class _Plain:
    """No ObjectClass: forget_deleted marks it gone in its own dict."""


class _SpySet:
    """A deleted set the batch would read (`_objects`), counted."""
    reads = 0

    @property
    def _objects(self):
        type(self).reads += 1
        return {}


def test_the_deletion_batches_refuse_off_the_main_thread_first(monkeypatch):
    """forget_deleted_all would mark a plain object gone (its `_deleted`);
    forget_deleted_with_sets would read each set's objects. Off the main
    thread neither looks at anything."""
    plain = _Plain()
    _refused(monkeypatch, "object_forget_deleted_all",
             lambda: _h.object_forget_deleted_all((plain,)),
             lambda: plain.__dict__.get("_deleted"))
    _SpySet.reads = 0
    spy = _SpySet()

    def with_sets():
        try:
            _h.object_forget_deleted_with_sets([spy], False)
        except AttributeError:
            pass                                  # (a spy has no ids)
    _refused(monkeypatch, "object_forget_deleted_with_sets", with_sets,
             lambda: _SpySet.reads)


def test_delete_set_refuses_off_the_main_thread_before_dropping_the_set(
        monkeypatch):
    """SetManager.DeleteSet / DeleteAllSets (the SDK's) reach
    object_forget_deleted_with_sets, which refuses off the main thread
    first; the manager checks before it drops the set, so an off-main
    delete leaves the set registered (and its id) as it was."""
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "OffMainDelete")
    try:
        for call in (lambda: App.g_kSetManager.DeleteSet("OffMainDelete"),
                     App.g_kSetManager.DeleteAllSets):
            with _off_main(monkeypatch):
                with pytest.raises(RuntimeError, match="^SetManager.delete_sets: "
                                   "off the main thread"):
                    call()
            assert App.g_kSetManager.GetSet("OffMainDelete") is s
        App.g_kSetManager.DeleteSet("OffMainDelete")   # the main thread
        assert App.g_kSetManager.GetSet("OffMainDelete") is None
    finally:
        App.g_kSetManager.DeleteSet("OffMainDelete")


# ── the rock ghosts (rock_ghosts.cc) ────────────────────────────────────────

def test_the_ghost_doors_refuse_off_the_main_thread_first(monkeypatch):
    """One armed pair: an add would add another, an advance count it down
    (overlapping: never clear), the clear drop it."""
    from engine.appc.sets import SetClass_Create
    from tests.unit.test_rock_ghosts import _rock
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "OffMainGhosts")
    try:
        a, b, c = (_rock(s, n, x) for n, x in (("A", 0.0), ("B", 0.5),
                                               ("C", 0.25)))
        _h.ghosts_add([a, b])

        def entries():
            return [(e["time_left"], len(e)) for e in _h.ghosts_entries()]
        _refused(monkeypatch, "ghosts_add", lambda: _h.ghosts_add([a, c]),
                 entries)
        _refused(monkeypatch, "ghosts_advance",
                 lambda: _h.ghosts_advance(1.0 / 60.0), entries)
        _refused(monkeypatch, "ghosts_clear", _h.ghosts_clear, entries)
    finally:
        _h.ghosts_clear()
        App.g_kSetManager.DeleteSet("OffMainGhosts")


# ── the rock conversion (rocks_native.cc) ───────────────────────────────────

def test_the_rock_conversion_refuses_off_the_main_thread_first(monkeypatch):
    """A ship of the asteroid genus: the conversion would make it a rock."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetGenus(App.GENUS_ASTEROID)
    _refused(monkeypatch, "ship_maybe_become_rock",
             lambda: _h.ship_maybe_become_rock(ship),
             lambda: _h.object_is_rock(ship),
             "off the main thread (the main thread); nothing was written")


# ── the helm (ship_motion_native.cc) ────────────────────────────────────────

_RECORD = "an object's record is written on the main thread only"

class _Num:
    """A number whose conversion is seen."""
    seen = []

    def __init__(self, v):
        self.v = v

    def __float__(self):
        _Num.seen.append(self.v)
        return float(self.v)

    def __index__(self):
        _Num.seen.append(self.v)
        return int(self.v)


def test_the_helm_doors_refuse_off_the_main_thread_first(monkeypatch):
    """Off the main thread nothing is converted (each argument's
    conversion is seen) and the ship's speed is as it was: THE MAIN-THREAD
    RULE's record message, on the first argument, before the arity check."""
    from engine.appc.ships import ShipClass_Create
    from tests.helpers import obj_members
    ship = ShipClass_Create("OffMainHelm")
    seed = (ship, _Num(4.5), _Num(0.25), _Num(0.5), _Num(-0.125))

    def state():
        return list(_Num.seen), obj_members.get(ship, "_current_speed")
    _Num.seen = []
    _refused(monkeypatch, "ShipClass.helm_seed_ship",
             lambda: _h.helm_seed_ship(*seed), state, _RECORD)
    _Num.seen = []
    fly = (ship, _Num(1.0 / 60.0), _Num(1), _Num(2.0), _Num(0.0), _Num(0.0),
           _Num(0.0), None, _Num(0))
    _refused(monkeypatch, "ShipClass.helm_fly", lambda: _h.helm_fly(*fly),
             state, _RECORD)
    with _off_main(monkeypatch):                  # before the arity check
        for door in ("helm_fly", "helm_seed_ship"):
            with pytest.raises(RuntimeError, match="^NoneType.%s: %s" % (
                    door, _RECORD)):
                getattr(_h, door)()


# ── the tick queues (tick_queues.cc) ────────────────────────────────────────

def test_the_tick_queue_doors_refuse_off_the_main_thread_first(monkeypatch):
    """A queued group and a queued condition event: the clear would drop
    the group, the drain deliver the event (and empty its queue)."""
    from engine.appc.objects import ObjectGroup
    group = ObjectGroup()
    try:
        _h.tickq_post_group(group)
        _refused(monkeypatch, "tickq_clear",
                 lambda: _h.tickq_clear("groups"),
                 lambda: _h.tickq_snapshot("groups"))
        evt = App.TGEvent_Create()
        _h.tickq_post_condition(evt)
        _refused(monkeypatch, "tickq_drain_conditions",
                 _h.tickq_drain_conditions,
                 lambda: _h.tickq_snapshot("conditions"))
    finally:
        _h.tickq_clear("groups")
        _h.tickq_clear("conditions")


# ── the torpedo record (torpedoes_native.cc) ────────────────────────────────

def test_the_torpedo_doors_refuse_off_the_main_thread_first(monkeypatch):
    """A torpedo's record armed (its age): a raw write or a second
    __init__ would rewrite it; a registration would number it. The park
    and unpark take a K3 row (no readback here: their source-order entries
    and the ratchet)."""
    from engine.appc import projectiles
    t = projectiles.Torpedo()
    _h.torpedo_set_members(t, _age=2.5)

    def age():
        return _h.torpedo_member(t, "_age")
    _refused(monkeypatch, "Torpedo.torpedo_set_members",
             lambda: _h.torpedo_set_members(t, _age=7.0), age, _RECORD)
    _refused(monkeypatch, "Torpedo.__init__", lambda: _h.torpedo_init(t), age,
             _RECORD)
    try:
        _refused(monkeypatch, "Torpedo.register",
                 lambda: _h.torpedo_register(t, None),
                 lambda: t.__dict__.get("_id", getattr(t, "_id", None)),
                 _RECORD)
    finally:
        _h.torpedo_expire(t)
    with _off_main(monkeypatch):                  # before the arity check
        for door, call in (
                ("Torpedo.torpedo_park", lambda: _h.torpedo_park(t, -1)),
                ("Torpedo.torpedo_unpark", lambda: _h.torpedo_unpark(t, -1)),
                ("NoneType.torpedo_park", lambda: _h.torpedo_park()),
                ("NoneType.torpedo_unpark", lambda: _h.torpedo_unpark()),
                ("NoneType.register", lambda: _h.torpedo_register()),
                ("NoneType.torpedo_set_members",
                 lambda: _h.torpedo_set_members())):
            with pytest.raises(RuntimeError, match="^%s: %s" % (
                    door, _RECORD)):
                call()


# ── the in-system travel (travel_native.cc) ─────────────────────────────────

def test_the_system_bodies_refuse_off_the_main_thread_first(monkeypatch):
    """A system id's bodies armed: a push would replace them. (The dash's
    course and the weapons' silence write through doors that refuse at
    their own records: their source-order entries and the ratchet.)"""
    sid = 987654
    _h.warp_set_system_bodies(sid, [("Armed", (1.0, 2.0, 3.0), 4.0)])
    _refused(monkeypatch, "warp_set_system_bodies",
             lambda: _h.warp_set_system_bodies(sid, []),
             lambda: _h.test_warp_system_bodies(sid))
    for door, call in (
            ("dash_start_set_course",
             lambda: _h.dash_start_set_course(None, None, None, None)),
            ("warp_silence_ship_weapons",
             lambda: _h.warp_silence_ship_weapons(None))):
        with _off_main(monkeypatch):
            with pytest.raises(RuntimeError, match="^%s: off the main "
                               "thread" % door):
                call()


# ── the watcher's raw writes (watcher_native.cc) ────────────────────────────

def test_the_watcher_raw_write_refuses_off_the_main_thread_first(monkeypatch):
    """Before its arity check and the watcher's type test: the armed value
    is as it was."""
    from engine.appc.float_range_watcher import FloatRangeWatcher
    w = FloatRangeWatcher()
    _h.watcher_set_members(w, value=3.0)
    _refused(monkeypatch, "FloatRangeWatcher.watcher_set_members",
             lambda: _h.watcher_set_members(w, value=9.0),
             lambda: _h.watcher_members(w)["value"],
             "a watcher is written on the main thread only")
    with _off_main(monkeypatch):
        with pytest.raises(RuntimeError, match="main thread"):
            _h.watcher_set_members()              # no argument: the thread


# ── the tractor sync's argument (weapons_native.cc) ─────────────────────────

def test_the_tractor_sync_refuses_what_is_no_tractor_system():
    """On the main thread, after the thread check: None or any object that
    is no TractorBeamSystem is a TypeError (it used to be read as one: None
    crashed the process); a tractor system syncs."""
    from engine.appc.weapon_subsystems import PhaserSystem, TractorBeamSystem
    for bad in (None, object(), PhaserSystem("NoTractor")):
        with pytest.raises(TypeError, match="^weapon_tractor_sync: "):
            _h.weapon_tractor_sync(bad)
    assert _h.weapon_tractor_sync(TractorBeamSystem("Tractor")) is None


# ── a RandomAI's draw (ai_native_objects.cc) ────────────────────────────────

def test_the_random_ai_draw_refuses_off_the_main_thread_first(monkeypatch):
    """ai_random_draw (TEST ONLY) draws the C game stream: off the main
    thread nothing is drawn (rng_state) and the untried list is as it was."""
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create("OffMainRandom")
    rnd = App.RandomAI_Create(ship, "Rnd")
    for n in ("A", "B", "C"):
        rnd.AddAI(App.PlainAI_Create(ship, n))
    saved = _h.rng_state()
    try:
        _h.rng_seed(31)
        _refused(monkeypatch, "ai_random_draw",
                 lambda: _h.ai_random_draw(rnd), _h.rng_state)
    finally:
        _h.rng_setstate(saved)
