from engine.bridge_hit_reactions import (
    select_reaction, reaction_key, HitReactionHandler)

# Severity thresholds (verify against combat damage magnitudes in tuning):
#   damage < 15  -> React, Left/Right by bearing
#   15..50       -> Hit
#   >= 50        -> HitHard ; >= 120 -> Fly
#
# The KEY is BC's grammar (BridgeObjectClass::DoCrewReactions, RE repo
# bridge-character-system.md §6.4): <Location> + verb [+ "Standing"], or
# <Location> + "Fly". An unregistered key plays nothing.


def test_select_reaction_by_severity_and_direction():
    assert select_reaction(bearing_dot=+1.0, damage=5.0) == "ReactRight"
    assert select_reaction(bearing_dot=-1.0, damage=5.0) == "ReactLeft"
    assert select_reaction(bearing_dot=0.2, damage=30.0) == "Hit"
    assert select_reaction(bearing_dot=0.2, damage=80.0) == "HitHard"
    assert select_reaction(bearing_dot=0.2, damage=200.0) == "Fly"


def test_reaction_key_follows_bc_grammar():
    assert reaction_key("EBEngineer", "Hit", standing=False) == "EBEngineerHit"
    assert reaction_key("DBEngineer", "HitHard", standing=True) == \
        "DBEngineerHitHardStanding"
    assert reaction_key("DBScience", "ReactLeft", standing=True) == \
        "DBScienceReactLeftStanding"
    assert reaction_key("EBHelm", "ReactRight", standing=False) == \
        "EBHelmReactRight"
    # Fly never takes the Standing suffix.
    assert reaction_key("EBG2M", "Fly", standing=True) == "EBG2MFly"


class _Controller:
    """Retained only to satisfy the handler's constructor signature; the
    handler no longer submits through it."""
    def submit(self, ch, clips, priority):
        raise AssertionError("handler must not call controller.submit anymore")


class _Vec:
    def __init__(self, x, y, z): self.x, self.y, self.z = x, y, z
    def GetX(self): return self.x
    def GetY(self): return self.y
    def GetZ(self): return self.z


class _Col:
    def __init__(self, v): self._v = v
    def GetCol(self, i): return self._v        # always return the right axis


class _Ship:
    def __init__(self): pass
    def GetWorldLocation(self): return _Vec(0.0, 0.0, 0.0)
    def GetWorldRotation(self): return _Col(_Vec(1.0, 0.0, 0.0))   # right = +X


_CA = "Bridge.Characters.CommonAnimations."


class _Char:
    CAT_NON_INTERRUPTABLE = 2

    def __init__(self, location="DBGuest", animations=None, standing=0):
        self._render_instance = 3
        self._location = location
        self._standing = standing
        self._animations = list(animations if animations is not None else [
            ("DBGuestReactRight", _CA + "ReactRight")])
        self._going_to_animate = 0
        self.cleared = 0
        self.enqueued = []

    def GetLocation(self): return self._location
    def GetName(self): return self._location
    def IsStanding(self): return self._standing
    def IsHidden(self): return 0

    def ClearExtraAnimations(self):
        self.cleared += 1

    def IsGoingToAnimate(self):
        return self._going_to_animate

    def SetCurrentAnimation(self, play, category, flags=0, name=None, **kw):
        self.enqueued.append((play, category))


class _Event:
    def __init__(self, target, damage, hit):
        self._t, self._d, self._h = target, damage, hit
    def GetTarget(self): return self._t
    def GetDamage(self): return self._d
    def GetHitPoint(self): return self._h


_STARBOARD = _Vec(10.0, 0.0, 0.0)     # bearing_dot > 0
_PORT = _Vec(-10.0, 0.0, 0.0)         # bearing_dot < 0


_ALWAYS = {"React": 1, "Hit": 1, "HitHard": 1, "Fly": 1}


class _Renderer:
    def __init__(self):
        self.calls = []

    def add_officer_hit_sway(self, *args):
        self.calls.append(args)


