"""The kernels compute with the GIL released while another Python thread
churns: nothing it does reaches the fight (kernels off the lock, Task 3; spec
docs/superpowers/specs/2026-11-03-kernels-off-the-lock-design.md goal 4,
plan Review Focus 5).

The 64-ship combat_stress fight, switch on, driven the host's way with the
K1 differential's seeded op stream (tests/integration/
tests/helpers/k1_fight.py's _Scene), is fought twice from fresh loads
with the same seeds:

- the reference, alone;
- the stressed arm, with a churn thread. Each tick the main loop wakes it
  (an Event), lets it run through the tick's ops, weapons and combat, then
  halts it and waits for it (two more) before the tick boundary, so its
  work is bounded and lands inside the tick. Its batch makes cyclic garbage
  with __del__ methods and weakref finalizers and collects it (cyclic GC on
  the churn thread, which also collects the fight's own garbage there:
  mirror-row and transform-slot finalizers off the main thread), and makes
  cyclic "pushers" whose __del__ makes a write that is QUEUED off the
  main thread (THE OFF-MAIN QUEUE, native/src/host/offmain_queue.h):
  SetCollisionsOn and EnableCollisionsWith (collision_state) of a bystander
  object (made in both arms, in no set), two of the writes with a real
  off-main caller (Ruling T20-3 F-5). Both are idempotent, from whichever
  thread collects the pusher. (Until T20 slice 20-G1 the pushers wrote
  owned DESCRIPTOR fields; then `push_set_frame` / `push_globals`, until
  20-F1 made every push with no real off-main caller REFUSE there. Every
  record member's C writer refuses off the main thread too: the family
  pushers below.) A pusher whose write raises is recorded (`failed`) and
  fails the test: a __del__ swallows its error.
  The switch interval is shortened so the thread takes the GIL
  at every compute release, and the GIL probe (host_bindings_shared.h GilProbe)
  holds the tick's first compute call until the thread has stepped: it
  provably runs Python while a kernel computes with the GIL released.

Compared:
- per tick, the K1 differential's record (every weapon system and bank,
  every ship's hull and shields, every torpedo in flight; floats by
  .hex()), the ordered event log with each hit's payload, the queued
  weapon events, every apply_hit in order and the presentation per tick;
- the pushes the churn's pushers made OFF the main thread are exactly the
  ones the drains applied for them, by label, in order and in the tick they
  were made (an off-main push is queued and re-run at the drain, so the
  labels, not values, are the queue's evidence). A pusher collected on the
  main thread pushes directly and is not queued.

The pushers are idempotent, so the state comparison alone could not see a
race on them. The RATE WRITES can (final review I1): every RATE_EVERY ticks
the churn thread, while K0's first compute call of the tick is held with the
GIL released, tries to write a DIFFERENT `_recharge_rate` into a charging
phaser bank (a field K0 reads), then steps the probe so K0 computes. The
rate is the weapon record's since C runtime phase 2 Task 11c (no Owned*
descriptor queues it for the drain any more): the off-main write is REFUSED
(RuntimeError, nothing written). The reference arm writes nothing. So the
two arms fight the same fight, and a write that reached the mirror during
compute would charge that bank at the new rate: the per-tick record (every
bank's charge level) differs. The mirror is also read before and after the
tick's drain: the old rate both times, and the writing thread reads it.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import random
import sys
import threading
import time
import weakref

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine import host_loop
from engine.appc import collision_state
from engine.appc import combat
from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc import sensor_contacts
from engine.appc import weapon_subsystems as ws
from engine.appc.objects import ObjectClass
from engine.appc.ship_iter import iter_ships
from engine.core import ids
from engine.core import loop as game_loop
from engine.core.loop import TICK_DELTA
from tests.helpers import bc_assets, effect_split
from tests.helpers.driver_hooks import hook as _driver_hook
from tests.helpers.k3_fight import compare_calls
from tests.helpers import k1_fight as k1d
from tests.helpers.attr_view import AttrView

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_gil_probe_arm"),
    reason="native combat bindings (GIL probe) not built")

SHIPS = "64"
TICKS = 600
# Headless ships have radius 0, so no torpedo could touch one (the K3
# differential's note): a nominal hull, so K3 hits land and apply_hits runs.
RADIUS = 4.0
# The churn thread's work per tick: until halted, at most MAX_BATCH.
MAX_BATCH = 20000       # iterations
PUSH_EVERY = 25         # a pusher every this many iterations
COLLECT_EVERY = 100     # a gen-0 collection every this many
HOLD_MS = 2000.0        # the held compute call's wait for a step, at most
WAIT_S = 60.0           # the main loop's wait for a batch, at most
SWITCH_S = 1e-4         # the stressed arm's switch interval
SPARES = 2              # spare Object rows dropped as garbage each tick
RATE_EVERY = 25         # a rate write every this many ticks (I1)
# The pushers' writes: the bystander object's collision flag and its pair
# with one peer id. Both are production queued writes (the C collision
# doors, collision_doors.h: a real off-main caller's typed records, T20 slice
# 20-J), idempotent here. Their labels are what the drain's apply observer
# sees; the peer id of the bystander's pair is no object's.
PUSHER_FIELDS = ("SetCollisionsOn", "EnableCollisionsWith")
PUSHER_PEER_ID = 987654321
# The family pushers' C setters (refused off the main thread), and the hull
# box the player carries in both arms (the third setter's value).
FAMILY_METHODS = ("SetRadius", "SetScale", "_set_shield_hull_box")
HULL_BOX = ((0.0, 0.25, 0.0), (1.5, 3.0, 0.75))

_MAIN = threading.main_thread().ident


@pytest.fixture(autouse=True)
def _needs_assets_and_hermetic_mods(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    yield
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    # The churned arm runs with the cyclic collector off, so ~1 GB of its
    # cyclic garbage reaches the oldest generation and outlives the test:
    # the next test then stacks its own working set on top of it (the full
    # suite's RSS peak). Collect it here, before the reset, so the frees its
    # finalizers queue are cleared with this test's mirror, not a later one.
    gc.collect()
    nc.reset()


class _Node:
    """Cyclic garbage with a finalizer."""

    def __init__(self, churn):
        self.churn = churn
        self.peer = None
        self.payload = [churn.made] * 8

    def __del__(self):
        self.churn.deleted += 1


class _Pusher:
    """Cyclic garbage whose __del__ makes a queued write from the collecting
    thread: the bystander object's collision flag, or its pair with one
    peer id. Off the main thread the write is queued
    (a typed record of THE OFF-MAIN QUEUE: collision_doors.h) and the drain
    applies it; on the main
    thread it runs at once. An error is recorded, never
    lost in the __del__ (a pusher of a deleted field died silently once:
    T20 slice 20-M1's review)."""

    def __init__(self, churn, field):
        self.churn = churn
        self.field = field
        self.me = self

    def __del__(self):
        c = self.churn
        try:
            if self.field == "SetCollisionsOn":
                collision_state.set_collisions_on(c.bystander, 1)
            else:
                collision_state.set_collision_with(
                    c.bystander, PUSHER_PEER_ID, 1)
        except BaseException as e:
            c.failed.append((c.tick, self.field, repr(e)))
            return
        c.issued.append((c.tick, self.field,
                         threading.get_ident() != _MAIN))


class _FamilyPusher:
    """Cyclic garbage whose __del__ writes a live ship's radius, scale or
    cached shield hull box back to itself through its C setter (SetRadius /
    SetScale / _set_shield_hull_box). Those are native record members (the
    ObjectClass family's since C runtime phase 2 Task 8; the hull box, once
    an owned field these tests' `_Pusher`s queued, since T20 slice 20-M2,
    Ruling T20-3): off the main thread the write is REFUSED, every time,
    with nothing written (THE MAIN-THREAD RULE, objects_native.h; Task 8
    fix round 1), never queued. So these cannot be `_Pusher`s, whose
    contract is the queue's; this records, per push, whether it raised the
    refusal. The value is READ on the collecting thread first (off the
    lock: a record read has no thread check)."""

    def __init__(self, churn, method):
        self.churn = churn
        self.method = method
        self.me = self

    def __del__(self):
        c, ship = self.churn, self.churn.ship
        try:
            if self.method == "_set_shield_hull_box":
                value = _h.ship_shield_hull_box(ship)
                if value != HULL_BOX:
                    c.failed.append((c.tick, self.method, repr(value)))
            else:
                value = (ship.GetRadius if self.method == "SetRadius"
                         else ship.GetScale)()
        except BaseException as e:
            c.failed.append((c.tick, self.method, repr(e)))
            return
        try:
            getattr(ship, self.method)(value)
            raised = None
        except RuntimeError as e:
            raised = str(e)
        c.refused.append((c.tick, self.method,
                          threading.get_ident() != _MAIN, raised))


class _Churn(threading.Thread):
    def __init__(self, ship, bystander):
        super().__init__(name="off-lock-churn", daemon=True)
        self.ship = ship
        # The pushers' bystander object (its collision state is the write).
        self.bystander = bystander
        assert bystander is not None and handle_of(bystander) is not None
        self.go = threading.Event()
        self.halt = threading.Event()
        self.done = threading.Event()
        self.quit = False
        self.error = None
        self.tick = 0
        self.made = self.deleted = self.finalized = 0
        self.issued = []        # (tick, field, off_main) per pusher __del__
        self.failed = []        # (tick, field, error) per pusher that raised
        # (tick, method, off_main, refusal or None) per family pusher __del__
        self.refused = []
        # The tick's rate write (I1): set by the main thread as K0's first
        # compute call starts (k0_entered), made by batch() before its first
        # step, which is what lets the held call compute.
        self.rate_tick = False
        self.rate_write = None          # (bank, new rate)
        self.rate_seen = None           # the writer's own read after it
        self.rate_refusals = []         # each refused rate write's message
        self.k0_entered = threading.Event()
        self.rate_written = threading.Event()

    def _finalized(self):
        self.finalized += 1

    def run(self):
        while True:
            self.go.wait()
            self.go.clear()
            if self.quit:
                self.done.set()
                return
            try:
                # Automatic collection only inside the batch: one this
                # thread's allocations triggered after the batch (signalling
                # done, waiting for go) could collect a pusher past the
                # tick's last drain, and its push would drain the tick after
                # it was labelled (final review M8). The batch's own last
                # collection runs with it already disabled.
                gc.enable()
                self.batch()
            except BaseException as e:      # reported by the main thread
                self.error = e
            finally:
                gc.disable()
                self.done.set()

    def batch(self):
        step = _h.combat_gil_probe_step
        # Two writes nothing in the player's fight depends on: the
        # bystander object's collision flag and one pair of its.
        # (Every FIELD these pushers once wrote is a native record member
        # now, refused off the main thread: the family pushers' contract.)
        fields = PUSHER_FIELDS
        if self.rate_tick:
            # K0 is held in compute, GIL released, until this thread steps.
            assert self.k0_entered.wait(WAIT_S), "K0 never started"
            bank, rate = self.rate_write
            try:
                _sm.put(bank, _recharge_rate=rate)      # off the main thread
            except RuntimeError as e:   # the record's: refused, nothing written
                self.rate_refusals.append(str(e))
            self.rate_seen = _sm.get(bank, '_recharge_rate')
            self.rate_written.set()
        i = 0
        while i < MAX_BATCH and not self.halt.is_set():
            step()
            a, b = _Node(self), _Node(self)
            a.peer, b.peer = b, a
            weakref.finalize(a, self._finalized)
            self.made += 2
            if i % PUSH_EVERY == 0:
                _Pusher(self, fields[(i // PUSH_EVERY) % 2])
                _FamilyPusher(self, FAMILY_METHODS[
                    (i // PUSH_EVERY) % len(FAMILY_METHODS)])
            del a, b
            if i % COLLECT_EVERY == COLLECT_EVERY - 1:
                gc.collect(0)
            i += 1
        gc.disable()
        gc.collect(1)


def _rate_bank(scene):
    """The tick's rate write (I1): a registered phaser bank charging with
    room for a whole tick at its rate (so halving the rate changes its
    charge), from a start that walks the bank list; (bank, new rate, old
    rate), or None. Both arms are the same fight here, so pick alike."""
    banks = [w for w in scene.emitters if isinstance(w, ws.PhaserBank)]
    start = (scene.tick // RATE_EVERY) % len(banks)
    for w in banks[start:] + banks[:start]:
        d = AttrView(w)
        rate = d.get("_recharge_rate", 0.0)
        if (handle_of(w) is not None and rate > 0.0
                and d["_max_charge"] - d["_charge_level"] > rate * TICK_DELTA):
            return w, rate * 0.5, rate
    return None


def _arm(monkeypatch, churn):
    """One fresh fight, fought TICKS ticks; `churn` True runs the churn
    thread. Returns the scene, with the drained pushers' labels and the
    churn's tallies."""
    with monkeypatch.context() as mp:
        apply_hit = combat.apply_hit
        scene = k1d._Scene(mp, k1d.ON, ships=SHIPS)
        # The scene spies on combat.apply_hit, which hands every hit to
        # Python (a patched damage path): unpatched, the kernels apply
        # damage natively, inside compute. The per-tick record holds every
        # ship's hull and shields, and the event log every hit's payload.
        mp.setattr(combat, "apply_hit", apply_hit)
        for s in scene.ships:
            s.SetRadius(RADIUS)
        scene.player._set_shield_hull_box(HULL_BOX)
        # The pushers' bystander object, made in both arms (in no set: it
        # takes no part in the fight).
        scene.bystander = ObjectClass()
        assert handle_of(scene.bystander) is not None
        # The drains' applications of the pushers' queued pushes, in order.
        # An off-main door call is a typed record of THE OFF-MAIN QUEUE
        # (T20 slice 20-J: no Python runs at its apply), applied by the
        # drain on the main thread: seen through the queue's TEST-ONLY
        # apply observer, (label, owner, landed) per applied record; a
        # record its applier dropped as superseded (a later main-thread
        # write to the same key) is landed False (fix round 1, reviews X
        # M-2 / Y m-5): recorded apart, and checked against the issues.
        # Only the pushers' two writes are recorded: the bystander object's
        # (which nothing else in this fight writes: the reference arm
        # records none).
        scene.drained = []

        def apply_observer(label, owner, landed):
            if (threading.get_ident() == _MAIN and label in PUSHER_FIELDS
                    and owner is scene.bystander):
                scene.drained.append((scene.tick, label, bool(landed)))
        _h.offmain_set_apply_observer(apply_observer)
        # Frees recorded off the main thread (the fight's own row tokens,
        # freed by a collection the churn thread made): the native record's
        # own off-main count (Stage 7e: a token's dealloc runs no Python, so
        # there is nothing to spy on), read as a delta after the run.
        free_base = _h.combat_row_free_counts()
        off_main_base = free_base["recorded_off_main"]
        # Where frees are APPLIED: only a drain, on the main thread. THE
        # DRAIN is C (combat_drain.h; T20 slice 20-F2): its own counts, by
        # the thread that applied each entry, read as deltas after the run.

        worker = None
        # The rate writes (I1). K0's first compute call of a rate tick: the
        # stressed arm holds it and lets the churn thread write; then the
        # write is due at the first drain that applies (nc.drain's rule).
        scene.rate_tick = scene.k0_seen = False
        scene.injected_frees = 0        # the rate checks' empty frees
        scene.rate_due = None           # (bank, new rate, old rate)
        scene.rate_checks = []
        scene.rate_late = 0

        def k0_next_spy(_orig=_h.combat_k0_next):
            if not scene.rate_tick or scene.k0_seen:
                return _orig()
            scene.k0_seen = True
            pick = _rate_bank(scene)
            if worker is not None:
                worker.rate_write = None if pick is None else pick[:2]
                _h.combat_gil_probe_hold(1, HOLD_MS)
                worker.k0_entered.set()
            rec = _orig()
            if pick is not None:
                if worker is not None and not worker.rate_written.is_set():
                    scene.rate_late += 1
                scene.rate_due = pick
                # A free naming nothing, so the first drain with no session
                # open is an applying one (its "drain.applied" point runs):
                # the drain the check is due at, as when every drain was a
                # Python call. Counted: the applied count's real frees are
                # what is left once these are taken off (fix round 1,
                # review Y I-1).
                nc.defer_free()
                scene.injected_frees += 1
            return rec
        # The K0 driver is C (T20 slice 20-I1a): its next() is seen
        # through the TEST-ONLY "k0.next" hook point.
        _driver_hook(mp, "k0.next", k0_next_spy)
        # The rate check at the first drain that applies after the write
        # (THE DRAIN is C since T20 slice 20-F2, and the K drivers' session
        # starts call it directly): its TEST-ONLY "drain.applied" point (on
        # the main thread, no session open, before the frees) reads the row
        # before; a record it queues, which that same drain applies after
        # its frees (combat_drain.h step 6), reads it after.
        def drain_applied():
            due = scene.rate_due
            if due is None:
                return
            scene.rate_due = None
            bank, rate, old = due
            h = handle_of(bank)
            mirror_before = _h.combat_dump(h)["_recharge_rate"]
            # The record's (Task 11c): the main thread and the writing
            # thread read the row, whose write was refused.
            main_before = _sm.get(bank, '_recharge_rate')
            python_before = (main_before if worker is None
                             else worker.rate_seen)
            tick, label = scene.tick, scene.label(bank)

            def after(o, _arg):
                scene.rate_checks.append((
                    tick, label, old.hex(), rate.hex(),
                    mirror_before.hex(), python_before.hex(),
                    _h.combat_dump(h)["_recharge_rate"].hex(),
                    main_before.hex()))
            _h.offmain_defer_call(bank, after, None, "rate_check")
        _driver_hook(mp, "drain.applied", drain_applied)

        switch = sys.getswitchinterval()
        gc_was_enabled = gc.isenabled()
        if churn:
            worker = _Churn(scene.player, scene.bystander)
            worker.start()
            sys.setswitchinterval(SWITCH_S)
            _h.combat_gil_probe_arm(True)
        rng = random.Random(k1d.SEED)
        t0 = time.perf_counter()
        try:
            while scene.tick < TICKS:
                scene.tick += 1
                scene.rate_tick = scene.tick % RATE_EVERY == 0
                scene.k0_seen = False
                if worker is not None:
                    worker.tick = scene.tick
                    worker.rate_tick = scene.rate_tick
                    worker.rate_write = None
                    worker.rate_seen = None
                    worker.k0_entered.clear()
                    worker.rate_written.clear()
                    worker.halt.clear()
                    worker.done.clear()
                    worker.go.set()
                    if not scene.rate_tick:     # K0's spy holds that one
                        _h.combat_gil_probe_hold(1, HOLD_MS)
                # Spare objects, each with a mirror row and a transform slot,
                # dropped as cyclic garbage in both arms: collected on
                # whichever thread collects next (in the stressed arm,
                # mostly the churn thread, during compute), so their frees
                # are recorded there and wait for a drain.
                for _ in range(SPARES):
                    o = ObjectClass()
                    ids.unregister(o.GetObjID())    # the id registry's hold
                    o._off_lock_cycle = o
                del o
                # The K1 differential's frame (one tick a frame).
                for _ in range(rng.randint(0, 2)):
                    scene.op(rng, k1d.OPS)
                App.g_kTimerManager._time += TICK_DELTA
                game_loop._update_ship_subsystems()
                for _ in range(rng.randint(0, 2)):
                    scene.op(rng, k1d.OPS)
                ships = list(iter_ships())
                with host_loop._combat_effect_scope():
                    host_loop._advance_weapons(ships, TICK_DELTA)
                    host_loop._advance_combat(ships, TICK_DELTA,
                                              player=scene.player,
                                              push_render_data=False)
                if worker is not None:
                    worker.halt.set()
                    assert worker.done.wait(WAIT_S), "churn batch hung"
                    assert worker.error is None, worker.error
                host_loop._combat_tick_boundary()
                assert scene.rate_due is None, scene.tick   # drained
                scene.record()
                if rng.random() < 0.3:
                    scene.op(rng, k1d.OPS)
                sensor_contacts.tick(scene.player,
                                     App.g_kUtopiaModule.GetGameTime())
        finally:
            sys.setswitchinterval(switch)
            _h.combat_gil_probe_arm(False)
            _h.offmain_set_apply_observer(None)
            if worker is not None:
                worker.quit = True
                worker.halt.set()
                worker.go.set()
                worker.join(WAIT_S)
            if gc_was_enabled:
                gc.enable()
        scene.seconds = time.perf_counter() - t0
        free_after = _h.combat_row_free_counts()
        scene.off_main_frees = free_after["recorded_off_main"] - off_main_base
        scene.applied_frees = {
            True: free_after["applied_off_main"] - free_base["applied_off_main"],
            False: free_after["applied_main"] - free_base["applied_main"]}
        assert _h.combat_k1_depth() == 0
        scene.counts = nc.counts()
        scene.effects = effect_queue.counts()
        scene.probe = _h.combat_gil_probe_take()
        scene.churn = worker
        return scene


def _compare(ref, st):
    assert len(ref.log) == len(st.log)
    for tick, (a, b) in enumerate(zip(ref.log, st.log), start=1):
        assert len(a) == len(b), tick
        for x, y in zip(a, b):
            assert x == y, "tick %d differs:\n alone   %r\n churned %r" % (
                tick, x, y)
    for i, (x, y) in enumerate(zip(ref.events, st.events)):
        assert x == y, "event %d differs:\n alone   %r\n churned %r" % (
            i, x, y)
    assert len(ref.events) == len(st.events)
    # The scene fires no owned watcher (effect_split.Queued.assert_observed).
    ref.queued.assert_observed(owned=False)
    st.queued.assert_observed(owned=False)
    effect_split.compare(ref.queued, st.queued)
    compare_calls(ref.calls, st.calls)


def test_a_churning_thread_during_compute_changes_nothing(monkeypatch):
    ref = _arm(monkeypatch, churn=False)
    st = _arm(monkeypatch, churn=True)
    c, p = st.churn, st.probe
    print("\noff-lock stress: alone %.1f s, churned %.1f s; churn made %d, "
          "__del__ %d, finalizers %d, pushers %d (%d off the main thread), "
          "fight frees recorded off the main thread %d; rate writes %d; "
          "probe %r"
          % (ref.seconds, st.seconds, c.made, c.deleted, c.finalized,
             len(c.issued), sum(1 for i in c.issued if i[2]),
             st.off_main_frees, len(st.rate_checks), p))
    _compare(ref, st)
    # The rate writes (I1): tried off the main thread while K0 computed
    # (before the step that released the held call) and REFUSED (the
    # weapon record's, C runtime phase 2 Task 11c), so the fights above
    # matched the reference, which writes nothing. The mirror held the old
    # rate before and after the drain, and both threads read it.
    assert st.rate_late == 0
    assert len(st.rate_checks) >= TICKS // RATE_EVERY - 2, st.rate_checks
    assert [r[:4] for r in ref.rate_checks] == \
        [r[:4] for r in st.rate_checks]
    for _t, _bank, old, rate, mirror, python, after, main in (
            ref.rate_checks + st.rate_checks):
        assert (mirror, main, python, after) == (old, old, old, old)
    assert len(c.rate_refusals) == len(st.rate_checks)
    assert all("main thread" in m for m in c.rate_refusals)
    # The fight ran natively, every kernel, and K3's hits landed natively.
    for key in ("k1_records", "k2_native_pulses", "k3_native_hits"):
        assert st.counts[key] > 0, (key, st.counts)
    assert st.effects["failed"] == 0, st.effects
    # The churn thread ran Python while a kernel computed, GIL released:
    # every compute call was released, and steps arrived inside releases.
    # Only the combat kernels K0-K4 (indices 0-4): index 5 is kernel M, the
    # motion step (native motion phase 2), which this fight never runs (it
    # drives no GameLoop tick), so its count is 0.
    assert p["calls"][:4] == p["released"][:4] and all(p["calls"][:5]), p
    assert p["released"][4] == p["calls"][4] > 0, p
    # Index 6 is the subsystem stage's walk (Stage 3d Task 5): this loop
    # runs that stage every tick, released each time, and the churn thread
    # ran Python inside its releases -- the matched fight above is its
    # evidence too.
    assert p["released"][6] == p["calls"][6] > 0, p
    assert p["ran"][6] > 0, p
    assert sum(p["ran"]) >= TICKS, p
    # ... and stepped across the compute call itself (thousands a run; the
    # hold guarantees only the release window).
    assert sum(p["during"]) > 0, p
    # It made garbage, collected it, and its pushers pushed off the main
    # thread: the queue took every one of those, and the drains applied
    # exactly them, in order, in the tick they were made.
    assert c.deleted > 0 and c.finalized > 0
    # Real rows were freed by row tokens the churn thread's collections
    # freed: recorded there, applied at a drain on the main thread, never
    # where recorded.
    assert st.off_main_frees > 0
    # (Less the empty frees the rate checks recorded, applied on the main
    # thread too: only real row and slot frees count here.)
    assert st.applied_frees[False] - st.injected_frees > 0, (
        st.applied_frees, st.injected_frees)
    assert st.applied_frees[True] == 0, st.applied_frees
    assert c.failed == [], c.failed[:5]
    queued = [(t, f) for t, f, off in c.issued if off]
    assert queued, c.issued[:10]
    # Both pushes' pushers ran off the main thread (each queue path).
    assert {f for _t, f in queued} == set(PUSHER_FIELDS), queued[:10]
    # The family's record writes (Task 8 fix round 1): every one made OFF
    # the main thread -- while a kernel computed, released, or not -- was
    # refused, naming the method and the rule; every one the main thread's
    # collections made landed. Both happened, and the ship's radius and
    # scale are what the scene set (nothing written by a refused push).
    off = [r for r in c.refused if r[2]]
    on = [r for r in c.refused if not r[2]]
    assert off, c.refused[:10]
    for _t, method, _off, raised in off:
        assert raised is not None and "ShipClass.%s" % method in raised \
            and "main thread" in raised, (method, raised)
    assert all(r[3] is None for r in on), on[:5]
    # Each of the three setters was refused off the main thread.
    assert {r[1] for r in off} == set(FAMILY_METHODS), off[:10]
    assert c.ship.GetRadius() == RADIUS * c.ship.GetScale()
    assert _h.ship_shield_hull_box(c.ship) == HULL_BOX
    # Every queued write reached the drain, in order, landed or dropped.
    assert [(t, f) for t, f, _l in st.drained] == queued, (
        st.drained[:10], queued[:10])
    # A dropped one was superseded: the main thread wrote the same key
    # after it was issued and BY that record's drain (its tick: a main
    # write after the drain cannot have superseded it; T20 slice 20-Xa,
    # 20-J re-review N-2), the pushers' main-thread collections. Some
    # landed (the carrier counts only those as written).
    order = [(i, f) for i, (_t, f, off) in enumerate(c.issued) if off]
    for (i, f), (drained_at, _f, landed) in zip(order, st.drained):
        if not landed:
            assert any(not off and g == f and t <= drained_at
                       for t, g, off in c.issued[i + 1:]), (i, f)
    assert any(landed for _t, _f, landed in st.drained), st.drained[:10]
    # The reference queued none of its own on that ship.
    assert ref.drained == []
