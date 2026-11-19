"""The stock-faithful hull-hit smoke puff: its gates (native since Stage 9+10
Task D5, HIT_PRESENT's body: native/src/host/hit_present.h) and its one
callout, hull_hit_smoke._emit_smoke (the SDK CreateSmokeHigh recipe).

Each hit is a real ship with a real headless instance (an identity pose at
the origin: the body anchor is the hit point itself), delivered as
combat.apply_hit hands it over; P is SCRIPTED through native P's test-only
script (contract_vectors.install_p_log: rand(n) answers v % n), so a roll's
outcome is fixed, and its draws are counted through the draw log."""
import types

import pytest

from engine.appc import hit_feedback, hull_hit_smoke, particles
from engine.appc.math import TGPoint3
from tests.helpers import contract_vectors as cv
from tests.helpers import game_clock
from tests.helpers.hit_present_spy import (  # noqa: F401  (iids: fixture)
    iids, present, ship as make_ship)


class _Script:
    """P's test-only script: each draw answers the next value (mapped into
    its range, v % n for rand(n)), the cycle `values` repeating."""

    def __init__(self, values):
        self.values = tuple(values)


def _use(monkeypatch, values):
    """Script P with `values`; returns the draw log (one ["P", method,
    args] per draw)."""
    log = []
    cv.install_p_log(monkeypatch, log, _Script(values))
    return log


@pytest.fixture
def captured(monkeypatch):
    """Capture the CreateSmokeHigh call args; return a dict updated on emit."""
    box = {}

    def fake_create(fVelocity, fLife, fSize, pEmitFrom, kEmitPos, kEmitDir,
                    pAttachTo):
        box.update(dict(fVelocity=fVelocity, fLife=fLife, fSize=fSize,
                        emit_from=pEmitFrom, emit_pos=kEmitPos,
                        emit_dir=kEmitDir, attach_to=pAttachTo))
        controller = types.SimpleNamespace(
            SetInheritsVelocity=lambda on: box.__setitem__("inherit", on))
        return types.SimpleNamespace(
            GetController=lambda: controller,
            Start=lambda: box.__setitem__("started", True))

    fake_effects = types.SimpleNamespace(CreateSmokeHigh=fake_create)
    monkeypatch.setitem(__import__("sys").modules, "Effects", fake_effects)
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    return box


@pytest.fixture(autouse=True)
def _clear_throttle(monkeypatch):
    hull_hit_smoke.reset()
    game_clock.pin(monkeypatch, 0.0)
    yield
    hull_hit_smoke.reset()


@pytest.fixture
def ship():
    return make_ship("Smoked")


def _hit(ship, weapon, iid=None, *, normal=TGPoint3(0.0, 1.0, 0.0),
         source=None, instances=True):
    """One hull hit (no shields): HIT_PRESENT delivered."""
    present(ship=ship, source=source, point=TGPoint3(5.0, 6.0, 7.0),
            normal=normal, damage=50.0, subsystem=None,
            absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=50.0,
            sub_transition=None,
            ship_instances=({ship: iid} if instances and iid is not None
                            else ({} if instances else None)),
            weapon_type=weapon)


def test_torpedo_emits_below_threshold(captured, monkeypatch, ship, iids):
    # roll 1 < 2  -> emit ; then fLife roll 5 -> 2.0 + 0.5
    _use(monkeypatch, [1, 5])
    _hit(ship, "torpedo", iids())
    assert captured.get("started") is True
    assert captured["fVelocity"] == 0.2
    assert captured["fSize"] == 0.3
    assert captured["fLife"] == pytest.approx(2.5)
    assert captured["emit_pos"] == (5.0, 6.0, 7.0)     # body-frame anchor
    assert captured["emit_dir"] == (0.0, 1.0, 0.0)
    assert captured["emit_from"] is ship
    assert captured["inherit"] == 0                    # released into world space


