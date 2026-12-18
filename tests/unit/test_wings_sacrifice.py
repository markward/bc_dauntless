"""The sacrifice withdraw (species instincts spec §10.2): with the
`sacrifice` dial on, Withdraw also starts when a member that is not the
commander is hammered, and that member stays behind (Choice.stay)."""
from engine.instincts import temperaments
from engine.wings import dials, decisions
from engine.wings.assess import ShipView


def V(name, x=0.0, hull=1.0, shield=1.0, power=1.0, target=None):
    return ShipView(name, (x, 0.0, 0.0), hull, shield, power, None, False,
                    target)


def setup_function(_):
    dials.reset()
    decisions.reset_registry()


def _withdraw():
    return {d.name: d for d in decisions.registered()}["withdraw"]


def _ctx(rates=None, targets=("b",), **kw):
    """An even fight (ours 3, theirs 3): neither Default's nor Ferengi's
    ordinary withdraw starts. a commands; each enemy targets the name at its
    index in `targets` (else nobody)."""
    ms = [V("a"), V("b", 5), V("c", 10)]
    en = [V("x%d" % i, 50 + 10 * i,
            target=targets[i] if i < len(targets) else None)
          for i in range(3)]
    base = dict(members=ms, anchor=ms[0], enemies=en, protectees=ms,
                armed_strength=3.0,
                now=100.0, rates={"b": 0.2} if rates is None else rates)
    base.update(kw)
    return decisions.Context(**base)


def _ferengi():
    return dials.overlay(temperaments.get("Ferengi").dials)


def test_sacrifice_off_by_default():
    ctx = _ctx()
    assert _withdraw().score(ctx) == 0.0
    assert decisions.pick(ctx).name == "protect"
    assert _withdraw().choose(ctx).stay is None


def test_ferengi_sacrifice_withdraws_and_leaves_the_hammered_ship():
    t = temperaments.get("Ferengi")
    ctx = _ctx()
    ctx.score_mult = dict(t.score_mult)
    with dials.overlay(t.dials):
        d = decisions.pick(ctx)
        choice = d.choose(ctx)
    assert d.name == "withdraw"
    assert choice.withdraw and choice.stay == "b"
    assert choice.primary is None and not choice.gather


def test_attacker_count_alone_is_not_hammered():
    ctx = _ctx(rates={"b": 0.0}, targets=("b", "b", "b"))
    with _ferengi():
        assert _withdraw().score(ctx) == 0.0
        assert _withdraw().choose(ctx).stay is None


def test_damage_without_an_attacker_in_reach_is_not_hammered():
    ctx = _ctx(targets=())
    with _ferengi():
        assert _withdraw().score(ctx) == 0.0


def test_commander_is_never_the_sacrifice():
    ctx = _ctx(rates={"a": 0.5}, targets=("a",))
    with _ferengi():
        assert _withdraw().score(ctx) == 0.0
        assert _withdraw().choose(ctx).stay is None


def test_hammered_commander_keeps_the_ordinary_withdraw_rule():
    # Outnumbered and worn: the ordinary rule starts it, nobody stays.
    ms = [V("a", hull=0.2), V("b", 5, hull=0.2)]
    en = [V("x1", 50, target="a"), V("x2", 60), V("x3", 70)]
    ctx = decisions.Context(members=ms, anchor=ms[0], enemies=en,
                            armed_strength=3.0, now=100.0, rates={"a": 0.5})
    with _ferengi():
        assert _withdraw().score(ctx) == 2.5
        assert _withdraw().choose(ctx).stay is None


def test_a_sacrifice_starts_in_the_cooldown_but_never_under_player_command():
    # Mark's 2026-12-02 play test: an ordinary withdraw at first contact
    # spent the cooldown and locked the sacrifice out.
    with _ferengi():
        assert _withdraw().score(_ctx()) == 2.5
        assert _withdraw().score(_ctx(withdraw_cooldown_until=200.0)) == 2.5
        assert _withdraw().score(_ctx(player_commands=True)) == 0.0


