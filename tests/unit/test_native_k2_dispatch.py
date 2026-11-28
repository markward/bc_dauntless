"""K2 dispatch: the `cb.phasers` step runs through the native beam kernel when
native combat is on (native combat phase 2, Task 5; plan
docs/superpowers/plans/2026-10-31-native-combat-k2-beams.md).

Each scenario runs twice on fresh real ships -- the reference arm (the frozen
oracle's Python loop body, tests/helpers/oracle_k2.py) and the native arm (K2
decides; there is no Python mid-kernel) -- through the whole combat
step (host_loop._advance_combat), and compares after every tick:

- every phaser bank's (`_dwell.hex()`, `_firing`, `_target is None`,
  `_beam_on_countdown`) and every phaser system's held-fire state (what an
  offline stop writes);
- the call log of every StopFiring (bank and system) that runs with a bank
  firing (an idle one is logged writes, round trips Tasks 2-3) and every
  hit's presentation, HIT_PRESENT as hit_feedback.present delivers it at
  the tick boundary in both arms (k3_fight.spy_hits: since Stage 3b a spy
  on combat.apply_hit is not obeyed, and the kernel's pulses never call
  it), in order; and every resting contact's inputs, the arguments the
  deleted hit_feedback.beam_contact took (by .hex(), and the shields_block
  it acted on: the kwarg when given, else its own evaluation), from the
  oracle's rest_contact hook and the native drain's "k2_rest" report
  (k3_fight.spy_rest_contacts; Stage 9+10 Task E1 cut the oracle's rest
  presentation: R11's vectors hold what a rest presents) -- compared per
  tick as a multiset (ruling Q1, spec 2026-11-02 §5: K2 presents resting
  contacts after the step's last record);
- the event log (every AddEvent: type, source, destination, tick, order; a
  weapon hit's damage, point and normal by .hex()).

The native arm must also show that K2 really walked (its record count:
one DONE a session since Stage 3b, no Python mid-kernel; what the mirror
cannot represent is a counted refusal, counts()["k2_refusals"]).
"""
from tests.helpers import sub_members as _sm
from tests.helpers import hit_present_spy
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import math
import sys

import contextlib

import pytest

from tests.helpers import built_as

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native K2 bindings not built")

from engine import host_io  # noqa: E402
from engine import host_loop  # noqa: E402
from engine.appc import articulation  # noqa: E402
from engine.appc import combat  # noqa: E402
from engine.appc import effect_queue  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers.attr_view import AttrView  # noqa: E402
from tests.helpers import (oracle_apply_hit, oracle_k2,  # noqa: E402
                           oracle_k3, oracle_k4)
from tests.helpers import game_clock  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from engine.appc import part_pose  # noqa: E402
from engine.appc import physical_parents  # noqa: E402
from engine.appc import projectiles  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from tests.helpers.beams import in_arc  # the C arc gate
from engine.appc.events import WeaponHitEvent  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.core.tracked_instances import TrackedInstances  # noqa: E402
from tests.helpers.articulation_stage import step_articulation  # noqa: E402
from tests.helpers import presentation_observer  # noqa: E402
from tests.helpers.k3_fight import (  # noqa: E402
    RestRow, ShieldedContact, capture_native_shield_hits, compare_calls,
    contact_row, spy_hits, spy_rest_contacts)
from tests.helpers import art_members
from tests.helpers import event_posts  # noqa: E402
from tests.helpers.driver_hooks import hook as _driver_hook
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402

DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _hx(v):
    """A float or a point by .hex(); None as it is; anything else with its
    type, so True and 1 (or 0 and False) never compare equal."""
    if v is None:
        return None
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, TGPoint3):
        return tuple(float(c).hex() for c in (v.x, v.y, v.z))
    return ("%s" % type(v).__name__, v)


def _k1_stop() -> bool:
    """Whether the StopFiring running now is one a kernel stands in for:
    K1's -- the held-weapon pump's, or a walk's (update_weapons, run_k1),
    since combat fire events Task 3 -- or K2's -- the phaser step's
    (_phaser_step_ship / _phaser_step_bank, run_k2), since Task 4 -- or
    K0's, a bank drained dry in host_loop's weapons step (_advance_weapons),
    since Task 4 too (this World steps weapons with step_every_weapon in
    BOTH arms, so it meets none of those). They log those, a firing bank's
    included, and queue its LOOP_STOP (no Python call natively), so the
    compared call log leaves them to the per-tick record and the queued
    list (a ship K2 hands to Python whole calls them in BOTH arms: left out
    alike)."""
    f = sys._getframe(2)
    while f is not None:
        if f.f_code.co_name in ("_pump_held_weapons", "update_weapons",
                                "run_k1", "_phaser_step_ship",
                                "_phaser_step_bank", "_advance_weapons"):
            return True
        f = f.f_back
    return False


class World:
    """Real ships in one set, a pinned weapon clock, the logs.

    `ships` is ((name, hardpoint, (x, y, z), yaw[, script]), ...). Built the
    same way in both arms, so labels (ship name / subsystem name) line up.
    The spies call the real function; `after_hit` hooks run after each hit's
    presentation (hit_feedback.present, delivered at the tick boundary in
    both arms: a stand-in for a damage pulse's handler, which since Stage
    3b never runs inside the kernel's walk). There is no such hook after a
    beam_contact: a resting contact is presentation only, and K2 presents
    it at the drain after the step's DONE (spec 2026-11-02 §4.3)."""

    def __init__(self, mp, native, ships, tag, instances=None):
        nc.reset()
        nc.configure({})
        assert nc._h.combat_live()
        if not native:
            # The reference arm (Stage 3b): the kernels' frozen oracles and
            # the frozen Python damage path (oracle_apply_hit). K0 is the C
            # step in both arms (its oracle is recorded and deleted: hygiene
            # slice 2.4).
            for oracle in (oracle_k2, oracle_k3, oracle_k4,
                           oracle_apply_hit):
                oracle.install(mp)
        self.native = native
        # The game clock itself (plan P2, B3): the K1 session reads it in C.
        self.clock = game_clock.pin(mp, 100.0)
        self.set = App.SetClass_Create()
        self.tag = tag
        App.g_kSetManager.AddSet(self.set, tag)
        self.ships = {}
        for name, hardpoint, at, yaw, *script in ships:
            ship = App.ShipClass_Create(name)
            if script:      # lets articulation resolve the hardpoint leaf
                ship.SetScript(script[0])
            _load_hardpoint(ship, hardpoint)
            ship.SetTranslateXYZ(*at)
            m = TGMatrix3()
            m.MakeZRotation(yaw)
            ship.SetMatrixRotation(m)
            self.set.AddObjectToSet(ship, name)
            self.ships[name] = ship
            phasers = ship.GetPhaserSystem()
            if phasers is not None:
                phasers.TurnOn()
        # The Galaxy is the player: the viewing set is this set, so the
        # view-offset table K2 is handed names it (frames.viewing_set).
        mp.setattr(App, "Game_GetCurrentPlayer",
                   lambda p=self.ships["Galaxy"]: p)
        self.order = list(self.ships.values())
        self.instances = (instances(self) if instances is not None
                          else None)
        self.labels = {}
        self.banks = []
        for s in self.order:
            self.labels[id(s)] = s.GetName()
            g = s.GetPhaserSystem()
            if g is None:
                continue
            self.labels[id(g)] = "%s/%s" % (s.GetName(), g.GetName())
            for i in range(g.GetNumWeapons()):
                b = g.GetWeapon(i)
                self.labels[id(b)] = "%s/%s" % (s.GetName(), b.GetName())
                self.banks.append(b)
        self.n = 0
        self.log = []
        self.calls = []
        self.sys_stops = []
        self.events = []
        self.after_hit = []
        self._spy(mp)

    def _spy(self, mp):
        bank_stop = ws.PhaserBank.StopFiring
        sys_stop = ws.PhaserSystem.StopFiring

        def bank_spy(bank, _orig=bank_stop):
            # A FIRING bank's stop only: a stop of a bank not firing is pure
            # field writes, which K1 logs with no call (round trips Task 2);
            # its effect is in the per-tick record. Nor one of K1's: K1 logs
            # a firing bank's stop too (combat fire events Task 3).
            if _sm.get(bank, '_firing', None) and not _k1_stop():
                self.calls.append(("bank_stop", self.n, self.label(bank)))
            return _orig(bank)

        def sys_spy(sys_, *args, _orig=sys_stop):
            # Every stop, for the tests that count them (sys_stops); the
            # compared call log only a stop that still runs Python with a
            # bank FIRING: an offline system whose banks are all idle is
            # stopped with logged writes and no call (round trips Task 3);
            # its effect is in the per-tick record.
            self.sys_stops.append((self.n, self.label(sys_)))
            if any(_sm.get(b, '_firing', None)
                   for b in _sm.get(sys_, '_children', ())) \
                    and not _k1_stop():
                self.calls.append(("system_stop", self.n, self.label(sys_)))
            return _orig(sys_, *args)

        def contact_spy(**kw):
            # A resting contact's inputs (Stage 9+10 Task E1: the oracle's
            # rest_contact hook, the native drain's "k2_rest" report;
            # k3_fight.spy_rest_contacts). What it acts on: the kwarg (K2
            # passes the loop's answer) or its own evaluation (the oracle).
            # A shielded contact on a target with an instance id is a
            # ShieldedContact: left out of the compare in both arms.
            if "shields_block" in kw:
                acted = kw["shields_block"]
            else:
                acted = bool(combat.shields_block(kw["ship"]))
            self.calls.append(contact_row((
                "beam_contact", self.n, self.label(kw["ship"]),
                self.label(kw["source"]), _hx(kw["point"]),
                _hx(kw["normal"]), _hx(kw["shield_point"]),
                _hx(kw["tick_damage"]), kw["ship_instances"] is
                self.instances, _hx(kw.get("weapon_type")),
                _hx(kw.get("radius")), _hx(acted)), acted,
                kw["ship_instances"], kw["ship"]))

        def shield_row(point, rgba, intensity, radius):
            return ("shield_hit", self.n,
                    tuple(_hx(float(c)) for c in point), tuple(rgba),
                    _hx(float(intensity)), _hx(float(radius)))

        shield_hit = host_io.shield_hit

        def shield_spy(iid, point, rgba=(0.0, 0.0, 0.0, 0.0), intensity=1.0,
                       radius=0.0):
            self.calls.append(shield_row(point, rgba, intensity, radius))
            return shield_hit(iid, point, rgba, intensity, radius)

        def native_hit(item):
            # A splash the K2 drain presented natively (its capture): the
            # row shield_spy logs for the same push. A RestRow: the oracle
            # presents no rest any more (its rest presentation is cut, Task
            # E1), so compare_calls leaves it out; R11's vectors hold it.
            _b, _t, _iid, view, _rel, rgba, intensity, radius = item
            self.calls.append(RestRow(shield_row(view, rgba, intensity,
                                                 radius)))

        mp.setattr(ws.PhaserBank, "StopFiring", bank_spy)
        mp.setattr(ws.PhaserSystem, "StopFiring", sys_spy)
        # (K0 has no override guard, phase 6 A2: the bank spy does not make
        # it stand down; a drained bank's stop is logged natively.)
        spy_rest_contacts(mp, contact_spy, ship_instances=self.instances)
        mp.setattr(host_io, "shield_hit", shield_spy)
        capture_native_shield_hits(mp, native_hit)

        def hit_present_shield(kind, *a):
            # A HIT_PRESENT's shield flash (its delivery is native in both
            # arms since Stage 9+10 Task D5): the row shield_spy logged for
            # the deleted dispatch's host_io.shield_hit call.
            if kind == "hit_shield":
                _iid, view, _rel, rgba, intensity, radius = a
                self.calls.append(shield_row(view, rgba, intensity, radius))
        presentation_observer.add(mp, hit_present_shield)
        # Every hit as its HIT_PRESENT delivers it, in both arms; the
        # after_hit hooks after each.
        spy_hits(mp, self.calls, lambda: self.n, self.label, _hx,
                 after=[lambda: [h(self) for h in list(self.after_hit)]])

        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            row = (bv.event_name(evt.GetEventType()),
                   self.label(evt.GetSource()),
                   self.label(evt.GetDestination()), self.n)
            if isinstance(evt, WeaponHitEvent):
                # GetHitPoint / GetNormal: GetObjectHitPoint and
                # GetObjectHitNormal are not engine methods (a _Stub, which
                # compares equal to any _Stub).
                row += (_hx(evt.GetDamage()), _hx(evt.GetHitPoint()),
                        _hx(evt.GetNormal()))
            self.events.append(row)
            return _orig(evt)

        event_posts.observe(mp, add_event)

    def label(self, obj):
        if obj is None:
            return None
        return self.labels.get(id(obj), type(obj).__name__)

    def close(self):
        App.g_kSetManager.DeleteSet(self.tag)
        if getattr(self, "cleanup", None) is not None:
            self.cleanup()

    def record(self):
        row = []
        for b in self.banks:
            d = AttrView(b)
            # `_firing` and `_beam_on_countdown` are what a bank's idle
            # StopFiring writes: K1's idle stops and K2's offline stops LOG
            # them since round trips Tasks 2-3, so this row compares them.
            row.append((self.label(b), d.get("_dwell").hex(),
                        _hx(d.get("_firing")), d.get("_target") is None,
                        self.label(d.get("_target")),
                        _hx(d.get("_beam_on_countdown"))))
        for s in self.order:
            # The slot itself: a ship with no row refuses its C getter
            # (C runtime phase 2 Task 13); the recorder reads either way.
            g = ship_members.get(s, "_phaser_system")
            if g is None:
                continue
            d = AttrView(g)
            row.append((self.label(g), _hx(d.get("_fire_held")),
                        self.label(d.get("_held_target")),
                        _hx(d.get("_held_offset")),
                        tuple(self.label(t) for t in d.get("_target_list")),
                        _hx(d.get("_last_group_fired"))))
        for s in self.order:
            # The slot itself (a ship with no row refuses its C getter).
            row.append((self.label(s),
                        _hx(float(s.GetHull().GetCondition()))))
        self.log.append(row)

    def tick(self, before=None):
        """One host tick: the weapons' own update, then the whole combat
        step (K1's pump, then `cb.phasers`) inside the effect queue's scope,
        opened in BOTH arms, as is the script before it (its StartFiring):
        the queued weapon events and sounds are then delivered at the end
        in both, so the one event log compares (a K1 session outside any
        scope defers its own to its end, ruling F3)."""
        self.n += 1
        self.clock[0] += DT
        if before is not None:
            with effect_queue.scope():
                before(self)
        for s in self.order:
            # Both arms charge with the C K0 step, ship by ship (K2 is what
            # differs).
            nc.k0_weapons([s], DT)
        with effect_queue.scope():
            host_loop._advance_combat(list(self.order), DT,
                                      ship_instances=self.instances,
                                      push_render_data=False)
        self.record()


