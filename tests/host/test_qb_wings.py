"""Quick Battle groups fight as wings (spec
2026-11-09-wing-leaders-phase-a-design.md §4, §11 "Quick Battle consumer").

One wing per non-neutral group, armed from battle_end.begin: members are the
ships spawned with QuickBattleAI / QuickBattleFriendlyAI (never station AI,
never neutrals). The player's own group is AI-led (Mark, 2026-11-09): the
player is in no wing, and its group's chain is built from its AI ships. Every
member's attack AI targets its wing's target group. km_targeting
composes on top: a listed ship's priority reaches the wing group. Late
arrivals join, outside the chain. End Combat and a mission swap put
everything back.

Headless against the real SDK QuickBattle, driven from the setup panel like
tests/host/test_qb_km_targeting.py."""
import sys

import pytest

pytest.importorskip("_dauntless_host")

from tests.host.test_qb_battle_end import (  # noqa: E402
    _cond, _enemies, _group, _km, _names)
from tests.host.test_qb_km_targeting import (  # noqa: E402
    _arrive_late, _hunt, _player, _put, _select_target, _target_group)
from tests.integration.test_quickbattle_setup_e2e import (  # noqa: E402,F401
    _do, _go, _ships, world)

_AI_MODULES = ("QuickBattle.QuickBattleAI", "QuickBattle.QuickBattleFriendlyAI")


def _wing_for(panel, group_index):
    from engine.wings import roster
    gid = panel.scenario.groups[group_index].id
    return next((w for w in roster.wings() if w.wing_id == "qb:" + gid), None)


def _add_to_player_group(panel, *ships):
    g = panel.scenario.groups[0]
    assert g.player
    before = {e.id for e in g.entries}
    for s in ships:
        _do(panel, "add:%s:%s:1" % (s, g.id))
    return [e.id for e in panel.scenario.group(g.id).entries if e.id not in before]


def _name_list(eids):
    names = _names()
    return [names[e][0] for e in eids]


def _km_pair(panel, allegiance="friendly", ship="Akira"):
    """_km's scene with a Galor added to the Warbird's group: a group of
    one ship gets no wing. Returns the protected ship's and the Galor's
    object names (adding the Galor renumbers the protected ship)."""
    _km(panel, allegiance=allegiance, ship=ship)
    (galor_eid,) = _enemies(panel, "Galor")
    names = _names()
    protected_eid = panel.scenario.groups[2].entries[0].id
    return names[protected_eid][0], names[galor_eid][0]


def _hunt_pair(panel):
    """_hunt's scene with a second friendly Akira (appended last, so no
    name moves): its friendly group then keeps a wing."""
    keldon, galor, akira = _hunt(panel)
    g = panel.scenario.groups[2]
    _do(panel, "add:Akira:%s:1" % g.id)
    (extra_eid,) = [e.id for e in panel.scenario.group(g.id).entries][1:]
    return keldon, galor, akira, _names()[extra_eid][0]


def _is_wing_tree(ship):
    return ship.GetAI() is not None and ship.GetAI().GetName() == "WingPriorityList"


def _original_create_ai(module):
    """The SDK's own CreateAI under any wrappers (km on top of wings)."""
    from engine.quickbattle import km_targeting, wings_qb
    fn = module.CreateAI
    while True:
        inner = getattr(fn, km_targeting._ORIG_ATTR, None) \
            or getattr(fn, wings_qb._ORIG_ATTR, None)
        if inner is None:
            return fn
        fn = inner


# ── arming ──────────────────────────────────────────────────────────────────

def test_wings_armed_per_group(world):
    hl, _c, panel, QB = world
    from engine.wings import chain, roster, service
    escorts = _name_list(_add_to_player_group(panel, "Akira", "Akira", "Akira", "Akira"))
    first = _name_list(_enemies(panel, "Warbird", "Galor"))
    second = _name_list(_group(panel, "enemy", *(["Galor"] * 10)))
    _go(hl, panel)
    player = _player().GetName()
    wings = roster.wings()
    assert len(wings) == 3
    pw, w1, w2 = _wing_for(panel, 0), _wing_for(panel, 1), _wing_for(panel, 2)
    assert {pw.wing_id, w1.wing_id, w2.wing_id} == {w.wing_id for w in wings}
    # The player's group is AI-led: the player is no member.
    assert roster.wing_of(player) is None
    assert set(pw.members) == set(escorts)
    assert not any(m.is_player for m in pw.members.values())
    assert len(pw.chain) == chain.chain_size(4) == 1 and pw.chain[0] in escorts
    assert pw.enemy_group is QB.pEnemies
    # Enemy wings: chains sized max(1, floor(0.2 * n)), all from members.
    assert set(w1.members) == set(first) and len(w1.chain) == chain.chain_size(2) == 1
    assert set(w2.members) == set(second) and len(w2.chain) == chain.chain_size(10) == 2
    assert set(w2.chain) <= set(second)
    assert w1.enemy_group is QB.pFriendlies and w2.enemy_group is QB.pFriendlies
    assert all(w.commander == w.chain[0] for w in wings)
    assert pw.side == "friendly" and w1.side == w2.side == "enemy"
    assert all(w in service._armed for w in wings)