class _Rng:
    """Fixed draws: random() -> `roll`, uniform(a, b) -> a / b / midpoint."""
    def __init__(self, roll, pick="lo"):
        self._roll, self._pick = roll, pick

    def random(self):
        return self._roll

    def uniform(self, a, b):
        return {"lo": a, "hi": b}[self._pick]


def _fire(monkeypatch, ch, damage, hit=_STARBOARD):
    """Fire one player hit at `ch`; return the builder module paths the handler
    resolved (one per enqueued reaction)."""
    import engine.bridge_hit_reactions as mod
    built = []

    def _build(module_path, character, anim_mgr):
        built.append(module_path)
        return [(module_path + ".nif", 0.5)]
    monkeypatch.setattr(mod, "build_sequence_clips", _build)
    ship = _Ship()
    handler = HitReactionHandler(
        _Controller(), get_player=lambda: ship,
        get_characters=lambda: [ch], anim_mgr=None,
        renderer=_Renderer(), rng=_Rng(0.0), big_chance=_ALWAYS)
    handler.on_weapon_hit(_Event(ship, damage, hit))
    return built


def test_handler_submits_directional_reaction(monkeypatch):
    ch = _Char()
    # Hit to starboard (+X): bearing_dot > 0 -> ReactRight, key DBGuestReactRight.
    built = _fire(monkeypatch, ch, 5.0)
    assert ch.cleared == 1                          # ClearExtraAnimations ran first
    assert built == [_CA + "ReactRight"]
    assert len(ch.enqueued) == 1
    play, category = ch.enqueued[0]
    assert category == 2                            # CAT_NON_INTERRUPTABLE
    assert play == [(_CA + "ReactRight.nif", 0.5)]


def test_handler_ignores_non_player_hits():
    ship, other = _Ship(), _Ship()
    ch = _Char()
    handler = HitReactionHandler(_Controller(), get_player=lambda: ship,
                                 get_characters=lambda: [ch], anim_mgr=None)
    handler.on_weapon_hit(_Event(other, 99.0, _Vec(1, 0, 0)))
    assert ch.enqueued == []
    assert ch.cleared == 0


def test_blast_resolves_the_location_fly_key(monkeypatch):
    """A blast plays the officer's "<Location>Fly" registration (EBG2MFly in
    the SDK), whatever its builder function is called."""
    ch = _Char(location="EBG2M",
               animations=[("EBG2MFly", _CA + "Blast")])
    built = _fire(monkeypatch, ch, 150.0, _Vec(5.0, 0.0, 0.0))
    assert ch.cleared == 1
    assert built == [_CA + "Blast"]
    assert ch.enqueued[0][1] == 2


def test_handler_skips_reaction_when_already_going_to_animate(monkeypatch):
    """RE gate: ClearExtraAnimations() runs unconditionally, but the reaction
    is only enqueued if the officer is not already committed to a queued
    animation (a cat2/3/4 record already sitting in the queue)."""
    ch = _Char()
    ch._going_to_animate = 1
    _fire(monkeypatch, ch, 5.0)
    assert ch.cleared == 1          # ClearExtraAnimations still ran
    assert ch.enqueued == []        # but the reaction was not enqueued


# --- Posture: seated stations never take the Standing keys -----------------
#
# The Sovereign registers only *Standing* hit reactions for Brex and Miguel,
# though both SIT there (their breathe idle is SeatedS). The standing clips
# (_lean_*, _hit_hard_*) key the legs, so playing them stood the officer up in
# his chair. A station's posture comes from its "<Location>Breathe" builder:
# Seated* = seated, Standing* = standing.

def _ebridge_brex():
    return _Char(location="EBEngineer", animations=[
        ("SeatedEBEngineer", _CA + "SeatedS"),
        ("EBEngineerBreathe", _CA + "SeatedS"),
        ("EBEngineerHitStanding", _CA + "HitStanding"),
        ("EBEngineerHitHardStanding", _CA + "HitHardStanding"),
        ("EBEngineerReactLeftStanding", _CA + "ReactLeft"),
        ("EBEngineerReactRightStanding", _CA + "ReactRight"),
    ])


_SR = "engine.bridge_seated_reactions."


