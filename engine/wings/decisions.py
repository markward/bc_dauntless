"""Wing decision registry and the Phase A decisions (spec §8). Pure."""
import copy
import dataclasses
import math
from dataclasses import dataclass, field
from typing import Mapping, Optional

from engine.wings import allies as _allies
from engine.wings import assess, attack, dials, protect


@dataclass
class Context:
    members: list
    anchor: assess.ShipView
    enemies: list
    current: Optional[str] = None
    protectees: list = ()
    rates: dict = field(default_factory=dict)
    armed_strength: float = 0.0
    now: float = 0.0
    withdraw_since: Optional[float] = None
    withdraw_cooldown_until: float = -1.0
    clear_since: Optional[float] = None
    player_commands: bool = False
    slot_eligible: int = 0
    # The target a running disable started on (the wing's disable_target,
    # which a command-away does not clear, as it does the primary): the
    # latch keys on it. disable_done: targets disable never re-enters
    # against (the brain's cap, or a disable that ended with the target
    # alive).
    disable_target: Optional[str] = None
    disable_done: frozenset = frozenset()
    # Last tick's slot-holders and the held reserve: their stations hang off
    # the primary or their own bearing, not the anchor, so Regroup does not
    # count them as strays (review M7).
    slot_holders: frozenset = frozenset()
    reserve: Optional[str] = None
    # Seconds the current decision has been current (0 with none), and the
    # protectee a running protect covers: protect holds protect_min_s on
    # it, and a young attack decision is not cut off by attacker count.
    decision_age_s: float = 0.0
    protect_prev: Optional[str] = None
    # Ordinary wing members: protect.threatened's real-danger rule.
    strict_protectees: frozenset = frozenset()
    # Phase D: the WingStatus of the other wings on this wing's side.
    allies: tuple = ()
    # Phase D latches and cooldowns, filled by the brain: the ally a running
    # reinforce is helping and the allies on reinforce cooldown; the ally a
    # running feint is luring toward, whether the feint cooldown is over,
    # and how long no enemy has been within engage_gu of our anchor while
    # feinting; how long the current decision has been current.
    reinforce_ally: Optional[str] = None
    reinforce_done: frozenset = frozenset()
    feint_ally: Optional[str] = None
    feint_ready: bool = True
    feint_quiet_s: float = 0.0
    # The ally a running flank swings round (a latched flank keeps it) and
    # the allies on flank cooldown (a flank that ran to flank_max_s).
    flank_ally: Optional[str] = None
    flank_done: frozenset = frozenset()
    # The ally a running screen covers (a latched screen keeps it) and the
    # allies on screen cooldown (a screen that ran to screen_max_s).
    screen_ally: Optional[str] = None
    screen_done: frozenset = frozenset()
    # This wing is the player's escort (service.set_player_wing): it stays
    # with the player, so it never reinforces, feints, screens or flanks.
    escorts_player: bool = False
    # No first contact yet (the wing's contacted latch): target picks read
    # engage_gu instead of leash_gu (_reach_gu).
    opening: bool = False
    # Temperament: per-decision score multipliers (decision name -> factor),
    # applied once in pick. Empty = today's behaviour.
    score_mult: Mapping[str, float] = field(default_factory=dict)
    # The member a running sacrifice withdraw left behind (the wing's
    # sacrifice latch), or None.
    sacrifice: Optional[str] = None
    # Wing.sacrifice_spent: a stayer picked since the cooldown last ran out.
    sacrifice_spent: bool = False


@dataclass
class Choice:
    primary: Optional[str]
    secondaries: tuple = ()
    gather: bool = False
    protectee: Optional[str] = None
    withdraw: bool = False
    slot_dirs: tuple = ()
    weapons_first: bool = False
    slot_all: bool = False
    # Phase D: far keeps the primary and secondaries beyond leash
    # (reinforce); a hold point and its kind ("screen" | "flank" | "feint")
    # for the hold branch; the ally the decision is about.
    far: bool = False
    hold_point: Optional[tuple] = None
    hold_kind: Optional[str] = None
    ally: Optional[str] = None
    # A sacrifice withdraw (spec §10.2): the member that stays and fights
    # while the rest withdraw (withdraw stays True).
    stay: Optional[str] = None


