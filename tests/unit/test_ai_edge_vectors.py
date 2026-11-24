"""The AI edge and builder vectors (native App layer Stage 9+10, Task 0,
R1 and R2; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§9).

R1: the 7c AI walk vectors' ``cond.SetActive`` / ``cond.SetInactive``
call lines are dropped by a FIXED filter (ruling 5,
``ai_walk_vectors.FILTERED_NAMES``) from both the stored vector and the live
log before they are compared: track B makes the activation edge native and
calls a condition's own hook only, never its ``SetActive`` method.

R2: directed scenes over the edges track B moves to C
(``tests/helpers/ai_edge_scenes.py``), recorded from the Python edges with
the ``ai_walk_vectors`` recorder into
``tests/fixtures/ai_edge_vectors.json.gz`` at Task 0, and replayed here
with the same filter. The edges are C since Track B, so a recording now
would record the native walk: the recorder (``tools/record_ai_edge_vectors.py``)
and its recording-run test were removed at CLEANUP-C, as Task D6 did for
R8-R11. A moved vector is BLOCKED (diagnose, then Mark rules); never
re-record without Mark's ruling, never hand-edit. Ruling OVR-1 slice 4g
(Mark's consent #8) re-recorded the ``root_done`` scene alone: the
roster's root end calls ShipClass's C ClearAI, so ``NoClear``'s instance
``ClearAI = None`` is no longer consulted (its fire_ai_done-direct path
became the C ClearAI's). The replay test records a scene under
``DAUNTLESS_CONTRACT_RECORD=ai_edge_vectors.json.gz`` (run it with -k
naming the consented scene only).
"""
import pytest

from tests.helpers import ai_walk_vectors as awv
from tests.helpers import ai_edge_scenes as scenes
from tests.helpers import contract_vectors as cv
from tests.helpers import ai_fields

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

assert _h is not None and hasattr(_h, "aitree_roster_count"), (
    "stale build: rebuild build/ (cmake --build build -j 6)")


# ── R1: the fixed filter ─────────────────────────────────────────────────────

def _small(mp):
    from engine.appc import ai
    from engine.appc.ships import ShipClass

    class Leaf:
        def __init__(self, node):
            self.pCodeAI = node

        def Update(self):
            return 0

        def GetNextUpdateTime(self):
            return 0.02

    class Hook:
        def Activate(self):
            pass

        def Deactivate(self):
            pass

    ship = ShipClass()
    ship.SetName("F")
    cond = ai.ConditionScript()
    ai_fields.set(cond, "_instance", Hook())
    cond.SetStatus(1)
    gate = ai.ConditionalAI_Create(ship, "Gate")
    gate.AddCondition(cond)
    gate.SetEvaluationFunction(lambda b: 0 if b else 2)
    leaf = ai.PlainAI_Create(ship, "Leaf")
    ai_fields.set(leaf, "_script_instance", Leaf(leaf))
    gate.SetContainedAI(leaf)
    other = ai.PlainAI_Create(ship, "Other")
    ai_fields.set(other, "_script_instance", Leaf(other))
    root = ai.PriorityListAI_Create(ship, "Root")
    root.AddAI(gate, 1)
    root.AddAI(other, 2)
    ship.SetAI(root)

    def step(i):
        if i == 3:
            cond.SetStatus(0)
        if i == 6:
            cond.SetStatus(1)
        from engine.appc import ai_driver
        ai_driver.tick_all_ai((i + 1) / 60.0)
    return awv.synthetic_scene(mp, [ship], step)


def test_the_filter_names_are_the_ruled_two():
    assert awv.FILTERED_NAMES == frozenset(("cond.SetActive",
                                            "cond.SetInactive"))


def test_the_filter_drops_only_call_ret_raise_of_the_two_names():
    log = [["call", "cond.SetActive", ["cond", 0], [], []],
           ["ret", "cond.SetActive", ["cond", 0], None],
           ["call", "cond.Activate", ["cond", 0], [], []],
           ["raise", "cond.SetInactive", ["cond", 0], "X"],
           ["mark", "cond.SetActive", 1]]
    assert awv.filter_log(log) == [log[2], log[4]]


