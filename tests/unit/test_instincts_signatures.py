"""Each temperament makes a visibly different wing decision from Default in
the same situation (spec 2026-11-13-species-instincts-design.md section 1).
Every test builds a context, asserts Default's pick explicitly, then the
temperament's pick on a fresh copy of the same context."""
import pytest

from engine.instincts import temperaments
import random

from engine.wings import dials, decisions, plans, rotate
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
    # ours 2 vs theirs 3 (0.67): above Default's withdraw_odds 0.4, below
    # Ferengi's 0.9; the wing at 2/3 of its armed strength: above Default's
    # withdraw_wing_frac 0.5, below Ferengi's 0.75.
    ms = [V("a"), V("b", 5)]
    en = [V("x1", 50), V("x2", 60), V("x3", 70)]
    return decisions.Context(members=ms, anchor=ms[0], enemies=en,
                             armed_strength=3.0, now=100.0)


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


def test_klingon_never_withdraws_and_swarms_the_weakest_outnumbered():
    # Outnumbered: swarm_weakest's 0.4 x 3 beats disable's 1.3 x 0.2 (Mark's
    # 2026-12-02 play test: Klingons went weapons-first on a Galaxy).
    assert _pick(_withdraw, "Default") == "withdraw"
    assert _pick(_withdraw, "Klingon") == "swarm_weakest"


def test_dominion_never_withdraws():
    assert _pick(_withdraw, "Default") == "withdraw"
    assert _pick(_withdraw, "Dominion") == "disable"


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


def _rotating_names(temperament):
    """Members that start falling back: 6 ships, two with downed shields."""
    t = temperaments.get(temperament)
    views = [V("w%d" % i, shield=0.1) for i in range(2)]
    views += [V("h%d" % i) for i in range(4)]
    with dials.overlay(t.dials):
        out = rotate.fallback_flags(views, {}, 10.0, set())
    return sorted(n for n, since in out.items() if since is not None)


def test_borg_rotates_at_most_one_ship():
    # Default cap = floor(0.34 * 6) = 2; Borg's rotate_cap_frac 0 leaves the
    # floor of one.
    assert _rotating_names("Default") == ["w0", "w1"]
    assert len(_rotating_names("Borg")) == 1


def _falls_back(temperament):
    t = temperaments.get(temperament)
    views = [V("hurt", hull=0.6, shield=0.4), V("a"), V("b")]
    with dials.overlay(t.dials):
        out = rotate.fallback_flags(views, {}, 10.0, set())
    return out["hurt"] is not None


def test_ferengi_falls_back_sooner():
    assert _falls_back("Default") is False
    assert _falls_back("Ferengi") is True


def _hammered_wingmate():
    # An even fight (ours 3, theirs 3: no ordinary withdraw for Default or
    # Ferengi); wingmate b lost 0.2 of its strength in the window under an
    # attacker in reach.
    ms = [V("a"), V("b", 5), V("c", 10)]
    en = [V("x1", 50, target="b"), V("x2", 60), V("x3", 70)]
    return decisions.Context(members=ms, anchor=ms[0], enemies=en,
                             protectees=ms, rates={"b": 0.2},
                             armed_strength=3.0, now=100.0)


def test_ferengi_sacrifices_a_hammered_wingmate():
    assert _pick(_hammered_wingmate, "Default") == "protect"
    assert _pick(_hammered_wingmate, "Ferengi") == "withdraw"
    t = temperaments.get("Ferengi")
    ctx = _hammered_wingmate()
    with dials.overlay(t.dials):
        assert decisions.Withdraw().choose(ctx).stay == "b"


def _desperate(temperament):
    t = temperaments.get(temperament)
    with dials.overlay(t.dials):
        return plans.desperation([V("a", hull=0.3)], {}, random.Random(1))


def test_borg_is_never_desperate():
    assert _desperate("Default") != {}
    assert _desperate("Borg") == {}


@pytest.mark.parametrize("build", [
    _withdraw, _ferengi_odds, _light_fire, _disable_and_focus,
    _slightly_stronger, _strays, _hammered_wingmate])
def test_default_matches_no_instincts(build):
    ctx = build()
    plain = decisions.pick(ctx).name
    assert _pick(build, "Default") == plain


def test_ferengi_stay_on_first_contact():
    # Outmatched but barely scratched (95% of armed strength): Mark's
    # 2026-12-02 play test saw them turn tail on contact at 0.95.
    ms = [V("a", hull=0.95), V("b", 5, hull=0.95)]
    en = [V("x1", 50), V("x2", 60), V("x3", 70)]

    def build():
        return decisions.Context(members=ms, anchor=ms[0], enemies=en,
                                 armed_strength=2.0, now=100.0)
    assert _pick(build, "Ferengi") != "withdraw"
