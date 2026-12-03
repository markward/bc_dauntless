"""Quick Battle groups fight as wings (spec
2026-11-09-wing-leaders-phase-a-design.md §4, §11 "Quick Battle consumer").

Armed from `battle_end.begin` for every plan-driven battle (no-op when
`engine.wings.service.enabled()` is false, the setup screen's "Wing
commanders" switch is Off (`plan.wings`), or BC's own GenerateShips ran):

- One wing per non-neutral group that has a member, id ``"qb:<group id>"``,
  and whose setup holds at least two ships (`group_sizes`: the player counts
  in its own group, late and station ships count). A group of one ship gets
  no wing and fights with its stock AI (Mark, 2026-11-13): a lone ship has
  nobody to lead, and a wing still changed how it fought. Live-verified by
  Mark 2026-11-13.
  Members are the MOBILE ships (an impulse engine with an authored max
  speed > 0) of the orders whose AI module (`spawn._details`, the same
  lookup that fills g_kShips) is QuickBattleAI or QuickBattleFriendlyAI.
  Station AI, stations given QuickBattleAI (BC's own table does that for
  Biranu Station) and neutral groups are never members: a station can't
  anchor a leash (spec §12 call 1). A non-member gets its stock tree and no
  redirect.
- The player's own group is AI-led (Mark, 2026-11-09, until an orders UI
  exists): the player is in NO wing, its group's chain is built from the
  group's AI ships only (the strongest by rated power commands), and the
  wing never takes the player's target as its primary. A player-only group
  gets no wing. engine/wings keeps its "player commands" paths (`is_player`,
  DauntlessWings bPlayer) for that future UI; Quick Battle does not use them.
- A late (warp-in) order is not a member at arm: `ship_arrived` adds it
  just before late_arrivals gives it its AI, outside the chain -- except
  that a wing whose members are ALL late (every order of a QB group shares
  its warp-in) builds its chain from its first MOBILE arrival wave (fixed by
  the first mobile ship to arrive: a late station never joins, so it cannot
  set the wave), re-running `brain.arm_chain` after each of those arrivals.
- The candidate enemy group is the QuickBattle group the members' stock AI
  attacks: enemies' wings `pFriendlies`, friendlies' wings `pEnemies`.
- `km_priorities` reads `km_targeting.priorities_for(allegiance)` at use, so
  a listed protect / hunt target keeps its weight in the wing group, and the
  brain counts a listed ship outside the enemy group (a neutral protect
  target) as a candidate. km arms after the wings, so those ships are seeded
  into the wing group at the first member's CreateAI, not at create_wing.
- `protect_names` (Phase B, spec 2026-11-09-wing-leaders-phase-b-design.md
  §3) is read at use, from the ships the OTHER side's AI weights
  (`km_targeting.priorities_for(<other allegiance>)`): a friendly wing
  protects every Defeat-listed ship, friendly or neutral (never one in
  pEnemies); an enemy wing protects the Victory-listed ships in pEnemies.
  The player's group's wing also protects the player's ship.

Mechanism (no SDK edit), the km_targeting pattern: the member modules'
CreateAI is wrapped for the battle. For a member ship the wrapper answers the
module's own `App.ObjectGroup_FromModule("QuickBattle.QuickBattle",
<attacked side>)` with the wing's `target_group` for that one call -- so every
SelectTarget built there shares the wing group, which the brain only ever
mutates (spec §2) -- and returns `tree.wrap_tree(pShip, <stock tree>, wing)`.
An empty wing group gets BC's pEnemies placeholder name for the call
(every enemy late, or the brain wrote {}): the SDK attack AIs index the
group's first name (issue #36).
Any other ship goes through untouched. km_targeting wraps on top of this
wrapper (its own tag attribute, so neither mistakes the other's wrapper for
its own) and, for a ship `owns` names, calls straight through without its
own redirect.

Wing chains are armed (`service.arm`) after every initial member is added:
`begin` runs after GenerateShips, so the ships exist and their rated power
can be read.

`reset()` (from battle_end.reset: End Combat, Restart, the end timer, a
mission swap) restores every wrapped CreateAI and resets the wing service.
battle_end.reset calls km_targeting.reset first: km's wrapper sits on top.
"""
from __future__ import annotations

import logging

_log = logging.getLogger(__name__)

QB_MODULE = "QuickBattle.QuickBattle"
MEMBER_MODULES = ("QuickBattleAI", "QuickBattleFriendlyAI")
_ORIG_ATTR = "_dauntless_wings_qb_orig"
# The name StartSimulation2 puts in an empty pEnemies (QuickBattle.py:3106).
PLACEHOLDER_TARGET = "This ship probably wont exist"
# allegiance -> the QuickBattle group that side's attack AI targets
_ATTACKED = {"enemy": "pFriendlies", "friendly": "pEnemies"}
# allegiance -> the side whose weighted (km) ships this side protects
_OTHER = {"enemy": "friendly", "friendly": "enemy"}

