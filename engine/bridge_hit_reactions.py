# engine/bridge_hit_reactions.py
"""Direction + severity aware bridge-crew hit reactions.

On a player-ship WeaponHitEvent we compute the impact bearing relative to the
ship's starboard axis (GetCol(0)) and the damage severity, pick a reaction verb
(Hit/HitHard/ReactLeft/ReactRight/Fly), compose each visible officer's key with
BC's grammar and enqueue the SDK-built clip sequence it is registered to.

Every hit also leans each visible officer (a small shared sway, engine/
bridge_hit_sway_dials.py); the big clip plays only on a per-band roll with a
per-officer cooldown. That gating is OUR design, not BC's.

The KEY is BC's (BridgeObjectClass::DoCrewReactions 0x006642B0; RE repo
docs/gameplay/bridge-character-system.md §6.4): ``<Location>`` + verb +
``"Standing"`` when the officer stands, or ``<Location>Fly``. An unregistered
key plays nothing — BC's PlayAnimation of an unknown key is a no-op. The SDK
relies on that: the Sovereign registers only *Standing* hits for Brex and
Miguel, who sit there, so a seated officer there has no hit reaction.

Posture is OUR rule, not BC's. BC appends "Standing" when CS_STANDING is set,
but its own Sovereign walk-ons post CS_STANDING while sitting the officer down
(SmallAnimations.EBMoveFromL1ToE), so BC plays the standing lean clips
(_lean_*, _hit_hard_*, which key the legs) on a seated officer and stands him
up in his chair. We take posture from the station's own "<Location>Breathe"
builder (CommonAnimations.Seated* vs Standing*), and fall back to CS_STANDING
only for an officer who registers no breathe idle.

Two more of OUR rules, so a hit is never silently ignored:
- Past the Fly band an officer with no "<Location>Fly" plays his HitHard. BC
  reaches Fly only from a console explosion (DoCrewReactions), which we do not
  drive; our only path to it is this damage band, where torpedoes (400-900)
  land, and only background crew register a Fly.
- An officer with no key for the reaction falls back by the posture of his
  breathe idle, so every officer reacts to every hit. Seated: a seated jolt
  from engine/bridge_seated_reactions.py, sided by the bearing. Standing: the
  SDK's own shared standing builders (CommonAnimations.ReactLeft/Right,
  HitStanding, HitHardStanding), as it registers them for Galaxy Brex and
  Miguel; this covers the guest and second-commander posts, which register
  no hit at all. No breathe idle, no fallback. Any key the SDK or a mod
  registers wins over it.
"""
import math
import time

from engine import bridge_hit_sway_dials
from engine.bridge_idle_gestures import build_sequence_clips

# OUR design (BC has no hit sway): every hit leans every visible officer a
# little, one shared direction; the big clip plays only on a roll.
_SWAY_PEAK_DEG = {"React": 1.5, "Hit": 3.0, "HitHard": 5.0, "Fly": 6.0}
_BIG_CHANCE = {"React": 0.0, "Hit": 0.10, "HitHard": 0.25, "Fly": 0.40}
_BIG_COOLDOWN_S = 8.0

# Damage severity bands (tune against engine/appc/combat.py magnitudes).
_LIGHT_MAX = 15.0
_HARD_MIN = 50.0
_BLAST_MIN = 120.0


def select_reaction(bearing_dot, damage) -> str:
    """The reaction VERB of BC's key grammar (Fly / HitHard / Hit / React+side)."""
    if damage >= _BLAST_MIN:
        return "Fly"
    if damage >= _HARD_MIN:
        return "HitHard"
    if damage >= _LIGHT_MAX:
        return "Hit"
    return "ReactRight" if bearing_dot >= 0.0 else "ReactLeft"


def reaction_key(location, verb, standing) -> str:
    """BC's reaction key: <Location> + verb [+ "Standing"]; Fly takes no suffix."""
    if verb == "Fly":
        return str(location) + "Fly"
    return str(location) + verb + ("Standing" if standing else "")