#: World attributes a scene's handlers set (the tick a handler acted at):
#: held at the end of its case when the scene has them.
_ALSO = ("cheat_at", "popped", "restored", "dropped", "killed", "started")


def _trace(w, also=None):
    """What the comparison compared of one arm, as a fight_vectors.Trace:
    the per-tick record, the calls (compare_calls' view: game-state calls in
    order, each tick's presentation as a multiset), the event log, and at
    the end the handler ticks (`_ALSO`) and `also(w)`."""
    tr = fv.Trace()
    tr.per_tick("row", w.log)
    tr.calls(w.calls)
    tr.stream("events", w.events, 3)
    held = {k: getattr(w, k) for k in _ALSO if hasattr(w, k)}
    if also is not None:
        held.update(also(w))
    tr.at_end("also", held)
    return tr


def _arm(monkeypatch, native, ships, script, ticks, instances, setup):
    with monkeypatch.context() as mp:
        w = World(mp, native, ships, "k2_%d" % native, instances=instances)
        try:
            if setup is not None:
                setup(w, mp)
            for t in range(ticks):
                w.tick(before=lambda w, t=t: script(w, t))
            if native:
                w.counts = nc.counts()
                assert not _h.combat_k2_open()
        finally:
            w.close()
    assert len(w.log) == ticks
    return w


def _replay(monkeypatch, ships, script, ticks, instances=None, setup=None,
            also=None, reference_check=None):
    """Run `script(world, tick)` before each of `ticks` ticks natively and
    hold the run to this test's case of
    tests/fixtures/k2_kernel_vectors.json.gz (tests/helpers/
    beam_vectors.py). A recording run fights the reference arm first (K2's
    frozen oracle, with K3's, K4's and the frozen damage path), and
    `reference_check(ref)` sees it. Returns (native world, its counts)."""
    got = {}

    def live():
        got["nat"] = _arm(monkeypatch, True, ships, script, ticks,
                          instances, setup)
        return _trace(got["nat"], also)

    def reference():
        ref = _arm(monkeypatch, False, ships, script, ticks, instances,
                   setup)
        if reference_check is not None:
            reference_check(ref)
        return _trace(ref, also)

    bv.hold("k2_kernel", bv.case_name(), live, reference)
    nat = got["nat"]
    return nat, nat.counts


def _calls(world, kind):
    return [c for c in world.calls if c[0] == kind]


def _native_ran(counts):
    assert counts.get("k2_records", 0) > 0, counts


def _refusals(counts):
    return {k: n for k, n in counts["k2_refusals"].items() if n}


GALAXY_VORCHA = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
                 ("Vorcha", "vorcha", (20.0, 260.0, 15.0), math.pi))
# With ship scripts: articulation resolves the hardpoint leaves, so a posed
# ship's part slots can be resolved (and the kernel can walk it).
SCRIPTED_GALAXY_VORCHA = (
    ("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0, "ships.Galaxy"),
    ("Vorcha", "vorcha", (20.0, 260.0, 15.0), math.pi, "ships.Vorcha"))


# ── Scenarios ────────────────────────────────────────────────────────────────

def test_beam_volley_matches(monkeypatch):
    """A Galaxy holds its phasers on a Vor'cha, which fires back: banks
    light, wind up, contact, flush pulses and run dry."""

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().SetSingleFire(0)
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])
        elif t == 20:
            w.ships["Vorcha"].GetPhaserSystem().StartFiring(w.ships["Galaxy"])

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 240)
    assert _calls(nat, "beam_contact") and _calls(nat, "hit_present")
    assert any(e[0] == "ET_WEAPON_HIT" for e in nat.events)
    _native_ran(counts)
    assert not _refusals(counts), counts


def _banks_in_arc(ship, target):
    """The phaser banks of `ship` whose arc holds `target`."""
    sys_ = ship.GetPhaserSystem()
    banks = [sys_.GetWeapon(i) for i in range(sys_.GetNumWeapons())]
    return [b for b in banks if in_arc(b, ship, target)]


def test_windup_and_flush_matches(monkeypatch):
    """Lit banks stopped with dwell banked flush a final partial pulse (the
    flush path: no can_detect, no arc test). Then a bank is lit by hand (no
    held trigger, so the pump leaves it to `cb.phasers`) and the target is
    swept astern: the arc fails, the bank stops and its partial pulse lands
    with this tick's aim."""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(v)
        elif t == 75:
            g.GetPhaserSystem().StopFiring()
        elif t == 100:
            bank = _banks_in_arc(g, v)[0]
            _sm.put(bank, _target=v)
            _sm.put(bank, _firing=True)
            _sm.put(bank, _beam_on_countdown=ws.BEAM_ON_DELAY_S)
        elif t == 160:
            v.SetTranslateXYZ(-15.0, -240.0, 10.0)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 200)
    hits = [c[1] for c in _calls(nat, "hit_present")]
    assert 76 in hits, hits                     # the flush path
    assert 161 in hits, hits                    # the arc fail's pulse
    # The arc fail's stop: logged writes and a LOOP_STOP (no BANK_STOP).
    assert counts["k2_logged_bank_stop"] > 0, counts
    assert counts["k2_entries"]["LOOP_STOP"] > 0, counts
    _native_ran(counts)


def test_lock_and_manual_aim_match(monkeypatch):
    """A subsystem lock aims at the lock's mount (and the arc at it); then
    Manual Aim's offset wins; then the lock is dropped."""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            g.SetTarget(v)
            g.SetTargetSubsystem(v.GetShields())
            g.GetPhaserSystem().StartFiring(v)
        elif t == 90:
            g.set_manual_target_offset(TGPoint3(1.5, -2.0, 0.25))
        elif t == 150:
            g.UseTargetOffsetTG(0)
            g.SetTargetSubsystem(None)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 200)
    points = {c[4] for c in _calls(nat, "beam_contact")}
    assert len(points) >= 3, points
    _native_ran(counts)


def test_shields_drop_mid_volley(monkeypatch):
    """The Vor'cha has a hull box (so the beam meets its bubble) and shields
    up. From tick 120 on, a damage pulse's handler turns the
    disable-NPC-shields cheat on -- at the tick boundary, where the pulse's
    HIT_PRESENT is delivered in both arms (Stage 3b: no handler runs inside
    the kernel's walk), so the next step's beams no longer stop at the
    bubble (K2 reads the cheat at its begin). At tick 150 it is off again;
    at 160 the shields go off for good."""
    import engine.dev_combat_cheats as cheats

    def setup(w, mp):
        ship_members.put(w.ships["Vorcha"], _shield_hull_box=((0.0, 0.5, 0.0),
                                              (1.2, 2.5, 0.6)))
        # The --developer flag: the cheat K2 reads is gated by it (the
        # Python disable_npc_shields_active(), dev_mode.is_enabled()). The
        # mirror's dev_mode global reads the same C flag (Ruling OVR-1
        # slice 4f), which this scene does not depend on.
        mp.setattr(_h, "developer_mode", True, raising=False)
        mp.setattr(cheats, "_disable_npc_shields", False)
        nc.push_globals()       # the mirror's dev_mode global follows it
        w.cheat_at = None

        def cheat_on(world):
            if world.n >= 120 and world.cheat_at is None:
                world.cheat_at = world.n
                cheats._disable_npc_shields = True
        w.after_hit.append(cheat_on)

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if w.n == 1:
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(v)
        elif w.n == 150:
            cheats._disable_npc_shields = False
        elif w.n == 160:
            v.GetShields().TurnOff()

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 220,
                              setup=setup)
    contacts = _calls(nat, "beam_contact")
    assert {c[11] for c in contacts} == {_hx(True), _hx(False)}
    assert any(c[6] is not None for c in contacts)      # a bubble entry
    at = nat.cheat_at
    assert at is not None and at < 150, at
    pulses = [c[9] for c in _calls(nat, "hit_present") if c[1] == at]
    # Every pulse of the cheat's tick met the bubble (the handler ran after
    # them, at the boundary); the contacts after it, until 150, did not.
    assert pulses and all(p is not None for p in pulses), pulses
    assert all(c[11] == _hx(False) for c in contacts if at < c[1] < 150)
    assert all(c[11] == _hx(False) for c in contacts if c[1] > 160)
    _native_ran(counts)
    assert not _refusals(counts), counts


def test_off_system_stops_every_tick(monkeypatch):
    """A powered-off phaser system is stopped EVERY tick (no "already
    stopped" short cut), and a disabled one too."""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            g.GetPhaserSystem().StartFiring(v)
        elif t == 30:
            g.GetPhaserSystem().TurnOff()
        elif t == 60:
            g.GetPhaserSystem().TurnOn()
            g.GetPhaserSystem().StartFiring(v)
        elif t == 90:
            for i in range(g.GetPhaserSystem().GetNumWeapons()):
                g.GetPhaserSystem().GetWeapon(i).SetCondition(0.0)

    seen = {}

    def reference_check(ref):
        # The reference arm's StopFiring ran on every one of those ticks
        # (sys_stops: every stop, firing banks or not).
        stops = {n for n, label in ref.sys_stops
                 if label.startswith("Galaxy/")}
        assert set(range(32, 60)) <= stops, sorted(stops)
        assert set(range(92, 121)) <= stops, sorted(stops)
        seen["stops"] = stops

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 120,
                          reference_check=reference_check)
    # Natively a stop whose banks are all idle is logged writes (round
    # trips Task 3), whose effect the per-tick record holds.
    native_stops = {n for n, label in nat.sys_stops
                    if label.startswith("Galaxy/")}
    # K1's pump logs its stop too (combat fire events Task 3).
    logged = counts["k2_logged_system_stop"] + \
        counts["k1_logged"]["system_stop"]
    if "stops" in seen:
        assert logged >= len(seen["stops"] - native_stops) > 0, (
            counts, sorted(native_stops))
    assert logged > 0, counts
    _native_ran(counts)


def _tracked(w):
    """The session map as the host has it: an OWNING TrackedInstances (its
    doors write each ship row's obj_iid, which HIT_PRESENT's native body
    reads since Stage 9+10 Task D5; a non-owning map gave the deleted
    Python dispatch its instance through the map handover instead)."""
    return TrackedInstances({w.ships["Vorcha"]: _h.InstanceId()},
                            owns_rows=True)


def _native_only(monkeypatch, ships, script, ticks, instances=None,
                 setup=None, build=None):
    """`script` under native on only (a patch the two arms would disagree
    on: Part A, it is not obeyed natively). `build(mp)`: a context the
    world is built inside (T20 slice 20-Xb X-6: an object of a subclass is
    constructed as it, tests/helpers/built_as.py). Returns (world, counts)."""
    with monkeypatch.context() as mp:
        with (build(mp) if build is not None else contextlib.nullcontext()):
            w = World(mp, True, ships, "k2_native_only", instances=instances)
        try:
            if setup is not None:
                setup(w, mp)
            for t in range(ticks):
                w.tick(before=lambda w, t=t: script(w, t))
            counts = nc.counts()
        finally:
            w.close()
    return w, counts


def test_a_patched_trace_is_not_honoured(monkeypatch):
    """A test's patched host_io.ray_trace_mesh, a function K2 stands in
    for, does not send the step to Python (spec Part A, phase 6 A3): the
    kernel traces the real mesh, and the patch is never called for it."""
    called = []

    def setup(w, mp):
        def fake_trace(iid, origin, direction, max_dist, rest_pose=False):
            called.append(iid)
            p = w.ships["Vorcha"].GetWorldLocation()
            return (p.x + 0.25, p.y - 1.0, p.z + 0.125), (0.0, -1.0, 0.0), 1.0
        mp.setattr(host_io, "ray_trace_mesh", fake_trace)

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _native_only(monkeypatch, GALAXY_VORCHA, script, 90,
                               instances=_tracked, setup=setup)
    _native_ran(counts)
    assert not _refusals(counts), counts
    assert _calls(nat, "hit_present")         # the beam bit
    assert called == []


def test_a_plain_instances_dict_runs_natively(monkeypatch):
    """`ship_instances` that is not the session's TrackedInstances (a test's
    plain dict): since Stage 3b the step runs natively all the same (the
    `instances` stand-down is deleted; the table is sent every step), equal
    to Python."""

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _replay(
        monkeypatch, GALAXY_VORCHA, script, 60,
        instances=lambda w: {w.ships["Vorcha"]: _h.InstanceId()})
    assert _calls(nat, "beam_contact")
    assert counts["k2_records"] == 60, counts
    assert not _refusals(counts), counts


