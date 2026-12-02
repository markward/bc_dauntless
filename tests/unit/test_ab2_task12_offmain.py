"""AB-2 for C runtime phase 2 Task 12's C state (checkpoint A sweep A10;
Ruling CPA-17): the breakup and severance, the damage queues, the death
queues, throes and walk, HIT_PRESENT and its door the effect drain, the
particle records, the debris chunks and the BuilderAI activation.

A write to that state from off the main thread
is refused, the thread check FIRST: RuntimeError naming the entry, before
any argument is converted or any record read, so nothing is written. The
entry works again once the main thread is back.

The F-5 paths stay queues (Ruling T20-3 F-5, CPA-17 OD-T1): DamageSystem,
SetCondition and SetMaxCondition are deferred to the main thread's drain as
before; DestroySystem and AddDamage are now deferred WHOLE (the condition
write, the destroyed flag, the hole and the hit together), in order.

Off the main thread is faked through tests/helpers/main_thread.py
(`off_main`): the C test reads it at each call."""
from tests.helpers import main_thread

import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc
from tests.helpers.live_flag import LIVE


def _refused(monkeypatch, name, args, readback):
    """`name(*args)` off the main thread: RuntimeError, the entry leading
    its message, and `readback()` unchanged."""
    before = readback()
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError) as e:
            getattr(_h, name)(*args)
    assert str(e.value).startswith(name + ":"), e.value
    assert readback() == before, name


# ── breakup + severance (breakup_native.cc) ────────────────────────────────

BREAKUP_WRITERS = (
    "breakup_after_wear", "breakup_drain", "breakup_forget_instance",
    "breakup_on_severed_part", "severance_record_hit",
    "severance_destroy_subsystems_on_part", "severance_reset_ship",
    "severance_sever", "breakup_reset",
)


def _breakup_args(name, ship, iid):
    from tests.unit.test_native_breakup import WING_HIT_MODEL
    return {
        "breakup_after_wear": (ship, None),
        "breakup_drain": (),
        "breakup_forget_instance": (11,),
        # A REAL render instance (nothing severed): the main-thread run
        # asks host_io.instance_severed_parts for its mask, and an int that
        # is no InstanceId would be a swallowed TypeError there.
        "breakup_on_severed_part": (object(), iid, (0.0, 0.0, 0.0)),
        "severance_record_hit": (ship, None, WING_HIT_MODEL, 30.0),
        "severance_destroy_subsystems_on_part": (ship, "left wing01"),
        "severance_reset_ship": (ship,),
        "severance_sever": (ship, None, "left wing01"),
        "breakup_reset": (),
    }[name]


@pytest.mark.parametrize("name", BREAKUP_WRITERS)
def test_breakup_and_severance_writers_refuse_off_main(monkeypatch, name):
    from engine.appc import hull_breakup, part_severance as ps
    from tests.unit.test_native_breakup import WING_HIT_MODEL, _Ship
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    ship = _Ship()
    iid = _h.create_instance(0)
    try:
        ps.record_hit(ship, None, WING_HIT_MODEL, 210.0)   # a quarter announced

        def readback():
            return (_h.breakup_state(),
                    _h.severance_damage_on(ship, "left wing01"),
                    getattr(ship, "_parts_detached", None))
        assert readback()[0]["announced"]
        _refused(monkeypatch, name, _breakup_args(name, ship, iid), readback)
        swallowed = _h.dev_swallowed_counts()
        getattr(_h, name)(*_breakup_args(name, ship, iid))  # main: it runs
        # ... cleanly: no exception swallowed on the way.
        assert _h.dev_swallowed_counts() == swallowed
    finally:
        _h.severance_reset_ship(ship)
        hull_breakup.reset()
        _h.destroy_instance(iid)


# ── the damage queues (damage_queues.cc) ───────────────────────────────────

DQ_WRITERS = (
    "dq_breach_arm", "dq_breach_advance", "dq_breach_detonate",
    "dq_breach_configure", "dq_vd_queue_body", "dq_vd_queue_world",
    "dq_vd_queue_scuff", "dq_vd_advance", "dq_vd_configure",
    "dq_set_plating", "dq_ib_queue", "dq_ib_advance", "dq_ib_configure",
    "dq_vd_clear_for", "dq_breach_reset", "dq_vd_reset", "dq_ib_reset",
)