def _memo(ctx, kind, inputs, compute):
    """compute() once per context while `inputs` are unchanged (the same
    objects, the same dial values): every decision's score and the winner's
    choose read the same reach, side strengths and swarm choice in one tick.
    Kept off the dataclass fields, so a dataclasses.replace() copy starts
    empty and repr / == are unchanged."""
    memo = ctx.__dict__.setdefault("_memo", {})
    hit = memo.get(kind)
    # Tuple == tests each pair by identity first: the context's lists and
    # anchor match by identity, the dial floats by value.
    if hit is not None and hit[0] == inputs:
        return hit[1]
    value = compute()
    memo[kind] = (inputs, value)
    return value


def _reach_gu(ctx) -> float:
    """The radius every target pick reads: leash_gu, or engage_gu before
    the wing's first contact (ctx.opening; the brain then marks the choice
    far, so the group keeps the pick past the leash).

    Quick Battle mirrors its rows around the player, and "Standard" range
    is 35 km = 200 GU = leash_gu: each enemy commander had exactly one ship
    inside its leash, the one straight opposite (the player, for a slot-0
    commander). "Weakest in reach" was then that ship, alone in the target
    group, and the whole wing piled onto it from the first tick."""
    return dials.get("engage_gu" if ctx.opening else "leash_gu")


def _within(ctx, kind, radius):
    return list(_memo(
        ctx, kind, (ctx.enemies, ctx.anchor, radius),
        lambda: [e for e in ctx.enemies
                 if assess.dist(e.pos, ctx.anchor.pos) <= radius]))


def _in_reach(ctx):
    return _within(ctx, "reach", _reach_gu(ctx))


def _in_leash(ctx):
    """Enemies within leash_gu, opening or not: disable's pool. A disable
    is an all-out assault on a much stronger ship; started from engage_gu
    it charged a ship the wing should lure to an ally (Phase D feint)."""
    return _within(ctx, "leash", dials.get("leash_gu"))


def _near(ctx):
    """Enemies within engage_gu of the anchor (we are engaged when any)."""
    engage = dials.get("engage_gu")
    return list(_memo(
        ctx, "near", (ctx.enemies, ctx.anchor, engage),
        lambda: [e for e in ctx.enemies
                 if assess.dist(e.pos, ctx.anchor.pos) <= engage]))


def seed_near(ctx, near) -> None:
    """Hand _near the list the brain already filtered (the same test,
    dist <= engage_gu from the anchor, over the same enemies list) so a
    tick filters its enemies at engage range once. The memo key and inputs
    are _near's own, so a reassigned field or a changed dial recomputes."""
    engage = dials.get("engage_gu")
    ctx.__dict__.setdefault("_memo", {})["near"] = (
        (ctx.enemies, ctx.anchor, engage), list(near))


def _sides(ctx, engage):
    """(our, their) strength within `engage` of the anchor."""
    return _memo(
        ctx, "sides", (ctx.members, ctx.enemies, ctx.anchor, engage),
        lambda: (assess.side_strength(ctx.members, ctx.anchor.pos, engage),
                 assess.side_strength(ctx.enemies, ctx.anchor.pos, engage)))


def _outmatched(ctx) -> bool:
    ours, theirs = _sides(ctx, dials.get("engage_gu"))
    return ours < dials.get("odds_ratio") * theirs


def _weakest_choice(ctx, gather=False) -> Choice:
    """The weakest enemy in reach, then the next two. An enemy falling back
    to recharge (retiring) comes after every one still fighting: chasing it
    strung the wing out and ended each focus_face within seconds (D play
    test, 2026-11-10)."""
    reach = sorted(_in_reach(ctx),
                   key=lambda v: (v.retiring, assess.strength(v), v.name))
    if not reach:
        return Choice(None, (), gather)
    return Choice(reach[0].name, tuple(v.name for v in reach[1:3]), gather)


class Regroup:
    name = "regroup"

    def score(self, ctx: Context) -> float:
        others = [m for m in ctx.members if m.name != ctx.anchor.name
                  and m.name not in ctx.slot_holders
                  and m.name != ctx.reserve]
        radius = dials.get("leash_gu") + dials.get("leash_slack_gu")
        return 2.0 * assess.fraction_beyond(others, ctx.anchor.pos, radius)

    def choose(self, ctx: Context) -> Choice:
        return _weakest_choice(ctx, gather=True)


