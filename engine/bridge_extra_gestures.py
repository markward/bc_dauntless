# engine/bridge_extra_gestures.py
"""Idle fidgets BC ships but never plays, added to the idle rotation.

OUR design, not BC's: no SDK script names these clips
(docs/reference/engine/unused-bridge-animations.md). They were picked because:
- they key only the head, arms and spine, so the legs keep the officer's own
  seated or standing idle and they play in either posture;
- they carry no root track, so they hold no baked bridge position;
- they end back at their start pose.

Written like the SDK's own gesture builders (CommonAnimations.Yawn), so
engine/bridge_idle_gestures.py flattens them the same way. Officers are
matched by GetCharacterName(), which the SDK sets in each character script.
"""
import App

_HERE = "engine.bridge_extra_gestures."

# Every bridge officer, extras included.
_EVERYONE = ("ShrugLeft", "ShakeHead")

# Clips authored for one officer or body size.
_BY_NAME = {
    "Felix": ("HeadScratchFelix",),     # BodyMaleL
    "Brex": ("StretchSmall",),          # BodyMaleS
    "Miguel": ("StretchSmall",),        # BodyMaleS
}


def extra_entries(character):
    """AddRandomAnimation-shaped entries, (module_path,), for this officer.
    No posture mode: see the module docstring."""
    try:
        name = character.GetCharacterName()
    except Exception:
        name = None
    funcs = _EVERYONE + _BY_NAME.get(name, ())
    return [(_HERE + f,) for f in funcs]


def _gesture(pCharacter, clip):
    App.g_kAnimationManager.LoadAnimation("data/animations/" + clip + ".NIF", clip)
    pSequence = App.TGSequence_Create()
    pSequence.AddAction(App.TGAnimAction_Create(pCharacter.GetAnimNode(), clip, 0, 0))
    return pSequence


def HeadScratchFelix(pCharacter):
    return _gesture(pCharacter, "Head_Scratch_Felix_L")


def StretchSmall(pCharacter):
    return _gesture(pCharacter, "Stretch_S")


def ShrugLeft(pCharacter):
    return _gesture(pCharacter, "shrug_left")


def ShakeHead(pCharacter):
    return _gesture(pCharacter, "shake_head")