def test_instances_resent_after_mutation(monkeypatch):
    """A damage pulse's handler pops the target from `ship_instances` at the
    tick boundary (where its HIT_PRESENT is delivered in both arms; Stage
    3b: no handler runs inside the walk): the next step's banks see "no
    instance" (the fallback point), the earlier ones a non-InstanceId (the
    sphere tier). K2 learns it from the table re-sent at the next begin
    (TrackedInstances.version), and the sphere radius makes the two tiers
    land on different points. Later the entry comes back."""

    def setup(w, mp):
        w.ships["Vorcha"].SetRadius(3.0)
        w.popped = w.restored = None

        def pop_then_restore(world):
            v = world.ships["Vorcha"]
            if world.popped is None and world.n >= 60:
                world.popped = world.n
                world.instances.pop(v)
            elif (world.restored is None and world.n >= 90
                  and world.n > world.popped):
                world.restored = world.n
                world.instances[v] = _h.InstanceId()
        w.after_hit.append(pop_then_restore)

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().SetSingleFire(0)
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 130,
                              instances=_tracked, setup=setup)
    at = {}
    for c in _calls(nat, "hit_present"):
        at.setdefault(c[1], []).append(c[4])
    contacts = {}
    for c in _calls(nat, "beam_contact"):
        contacts.setdefault(c[1], []).append(c[4])
    popped, restored = nat.popped, nat.restored
    assert popped is not None and restored is not None, (popped, restored)
    # The pop's tick still had the stale InstanceId (the trace raises: the
    # sphere tier); the step after it has no instance (the fallback point
    # IS the aim point, here the Vor'cha's centre).
    centre = _hx(nat.ships["Vorcha"].GetWorldLocation())
    assert at[popped] and all(p != centre for p in at[popped]), at[popped]
    assert all(p == centre for p in contacts[popped + 1]), contacts
    # Restored at that tick's boundary: the sphere tier again after it.
    assert at[restored] and all(p == centre for p in at[restored]), \
        at[restored]
    assert all(p != centre for p in contacts[restored + 1]), contacts
    _native_ran(counts)
    # The kernel traced (the viewing set has its offset): no refusal.
    assert counts["k2_refusals"]["resolve_hit"] == 0, counts


def test_iids_sent_only_when_their_key_changes(monkeypatch):
    """The kernel keeps the ship -> instance table across steps: a begin
    sends "iids" only when the table's key (the map, its version) changed
    since it was last sent, or the mirror was rebuilt (forget_rows: every
    handle changed). Unchanged: no "iids" at all (the binding rebuilt its
    map every begin). A mutation (version), a rebuilt mirror, another map
    or no map at all: sent again. The fight's
    results are the differential's to compare; this pins the traffic."""
    sent = []
    begin = _h.combat_k2_begin

    def begin_spy(handles, dt, now, use_memo, drift, ctx):
        sent.append(("begin", ctx.get("iids")))
        return begin(handles, dt, now, use_memo, drift, ctx)

    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k2_iids", instances=_tracked)
        _driver_hook(mp, "k2.begin", begin_spy)
        try:
            vorcha = w.ships["Vorcha"]
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(vorcha)
            for _ in range(3):
                w.tick()
            first = sent[0][1]
            assert sent[0][0] == "begin" and len(first) == 1, sent
            assert list(first.values()) == [w.instances[vorcha]], first
            assert sent[1:] == [("begin", None)] * 2, sent
            # A mutation between steps: the next begin sends the new table.
            del sent[:]
            w.instances[vorcha] = _h.InstanceId()
            w.tick()
            w.tick()
            assert [k for k, _ in sent] == ["begin", "begin"], sent
            assert sent[0][1] is not None and sent[1][1] is None, sent
            # A rebuilt mirror (a test's forget_rows, Stage 3e): sent again.
            del sent[:]
            forget_row(w.ships["Galaxy"].GetPhaserSystem().GetWeapon(0))
            w.tick()
            assert sent and sent[0][1] is not None, sent
            # Another map, then none: each sent once.
            del sent[:]
            w.instances = TrackedInstances({vorcha: _h.InstanceId()})
            w.tick()
            w.tick()
            assert sent[0][1] is not None and sent[1][1] is None, sent
            del sent[:]
            w.instances = None
            w.tick()
            w.tick()
            assert sent == [("begin", {}), ("begin", None)], sent
        finally:
            w.close()


def test_forced_part_pose_ship_runs_natively(monkeypatch):
    """A Galaxy with a part forced off its NIF pose stays native (no mount
    sits on the forced part: every slot reads "no part", the authored point
    itself), and so does the Vor'cha locking its shield generator: the
    lock's mount on the posed ship is the kernel's, no refusal. (Was
    test_posed_ship_runs_python -- RUN_PYTHON posed_ship and an ASK
    aim_point -- before posed parts went native.)"""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            g.GetPhaserSystem().StartFiring(v)
            v.SetTarget(g)
            v.SetTargetSubsystem(g.GetShields())
            v.GetPhaserSystem().StartFiring(g)
        elif t == 60:
            articulation.force_part_pose(
                g, "probe part",
                part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0))

    nat, counts = _replay(monkeypatch, SCRIPTED_GALAXY_VORCHA, script,
                              140)
    assert counts["k2_refusals"]["part_stale"] == 0, counts
    assert not _refusals(counts), counts
    assert counts["k2_refusals"]["aim_point"] == 0, counts
    assert counts["k2_posed"]["banks"] > 0, counts
    assert counts["k2_posed"]["lock_aims"] > 0, counts
    _native_ran(counts)
    assert any(c[1] > 60 and c[3] == "Galaxy"
               for c in _calls(nat, "beam_contact"))


def test_point_blank_contact_omits_shields_kwarg(monkeypatch):
    """A bank whose emit point IS the target point (distance 0): no aim
    direction, so the loop never asks shields_block; beam_contact must
    evaluate its own (the kwarg omitted), and with the Vor'cha's shields up
    it splashes the bubble."""

    def setup(w, mp):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        phasers = g.GetPhaserSystem()
        bank = phasers.GetWeapon(0)
        _sm.put(bank, _length=0.0)
        mount = bank.GetWorldLocation()
        v.SetTranslateXYZ(mount.x, mount.y, mount.z)
        _sm.put(bank, _firing=True)
        _sm.put(bank, _target=v)
        _sm.put(bank, _beam_on_countdown=0.0)       # beam on (a contact)
        _sm.put(bank, _dwell=0.0)
        w.point_blank = bank

    def script(w, t):
        # Held on, its dwell under the flush: resting contacts, no pulse.
        _sm.put(w.point_blank, _beam_on_countdown=0.0)
        _sm.put(w.point_blank, _dwell=0.0)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 5,
                              setup=setup)
    point_blank = [c for c in _calls(nat, "beam_contact")
                   if c[3] == "Galaxy"]
    assert point_blank, nat.calls
    assert {c[11] for c in point_blank} == {_hx(True)}, point_blank
    _native_ran(counts)


def _light(bank, target, countdown=1.0):
    """Light `bank` at `target` by hand (no held trigger: the pump leaves
    it to `cb.phasers`), still winding up (no drain, no pulse)."""
    _sm.put(bank, _target=target)
    _sm.put(bank, _firing=True)
    _sm.put(bank, _beam_on_countdown=countdown)


def test_stub_targets_answered_natively(monkeypatch):
    """Targets the mirror used to ask Python about, each with a bank lit at
    it, now answered natively (Stage 3b §4.3): a Planet has no real IsDead
    (dead natively, as the stub reads: the firing bank stops); a bare
    DamageableObject has no real GetShields (its shields never block). Equal
    to Python, no refusal, and neither arm calls a stub: since Stage 4d the
    Python reference states both answers explicitly
    (objects.target_reads_dead, combat.shields_block's implements) instead
    of reading them off TGObject's catch-all."""
    from engine.appc.objects import DamageableObject
    from engine.core import stub_telemetry
    hits = []

    def setup(w, mp):
        mp.setattr(stub_telemetry, "ENABLED", True)     # no atexit report
        stub_telemetry.reset()
        w.cleanup = lambda: hits.append(
            stub_telemetry.snapshot()["attr_hits"])
        planet = App.Planet_Create(5.0, "")
        planet.SetTranslateXYZ(-30.0, 220.0, 5.0)
        w.set.AddObjectToSet(planet, "Planet")
        hulk = DamageableObject()
        hulk.SetTranslateXYZ(30.0, 200.0, -5.0)
        w.set.AddObjectToSet(hulk, "Hulk")
        w.labels[id(planet)] = "Planet"
        w.labels[id(hulk)] = "Hulk"
        w.targets = (planet, hulk)

    def script(w, t):
        g = w.ships["Galaxy"]
        planet, hulk = w.targets
        if t == 0:
            a = _banks_in_arc(g, planet)[0]
            b = [x for x in _banks_in_arc(g, hulk) if x is not a][0]
            w.lit = (a, b)
            _light(a, planet)
            _light(b, hulk)
        for bank in w.lit:
            # Held on, its dwell under the flush: resting contacts only.
            _sm.put(bank, _beam_on_countdown=0.0)
            _sm.put(bank, _dwell=0.0)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 30,
                              setup=setup)
    assert counts["k2_logged_bank_stop"] > 0, counts    # tick 1's stop
    assert any(c[0] == "beam_contact" and c[2] == "Hulk" for c in nat.calls)
    _native_ran(counts)
    assert not _refusals(counts), counts
    stub_telemetry.reset()
    # The native arm's run (the last); a recording run's reference arm ran
    # first and called no stub either.
    assert all(h == {} for h in hits), hits


def test_unviewed_set_traced_natively(monkeypatch):
    """The player is in another set. The view-offset table holds an entry
    for every set a ship of the step is in (THE BLOCKER, k2_beams.h: a
    blocker candidate's set needs one), the fight's unviewed set included,
    so a target with an instance there is traced natively with the offset
    frames.view_offset gives that set -- no ASK resolve_hit any more -- and
    lands exactly where _resolve_hit_point puts it. (A set with no entry is
    the refusal resolve_hit: test_native_k2_bindings.)"""

    def setup(w, mp):
        other = App.SetClass_Create()
        App.g_kSetManager.AddSet(other, w.tag + "_other")
        player = App.ShipClass_Create("Elsewhere")
        _load_hardpoint(player, "vorcha")
        other.AddObjectToSet(player, "Elsewhere")
        mp.setattr(App, "Game_GetCurrentPlayer", lambda: player)
        w.ships["Vorcha"].SetRadius(3.0)
        w.cleanup = lambda: App.g_kSetManager.DeleteSet(w.tag + "_other")

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().SetSingleFire(0)
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 60,
                              instances=_tracked, setup=setup)
    _native_ran(counts)
    assert counts["k2_refusals"]["resolve_hit"] == 0, counts


def test_a_dropped_target_row_refuses_its_banks(monkeypatch):
    """A damage pulse's handler leaves the target with no mirror row (at
    the tick boundary, where its HIT_PRESENT is delivered; row-less via
    forget_rows (3e Task 6): no engine path takes a row away): from the next
    step the
    Galaxy's banks aimed at it cannot be walked (their target unnamed), so
    each is refused (stale_row: it does not fire), and the row-less Vor'cha
    itself is refused (unslotted_ship); no Python runs mid-walk. Native
    only: the Python reference has no rows to drop."""

    def setup(w, mp):
        w.dropped = None

        def drop(world):
            if world.n >= 50 and world.dropped is None:
                world.dropped = world.n
                forget_row(world.ships["Vorcha"])
        w.after_hit.append(drop)

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().SetSingleFire(0)
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _native_only(monkeypatch, GALAXY_VORCHA, script, 90,
                               setup=setup)
    assert nat.dropped is not None
    hits = [c[1] for c in _calls(nat, "hit_present")]
    assert hits and max(hits) <= nat.dropped, hits
    assert counts["k2_records"] == 90, counts
    # C runtime phase 2 Task 11: forget_row's re-registration parks every
    # weapon; a reference whose referent's row is already gone when the
    # weapon parks reads None after it (the beam stops: the hits above), so
    # no bank is left on a stale handle (the former stale_row /
    # unslotted_ship refusal counts).


# ── A stood-in function or method patched is not honoured (Part A) ───────

# What K2 stands in for (the snapshot these were once watched against is
# gone, phase 6 A3): patching one leaves the step native.
STOOD_IN = [
    ("engine.host_io", "ray_trace_mesh"),
    ("engine.appc.combat", "_resolve_hit_point"),
    ("engine.appc.combat", "ray_sphere_entry"),
    ("engine.appc.combat", "shields_block"),
    ("engine.appc.combat", "shield_bubble_entry"),
    ("engine.appc.combat", "cloak_shields_suspended"),
    ("engine.appc.combat", "_hull_box_for"),
    ("engine.appc.combat", "_body_frame_delta"),
    ("engine.appc.collisions", "world_radius"),
    # (host_loop's `cb.phasers` loop body and its imports went with the
    # Python step, Stage 3b: tests/helpers/oracle_k2.py; and
    # subsystems.target_offset_world left engine/ in hygiene slice 2.0:
    # tests/helpers/oracle_subsystem_mount.py.)
    ("engine.systems.frames", "view_offset"),
    ("engine.systems.frames", "shifted"),
    ("engine.systems.frames", "containing_set"),
    ("engine.appc.subsystems", "_is_offline"),
    ("engine.appc.weapon_subsystems", "_emitter_in_arc"),
    # (`_same_set` is deleted with the Python geometry, Task 11 fix round 1:
    # the kernel's own containing-set compare; frames.containing_set above.)
    ("engine.appc.sensor_detection", "can_detect"),
]