def _dq_args(name, ship, sub):
    from engine.appc import internal_blast as ib
    from engine.appc import plating_dials as pd
    from engine.appc import visible_damage as vd
    from engine.appc import warp_core_breach as wcb
    from engine.appc.objects import DamageableObject
    return {
        "dq_breach_arm": (DamageableObject(),),
        "dq_breach_advance": (0.0,),
        "dq_breach_detonate": (DamageableObject(),),
        # The modules' own values (pushed at import): on main, unchanged.
        "dq_breach_configure": (
            wcb.BREACH_RADIUS_GU, list(wcb.CORE_RECORDS),
            wcb.CORE_RADIUS_SHIP_FRACTION, wcb.CORE_RADIUS_MIN_GU,
            wcb.CORE_RADIUS_MAX_GU, wcb.CORE_WEAR, wcb._INTERNAL),
        "dq_vd_queue_body": (ship, 1.0, 0.0, 0.0, 0.5, 300.0),
        "dq_vd_queue_world": (ship, 1.0, 0.0, 0.0, 0.5, 300.0),
        "dq_vd_queue_scuff": (ship, 1.0, 0.0, 0.0, 0.5, 1.0,
                              [1.0, 0.0, 0.0], 0.0),
        "dq_vd_advance": (0.0,),
        "dq_vd_configure": (
            vd.MAX_PENDING_AGE, vd.CARVE_BUDGET_MS, vd.NORMAL_PROBE_MARGIN_GU,
            vd.MIN_HOLE_RADIUS_GU, vd.ADD_DAMAGE_HOLE_SCALE_MIN,
            vd.ADD_DAMAGE_HOLE_SCALE_MAX, vd.ADD_DAMAGE_ROOM_FRACTION,
            vd.ADD_DAMAGE_BLOW_THROUGH_STRENGTH),
        "dq_set_plating": (pd._dials["breach_wear"],
                           pd._dials["deck_break_wear"] + 1.0),
        "dq_ib_queue": (ship, sub, 0.7),
        "dq_ib_advance": (0.0,),
        "dq_ib_configure": (
            ib.RADIUS_SCALE, ib.STRENGTH, ib.MAX_EXITS, ib.HOLE_K,
            ib.HOLE_MIN, ib.ADD_DAMAGE_MAX_HOLE_GU, ib.MAX_PENDING,
            ib.MAX_PENDING_AGE),
        "dq_vd_clear_for": (ship,),
        "dq_breach_reset": (),
        "dq_vd_reset": (),
        "dq_ib_reset": (),
    }[name]


@pytest.mark.parametrize("name", DQ_WRITERS)
def test_the_damage_queue_doors_refuse_off_main(monkeypatch, name):
    from engine.appc import plating_dials as pd
    from engine.appc.objects import DamageableObject
    ship, sub = DamageableObject(), DamageableObject()
    try:
        _h.dq_breach_arm(ship)
        _h.dq_vd_queue_body(ship, 1.0, 0.0, 0.0, 0.5, 300.0)
        _h.dq_ib_queue(ship, sub, 0.7)

        def readback():
            return (_h.dq_breach_rows(), _h.dq_vd_rows(), _h.dq_ib_rows(),
                    _h.dq_plating())
        _refused(monkeypatch, name, _dq_args(name, ship, sub), readback)
        getattr(_h, name)(*_dq_args(name, ship, sub))   # main: it runs
    finally:
        _h.dq_breach_reset()
        _h.dq_vd_reset()
        _h.dq_ib_reset()
        pd._mirror()


# ── the queues stay queues (F-5; CPA-17 OD-T1) ─────────────────────────────

def _real_ship():
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import HullSubsystem, SensorSubsystem
    ship = ShipClass_Create("OffMainQueue")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensor)
    return ship, sensor


QUEUED = {
    "DamageSystem": (lambda ship, sensor: ship.DamageSystem(sensor, 30.0),
                     lambda ship, sensor: sensor.GetCondition() == 70.0),
    # Whole since checkpoint A sweep A10 (it was half-queued: the write
    # deferred, then SetDestroyed refused on the thread).
    "DestroySystem": (lambda ship, sensor: ship.DestroySystem(sensor),
                      lambda ship, sensor: (sensor.GetCondition() == 0.0
                                            and sensor.IsDestroyed() == 1)),
    # The fifth F-5 path (Ruling CPA-17 OD-T1): the hole and the hit land
    # together at the drain.
    "AddDamage": (lambda ship, sensor: ship.AddDamage(
                      _point(0.0, 1.0, 0.0), 0.5, 40.0),
                  lambda ship, sensor: (
                      ship.GetHull().GetCondition() == 460.0
                      and [(r["kind"], r["pt"]) for r in _h.dq_vd_rows()]
                      == [("world", (0.0, 1.0, 0.0))])),
    "SetCondition": (lambda ship, sensor: sensor.SetCondition(40.0),
                     lambda ship, sensor: sensor.GetCondition() == 40.0),
    "SetMaxCondition": (lambda ship, sensor: sensor.SetMaxCondition(50.0),
                        lambda ship, sensor: sensor.GetMaxCondition() == 50.0),
}