_wrapped: list = []          # (module, original CreateAI)
_owned: dict = {}            # non-player member name -> its wing
_attacked: dict = {}         # wing id -> the attacked QuickBattle group attr
_by_group: dict = {}         # QB group id -> its wing
_first_wave: dict = {}       # all-late group id -> its first mobile
                             # arrivals' warp_in_s (None until one arrives)
_difficulty_logged = False   # the QB difficulty fallback, said once


def _is_mobile(ship) -> bool:
    """A ship that can move: an impulse engine whose authored max speed
    (the property's, not the damage-derated live figure) is above 0."""
    if ship is None:
        return False
    engine = ship.GetImpulseEngineSubsystem()
    prop = engine.GetProperty() if engine is not None else None
    speed = prop.GetMaxSpeed() if prop is not None else None
    return speed is not None and float(speed) > 0.0


def _member_module(qb, order):
    """The order's AI module name when it makes the ship a wing member,
    else None (station AI, neutral, no details)."""
    from engine.quickbattle import spawn
    side = spawn._SIDE.get(order.allegiance)
    if side is None:
        return None
    try:
        ai = spawn._details(qb, order.class_id, side)[0]
    except Exception:
        _log.exception("quickbattle wings: no AI module for %s", order.class_id)
        return None
    return ai if ai in MEMBER_MODULES else None


def group_sizes(plan) -> dict:
    """QB group id -> how many ships its setup holds: every order (late
    and station ones too) plus the player in its own group."""
    sizes = {plan.player.group_id: 1}
    for order in plan.orders:
        sizes[order.group_id] = sizes.get(order.group_id, 0) + 1
    return sizes


def arm(qb, plan) -> None:
    """Create, fill and arm the battle's wings and wrap the member AI
    modules. Never called with a stale battle: resets first."""
    import App
    from engine.quickbattle import km_targeting, naming
    from engine.wings import roster, service
    reset()
    if plan is not None:
        from engine.instincts import switch
        switch.set_battle(plan.instincts)
    if (plan is None or not service.enabled()
            or not plan.wings):    # the setup's switch Off
        return
    groups: dict = {}            # group id -> (allegiance, [initial names])
    late: set = set()            # group ids with a late order
    modules: list = []
    sizes = group_sizes(plan)
    for n, order in enumerate(plan.orders, start=1):
        if sizes[order.group_id] < 2:
            continue             # a lone ship fights stock (Mark 2026-11-13)
        ai = _member_module(qb, order)
        if ai is None:
            continue
        name = naming.object_name(order.title, n)
        if order.warp_in_s > 0:
            late.add(order.group_id)
        elif not _is_mobile(App.ShipClass_GetObject(None, name)):
            continue             # a station (or a ship that did not spawn)
        _alleg, members = groups.setdefault(order.group_id, (order.allegiance, []))
        if order.warp_in_s <= 0:
            members.append(name)
        if ai not in modules:
            modules.append(ai)
    for gid, (allegiance, members) in groups.items():
        attacked = _ATTACKED[allegiance]
        wing = roster.create_wing(
            "qb:" + gid, App.ObjectGroup_FromModule(QB_MODULE, attacked),
            km_priorities=lambda a=allegiance: km_targeting.priorities_for(a))
        wing.side = allegiance
        _attacked[wing.wing_id] = attacked
        _by_group[gid] = wing
        for name in members:
            roster.add_member(wing, name)
            _owned[name] = wing
        if not wing.members and gid in late:
            # All late: its first mobile arrival wave will build the chain.
            _first_wave[gid] = None
    player_wing = _by_group.get(plan.player.group_id)
    for gid, (allegiance, _members) in groups.items():
        wing = _by_group[gid]
        wing.protect_names = (
            lambda a=allegiance, p=(wing is player_wing):
            _protect_names(a, p))
    for name in modules:
        _wrap(name)
    for wing in _by_group.values():
        service.arm(wing)
    service.set_player_wing(player_wing.wing_id if player_wing else None)


def _protect_names(allegiance, with_player) -> list:
    """The names a wing of `allegiance` protects, now (module docstring)."""
    import App
    from engine.quickbattle import km_targeting
    out = []
    enemies = App.ObjectGroup_FromModule(QB_MODULE, "pEnemies")
    for name in km_targeting.priorities_for(_OTHER[allegiance]):
        in_enemies = enemies is not None and enemies.IsNameInGroup(name)
        # Friendly wings: any Defeat ship not an enemy (neutrals included).
        # Enemy wings: Victory ships that are enemies.
        if in_enemies == (allegiance == "enemy"):
            out.append(name)
    if with_player:
        game = App.Game_GetCurrentGame()
        player = game.GetPlayer() if game is not None else None
        if player is not None and player.GetName() not in out:
            out.append(player.GetName())
    return out