def test_members_share_wing_target_group(world):
    hl, _c, panel, QB = world
    import App
    escorts = _name_list(_add_to_player_group(panel, "Akira"))
    first = _name_list(_enemies(panel, "Warbird", "Galor"))
    _go(hl, panel)
    ships = _ships(QB)
    pw, w1 = _wing_for(panel, 0), _wing_for(panel, 1)
    for name in first:
        assert _is_wing_tree(ships[name])
        assert _target_group(ships[name]) is w1.target_group
    for name in escorts:
        assert _is_wing_tree(ships[name])
        assert _target_group(ships[name]) is pw.target_group
    assert w1.target_group is not QB.pFriendlies
    assert set(w1.target_group.GetNameTuple()) == set(QB.pFriendlies.GetNameTuple())
    # The redirect lasted only for the CreateAI call.
    assert App.ObjectGroup_FromModule("QuickBattle.QuickBattle", "pFriendlies") \
        is QB.pFriendlies
    assert App.ObjectGroup_FromModule("QuickBattle.QuickBattle", "pEnemies") \
        is QB.pEnemies


def test_stations_and_neutrals_not_members(world):
    hl, _c, panel, QB = world
    from engine.wings import roster
    _enemies(panel, "Warbird", "Galor")
    base, akira = _name_list(_group(panel, "friendly", "FedStarbase", "Akira"))
    (transport,) = _name_list(_group(panel, "neutral", "Transport"))
    _go(hl, panel)
    ships = _ships(QB)
    fw = _wing_for(panel, 2)
    assert set(fw.members) == {akira}
    assert roster.wing_of(base) is None
    assert not _is_wing_tree(ships[base])
    from engine.quickbattle import wings_qb
    assert not hasattr(sys.modules["QuickBattle.StarbaseFriendlyAI"].CreateAI,
                       wings_qb._ORIG_ATTR)                   # stock, unwrapped
    assert roster.wing_of(transport) is None
    assert _wing_for(panel, 3) is None                       # the neutral group
    assert _wing_for(panel, 0) is None                       # player-only group
    assert len(roster.wings()) == 2


def test_km_priorities_reach_wing_group(world):
    hl, _c, panel, QB = world
    from engine.quickbattle import km_targeting
    from engine.wings import brain
    protected, galor = _km_pair(panel, allegiance="friendly", ship="Akira")
    _go(hl, panel)
    ships = _ships(QB)
    warbird = ships["Warbird-1"]
    _put(ships[galor], 0.0, -2000.0, 0.0)         # the wingmate, out of it
    ew = _wing_for(panel, 1)
    # km composed on top: the member still gets the WING's group.
    assert _target_group(warbird) is ew.target_group
    assert km_targeting.priorities_for("enemy") == {protected: 2.0}
    assert km_targeting.priorities_for("friendly") == {}
    _put(warbird, 0.0, 0.0, 0.0)
    _put(ships[protected], 10.0, 20.0, 0.0)
    _put(_player(), -10.0, 20.0, 0.0)
    brain.tick_wing(ew)
    assert ew.target_group[protected]["Priority"] >= 2.0


def test_all_late_wing_first_wave_commands(world):
    """Every order of a group shares its warp-in, so a late group is all
    late: its first arrival wave builds the chain and it never goes
    leaderless for want of one."""
    hl, _c, panel, QB = world
    from engine.wings import brain, roster
    _enemies(panel, "Warbird")
    late = _name_list(_group(panel, "enemy", "Galor", "Galor", warp_in=1))
    _go(hl, panel)
    lw = _wing_for(panel, 2)
    assert lw is not None and lw.members == {} and lw.chain == []
    _arrive_late()
    ships = _ships(QB)
    assert set(late) <= set(ships)
    assert set(lw.members) == set(late)
    assert all(roster.member(n).in_chain_eligible for n in late)
    assert lw.chain and set(lw.chain) <= set(late)
    assert lw.commander == lw.chain[0]
    for name in late:
        assert _is_wing_tree(ships[name])
        assert _target_group(ships[name]) is lw.target_group
    brain.tick_wing(lw)
    assert not lw.leaderless and lw.commander in late