def test_seated_sovereign_engineer_plays_no_standing_hit(monkeypatch):
    """No seated key is registered, so the seated jolt fallback plays: never
    one of his Standing clips."""
    for damage, hit, want in ((5.0, _STARBOARD, "SeatedReactRight"),
                              (30.0, _PORT, "SeatedReactLeft"),
                              (80.0, _STARBOARD, "SeatedExplodeRight"),
                              (500.0, _PORT, "SeatedExplodeLeft")):
        ch = _ebridge_brex()
        assert _fire(monkeypatch, ch, damage, hit) == [_SR + want], damage
        assert ch.cleared == 1


def test_seated_officer_ignores_the_flag_bcs_walk_on_sets(monkeypatch):
    """BC's own Sovereign walk-on posts CS_STANDING even though it sits the
    officer down; a seated station still never takes a Standing key."""
    ch = _ebridge_brex()
    ch._standing = 1
    assert _fire(monkeypatch, ch, 30.0) == [_SR + "SeatedReactRight"]


def test_standing_galaxy_engineer_keeps_his_standing_hit(monkeypatch):
    ch = _Char(location="DBEngineer", animations=[
        ("DBEngineerBreathe", _CA + "StandingConsole"),
        ("DBEngineerHitStanding", _CA + "HitStanding"),
        ("DBEngineerHitHardStanding", _CA + "HitHardStanding"),
        ("DBEngineerReactLeftStanding", _CA + "ReactLeft"),
    ])
    assert _fire(monkeypatch, ch, 30.0) == [_CA + "HitStanding"]
    ch = _Char(location="DBEngineer", animations=ch._animations)
    assert _fire(monkeypatch, ch, 5.0, _PORT) == [_CA + "ReactLeft"]


def test_seated_galaxy_helm_plays_her_seated_hit(monkeypatch):
    ch = _Char(location="DBHelm", animations=[
        ("DBHelmBreathe", _CA + "SeatedM"),
        ("DBHelmHit", "Bridge.Characters.MediumAnimations.HHit"),
        ("DBHelmHitHard", "Bridge.Characters.MediumAnimations.HHitHard"),
    ])
    assert _fire(monkeypatch, ch, 30.0) == [
        "Bridge.Characters.MediumAnimations.HHit"]


def test_registrations_for_another_station_are_ignored(monkeypatch):
    """After a Galaxy -> Sovereign swap Saffi still carries her DBCommander
    registrations (AddAnimation only appends). On the Sovereign only her
    EBCommander keys count: her own React, and the seated fallback for a Hit
    (hers is commented out in the SDK)."""
    galaxy = [
        ("DBCommanderBreathe", _CA + "SeatedM"),
        ("DBCommanderHit", "Bridge.Characters.MediumAnimations.CHit"),
        ("DBCommanderHitStanding", _CA + "HitStanding"),
        ("DBCommanderHitHardStanding", _CA + "HitHardStanding"),
    ]
    sovereign = [
        ("EBCommanderBreathe", _CA + "SeatedM"),
        ("EBCommanderReactLeft", _CA + "ReactLeft"),
        ("EBCommanderReactRight", _CA + "ReactRight"),
    ]
    ch = _Char(location="EBCommander", animations=galaxy + sovereign)
    assert _fire(monkeypatch, ch, 30.0) == [_SR + "SeatedReactRight"]
    ch = _Char(location="EBCommander", animations=galaxy + sovereign)
    assert _fire(monkeypatch, ch, 5.0, _PORT) == [_CA + "ReactLeft"]


def test_no_breathe_registration_falls_back_to_cs_standing(monkeypatch):
    anims = [("X1HitStanding", _CA + "HitStanding"),
             ("X1Hit", "Bridge.Characters.MediumAnimations.CHit")]
    assert _fire(monkeypatch, _Char("X1", anims, standing=1), 30.0) == [
        _CA + "HitStanding"]
    assert _fire(monkeypatch, _Char("X1", anims, standing=0), 30.0) == [
        "Bridge.Characters.MediumAnimations.CHit"]


