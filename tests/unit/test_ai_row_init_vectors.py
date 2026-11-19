"""The AI row-init vectors (native App layer Stage 9+10, Task 0, R3; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2 A3,
§4.3 and §9 R3).

``tests/fixtures/ai_row_init_vectors.json.gz`` holds, from today's Python
(``tests/helpers/ai_row_dump.py``): a fresh row and object of every stock
AI / condition class, and every row a stock FedAttack / NonFedAttack build
makes with its id sequences. Track A's one-call row init must leave the same
rows, the same set / unset attributes and the same ``__dict__`` keys.
Recorded by ``tools/record_ai_row_init_vectors.py``; a moved vector is
BLOCKED (diagnose, then Mark rules), never re-recorded.
"""
import pytest

import App

from tests.helpers import ai_row_dump
from tests.helpers import contract_vectors as cv

FILE = cv.path("ai_row_init_vectors.json.gz")
FORMAT = 1

#: The builds recorded: name -> (module, CreateAI args).
BUILDS = {
    "FedAttack": ("AI.Compound.FedAttack", ("Target",)),
    "NonFedAttack": ("AI.Compound.NonFedAttack", ("Target",)),
}
#: The fresh objects recorded (ai_row_dump.fresh_rows).
FRESH = ("ArtificialIntelligence", "ArtificialIntelligence(no ship)",
         "PlainAI", "PriorityListAI", "SequenceAI", "RandomAI",
         "PreprocessingAI", "ConditionalAI", "BuilderAI", "TGCondition",
         "ConditionScript", "ConditionScript(unimportable)")


@pytest.fixture(autouse=True)
def _game_and_sets():
    from engine.core.game import Game, Episode, Mission, _set_current_game
    from tests.helpers import sdk_ai_world
    mission = Mission()
    mission.SetScript("tests.unit.test_ai_row_init_vectors")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    App.g_kSetManager._sets.clear()
    yield
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


def _live_build(name):
    module, args = BUILDS[name]
    return cv.canon(ai_row_dump.build_rows(module, args))


def _held(section, live):
    stored = cv.load(FILE)[section]
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        section, where[0], where[1], where[2])


@pytest.mark.skipif(not cv.recording(FILE), reason="recording run only")
def test_record():
    doc = {"format": FORMAT,
           "fresh": cv.canon(ai_row_dump.fresh_rows()),
           "builds": {name: _live_build(name) for name in sorted(BUILDS)}}
    cv.write(FILE, doc)


def test_the_file_covers_every_class_and_build():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == FORMAT
    assert sorted(doc["fresh"]) == sorted(FRESH)
    assert sorted(doc["builds"]) == sorted(BUILDS)
    for name, build in doc["builds"].items():
        kinds = {r["type"] for r in build["rows"]}
        assert "ConditionScript" in kinds and "PriorityListAI" in kinds, (
            name, kinds)
        assert build["ai_ids"] and build["obj_ids"], name
        # Every row carries the absent / set distinction (spec §4.3).
        assert any(v == ai_row_dump.ABSENT for r in build["rows"]
                   for v in r["attrs"].values()), name


def test_fresh_rows_replay():
    if cv.recording(FILE):
        pytest.skip("recording run")
    _held("fresh", cv.canon(ai_row_dump.fresh_rows()))


@pytest.mark.parametrize("name", sorted(BUILDS))
def test_build_rows_replay(name):
    if cv.recording(FILE):
        pytest.skip("recording run")
    stored = cv.load(FILE)["builds"][name]
    live = _live_build(name)
    where = cv.first_difference(stored, live)
    assert where is None, "%s moved at %s:\n  vector: %r\n  run:    %r" % (
        name, where[0], where[1], where[2])