# The k2_beams.h header's FULL role list ("a STOCK CLASS resolves one of its
# role's names"), written out here independently of the header:
# every SUBSYSTEM role (the first five) also watches the subsystem names.
_SUBSYSTEM_NAMES = ("GetWorldLocation", "GetPosition", "_climb_to_ship")
STOOD_IN_METHODS = [
    ("PhaserBank", n) for n in _SUBSYSTEM_NAMES + (
        "IsFiring", "IsBeamOn", "take_dwell", "accumulate_dwell",
        "_strip_emit_position", "_emitter_world_position", "GetLength",
        "GetDirection", "GetUp", "GetArcWidthAngles", "GetArcHeightAngles",
        "IsDisabled", "IsDestroyed")
] + [
    ("PhaserSystem", n) for n in _SUBSYSTEM_NAMES + (
        "GetNumWeapons", "GetWeapon", "GetNumChildSubsystems",
        "GetChildSubsystem", "IsOn", "IsDisabled", "IsDestroyed",
        "GetPowerLevel")
] + [
    ("ShieldSubsystem", n) for n in _SUBSYSTEM_NAMES + (
        "HasShields", "IsOn", "IsDisabled", "IsDestroyed")
] + [
    ("CloakingSubsystem", n) for n in _SUBSYSTEM_NAMES + (
        "IsCloaking", "IsDecloaking")
] + [
    ("ShipSubsystem", n) for n in _SUBSYSTEM_NAMES
] + [
    ("ShipClass", n) for n in (
        "IsDead", "GetWorldLocation", "GetWorldRotation", "GetContainingSet",
        "GetScale", "GetRadius", "GetShields", "GetPhaserSystem",
        "GetTargetSubsystem", "is_using_target_offset", "GetTargetOffsetTG",
        "GetCloakingSubsystem")
] + [
    ("ObjectClass", n) for n in (
        "IsDead", "GetWorldLocation", "GetWorldRotation", "GetContainingSet",
        "GetScale", "GetRadius", "GetShields")
]


def _class(name):
    from engine.appc import objects, ships, subsystems
    return {"PhaserBank": ws.PhaserBank, "PhaserSystem": ws.PhaserSystem,
            "ShipClass": ships.ShipClass,
            "ShipSubsystem": subsystems.ShipSubsystem,
            "ShieldSubsystem": subsystems.ShieldSubsystem,
            "CloakingSubsystem": subsystems.CloakingSubsystem,
            "ObjectClass": objects.ObjectClass}[name]


def _one_native_step(monkeypatch, patch, build=None):
    """One combat step native (K2 must walk), then `patch(mp, world)` and
    one more step: that step's counts. Both ships fire, so an override on
    one ship leaves the other native. `build(mp)`: a context the world is
    built inside (T20 slice 20-Xb X-6, tests/helpers/built_as.py)."""
    with monkeypatch.context() as mp:
        with (build(mp) if build is not None else contextlib.nullcontext()):
            w = World(mp, True, GALAXY_VORCHA, "k2_watch",
                      instances=lambda w: TrackedInstances())
        try:
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])
            w.ships["Vorcha"].GetPhaserSystem().StartFiring(w.ships["Galaxy"])
            w.tick()
            assert nc.counts().get("k2_records", 0) > 0, nc.counts()
            nc.reset()
            nc.configure({})
            patch(mp, w)
            w.tick()
            return nc.counts()
        finally:
            w.close()


@pytest.mark.parametrize("module,name", STOOD_IN,
                         ids=["%s.%s" % mn for mn in STOOD_IN])
def test_a_patched_stood_in_function_is_not_honoured(
        monkeypatch, module, name):
    """Patching a function K2 stands in for leaves the step native (spec
    Part A, phase 6 A3: no module-patch fallback)."""
    mod = importlib.import_module(module)
    orig = getattr(mod, name)

    def patch(mp, _w):
        mp.setattr(mod, name, lambda *a, **k: orig(*a, **k))
    counts = _one_native_step(monkeypatch, patch)
    _native_ran(counts)
    assert not _refusals(counts), counts


@pytest.mark.parametrize("cls,name", STOOD_IN_METHODS,
                         ids=["%s.%s" % cn for cn in STOOD_IN_METHODS])
def test_a_patched_stood_in_method_is_not_honoured(monkeypatch, cls, name):
    """Patching a stock-class method K2 stands in for (or making one
    appear) leaves the step native (spec Part A, phase 6 A3: no class-patch
    fallback)."""
    klass = _class(cls)
    orig = getattr(klass, name, None)

    def patch(mp, _w):
        if orig is None:
            # A name the stock class lacks (ObjectClass.IsDead: the stub
            # path) is watched for APPEARING.
            mp.setattr(klass, name, lambda self, *a, **k: None,
                       raising=False)
        else:
            mp.setattr(klass, name,
                       lambda self, *a, **k: orig(self, *a, **k))
    counts = _one_native_step(monkeypatch, patch)
    _native_ran(counts)
    assert not _refusals(counts), counts


# ── K2's ship handles; class overrides not honoured (Stage 3b §4.2) ───────
#
# The driver's per-ship read before begin (_k2_ship_handles: the binding's
# combat_k2_scan_rows) is each ship's Object handle. Since Stage 3b nothing
# is sent to Python: a class override is not honoured (the Appc contract),
# and what the mirror cannot name is the kernel's refusal (k2_beams.h
# REFUSALS). (Stage 3b Task 4 deleted the scan's "unclean" list and the
# k2_stock class flag, which nothing acted on.) The tests
# drive state through the engine's own paths (registration, descriptor
# pushes, a test's forget_rows), never by editing the handle or
# `__class__` behind the mirror.

def _scan_world(mp, tag):
    """Both ships firing at each other, one tick run (the stock snapshot is
    taken, every bank's target set)."""
    w = World(mp, True, GALAXY_VORCHA, tag)
    g, v = w.ships["Galaxy"], w.ships["Vorcha"]
    g.GetPhaserSystem().StartFiring(v)
    v.GetPhaserSystem().StartFiring(g)
    w.tick()
    return w


def _verdict(w):
    """The driver's per-ship read: each ship's Object handle."""
    return _h.combat_k2_scan_rows(w.order, nc._kind("Object"), nc._KIND_SHIFT)


def test_a_bank_with_no_subsystem_row_is_refused_alone(monkeypatch):
    """A bank the mirror cannot name (no row: forget_rows, 3e Task 6) is
    refused by the kernel (stale_row: it does not fire); its ship's other
    banks and the other ship stay native."""
    with monkeypatch.context() as mp:
        w = _scan_world(mp, "k2_scan_row")
        try:
            g = w.ships["Galaxy"]
            forget_row(g.GetPhaserSystem().GetWeapon(1))
            assert _verdict(w) == [nc._h.handle_of(s) for s in w.order]
        finally:
            w.close()

    def patch(mp, w):
        forget_row(w.ships["Galaxy"].GetPhaserSystem().GetWeapon(1))

    counts = _one_native_step(monkeypatch, patch)
    assert counts["k2_records"] > 0, counts
    assert _refusals(counts) == {"stale_row": 1}, counts


def test_a_subclassed_bank_is_walked_as_stock(monkeypatch):
    """A PhaserBank subclass overriding one of its own names is not
    honoured (the Appc contract): its ship is walked natively, nothing
    refused."""

    class SlowDwell(ws.PhaserBank):
        def take_dwell(self):
            return ws.PhaserBank.take_dwell(self)

    def build(mp):
        # Every bank constructed as the subclass (T20 slice 20-Xb X-6).
        from engine.appc import subsystems
        return built_as.constructing(subsystems, "PhaserBank", SlowDwell)

    def patch(mp, w):
        bank = w.ships["Galaxy"].GetPhaserSystem().GetWeapon(0)
        assert type(bank) is SlowDwell

    counts = _one_native_step(monkeypatch, patch, build=build)
    assert counts["k2_records"] > 0, counts
    assert not _refusals(counts), counts


def _scan_rows(ships):
    """combat_k2_scan_rows: [handle, ...]."""
    return _h.combat_k2_scan_rows(ships, nc._kind("Object"), nc._KIND_SHIFT)


def _sub_dump(obj):
    return _h.combat_dump(handle_of(obj))


def _unregistered(mp, build):
    """`build()`'s object, built with registration off (an object that
    never got a row), registration back on afterwards."""
    with mp.context() as m:
        m.setattr(nc, "register", lambda *a, **k: None)
        return build()


def test_scan_rows_reads_each_ships_handle(monkeypatch):
    """combat_k2_scan_rows reads one the handle per ship and gives each
    ship's Object handle (-1: no row), whatever the ship holds: a
    subclassed bank or system, a bank or a target that never got a row, a
    bank whose row a test forgot (forget_rows), a ship whose class was
    swapped, a ship with no phaser system. The kernel refuses what it
    cannot represent (k2_beams.h); the scan names nothing else (Stage 3b
    Task 4 deleted its "unclean" list)."""

    class SubBank(ws.PhaserBank):
        def take_dwell(self):
            return ws.PhaserBank.take_dwell(self)

    class SubSystem(ws.PhaserSystem):
        def GetPowerLevel(self):
            return ws.PhaserSystem.GetPowerLevel(self)

    class Unseen:
        pass

    fleet = GALAXY_VORCHA + (
        ("SubBank", "galaxy", (0.0, 400.0, 0.0), 0.0),
        ("SubSystem", "galaxy", (0.0, 800.0, 0.0), 0.0),
        ("NoRowBank", "galaxy", (0.0, 1200.0, 0.0), 0.0),
        ("NoRowTarget", "galaxy", (0.0, 1600.0, 0.0), 0.0),
        ("Dropped", "galaxy", (0.0, 2000.0, 0.0), 0.0),
        ("Swapped", "galaxy", (0.0, 2400.0, 0.0), 0.0),
        ("Stock", "galaxy", (0.0, 2800.0, 0.0), 0.0))
    with monkeypatch.context() as mp:
        w = World(mp, True, fleet, "k2_scan_rows")
        try:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            g.GetPhaserSystem().StartFiring(v)
            v.GetPhaserSystem().StartFiring(g)
            w.tick()
            assert _scan_rows(w.order) == [nc._h.handle_of(s) for s in w.order]
            w.ships["SubBank"].GetPhaserSystem().AddChildSubsystem(
                SubBank("Extra"))
            w.ships["SubSystem"].SetPhaserSystem(SubSystem("Phasers"))
            nb = w.ships["NoRowBank"].GetPhaserSystem()
            ghost = _unregistered(mp, lambda: ws.PhaserBank("Ghost"))
            assert handle_of(ghost) is None
            nb.AddChildSubsystem(ghost)
            kids = _sub_dump(nb)["_children"]
            assert len(kids) == nb.GetNumWeapons()
            assert kids[-1] == nc.REF_UNREPRESENTABLE, kids
            nt = w.ships["NoRowTarget"].GetPhaserSystem().GetWeapon(0)
            _sm.put(nt, _target=Unseen())
            assert _sub_dump(nt)["_target"] == nc.REF_UNREPRESENTABLE
            dsys = w.ships["Dropped"].GetPhaserSystem()
            forget_row(dsys.GetWeapon(1))
            assert _sub_dump(dsys)["_children"][1] == nc.REF_UNREPRESENTABLE
            from engine.appc.ships import ShipClass
            mp.setattr(w.ships["Swapped"], "__class__",
                       type("UnseenShip", (ShipClass,), {}))
            bare = App.ShipClass_Create("Bare")
            w.set.AddObjectToSet(bare, "Bare")
            bare.SetPhaserSystem(None)
            assert _h.combat_dump(nc._h.handle_of(bare))["_phaser_system"] == -1
            # A bare ship never registered: ShipClass_Create's slot setters
            # refuse a ship with no native record (C runtime phase 2 Task 13).
            norow = _unregistered(mp, lambda: App.ShipClass())
            ships = w.order + [bare, norow]

            handles = _scan_rows(ships)
            assert handles == [nc._h.handle_of(s) for s in w.order] + [
                nc._h.handle_of(bare), nc.REF_NONE], handles
            assert _h.combat_k2_scan_rows(ships, nc._kind("Object"), nc._KIND_SHIFT) == handles
        finally:
            w.close()


def test_a_rowless_bank_keeps_its_place(monkeypatch):
    """A bank with no row (row-less via forget_rows (3e Task 6)): its
    system's `_children` holds -2 in the bank's place, never shortened (the
    kernel refuses that bank alone); the ship's handle is read as before."""
    with monkeypatch.context() as mp:
        w = _scan_world(mp, "k2_scan_drop")
        try:
            g = w.ships["Galaxy"]
            system = g.GetPhaserSystem()
            n = len(_sub_dump(system)["_children"])
            forget_row(system.GetWeapon(1))
            after = _sub_dump(system)["_children"]
            assert len(after) == n
            assert after[1] == nc.REF_UNREPRESENTABLE
            assert list(after[:1]) + list(after[2:]) == [
                handle_of(system.GetWeapon(i))
                for i in range(n) if i != 1]
            assert _verdict(w) == [nc._h.handle_of(s) for s in w.order]
        finally:
            w.close()


def test_a_k2_only_subclass_override_is_not_honoured(monkeypatch):
    """A PhaserBank subclass overriding a K2-only method (swapped in
    through reclassify, as the rocks do): not honoured since Stage 3b, the
    ship walked natively with nothing refused."""

    class SlowDwell(ws.PhaserBank):
        def take_dwell(self):
            return ws.PhaserBank.take_dwell(self)

    def build(mp):
        # Every bank constructed as the subclass (T20 slice 20-Xb X-6).
        from engine.appc import subsystems
        return built_as.constructing(subsystems, "PhaserBank", SlowDwell)

    def patch(mp, w):
        bank = w.ships["Galaxy"].GetPhaserSystem().GetWeapon(0)
        assert type(bank) is SlowDwell

    counts = _one_native_step(monkeypatch, patch, build=build)
    assert counts["k2_records"] > 0, counts
    assert not _refusals(counts), counts