def test_seated_galaxy_helm_plays_her_hit_hard_on_a_torpedo(monkeypatch):
    """Nobody main registers a Fly: a hit past the Fly band plays HitHard."""
    ch = _Char(location="DBHelm", animations=[
        ("DBHelmBreathe", _CA + "SeatedM"),
        ("DBHelmHitHard", "Bridge.Characters.MediumAnimations.HHitHard"),
    ])
    assert _fire(monkeypatch, ch, 500.0) == [
        "Bridge.Characters.MediumAnimations.HHitHard"]


def test_standing_officer_plays_his_hit_hard_standing_on_a_torpedo(monkeypatch):
    ch = _Char(location="DBEngineer", animations=[
        ("DBEngineerBreathe", _CA + "StandingConsole"),
        ("DBEngineerHitHardStanding", _CA + "HitHardStanding"),
    ])
    assert _fire(monkeypatch, ch, 500.0) == [_CA + "HitHardStanding"]


def _standing_guest():
    """Picard at a standing guest post: the SDK registers no hit there."""
    return _Char(location="DBGuest1", animations=[
        ("DBGuest1Breathe", _CA + "Standing")])


def test_standing_officer_with_no_hit_plays_the_shared_standing_builders(monkeypatch):
    """The SDK's own shared standing reactions (what it registers for Galaxy
    Brex and Miguel), never a seated clip."""
    for damage, hit, want in ((5.0, _PORT, "ReactLeft"),
                              (5.0, _STARBOARD, "ReactRight"),
                              (30.0, _PORT, "HitStanding"),
                              (80.0, _PORT, "HitHardStanding"),
                              (500.0, _PORT, "HitHardStanding")):
        ch = _standing_guest()
        assert _fire(monkeypatch, ch, damage, hit) == [_CA + want], damage


def test_seated_fallback_needs_a_seated_breathe(monkeypatch):
    """Posture known only from CS_STANDING is not enough for the fallback: the
    seated clips key the legs, so they play only where the station's own idle
    is a seated one."""
    ch = _Char("X1", [], standing=0)
    assert _fire(monkeypatch, ch, 30.0) == []


def test_seated_fallback_builders_load_the_seated_clips():
    """Each fallback builds one TGAnimAction on the officer's anim node, for
    the seated clip of its side, then returns him to his default."""
    import App
    import engine.bridge_seated_reactions as sr
    from engine.appc.actions import TGAnimAction

    class _Node:
        pass

    class _Ch:
        def GetAnimNode(self):
            return _Node()

    want = {"SeatedReactLeft": "seated_react_console_left",
            "SeatedReactRight": "seated_react_console_right",
            "SeatedExplodeLeft": "seated_console_explode_left",
            "SeatedExplodeRight": "seated_console_explode_right"}
    for func, clip in want.items():
        seq = getattr(sr, func)(_Ch())
        anims = [seq.GetAction(i) for i in range(seq.GetNumActions())
                 if isinstance(seq.GetAction(i), TGAnimAction)]
        assert [a._clip for a in anims] == [clip], func
        path = App.g_kAnimationManager.path_for(clip)
        assert path and path.lower().endswith(
            "data/animations/" + clip + ".nif"), (func, path)


# --- Shared lean per hit, big clips on a roll (OUR design) -------------------

import pytest
import engine.bridge_hit_reactions as _mod
from engine import bridge_hit_sway_dials as _dials


@pytest.fixture(autouse=True)
def _reset_sway_dials():
    _dials.reset()
    yield
    _dials.reset()


class _Rot:
    def __init__(self, right, fwd): self._c = (right, fwd)
    def GetCol(self, i): return self._c[i]


class _OriginShip:
    def GetWorldLocation(self): return _Vec(0.0, 0.0, 0.0)
    def GetWorldRotation(self):
        return _Rot(_Vec(1.0, 0.0, 0.0), _Vec(0.0, 1.0, 0.0))


def test_hit_lean_direction_maps_into_the_bridge_frame():
    ship = _OriginShip()
    assert _mod.hit_lean_direction(ship, _Vec(10, 0, 0)) == (-1.0, 0.0)
    assert _mod.hit_lean_direction(ship, _Vec(0, 10, 0)) == (0.0, -1.0)
    assert _mod.hit_lean_direction(ship, _Vec(0, 0, 10)) is None
    assert _mod.hit_lean_direction(ship, None) is None


