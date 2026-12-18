from engine.wings import dials, decisions
from engine.wings.assess import ShipView


def V(name, x=0.0, hull=1.0, shield=1.0, power=1.0, wing_id=None, cmd=False,
      faces=()):
    return ShipView(name, (x, 0.0, 0.0), hull, shield, power, wing_id, cmd,
                    None, faces)


def setup_function(_):
    dials.reset()
    decisions.reset_registry()


def _ctx(members, enemies, current=None, anchor=None):
    return decisions.Context(members=members, anchor=anchor or members[0],
                             enemies=enemies, current=current)


def _withdraw_ctx(**kw):
    ms = [V("a", hull=0.2), V("b", 5, hull=0.2)]
    en = [V("x1", 50), V("x2", 60), V("x3", 70)]
    base = dict(members=ms, anchor=ms[0], enemies=en, armed_strength=3.0,
                now=100.0)
    base.update(kw)
    return decisions.Context(**base)


def _focus_ctx(current):
    f = [0.9] * 6
    f[4] = 0.1
    ms = [V("a", power=5.0), V("b", 5, power=5.0)]
    return decisions.Context(members=ms, anchor=ms[0],
                             enemies=[V("e", 50, faces=tuple(f))],
                             slot_eligible=2, current=current)


def test_empty_mult_is_todays_pick():
    ctx = _ctx([V("a"), V("b", 10)], [V("x", 50)])
    assert decisions.pick(ctx).name == "swarm_weakest"


def test_mult_can_flip_the_winner():
    ctx = _ctx([V("a"), V("b", 10)], [V("x", 50)])
    ctx.score_mult = {"swarm_weakest": 0.2}
    assert decisions.pick(ctx).name == "swarm_commander"


def test_zero_multiplier_drops_a_current_decision():
    ctx = _withdraw_ctx(current="withdraw")
    assert decisions.pick(ctx).name == "withdraw"
    ctx.score_mult = {"withdraw": 0.0}
    assert decisions.pick(ctx).name != "withdraw"


def test_baseline_challenge_uses_multiplied_scores():
    ctx = _focus_ctx("swarm_weakest")
    ctx.score_mult = {"focus_face": 0.5}
    assert decisions.pick(ctx).name == "swarm_weakest"
    ctx.score_mult = {"focus_face": 1.0}
    assert decisions.pick(ctx).name == "focus_face"