def _wrap(module_name) -> None:
    try:
        # As StartSimulation2 and late_arrivals resolve it.
        module = __import__(module_name)
    except Exception:
        _log.exception("quickbattle wings: cannot import AI %s; its ships "
                       "fight without wings", module_name)
        return
    orig = getattr(module, "CreateAI", None)
    if orig is None or getattr(orig, _ORIG_ATTR, None) is not None:
        return

    def CreateAI(pShip, *args, **kw):
        return _create_ai(orig, pShip, args, kw)

    setattr(CreateAI, _ORIG_ATTR, orig)
    module.CreateAI = CreateAI
    _wrapped.append((module, orig))


def owns(name) -> bool:
    """True when `name` is a wing member whose CreateAI this module
    redirects (km_targeting then leaves the redirect to us)."""
    return name in _owned


def _create_ai(orig, pShip, args, kw):
    global _difficulty_logged
    wing = _owned.get(pShip.GetName()) if pShip is not None else None
    if wing is None:
        return orig(pShip, *args, **kw)
    import App
    from engine.wings import tree
    group, attacked = wing.target_group, _attacked[wing.wing_id]
    real = App.ObjectGroup_FromModule

    def FromModule(module_name, attr_name):
        if module_name == QB_MODULE and attr_name == attacked:
            return group
        return real(module_name, attr_name)

    # Listed (km) ships the enemy group lacks -- a neutral protect target --
    # are candidates from the start; km is armed by now (battle_end.begin
    # arms it after us, StartSimulation2 runs CreateAI after that).
    try:
        for name, priority in wing.km_priorities().items():
            if not group.IsNameInGroup(name):
                group[name] = {"Priority": priority}
    except Exception:
        _log.exception("quickbattle wings: listed ships not seeded for %s",
                       pShip.GetName())
    if not group.GetNameTuple():
        # The SDK attack AIs read the group's first name (FedAttack,
        # NonFedAttack, CloakAttack: GetNameTuple()[0]) and raise on an
        # empty group. Empty here when every enemy warps in late (the wings
        # arm inside GenerateShips) or the brain wrote {} (withdraw, feint).
        # BC's own rule for pEnemies (QuickBattle.py:3105-3106); the brain's
        # next write drops it.
        group[PLACEHOLDER_TARGET] = {"Priority": 0.0}
    from engine.instincts import attack_range
    # The ship's temperament range (instincts spec §10.1) for this one
    # build; its BuilderAIs are activated as the scope ends, after the
    # group redirect is gone (as the walk would activate them).
    with attack_range.building(pShip) as profile:
        App.ObjectGroup_FromModule = FromModule
        try:
            stock = orig(pShip, *args, **kw)
        finally:
            App.ObjectGroup_FromModule = real
    member = wing.members.get(pShip.GetName())
    if member is not None:
        member.keep_gu = attack_range.keep_gu(profile)
    try:
        try:
            import QuickBattle.QuickBattle as qb
            kw = tree.fire_keywords(qb.GetCurrentAILevel())
        except Exception as exc:
            kw = None                  # wrap_tree's default difficulty
            if not _difficulty_logged:
                _difficulty_logged = True
                _log.warning("quickbattle wings: QB difficulty not read "
                             "(%s: %s): wing FireScripts use the default "
                             "difficulty", type(exc).__name__, exc)
        return tree.wrap_tree(pShip, stock, wing, fire_keywords=kw)
    except Exception:
        # StartSimulation2's AI loop runs this: the ship keeps its stock tree.
        _log.exception("quickbattle wings: tree not wrapped for %s",
                       pShip.GetName())
        return stock


def ship_arrived(qb, order, name) -> None:
    """A late ship of `order` is in the battle, its AI not yet set: it joins
    its group's wing -- in the chain only when the wing had no initial
    member and this is its first MOBILE arrival wave (the chain is rebuilt
    after each), otherwise outside it. Never raises."""
    if not _by_group:
        return
    try:
        import App
        from engine.wings import brain, roster
        wing = _by_group.get(order.group_id)
        if wing is None or _member_module(qb, order) is None:
            return
        if not _is_mobile(App.ShipClass_GetObject(None, name)):
            return
        gid = order.group_id
        if gid in _first_wave and _first_wave[gid] is None:
            _first_wave[gid] = order.warp_in_s       # first mobile arrival
        eligible = gid in _first_wave and _first_wave[gid] == order.warp_in_s
        roster.add_member(wing, name, chain_eligible=eligible)
        _owned[name] = wing
        if eligible:
            brain.arm_chain(wing)
    except Exception:
        _log.exception("quickbattle wings: %s did not join its wing", name)


def reset() -> None:
    """Restore every wrapped CreateAI and drop every wing."""
    from engine.wings import service
    for module, orig in reversed(_wrapped):
        current = getattr(module, "CreateAI", None)
        if getattr(current, _ORIG_ATTR, None) is orig:
            module.CreateAI = orig
    _wrapped.clear()
    _owned.clear()
    _attacked.clear()
    _by_group.clear()
    _first_wave.clear()
    global _difficulty_logged
    _difficulty_logged = False
    from engine.instincts import attack_range, switch
    switch.reset()
    attack_range.reset()
    service.reset()