@pytest.mark.parametrize("name", sorted(QUEUED))
def test_damage_system_destroy_system_and_conditions_still_queue_off_main(
        monkeypatch, name):
    """No refusal: the whole call is queued (counted `off_main`), the
    subsystem untouched until the drain, then applied there."""
    call, applied = QUEUED[name]
    nc.reset()
    ship, sensor = _real_ship()
    nc.configure({})
    from engine.appc import effect_queue, visible_damage

    def state():
        return (sensor.GetCondition(), sensor.GetMaxCondition(),
                sensor.IsDestroyed(), ship.GetHull().GetCondition(),
                _h.dq_vd_rows())
    before = state()
    off0 = nc.damage_python_calls()["off_main"]
    try:
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            call(ship, sensor)
        assert nc.damage_python_calls()["off_main"] == off0 + 1
        assert state() == before
        nc.drain()
        effect_queue.boundary()
        assert applied(ship, sensor), name
    finally:
        visible_damage.reset()
        nc.reset()


@pytest.mark.parametrize("name", ["DestroySystem", "AddDamage", "DamageSystem"])
def test_the_whole_call_queues_raise_before_configure_off_main(
        monkeypatch, name):
    """DamageSystem's order (fix round 1, concern 3): before configure()
    the off-main call raises configure()'s error, nothing queued."""
    call, _applied = QUEUED[name]
    nc.reset()
    ship, sensor = _real_ship()
    nc.configure({})
    try:
        monkeypatch.setattr(LIVE, "live", False)
        pending = len(_h.offmain_pending())
        off0 = nc.damage_python_calls()["off_main"]
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            with pytest.raises(RuntimeError, match="configure"):
                call(ship, sensor)
        assert len(_h.offmain_pending()) == pending
        assert nc.damage_python_calls()["off_main"] == off0
    finally:
        monkeypatch.undo()
        nc.reset()


def test_an_off_main_add_damage_snapshots_its_point(monkeypatch):
    """The queued AddDamage equals the call made then (review m5): the
    caller's point moved before the drain moves neither hole nor hit."""
    from engine.appc import effect_queue, visible_damage
    nc.reset()
    ship, _sensor = _real_ship()
    nc.configure({})
    try:
        p = _point(0.0, 1.0, 0.0)
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            ship.AddDamage(p, 0.5, 40.0)
        p.x, p.y, p.z = 9.0, 9.0, 9.0
        nc.drain()
        effect_queue.boundary()
        assert [(r["kind"], r["pt"]) for r in _h.dq_vd_rows()] == [
            ("world", (0.0, 1.0, 0.0))]
        assert ship.GetHull().GetCondition() == 460.0
    finally:
        visible_damage.reset()
        nc.reset()


def test_an_off_main_add_damage_checks_configure_before_it_reads_the_point(
        monkeypatch):
    """Before configure() the off-main AddDamage raises configure()'s error
    BEFORE its point snapshot (float(p.x) runs caller code; checkpoint A
    sweep A9a item 6): the point is never read."""
    nc.reset()
    ship, _sensor = _real_ship()
    nc.configure({})
    reads = []

    class Point:
        @property
        def x(self):
            reads.append("x")
            return 0.0
        y = z = 0.0

    try:
        monkeypatch.setattr(LIVE, "live", False)
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            with pytest.raises(RuntimeError, match="configure"):
                ship.AddDamage(Point(), 0.5, 40.0)
        assert reads == []
    finally:
        monkeypatch.undo()
        nc.reset()


def test_an_off_main_flush_is_refused_before_its_argument_is_read(monkeypatch):
    """effect_drain's thread check comes before the boundary argument's
    parse (its truth test runs caller code)."""
    asked = []

    class Boundary:
        def __bool__(self):
            asked.append(1)
            return True

    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match="effect_drain.*main thread"):
            _h.effect_drain(Boundary())
    assert asked == []


def _point(x, y, z):
    from engine.appc.math import TGPoint3
    return TGPoint3(x, y, z)


# ── the death queues and the throes (death_native.cc) ──────────────────────

@pytest.fixture
def doomed():
    """A real ship in its own set, a blastable sensor on it, an event spy,
    and every table the throes write emptied after."""
    import App
    from engine.appc import effect_queue, ship_death, visible_damage
    from engine.appc.subsystems import SensorSubsystem
    from tests.helpers import event_posts
    from tests.unit.test_native_death_throes import _ship
    ship = _ship("Doomed")
    hole_scale = _h.death_hole_scale()
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(10.0)
    sensor.SetRadius(0.5)
    ship.SetSensorSubsystem(sensor)
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "ab2_doomed")
    pset.AddObjectToSet(ship, "Doomed")
    events = []
    mp = pytest.MonkeyPatch()

    def spy(evt, _orig):
        events.append(evt.GetEventType())
        return _orig(evt)
    event_posts.observe(mp, spy)
    try:
        yield ship, sensor, events
    finally:
        mp.undo()
        _h.death_hole_scale(hole_scale)
        _h.death_set_final_observer(None)
        ship_death.reset()
        visible_damage.reset()
        _h.dq_ib_reset()
        effect_queue.reset()
        if App.g_kSetManager.GetSet("ab2_doomed") is not None:
            App.g_kSetManager.DeleteSet("ab2_doomed")


