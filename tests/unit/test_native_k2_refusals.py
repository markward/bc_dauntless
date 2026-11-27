"""K2 answers or refuses natively (native App layer Stage 3b, Task 3; spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
§3.2, §4.1-§4.6).

The K2 beam kernel no longer stops mid-walk for Python (the old ASK,
CONTACT, RUN_PYTHON, SYSTEM_STOP and BANK_STOP records). A session is one
`combat_k2_next` call returning DONE:

- the stock-reachable questions are answered natively (§4.3): a target
  with no real IsDead (a planet) is dead; a non-ship target's shields never
  block;
- what the mirror cannot represent is a counted refusal,
  `counts()["k2_refusals"][reason]`, logged once per reason, with the
  stated do-nothing outcome (§4.4; e.g. `blocker`: the beam is unblocked);
- the override-only gates are gone (§4.2): a class override is not
  honoured, and a spy on combat.apply_hit no longer sends the pulse back;
- a pulse's damage writes are applied in one batch after the walk, with
  the DONE record (§3.2).
"""
from tests.helpers import sub_members as _sm
import sys

import pytest

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native K2 bindings not built")

from engine import host_loop  # noqa: E402
from tests.helpers import beam_blockers_oracle as beam_blockers  # noqa: E402
from engine.appc import combat  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import driver_hooks  # noqa: E402
from engine.appc import object_lifetime, ship_death  # noqa: E402
from engine.appc.objects import DamageableObject  # noqa: E402
from engine.appc.planet import Planet  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    HullSubsystem, PhaserBank, PhaserSystem, ShieldSubsystem)
from tests.helpers import presentation_observer  # noqa: E402
from tests.helpers.beams import prime_lit_banks  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers.driver_hooks import hook as _driver_hook

DT = 1.0 / 60.0
HULL = 1000.0

#: Every K2 refusal reason (k2_beams.h K2Refusal), zeros included.
REASONS = {"unslotted_ship", "not_ship_class", "part_stale", "stale_row",
           "stub_or_unplaced", "gate", "other", "system_stop", "bank_stop",
           "can_detect", "aim_point", "shields_block", "bubble",
           "resolve_hit", "blocker", "pulse_context",
           "pulse_unrepresentable", "pulse_level", "pulse_fallback"}


@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    App.g_kSystemWrapper.SetRandomSeed(0)
    ship_death.reset()
    object_lifetime.reset()
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    beam_blockers.end_step()
    nc.reset()


def _bank(name, cls=PhaserBank):
    b = cls(name)
    _sm.put(b, _max_charge=5.0)
    _sm.put(b, _charge_level=5.0)
    _sm.put(b, _min_firing_charge=3.0)
    _sm.put(b, _max_damage=100.0)
    _sm.put(b, _max_damage_distance=1000.0)
    _sm.put(b, _max_condition=100.0)
    _sm.put(b, _condition=100.0)
    _sm.put(b, _disabled_percentage=0.25)
    return b


