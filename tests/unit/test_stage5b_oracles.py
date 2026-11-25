"""Native App layer Stage 5b, Task 1: the frozen fire-chain oracles and the
effect differential (spec docs/superpowers/specs/2026-11-16-native-app-
stage5b-fire-design.md §2.1; plan Task 1).

Nothing is ported yet, so each oracle body must equal the live Python it was
copied from (AST equality), and a run with the oracles installed must leave
exactly the effects the live engine leaves: rows, ``__dict__``s, owned
fields, the fire events in delivery order, the counters and both RNG
streams. The mutation tests prove the harness bites: a textual edit of one
oracle body must make the two runs differ."""
import inspect
import random
import sys

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
from engine.appc import ai_optimized
from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from tests.helpers import (fire_diff, fire_glue_oracle, oracle_bodies,
                           start_firing_oracle)

_ORACLES = (start_firing_oracle, fire_glue_oracle)

#: kind -> (firer and target kinds, the firer's weapon-system getter).
_KINDS = {
    "phaser": (("Galaxy", "Vorcha"), "GetPhaserSystem"),
    "pulse": (("Vorcha", "Galaxy"), "GetPulseWeaponSystem"),
    "torpedo": (("Galaxy", "Vorcha"), "GetTorpedoSystem"),
    "tractor": (("Galaxy", "Vorcha"), "GetTractorBeamSystem"),
}


def _scenario_run(side, scenario, kind, mutations=None, entered=None):
    kinds, getter = _KINDS[kind]

    def build(mp):
        w = fire_diff.World(mp, kinds=kinds)
        if kind == "tractor":
            w.firer.GetTractorBeamSystem().TurnOn()     # off by default
        fire_diff.SCENARIOS[scenario](w, mp)
        return w

    def act(w, mp):
        system = getattr(w.firer, getter)()
        assert system is not None, (kind, getter)
        return system.StartFiring(w.target)

    return fire_diff.run(side, build, act, mutations=mutations,
                         entered=entered)


def _scene_run(side, seed, mutations=None, entered=None):
    return fire_diff.run(side, fire_diff.fire_scene(seed),
                         fire_diff.fire_scene_steps(40),
                         mutations=mutations, seed=seed, entered=entered)


# ── The bodies are the live ones ────────────────────────────────────────────

def test_oracle_bodies_match_the_live_python():
    for oracle in _ORACLES:
        checked, mismatched = oracle.compare_with_live()
        assert mismatched == [] and \
            checked == len(set(oracle.KEYS) - oracle.PORTED), \
            (oracle.__name__, checked, mismatched)


# What the comparison compares (Ruling CPA-60): every STATEMENT of a
# mirrored body, and no docstring. A docstring is prose about the body; its
# wording is not behaviour, so rewording one in the live module must not
# turn the oracle red, and the oracle's copy need not follow it.

def _doc_plain(x):
    """One wording."""
    def inner(y):
        """Inner, one wording."""
        return y + 1

    class Holder:
        """Class, one wording."""
        limit = 3
    return inner(x) if x < Holder.limit else x


def _doc_reworded(x):
    """Another wording altogether,
    on two lines."""
    def inner(y):
        return y + 1

    class Holder:
        """Class, reworded."""
        limit = 3
    return inner(x) if x < Holder.limit else x


def _doc_other_statement(x):
    """One wording."""
    def inner(y):
        """Inner, one wording."""
        return y + 2

    class Holder:
        """Class, one wording."""
        limit = 3
    return inner(x) if x < Holder.limit else x


def _doc_late_string(x):
    """One wording."""
    def inner(y):
        """Inner, one wording."""
        return y + 1
    "a string statement that is no docstring"

    class Holder:
        """Class, one wording."""
        limit = 3
    return inner(x) if x < Holder.limit else x


def _doc_only_a(x):
    """A body that is its docstring."""


def _doc_only_b(x):
    """The same body, reworded."""