def _script(values):
    from tests.unit.test_native_death_throes import _Script
    return _Script(values)


DEATH_WRITERS = {
    "death_queue_blast": lambda ship, sub, rand: (sub,),
    "death_queue_world_hole": lambda ship, sub, rand: (
        ship, _point(1.0, 0.0, 0.0), 0.5, 300.0),
    "death_queue_body_volume": lambda ship, sub, rand: (
        ship, 1.0, 0.0, 0.0, 0.5, 300.0),
    "death_queue_body_scuff": lambda ship, sub, rand: (
        ship, 1.0, 0.0, 0.0, 0.5),
    "death_ship_begin": lambda ship, sub, rand: (ship,),
    "death_fire_blast": lambda ship, sub, rand: (ship, False, rand),
    "death_fire_final": lambda ship, sub, rand: (ship,),
    "death_deliver_splash": lambda ship, sub, rand: (ship,),
    "death_splash_apply": lambda ship, sub, rand: (ship,),
    "death_broadcast_exploding": lambda ship, sub, rand: (ship,),
    "death_broadcast_destroyed": lambda ship, sub, rand: (ship,),
    "death_remove": lambda ship, sub, rand: (ship,),
    # A draw is a write of its stream (ruling 7): the scripted one's calls.
    "death_roll_duration": lambda ship, sub, rand: (ship, rand),
    "death_plan": lambda ship, sub, rand: (12.5, rand),
    "death_begin_plan": lambda ship, sub, rand: (ship, 12.5, rand),
    "death_roll_blast_scale": lambda ship, sub, rand: (rand,),
    # visible_damage's hole scale (fix round 1, concern 4).
    "death_hole_scale": lambda ship, sub, rand: (2.0,),
}


def _death_readback(ship, rand, events):
    return (_h.death_entries(), _h.dq_vd_rows(), _h.dq_ib_rows(),
            list(rand.calls), list(events), ship.IsDying(), ship.IsDead(),
            ship.GetContainingSet(), ship.GetHull().GetCondition(),
            _h.rng_state(), _h.presrng_state(), _h.death_hole_scale())


@pytest.mark.parametrize("name", sorted(DEATH_WRITERS))
def test_the_death_doors_refuse_off_main(monkeypatch, doomed, name):
    ship, sub, events = doomed
    rand = _script([0, 1, 3])
    args = DEATH_WRITERS[name](ship, sub, rand)
    _refused(monkeypatch, name, args,
             lambda: _death_readback(ship, rand, events))
    getattr(_h, name)(*args)                          # main: it runs


def test_the_final_barrage_body_refuses_off_main(monkeypatch, doomed):
    """The observer's body (fire_final_body: no module name) is a door."""
    ship, _sub, events = doomed
    bodies = []
    _h.death_set_final_observer(lambda s, body: bodies.append(body))
    _h.death_fire_final(ship)
    _h.death_set_final_observer(None)
    (body,) = bodies
    rand = _script([0])
    before = _death_readback(ship, rand, events)
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match="fire_final_body.*main thread"):
            body(ship)
    assert _death_readback(ship, rand, events) == before
    body(ship)                                        # main: it runs


def test_add_object_damage_volume_refuses_off_main(monkeypatch, doomed):
    """The SDK's wreck scripts run on the main thread: refused (not
    queued), naming the class and the method."""
    ship, _sub, _events = doomed
    before = _h.dq_vd_rows()
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError,
                           match="AddObjectDamageVolume.*main thread"):
            ship.AddObjectDamageVolume(1.0, 0.0, 0.0, 0.5, 300.0)
    assert _h.dq_vd_rows() == before
    ship.AddObjectDamageVolume(1.0, 0.0, 0.0, 0.5, 300.0)
    assert [r["kind"] for r in _h.dq_vd_rows()] == ["body"]


# ── the death walk (death_walk.cc) ─────────────────────────────────────────

WALK_WRITERS = {
    "death_begin": lambda ship: (ship, 5.0, [0.0], None),
    "death_advance": lambda ship: (0.1,),
    "death_forget": lambda ship: (ship,),
    "death_reset": lambda ship: (),
    "death_mark_dead": lambda ship: (ship,),
    "death_clear_locks": lambda ship: (ship,),
}