def test_reaction_band_folds_the_sides():
    assert _mod.reaction_band("ReactLeft") == "React"
    assert _mod.reaction_band("ReactRight") == "React"
    assert _mod.reaction_band("HitHard") == "HitHard"


class _Clock:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t


def _handler(chars, *, rng=None, clock=None, renderer=None, big_chance=None):
    ship = _OriginShip()
    h = HitReactionHandler(
        _Controller(), get_player=lambda: ship, get_characters=lambda: chars,
        anim_mgr=None, renderer=renderer or _Renderer(),
        now=clock or _Clock(), rng=rng or _Rng(0.99), big_chance=big_chance)
    return h, ship


@pytest.fixture
def _built(monkeypatch):
    monkeypatch.setattr(_mod, "build_sequence_clips",
                        lambda mp, c, m: [(mp + ".nif", 0.5)])


def _big(name, iid):
    return _named(_Char(animations=[
        ("DBGuestHit", _CA + "Hit"), ("DBGuestHitHard", _CA + "HitHard")]),
        name, iid)


def _named(ch, name, iid):
    ch.GetName = lambda: name
    ch._render_instance = iid
    return ch


def test_every_officer_gets_one_nudge_in_one_shared_direction(_built):
    chars = [_named(_Char(), "A", 11), _named(_Char(), "B", 12),
             _named(_Char(), "C", 13)]
    hidden = _named(_Char(), "H", 14)
    hidden.IsHidden = lambda: 1
    nori = _named(_Char(), "N", 15)
    nori._render_instance = None
    rend = _Renderer()
    h, ship = _handler(chars + [hidden, nori], renderer=rend)
    h.on_weapon_hit(_Event(ship, 30.0, _Vec(10, 0, 0)))
    assert [c[0] for c in rend.calls] == [11, 12, 13]
    assert {c[1:3] for c in rend.calls} == {(-1.0, 0.0)}


def test_nudge_numbers_follow_band_and_dials(_built):
    ch = _named(_Char(), "A", 11)
    rend = _Renderer()
    h, ship = _handler([ch], renderer=rend, rng=_Rng(0.99, "lo"))
    h.on_weapon_hit(_Event(ship, 30.0, _Vec(10, 0, 0)))     # Hit band: 3.0
    iid, dx, dy, peak, delay, rise, settle = rend.calls[0]
    scale = _dials.DEFAULTS["sway_scale"]
    assert peak == pytest.approx(3.0 * scale * 0.6)
    assert delay == 0.0
    assert rise == 0.15
    assert settle == pytest.approx(0.8)
    rend2 = _Renderer()
    h, ship = _handler([ch], renderer=rend2, rng=_Rng(0.99, "hi"))
    h.on_weapon_hit(_Event(ship, 30.0, _Vec(10, 0, 0)))
    _, _, _, peak, delay, _, settle = rend2.calls[0]
    assert peak == pytest.approx(3.0 * scale * 1.3)
    assert delay == 0.15
    assert settle == pytest.approx(1.2)
    _dials._dials["sway_scale"] = 0.0
    rend3 = _Renderer()
    h, ship = _handler([ch], renderer=rend3)
    h.on_weapon_hit(_Event(ship, 30.0, _Vec(10, 0, 0)))
    assert rend3.calls == []


def test_light_hits_never_play_a_big_clip(_built):
    ch = _named(_Char(), "A", 11)
    _dials._dials["big_chance_scale"] = 10.0
    h, ship = _handler([ch], rng=_Rng(0.0))
    h.on_weapon_hit(_Event(ship, 5.0, _Vec(10, 0, 0)))
    assert ch.enqueued == [] and ch.cleared == 0


def test_big_clip_plays_on_a_winning_roll_only(_built):
    win = _big("A", 11)
    h, ship = _handler([win], rng=_Rng(0.05))
    h.on_weapon_hit(_Event(ship, 30.0, _Vec(10, 0, 0)))
    assert len(win.enqueued) == 1
    lose = _big("B", 12)
    h, ship = _handler([lose], rng=_Rng(0.5))
    h.on_weapon_hit(_Event(ship, 30.0, _Vec(10, 0, 0)))
    assert lose.enqueued == []