def test_a_power_level_override_is_not_honoured(monkeypatch):
    """A PhaserSystem subclass whose GetPowerLevel answers PP_LOW while its
    `_power_level` (the mirror's) stays PP_HIGH: not honoured (the Appc
    contract), the kernel reads the mirror's level for its pulses and
    rests and never calls the override. Native only: the Python reference
    calls it."""
    called = []

    class FixedLevel(ws.PhaserSystem):
        def GetPowerLevel(self):
            called.append(1)
            return self.PP_LOW

    def build(mp):
        # The phaser systems constructed as the subclass (T20 slice 20-Xb X-6).
        from engine.appc import subsystems
        return built_as.constructing(subsystems, "PhaserSystem", FixedLevel)

    def setup(w, mp):
        g = w.ships["Galaxy"].GetPhaserSystem()
        assert type(g) is FixedLevel
        assert _sm.get(g, '_power_level') == g.PP_HIGH  # owned (Stage 7b): the row

    def script(w, t):
        if t == 0:
            g = w.ships["Galaxy"].GetPhaserSystem()
            g.SetSingleFire(0)
            g.StartFiring(w.ships["Vorcha"])

    real = nc.k2_phasers
    during = []

    def k2_spy(*a, **kw):
        n = len(called)
        out = real(*a, **kw)
        during.append(len(called) - n)
        return out
    monkeypatch.setattr(nc, "k2_phasers", k2_spy)
    nat, counts = _native_only(monkeypatch, GALAXY_VORCHA, script, 60,
                               setup=setup, build=build)
    assert _calls(nat, "beam_contact")
    assert counts["k2_records"] == 60, counts
    assert not _refusals(counts), counts
    assert during and not any(during), during


# ── A target (or walked ship) whose class K2 never saw (Ruling C2, item 2) ──

def _aim_galaxy_at_a_rowless(mp, w, cls):
    """Every Galaxy bank's `_target` set to a `cls` ship that never got a
    row (built with registration off): an object of a class K2 never saw
    has no row, so its banks' `_target` reads -2 in the mirror."""
    with mp.context() as m:
        m.setattr(nc, "register", lambda *a, **k: None)
        ghost = cls()
    assert handle_of(ghost) is None     # never seen: no row, no class flags
    system = w.ships["Galaxy"].GetPhaserSystem()
    for i in range(system.GetNumWeapons()):
        _sm.put(system.GetWeapon(i), _target=ghost)
    w.ghost = ghost         # kept alive for the step


def test_a_swapped_ship_class_is_walked_by_its_row(
        monkeypatch):
    """The Vor'cha's class is swapped after it registered (no reclassify)
    to one overriding GetRadius from outside the engine: not honoured
    (Stage 3b), the Vor'cha is walked by its row and the step stays native
    with nothing refused."""
    from engine.appc.ships import ShipClass

    class Bigger(ShipClass):
        def GetRadius(self):
            return 2.0 * ShipClass.GetRadius(self)

    def patch(mp, w):
        mp.setattr(w.ships["Vorcha"], "__class__", Bigger)

    counts = _one_native_step(monkeypatch, patch)
    assert counts["k2_records"] > 0, counts
    assert not _refusals(counts), counts


def test_a_rowless_target_refuses_the_banks_aimed_at_it(monkeypatch):
    """A target of a class K2 never saw (it has no row): every Galaxy bank
    aimed at it is refused (stale_row: the mirror cannot name the target),
    each skipped this tick; the Vor'cha's step is native."""
    from engine.appc.ships import ShipClass

    class Unseen(ShipClass):
        pass

    def patch(mp, w):
        _aim_galaxy_at_a_rowless(mp, w, Unseen)

    counts = _one_native_step(monkeypatch, patch)
    assert counts["k2_records"] > 0, counts
    assert set(_refusals(counts)) == {"stale_row"}, counts


# ── host_io._h: none (no trace hooks) or a test double (Ruling C2, item 3) ──

def test_no_host_bindings_traces_nothing(monkeypatch):
    """host_io._h None (bindings not built, or a headless context): Python's
    ray_trace_mesh returns None for every instance, so a target with one
    takes the sphere tier; the kernel is told (ctx "trace" False) and must
    land on the same points natively."""

    def setup(w, mp):
        w.ships["Vorcha"].SetRadius(3.0)
        mp.setattr(host_io, "_h", None)

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().SetSingleFire(0)
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 90,
                              instances=_tracked, setup=setup)
    centre = _hx(nat.ships["Vorcha"].GetWorldLocation())
    points = [c[4] for c in _calls(nat, "beam_contact") if c[2] == "Vorcha"]
    assert points and all(p != centre for p in points), points
    _native_ran(counts)
    assert counts["k2_refusals"]["resolve_hit"] == 0, counts


def test_a_host_bindings_test_double_is_not_honoured(monkeypatch):
    """host_io._h replaced by a test double (its own instance_translation
    and ray_trace_mesh): the kernel's installed trace is the REAL
    renderer's, and the double does not send the step to Python (spec Part
    A, phase 6 A3): its hit is never the one damaged."""

    class FakeHost:
        """The real bindings, but for the two calls the trace makes."""

        def __getattr__(self, name):
            return getattr(_h, name)

        def instance_translation(self, iid):
            return (0.0, 0.0, 0.0)

        def ray_trace_mesh(self, iid, origin, direction, max_dist):
            traced.append(iid)
            return (20.0, 255.0, 15.0), (0.0, 1.0, 0.0), 1.0

    traced = []

    def setup(w, mp):
        mp.setattr(host_io, "_h", FakeHost())

    def script(w, t):
        if t == 0:
            w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])

    nat, counts = _native_only(monkeypatch, GALAXY_VORCHA, script, 90,
                               instances=_tracked, setup=setup)
    hit = _hx(TGPoint3(20.0, 255.0, 15.0))
    points = {c[4] for c in _calls(nat, "hit_present") if c[2] == "Vorcha"}
    assert points and hit not in points, points
    assert traced == []
    _native_ran(counts)
    assert not _refusals(counts), counts


def test_forget_rows_forgets_the_seen_classes():
    """The conftest's mirror wipe (forget_rows, then combat_clear) leaves
    nothing holding a class it had a row of: a test's class, here, does not
    outlive its test. (Registration once kept every class with a row in a
    list, `_k2_seen`; it went with T20 slice 20-E, and nothing else may
    take its place.)"""
    import gc
    import weakref
    from engine.appc import ship_lifecycle
    from engine.appc.ships import ShipClass
    from engine.core import ids

    class _TestOnlyShip(ShipClass):
        def GetWorldRotation(self):     # a stood-in name, from a test
            return ShipClass.GetWorldRotation(self)

    nc.configure({})
    ship = _TestOnlyShip()
    assert handle_of(ship) is not None      # the class had a row
    ref = weakref.ref(_TestOnlyShip)
    for h, o in nc.row_objects():
        if getattr(o, "GetParentShip", lambda: None)() is ship:
            ids.unregister(o.GetObjID())
    ids.unregister(ship.GetObjID())
    ship_lifecycle.forget(ship)
    del ship, o
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    del _TestOnlyShip
    gc.collect()
    assert ref() is None


# ── Posed parts (native-combat posed parts, Task 4) ─────────────────────────
#
# A Galaxy whose phaser banks sit on a forced "probe part" (an explicit
# physical parent; headless there are no part boxes, so the name is taken as
# given) beams natively from the pushed pose table and part slots; a lock on
# a Bird of Prey's wing cannon (in cruise) is aimed at natively.

_HINGE = part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0)
#: A Bird of Prey ahead of the Vor'cha's bow (the Vor'cha faces -Y).
LOCK_ON_BOP = SCRIPTED_GALAXY_VORCHA + (
    ("BoP", "birdofprey", (20.0, 160.0, 15.0), 0.0, "ships.BirdOfPrey"),)


def _pose_galaxy_phasers(galaxy):
    articulation.force_part_pose(galaxy, "probe part", _HINGE)
    phasers = galaxy.GetPhaserSystem()
    for i in range(phasers.GetNumWeapons()):
        physical_parents.property_of(
            phasers.GetWeapon(i)).SetPhysicalParent("probe part")


def _moved(ship, sub):
    """`sub`'s mount, carried by its part, is off its rest point."""
    p = sub.GetPosition()
    rest = (p.x, p.y, p.z)
    q = articulation.part_transform_point(
        ship, rest, prop=physical_parents.property_of(sub))
    return tuple(q) != rest


def _port_cannon(bop):
    return bop.GetPulseWeaponSystem().GetWeapon(0)


def test_posed_ship_beams_natively(monkeypatch):
    """Every phaser bank of the Galaxy sits on a posed part: strip centres
    and arc mounts are posed natively, per tick equal to Python, and no
    ship goes to Python."""
    moved = []

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            _pose_galaxy_phasers(g)
            sys_ = g.GetPhaserSystem()
            moved.extend(_moved(g, sys_.GetWeapon(i))
                         for i in range(sys_.GetNumWeapons()))
            sys_.SetSingleFire(0)
            sys_.StartFiring(v)
        elif t == 20:
            w.ships["Vorcha"].GetPhaserSystem().StartFiring(w.ships["Galaxy"])

    nat, counts = _replay(monkeypatch, SCRIPTED_GALAXY_VORCHA, script,
                              240)
    assert moved and all(moved), moved
    assert any(c[3] == "Galaxy" for c in _calls(nat, "beam_contact")), \
        "the posed Galaxy never hit"
    _native_ran(counts)
    assert not _refusals(counts), counts
    assert counts["k2_refusals"]["part_stale"] == 0, counts
    assert counts["k2_posed"]["banks"] > 0, counts


def test_lock_on_posed_ship_needs_no_aim_ask(monkeypatch):
    """The Vor'cha locks a Bird of Prey's wing cannon in cruise: the aim
    point (and the arc aim) is the posed mount on the lock's own ship,
    computed natively -- no refusal."""
    moved = []

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        if t == 0:
            articulation.force_pose(bop, "cruise")
            moved.append(_moved(bop, _port_cannon(bop)))
            v.SetTarget(bop)
            v.SetTargetSubsystem(_port_cannon(bop))
            v.GetPhaserSystem().SetSingleFire(0)
            v.GetPhaserSystem().StartFiring(bop)

    nat, counts = _replay(monkeypatch, LOCK_ON_BOP, script, 200)
    assert moved and all(moved), moved
    assert any(c[2] == "BoP" for c in _calls(nat, "beam_contact"))
    _native_ran(counts)
    assert not _refusals(counts), counts
    assert counts["k2_refusals"]["aim_point"] == 0, counts
    assert counts["k2_posed"]["lock_aims"] > 0, counts


@pytest.mark.parametrize("case", ["ship", "lock"])
def test_stale_slot_is_refused_part_stale(monkeypatch, case):
    """With no step boundary resolving the slots for K2, every one stays
    unresolved there: a posed firing ship's bank ("ship") or a lock on a
    posed ship ("lock") is refused with reason part_stale -- never a stale
    part read, never Python (Stage 3b: that bank, or that ship, skipped
    this tick). Native only: the Python reference resolves its own slots.
    (K1 resolves at its own entry and fires: a posed ship with stale slots
    does not fire at all since fire control went native only, M8.4; K2 then
    sees the slots stale -- the generation bumped after the pump -- and
    resolves none.)"""
    # The C driver's step boundary resolves the slots (by name), then its
    # TEST-ONLY hook point "k2.after_part_resolve" bumps the generation:
    # every slot K2 reads is stale again (kernel_drivers.h, THE K2 STEP 6).
    _driver_hook(monkeypatch, "k2.after_part_resolve", nc.bump_part_gen)

    def script(w, t):
        g, v, bop = w.ships["Galaxy"], w.ships["Vorcha"], w.ships["BoP"]
        if t == 0:
            if case == "ship":
                _pose_galaxy_phasers(g)
                g.GetPhaserSystem().StartFiring(v)
            else:
                articulation.force_pose(bop, "cruise")
                v.SetTarget(bop)
                v.SetTargetSubsystem(_port_cannon(bop))
                v.GetPhaserSystem().StartFiring(bop)

    _nat, counts = _native_only(monkeypatch, LOCK_ON_BOP, script, 120)
    assert counts["k2_records"] == 120, counts
    assert counts["k2_refusals"]["part_stale"] > 0, counts
    assert counts["k2_refusals"]["aim_point"] == 0, counts