class Scene:
    """One set, ships in step order, native combat on."""

    def __init__(self, tag):
        nc.configure({})
        assert nc._h.combat_live()
        self.tag = tag
        self.set = App.SetClass_Create()
        App.g_kSetManager.AddSet(self.set, tag)
        self.ships = []

    def ship(self, name, at, shielded=False, shields=1000.0):
        ship = ShipClass_Create(name)
        ship.SetTranslateXYZ(*at)
        ship.SetRadius(5.0)
        ship_members.put(ship, _hull=HullSubsystem("Hull"))
        ship.GetHull().SetMaxCondition(HULL)
        ship.GetHull().SetCondition(HULL)
        ss = ShieldSubsystem("Shield Generator")
        for f in range(ShieldSubsystem.NUM_SHIELDS):
            ss.SetMaxShields(f, shields)
        ship.SetShieldSubsystem(ss)
        if shielded:
            ship_members.put(ship, _shield_hull_box=((0.0, 0.0, 0.0), (4.0, 4.0, 4.0)))
        self.set.AddObjectToSet(ship, name)
        self.ships.append(ship)
        return ship

    def arm(self, shooter, bank_cls=PhaserBank):
        sys_ = PhaserSystem("Phasers")
        _sm.put(sys_, _max_condition=100.0)
        _sm.put(sys_, _condition=100.0)
        _sm.put(sys_, _disabled_percentage=0.75)
        sys_.TurnOn()
        bank = _bank("Bank0", bank_cls)
        sys_.AddChildSubsystem(bank)
        shooter.SetPhaserSystem(sys_)
        return sys_, bank

    def fire(self, shooter, target, bank_cls=PhaserBank):
        sys_, bank = self.arm(shooter, bank_cls)
        shooter.SetTarget(target)
        sys_.StartFiring(target=target)
        assert prime_lit_banks(sys_) > 0
        return bank

    def lit_at(self, shooter, target, dwell=0.0):
        """A bank lit with its beam on at `target`, set on the bank itself
        (no held fire: fire control leaves it to the beam step)."""
        _sys, bank = self.arm(shooter)
        _sm.put(bank, _firing=True)
        _sm.put(bank, _beam_on_countdown=0.0)
        _sm.put(bank, _dwell=dwell)
        _sm.put(bank, _target=target)
        return bank

    def tick(self, n=1):
        for _ in range(n):
            host_loop._advance_combat(list(self.ships), dt=DT,
                                      ship_instances=None,
                                      planet_instances={})
            host_loop._combat_tick_boundary()

    def close(self):
        App.g_kSetManager.DeleteSet(self.tag)


@pytest.fixture
def scene():
    s = Scene("k2_refusals")
    yield s
    s.close()


@pytest.fixture
def nexts(monkeypatch):
    """Every combat_k2_next record's kind, in order."""
    log = []
    real = _h.combat_k2_next

    def spy():
        rec = real()
        log.append(rec[0])
        return rec
    _driver_hook(monkeypatch, "k2.next", spy)
    return log


def _refusals():
    return {k: n for k, n in nc.counts()["k2_refusals"].items() if n}


def _hull(ship):
    return ship.GetHull().GetCondition()


def _done():
    return _h.combat_k2_kinds()["DONE"]


# ── Native answers (§4.3) ────────────────────────────────────────────────────

def test_planet_target_is_dead_natively(scene, nexts):
    """A firing bank whose target is a planet (no real IsDead): K2 answers
    "dead" natively, as K1 rules and as Python's truthy stub answered, so
    the bank stops. No ASK (one record a session) and no refusal."""
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    planet = Planet()
    planet.SetTranslateXYZ(0.0, 80.0, 0.0)
    planet.SetRadius(10.0)
    scene.set.AddObjectToSet(planet, "Rock")
    bank = scene.lit_at(shooter, planet)
    scene.tick()
    assert not bank.IsFiring()
    assert nexts == [_done()], nexts
    assert _refusals() == {}


def test_non_ship_target_has_no_shields_natively(scene, nexts, monkeypatch):
    """A bank's beam resting on a plain DamageableObject: its shields never
    block (combat.shields_block's stub chain, answered natively, as the
    beam feed answers it). No ASK, no refusal; the contact is presented
    with shields_block False."""
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    prop = DamageableObject()
    prop.SetTranslateXYZ(0.0, 80.0, 0.0)
    prop.SetRadius(5.0)
    scene.set.AddObjectToSet(prop, "Prop")
    contacts = []

    def on(kind, *a):
        # The drain's resting contact (Stage 9+10 Task E1: presented
        # natively; the presentation observer reports its shields answer).
        if kind == "k2_rest":
            contacts.append(a[8])
    presentation_observer.add(monkeypatch, on)
    scene.lit_at(shooter, prop)
    scene.tick()
    assert nexts == [_done()], nexts
    assert _refusals() == {}
    assert contacts == [False], contacts