def test_all_late_first_wave_is_its_first_mobile_arrivals(world):
    """An all-late wing whose earliest late order is immobile (a station
    given QuickBattleAI) builds its chain from its first MOBILE arrivals:
    the station never joins, so it must not fix the first wave."""
    hl, _c, panel, QB = world
    import dataclasses
    import loadspacehelper
    from engine.quickbattle import spawn, wings_qb
    from engine.wings import roster
    _enemies(panel, "Warbird")
    _group(panel, "enemy", "Galor", "Galor", warp_in=1)
    _go(hl, panel)
    plan = spawn.current_plan()
    gid = panel.scenario.groups[2].id
    first, second = [o for o in plan.orders if o.group_id == gid]
    station = dataclasses.replace(first, warp_in_s=first.warp_in_s / 2)
    plan = dataclasses.replace(plan, orders=tuple(
        station if o is first else o for o in plan.orders))
    wings_qb.arm(QB, plan)                  # the station's wave is earliest
    lw = _wing_for(panel, 2)
    assert lw.members == {}
    wings_qb.ship_arrived(QB, station, "Never-spawned")  # immobile: no ship
    assert roster.member("Never-spawned") is None
    loadspacehelper.CreateShip("Galor", QB.g_pSet, "Galor-w1", None, 0, 0)
    wings_qb.ship_arrived(QB, second, "Galor-w1")
    assert roster.member("Galor-w1").in_chain_eligible
    assert lw.chain == ["Galor-w1"] and lw.commander == "Galor-w1"


def test_later_wave_not_in_chain(world):
    """A wave after the first never enters the chain (spec §5)."""
    hl, _c, panel, QB = world
    import dataclasses
    import loadspacehelper
    from engine.quickbattle import spawn, wings_qb
    from engine.wings import roster
    _enemies(panel, "Warbird")
    first, _second = _name_list(_group(panel, "enemy", "Galor", "Galor",
                                       warp_in=1))
    _go(hl, panel)
    _arrive_late()
    lw = _wing_for(panel, 2)
    assert lw.chain == [first]
    order = next(o for o in spawn.current_plan().orders
                 if o.group_id == panel.scenario.groups[2].id)
    later = dataclasses.replace(order, warp_in_s=order.warp_in_s + 60.0)
    loadspacehelper.CreateShip("Galor", QB.g_pSet, "Galor-late", None, 0, 0)
    wings_qb.ship_arrived(QB, later, "Galor-late")
    m = roster.member("Galor-late")
    assert m is not None and roster.wing_of("Galor-late") is lw
    assert not m.in_chain_eligible and lw.chain == [first]
    assert wings_qb.owns("Galor-late")


# ── an empty wing target group (issue #36) ──────────────────────────────────

def test_every_enemy_late_friendly_wing_gets_its_ai(world):
    """Every enemy warps in late, so pEnemies is empty when the wings arm
    inside GenerateShips. The SDK attack AIs read their group's first name
    (FedAttack: GetNameTuple()[0]); BC adds a placeholder to pEnemies after
    GenerateShips for exactly this. The friendly wing's group must get the
    same placeholder, or CreateAI raises and StartSimulation2 stops before
    red alert and the win flag (issue #36)."""
    hl, _c, panel, QB = world
    from engine.wings import brain
    friends = _name_list(_group(panel, "friendly", "Akira", "Akira"))
    late = _name_list(_group(panel, "enemy", "Galor", "Galor", warp_in=1))
    _go(hl, panel)
    ships = _ships(QB)
    fw = _wing_for(panel, 2)
    assert set(fw.members) == set(friends)
    for name in friends:
        assert _is_wing_tree(ships[name])
        assert _target_group(ships[name]) is fw.target_group
    # StartSimulation2 ran to its end: the win flag is armed.
    assert QB.bWonOrLost == 0
    _arrive_late()
    brain.tick_wing(fw)
    # The brain's first write drops the placeholder for the real enemies.
    assert set(fw.target_group.GetNameTuple()) == set(late)


def test_late_member_joins_while_its_wing_group_is_empty(world):
    """A withdrawing or feinting wing writes an empty target group; a late
    member whose AI is built then must still get the wing tree."""
    hl, _c, panel, QB = world
    from engine.wings import brain
    _enemies(panel, "Warbird")
    late = _name_list(_group(panel, "friendly", "Akira", "Akira", warp_in=1))
    _go(hl, panel)
    fw = _wing_for(panel, 2)
    brain._write_group(fw.target_group, {})      # the withdraw / feint write
    _arrive_late()
    ships = _ships(QB)
    for name in late:
        assert _is_wing_tree(ships[name])
        assert _target_group(ships[name]) is fw.target_group


# ── listed ships keep their pull with wings on ──────────────────────────────

@pytest.mark.parametrize("allegiance,ship", [("neutral", "Transport"),
                                             ("friendly", "Akira")])