def test_resolve_runs_at_step_boundary(monkeypatch):
    """The part slots are resolved at every step boundary a kernel reads
    them after: the step scan (K3), the held-weapon pump (K1), StartFiring's
    system session (K1, inside gl.ai) and the phaser step (K2). The
    generation is bumped right before each of them, so a missing boundary
    reads part_stale; none may."""
    # The K2 driver is C (T20 slice 20-I1a), and so is the step scan (T20
    # slice 20-I2b), and the K1 entry calls the C sweep (T20 slice 20-I3a):
    # no Python frame names them, so their resolves are their own TEST-ONLY
    # counters'.
    k2_before = _h.test_part_resolve_sites()["k2"]
    scan_before = _h.test_part_resolve_sites()["step_scan"]
    k1_before = _h.test_part_resolve_sites()["k1_entry"]
    update_all = projectiles.update_all
    pump = host_loop._pump_held_weapons

    def update_then_bump(*a, **kw):
        hits = update_all(*a, **kw)
        nc.bump_part_gen()          # between K3 and the K1 pump
        return hits

    def pump_then_bump(*a, **kw):
        pump(*a, **kw)
        nc.bump_part_gen()          # between the K1 pump and K2

    monkeypatch.setattr(projectiles, "update_all", update_then_bump)
    monkeypatch.setattr(host_loop, "_pump_held_weapons", pump_then_bump)

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        nc.bump_part_gen()          # before the step scan
        if t == 0:
            articulation.force_pose(bop, "cruise")
            v.SetTarget(bop)
            v.SetTargetSubsystem(_port_cannon(bop))
            nc.bump_part_gen()      # before a StartFiring session
            v.GetPhaserSystem().StartFiring(bop)
            cannons = bop.GetPulseWeaponSystem()
            cannons.SetSingleFire(0)
            nc.bump_part_gen()
            cannons.StartFiring(v)

    nat, counts = _replay(monkeypatch, LOCK_ON_BOP, script, 120)
    # K1's entries (the pump, StartFiring's sessions), the step scan and the
    # phaser step each resolve through their C site.
    assert _h.test_part_resolve_sites()["k1_entry"] > k1_before
    assert _h.test_part_resolve_sites()["step_scan"] > scan_before
    assert _h.test_part_resolve_sites()["k2"] > k2_before
    assert any(c[2] == "BoP" for c in _calls(nat, "beam_contact"))
    _native_ran(counts)
    assert counts["k2_refusals"]["part_stale"] == 0, counts
    assert counts["k2_refusals"]["aim_point"] == 0, counts
    assert counts["k2_posed"]["lock_aims"] > 0, counts
    assert counts["k1_no_fire"]["part_stale"] == 0, counts
    assert counts["k1_no_fire"]["decision"] == 0, counts
    assert counts["k1_posed"]["walks"] > 0, counts


# ── Manual Aim on a posed target (posed parts, Task 4b) ──────────────────────


def _wing_pick(bop, part="left wing", frac=(0.5, 0.5, 0.5)):
    """A Manual Aim pick on a Bird of Prey wing: a point inside that part's
    box the box rule gives to it, and no subsystem's mount (so _RESOLVE
    finds none and the pick is authored=False)."""
    from engine.appc import part_severance
    lo, hi = articulation.part_boxes_for("birdofprey")[part]
    p = tuple(a + f * (b - a) for a, b, f in zip(lo, hi, frac))
    assert art_members.live_part(bop, None, p, False, None) == part, p
    assert part_severance.authored_mount_subsystem(bop, p) is None, p
    return p


def _manual_moved(bop, p):
    return tuple(articulation.part_transform_point(bop, p,
                                                   authored=False)) != p


@pytest.mark.parametrize("wings", ["settled", "transition"])
def test_manual_aim_on_posed_target_native(monkeypatch, wings):
    """The Galaxy's Manual Aim pick sits on a Bird of Prey's wing (swung for
    cruise, or swinging home tick by tick): the aim point is the pick as a
    plain body point (fire control native only, M5), natively -- no
    refusal -- also after the pick moves mid-fight, and per tick equal to
    Python."""
    moved = []

    def script(w, t):
        g, bop = w.ships["Galaxy"], w.ships["BoP"]
        if t == 0:
            articulation.force_pose(bop, "cruise")
            if wings == "transition":
                bop.SetTarget(g)            # red: home over the rig's 2 s
            g.SetTarget(bop)
            p = _wing_pick(bop)
            moved.append(_manual_moved(bop, p))
            g.set_manual_target_offset(TGPoint3(*p))
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(bop)
        elif t == 40:
            p = _wing_pick(bop, "left wing01", (0.4, 0.6, 0.5))
            moved.append(_manual_moved(bop, p))
            g.set_manual_target_offset(TGPoint3(*p))
        if wings == "transition":
            step_articulation(bop, DT)

    nat, counts = _replay(monkeypatch, LOCK_ON_BOP, script, 100)
    assert moved and all(moved), moved
    assert any(c[2] == "BoP" for c in _calls(nat, "beam_contact"))
    _native_ran(counts)
    assert not _refusals(counts), counts
    assert counts["k2_refusals"]["aim_point"] == 0, counts


# ── Review fixes (posed parts, Task 4 fix round 1) ──────────────────────────

def test_a_generation_bump_before_the_step_heals(monkeypatch):
    """The part-map generation bumped right before the phaser step (any
    trigger may move a part between steps): K2 re-resolves the step's ships
    at its own entry (resolve_stale_part_slots), so the posed Galaxy's bank
    slots are current for its walk -- no part_stale refusal -- and the step
    equals Python."""
    real = nc.k2_phasers
    bumps = []

    def bump_then_k2(*a, **kw):
        nc.bump_part_gen()
        bumps.append(1)
        return real(*a, **kw)
    monkeypatch.setattr(nc, "k2_phasers", bump_then_k2)

    def script(w, t):
        g, bop = w.ships["Galaxy"], w.ships["BoP"]
        if t == 0:
            _pose_galaxy_phasers(g)
            articulation.force_pose(bop, "cruise")
            g.SetTarget(bop)
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(bop)

    nat, counts = _replay(monkeypatch, LOCK_ON_BOP, script, 60)
    assert bumps
    assert any(c[2] == "BoP" for c in _calls(nat, "beam_contact"))
    _native_ran(counts)
    assert counts["k2_refusals"]["part_stale"] == 0, counts
    assert counts["k2_posed"]["banks"] > 0, counts


def test_an_unnameable_lock_is_refused_aim_point(monkeypatch):
    """A lock the mirror cannot name (no row: forget_rows, 3e Task 6): the
    aim point cannot be read, so each of the Vor'cha's banks is refused
    (aim_point: it does not fire this tick) from then on; never Python.
    Native only: the Python reference has no rows."""

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        cannon = _port_cannon(bop)
        if t == 0:
            articulation.force_pose(bop, "cruise")
            v.SetTarget(bop)
            v.SetTargetSubsystem(cannon)
            v.GetPhaserSystem().SetSingleFire(0)
            v.GetPhaserSystem().StartFiring(bop)
        elif t == 60:
            forget_row(cannon)

    nat, counts = _native_only(monkeypatch, LOCK_ON_BOP, script, 120)
    hits = [c[1] for c in _calls(nat, "beam_contact") if c[2] == "BoP"]
    assert hits and max(hits) <= 61, hits
    _native_ran(counts)
    # C runtime phase 2 Task 11: forget_row parks the banks too; a lock
    # whose referent is gone reads None after it (the hits above stop),
    # not an aim-point refusal.
    assert counts["k2_posed"]["lock_aims"] > 0, counts


# ── Round trips Task 3: resting contacts batched, offline stops logged ──────
#
# A resting contact (`flush_dwell <= 0`, presentation only): the kernel
# queues it, in walk order, with its power level, shields answer, instance
# and view offset as they were at contact time, and the queue is presented
# once, after DONE (combat_k2_drain; spec 2026-11-02 §4.3-4.4): every one
# natively by the drain itself since Stage 9+10 Task E1 (native/src/host/
# k2_present.h; the Python batch and beam_contact are gone). An offline
# system whose banks are all idle is stopped with the system's five writes
# and each bank's StopFiring writes, logged.

def _spy_k2_records(mp, log):
    """Log every K2 record as it is returned (DONE: the only kind since
    Stage 3b) -- ("DONE", None) -- and every drain: ("DRAIN", [(flush,
    level, shields) of each rest queued for it (combat_k2_rests, TEST-ONLY,
    read before it)], how many it presented)."""
    names = {v: k for k, v in _h.combat_k2_kinds().items()}
    real, real_drain = _h.combat_k2_next, _h.combat_k2_drain

    def spy():
        rec = real()
        log.append((names[rec[0]], None))
        return rec

    def drain_spy():
        before = _h.combat_k2_counts()["k2_present_native"]
        queued = _h.combat_k2_rests()
        out = real_drain()
        log.append(("DRAIN", [(e[13], e[14], e[12]) for e in queued],
                    _h.combat_k2_counts()["k2_present_native"] - before))
        return out
    _driver_hook(mp, "k2.next", spy)
    _driver_hook(mp, "k2.drain", drain_spy)


def _mark_contacts(w, mp, log):
    """Each resting contact the drain presents also marks the record log
    (native arm; the presentation observer's "k2_rest", made inside the
    drain, so before its DRAIN row), so a test sees where the
    presentations ran among the records."""
    def mark(kind, *a):
        if kind == "k2_rest" and w.native:
            log.append(("beam_contact", w.n))
    presentation_observer.add(mp, mark)


def _spy_presentation(w, mp):
    """What a hull contact presents, into the compared call log: every hit
    VFX spawn, with its arguments. (Every shield hit, Python's and the
    drain's native ones, is in the log already: World._spy.)"""
    from engine.appc import hit_vfx
    spawn = hit_vfx.spawn

    def spawn_spy(position, **kw):
        w.calls.append(("vfx", w.n, _hx(position), _hx(kw.get("normal")),
                        repr(kw.get("severity")), kw.get("weapon_kind"),
                        kw.get("spark_count"), repr(kw.get("body_point")),
                        w.label(kw.get("pSet"))))
        return spawn(position, **kw)

    mp.setattr(hit_vfx, "spawn", spawn_spy)

    # A HIT_PRESENT's hull visual (native in both arms since Stage 9+10
    # Task D5): the row spawn_spy logged for the deleted dispatch's
    # hit_vfx.spawn. A K2 rest's ("k2_rest" first) stays out, as before.
    source = [None]

    def native(kind, *a):
        if kind in ("k2_rest", "hit_present"):
            source[0] = kind
        elif kind == "hit_vfx" and source[0] == "hit_present":
            (position, normal, severity, _iid, body, _bn, weapon_kind,
             spark_count, pset) = a
            w.calls.append((
                "vfx", w.n, _hx(TGPoint3(*position)),
                _hx(None if normal is None else TGPoint3(*normal)),
                repr(hit_vfx.Severity(severity)), weapon_kind, spark_count,
                repr(None if body is None else tuple(body)), w.label(pset)))
    presentation_observer.add(mp, native)


def test_resting_contacts_presented_after_the_steps_last_record(
        monkeypatch):
    """A volley each way, the Vor'cha's shields up and then down. Each
    tick's resting contacts are presented after the step's one record,
    DONE, inside its one drain, every one natively (Stage 9+10 Task E1):
    the drain presents each queued rest, none comes back to Python, and
    each tick's rests are the oracle's, in walk order -- the same contact
    inputs (beam_contact's arguments) as the reference step makes."""
    log = []
    _spy_k2_records(monkeypatch, log)

    def setup(w, mp):
        _spy_presentation(w, mp)
        _mark_contacts(w, mp, log)

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(v)
        elif t == 20:
            v.GetPhaserSystem().SetSingleFire(0)
            v.GetPhaserSystem().StartFiring(g)
        elif t == 90:
            v.GetShields().TurnOff()

    nat, counts = _replay(
        monkeypatch, GALAXY_VORCHA, script, 160, instances=_tracked,
        setup=setup, also=lambda w: {"contacts": [
            tuple(c) for c in _calls(w, "beam_contact")]})
    assert _calls(nat, "vfx") and _calls(nat, "shield_hit"), nat.calls[:10]
    _native_ran(counts)
    assert not _refusals(counts), counts
    resting = _calls(nat, "beam_contact")
    native = counts.get("k2_present_native", 0)
    assert native > 0 and len(resting) == native, (counts, len(resting))
    assert counts.get("k2_batched_contacts", 0) == native, counts
    assert counts.get("k2_present_python", 0) == 0, counts
    assert counts.get("k2_present_gone", 0) == 0, counts
    assert {r[0] for r in log} == {"DONE", "DRAIN", "beam_contact"}, \
        log[:10]
    # Every presentation follows the step's DONE, inside its drain: each
    # DRAIN row is preceded by one mark per rest it presented, and those by
    # the DONE; nothing is presented between records.
    drained = 0
    for i, row in enumerate(log):
        if row[0] != "DRAIN":
            continue
        n = len(row[1])
        assert row[2] == n, row
        assert all(f == 0.0 for f, _l, _s in row[1]), row
        assert [r[0] for r in log[i - n:i]] == ["beam_contact"] * n
        assert log[i - n - 1][0] == "DONE", log[i - n - 1:i + 1]
        drained += n
    assert drained == len(resting) == sum(
        1 for r in log if r[0] == "beam_contact")
    assert max(len(r[1]) for r in log if r[0] == "DRAIN") > 1, log[:20]
    # Walk order: each tick's rests are the reference's, the same inputs in
    # the same order (shielded ones included: ShieldedContact rows), held
    # in order in the case (`contacts`; the calls hold them as a multiset).


def _lit_volley(w):
    """The Galaxy's banks that hold the Vor'cha, lit by hand with beams on:
    the walk's earlier banks rest, its last one pulses on the first tick."""
    v = w.ships["Vorcha"]
    for bank in w.lit:
        _light(bank, v, countdown=0.0)
        _sm.put(bank, _dwell=0.0)
    _sm.put(w.lit[-1], _dwell=0.6)          # past the flush: pulses at once


def _lit_setup(w, mp):
    g, v = w.ships["Galaxy"], w.ships["Vorcha"]
    banks = _banks_in_arc(g, v)
    assert len(banks) >= 2, banks
    w.lit = banks