def test_check_ignores_the_set_active_lines_on_both_sides(tmp_path):
    """Since Stage 9+10 Task B1 the live log has no condition SetActive /
    SetInactive lines (the edge is native, the recorder wraps neither) while
    the stored vectors, recorded before it, do: a stored vector WITH them
    checks clean against the live run, and the instance's ``cond.Activate``
    lines are still logged."""
    vector = awv.record("g/f", _small, 10, root=tmp_path)
    names = [e[1] for log, _s in vector["ticks"] for e in log]
    assert "cond.SetActive" not in names and "cond.SetInactive" not in names
    assert "cond.Activate" in names
    # The stored vector WITH the lines (as recorded before B1): one call /
    # ret pair before each instance hook line.
    ticks = []
    for log, snap in vector["ticks"]:
        out = []
        for e in log:
            if e[:2] in (["call", "cond.Activate"], ["call", "cond.Deactivate"]):
                m = "cond.SetActive" if e[1] == "cond.Activate" \
                    else "cond.SetInactive"
                out.append(["call", m, e[2], [], []])
                out.append(e)
                continue
            out.append(e)
        ticks.append([out, snap])
    with_lines = dict(vector, ticks=ticks)
    awv.write("g/f", with_lines, root=tmp_path)
    awv.check("g/f", _small, 10, root=tmp_path)


def test_check_still_catches_a_dropped_activate_line(tmp_path):
    """The R1 mutation: one ``cond.Activate`` line dropped from a log is
    caught (the filter drops only the two ruled names)."""
    vector = awv.record("g/f", _small, 10, root=tmp_path)
    for log, _snap in vector["ticks"]:
        k = next((k for k, e in enumerate(log)
                  if e[:2] == ["call", "cond.Activate"]), None)
        if k is not None:
            del log[k]
            break
    else:
        raise AssertionError("no cond.Activate line")
    awv.write("g/f", vector, root=tmp_path)
    with pytest.raises(AssertionError, match="call log"):
        awv.check("g/f", _small, 10, root=tmp_path)


# ── R2: the directed edge scenes ─────────────────────────────────────────────

FILE = cv.path("ai_edge_vectors.json.gz")
FORMAT = 1


@pytest.fixture(autouse=True)
def _game_and_sets():
    """A current game (the SDK Warp script reads it) and no set left
    behind by a scene that built its own world."""
    import App
    from engine.core.game import Game, Episode, Mission, _set_current_game
    from tests.helpers import sdk_ai_world
    mission = Mission()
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


def _run(name):
    factory, ticks = scenes.SCENES[name]
    return awv.run_scene(factory, ticks)


def _doc():
    return cv.load(FILE)


def test_the_file_covers_every_scene():
    doc = _doc()
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == FORMAT
    assert sorted(doc["cases"]) == sorted(scenes.SCENES)


def _recorded_case(items):
    """The ONE scene a recording run may replace: the scene of the single
    ``test_scene_replays`` case the session selected. A recording run that
    selected none or several (the record env set without ``-k`` naming one
    scene) would rewrite every case of the file, so it is refused."""
    selected = [item.callspec.params["name"] for item in items
                if getattr(item, "originalname", None) == "test_scene_replays"]
    if len(selected) != 1:
        raise pytest.UsageError(
            "%s=%s records ONE consented scene: select exactly one "
            "test_scene_replays case with -k (this run selected %d)"
            % (cv.RECORD_ENV, FILE.name, len(selected)))
    return selected[0]