# ── Refusals (§4.4) ──────────────────────────────────────────────────────────

def _blocker_scene(scene):
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    blocker = scene.ship("Blocker", (0.0, 50.0, 0.0), shielded=True)
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    scene.fire(shooter, target)
    return blocker, target


def test_row_less_blocker_is_unblocked_and_counted(scene, nexts):
    """A ship in the line has no mirror row (row-less via forget_rows (3e
    Task 6)): the blocker question cannot be
    answered from the mirror, so the beam is unblocked (refusal `blocker`)
    and the target takes the pulse. The row-less ship itself is refused
    whole (`unslotted_ship`)."""
    blocker, target = _blocker_scene(scene)
    forget_row(blocker)
    blocker_hull = _hull(blocker)
    scene.tick()
    assert _hull(target) < HULL
    assert _hull(blocker) == blocker_hull
    assert nexts == [_done()], nexts
    r = _refusals()
    assert r.get("blocker") == 1, r
    assert set(r) <= {"blocker", "unslotted_ship"}, r


def test_the_ship_handles_are_read_before_the_part_resolve(scene, nexts,
                                                         monkeypatch):
    """CC-5 (T20 slice 20-I1a; native/src/host/kernel_drivers.h, THE K2
    STEP): the driver reads the ships' Object handles (step 4) BEFORE the
    step boundary's part resolve (step 6), as the Python driver did. A
    row-less ship (row-less via forget_rows (3e Task 6)) is given its row
    INSIDE K2's own part resolve (the C sweep since T20 slice 20-I3a, spied
    at its interpose point; K2's call told from the pump's and the scan's by the
    driver's TEST-ONLY counter, which moves just before it): it was scanned
    without one, so the walk refuses it (`unslotted_ship`). A scan anywhere
    after the resolve -- before its hook point or after -- would have found
    the row and stepped it."""
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    late = scene.ship("Late", (400.0, 0.0, 0.0))
    forget_row(late)
    scene.fire(shooter, target)
    k2_start = _h.test_part_resolve_sites()["k2"]
    real = nc.resolve_stale_part_slots
    given = []

    def resolve(ships, *a, **kw):
        if not given and _h.test_part_resolve_sites()["k2"] > k2_start:
            _h.native_register(late, "Object")      # K2's resolve: the row
            given.append(nc._h.handle_of(late))
        return real(ships, *a, **kw)
    driver_hooks.hook(monkeypatch, "parts.resolve_stale", resolve)
    scene.tick()
    assert given and given[0] is not None, given
    assert nexts == [_done()], nexts
    assert _refusals().get("unslotted_ship") == 1, _refusals()


def test_refusal_is_logged_once_per_reason(scene, capsys):
    blocker, _target = _blocker_scene(scene)
    forget_row(blocker)
    scene.tick(3)
    assert _refusals()["blocker"] == 3
    err = capsys.readouterr().err
    assert err.count("k2_refusal blocker") == 1, err


# ── Override gates deleted (§4.2) ────────────────────────────────────────────

class _ScriptedBank(PhaserBank):
    """A mod's bank class overriding a name the kernel stands in for."""
    calls = 0

    def IsFiring(self):
        type(self).calls += 1
        return PhaserBank.IsFiring(self)


def test_overridden_bank_class_is_not_honoured(scene, nexts, monkeypatch):
    """The kernel steps a subclassed bank as stock (the Appc contract): the
    ship is not handed to Python, the pulse lands natively, and the
    override is never called by the beam step."""
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    scene.fire(shooter, target, bank_cls=_ScriptedBank)
    _ScriptedBank.calls = 0
    before = nc.counts()["k2_native_pulses"]
    phasers = []
    real = nc.k2_phasers

    def k2_spy(*a, **kw):
        n = _ScriptedBank.calls
        out = real(*a, **kw)
        phasers.append(_ScriptedBank.calls - n)
        return out
    monkeypatch.setattr(nc, "k2_phasers", k2_spy)
    scene.tick()
    assert phasers == [0], phasers
    assert nc.counts()["k2_native_pulses"] > before
    assert _hull(target) < HULL
    assert nexts == [_done()], nexts
    assert _refusals() == {}