def test_rest_keeps_level_and_shields_from_contact_time(monkeypatch):
    """Review Focus. The pulse's handler (after_hit) drops the Galaxy's
    phasers to PP_LOW and the Vor'cha's shields -- at the tick boundary,
    where the pulse's HIT_PRESENT is delivered in both arms (Stage 3b: no
    handler runs inside the walk). The earlier banks' resting contacts are
    presented from the values the kernel's queue took at contact time
    (PP_HIGH, on the shields), equal to Python's."""
    log = []
    _spy_k2_records(monkeypatch, log)

    def setup(w, mp):
        _spy_presentation(w, mp)
        _lit_setup(w, mp)
        w.dropped = []

        def drop(w):
            if not w.dropped:
                w.dropped.append(w.n)
                g = w.ships["Galaxy"].GetPhaserSystem()
                g.SetPowerLevel(g.PP_LOW)
                w.ships["Vorcha"].GetShields().TurnOff()
        w.after_hit.append(drop)

    def script(w, t):
        if t == 0:
            _lit_volley(w)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 3,
                             setup=setup)
    _native_ran(counts)
    assert nat.dropped == [1]
    rest = len(nat.lit) - 1
    first = [c for c in nat.calls if c[1] == 1
             and c[0] in ("beam_contact", "hit_present")]
    assert [c[0] for c in first[:rest + 1]] == \
        ["beam_contact"] * rest + ["hit_present"], first
    assert all(c[-1] == _hx(True) for c in first[:rest]), first
    drain = next(r for r in log if r[0] == "DRAIN")
    ws_ = nat.ships["Galaxy"].GetPhaserSystem()
    assert [(lvl, sh) for _f, lvl, sh in drain[1]][:rest] == \
        [(ws_.PP_HIGH, True)] * rest, drain
    assert ws_.GetPowerLevel() == ws_.PP_LOW


def test_rest_keeps_level_from_contact_time_on_the_hull(monkeypatch):
    """The carried power level alone, on the hull branch. The Vor'cha's
    shields are off from the start, so every resting contact takes the hull
    path, where tick_damage (PHASER_INTENSITY_SCALE[level]) sets the flash
    and its spark burst; the pulse's handler (at the tick boundary) only
    drops the Galaxy's phasers to PP_LOW. The rests are presented from the
    level the queue took at contact time (PP_HIGH): their beam_contact rows
    (tick_damage by .hex()) and the hit VFX they spawn equal Python's."""
    log = []
    _spy_k2_records(monkeypatch, log)

    def setup(w, mp):
        _spy_presentation(w, mp)
        _lit_setup(w, mp)
        w.ships["Vorcha"].GetShields().TurnOff()
        w.dropped = []

        def drop(w):
            if not w.dropped:
                w.dropped.append(w.n)
                g = w.ships["Galaxy"].GetPhaserSystem()
                g.SetPowerLevel(g.PP_LOW)
        w.after_hit.append(drop)

    def script(w, t):
        if t == 0:
            _lit_volley(w)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 3,
                             setup=setup)
    _native_ran(counts)
    assert nat.dropped == [1]
    ws_ = nat.ships["Galaxy"].GetPhaserSystem()
    assert host_loop.PHASER_INTENSITY_SCALE[ws_.PP_HIGH] != \
        host_loop.PHASER_INTENSITY_SCALE[ws_.PP_LOW]
    rest = len(nat.lit) - 1
    first = [c for c in nat.calls if c[1] == 1
             and c[0] in ("beam_contact", "hit_present")]
    assert [c[0] for c in first[:rest + 1]] == \
        ["beam_contact"] * rest + ["hit_present"], first
    # The hull branch, and compared (not a ShieldedContact).
    assert all(c[-1] == _hx(False) and not isinstance(c, ShieldedContact)
               for c in first[:rest]), first
    drain = next(r for r in log if r[0] == "DRAIN")
    assert [(lvl, sh) for _f, lvl, sh in drain[1]][:rest] == \
        [(ws_.PP_HIGH, False)] * rest, drain
    assert ws_.GetPowerLevel() == ws_.PP_LOW


def test_rest_on_target_killed_later_in_step_presents_once(monkeypatch):
    """Review Focus 1 (ruling Q4). The pulse's handler kills the Vor'cha
    (SetDead, at the tick boundary) after the earlier banks' contacts were
    queued: each still presents exactly once, on the dead target, and
    nothing raises; the next tick the banks see a dead target and present
    nothing more."""

    def setup(w, mp):
        _lit_setup(w, mp)
        w.killed = []

        def kill(w):
            if not w.killed:
                w.killed.append(w.n)
                w.ships["Vorcha"].SetDead()
        w.after_hit.append(kill)

    def script(w, t):
        if t == 0:
            _lit_volley(w)

    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 3,
                             setup=setup)
    _native_ran(counts)
    assert nat.killed == [1]
    rest = len(nat.lit) - 1
    at = [c[1] for c in _calls(nat, "beam_contact")]
    assert at == [1] * rest, at
    assert (counts["k2_present_native"], counts["k2_present_python"]) == (
        rest, 0), counts


# A drained rest naming a freed object: skipped and counted natively
# (k2_present_gone), tests/unit/test_presentation_observer_rows.py (Stage
# 9+10 Task E1; the Python batch and its re-raise are gone).


def test_abandoned_step_presents_nothing_next_step(monkeypatch):
    """Review Focus 3. A Python error inside the drain (here the TEST-ONLY
    presentation observer raising on the tick's first rest: the drain is
    native since Stage 9+10 Task E1, and only the observer or walk.live can
    raise in it) ends the drain: the rests after it are not presented,
    run_k2 abandons the session, the queue is gone, and the next tick's
    drain presents only its own."""

    class Boom(Exception):
        pass

    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k2_abandon")
        try:
            _lit_setup(w, mp)
            raised = []

            def boom(kind, *a):
                if kind == "k2_rest" and not raised:
                    raised.append(w.n)
                    raise Boom()
            presentation_observer.add(mp, boom)
            log = []
            _spy_k2_records(mp, log)
            with pytest.raises(Boom):
                w.tick(before=lambda w: _lit_volley(w))
            assert raised == [1]
            assert not _h.combat_k2_open()
            assert _h.combat_k2_rests() == []
            before = nc.counts()["k2_batched_contacts"]
            del log[:]
            w.tick()
            queued = nc.counts()["k2_batched_contacts"] - before
            drains = [r for r in log if r[0] == "DRAIN"]
            assert len(drains) == 1 \
                and len(drains[0][1]) == drains[0][2] == queued > 0
            assert [c[1] for c in _calls(w, "beam_contact")
                    if c[1] == 2] == [2] * queued
        finally:
            w.close()


class _Loop:
    def __init__(self, log, label):
        self.log, self.label = log, label

    def Stop(self):
        self.log.append(self.label)


def test_firing_bank_on_offline_system_is_logged_with_loop_stop(
        monkeypatch):
    """A bank lit by hand on a phaser system that is off: the stop has a
    FIRING bank, so besides its logged writes it queues the bank's
    LOOP_STOP (combat fire events Task 4), and the loop sound stops at the
    scope's end -- exactly as often, at the same ticks, ON as OFF -- with no
    SYSTEM_STOP record. The ticks after it, every bank idle, log only."""
    log = []
    _spy_k2_records(monkeypatch, log)
    stops = {}

    def script(w, t):
        g = w.ships["Galaxy"].GetPhaserSystem()
        if t == 0:
            stops[w.native] = w.stops = []
            g.TurnOff()
        if t in (10, 25):
            bank = _banks_in_arc(w.ships["Galaxy"], w.ships["Vorcha"])[0]
            _light(bank, w.ships["Vorcha"])
            bank._loop_handle = _Loop(stops[w.native], (w.n, w.label(bank)))

    # The loop stops are held in the case (the reference arm's, equal).
    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, script, 40,
                          also=lambda w: {"stops": w.stops})
    assert stops[True] == [(11, stops[True][0][1]),
                           (26, stops[True][0][1])], stops
    # The spy saw the walk (a positive control for the zero: T20 slice
    # 20-Xa, 20-I1a review Y M1; with the hook disarmed this passed).
    assert any(r[0] == "DONE" for r in log), log
    assert sum(1 for r in log if r[0] == "SYSTEM_STOP") == 0, log
    assert counts.get("k2_logged_system_stop", 0) > 0, counts
    assert counts["k2_logged_firing_system_stop"] == 2, counts
    assert counts["k2_entries"]["LOOP_STOP"] == 2, counts


@pytest.mark.parametrize("where", ["system_class", "system_instance",
                                   "bank_class", "bank_instance"])
def test_a_patched_stop_firing_is_not_honoured(monkeypatch, where):
    """The StopFiring an offline stop stands in for -- the phaser system's
    and each bank's -- patched on the class or on an instance is not
    obeyed: K2's native stop logs its writes and never calls it, while the
    Python reference arm does. The class guard was K1's (k1_overridden),
    deleted with fire control's Python copy (fire control native only,
    M8.7); the instance scan K2's (spec Part A, phase 6 follow-up 3, Task
    2: K2's ship scan reads no instance dict)."""
    calls = {}

    def counting(real, key):
        def f(self, *args):
            calls[key].append(self.GetName())
            return real(self, *args)
        return f

    def script(w, t):
        g = w.ships["Galaxy"].GetPhaserSystem()
        if t == 0:
            key = w.native
            calls[key] = []
            g.TurnOff()
            bank = g.GetWeapon(0)
            if where == "system_class":
                patch = counting(ws.PhaserSystem.StopFiring, key)
                monkeypatch.setattr(ws.PhaserSystem, "StopFiring", patch)
                reached = ws.PhaserSystem.StopFiring
            elif where == "system_instance":
                f = counting(ws.PhaserSystem.StopFiring, key)
                patch = lambda *a: f(g, *a)  # noqa: E731
                monkeypatch.setattr(g, "StopFiring", patch, raising=False)
                reached = g.StopFiring
            elif where == "bank_class":
                patch = counting(ws.PhaserBank.StopFiring, key)
                monkeypatch.setattr(ws.PhaserBank, "StopFiring", patch)
                reached = ws.PhaserBank.StopFiring
            else:
                f = counting(ws.PhaserBank.StopFiring, key)
                patch = lambda: f(bank)  # noqa: E731
                monkeypatch.setattr(bank, "StopFiring", patch, raising=False)
                reached = bank.StopFiring
            # A Python caller reaches the patch (what the reference arm's
            # calls showed), so the native arm's [] below is meaningful.
            assert reached is patch, (where, reached)
        if t == 29:
            monkeypatch.undo()

    _replay(monkeypatch, GALAXY_VORCHA, script, 30)
    if False in calls:      # a recording run: the reference arm
        if where.startswith("bank"):
            # C runtime phase 2 Task 11: the system's StopFiring is C and
            # calls each bank's C function, in the reference arm too.
            assert calls[False] == [], calls
        else:
            assert len(calls[False]) >= 25, calls
    assert calls[True] == [], calls          # not obeyed


def test_raise_in_the_drain_stops_it_then_the_fight_goes_on(monkeypatch):
    """Review Focus 2. A Python error inside the drain (the TEST-ONLY
    observer raising on one tick's first rest; Stage 9+10 Task E1: there is
    no Python batch to finish the others) propagates at once: the rests
    after it that tick are not presented, the session is abandoned after
    DONE (every write already applied: the mirror equals Python), the queue
    is gone, and the fight goes on natively."""
    raise_at = 40

    class Boom(Exception):
        pass

    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k2_raise")
        try:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(v)
            tried = []

            def boom(kind, *a):
                if kind != "k2_rest":
                    return
                tried.append(w.n)
                if w.n == raise_at and tried.count(raise_at) == 1:
                    raise Boom()
            presentation_observer.add(mp, boom)
            log = []
            _spy_k2_records(mp, log)
            for _ in range(raise_at - 1):
                w.tick()
            del log[:]
            with pytest.raises(Boom):
                w.tick()
            assert not _h.combat_k2_open()
            assert [r[0] for r in log] == ["DONE"], log
            assert _h.combat_k2_rests() == []
            assert tried.count(raise_at) == 1
            assert nc.counts()["k2_present_python"] == 0
            # ... and the fight goes on natively.
            before = nc.counts()["k2_records"]
            w.tick()
            assert nc.counts()["k2_records"] > before
            assert tried.count(raise_at + 1) > 0
        finally:
            w.close()


@pytest.mark.parametrize("entry", ["combat_k2_next", "combat_k2_end",
                                   "combat_k2_abandon", "combat_k2_drain"])
def test_reentrant_k2_call_during_delivery_fails_loudly(monkeypatch, entry):
    """After the walk, inside combat_k2_next, the binding appends the
    record's queue entries, resolving each entry's handles to the objects it
    holds (combat_write_apply.h, WriteApplier::live). Nothing is written to
    Python there any more (Stage 3b: weapon fields; Stage 3d: every value a
    damage pulse writes), but the resolution may still run Python: a
    context registry that is not the row object table (None) is asked
    through its `.get` (combat_write_apply.cc registry_get). Here the
    session's context holds a hooked registry answering as the table does
    (native_combat.row_object), the first pulse on the Vor'cha's hull
    queues an entry naming the hull (REPAIR_ADD, the hull below max), and
    the hooked registry's `.get` for the hull's handle
    calls combat_k2_next / _end / _abandon / _drain, which would step, free
    or drain the session under the append: each must raise the delivery
    protocol error instead (THE DELIVERY guard, K2Delivering, up for the
    entry append); the session is abandoned and the next tick runs
    natively."""
    seen = []
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k2_reenter")
        try:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            v.GetShields().TurnOff()        # the pulses reach the hull
            hull = v.GetHull()
            hull_h = handle_of(hull)
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(v)

            class Hooked:
                asked = 0

                def get(self, key, default=None):
                    Hooked.asked += 1
                    if (key == hull_h and not seen
                            and _h.combat_k2_open()):
                        try:
                            getattr(_h, entry)()
                        except RuntimeError as e:
                            seen.append(str(e))
                            raise
                        seen.append("re-entered")
                    o = nc.row_object(key)
                    return default if o is None else o

            # The C driver's applier context takes its resolver from the
            # TEST-ONLY hook point "k2.applier_resolver" (T20 slice 20-I1a).
            with monkeypatch.context() as hooked:
                _driver_hook(hooked, "k2.applier_resolver", Hooked)
                with pytest.raises(RuntimeError, match="deliver"):
                    for _ in range(600):
                        w.tick()
            assert Hooked.asked > 0
            assert len(seen) == 1 and "deliver" in seen[0], seen
            assert not _h.combat_k2_open()
            before = nc.counts()["k2_records"]
            w.tick()                                # the next tick runs
            assert nc.counts()["k2_records"] > before
            assert not _h.combat_k2_open()
        finally:
            w.close()