def test_enemy_wing_prefers_protected_when_equal(world, allegiance, ship):
    """The km intent with wings on: equidistant, equally far off the
    Warbird's nose, nobody has hurt it, no current target -- the enemy wing
    goes for the Defeat-protected ship, a neutral one included."""
    hl, _c, panel, QB = world
    from engine.wings import brain
    name, galor = _km_pair(panel, allegiance=allegiance, ship=ship)
    _go(hl, panel)
    ships = _ships(QB)
    warbird, protected, player = ships["Warbird-1"], ships[name], _player()
    _put(ships[galor], 0.0, -2000.0, 0.0)         # the wingmate, out of it
    ew = _wing_for(panel, 1)
    assert _target_group(warbird) is ew.target_group
    # Seeded before the first tick, at the member's CreateAI.
    assert ew.target_group.IsNameInGroup(name)
    _put(warbird, 0.0, 0.0, 0.0)                 # nose along +Y
    _put(player, -10.0, 20.0, 0.0)
    _put(protected, 10.0, 20.0, 0.0)
    st = _select_target(warbird)
    brain.tick_wing(ew)
    warbird.SetTarget(None)
    assert st.dDamageReceived == {}
    assert ew.target_group[name]["Priority"] >= 2.0
    assert st.FindGoodTarget() == name


def test_friendly_wing_prefers_hunt_target_when_equal(world):
    hl, _c, panel, QB = world
    from engine.wings import brain
    keldon, galor, akira, extra = _hunt_pair(panel)
    _go(hl, panel)
    ships = _ships(QB)
    _put(ships[extra], 0.0, -2000.0, 0.0)         # the wingmate, out of it
    fw = _wing_for(panel, 2)
    assert _target_group(ships[akira]) is fw.target_group
    _put(ships[akira], 0.0, 0.0, 0.0)             # nose along +Y
    _put(ships[keldon], -10.0, 20.0, 0.0)
    _put(ships[galor], 10.0, 20.0, 0.0)
    _put(_player(), 0.0, -400.0, 0.0)
    st = _select_target(ships[akira])
    brain.tick_wing(fw)
    ships[akira].SetTarget(None)
    assert st.dDamageReceived == {}
    assert st.FindGoodTarget() == galor


def test_immobile_quickbattleai_ship_not_a_member(world, monkeypatch):
    """A station given QuickBattleAI -- BC's own table does that for Biranu
    Station (not in the ship catalog), here the Card Station's row, which a
    mod could equally write -- has no impulse engine: not a member, stock
    tree, no redirect."""
    hl, _c, panel, QB = world
    from engine.wings import roster
    table = {k: (r[:3] + ["QuickBattleAI"] + r[4:]
                 if r[0] == "CardStation" else r)
             for k, r in QB.g_dEnemyShipTypeToDetails.items()}
    monkeypatch.setattr(QB, "g_dEnemyShipTypeToDetails", table)
    _enemies(panel, "Warbird")
    station, galor = _name_list(_group(panel, "enemy", "CardStation", "Galor"))
    _go(hl, panel)
    ships = _ships(QB)
    sw = _wing_for(panel, 2)
    assert set(sw.members) == {galor}
    assert roster.wing_of(station) is None
    assert not _is_wing_tree(ships[station])
    assert _target_group(ships[station]) is QB.pFriendlies


def test_reset_on_end_and_swap_clears_wings(world):
    hl, _c, panel, QB = world
    from engine.quickbattle import km_targeting, wings_qb
    from engine.wings import roster, service
    _km_pair(panel, allegiance="friendly", ship="Akira")
    _add_to_player_group(panel, "Akira")          # the player + 1: a wing
    _go(hl, panel)
    mods = [sys.modules[m] for m in _AI_MODULES]
    origs = [_original_create_ai(m) for m in mods]
    assert all(m.CreateAI is not o for m, o in zip(mods, origs))
    assert roster.wings()
    QB.EndSimulation()                                       # End Combat
    assert roster.wings() == [] and service._armed == []
    assert all(m.CreateAI is o for m, o in zip(mods, origs))
    assert km_targeting._wrapped == [] and wings_qb._wrapped == []
    _go(hl, panel)
    assert roster.wings()
    assert all(m.CreateAI is not o for m, o in zip(mods, origs))
    hl.reset_mission_state(None)                             # mission swap
    assert roster.wings() == [] and service._armed == []
    assert all(m.CreateAI is o for m, o in zip(mods, origs))


def test_wings_off_is_stock(world, monkeypatch):
    hl, _c, panel, QB = world
    from engine.quickbattle import km_targeting
    from engine.wings import roster
    monkeypatch.setenv("DAUNTLESS_WINGS", "0")
    escort_eid = _add_to_player_group(panel, "Akira")
    warbird_eid = _enemies(panel, "Warbird")
    protected = _group(panel, "friendly", "Akira")
    _cond(panel, "defeat", "ships", protected)
    (escort,), (warbird,) = _name_list(escort_eid), _name_list(warbird_eid)
    _go(hl, panel)
    ships = _ships(QB)
    assert roster.wings() == []
    warbird = ships[warbird]
    assert warbird.GetAI().GetName() == "Wait"               # QuickBattleAI's root
    assert not _is_wing_tree(ships[escort])
    # km behaviour unchanged.
    assert _target_group(warbird) is km_targeting.enemy_target_group()
    assert _target_group(ships[escort]) is QB.pEnemies


