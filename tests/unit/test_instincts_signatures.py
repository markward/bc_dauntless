"""Each temperament makes a visibly different wing decision from Default in
the same situation (spec 2026-11-13-species-instincts-design.md section 1).
Every test builds a context, asserts Default's pick explicitly, then the
temperament's pick on a fresh copy of the same context."""
import pytest

from engine.instincts import temperaments
from engine.wings import dials, decisions
from engine.wings.assess import ShipView


def V(name, x=0.0, hull=1.0, shield=1.0, power=1.0, faces=(), target=None):
    return ShipView(name, (x, 0.0, 0.0), hull, shield, power, None, False,
                    target, faces)


def setup_function(_):
    dials.reset()
    decisions.reset_registry()


def _pick(build, temperament):
    """The decision name `temperament` picks on a fresh context."""
    t = temperaments.get(temperament)
    ctx = build()
    ctx.score_mult = dict(t.score_mult)
    with dials.overlay(t.dials):
        return decisions.pick(ctx).name


def _withdraw():
    ms = [V("a", hull=0.2), V("b", 5, hull=0.2)]
    en = [V("x1", 50), V("x2", 60), V("x3", 70)]
    return decisions.Context(members=ms, anchor=ms[0], enemies=en,
                             armed_strength=3.0, now=100.0)


def _ferengi_odds():
    # ours 2 vs theirs 3 (0.67): above Default's withdraw_odds 0.4 and
    # wing_frac 0.5 gates, below Ferengi's 0.9 and 0.85.
    ms = [V("a"), V("b", 5)]
    en = [V("x1", 50), V("x2", 60), V("x3", 70)]
    return decisions.Context(members=ms, anchor=ms[0], enemies=en,
                             armed_strength=2.5, now=100.0)


def _light_fire():
    p = V("p", 5)
    ms = [V("a"), p]
    return decisions.Context(members=ms, anchor=ms[0],
                             enemies=[V("e", 30, target="p")],
                             protectees=[p], rates={"p": 0.10})


def _faces(left):
    f = [0.9] * 6
    f[4] = left
    return tuple(f)


def _disable_and_focus():
    ms = [V("a", power=5.0), V("b", 5, power=5.0)]
    en = [V("weak", 40, power=0.1, faces=_faces(0.1)),
          V("big", 60, power=10.0)]
    return decisions.Context(members=ms, anchor=ms[0], enemies=en,
                             slot_eligible=5)


def _slightly_stronger():
    ms = [V("a", power=5.0), V("b", 5, power=5.0)]
    return decisions.Context(members=ms, anchor=ms[0],
                             enemies=[V("e", 50, power=6.0)])


def _strays():
    ms = [V("a"), V("b", 200), V("c", 200)]
    return decisions.Context(members=ms, anchor=ms[0],
                             enemies=[V("e", 50)])


def test_klingon_never_withdraws():
    assert _pick(_withdraw, "Default") == "withdraw"
    assert _pick(_withdraw, "Klingon") != "withdraw"


def test_dominion_never_withdraws():
    assert _pick(_withdraw, "Default") == "withdraw"
    assert _pick(_withdraw, "Dominion") != "withdraw"


def test_ferengi_withdraws_where_default_fights():
    assert _pick(_ferengi_odds, "Default") == "swarm_weakest"
    assert _pick(_ferengi_odds, "Ferengi") == "withdraw"


def test_romulan_protects_under_lighter_fire():
    assert _pick(_light_fire, "Default") == "swarm_weakest"
    assert _pick(_light_fire, "Romulan") == "protect"


def test_federation_prefers_focus_face():
    assert _pick(_disable_and_focus, "Default") == "disable"
    assert _pick(_disable_and_focus, "Federation") == "focus_face"


def test_kessok_disables_a_stronger_target():
    assert _pick(_slightly_stronger, "Default") == "swarm_weakest"
    assert _pick(_slightly_stronger, "Kessok") == "disable"


def test_cardassian_regroups_sooner():
    assert _pick(_strays, "Default") == "swarm_weakest"
    assert _pick(_strays, "Cardassian") == "regroup"


@pytest.mark.parametrize("build", [
    _withdraw, _ferengi_odds, _light_fire, _disable_and_focus,
    _slightly_stronger, _strays])
def test_default_matches_no_instincts(build):
    ctx = build()
    plain = decisions.pick(ctx).name
    assert _pick(build, "Default") == plain
