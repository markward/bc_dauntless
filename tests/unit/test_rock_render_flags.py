"""Rock surface flag (rock-class spec §2): rocks never emit hull-hit smoke."""
import App
from tests.unit.test_rock_class import _make

from engine.appc import hull_hit_smoke
from engine.appc.math import TGPoint3


class _Script:
    """P's test-only script: every roll passes, so the ONLY thing that can
    suppress an emit is the rock check."""
    values = (0,)


def test_hull_smoke_skips_rocks(monkeypatch):
    """HIT_PRESENT's native smoke gates (Stage 9+10 Task D5): a rock (its
    row's is_rock) never smokes, before the roll."""
    import _dauntless_host as _h
    from engine.appc import hit_feedback
    from tests.helpers import contract_vectors as cv
    from tests.helpers.hit_present_spy import present
    draws, emits = [], []
    cv.install_p_log(monkeypatch, draws, _Script())
    monkeypatch.setattr(hull_hit_smoke, "_emit_smoke",
                        lambda *a: emits.append(a))
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    rock = _make(App.GENUS_ASTEROID)
    iid = _h.create_instance(0)
    try:
        present(ship=rock, source=None, point=TGPoint3(0, 0, 0),
                normal=TGPoint3(0, 0, 1), damage=50.0, absorbed_hull=50.0,
                weapon_type="torpedo", ship_instances={rock: iid})
    finally:
        _h.destroy_instance(iid)
    assert emits == []
    assert draws == [], "the rock check comes before the roll"