def test_setup_switch_off_is_stock(world):
    """The setup screen's "Wing commanders" Off: plan.wings is False, so no
    wing is armed and every tree is the stock one, with wings enabled."""
    hl, _c, panel, QB = world
    from engine.quickbattle import wings_qb
    from engine.wings import roster, service
    assert service.enabled()
    (escort,) = _name_list(_add_to_player_group(panel, "Akira"))
    (warbird,) = _name_list(_enemies(panel, "Warbird"))
    _do(panel, "wings:off")
    _go(hl, panel)
    ships = _ships(QB)
    assert roster.wings() == [] and service._armed == []
    assert ships[warbird].GetAI().GetName() == "Wait"        # QuickBattleAI's root
    assert not _is_wing_tree(ships[escort])
    assert wings_qb._wrapped == []


def test_player_group_is_ai_led_by_its_strongest_ship(world):
    """The player is in no wing (no orders UI yet, Mark 2026-11-09): the
    friendly wing's commander is its strongest AI ship by rated power."""
    hl, _c, panel, QB = world
    from engine.wings import brain, roster
    escorts = _name_list(_add_to_player_group(panel, "Akira", "Sovereign", "Akira"))
    _enemies(panel, "Warbird")
    _go(hl, panel)
    ships = _ships(QB)
    pw = _wing_for(panel, 0)
    assert roster.wing_of(_player().GetName()) is None
    power = {n: brain._rated_power(ships[n]) for n in escorts}
    strongest = max(escorts, key=lambda n: power[n])
    assert strongest == escorts[1] and power[strongest] > power[escorts[0]]
    assert pw.chain == [strongest] and pw.commander == strongest


def test_player_only_group_gets_no_wing(world):
    hl, _c, panel, QB = world
    from engine.wings import roster
    _enemies(panel, "Warbird", "Galor")
    _go(hl, panel)
    assert _wing_for(panel, 0) is None
    assert roster.wing_of(_player().GetName()) is None
    assert _wing_for(panel, 1) is not None


def test_single_ship_group_gets_no_wing(world):
    """A group set up with one ship fights with its stock AI (Mark,
    2026-11-13): a lone ship has nobody to lead, and a wing still changed
    how it fought (the leash, popularity, desperation, withdraw)."""
    hl, _c, panel, QB = world
    from engine.wings import roster
    lone_e = _enemies(panel, "Warbird")
    pair_e = _group(panel, "enemy", "Galor", "Galor")
    escort_e = _add_to_player_group(panel, "Akira")
    # Names carry setup-wide ordinals: read them once every ship is in.
    (lone,), pair = _name_list(lone_e), _name_list(pair_e)
    escorts = _name_list(escort_e)
    _go(hl, panel)
    ships = _ships(QB)
    assert _wing_for(panel, 1) is None
    assert roster.wing_of(lone) is None and not _is_wing_tree(ships[lone])
    assert _wing_for(panel, 2) is not None
    assert all(_is_wing_tree(ships[n]) for n in pair)
    # The player and one escort are two ships: the escort keeps its wing.
    pw = _wing_for(panel, 0)
    assert pw is not None and set(pw.members) == set(escorts)


def test_single_ship_late_group_gets_no_wing(world):
    hl, _c, panel, QB = world
    from engine.wings import roster
    _name_list(_group(panel, "enemy", "Galor", "Galor"))
    (late,) = _name_list(_group(panel, "enemy", "Galor", warp_in=1))
    _go(hl, panel)
    assert _wing_for(panel, 3) is None
    _arrive_late()
    ship = _ships(QB)[late]
    assert roster.wing_of(late) is None and not _is_wing_tree(ship)


def test_player_focus_is_the_friendly_wings_primary(world):
    hl, _c, panel, QB = world
    from engine.wings import brain, service
    _add_to_player_group(panel, "Akira")
    _enemies(panel, "Warbird")
    _go(hl, panel)
    pw = _wing_for(panel, 0)
    brain.tick_wing(pw)
    assert pw.primary is not None
    assert service.player_focus() == pw.primary


def test_player_group_wing_escorts_the_player(world, monkeypatch):
    """Fix wave I3: the player's group wing is marked as the player's
    escort in its Context (it never reinforces, feints, screens or
    flanks away from the player); another friendly wing and the enemy's
    are not."""
    hl, _c, panel, QB = world
    from engine.wings import brain, decisions
    _add_to_player_group(panel, "Akira", "Akira")
    _group(panel, "friendly", "Akira", "Akira")
    _enemies(panel, "Warbird", "Galor")
    _go(hl, panel)
    seen = {}
    real = decisions.pick

    def spy(ctx):
        seen[ctx.anchor.wing_id] = ctx.escorts_player
        return real(ctx)
    monkeypatch.setattr(decisions, "pick", spy)
    pw, ew, fw = (_wing_for(panel, i) for i in (0, 1, 2))
    for w in (pw, fw, ew):
        brain.tick_wing(w)
    assert seen == {pw.wing_id: True, fw.wing_id: False, ew.wing_id: False}


