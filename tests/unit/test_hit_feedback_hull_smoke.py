"""A hit's presentation reaches the hull smoke only when the hull was hit
(HIT_PRESENT's native body, Stage 9+10 Task D5: the smoke gates follow the
hull visual, inside `severity != SHIELD`). P is scripted to pass every roll,
so the smoke's callout (hull_hit_smoke._emit_smoke) is the observable."""
from engine.appc import hit_feedback, hull_hit_smoke
from engine.appc.math import TGPoint3
from tests.helpers import contract_vectors as cv
from tests.helpers.hit_present_spy import (  # noqa: F401  (iids: fixture)
    iids, present, ship as make_ship)


class _Script:
    values = (0,)


def _present(monkeypatch, iids, *, absorbed_shields, absorbed_hull,
             weapon_type):
    calls, draws = [], []
    monkeypatch.setattr(hull_hit_smoke, "_emit_smoke",
                        lambda *a: calls.append(a))
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    cv.install_p_log(monkeypatch, draws, _Script())
    hull_hit_smoke.reset()
    ship = make_ship("Smoked")
    present(ship=ship, source=None,
            point=TGPoint3(1.0, 2.0, 3.0), normal=TGPoint3(0.0, 1.0, 0.0),
            damage=100.0, subsystem=None,
            absorbed_shields=absorbed_shields, absorbed_subsystem=0.0,
            absorbed_hull=absorbed_hull, sub_transition=None,
            ship_instances={ship: iids()}, weapon_type=weapon_type)
    return ship, calls, draws


def test_hull_hit_calls_smoke(monkeypatch, iids):
    ship, calls, draws = _present(monkeypatch, iids, absorbed_shields=0.0,
                                  absorbed_hull=50.0, weapon_type="torpedo")
    assert draws == [["P", "rand", [10]]]
    assert len(calls) == 1
    smoked, body_point, body_normal = calls[0]
    assert smoked is ship
    assert body_point == (1.0, 2.0, 3.0)        # an identity instance
    assert body_normal == (0.0, 1.0, 0.0)


def test_shield_hit_does_not_call_smoke(monkeypatch, iids):
    _ship, calls, draws = _present(monkeypatch, iids, absorbed_shields=100.0,
                                   absorbed_hull=0.0, weapon_type="torpedo")
    assert calls == [] and draws == []
