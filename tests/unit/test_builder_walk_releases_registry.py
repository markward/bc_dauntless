"""Our throwaway walks of an SDK animation builder leave nothing in the id
registry.

Crew hit reactions, idle gestures, PlayAnimation and the captured
breathe/turn clips call an SDK builder (CommonAnimations.HitStanding, ...),
read its clip names and drop the TGSequence without playing it. A sequence
leaves the registry only when it completes, aborts or stops, so each walk
used to leave the sequence and every action in it registered for the
session: ~1,000 objects per Quick Battle, one per officer per hit.
"""
from tests.helpers import obj_ids  # noqa: E402
import App
from engine.core import ids


def _char(location, *anim_entries):
    c = App.CharacterClass_Create(
        "data/Models/Characters/Bodies/BodyMaleL/BodyMaleL.nif",
        "data/Models/Characters/Heads/HeadFelix/felix_head.nif",
    )
    c.SetCharacterName("Test")
    c.SetLocation(location)
    for e in anim_entries:
        c.AddAnimation(*e)
    return c


class _AnimMgr:
    def path_for(self, name):
        return "data/animations/%s.nif" % name


def _new_entries(before):
    return {k: type(v).__name__ for k, v in obj_ids.strong_items() if k not in before}


def test_build_sequence_clips_releases_the_built_tree():
    from engine.bridge_idle_gestures import build_sequence_clips
    ch = _char("DBTactical")
    for builder in ("HitStanding", "HitHardStanding", "ReactLeft", "ReactRight"):
        before = set(obj_ids.strong_ids())
        clips = build_sequence_clips(
            "Bridge.Characters.CommonAnimations." + builder, ch, _AnimMgr())
        assert clips, builder                     # the walk still reads its clips
        assert _new_entries(before) == {}, builder


def test_build_sequence_clips_releases_on_a_failed_walk(monkeypatch):
    from engine.bridge_idle_gestures import build_sequence_clips

    class _Boom:
        def path_for(self, name):
            raise RuntimeError("walk failed")

    ch = _char("DBTactical")
    before = set(obj_ids.strong_ids())
    try:
        build_sequence_clips("Bridge.Characters.CommonAnimations.HitStanding",
                             ch, _Boom())
    except RuntimeError:
        pass
    assert _new_entries(before) == {}


def test_capture_registered_and_chair_clips_release_the_built_tree():
    from engine.appc.bridge_placement import (
        capture_chair_clip, capture_registered_clip)
    ch = _char("DBEngineer",
               ("DBEngineerTurnCaptain",
                "Bridge.Characters.SmallAnimations.TurnAtETowardsCaptain"),
               ("DBEngineerBreathe",
                "Bridge.Characters.CommonAnimations.StandingConsole"))
    before = set(obj_ids.strong_ids())
    assert capture_registered_clip(ch, "TurnCaptain") is not None
    assert capture_registered_clip(ch, "Breathe") is not None
    capture_chair_clip(ch, "TurnCaptain")
    assert _new_entries(before) == {}


def test_a_turn_back_record_releases_its_unplayed_builder():
    """Special4 resolves "<loc>Back<target>" and hands the sequence over as
    the record's play; the controller re-resolves turns from character +
    name, so that sequence is never played and must be released."""
    from engine.appc import bridge_placement
    from engine.appc.character_anim_queue import AnimRec
    from engine.bridge_character_anim import BridgeCharacterAnimController
    ch = _char("DBEngineer",            # Brex.py's registration
               ("DBEngineerBackCaptain",
                "Bridge.Characters.CommonAnimations.StandingConsole"))
    before = set(obj_ids.strong_ids())
    seq = bridge_placement._resolve_builder_sequence(ch, "BackCaptain")
    assert seq is not None
    ctrl = BridgeCharacterAnimController()
    ctrl.play_record(ch, AnimRec(category=ch.CAT_TURN_BACK, name="Captain",
                                 flags=0, play=seq))
    assert _new_entries(before) == {}