def test_player_only_group_has_no_focus(world):
    hl, _c, panel, QB = world
    from engine.wings import service
    _enemies(panel, "Warbird")
    _go(hl, panel)
    assert service.player_focus() is None


# ── Phase B: who each wing protects ─────────────────────────────────────────

def test_player_is_protectee_not_member(world):
    """Phase B (spec 2026-11-09-wing-leaders-phase-b-design.md): the player's
    group's wing protects the player, who stays out of the wing. An enemy
    wing never protects the player."""
    hl, _c, panel, QB = world
    from engine.wings import roster
    _add_to_player_group(panel, "Akira", "Akira")
    _enemies(panel, "Warbird", "Galor")
    _go(hl, panel)
    player = _player().GetName()
    pw, ew = _wing_for(panel, 0), _wing_for(panel, 1)
    assert roster.wing_of(player) is None and player not in pw.members
    assert list(pw.protect_names()) == [player]
    assert player not in list(ew.protect_names())


def test_protected_friendly_is_protectee(world, monkeypatch):
    """Every Defeat-protected ship (the ships the enemy AI weights), friendly
    or neutral, is a protectee of every friendly wing and never of an enemy
    wing; a Victory hunt target is a protectee of the enemy wings (ruling
    2026-11-09). Read at call time, not captured at arm."""
    hl, _c, panel, QB = world
    from engine.quickbattle import km_targeting
    _add_to_player_group(panel, "Akira")
    galor_eid, warbird_eid = _enemies(panel, "Galor", "Warbird")
    akira_eid, sov_eid = _group(panel, "friendly", "Akira", "Sovereign")
    (transport_eid,) = _group(panel, "neutral", "Transport")
    _cond(panel, "defeat", "ships", [akira_eid, transport_eid])
    _cond(panel, "victory", "ships", [galor_eid])
    names = _names()
    akira, galor, transport = (names[akira_eid][0], names[galor_eid][0],
                               names[transport_eid][0])
    _go(hl, panel)
    player = _player().GetName()
    pw, ew, fw = _wing_for(panel, 0), _wing_for(panel, 1), _wing_for(panel, 2)
    assert akira in fw.members                    # a member is a protectee too
    assert set(fw.protect_names()) == {akira, transport}
    assert set(pw.protect_names()) == {akira, transport, player}
    assert set(ew.protect_names()) == {galor}
    # Lazy: a list change after arm is seen at the next call.
    monkeypatch.setattr(km_targeting, "priorities_for", lambda a: {})
    assert list(fw.protect_names()) == [] and list(ew.protect_names()) == []
    assert list(pw.protect_names()) == [player]


def test_protected_neutral_is_protectee_of_friendly_wings(world):
    """A Defeat-protected neutral alone: both friendly wings protect it, the
    enemy wing does not."""
    hl, _c, panel, QB = world
    _add_to_player_group(panel, "Akira")
    _enemies(panel, "Warbird", "Galor")
    _group(panel, "friendly", "Akira", "Akira")
    (transport_eid,) = _group(panel, "neutral", "Transport")
    _cond(panel, "defeat", "ships", [transport_eid])
    transport = _names()[transport_eid][0]
    _go(hl, panel)
    pw, ew, fw = _wing_for(panel, 0), _wing_for(panel, 1), _wing_for(panel, 2)
    assert transport in set(fw.protect_names())
    assert transport in set(pw.protect_names())
    assert transport not in set(ew.protect_names())


def test_hunt_target_is_protectee_of_its_enemy_wing(world):
    hl, _c, panel, QB = world
    keldon, galor, akira, _extra = _hunt_pair(panel)
    _go(hl, panel)
    ew, fw = _wing_for(panel, 1), _wing_for(panel, 2)
    assert list(ew.protect_names()) == [galor]
    assert galor not in set(fw.protect_names())


def test_qb_passes_fire_keywords(world, monkeypatch):
    """A member's wing FireScript carries the flags of the QB AI level."""
    hl, _c, panel, QB = world
    from engine.wings import roster, tree
    import QuickBattle.QuickBattle as qb
    escorts = _name_list(_add_to_player_group(panel, "Akira", "Akira"))
    _enemies(panel, "Warbird", "Galor")
    monkeypatch.setattr(qb, "GetCurrentAILevel", lambda: 1.0)
    _go(hl, panel)
    want = tree.fire_keywords(1.0)
    fs = roster.member(escorts[0]).fire_script
    assert fs is not None
    assert want["SmartPhasers"] and fs.bSmartPhasers
    assert want["SmartTorpSelection"] and fs.bChooseTorpsWisely