def test_the_comparison_ignores_docstrings_and_nothing_else():
    dump = oracle_bodies.ast_of_function
    assert dump(_doc_plain).replace("_doc_plain", "f") == \
        dump(_doc_reworded).replace("_doc_reworded", "f")
    assert dump(_doc_only_a).replace("_doc_only_a", "f") == \
        dump(_doc_only_b).replace("_doc_only_b", "f")
    for other in (_doc_other_statement, _doc_late_string):
        assert dump(_doc_plain).replace("_doc_plain", "f") != \
            dump(other).replace(other.__name__, "f"), other.__name__
    # A closure compared on its own text: the same rule.
    nested = oracle_bodies.nested_def
    assert nested(_doc_plain, "inner") == nested(_doc_reworded, "inner")
    assert nested(_doc_plain, "inner") != nested(_doc_other_statement, "inner")


_MIRRORED = "sensor_media.medium_unknown"


def _live_text_edited(mp, key, old, new):
    """The live body of `key` reads as if its module's text had `old`
    replaced by `new` (once), for compare_with_live."""
    fn = oracle_bodies.live_function(fire_glue_oracle._BY_KEY[key])
    assert fn is not None, key
    real = oracle_bodies.source_text

    def source_text(obj):
        text = real(obj)
        if inspect.unwrap(obj) is fn:
            assert text.count(old) == 1, (key, old)
            text = text.replace(old, new)
        return text
    mp.setattr(oracle_bodies, "source_text", source_text)


def test_a_docstring_only_edit_of_a_mirrored_live_body_is_no_mismatch(monkeypatch):
    assert _MIRRORED not in fire_glue_oracle.PORTED
    doc = inspect.getdoc(oracle_bodies.live_function(
        fire_glue_oracle._BY_KEY[_MIRRORED]))
    first_words = doc.split()[0]
    _live_text_edited(monkeypatch, _MIRRORED, '"""' + first_words,
                      '"""Reworded, at length. ' + first_words)
    assert fire_glue_oracle.compare_with_live()[1] == []


@pytest.mark.parametrize("old, new", [
    ('>= sensor_dials.get("field_unknown_threshold")',
     '> sensor_dials.get("field_unknown_threshold")'),
    ("    if obj is None:\n", '    "no docstring"\n    if obj is None:\n'),
], ids=["an operator", "a string statement"])
def test_a_statement_edit_of_a_mirrored_live_body_is_a_mismatch(monkeypatch, old, new):
    _live_text_edited(monkeypatch, _MIRRORED, old, new)
    assert fire_glue_oracle.compare_with_live()[1] == [_MIRRORED]


def test_the_base_body_is_already_native():
    """WeaponSystem.StartFiring's body has been C since phase 6 AI part 3
    (`_start_firing` is `_dauntless_host.start_firing`): its key starts out
    PORTED, and its oracle is the frozen Python body that stands for it,
    never a call into native (PF1)."""
    assert "WeaponSystem.StartFiring" in start_firing_oracle.PORTED
    src = inspect.getsource(start_firing_oracle.start_firing_py)
    assert "_start_firing(" not in src and "_dauntless_host" not in src
    # The fire-held write, repointed to the native record (C runtime phase 2
    # Task 11: the member is the weapon system part's, no attribute).
    assert "_sm.put(self, _fire_held=True)" in src


def test_fire_update_reads_its_own_frozen_module_data():
    """PF3: the oracle `_fire_update` reads a frozen `_BINDINGS` (the 3-tuple
    with the fire entry), `_bindings` and `_FIRE_METHODS` of its own; no
    live table can change the oracle."""
    fn = fire_glue_oracle.build(fire_glue_oracle.FIRE_UPDATE_KEY)
    g = fn.__globals__
    frozen = g["_bindings"]()
    assert len(frozen) == 3 and frozen[2] is _h.combat_ai_fire_update
    assert g["_BINDINGS"] is fire_glue_oracle._BINDINGS
    # The live table is gone (C runtime phase 2 Task 18: GetTargetRating and
    # TestCourseOverride are C callables too); the oracle keeps its own.
    assert not hasattr(ai_optimized, "_BINDINGS")
    assert g["_FIRE_METHODS"] is fire_glue_oracle._FIRE_METHODS
    # `_fire_update` is ported (PORTED): there is no live table to equal.
    assert fire_glue_oracle.FIRE_UPDATE_KEY in fire_glue_oracle.PORTED
    # Every other name is the live module's, read at call time.
    assert g["ai_native"] is ai_optimized.ai_native
    assert "ai_native" not in dict.keys(g)