class SwarmWeakest:
    name = "swarm_weakest"

    def score(self, ctx: Context) -> float:
        return 0.4 if _outmatched(ctx) else 1.0

    def choose(self, ctx: Context) -> Choice:
        return _weakest_choice(ctx)


class SwarmCommander:
    name = "swarm_commander"

    def score(self, ctx: Context) -> float:
        if _outmatched(ctx) and any(e.is_commander for e in _in_reach(ctx)):
            return 1.0
        return 0.3

    def choose(self, ctx: Context) -> Choice:
        reach = _in_reach(ctx)
        cmds = [e for e in reach if e.is_commander]
        if not cmds:
            return Choice(None, (), False)
        cmd = min(cmds, key=lambda e: (assess.dist(e.pos, ctx.anchor.pos),
                                       e.name))
        mates = sorted((e for e in reach
                        if e.wing_id == cmd.wing_id and e.name != cmd.name),
                       key=lambda e: (assess.dist(e.pos, cmd.pos), e.name))
        return Choice(cmd.name, tuple(e.name for e in mates[:2]), False)


_ATTACKS = frozenset({"focus_face", "envelop", "disable"})


def _protectee(ctx):
    """The protectee protect covers this tick, or None.

    Fresh: protect.threatened (heavy fire: heavy_fire_frac lost in the
    window, or heavy_fire_attackers on it). A young attack decision
    (focus_face, envelop, disable; under attack_min_s) is cut off only by
    real damage, never by the attacker count alone. Dwell: a protect under
    protect_min_s keeps its protectee while it lives and has an attacker in
    reach. Mark's C play test (2026-11-10): the attacker count came and
    went, protect and focus_face swapped every few seconds, and each swap
    ended the flank slots before they formed."""
    hit = protect.threatened(ctx.protectees, ctx.rates, ctx.enemies,
                             ctx.anchor, ctx.strict_protectees)
    if (hit is not None and ctx.current in _ATTACKS
            and ctx.decision_age_s < dials.get("attack_min_s")
            and ctx.rates.get(hit.name, 0.0) < dials.get("heavy_fire_frac")):
        hit = None
    if hit is not None:
        return hit
    if (ctx.current == "protect" and ctx.protect_prev is not None
            and ctx.decision_age_s < dials.get("protect_min_s")):
        p = next((p for p in ctx.protectees if p.name == ctx.protect_prev),
                 None)
        if p is not None and protect.attackers_of(
                p.name, ctx.enemies, ctx.anchor.pos, dials.get("engage_gu")):
            return p
    return None


class Protect:
    name = "protect"

    def score(self, ctx: Context) -> float:
        return 1.5 if _protectee(ctx) is not None else 0.0

    def choose(self, ctx: Context) -> Choice:
        p = _protectee(ctx)
        if p is None:
            return Choice(None, ())
        atk = sorted(protect.attackers_of(p.name, ctx.enemies, ctx.anchor.pos,
                                          dials.get("engage_gu")),
                     key=lambda e: (assess.dist(e.pos, p.pos), e.name))
        # _protectee() only returns a protectee with an attacker in reach.
        return Choice(atk[0].name, tuple(e.name for e in atk[1:3]),
                      protectee=p.name)