def test_failed_difficulty_read_logged_once(world, monkeypatch, caplog):
    """Review M6: the stock-difficulty fallback says so, once, instead of
    falling back without a word -- a warning, not the opt-in wing log."""
    hl, _c, panel, QB = world
    from engine.wings import roster, tree
    escorts = _name_list(_add_to_player_group(panel, "Akira", "Akira"))
    _enemies(panel, "Warbird", "Galor")

    real = tree.fire_keywords

    def broken(level):
        if level is not None:
            raise RuntimeError("no AI level")
        return real(level)              # wrap_tree's own default read
    # Stock QuickBattle reads GetCurrentAILevel itself: break our read only.
    monkeypatch.setattr(tree, "fire_keywords", broken)
    monkeypatch.delenv("DAUNTLESS_WINGS_LOG", raising=False)
    caplog.clear()
    with caplog.at_level("WARNING", logger="engine.quickbattle.wings_qb"):
        _go(hl, panel)
    hits = [r for r in caplog.records
            if "QB difficulty not read" in r.getMessage()]
    assert len(hits) == 1 and hits[0].levelname == "WARNING", caplog.text
    assert roster.member(escorts[0]).fire_script is not None


def test_enemy_wing_takes_commander_temperament(world):
    hl, _c, panel, QB = world
    _group(panel, "enemy", "BirdOfPrey", "BirdOfPrey")
    _go(hl, panel)
    assert _wing_for(panel, 2).temperament == "Klingon"


def test_instincts_off_wing_is_default(world):
    hl, _c, panel, QB = world
    assert panel.dispatch_event("instincts:off")
    _group(panel, "enemy", "BirdOfPrey", "BirdOfPrey")
    _go(hl, panel)
    assert _wing_for(panel, 2).temperament == "Default"


# ── preferred range (instincts spec §10.1) ──────────────────────────────────

class _NoRandom:
    """App.g_kSystemWrapper with GetRandomNumber always 0, so every build of
    an attack AI draws the same jitter onto its stock distances."""

    def __init__(self, real):
        self._real = real

    def GetRandomNumber(self, _n):
        return 0

    def __getattr__(self, name):
        return getattr(self._real, name)


def _no_random(monkeypatch):
    import App
    monkeypatch.setattr(App, "g_kSystemWrapper", _NoRandom(App.g_kSystemWrapper))


def _built_tree(root):
    """Every node under `root`, each BuilderAI activated first (our AI walk
    activates them at the tree's first visit)."""
    import _dauntless_host
    from engine.appc import ai as aimod
    seen = set()
    while True:
        todo = [a for a in root.GetAllAIsInTree()
                if isinstance(a, aimod.BuilderAI) and id(a) not in seen]
        if not todo:
            return root.GetAllAIsInTree()
        for b in todo:
            seen.add(id(b))
            if b.GetContainedAI() is None:
                _dauntless_host.aitree_activate_builder(b)


def _in_range(root):
    """Sorted ConditionInRange distances in the tree under `root`."""
    from engine.appc import ai as aimod
    out = []
    for a in _built_tree(root):
        if isinstance(a, aimod.ConditionalAI):
            out += [c.GetArguments()[0] for c in a.GetConditions()
                    if c.GetModuleName() == "Conditions.ConditionInRange"]
    return sorted(out)


def _attack_modules(root):
    """The attack AIs (FedAttack / NonFedAttack) built under `root`, by
    their module's leaf name (BasicAttack imports them by the bare name)."""
    from engine.appc import ai as aimod
    leaves = {a.GetModuleName().rpartition(".")[2] for a in _built_tree(root)
              if isinstance(a, aimod.BuilderAI)}
    return leaves & {"FedAttack", "NonFedAttack"}


def _stock_fed(ship, QB):
    """FedAttack's own distances for `ship`, built outside any range scope."""
    import AI.Compound.FedAttack
    return _in_range(AI.Compound.FedAttack.CreateAI(ship, QB.pFriendlies))


def test_close_range_halves_every_in_range_distance(world, monkeypatch):
    """Galors (Cardassian: close x0.5) in a wing: every ConditionInRange of
    their NonFedAttack is half a lone (stock) Galor's."""
    hl, _c, panel, QB = world
    _no_random(monkeypatch)
    galors = _name_list(_enemies(panel, "Galor", "Galor"))
    (lone,) = _name_list(_group(panel, "enemy", "Galor"))
    _go(hl, panel)
    ships = _ships(QB)
    stock = _in_range(ships[lone].GetAI())
    assert stock and _attack_modules(ships[lone].GetAI()) == {"NonFedAttack"}
    for name in galors:
        assert _is_wing_tree(ships[name])
        assert _in_range(ships[name].GetAI()) == [pytest.approx(d * 0.5) for d in stock]
        assert _attack_modules(ships[name].GetAI()) == {"NonFedAttack"}
        assert roster_member(name).keep_gu is None