def _flat(snapshot):
    """{key: (each object it binds)}: a key's binding may be a tuple."""
    return {k: v if isinstance(v, tuple) else (v,)
            for k, v in snapshot.items()}


def _same(a, b):
    return len(a) == len(b) and all(x is y for x, y in zip(a, b))


def test_installed_puts_back_exactly_what_was_there():
    import AI.Preprocessors as pp
    from engine.appc import ai_sensor_gate
    ai_sensor_gate.install_ai_sensor_gate()
    try:
        ai_optimized._non_lethal_class(pp.FireScript)
        live_gate = ai_sensor_gate._gated_fire_script_target_visible
        assert pp.FireScript.__dict__["TargetVisible"] is live_gate
        before = [_flat(o.snapshot_bindings()) for o in _ORACLES]
        cache = dict(ai_optimized._NON_LETHAL_CLASSES)
        with start_firing_oracle.installed(), fire_glue_oracle.installed():
            during = [_flat(o.snapshot_bindings()) for o in _ORACLES]
            for o, b, d in zip(_ORACLES, before, during):
                assert set(d) == set(o.KEYS)
                for key in o.KEYS:
                    assert not any(x is y for x, y in zip(b[key], d[key])), \
                        key
            gate = pp.FireScript.__dict__["TargetVisible"]
            assert gate is not live_gate
            assert gate.__dict__ == live_gate.__dict__
        after = [_flat(o.snapshot_bindings()) for o in _ORACLES]
        for b, a in zip(before, after):
            assert all(_same(a[k], b[k]) for k in b), \
                [k for k in b if not _same(a[k], b[k])]
        assert ai_optimized._NON_LETHAL_CLASSES == cache
        assert pp.FireScript.__dict__["TargetVisible"] is live_gate
    finally:
        ai_sensor_gate.uninstall_ai_sensor_gate()


def test_super_in_a_preamble_names_the_real_class():
    with start_firing_oracle.installed():
        for cls in (ws.TorpedoSystem, ws._HeldFireWeaponSystem):
            fn = cls.__dict__["StartFiring"]
            assert fn.__code__.co_freevars == ("__class__",)
            assert fn.__closure__[0].cell_contents is cls


@pytest.mark.parametrize("field", [None, "sphere", "disc"])
@pytest.mark.parametrize("cloaked", [False, True])
def test_subsystems_hidden_py_is_the_frozen_chain(monkeypatch, field,
                                                  cloaked):
    """PF2: the frozen subsystems_hidden chain answers as the live one, runs
    only frozen bodies of the chain, and leaves the live bindings as they
    were."""
    from engine.appc import sensor_media
    from engine.rocks import far_tier
    w = fire_diff.World(monkeypatch)
    try:
        monkeypatch.setattr(App.g_kSetManager, "_rendered_set_name", w.tag)
        tiles = [] if field is None else [
            fire_diff._disc(random.Random(5), field)]
        monkeypatch.setattr(far_tier, "_tiles", tiles)
        if cloaked:
            fire_diff._cloaked(w, monkeypatch)
        names = {"subsystems_hidden", "medium_unknown", "field_strength_at",
                 "source_strength", "evaluate", "table_a"}
        before = fire_glue_oracle.snapshot_bindings()
        files, answers = [], []

        def prof(frame, event, arg):
            if event == "call" and frame.f_code.co_name in names:
                files.append((frame.f_code.co_name,
                              frame.f_code.co_filename))
        for at in ((0.0, 230.0, 0.0), (0.0, 30.0, 0.0), (400.0, 0.0, 9.0)):
            w.vorcha.SetTranslateXYZ(*at)
            for target in (w.vorcha, w.galaxy):
                want = sensor_media.subsystems_hidden(target)
                sys.setprofile(prof)
                try:
                    got = fire_glue_oracle.subsystems_hidden_py(target)
                finally:
                    sys.setprofile(None)
                assert got == want and type(got) is bool
                answers.append(got)
        assert files and all(f.startswith("<frozen ") for _n, f in files)
        # Both answers occur: hidden by cloak or by the field (the Vorcha
        # inside it), and not hidden.
        assert (True in answers) == (cloaked or field is not None)
        assert False in answers
        if field is not None and not cloaked:
            assert {n for n, _f in files} >= {"field_strength_at",
                                              "source_strength"}
        if field == "disc" and not cloaked:
            assert {n for n, _f in files} >= {"evaluate", "table_a"}
        after = fire_glue_oracle.snapshot_bindings()
        assert all(after[k] is before[k] for k in before
                   if not isinstance(before[k], tuple))
    finally:
        w.close()