class Withdraw:
    name = "withdraw"

    def score(self, ctx: Context) -> float:
        odds = dials.get("withdraw_odds")
        ours, theirs = _sides(ctx, dials.get("engage_gu"))
        if ctx.withdraw_since is not None:
            if (ctx.now - ctx.withdraw_since >= dials.get("withdraw_max_s")
                    or (ctx.clear_since is not None
                        and ctx.now - ctx.clear_since
                        >= dials.get("withdraw_clear_s"))
                    or (theirs > 0 and ours >= odds * 1.5 * theirs)):
                return 0.0
            return 2.5
        if ctx.player_commands:
            return 0.0
        if ctx.now >= ctx.withdraw_cooldown_until and ours < odds * theirs:
            members = sum(assess.strength(m) for m in ctx.members)
            if members < dials.get("withdraw_wing_frac") * ctx.armed_strength:
                return 2.5
        if (_may_sacrifice(ctx) and _hammered(ctx) is not None
                and ours < odds * 1.5 * theirs):
            # A sacrifice starts in the cooldown too, once: an ordinary
            # withdraw at first contact must not lock it out (Mark's
            # 2026-12-02 play test), and one that ended must not restart
            # next tick (its start test is its end test's opposite). One
            # its own end rule would end next tick never starts.
            return 2.5
        return 0.0

    def choose(self, ctx: Context) -> Choice:
        # Every member withdraws on its own line (brain._apply_moves): no
        # gather, nobody waits for the commander. A sacrifice's stayer is
        # kept while the withdraw runs, unless the dial is off (a handover
        # to another temperament), it died or it now commands. A withdraw
        # that has not spent its one sacrifice takes the most hammered
        # member, at its start or later (a ship hammered while the wing
        # withdraws cannot get away); once spent, nobody else is turned
        # back, so the rest get away.
        stay = ctx.sacrifice if ctx.withdraw_since is not None else None
        if (stay is not None
                and (dials.get("sacrifice") < 1 or stay == ctx.anchor.name
                     or not any(m.name == stay for m in ctx.members))):
            stay = None
        if stay is None and _may_sacrifice(ctx):
            stay = _hammered(ctx)
        return Choice(None, (), withdraw=True, stay=stay)


def _may_sacrifice(ctx) -> bool:
    """A stayer may be picked: none picked since the cooldown last ran out
    (a withdraw starting outside the cooldown starts afresh; brain resets
    Wing.sacrifice_spent then)."""
    if ctx.withdraw_since is None and ctx.now >= ctx.withdraw_cooldown_until:
        return True
    return not ctx.sacrifice_spent


def _hammered(ctx):
    """The member a sacrifice leaves behind, or None (dial `sacrifice` off,
    or nobody hammered). Hammered: not the commander, an attacker within
    engage_gu OF THE MEMBER (protect.attackers_of; the reach brain uses to
    release an idle stayer, so a released one is not picked again) and at
    least heavy_fire_frac of its strength lost in the window; the attacker
    count alone never counts. The most hammered stays (ties by name)."""
    if not dials.get("sacrifice"):
        return None
    reach = dials.get("engage_gu")
    heavy = dials.get("heavy_fire_frac")
    best = None
    for m in ctx.members:
        rate = ctx.rates.get(m.name, 0.0)
        if m.name == ctx.anchor.name or rate < heavy:
            continue
        if not protect.attackers_of(m.name, ctx.enemies, m.pos, reach):
            continue
        key = (-rate, m.name)
        if best is None or key < best:
            best = key
    return best[1] if best else None


def swarm_choice(ctx: Context) -> Choice:
    """What the higher-scoring swarm decision would choose (tie: weakest),
    without stickiness. Made once per context (a copy each call: a caller
    may replace fields on what it gets)."""
    def compute():
        weakest, cmdr = SwarmWeakest(), SwarmCommander()
        if cmdr.score(ctx) > weakest.score(ctx):
            return cmdr.choose(ctx)
        return weakest.choose(ctx)
    inputs = (ctx.members, ctx.enemies, ctx.anchor, _reach_gu(ctx),
              dials.get("engage_gu"), dials.get("odds_ratio"))
    return copy.copy(_memo(ctx, "swarm", inputs, compute))


def _primary_view(ctx):
    """(swarm choice, the primary's view in ctx.enemies or None)."""
    choice = swarm_choice(ctx)
    if choice.primary is None:
        return choice, None
    for e in ctx.enemies:
        if e.name == choice.primary:
            return choice, e
    return choice, None


class FocusFace:
    name = "focus_face"

    def _target(self, ctx):
        choice, p = _primary_view(ctx)
        if p is None or len(p.faces) != 6:
            return choice, None
        if p not in _in_reach(ctx):
            return choice, None
        return choice, p

    def score(self, ctx: Context) -> float:
        _, p = self._target(ctx)
        if p is None or ctx.slot_eligible < 2:
            return 0.0
        face, value = attack.weakest_face(p.faces)
        limit = dials.get("face_weak")
        if ctx.current == self.name:
            limit += 0.2
        if not value < limit:
            return 0.0
        others = (sum(p.faces) - value) / 5.0
        return 1.2 if others >= 0.6 else 0.0

    def choose(self, ctx: Context) -> Choice:
        choice, p = self._target(ctx)
        if p is None:
            return choice
        n = min(int(dials.get("attack_slots")), ctx.slot_eligible)
        if n <= 0:
            return choice
        face, _ = attack.weakest_face(p.faces)
        return dataclasses.replace(choice,
                                   slot_dirs=attack.focus_dirs(face, n))


