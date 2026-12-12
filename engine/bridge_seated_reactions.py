# engine/bridge_seated_reactions.py
"""Seated hit reactions for officers whose station registers none.

OUR design, not BC's. BC plays nothing when an officer's reaction key is
unregistered, and the SDK leaves most seated Sovereign stations without one:
Brex and Miguel register only *Standing* hits (whose clips stand them up),
Felix, Kiska and Saffi only React. These builders play BC's own seated jolt
clips, which ship in data/animations but no SDK script ever loads:
seated_react_console_* (0.67 s) and seated_console_explode_* (1.2 s). Measured
on a small-body officer over the seated idle: the feet move under 2 units and
the root not at all, so the officer stays in his chair
(engine/bridge_hit_reactions.py picks them, only for a seated breathe idle).

Written like the SDK's CommonAnimations.ReactLeft, so build_sequence_clips
flattens them the same way: one TGAnimAction on the officer's anim node, then
CharacterAction AT_DEFAULT (back to the breathe idle).
"""
import App


def _seated_jolt(pCharacter, clip):
    App.g_kAnimationManager.LoadAnimation("data/animations/" + clip + ".NIF", clip)
    pSequence = App.TGSequence_Create()
    pAction = App.TGAnimAction_Create(pCharacter.GetAnimNode(), clip, 0, 0)
    pSequence.AddAction(pAction)
    pSequence.AddAction(App.CharacterAction_Create(
        pCharacter, App.CharacterAction.AT_DEFAULT), pAction)
    return pSequence


def SeatedReactLeft(pCharacter):
    return _seated_jolt(pCharacter, "seated_react_console_left")


def SeatedReactRight(pCharacter):
    return _seated_jolt(pCharacter, "seated_react_console_right")


def SeatedExplodeLeft(pCharacter):
    return _seated_jolt(pCharacter, "seated_console_explode_left")


def SeatedExplodeRight(pCharacter):
    return _seated_jolt(pCharacter, "seated_console_explode_right")