def test_a_spent_sacrifice_never_restarts_in_its_cooldown():
    # Review 2026-12-02: a sacrifice's start test is its end test's
    # opposite, so without this it restarted the tick after it ended.
    with _ferengi():
        assert _withdraw().score(_ctx(withdraw_cooldown_until=200.0,
                                      sacrifice_spent=True)) == 0.0
        # The cooldown ran out: a fresh cycle.
        assert _withdraw().score(_ctx(withdraw_cooldown_until=50.0,
                                      sacrifice_spent=True)) == 2.5
        assert _withdraw().choose(_ctx(withdraw_cooldown_until=50.0,
                                       sacrifice_spent=True)).stay == "b"


def test_the_ordinary_withdraw_still_waits_out_the_cooldown():
    ms = [V("a", hull=0.2), V("b", 5, hull=0.2)]
    en = [V("x1", 50), V("x2", 60), V("x3", 70)]
    ctx = decisions.Context(members=ms, anchor=ms[0], enemies=en,
                            armed_strength=3.0, now=100.0,
                            withdraw_cooldown_until=200.0)
    with _ferengi():
        assert _withdraw().score(ctx) == 0.0


def test_hammered_needs_an_attacker_in_reach_of_itself():
    # The attacker is within engage_gu (350) of the commander but not of
    # the member: brain would release such a stayer at once.
    ms = [V("a"), V("b", -300), V("c", 10)]
    en = [V("x0", 100, target="b"), V("x1", 60), V("x2", 70)]
    ctx = _ctx(members=ms, anchor=ms[0], enemies=en, protectees=ms)
    with _ferengi():
        assert _withdraw().choose(ctx).stay is None


def test_the_most_hammered_stays_ties_by_name():
    with _ferengi():
        ctx = _ctx(rates={"b": 0.2, "c": 0.3}, targets=("b", "c"))
        assert _withdraw().choose(ctx).stay == "c"
        ctx = _ctx(rates={"b": 0.3, "c": 0.3}, targets=("c", "b"))
        assert _withdraw().choose(ctx).stay == "b"


def test_no_sacrifice_that_its_own_end_rule_would_end_at_once():
    # Ours 3 vs theirs 1: a running withdraw ends at ours >= odds x 1.5 x
    # theirs, so one started here would end on the next tick and spend the
    # cooldown on nothing.
    ctx = _ctx(enemies=[V("x0", 50, target="b")])
    with _ferengi():
        assert _withdraw().score(ctx) == 0.0


def test_a_running_sacrifice_keeps_its_stayer():
    ctx = _ctx(rates={}, withdraw_since=95.0, sacrifice="b")
    with _ferengi():
        assert _withdraw().score(ctx) == 2.5
        assert _withdraw().choose(ctx).stay == "b"


def test_a_running_withdraw_takes_a_member_hammered_later():
    ctx = _ctx(withdraw_since=95.0)
    with _ferengi():
        assert _withdraw().choose(ctx).stay == "b"
    assert _withdraw().choose(ctx).stay is None      # dial off


def test_a_running_withdraw_with_nobody_hammered_has_no_stayer():
    ctx = _ctx(rates={}, withdraw_since=95.0)
    with _ferengi():
        assert _withdraw().choose(ctx).stay is None


def test_a_dead_or_promoted_stayer_withdraws_with_the_rest():
    with _ferengi():
        gone = _ctx(rates={}, withdraw_since=95.0, sacrifice="z")
        assert _withdraw().choose(gone).stay is None
        cmdr = _ctx(rates={}, withdraw_since=95.0, sacrifice="a")
        assert _withdraw().choose(cmdr).stay is None
        # One stayer per withdraw: once spent, nobody takes its place, so
        # the rest get away.
        assert _withdraw().choose(
            _ctx(withdraw_since=95.0, sacrifice="z",
                 sacrifice_spent=True)).stay is None


def test_a_held_stayer_is_released_when_the_dial_is_off():
    # A handover to a commander whose temperament has sacrifice 0.
    ctx = _ctx(withdraw_since=95.0, sacrifice="b")
    assert _withdraw().choose(ctx).stay is None