def focus_face_end_reason(ctx: Context, prev_target) -> str:
    """Why focus_face no longer holds on `prev_target` (last tick's
    primary), for the brain's log: the first of FocusFace's own gates that
    fails, else "outscored". D play test 2 (2026-11-10): focus_face and
    swarm alternated every few seconds and the log could not say why."""
    view = next((e for e in ctx.enemies if e.name == prev_target), None)
    if view is None:
        return "target gone"
    if view.retiring:
        return "target falling back"
    choice, _ = _primary_view(ctx)
    if choice.primary is not None and choice.primary != prev_target:
        return "new weakest target %s" % choice.primary
    if len(view.faces) != 6:
        return "no shield faces"
    if view not in _in_reach(ctx):
        return "target out of reach"
    if ctx.slot_eligible < 2:
        return "too few free ships"
    _, value = attack.weakest_face(view.faces)
    limit = dials.get("face_weak")
    if ctx.current == FocusFace.name:
        limit += 0.2
    if not value < limit:
        return "weak face recovered"
    if (sum(view.faces) - value) / 5.0 < 0.6:
        return "other faces down"
    return "outscored"


class Envelop:
    name = "envelop"

    def _target(self, ctx):
        choice, p = _primary_view(ctx)
        if p is None or len(p.faces) != 6 or p not in _in_reach(ctx):
            return choice, None
        return choice, p

    def score(self, ctx: Context) -> float:
        _, p = self._target(ctx)
        if p is None or ctx.slot_eligible < 3:
            return 0.0
        if min(p.faces) < dials.get("face_weak"):
            return 0.0
        return 1.05 if sum(p.faces) / 6.0 >= 0.5 else 0.0

    def choose(self, ctx: Context) -> Choice:
        choice, p = self._target(ctx)
        if p is None:
            return choice
        n = min(int(dials.get("attack_slots")), ctx.slot_eligible)
        if n <= 0:
            return choice
        return dataclasses.replace(choice, slot_dirs=attack.envelop_dirs(n))


def _disable_target(ctx):
    """The ship to disable, or None. A running disable is latched on its
    target (ctx.disable_target) while it is alive, in reach, not done and
    its weapons are up: the strength ratio is not re-checked, because
    stripping the shields alone halves it (final review I1). Otherwise the
    entry gate: the strongest not-done enemy in reach, weapons up, at least
    disable_threat x our strongest member. The latch keys on
    ctx.disable_target alone: the brain keeps it only while a disable runs
    (and across a command-away, which clears the decision itself)."""
    reach = [e for e in _in_leash(ctx) if e.name not in ctx.disable_done]
    if ctx.disable_target is not None:
        big = next((e for e in reach if e.name == ctx.disable_target), None)
        return None if big is None or big.weapons_down else big
    if not reach or not ctx.members:
        return None
    big = min(reach, key=lambda e: (-assess.strength(e), e.name))
    mine = max(assess.strength(m) for m in ctx.members)
    if big.weapons_down:
        return None
    if assess.strength(big) < dials.get("disable_threat") * mine:
        return None
    return big


class Disable:
    name = "disable"

    def score(self, ctx: Context) -> float:
        return 1.3 if _disable_target(ctx) is not None else 0.0

    def choose(self, ctx: Context) -> Choice:
        big = _disable_target(ctx)
        if big is None:
            return swarm_choice(ctx)
        rest = tuple(n for n in swarm_choice(ctx).secondaries
                     if n != big.name)
        # The five base envelop axes: the brain spreads them once over
        # every holder (slot_all); spreading an already-spread list put two
        # holders on one point.
        return Choice(big.name, rest,
                      slot_dirs=attack.envelop_dirs(len(attack.ENVELOP_ORDER)),
                      weapons_first=True, slot_all=True)


# --- Phase D: wings working together (spec 2026-11-09 phase D §4-§6) ------

def _strength_frac(ctx) -> float:
    """Our live strength / armed strength, as the published status."""
    armed = ctx.armed_strength
    if not armed:
        return 0.0
    return sum(assess.strength(m) for m in ctx.members) / armed