def _registered(character, key):
    """The builder module path registered under exactly `key`, or "" (the last
    registration wins, as a later AddAnimation of the same key would)."""
    found = ""
    for entry in getattr(character, "_animations", []):
        if entry and len(entry) >= 2 and entry[0] == key:
            found = str(entry[1])
    return found


def _breathe_posture(character, location):
    """"seated" / "standing" from the station's "<Location>Breathe" builder
    (CommonAnimations.Seated* / Standing*), or None when it says neither."""
    breathe = _registered(character, str(location) + "Breathe")
    func = breathe.rsplit(".", 1)[-1]
    if func.startswith("Seated"):
        return "seated"
    if func.startswith("Standing"):
        return "standing"
    return None


def _is_standing(character, location) -> bool:
    """Posture from the breathe idle; none registered: BC's CS_STANDING flag."""
    posture = _breathe_posture(character, location)
    if posture is not None:
        return posture == "standing"
    try:
        return bool(character.IsStanding())
    except Exception:
        return False


_SEATED_MODULE = "engine.bridge_seated_reactions."
_STANDING_MODULE = "Bridge.Characters.CommonAnimations."
_STANDING_FALLBACK = {"Hit": "HitStanding", "HitHard": "HitHardStanding"}


def resolve_reaction(character, location, verb, side) -> str:
    """The builder module path `character` plays for `verb`, or "" for none.
    `side` ("Left"/"Right") sides the seated fallback."""
    standing = _is_standing(character, location)
    verbs = (verb, "HitHard") if verb == "Fly" else (verb,)
    for v in verbs:
        path = _registered(character, reaction_key(location, v, standing))
        if path:
            return path
    final = verbs[-1]
    posture = _breathe_posture(character, location)
    if posture == "seated":
        kind = "Explode" if final == "HitHard" else "React"
        return _SEATED_MODULE + "Seated" + kind + side
    if posture == "standing":
        return _STANDING_MODULE + _STANDING_FALLBACK.get(final, final)
    return ""


def _bearing_dot(ship, hit_point) -> float:
    """Sign>0 = starboard (right), <0 = port (left), via the ship's right axis."""
    try:
        loc = ship.GetWorldLocation()
        right = ship.GetWorldRotation().GetCol(0)
        dx = hit_point.GetX() - loc.GetX()
        dy = hit_point.GetY() - loc.GetY()
        dz = hit_point.GetZ() - loc.GetZ()
        return dx * right.GetX() + dy * right.GetY() + dz * right.GetZ()
    except Exception:
        return 0.0


def reaction_band(verb) -> str:
    return "React" if verb in ("ReactLeft", "ReactRight") else verb


def hit_lean_direction(ship, hit_point):
    """The hit's horizontal direction from the ship centre, in the bridge set
    frame: ship body (bx, by) (right, forward) becomes (-bx, -by); None with
    no hit point or no horizontal component."""
    if hit_point is None:
        return None
    try:
        loc = ship.GetWorldLocation()
        rot = ship.GetWorldRotation()
        right, fwd = rot.GetCol(0), rot.GetCol(1)
        d = (hit_point.GetX() - loc.GetX(), hit_point.GetY() - loc.GetY(),
             hit_point.GetZ() - loc.GetZ())
        bx = d[0] * right.GetX() + d[1] * right.GetY() + d[2] * right.GetZ()
        by = d[0] * fwd.GetX() + d[1] * fwd.GetY() + d[2] * fwd.GetZ()
    except Exception:
        return None
    n = math.hypot(bx, by)
    if n < 1e-6:
        return None
    return (-bx / n, -by / n)