@pytest.mark.parametrize("name", sorted(WALK_WRITERS))
def test_the_death_walk_refuses_off_main(monkeypatch, doomed, name):
    ship, _sub, _events = doomed
    other = _real_ship()[0]
    _h.death_begin(other, 5.0, [0.0, 1.0], None)     # an entry to keep
    _refused(monkeypatch, name, WALK_WRITERS[name](ship),
             lambda: (_h.death_entries(), ship.IsDead(), other.IsDead()))
    getattr(_h, name)(*WALK_WRITERS[name](ship))      # main: it runs


# ── HIT_PRESENT and its door, the effect drain (hit_present.cc,
#    effect_drain.cc; OD-T3) ─────────────────────────────────────────────────

HIT_PRESENT_WRITERS = (
    "hull_wear_drain", "hull_wear_reset", "hit_present_reset_audio",
    "hit_present_reset_decals", "hit_present_reset_smoke",
)


def _hit_present_readback():
    return (_h.hull_wear_pending(), _h.hit_present_throttles())


@pytest.mark.parametrize("name", HIT_PRESENT_WRITERS)
def test_hit_present_doors_refuse_off_main(monkeypatch, name):
    """Seeded (review m3): one pending phaser wear and the hit's throttle
    stamps, so a write before the check moves the readback."""
    from engine.appc import hit_feedback
    from tests.helpers import game_clock, part_check
    from tests.unit.test_hit_present_native import _deliver, _hit, _world
    with _world(monkeypatch) as w:
        part_check.after_wear(monkeypatch, lambda ship, iid: None)
        monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a: None)
        game_clock.set_time(1.0)
        _deliver(_hit(w, "F", "hull", "phaser"))      # stamped, sent
        game_clock.set_time(1.05)
        _deliver(_hit(w, "F", "hull", "phaser"))      # held: pending
        pending, throttles = _hit_present_readback()
        assert len(pending) == 1
        assert all(throttles[k] for k in ("audio", "decal", "smoke"))
        args = (5.0,) if name == "hull_wear_drain" else ()
        _refused(monkeypatch, name, args, _hit_present_readback)
        getattr(_h, name)(*args)                      # main: it runs


def test_hit_present_install_refuses_off_main(monkeypatch):
    """The install (hit_feedback at import) is a write of the callouts and
    constants: refused before its codes are checked; the module's own
    install runs on main."""
    from engine.appc import hit_feedback
    calls = []
    real = _h.hit_present_install

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError,
                           match="hit_present_install.*main thread"):
            _h.hit_present_install((), {}, (), (), None, None, ())
    monkeypatch.setattr(_h, "hit_present_install", spy)
    hit_feedback._install_native()                    # main: it runs
    assert calls == [1]


def test_the_effect_drain_refuses_off_main(monkeypatch):
    """HIT_PRESENT's door (OD-T3): the drain refuses before it takes a batch,
    so no delivery runs on the thread; the entry is delivered once main is
    back."""
    from engine.appc import effect_queue as eq
    from tests.helpers.hit_present_spy import stub_every_delivery
    ship, _sensor = _real_ship()
    delivered = []
    eq.reset()
    try:
        with monkeypatch.context() as mp:
            stub_every_delivery(
                mp, lambda kind, ops: delivered.append(eq.KIND_NAMES[kind]))
            _h.combat_effect_post(eq.SPLASH, ship)

            def readback():
                return (list(delivered), _h.effect_drain_state(),
                        eq.counts(), _hit_present_readback())
            before = readback()
            for flush, entry in ((eq.flush, "effect_drain"),
                                 (eq.boundary, "effect_boundary")):
                with monkeypatch.context() as off_mp:
                    main_thread.off_main(off_mp)
                    with pytest.raises(RuntimeError,
                                       match=entry + ".*main thread"):
                        flush()
                assert readback() == before, flush
            eq.flush()                                # main: delivered
            assert delivered == ["SPLASH"]
    finally:
        eq.reset()


def test_effect_deliver_now_refuses_off_main(monkeypatch):
    """The drain is not HIT_PRESENT's only way in (review m1): the direct
    delivery refuses first too, any kind."""
    from engine.appc import effect_queue as eq
    from tests.helpers.hit_present_spy import stub_every_delivery
    ship, _sensor = _real_ship()
    delivered = []
    with monkeypatch.context() as mp:
        stub_every_delivery(
            mp, lambda kind, ops: delivered.append(eq.KIND_NAMES[kind]))
        for kind in (eq.SPLASH, eq.HIT_PRESENT):
            with monkeypatch.context() as off_mp:
                main_thread.off_main(off_mp)
                with pytest.raises(RuntimeError,
                                   match="effect_deliver_now.*main thread"):
                    _h.effect_deliver_now(kind, ship)
        assert delivered == []
        _h.effect_deliver_now(eq.SPLASH, ship)        # main: delivered
        assert delivered == ["SPLASH"]


