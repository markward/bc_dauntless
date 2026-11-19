"""The EvalFunc memo verdict vectors (native App layer Stage 9+10, Task 0,
R4; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§5.2 B-memo and §9 R4).

``tests/fixtures/evalfunc_memoisable_vectors.json``: qualified name ->
``ai_driver._memoisable_evalfunc``'s verdict, over every EvalFunc of the
stock SDK modules that define one (imported from the install, as the game
loads them), the engine's and the edge cases of
``tests/helpers/evalfunc_corpus.py``; recorded at Task 0 from the Python
verdict (``tools/record_evalfunc_verdicts.py`` names the corpus). Track
B's C verdict must give the same answer for every one. The verdict's body
is C since Task B3, so a recording now would record it: the recording
entry point and recording-run test were removed at CLEANUP-C, as Task D6
did for R8-R11. A moved verdict is BLOCKED (diagnose, then Mark rules),
never re-recorded or hand-edited.
"""
from tests.helpers import contract_vectors as cv
from tools import record_evalfunc_verdicts as rec

FILE = cv.path("evalfunc_memoisable_vectors.json")
FORMAT = 1


def test_the_file_covers_the_corpus():
    doc = cv.load(FILE)
    assert not cv.raw_floats(doc), cv.raw_floats(doc)[:5]   # review M3
    assert doc["format"] == FORMAT
    v = doc["verdicts"]
    sdk = [k for k in v if not k.startswith(("engine.", "tests."))]
    # The SDK's 461 EvalFunc definitions (spec §5.1 counted 458 with 450
    # admitted), all found; ChainFollow's 8 declined.
    assert len(sdk) >= 450, len(sdk)
    chain = [k for k in sdk if k.startswith("AI.Compound.ChainFollow:")]
    assert len(chain) == 8 and not any(v[k] for k in chain), chain
    assert any(k.startswith("engine.wings.tree:") for k in v)
    edge = {k.split(":", 1)[1]: x for k, x in v.items()
            if k.startswith(rec.EDGE_MODULE + ":")}
    assert set(edge) == set(__import__(
        rec.EDGE_MODULE, fromlist=["CASES"]).CASES)
    # Both answers occur in the edge cases.
    assert {True, False} <= set(edge.values())


def test_every_verdict_replays():
    doc = cv.load(FILE)
    live = rec.verdicts(doc["sdk_modules"])
    moved = sorted(k for k in set(doc["verdicts"]) | set(live)
                   if doc["verdicts"].get(k) != live.get(k))
    assert not moved, "%d verdicts moved: %s" % (
        len(moved), [(k, doc["verdicts"].get(k), live.get(k))
                     for k in moved[:20]])


def test_a_module_is_named_as_the_file_lists_it(monkeypatch):
    """A listed SDK module first loaded by a bare implicit-relative import
    keeps that bare ``__name__`` under its qualified name too: the SDK's
    ``AI/Compound/BasicAttack.py`` does ``__import__("FedAttack")``, and the
    loader registers that module as ``AI.Compound.FedAttack`` as well
    (``tests/conftest.py``'s implicit-relative fallback, Python 1.5's rule).
    Any test that ran a mission through BasicAttack before the replay made
    ``AI.Compound.FedAttack``'s EvalFuncs read as ``FedAttack:...``: 62
    verdicts "moved" in the merge gate's one-process run. The corpus names a
    module's EvalFuncs by the name the file lists, whatever loaded it."""
    import sys
    import types
    qualified = "tests_evalfunc_alias.Compound.FedAttack"
    mod = types.ModuleType("FedAttack")       # as the bare import names it
    exec("def BuilderCreate1(pShip):\n"
         "    def EvalFunc(bOn):\n"
         "        return bOn\n"
         "    return EvalFunc\n", vars(mod))
    monkeypatch.setitem(sys.modules, qualified, mod)
    names = [n for n, _fn in rec.corpus([qualified])
             if n.endswith("BuilderCreate1.<locals>.EvalFunc#0")]
    assert names == [qualified + ":BuilderCreate1.<locals>.EvalFunc#0"], \
        names