class HitReactionHandler:
    def __init__(self, controller, *, get_player, get_characters, anim_mgr,
                 renderer=None, now=time.monotonic, rng=None,
                 big_chance=None):
        # `controller` is retained only to keep the host loop's constructor
        # call unchanged; the handler now enqueues through the CharacterClass
        # queue door directly (SetCurrentAnimation) rather than submitting to
        # the controller.
        self._controller = controller
        self._get_player = get_player
        self._get_characters = get_characters
        self._anim_mgr = anim_mgr
        self._renderer = renderer
        self._now = now
        if rng is None:
            from engine.appc import presentation_rng as rng
        self._rng = rng
        self._big_chance = dict(_BIG_CHANCE if big_chance is None
                                else big_chance)
        self._last_big = {}
        self._last_gate = {}

    def _sway_renderer(self):
        if self._renderer is None:
            from engine import renderer
            self._renderer = renderer
        return self._renderer

    def on_weapon_hit(self, event) -> None:
        player = self._get_player()
        if player is None or event.GetTarget() is not player:
            return
        hit_point = event.GetHitPoint()
        bearing = _bearing_dot(player, hit_point) if hit_point is not None else 0.0
        verb = select_reaction(bearing, float(event.GetDamage()))
        side = "Right" if bearing >= 0.0 else "Left"
        band = reaction_band(verb)
        lean = hit_lean_direction(player, hit_point)
        dials = bridge_hit_sway_dials.current()
        chance = self._big_chance[band] * dials["big_chance_scale"]
        rng = self._rng
        for ch in self._get_characters():
            if getattr(ch, "_render_instance", None) is None or ch.IsHidden():
                continue
            try:
                location = ch.GetLocation()
            except Exception:
                continue
            if not location:
                continue
            # Burst guard: the native layer holds 2 nudges and drops the
            # oldest on a third, a one-frame snap. So one officer gets at
            # most one hit per min_gap_s, for the nudge AND the big-clip
            # roll. Stamped whenever the gate is passed (not only when a
            # nudge went out), so a sway-off or no-direction hit still
            # spaces the big-clip rolls the same way.
            gate_name = ch.GetName()
            gate_now = self._now()
            if gate_now - self._last_gate.get(gate_name, -1e18) \
                    < dials["min_gap_s"]:
                continue
            self._last_gate[gate_name] = gate_now
            if lean is not None and dials["sway_scale"] > 0.0:
                peak = (_SWAY_PEAK_DEG[band] * dials["sway_scale"]
                        * rng.uniform(0.6, 1.3))
                delay = rng.uniform(0.0, 0.15)
                settle = dials["settle_s"] + rng.uniform(-0.2, 0.2)
                add = getattr(self._sway_renderer(),
                              "add_officer_hit_sway", None)
                if add is not None:
                    add(ch._render_instance, lean[0], lean[1], peak, delay,
                        dials["rise_s"], settle)
            if not rng.random() < chance:
                continue
            name = ch.GetName()
            now = self._now()
            if now - self._last_big.get(name, -1e18) < _BIG_COOLDOWN_S:
                continue
            module_path = resolve_reaction(ch, location, verb, side)
            if not module_path:
                continue             # unregistered key: PlayAnimation no-op
            clips = build_sequence_clips(module_path, ch, self._anim_mgr)
            if not clips:
                continue
            # RE order (DoCrewReactions): ClearExtraAnimations() runs BEFORE
            # the IsGoingToAnimate() gate -- clear the interruptable set
            # first, then enqueue the reaction only if no committed
            # (cat2/3/4) animation is already queued. Replicates what
            # PlayAnimation(key, -1, 0) does observably (mode -1 ->
            # CAT_NON_INTERRUPTABLE). No on_complete. Only an officer with a
            # reaction to play is cleared: a cleared idle gesture is stopped
            # without returning to the breathe idle, so clearing one with
            # nothing to follow would freeze it.
            ch.ClearExtraAnimations()
            if not ch.IsGoingToAnimate():
                ch.SetCurrentAnimation(clips, ch.CAT_NON_INTERRUPTABLE, 0, None)
                self._last_big[name] = now