def test_the_boundary_refuses_off_main_while_deferring(monkeypatch):
    """The thread before `deferring()` is read (concern 6)."""
    from engine.appc import effect_queue as eq
    eq.reset()
    epoch = _h.effect_scope_enter()
    try:
        assert eq.deferring()
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            with pytest.raises(RuntimeError,
                               match="effect_boundary.*main thread"):
                eq.boundary()
            with pytest.raises(RuntimeError,
                               match="effect_session_ended.*main thread"):
                eq.session_ended()
    finally:
        _h.effect_scope_exit(epoch)
        eq.reset()


EFFECT_WRITERS = {
    "effect_scope_enter": lambda e: (),
    "effect_scope_exit": lambda e: (e,),
    "effect_session_enter": lambda e: (),
    "effect_session_exit": lambda e: (e,),
    "effect_reset": lambda e: (),
}


@pytest.mark.parametrize("name", sorted(EFFECT_WRITERS))
def test_the_drain_scopes_sessions_and_reset_refuse_off_main(
        monkeypatch, name):
    """Review m2: an off-main scope or session would make the main
    thread's flush defer; a reset drops what is held."""
    from engine.appc import effect_queue as eq
    ship, _sensor = _real_ship()
    eq.reset()
    scope = _h.effect_scope_enter()
    session = _h.effect_session_enter()
    try:
        _h.combat_effect_post(eq.SPLASH, ship)
        epoch = scope if name == "effect_scope_exit" else session
        args = EFFECT_WRITERS[name](epoch)
        _refused(monkeypatch, name, args,
                 lambda: (_h.effect_drain_state(), eq.counts(),
                          eq.deferring()))
        getattr(_h, name)(*args)                      # main: it runs
    finally:
        eq.reset()


@pytest.mark.parametrize("name", ["effect_drain_install",
                                  "aitree_builder_install"])
def test_the_import_installs_refuse_off_main(monkeypatch, name):
    """Review m2: each replaces the module (or globals) its C body reads;
    off the main thread the junk is refused, and the real one still
    works (a delivery, a builder activation).

    Whatever happens, the import's own install is made again at the end: a
    refusal that stopped refusing must fail THIS test, not leave junk
    installed for every test after it."""
    from engine.appc import effect_queue as eq
    junk = {} if name != "effect_drain_install" else object()
    try:
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            with pytest.raises(RuntimeError) as e:
                getattr(_h, name)(junk)
        assert str(e.value).startswith(name + ":"), e.value
        ship, _sensor = _real_ship()
        eq.reset()
        _h.combat_effect_post(eq.SPLASH, ship)
        seen = []
        with monkeypatch.context() as mp:
            from tests.helpers.hit_present_spy import stub_every_delivery
            stub_every_delivery(
                mp, lambda kind, ops: seen.append(eq.KIND_NAMES[kind]))
            eq.flush()
        assert seen == ["SPLASH"]
        _activation_runs(monkeypatch)
    finally:
        getattr(_h, name)(_real_install(name))
        eq.reset()


def _real_install(name):
    """What the engine's import hands each install (effect_queue.py,
    ai_driver.py)."""
    import sys
    from engine.appc import ai_driver
    return {"effect_drain_install": sys.modules["engine.appc.effect_queue"],
            "aitree_builder_install": vars(ai_driver)}[name]


def _activation_runs(monkeypatch):
    import sys
    import types
    from engine.appc.ai import BuilderAI_Create, PlainAI_Create
    from engine.appc.ships import ShipClass
    from tests.helpers import ai_fields
    calls = []

    def BuilderCreate1(pShip):
        calls.append(1)
        return PlainAI_Create(pShip, "A")
    mod = types.ModuleType("_ab2_builder_ok")
    mod.BuilderCreate1 = BuilderCreate1
    monkeypatch.setitem(sys.modules, "_ab2_builder_ok", mod)
    builder = BuilderAI_Create(ShipClass(), "R", "_ab2_builder_ok")
    builder.AddAIBlock("A", "BuilderCreate1")
    _h.aitree_activate_builder(builder)
    assert calls == [1]
    assert ai_fields.attr(builder, "_activated") is True


# ── the particle records (particle_records.cc) ─────────────────────────────

def _controller(spark=False, plume=False):
    from engine.appc import particles
    c = (particles.SparkParticleController() if spark
         else particles.ExplosionPlumeController() if plume
         else particles.AnimTSParticleController())
    c.SetEffectLifeTime(5.0)
    c.AddColorKey(0.0, 1.0, 1.0, 1.0)
    return c