def _ally(ctx, wing_id):
    return next((a for a in ctx.allies if a.wing_id == wing_id), None)


def _to(ctx, a) -> float:
    return assess.dist(a.anchor, ctx.anchor.pos)


def _odds(a) -> float:
    return a.ours / a.theirs if a.theirs > 0 else math.inf


def _ally_enemies(ctx, a):
    """Our enemies within engage_gu of ally a's anchor, nearest it first
    (ties by name). Memoised per ally: score and choose read the same."""
    engage = dials.get("engage_gu")
    return _memo(
        ctx, ("ally_enemies", a.wing_id), (ctx.enemies, a.anchor, engage),
        lambda: sorted(
            (e for e in ctx.enemies if assess.dist(e.pos, a.anchor) <= engage),
            key=lambda e: (assess.dist(e.pos, a.anchor), e.name)))


def _reinforce_ally(ctx):
    """The ally to reinforce, or None. Latched (a current reinforce on
    ctx.reinforce_ally): only the end conditions -- arrival within leash of
    its anchor, it no longer in trouble or gone, the reinforce_max_s cap.
    Otherwise the entry gate: we are not engaged or can spare the help, and
    the in-trouble ally within reinforce_range_gu with the worst odds
    (ties: nearest), skipping allies on cooldown. Either way an ally none
    of our enemies is near gives no far primary, so it is no reinforce.
    Arrival hysteresis: entry needs the ally beyond leash_gu +
    leash_slack_gu, the latched end is at leash_gu."""
    if ctx.escorts_player:
        return None
    leash = dials.get("leash_gu")
    if ctx.current == "reinforce" and ctx.reinforce_ally is not None:
        a = _ally(ctx, ctx.reinforce_ally)
        if (a is None or not _allies.in_trouble(a) or _to(ctx, a) <= leash
                or ctx.decision_age_s >= dials.get("reinforce_max_s")
                or not _ally_enemies(ctx, a)):
            return None
        return a
    if _near(ctx):
        ours, theirs = _sides(ctx, dials.get("engage_gu"))
        if not ours >= dials.get("reinforce_spare_odds") * theirs:
            return None
    reach = dials.get("reinforce_range_gu")
    enter = leash + dials.get("leash_slack_gu")
    cands = [a for a in ctx.allies
             if a.wing_id not in ctx.reinforce_done and _allies.in_trouble(a)
             and enter < _to(ctx, a) <= reach and _ally_enemies(ctx, a)]
    if not cands:
        return None
    return min(cands, key=lambda a: (_odds(a), _to(ctx, a), a.wing_id))


class Reinforce:
    name = "reinforce"

    def score(self, ctx: Context) -> float:
        return 1.25 if _reinforce_ally(ctx) is not None else 0.0

    def choose(self, ctx: Context) -> Choice:
        a = _reinforce_ally(ctx)
        if a is None:
            return swarm_choice(ctx)
        theirs = _ally_enemies(ctx, a)
        return Choice(theirs[0].name, tuple(e.name for e in theirs[1:3]),
                      far=True, ally=a.wing_id)


def _feint_ally(ctx):
    """The ally F to lure toward, or None. Latched (a current feint on
    ctx.feint_ally): only the §6 ends -- we are within feint_stop_gu + 50
    of F, F is engaged (the trap is sprung, or F is busy elsewhere) or gone,
    no enemy near us for 10 s, the feint_max_s cap. Otherwise the entry
    gate: we are engaged at strength_frac >= 0.5 and not comfortably
    ahead (ours < feint_max_odds x theirs: a lure is for an enemy we
    cannot beat alone, fix wave I2), the cooldown is over, and the nearest
    F that is idle, at strength_frac >= 0.6, between engage_gu and
    feint_range_gu from us, with theirs <= (ours + F.ours) x feint_odds."""
    if ctx.escorts_player:
        return None
    if ctx.current == "feint" and ctx.feint_ally is not None:
        f = _ally(ctx, ctx.feint_ally)
        if (f is None or f.engaged
                or _to(ctx, f) <= dials.get("feint_stop_gu") + 50.0
                or ctx.feint_quiet_s >= 10.0
                or ctx.decision_age_s >= dials.get("feint_max_s")):
            return None
        return f
    if not ctx.feint_ready or not _near(ctx) or _strength_frac(ctx) < 0.5:
        return None
    engage = dials.get("engage_gu")
    ours, theirs = _sides(ctx, engage)
    if not ours < dials.get("feint_max_odds") * theirs:
        return None
    lo, hi = engage, dials.get("feint_range_gu")
    odds = dials.get("feint_odds")
    cands = [f for f in ctx.allies
             if not f.engaged and f.strength_frac >= 0.6
             and lo < _to(ctx, f) <= hi
             and theirs <= (ours + f.ours) * odds]
    if not cands:
        return None
    return min(cands, key=lambda f: (_to(ctx, f), f.wing_id))