# ── The oracle runs equal the live engine ───────────────────────────────────

@pytest.mark.parametrize("scenario", sorted(fire_diff.SCENARIOS))
@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_oracle_runs_equal_the_live_python(scenario, kind):
    want = _scenario_run("engine", scenario, kind)
    got = _scenario_run("oracle", scenario, kind)
    assert got == want, fire_diff.first_difference(got, want)


@pytest.mark.parametrize("seed", range(64))
def test_seeded_fire_scene_oracle_equals_live(seed):
    want = _scene_run("engine", seed)
    got = _scene_run("oracle", seed)
    assert got == want, fire_diff.first_difference(got, want)


def test_the_runs_reach_every_oracle_body():
    """The oracle side really runs the oracle: across the scenario table and
    a few fire scenes, every key's body is entered."""
    entered = set()
    for kind in sorted(_KINDS):
        _scenario_run("oracle", "nothing", kind, entered=entered)
    for seed in range(8):
        _scene_run("oracle", seed, entered=entered)
    keys = set(start_firing_oracle.KEYS) | set(fire_glue_oracle.KEYS)
    assert keys - entered == set()


def test_the_harness_is_deterministic():
    """Two engine runs of one scene are equal: no id, handle or address
    leaks into the effects."""
    a, b = _scene_run("engine", 3), _scene_run("engine", 3)
    assert a == b, fire_diff.first_difference(a, b)
    a = _scenario_run("engine", "nothing", "phaser")
    b = _scenario_run("engine", "nothing", "phaser")
    assert a == b, fire_diff.first_difference(a, b)
    assert a["outcome"] == ("ok", ("NoneType", None))


def test_only_fast_pushes_is_left_out_of_the_counters():
    """B5's C write replica (Task 3) skips combat_push_scalar, so that count
    alone is not an effect; nor is fire_fallbacks (B13: which path a native
    body took, never counted by the oracle's Python bodies). Every other
    counter is compared."""
    counts = _scenario_run("engine", "nothing", "phaser")["effects"]["nc"]
    assert "fast_pushes" not in counts and "fire_fallbacks" not in counts
    assert set(counts) == set(nc.counts()) - {"fast_pushes",
                                              "fire_fallbacks"}


def test_the_scenes_fire():
    """The comparison is about something: the phaser run latches and fires,
    the scene fires and picks subsystems."""
    run = _scenario_run("engine", "nothing", "phaser")
    assert any(e[0] == "ET_WEAPON_FIRED" for e in run["events"])
    picked = [s for s in range(8) if any(
        r["sync"] is not None for r in _scene_run("engine", s)["trace"])]
    assert picked