def _record_readback(c):
    r = c._prec
    return (r.color_keys, r.alpha_keys, r.size_keys, r.emit_velocity,
            r.angle_variance, r.emit_life, r.emit_life_variance,
            r.emit_frequency, r.effect_life_time, r.inherit,
            r.draw_old_to_new, r.texture_path, r.emit_pos, r.emit_dir,
            r.pivot, r.emit_radius, r.damping, r.tail_length, r.rv_cone,
            r.rv_speed, r.blend_mode, r.atlas_cols, r.atlas_rows,
            r.stop_age, c.__dict__.get("_emit_from"),
            c.__dict__.get("_attach_node"), _h.particles_rows())


PARTICLE_METHODS = {
    "AddColorKey": (0.5, 0.2, 0.3, 0.4),
    "AddAlphaKey": (0.5, 0.2),
    "AddSizeKey": (0.5, 0.2),
    "SetEmitVelocity": (3.0,),
    "SetAngleVariance": (3.0,),
    "SetEmitLife": (3.0,),
    "SetEmitLifeVariance": (3.0,),
    "SetEmitFrequency": (3.0,),
    "SetEffectLifeTime": (3.0,),
    "SetEmitRadius": (3.0,),
    "SetDamping": (3.0,),
    "SetTailLength": (3.0,),
    "SetInheritsVelocity": (1,),
    "SetDrawOldToNew": (1,),
    "SetTextureCells": (2, 2),
    "SetEmitFromObject": ((1.0, 2.0, 3.0),),
    "AttachEffect": (None,),
    "SetEmitPositionAndDirection": ((1.0, 2.0, 3.0), (0.0, 1.0, 0.0)),
    "SetUpRandomVelocity": (30.0, 2.0),
    "SetTargetAlphaBlendModes": (0, 7),
    "stop_emitting": (),
}


@pytest.mark.parametrize("name", sorted(PARTICLE_METHODS))
def test_particle_record_methods_refuse_off_main(monkeypatch, name):
    c = _controller(spark=name in ("SetDamping", "SetTailLength"),
                    plume=name == "SetUpRandomVelocity")
    args = PARTICLE_METHODS[name]
    before = _record_readback(c)
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match=name + ".*main thread"):
            getattr(c, name)(*args)
    assert _record_readback(c) == before
    getattr(c, name)(*args)                           # main: it runs


PARTICLE_FIELDS = {
    "emit_velocity": 9.0, "inherit": 1.0, "draw_old_to_new": 1,
    "emit_pos": (1.0, 2.0, 3.0), "color_keys": [(0.1, 0.2, 0.3, 0.4)],
    "alpha_keys": [(0.1, 0.2)], "size_keys": [(0.1, 0.2)],
    "texture_path": "x.tga", "pivot": (0.25, 0.75),
}


@pytest.mark.parametrize("field", sorted(PARTICLE_FIELDS))
def test_particle_record_setters_refuse_off_main(monkeypatch, field):
    """OD-T6: inside the setter templates, before the delete check and the
    value's conversion."""
    c = _controller()
    before = _record_readback(c)
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError, match=field + ".*main thread"):
            setattr(c._prec, field, PARTICLE_FIELDS[field])
        with pytest.raises(RuntimeError, match=field + ".*main thread"):
            delattr(c._prec, field)                   # the thread first
    assert _record_readback(c) == before
    setattr(c._prec, field, PARTICLE_FIELDS[field])   # main: it runs


PARTICLE_MODULE = ("particles_register", "particles_deregister",
                   "particles_advance", "particles_reset", "particle_record")


@pytest.mark.parametrize("name", PARTICLE_MODULE)
def test_particle_registry_refuses_off_main(monkeypatch, name):
    from engine.appc import particles
    kept = _controller()
    other = _controller()
    particles.register(kept)
    try:
        args = {"particles_register": (other,),
                "particles_deregister": (kept,),
                "particles_advance": (0.5,),
                "particles_reset": (),
                "particle_record": ()}[name]
        _refused(monkeypatch, name, args,
                 lambda: (_h.particles_rows(), _record_readback(kept),
                          _h.presrng_state()))
        getattr(_h, name)(*args)                      # main: it runs
    finally:
        particles.reset()


def test_the_particle_feed_refuses_off_main(monkeypatch):
    """Review I1: the feed replaces the renderer's emitter list (the sink),
    so it is a write: off the main thread the drawn list stays."""
    from engine.appc import particles as P
    from tests.helpers.viewed_set import release_viewed_set, viewed_set
    P.reset()
    try:
        pset = viewed_set()

        def start():
            c = _controller()
            c.SetEmitFromObject(_point(-1.0, -2.0, -3.0))
            c.SetEmitPositionAndDirection(_point(0.5, 0.25, 0.0),
                                          _point(0.0, 0.0, 1.0))
            c.AttachEffect(pset.GetEffectRoot())
            P.EffectAction_Create(c).Start()
        start()
        ctx = _h.test_feed_ctx()
        _h.particles_feed(ctx)
        assert len(_h.particle_emitters_debug()) == 1
        start()                                       # a second emitter
        _refused(monkeypatch, "particles_feed", (ctx,),
                 lambda: len(_h.particle_emitters_debug()))
        _h.particles_feed(ctx)                        # main: it runs
        assert len(_h.particle_emitters_debug()) == 2
    finally:
        P.reset()
        release_viewed_set()