def test_apply_hit_spy_does_not_gate_the_pulse(scene, monkeypatch, nexts):
    """A spy on combat.apply_hit (a test's, a mod's) is no longer obeyed:
    the pulse lands natively and the spy never sees it."""
    seen = []
    real = combat.apply_hit

    def spy(*a, **kw):
        seen.append(kw.get("weapon_type"))
        return real(*a, **kw)
    monkeypatch.setattr(combat, "apply_hit", spy)
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    scene.fire(shooter, target)
    scene.tick()
    assert "phaser" not in seen, seen
    assert _hull(target) < HULL
    assert nc.counts()["k2_native_pulses"] > 0
    assert nexts == [_done()], nexts
    assert _refusals() == {}


# ── No Python mid-kernel; damage after the walk (§3.2, Ruling 1) ─────────────

def test_walk_makes_no_python_call(scene, monkeypatch):
    """From the session's first combat_k2_next call to its DONE: no Python
    'call' event, though the walk crossed what used to stop it -- a planet
    target (ASK is_dead), a non-ship's shields (ASK shields_block) and a
    pulse under an apply_hit spy (a CONTACT record for Python). One tick
    first warms the write applier's per-(type, field) kind cache: no weapon
    write is delivered since Stage 3b Task 8, but the damage batch (applied
    inside combat_k2_next once the walk is DONE, before it returns) asks it
    on its first `_condition` of a class; the hooked tick re-lights the same
    beams."""
    monkeypatch.setattr(combat, "apply_hit",
                        lambda *a, **kw: None)          # a foreign spy
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    scene.fire(shooter, target)
    other = scene.ship("Other", (50.0, 0.0, 0.0))
    planet = Planet()
    planet.SetTranslateXYZ(50.0, 80.0, 0.0)
    planet.SetRadius(10.0)
    scene.set.AddObjectToSet(planet, "Rock")
    third = scene.ship("Third", (-50.0, 0.0, 0.0))
    prop = DamageableObject()
    prop.SetTranslateXYZ(-50.0, 80.0, 0.0)
    prop.SetRadius(5.0)
    scene.set.AddObjectToSet(prop, "Prop")
    lit = [scene.lit_at(other, planet), scene.lit_at(third, prop)]
    scene.tick()                                        # the warm-up

    for bank in lit:
        _sm.put(bank, _firing=True)
        _sm.put(bank, _beam_on_countdown=0.0)
    assert prime_lit_banks(shooter.GetPhaserSystem()) > 0
    calls = []
    real = _h.combat_k2_next
    done = _done()

    def hook(frame, event, arg):
        if event == "call" and frame.f_code is not wrapped.__code__:
            calls.append(frame.f_code.co_name)

    ran = []

    def wrapped():
        # On from the first call; off once DONE is returned (or a raise).
        ran.append(1)
        sys.setprofile(hook)
        try:
            rec = real()
        except BaseException:
            sys.setprofile(None)
            raise
        if rec[0] == done:
            sys.setprofile(None)
        return rec
    _driver_hook(monkeypatch, "k2.next", wrapped)
    before = _hull(target)
    try:
        scene.tick()
    finally:
        sys.setprofile(None)
    # The interpose ran (a positive control for the empty list: T20 slice
    # 20-Xa, 20-I1a review Y M1; with the hook disarmed this passed).
    assert ran, "the k2.next interpose never ran"
    assert calls == [], calls
    assert _hull(target) < before
    assert not lit[0].IsFiring()
    assert _refusals() == {}