def test_damage_pulse_handler_starts_another_ships_k1_session(monkeypatch):
    """Final review, Review Focus 2. A damage pulse's handler (after_hit, at
    the tick boundary where its HIT_PRESENT is delivered: Stage 3b, no
    handler runs inside the walk) pulls another ship's trigger --
    StartFiring, whose immediate update_weapons runs a K1 session -- while
    a third ship's offline phaser stop is logged writes in the step. Per
    tick, every call, event and field equals the Python arm (presentation
    as a multiset)."""
    log = []
    _spy_k2_records(monkeypatch, log)
    ships = GALAXY_VORCHA + (("Dark", "vorcha", (-30.0, -240.0, 0.0), 0.0),)

    def setup(w, mp):
        _spy_presentation(w, mp)
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        w.ships["Dark"].GetPhaserSystem().TurnOff()
        w.lit = _banks_in_arc(g, v)
        assert len(w.lit) >= 2, w.lit
        w.started = []

        def start_other(w):
            if w.started:
                return
            w.started.append(w.n)
            vs = w.ships["Vorcha"].GetPhaserSystem()
            vs.SetSingleFire(0)
            vs.StartFiring(w.ships["Galaxy"])
        w.after_hit.append(start_other)

    def script(w, t):
        if t == 0:
            v = w.ships["Vorcha"]
            for bank in w.lit:
                _light(bank, v, countdown=0.0)
                _sm.put(bank, _dwell=0.0)
            _sm.put(w.lit[-1], _dwell=0.6)          # past the flush: pulses at once

    nat, counts = _replay(monkeypatch, ships, script, 60, setup=setup)
    _native_ran(counts)
    assert nat.started == [1]
    assert next(r for r in log if r[0] == "DRAIN")[1], log[:4]
    assert counts["k2_logged_system_stop"] > 0, counts
    assert counts["k1_records"] > 0, counts
    assert any(e[0] == "ET_WEAPON_FIRED" and e[1].startswith("Vorcha/")
               for e in nat.events), nat.events[:20]


# ── Combat fire events, Task 4: K2's firing stops are queued ────────────────

def _sound_log(mp, log, w):
    """Each bank sound as it is delivered: a play makes a loop handle (as a
    registered fire sound would) whose Stop is logged; the real
    _stop_loop_sound then stops and clears it."""
    def play(bank):
        log.append(("play", w.label(bank)))
        bank._loop_handle = _Loop(log, ("stop", w.label(bank)))
    hit_present_spy.on_fire_sound(mp, play)


def test_lit_by_k1_and_stopped_by_k2_in_one_scope_plays_then_stops(
        monkeypatch):
    """Review Focus 1. Inside one scope a Galaxy's StartFiring lights its
    banks (K1 natively: FIRE_SOUND queued), the trigger is let go with the
    banks lit, its target dies, and the phaser step stops every lit bank (K2 natively: logged writes and LOOP_STOP
    queued, no BANK_STOP record). At the scope's end each loop plays, then
    stops -- none left playing -- exactly as the Python reference with the
    same scope."""
    from engine.appc import effect_queue as eq
    logs, counts = {}, None
    # The native run, its sound log held to this test's case of
    # k2_kernel_vectors.json.gz; a recording run runs the Python reference
    # first.
    for native in ((False, True) if bv.recording("k2_kernel") else (True,)):
        with monkeypatch.context() as mp:
            w = World(mp, native, GALAXY_VORCHA, "k2_rf1_%d" % native)
            try:
                log = logs[native] = []
                _sound_log(mp, log, w)
                g, v = w.ships["Galaxy"], w.ships["Vorcha"]
                g.GetPhaserSystem().SetSingleFire(0)
                with eq.scope():
                    g.GetPhaserSystem().StartFiring(v)
                    phasers = g.GetPhaserSystem()
                    banks = [phasers.GetWeapon(i)
                             for i in range(phasers.GetNumWeapons())]
                    lit = [b for b in banks if _sm.get(b, '_firing', None)]
                    assert lit, "nothing lit"
                    # The trigger released (the pump leaves the system to
                    # `cb.phasers`), the banks still lit; the target dies.
                    _sm.put(phasers, _fire_held=False)
                    v.SetDead(1)
                    host_loop._advance_combat(list(w.order), DT,
                                              ship_instances=w.instances,
                                              push_render_data=False)
                    assert log == []        # nothing delivered mid-scope
                assert not any(_sm.get(b, '_firing', None) for b in lit)
                assert all(b.__dict__.get("_loop_handle") is None
                           for b in banks)
                if native:
                    counts = nc.counts()
            finally:
                w.close()
    bv.answers("k2_kernel", bv.case_name(), logs[True], logs.get(False))
    plays = [x for x in logs[True] if x[0] == "play"]
    assert plays and len(logs[True]) == 2 * len(plays)
    for name in {lbl for _k, lbl in plays}:
        assert [k for k, lbl in logs[True] if lbl == name] == ["play", "stop"]
    assert counts["k2_logged_bank_stop"] >= len(plays), counts
    assert counts["k2_entries"]["LOOP_STOP"] >= len(plays), counts
    assert counts["k1_entries"]["FIRE_SOUND"] == len(plays), counts


def test_a_k2_session_outside_the_scope_delivers_at_its_end(monkeypatch):
    """Ruling F3 for K2: `cb.phasers` run with no scope open (a tool, a
    test) opens the session's own deferral, so its LOOP_STOPs are delivered
    when the K2 session ends -- nothing left queued for a later tick."""
    from engine.appc import effect_queue as eq
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k2_outside")
        try:
            log = []
            _sound_log(mp, log, w)
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            bank = _banks_in_arc(g, v)[0]
            _light(bank, v)
            bank._loop_handle = _Loop(log, ("stop", w.label(bank)))
            v.SetDead(1)
            assert not eq.deferring()
            assert nc.k2_phasers(list(w.order), DT, w.instances)
            assert _h.combat_effect_size() == 0
            assert log == [("stop", w.label(bank))]
            assert bank._loop_handle is None
            assert nc.counts()["k2_logged_bank_stop"] == 1
        finally:
            w.close()


# ── THE DAMAGE PULSE (native damage, Task 4; Stage 3b §3.2) ─────────────────
#
# Every scenario above lands its pulses natively (the World observes the
# hits as their HIT_PRESENT delivers them). These pin the pulse itself, and
# that neither a spy on combat.apply_hit nor a patched method is obeyed.

def _native_hits(w, mp):
    """No setup left to do: the World observes the hits through spy_hits
    and nothing gates the kernel's pulses (kept for the tests' setup)."""


def _volley(w, t):
    if t == 0:
        w.ships["Galaxy"].GetPhaserSystem().SetSingleFire(0)
        w.ships["Galaxy"].GetPhaserSystem().StartFiring(w.ships["Vorcha"])
    elif t == 20:
        w.ships["Vorcha"].GetPhaserSystem().StartFiring(w.ships["Galaxy"])


def test_pulses_land_in_the_walk(monkeypatch):
    nat, counts = _replay(monkeypatch, GALAXY_VORCHA, _volley, 240,
                             setup=_native_hits)
    assert _calls(nat, "hit_present")
    assert any(e[0] == "ET_WEAPON_HIT" for e in nat.events)
    _native_ran(counts)
    assert counts["k2_native_pulses"] > 0, counts
    assert not _refusals(counts), counts


def test_a_spy_on_apply_hit_is_not_obeyed(monkeypatch):
    """A spy on combat.apply_hit is no longer obeyed (Stage 3b §4.2, the
    Appc contract): every pulse lands natively and the spy never sees a
    phaser hit in the native arm (the reference arm's Python calls it)."""
    seen = []

    def setup(w, mp):
        real = combat.apply_hit

        def spy(*a, _w=w, **kw):
            seen.append((_w.native, kw.get("weapon_type")))
            return real(*a, **kw)
        mp.setattr(combat, "apply_hit", spy)
        # A Python caller of combat.apply_hit reaches the spy (what the
        # reference arm's phaser hits showed).
        assert combat.apply_hit is spy

    _nat, counts = _replay(monkeypatch, GALAXY_VORCHA, _volley, 240,
                               setup=setup)
    assert counts["k2_native_pulses"] > 0, counts
    assert not _refusals(counts), counts
    if any(not native for native, _k in seen):     # a recording run
        assert (False, "phaser") in seen, seen[:5]
    assert (True, "phaser") not in seen, seen[:5]


def test_a_patched_damage_method_on_the_target_is_not_honoured(monkeypatch):
    """Spec Part A (phase 6 follow-up 3: no per-tick patch scan): the
    Vor'cha shadows IsImmuneToDamage (a ShipClass method the hit stands in
    for) on its instance, and its shield generator ApplyDamage (a
    ShieldSubsystem one: the shielded hit drains a face through it).
    Neither is obeyed natively: every pulse lands in the walk (no
    hand-back) and the native arm never calls either; the reference arm
    calls both. Both spies return the stock answer, so the arms still
    agree."""
    seen = []

    def setup(w, mp):
        _native_hits(w, mp)
        ship = w.ships["Vorcha"]
        shields = ship.GetShields()
        for obj, name in ((ship, "IsImmuneToDamage"),
                          (shields, "ApplyDamage")):
            # ApplyDamage went with combat._apply_hit (C runtime phase 2
            # Task 12): its stock answer is the frozen reference's ramp,
            # which the reference arm calls the instance patch in place of.
            from tests.helpers import oracle_apply_hit
            stock = (getattr(type(obj), name, None)
                     or oracle_apply_hit.shield_apply_damage)

            def patched(*a, _o=obj, _stock=stock, _w=w, _n=name):
                seen.append((_n, _w.native))
                return _stock(_o, *a)
            mp.setattr(obj, name, patched, raising=False)
            # A Python caller reaches the patch (what the reference arm's
            # calls showed); IsImmuneToDamage, a pure read, is called once.
            assert getattr(obj, name) is patched, name
        ship.IsImmuneToDamage()
        assert seen.pop() == ("IsImmuneToDamage", w.native), seen

    _nat, counts = _replay(monkeypatch, GALAXY_VORCHA, _volley, 240,
                               setup=setup)
    assert not _refusals(counts), counts
    assert counts["k2_native_pulses"] > 0, counts
    if seen:                                       # a recording run
        assert ("IsImmuneToDamage", False) in seen, seen  # the reference's
        assert ("ApplyDamage", False) in seen, seen
    assert all(not native for _n, native in seen), seen


def test_a_patched_bank_method_is_not_honoured(monkeypatch):
    """Spec Part A (phase 6 follow-up 3, Task 2: K2's ship scan reads no
    instance dict): GetMaxDamage shadowed on the instance of each Galaxy
    bank that fires. The Galaxy is walked natively (no RUN_PYTHON) and
    every pulse applied natively, with the mirrored maximum (none comes back
    as a CONTACT record for _phaser_contact's damage branch, the only damage
    reader of the patch); the reference arm calls the patch. (The native
    arm may still call it: a resting contact the drain returns is presented
    by Python's beam_contact, whose spark size reads GetMaxDamage.) The spy
    returns the stock answer, so the arms still agree."""
    seen = []

    def setup(w, mp):
        _native_hits(w, mp)
        for bank in _banks_in_arc(w.ships["Galaxy"], w.ships["Vorcha"]):
            stock = type(bank).GetMaxDamage

            def patched(_b=bank, _w=w):
                seen.append(_w.native)
                return stock(_b)
            mp.setattr(bank, "GetMaxDamage", patched, raising=False)
            # A Python caller reaches the patch (what the reference arm's
            # calls showed): one call of the pure read.
            bank.GetMaxDamage()
            assert seen.pop() == w.native, seen

    _nat, counts = _replay(monkeypatch, GALAXY_VORCHA, _volley, 240,
                               setup=setup)
    _native_ran(counts)
    assert not _refusals(counts), counts
    assert counts["k2_native_pulses"] > 0, counts
    if seen:                                       # a recording run
        assert False in seen, seen                  # the reference's


def test_a_patched_ship_method_is_not_honoured(monkeypatch):
    """... and the same on the ship: GetTargetSubsystem shadowed on the
    Galaxy's instance. The Galaxy is walked natively (no RUN_PYTHON) and
    its pulses applied natively; the native arm never calls the patch, the
    reference arm does."""
    seen = []

    def setup(w, mp):
        _native_hits(w, mp)
        ship = w.ships["Galaxy"]
        stock = type(ship).GetTargetSubsystem

        def patched(_s=ship, _w=w):
            seen.append(_w.native)
            return stock(_s)
        mp.setattr(ship, "GetTargetSubsystem", patched, raising=False)
        # A Python caller reaches the patch (what the reference arm's calls
        # showed): one call of the pure read.
        ship.GetTargetSubsystem()
        assert seen.pop() == w.native, seen

    _nat, counts = _replay(monkeypatch, GALAXY_VORCHA, _volley, 240,
                               setup=setup)
    _native_ran(counts)
    assert not _refusals(counts), counts
    assert counts["k2_native_pulses"] > 0, counts
    if seen:                                       # a recording run
        assert False in seen, seen                  # the reference's
    assert True not in seen, seen
