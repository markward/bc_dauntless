# engine/bridge_hit_reactions.py
"""Direction + severity aware bridge-crew hit reactions.

On a player-ship WeaponHitEvent we compute the impact bearing relative to the
ship's starboard axis (GetCol(0)) and the damage severity, pick a reaction verb
(Hit/HitHard/ReactLeft/ReactRight/Fly), compose each visible officer's key with
BC's grammar and enqueue the SDK-built clip sequence it is registered to.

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
from engine.bridge_idle_gestures import build_sequence_clips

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


class HitReactionHandler:
    def __init__(self, controller, *, get_player, get_characters, anim_mgr):
        # `controller` is retained only to keep the host loop's constructor
        # call unchanged; the handler now enqueues through the CharacterClass
        # queue door directly (SetCurrentAnimation) rather than submitting to
        # the controller.
        self._controller = controller
        self._get_player = get_player
        self._get_characters = get_characters
        self._anim_mgr = anim_mgr

    def on_weapon_hit(self, event) -> None:
        player = self._get_player()
        if player is None or event.GetTarget() is not player:
            return
        hit_point = event.GetHitPoint()
        bearing = _bearing_dot(player, hit_point) if hit_point is not None else 0.0
        verb = select_reaction(bearing, float(event.GetDamage()))
        side = "Right" if bearing >= 0.0 else "Left"
        for ch in self._get_characters():
            if getattr(ch, "_render_instance", None) is None or ch.IsHidden():
                continue
            try:
                location = ch.GetLocation()
            except Exception:
                continue
            if not location:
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