def test_pulse_damage_lands_after_the_walk(scene, monkeypatch):
    """The session is one combat_k2_next call: the pulse's damage is
    readable once it returns DONE (the walk wrote the row, which owns it),
    the record carries the pulse, and its HIT_PRESENT and WEAPON_HIT
    entries are queued with it."""
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    scene.fire(shooter, target)
    log = []
    real = _h.combat_k2_next

    def spy():
        hull, size = _hull(target), _h.combat_effect_size()
        rec = real()
        log.append((rec[0], hull, _hull(target), _h.combat_effect_size() - size,
                    list(_h.combat_k2_last_hits())))
        return rec
    _driver_hook(monkeypatch, "k2.next", spy)
    scene.tick()
    assert len(log) == 1, log
    kind, before, after, queued, hits = log[0]
    assert kind == _done()
    assert before == HULL
    assert after < HULL
    assert len(hits) == 1, hits
    assert queued >= 2, log           # HIT_PRESENT and WEAPON_HIT
    # No write is applied after the walk: the row owns every value the
    # pulse wrote (Stage 3d), so the counts carry no batch.
    c = nc.counts()
    assert c["k2_native_pulses"] == 1, c
    assert "k2_damage_batches" not in c and "k2_damage_batch_writes" not in c
    assert _refusals() == {}


# ── The protocol ─────────────────────────────────────────────────────────────

def test_k2_session_returns_only_done():
    assert _h.combat_k2_kinds() == {"DONE": 0}
    assert not hasattr(_h, "combat_k2_answer")


def test_counts_name_refusals():
    c = nc.counts()
    for gone in ("k2_python_reasons", "k2_ask_queries", "k2_asks",
                 "k2_python_ships", "k2_pulse_python",
                 "k2_pulse_python_reasons", "k2_python_steps",
                 "k2_python_step_reasons"):
        assert gone not in c, (gone, sorted(c))
    assert set(c["k2_refusals"]) == REASONS
    for name in ("_k2_python_ship", "_k2_python_candidates", "_k2_answer",
                 "_k2_blocker_answer", "_k2_run_contact", "_k2_contact",
                 "_k2_step_fallback", "_kdmg_apply_hit_stock",
                 "_K2_STEP_REASONS"):
        assert not hasattr(nc, name), name


def test_plain_dict_instances_run_natively(scene, nexts):
    """A ship_instances that is a plain mapping no longer sends the step to
    Python (the `instances` stand-down is deleted): its table is sent each
    step."""
    shooter = scene.ship("Shooter", (0.0, 0.0, 0.0))
    target = scene.ship("Target", (0.0, 100.0, 0.0), shields=0.0)
    scene.fire(shooter, target)
    host_loop._advance_combat(list(scene.ships), dt=DT, ship_instances={},
                              planet_instances={})
    host_loop._combat_tick_boundary()
    assert nexts == [_done()], nexts
    assert _hull(target) < HULL


class _K2Kinds:
    """The real module with combat_k2_kinds answering `kinds`."""

    def __init__(self, real, kinds):
        self._real, self._kinds = real, kinds

    def __getattr__(self, name):
        if name == "combat_k2_kinds":
            return lambda: dict(self._kinds)
        return getattr(self._real, name)


def test_a_k2_build_with_asks_fails_the_self_check(monkeypatch):
    """A K2 kernel with any record kind but DONE is a stale build: configure
    raises naming it."""
    nc._unconfigure()
    stale = dict(_h.combat_k2_kinds(), ASK=5)
    monkeypatch.setattr(nc, "_h", _K2Kinds(_h, stale))
    with pytest.raises(RuntimeError, match="self-check.*K2"):
        nc.configure({})
    assert not nc._h.combat_live()
    nc.reset()
    monkeypatch.setattr(nc, "_h", _h)
    nc.configure({})
    assert nc._h.combat_live()