def test_the_recipe_builds_in_the_scope_and_starts_outside_it(monkeypatch):
    """The SDK recipe draws GetRandomNumber, so it builds inside the
    presentation scope; Start() runs outside it, so nothing it dispatches
    inline can draw gameplay from P (presentation RNG final review M5)."""
    from engine.appc import presentation_rng
    seen = {}

    def fake_create(*_a):
        seen["built_in_scope"] = presentation_rng.in_scope()
        controller = types.SimpleNamespace(SetInheritsVelocity=lambda on: None)
        return types.SimpleNamespace(
            GetController=lambda: controller,
            Start=lambda: seen.__setitem__("started_in_scope",
                                           presentation_rng.in_scope()))

    monkeypatch.setitem(__import__("sys").modules, "Effects",
                        types.SimpleNamespace(CreateSmokeHigh=fake_create))
    hull_hit_smoke._emit_smoke("ship", (0.1, 0.2, 0.3), (0.0, 0.0, 1.0))
    assert seen == {"built_in_scope": True, "started_in_scope": False}


def test_torpedo_silent_at_threshold(captured, monkeypatch, ship, iids):
    _use(monkeypatch, [2])                     # 2 >= 2 -> no emit
    _hit(ship, "torpedo", iids())
    assert "started" not in captured


def test_phaser_threshold_is_three(captured, monkeypatch, ship, iids):
    _use(monkeypatch, [2, 0])                  # 2 < 3 -> emit
    _hit(ship, "phaser", iids())
    assert captured.get("started") is True


def test_unknown_weapon_never_emits(captured, monkeypatch, ship, iids):
    log = _use(monkeypatch, [0])
    _hit(ship, None, iids())
    assert "started" not in captured
    assert log == [], "no roll for a weapon with no threshold"


def test_detail_below_medium_suppresses(captured, monkeypatch, ship, iids):
    """The effect level is a constant (HIGH: particles.
    EffectController_GetEffectLevel) pushed at hit_feedback's import; a
    lower one pushed suppresses the puff before the roll."""
    monkeypatch.setattr(particles, "EffectController_GetEffectLevel",
                        lambda: particles.EffectController.LOW)
    hit_feedback._install_native()
    try:
        log = _use(monkeypatch, [0])
        _hit(ship, "torpedo", iids())
    finally:
        monkeypatch.undo()
        hit_feedback._install_native()
    assert "started" not in captured
    assert log == []


def test_missing_normal_skips(captured, monkeypatch, ship, iids):
    _use(monkeypatch, [0, 0])
    _hit(ship, "torpedo", iids(), normal=None)
    assert "started" not in captured


def test_no_instance_skips(captured, monkeypatch, ship):
    log = _use(monkeypatch, [0, 0])
    _hit(ship, "torpedo", None)                # a map without the ship
    assert "started" not in captured
    assert len(log) == 1, "the roll comes before the instance check"


def test_ship_instances_none_skips(captured, monkeypatch, ship):
    _use(monkeypatch, [0, 0])
    _hit(ship, "torpedo", None, instances=False)
    assert "started" not in captured


def test_a_rock_never_smokes(captured, monkeypatch, iids):
    from engine.appc import native_combat
    from engine.rocks.rock import RockClass
    rock = make_ship("Rock")
    rock.__class__ = RockClass
    native_combat.reclassify(rock)
    rock._become_rock()
    log = _use(monkeypatch, [0, 0])
    _hit(rock, "torpedo", iids())
    assert "started" not in captured and log == []


# ── Beam throttle ──────────────────────────────────────────────────────────
# A continuous phaser presents a hit once per TICK, so the roll ran 60x/s
# where stock BC's PhaserHullHit handler sees one hull-hit event per 0.5 s
# beam pulse. Each passing roll starts a 10.3 s emitter, so the artefact
# compounds into a permanent smoke stream.


@pytest.fixture
def emits(monkeypatch, captured):
    got = []
    monkeypatch.setattr(hull_hit_smoke, "_emit_smoke",
                        lambda *a: got.append(a))
    _use(monkeypatch, [0])                     # every roll passes
    return got