class Feint:
    name = "feint"

    def score(self, ctx: Context) -> float:
        return 1.2 if _feint_ally(ctx) is not None else 0.0

    def choose(self, ctx: Context) -> Choice:
        f = _feint_ally(ctx)
        if f is None:
            return swarm_choice(ctx)
        return Choice(None, (), hold_kind="feint", ally=f.wing_id,
                      hold_point=_allies.lure_point(ctx.anchor.pos, f.anchor))


def _closing_centroid(ctx, a):
    """Centroid of the enemies within screen_watch_gu of ally a's anchor,
    or None. Memoised per ally: score and choose read the same one."""
    watch = dials.get("screen_watch_gu")
    return _memo(
        ctx, ("watch", a.wing_id), (ctx.enemies, a.anchor, watch),
        lambda: assess.centroid(
            e for e in ctx.enemies if assess.dist(e.pos, a.anchor) <= watch))


def _screen_target(ctx):
    """(ally, enemy centroid) to screen, or None. We are not engaged and at
    strength_frac >= 0.6; the ally is weak (strength_frac < 0.5, or
    withdrawing) and within reinforce_range_gu of us; the enemies watched
    near it have not reached it (their centroid is beyond engage_gu). The
    weakest such ally, ties nearest, skipping allies on screen cooldown.
    Latched (a current screen WITH its ally, ctx.screen_ally; fix wave
    I5): only that ally, weak while strength_frac < 0.6 (hysteresis: an
    ally with its shields down reads about 0.5), and it ends at
    screen_max_s (the brain then puts the ally on screen cooldown)."""
    if ctx.escorts_player:
        return None
    if _near(ctx) or _strength_frac(ctx) < 0.6:
        return None
    latched = ctx.current == "screen" and ctx.screen_ally is not None
    if latched and ctx.decision_age_s >= dials.get("screen_max_s"):
        return None
    weak = 0.6 if latched else 0.5
    engage = dials.get("engage_gu")
    reach = dials.get("reinforce_range_gu")
    best = None
    for a in ctx.allies:
        if latched and a.wing_id != ctx.screen_ally:
            continue
        if not latched and a.wing_id in ctx.screen_done:
            continue
        if not (a.strength_frac < weak or a.decision == "withdraw"):
            continue
        if _to(ctx, a) > reach:
            continue
        c = _closing_centroid(ctx, a)
        if c is None or assess.dist(c, a.anchor) <= engage:
            continue
        key = (a.strength_frac, _to(ctx, a), a.wing_id)
        if best is None or key < best[0]:
            best = (key, a, c)
    return None if best is None else best[1:]


class Screen:
    name = "screen"

    def score(self, ctx: Context) -> float:
        return 1.15 if _screen_target(ctx) is not None else 0.0

    def choose(self, ctx: Context) -> Choice:
        hit = _screen_target(ctx)
        choice = swarm_choice(ctx)
        if hit is None:
            return choice
        a, c = hit
        return dataclasses.replace(
            choice, hold_point=_allies.screen_point(a.anchor, c),
            hold_kind="screen", ally=a.wing_id)