def test_keep_range_builds_fedattack_at_its_reach(world, monkeypatch):
    """Marauders (Ferengi: keep, reach 0.9): FedAttack in place of
    NonFedAttack, every distance x 0.9 x longest / 127.5; the slot standoff
    reads keep_gu = 0.9 x longest."""
    hl, _c, panel, QB = world
    from engine.instincts import attack_range
    from engine.wings import tree
    _no_random(monkeypatch)
    marauders = _name_list(_enemies(panel, "Marauder", "Marauder"))
    (lone,) = _name_list(_group(panel, "enemy", "Marauder"))
    _go(hl, panel)
    ships = _ships(QB)
    assert _attack_modules(ships[lone].GetAI()) == {"NonFedAttack"}
    longest = tree.longest_beam_range(ships[lone])
    assert longest
    s = 0.9 * longest / attack_range.STOCK_TOO_FAR_GU
    fed = _stock_fed(ships[lone], QB)
    for name in marauders:
        assert _attack_modules(ships[name].GetAI()) == {"FedAttack"}
        assert _in_range(ships[name].GetAI()) == [pytest.approx(d * s) for d in fed]
        assert roster_member(name).keep_gu == pytest.approx(0.9 * longest)


def test_keep_range_through_cloak_attack_wrapper(world, monkeypatch):
    """Warbirds (Romulan: keep, reach 0.7) cloak: QuickBattleAI's
    UseCloaking sends BasicAttack to CloakAttackWrapper, which builds
    BasicAttack again (NonFedAttack -> FedAttack) and CloakAttack for the
    same ship. FedAttack's distances take the reach scale, CloakAttack's
    keep_gu / 50 (its 50 GU nearest point becomes 0.7 x longest), each
    once (Mark's 2026-12-02 play test: the reach scale pulled the cloaked
    run in)."""
    hl, _c, panel, QB = world
    import collections
    import AI.Compound.NonFedAttack
    from engine.instincts import attack_range
    from engine.wings import tree
    _no_random(monkeypatch)
    warbirds = _name_list(_enemies(panel, "Warbird", "Warbird"))
    (lone,) = _name_list(_group(panel, "enemy", "Warbird"))
    _go(hl, panel)
    ships = _ships(QB)
    longest = tree.longest_beam_range(ships[lone])
    s = 0.7 * longest / attack_range.STOCK_TOO_FAR_GU
    lone_all = collections.Counter(_in_range(ships[lone].GetAI()))
    nonfed = collections.Counter(_in_range(
        AI.Compound.NonFedAttack.CreateAI(ships[lone], QB.pFriendlies)))
    cloak = lone_all - nonfed
    assert sum(cloak.values()) and lone_all == cloak + nonfed
    assert min(cloak.elements()) == attack_range.CLOAK_NEAR_GU
    c = 0.7 * longest / attack_range.CLOAK_NEAR_GU
    want = sorted([d * c for d in cloak.elements()]
                  + [d * s for d in _stock_fed(ships[lone], QB)])
    for name in warbirds:
        assert _attack_modules(ships[name].GetAI()) == {"FedAttack"}
        got = _in_range(ships[name].GetAI())
        assert got == [pytest.approx(d) for d in want]
        assert min(d * c for d in cloak.elements()) == pytest.approx(0.7 * longest)


def test_instincts_off_range_is_stock(world, monkeypatch):
    hl, _c, panel, QB = world
    import App
    _no_random(monkeypatch)
    assert panel.dispatch_event("instincts:off")
    galors = _name_list(_enemies(panel, "Galor", "Galor"))
    marauders = _name_list(_group(panel, "enemy", "Marauder", "Marauder"))
    (lone,) = _name_list(_group(panel, "enemy", "Galor"))
    create = App.ConditionScript_Create
    _go(hl, panel)
    ships = _ships(QB)
    stock = _in_range(ships[lone].GetAI())
    for name in galors:
        assert _is_wing_tree(ships[name])
        assert _in_range(ships[name].GetAI()) == stock
    for name in marauders:
        assert _attack_modules(ships[name].GetAI()) == {"NonFedAttack"}
        assert roster_member(name).keep_gu is None
    assert App.ConditionScript_Create is create


def test_late_arrivals_get_their_range(world, monkeypatch):
    hl, _c, panel, QB = world
    import App
    _no_random(monkeypatch)
    (lone,) = _name_list(_enemies(panel, "Galor"))
    late = _name_list(_group(panel, "enemy", "Galor", "Galor", warp_in=1))
    create = App.ConditionScript_Create
    _go(hl, panel)
    _arrive_late()
    ships = _ships(QB)
    stock = _in_range(ships[lone].GetAI())
    for name in late:
        assert _is_wing_tree(ships[name])
        assert _in_range(ships[name].GetAI()) == [pytest.approx(d * 0.5) for d in stock]
    assert App.ConditionScript_Create is create


def roster_member(name):
    from engine.wings import roster
    return roster.member(name)