@pytest.mark.parametrize("scenario", ["nebula_core", "nebula_band"])
def test_the_nebula_scenarios_conceal_and_latch(monkeypatch, scenario):
    """Anti-vacuity for the latch: the core sits above LOCK_BREAK_T, the
    band inside [LOCK_BREAK_T - HYSTERESIS, LOCK_BREAK_T), and a StartFiring
    run at either ends with the firer latched against the target, so
    effects["latch"] is compared with content."""
    from engine.appc import sensor_detection as sd
    w = fire_diff.World(monkeypatch)
    try:
        fire_diff.SCENARIOS[scenario](w, monkeypatch)
        conceal = sd.concealment_at(w.target)
        if scenario == "nebula_core":
            assert conceal >= sd.LOCK_BREAK_T
        else:
            assert sd.LOCK_BREAK_T - sd.HYSTERESIS <= conceal \
                < sd.LOCK_BREAK_T
    finally:
        w.close()
    for kind in sorted(_KINDS):
        run = _scenario_run("engine", scenario, kind)
        (firer, target), _getter = _KINDS[kind]
        # The tractor's StartFiring has no detectability gate: only the
        # band scenario's own can_detect latched it.
        want = [] if (kind, scenario) == ("tractor", "nebula_core") \
            else [firer]
        assert run["effects"]["latch"][target] == want, kind


def test_some_seeded_scene_steps_hold_a_latch():
    latched = [s for s in range(8) if any(
        any(r["state"]["latch"].values())
        for r in _scene_run("engine", s)["trace"])]
    assert latched


# ── The harness bites ───────────────────────────────────────────────────────

_MUTATIONS = [
    ("scenario", {"WeaponSystem.StartFiring": [
        ("_sm.put(self, _fire_held=True)", "pass")]}),
    # Seen only in the counters (k1_logged.beam_sustain_skips), never in a
    # step's rows, owned fields or events: abandon() after DONE pops the
    # same session end() pops (k1_fire_control.cc K1Kernel::end/abandon),
    # and its binding's only extra is forget_offset_sources(), a cache.
    ("scene", {"native_combat._run_k1": [
        ("_h.combat_k1_end()", "_h.combat_k1_abandon()")]}),
    ("scene", {"ai_driver._sync_fire_script_target_subsystem": [
        ("    chosen = None\n    sub_id = inst.idTargetedSubsystem\n",
         "    pass\n    sub_id = inst.idTargetedSubsystem\n")]}),
    ("scene", {"ai_optimized._non_lethal_class.Update": [
        ("            return App.PreprocessingAI.PS_NORMAL\n        return "
         "result", "            return result\n        return result")]}),
    ("scene", {"ai_optimized._fire_update": [
        ('ai_native.note("fire", "native")\n',
         'ai_native.note("fire", "python", "mutant")\n')]}),
    ("scene", {"ai_sensor_gate._gated_fire_script_target_visible": [
        ("1 if (ship is None or can_detect(ship, pTarget)) else 0",
         "1")]}),
]


#: Scenes where a K1 session re-reads the offset sources (the _run_k1
#: mutation's only effect shows there).
_MUTATION_SEEDS = (4, 10)


def _mutation_run(where, side, mutations=None):
    if where == "scenario":
        return _scenario_run(side, "nothing", "phaser", mutations=mutations)
    return [_scene_run(side, s, mutations=mutations) for s in _MUTATION_SEEDS]


@pytest.mark.parametrize("where, mutation", _MUTATIONS,
                         ids=[next(iter(m)) for _w, m in _MUTATIONS])
def test_the_differential_catches_a_mutated_body(where, mutation):
    want = _mutation_run(where, "engine")
    assert _mutation_run(where, "oracle") == want
    assert _mutation_run(where, "oracle", mutations=mutation) != want


@pytest.mark.parametrize("where, mutation", _MUTATIONS,
                         ids=[next(iter(m)) for _w, m in _MUTATIONS])
def test_every_mutation_anchor_is_unique_in_its_oracle_file(where, mutation):
    """PF12: an anchor that is not unique could edit the wrong body."""
    (key, edits), = mutation.items()
    oracle = next(o for o in _ORACLES if key in o.KEYS)
    text = open(oracle.__file__, encoding="utf-8").read()
    for old, _new in edits:
        assert text.count(old) == 1, (key, old)


def test_an_anchor_not_in_the_body_is_refused():
    with pytest.raises(AssertionError, match="not in the body"):
        with start_firing_oracle.installed(
                {"native_combat._run_k1": [("no such text", "pass")]}):
            pass