def test_big_clip_cooldown_is_per_officer(_built):
    a = _big("A", 11)
    b = _big("B", 12)
    clock = _Clock()
    chars = [a]
    h, ship = _handler(chars, rng=_Rng(0.0), clock=clock)
    hit = _Event(ship, 80.0, _Vec(10, 0, 0))
    h.on_weapon_hit(hit)
    clock.t += 2.0
    chars.append(b)
    h.on_weapon_hit(hit)
    assert len(a.enqueued) == 1
    assert len(b.enqueued) == 1
    clock.t += 6.5
    h.on_weapon_hit(hit)
    assert len(a.enqueued) == 2


def test_no_direction_still_rolls_the_big_clip(_built):
    ch = _big("A", 11)
    rend = _Renderer()
    h, ship = _handler([ch], rng=_Rng(0.0), renderer=rend)
    h.on_weapon_hit(_Event(ship, 80.0, None))
    assert rend.calls == []
    assert len(ch.enqueued) == 1


def _burst(h, ship, clock, hits_per_s, seconds, damage=30.0):
    ev = _Event(ship, damage, _Vec(10, 0, 0))
    for i in range(int(hits_per_s * seconds)):
        clock.t = 100.0 + i / hits_per_s
        h.on_weapon_hit(ev)


def test_burst_nudges_once_per_gap_window_per_officer(_built):
    chars = [_named(_Char(), "A", 11), _named(_Char(), "B", 12)]
    rend = _Renderer()
    clock = _Clock()
    h, ship = _handler(chars, renderer=rend, clock=clock)
    _burst(h, ship, clock, 10, 2)
    for iid in (11, 12):
        assert len([c for c in rend.calls if c[0] == iid]) == 4


def test_zero_gap_nudges_on_every_hit(_built):
    _dials._dials["min_gap_s"] = 0.0
    ch = _named(_Char(), "A", 11)
    rend = _Renderer()
    clock = _Clock()
    h, ship = _handler([ch], renderer=rend, clock=clock)
    _burst(h, ship, clock, 10, 2)
    assert len(rend.calls) == 20


def test_hits_inside_the_gap_never_roll_the_big_clip(_built):
    class _Counting(_Rng):
        rolls = 0

        def random(self):
            self.rolls += 1
            return 0.0

    ch = _big("A", 11)
    clock = _Clock()
    rng = _Counting(0.0)
    h, ship = _handler([ch], rng=rng, clock=clock)
    ev = _Event(ship, 80.0, _Vec(10, 0, 0))
    h.on_weapon_hit(ev)
    assert rng.rolls == 1 and len(ch.enqueued) == 1
    ch.cleared = 0
    for _ in range(2):
        clock.t += 0.2
        h.on_weapon_hit(ev)
    assert rng.rolls == 1 and ch.cleared == 0 and len(ch.enqueued) == 1
    clock.t += 0.2
    h.on_weapon_hit(ev)
    assert rng.rolls == 2


def test_gate_is_independent_per_officer(_built):
    a = _named(_Char(), "A", 11)
    b = _named(_Char(), "B", 12)
    chars = [a]
    rend = _Renderer()
    clock = _Clock()
    h, ship = _handler(chars, renderer=rend, clock=clock)
    ev = _Event(ship, 30.0, _Vec(10, 0, 0))
    h.on_weapon_hit(ev)
    clock.t += 0.2
    chars.append(b)
    h.on_weapon_hit(ev)
    assert [c[0] for c in rend.calls] == [11, 12]


def test_winning_roll_on_a_busy_officer_leaves_no_cooldown(_built):
    ch = _big("A", 11)
    ch._going_to_animate = 1
    clock = _Clock()
    h, ship = _handler([ch], rng=_Rng(0.0), clock=clock)
    ev = _Event(ship, 80.0, _Vec(10, 0, 0))
    h.on_weapon_hit(ev)
    assert ch.enqueued == []
    ch._going_to_animate = 0
    clock.t += 1.0
    h.on_weapon_hit(ev)
    assert len(ch.enqueued) == 1