def _flank_target(ctx):
    """(ally, hold point) to flank, or None. Ends (checked latched or not):
    an enemy within engage_gu of our anchor, the ally not engaged, gone or
    in trouble (fix wave I4: a latched flank yields, so reinforce takes
    over for that ally), our anchor within leash_gu of the hold point
    (recomputed from the ally's status every tick). Latched it also ends
    at flank_max_s (the brain then puts the ally on flank cooldown).
    Entry adds: the ally is within reinforce_range_gu and not on flank
    cooldown; latched (a current flank) skips those two and keeps its
    ally. Latched means a current flank WITH its ally (ctx.flank_ally):
    without one (a stand-down) the entry gates apply. Arrival hysteresis:
    entry needs the hold point beyond leash_gu + leash_slack_gu, the end
    is at leash_gu. The nearest such ally."""
    if ctx.escorts_player:
        return None
    if _near(ctx):
        return None
    latched = ctx.current == "flank" and ctx.flank_ally is not None
    if latched and ctx.decision_age_s >= dials.get("flank_max_s"):
        return None
    held = ctx.flank_ally if latched else None
    reach = dials.get("reinforce_range_gu")
    leash = dials.get("leash_gu")
    enter = leash + dials.get("leash_slack_gu")
    best = None
    for a in ctx.allies:
        if held is not None and a.wing_id != held:
            continue
        if not a.engaged or a.enemy_centroid is None:
            continue
        if _allies.in_trouble(a):
            continue
        if not latched and (a.wing_id in ctx.flank_done
                            or _to(ctx, a) > reach):
            continue
        p = _allies.flank_point(ctx.anchor.pos, a.anchor, a.enemy_centroid)
        if assess.dist(p, ctx.anchor.pos) <= (leash if latched else enter):
            continue
        key = (_to(ctx, a), a.wing_id)
        if best is None or key < best[0]:
            best = (key, a, p)
    return None if best is None else best[1:]


class Flank:
    name = "flank"

    def score(self, ctx: Context) -> float:
        return 1.1 if _flank_target(ctx) is not None else 0.0

    def choose(self, ctx: Context) -> Choice:
        hit = _flank_target(ctx)
        choice = swarm_choice(ctx)
        if hit is None:
            return choice
        a, p = hit
        return dataclasses.replace(choice, hold_point=p, hold_kind="flank",
                                   ally=a.wing_id)


def _stock() -> list:
    return [Regroup(), SwarmWeakest(), SwarmCommander(), Protect(),
            Withdraw(), FocusFace(), Envelop(), Disable(), Reinforce(),
            Feint(), Screen(), Flank()]


_registry: list = _stock()


def register(decision) -> None:
    """Add `decision` to the brain's registry; one with the same `name`
    replaces the entry. A decision has a `name` (str), `score(ctx)` (a
    float for a Context) and `choose(ctx)` (the Choice it makes)."""
    for i, d in enumerate(_registry):
        if d.name == decision.name:
            _registry[i] = decision
            return
    _registry.append(decision)


def registered() -> list:
    return list(_registry)


def reset_registry() -> None:
    _registry[:] = _stock()


# Phase A's decisions: stickiness damps flapping among these only.
BASELINE = frozenset({"swarm_weakest", "swarm_commander", "regroup"})


def _best(scored, current, bonus):
    """Highest score wins. The current decision gets the stickiness bonus
    and wins ties, but only while it scores above 0: a decision whose own
    rule says stop (an ended Withdraw) must never win on stickiness. On a
    tie otherwise, registration order (the earlier wins)."""
    best, best_score = None, None
    for d, s in scored:
        sticky = d.name == current and s > 0.0
        if sticky:
            s += bonus
        if best is None or s > best_score or (s == best_score and sticky):
            best, best_score = d, s
    return best


def pick(ctx: Context):
    """The decision for this tick; each score is read once.

    A current non-baseline decision (or none): _best over everything, the
    current with its stickiness bonus. A current BASELINE decision: the
    bonus only damps switches between baseline decisions (_best over
    them); a non-baseline decision wins if its raw score is strictly above
    the highest raw baseline score (ruling 2026-11-09: a sticky swarm at
    1.0 + 0.25 otherwise shut out every Phase C/D decision but disable)."""
    bonus = dials.get("stickiness")
    mult = ctx.score_mult
    scored = [(d, d.score(ctx) * mult.get(d.name, 1.0)) for d in _registry]
    base = [(d, s) for d, s in scored if d.name in BASELINE]
    if ctx.current not in BASELINE or not base:
        return _best(scored, ctx.current, bonus)
    winner = _best(base, ctx.current, bonus)
    others = [(d, s) for d, s in scored if d.name not in BASELINE]
    if others:
        top = max(s for _d, s in base)
        challenger, raw = max(
            others, key=lambda ds: ds[1])      # max keeps the first on ties
        if raw > top:
            return challenger
    return winner