# ── debris chunks (debris_chunks.cc; tracks23 I3) ──────────────────────────

def _chunk():
    from tests.unit.test_debris_chunk import _spawn
    from engine.appc import debris_chunk as dc
    return _spawn(dc)


# The writer -> the entry its error names (review m4).
CHUNK_WRITERS = {
    "chunks_tick": (lambda c: _h.chunks_tick(0.1), "chunks_tick"),
    "chunk_set": (lambda c: _h.chunk_set(c, "loc", (1.0, 2.0, 3.0)),
                  "chunk_set"),
    "SetTranslateXYZ": (lambda c: c.SetTranslateXYZ(1.0, 2.0, 3.0),
                        "DebrisChunk.SetTranslateXYZ"),
    "object_set_containing_set": (
        lambda c: _h.object_set_containing_set(c, None),
        "DebrisChunk containing set"),
}


@pytest.mark.parametrize("name", sorted(CHUNK_WRITERS))
def test_chunk_writers_refuse_off_main_outside_a_compute(monkeypatch, name):
    """No compute held (tracks23 I3: the compute check alone let these
    through off the main thread)."""
    from tests.helpers.viewed_set import release_viewed_set
    _h.chunks_clear(True)
    try:
        c = _chunk()
        before = (_h.chunk_row(c), _h.chunks_live(), c.__dict__.get("_cset"))
        call, entry = CHUNK_WRITERS[name]
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            with pytest.raises(RuntimeError,
                               match=entry + ".*main thread"):
                call(c)
        assert (_h.chunk_row(c), _h.chunks_live(),
                c.__dict__.get("_cset")) == before
        call(c)                                       # main: it runs
    finally:
        _h.chunks_clear(True)
        release_viewed_set()


def test_chunk_spawn_refuses_off_main(monkeypatch):
    from engine.appc import debris_chunk as dc
    from tests.helpers.viewed_set import release_viewed_set, viewed_set
    from tests.unit.test_debris_chunk import _parent
    _h.chunks_clear(True)
    try:
        viewed_set()                                  # sets are main-only
        iid, parent = _h.create_instance(0), _parent()
        before = _h.rng_state()
        with monkeypatch.context() as mp:
            main_thread.off_main(mp)
            # The thread first (T20 slice 20-R1): refused before the parent
            # is read or the tumble drawn.
            with pytest.raises(RuntimeError,
                               match="debris_chunk.spawn.*main thread"):
                dc.spawn(iid, parent, 200, (2.0, 0.0, 0.0), 0.5,
                         parent_mass=120.0, parent_occupied_cells=1000)
        assert _h.chunks_live() == []
        assert dc.live() == []
        assert _h.rng_state() == before               # nothing drawn
        _chunk()                                      # main: it runs
        assert len(_h.chunks_live()) == 1
    finally:
        _h.chunks_clear(True)
        release_viewed_set()


# ── the BuilderAI activation (ai_mutators.cc; tracks56 M-5) ────────────────

def test_activate_builder_refuses_off_main_before_any_builder_runs(
        monkeypatch):
    import sys
    import types
    from engine.appc.ai import BuilderAI_Create, PlainAI_Create
    from engine.appc.ships import ShipClass
    from tests.helpers import ai_fields
    calls = []

    def BuilderCreate1(pShip):
        calls.append(1)
        return PlainAI_Create(pShip, "A")
    mod = types.ModuleType("_ab2_builder")
    mod.BuilderCreate1 = BuilderCreate1
    monkeypatch.setitem(sys.modules, "_ab2_builder", mod)
    builder = BuilderAI_Create(ShipClass(), "R", "_ab2_builder")
    builder.AddAIBlock("A", "BuilderCreate1")
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError,
                           match=r"aitree_activate_builder: off the main "
                                 r"thread \(the main thread\); "
                                 r"nothing was run"):
            _h.aitree_activate_builder(builder)
    assert calls == []
    assert ai_fields.attr(builder, "_activation_failed") is False
    assert ai_fields.attr(builder, "_activated") is False
    _h.aitree_activate_builder(builder)               # main: it runs
    assert calls == [1]
    assert ai_fields.attr(builder, "_activated") is True