def test_sustained_beam_rolls_once_per_interval(emits, ship, iids):
    """A 1 s beam at 60 Hz gets 3 rolls (t=0, 0.5, 1.0), not 61."""
    iid, attacker = iids(), make_ship("Attacker", 50.0)
    for tick in range(61):
        game_clock.set_time(tick / 60.0)
        _hit(ship, "phaser", iid, source=attacker)
    assert len(emits) == 3


def test_beam_throttle_is_per_attacker(emits, ship, iids):
    """Two ships beaming the same target each get their own pulse cadence --
    being swarmed must look worse than being hit by one attacker."""
    iid = iids()
    _hit(ship, "phaser", iid, source=make_ship("A", 50.0))
    _hit(ship, "phaser", iid, source=make_ship("B", 90.0))
    assert len(emits) == 2


def test_beam_throttle_is_per_target(emits, iids):
    a, b = make_ship("TA"), make_ship("TB", 40.0)
    ia, ib = iids(), iids()
    attacker = make_ship("Attacker", 80.0)
    present_both = [(a, ia), (b, ib)]
    for s, i in present_both:
        _hit(s, "phaser", i, source=attacker)
    assert len(emits) == 2


def test_torpedoes_are_not_throttled(emits, ship, iids):
    """Torpedoes already arrive at stock's event rate -- one hit per
    discrete impact -- so a salvo landing inside one interval must still
    puff per hit. Only the per-tick beam path is the artefact."""
    iid, attacker = iids(), make_ship("Attacker", 50.0)
    for _ in range(5):
        _hit(ship, "torpedo", iid, source=attacker)
    assert len(emits) == 5


def test_reset_clears_beam_throttle(emits, ship, iids):
    iid, attacker = iids(), make_ship("Attacker", 50.0)
    _hit(ship, "phaser", iid, source=attacker)
    _hit(ship, "phaser", iid, source=attacker)
    assert len(emits) == 1
    hull_hit_smoke.reset()
    _hit(ship, "phaser", iid, source=attacker)
    assert len(emits) == 2


def test_throttle_gates_before_the_roll(captured, monkeypatch, ship, iids):
    """The throttle must run BEFORE the probability roll, so a suppressed
    tick does not consume a draw. Rolling first and throttling after would
    emit on ~every interval instead of ~30% of them."""
    monkeypatch.setattr(hull_hit_smoke, "_emit_smoke", lambda *a: None)
    log = _use(monkeypatch, [0])
    iid, attacker = iids(), make_ship("Attacker", 50.0)
    _hit(ship, "phaser", iid, source=attacker)
    draws_after_first = len(log)
    _hit(ship, "phaser", iid, source=attacker)   # same interval -> throttled
    assert draws_after_first == 1
    assert len(log) == draws_after_first


def test_emitted_puff_lives_in_world_space(monkeypatch):
    """Puffs must be released into world space, not pinned to the ship.

    Stock attaches the smoke geometry to the SET's world-space effect root
    (`pSet.GetEffectRoot()`), so a moving hull leaves a trail. Our particle
    pass expresses "particle lives in world space" as inherit == 0: it
    back-projects the emitter's motion out of each particle via
    `- emit_vel_world * (1 - inherit) * age` (particle_pass.cc). Stock
    CreateSmokeHigh's own `SetInheritsVelocity(1)` cancels that term,
    pinning every puff to the ship's current transform (the cloud rides the
    hull).

    Uses the REAL Effects factory + particle controller, so this asserts the
    value the renderer actually consumes.
    """
    _use(monkeypatch, [5])
    particles.reset()
    hull_hit_smoke._emit_smoke("ship", (0.1, 0.2, 0.3), (0.0, 0.0, 1.0))
    assert particles.active_count() == 1
    assert particles.active()[0]._inherit == 0.0