@pytest.mark.parametrize("name", sorted(scenes.SCENES))
def test_scene_replays(name, request):
    if cv.recording(FILE):
        # A consented re-record only (Ruling OVR-1 slice 4g, Mark's consent
        # #8: root_done, recorded once with
        # DAUNTLESS_CONTRACT_RECORD=ai_edge_vectors.json.gz and -k naming
        # that scene): the scene's native run replaces its case, every
        # other case kept as stored. Refused unless that one scene is the
        # only one selected (_recorded_case).
        assert _recorded_case(request.session.items) == name
        cv.record_case(FILE, name, awv.vector_of(_run(name)), FORMAT)
        return
    vector = _doc()["cases"][name]
    rec = _run(name)
    msg = awv.verify(dict(vector, ticks=awv.filter_ticks(vector["ticks"])),
                     awv.filter_ticks(awv.canon(
                         [[log, snap] for log, snap in rec.ticks])),
                     rec.entries)
    assert msg is None, "%s: %s" % (name, msg)


class _Selected:
    """A selected ``test_scene_replays`` case, as the session lists it."""
    originalname = "test_scene_replays"

    def __init__(self, name):
        import types
        self.callspec = types.SimpleNamespace(params={"name": name})


def test_a_recording_run_without_one_selected_scene_is_refused(monkeypatch):
    """The record env set and every scene selected (no ``-k``): a case
    refuses before anything is run or written. Nothing can be written from
    here whatever happens: the writers are made to raise."""
    def no_write(*args, **kwargs):
        raise AssertionError("a recording run reached the writer")
    monkeypatch.setattr(cv, "record_case", no_write)
    monkeypatch.setattr(cv, "write", no_write)
    monkeypatch.setenv(cv.RECORD_ENV, FILE.name)
    assert cv.recording(FILE)
    before = FILE.read_bytes()
    names = sorted(scenes.SCENES)
    assert len(names) > 1

    class _Request:
        class session:
            items = [_Selected(n) for n in names]

    with pytest.raises(pytest.UsageError):
        test_scene_replays(names[0], _Request)
    with pytest.raises(pytest.UsageError):
        _recorded_case([])
    # Exactly one selected scene is the one a run may record.
    assert _recorded_case([_Selected(names[1])]) == names[1]
    assert FILE.read_bytes() == before


# ── R1 on the digest vectors (controller ruling, 2026-11-19) ────────────────

def _tick(*extra):
    log = [["call", "script.Update", ["int", 0], ["tuple"], ["dict"]],
           ["ret", "script.Update", ["int", 0], ["int", 0]]]
    return [log + [list(e) for e in extra], {"ships": {}}]


def test_a_tick_digest_drops_exactly_the_filtered_entries():
    """The launch cases are stored as per-tick digests: the fixed filter is
    applied to each tick's log BEFORE hashing (tick_digest), in the recorder
    and the checker alike (both hash through it). A tick differing only by
    a cond.SetActive / SetInactive call, ret or raise hashes equal; one
    differing by a cond.Activate line does not."""
    base = awv.tick_digest(_tick())
    for name in sorted(awv.FILTERED_NAMES):
        for entry in (["call", name, ["cond", 1], ["tuple"], ["dict"]],
                      ["ret", name, ["cond", 1], None],
                      ["raise", name, ["cond", 1], "X"]):
            assert awv.tick_digest(_tick(entry)) == base, entry
    for entry in (["call", "cond.Activate", ["cond", 1], ["tuple"],
                   ["dict"]],
                  ["mark", "cond.SetActive", 1]):
        assert awv.tick_digest(_tick(entry)) != base, entry


def test_a_digest_vector_filters_like_the_full_check():
    """digest_vector (the full vector's digest form) and a digest checked
    against the same ticks agree whether or not the filtered lines are
    there."""
    with_lines = {"entries": {"native": 1, "walked": True,
                              "conditional": False},
                  "ticks": [_tick(["call", "cond.SetActive", ["cond", 1],
                                   ["tuple"], ["dict"]])]}
    without = dict(with_lines, ticks=[_tick()])
    assert awv.digest_vector(with_lines) == awv.digest_vector(without)
