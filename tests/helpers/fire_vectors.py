"""The fire chain's recorded vectors (C runtime phase 2 hygiene, Task 2
slice 2.1; plan docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md).

The Stage 5b fire chain's frozen oracles (StartFiring and the K1 session,
the FireScript glue, the preprocessor glue) were recorded here while they
still agreed with the C (tests/helpers/contract_vectors.py
``oracle_case``), and then deleted. Two files, one format each:

* ``tests/fixtures/fire_effect_vectors.json.gz`` (``fire_effect/1``): the
  start-firing world's effect traces (tests/helpers/fire_diff.py: the
  scenario table by kind, the StartFiring kinds' scenes and the seeded fire
  scenes);
* ``tests/fixtures/fire_glue_vectors.json.gz`` (``fire_glue/1``): the K1
  session, FireScript Update, target-subsystem sync, subsystems_hidden and
  preprocessor glue cases.

A case is the trace the deleted differential compared, made canonical by
:func:`canonical` (floats and bytes by hex, tuples as lists) and, for a
fire_diff run, reduced by :func:`digest` to keep each file near 1 MB:

* the whole world's ``rows`` and ``__dict__``s at a run's end are stored
  per object as the sha256 of its canonical text (a difference names the
  object);
* both RNG streams' states are stored as the sha256 of each (an MT state
  is 2.5 KB of incompressible ints a case);
* a stepped scene's per-step fire state (rows, owned fields, latch) is
  stored in full on its first and last step and every 60th, and as a
  sha256 between (a difference names its step);
* everything else (the outcome, events, owned fields, latch, counters, PS
  codes, the sync's lock) is stored in full.

Once the oracles are deleted the files are replay only: a recording run
with no reference raises (a re-record needs Mark's consent). A TEST helper;
our design throughout.
"""
from __future__ import annotations

import hashlib

from tests.helpers import contract_vectors as cv
from tests.helpers import fire_diff

FIRE_EFFECT = cv.path("fire_effect_vectors.json.gz")
FIRE_GLUE = cv.path("fire_glue_vectors.json.gz")

_FORMATS = {FIRE_EFFECT.name: "fire_effect/1", FIRE_GLUE.name: "fire_glue/1"}

#: Of a stepped scene, every this-many-th step is stored in full (with the
#: first and the last).
FULL_EVERY = 60


def fmt_of(target) -> str:
    return _FORMATS[target.name]


def canonical(value):
    """`value` as plain JSON values: floats ``["f", hex]``, bytes
    ``["b", hex]``, tuples as lists, dict keys as strings."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return ["f", value.hex()]
    if isinstance(value, (bytes, bytearray)):
        return ["b", bytes(value).hex()]
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if isinstance(value, dict):
        return {str(k): canonical(v) for k, v in value.items()}
    raise TypeError("fire_vectors: no canonical form for %s"
                    % type(value).__name__)


def sha(value) -> str:
    """The sha256 of `value`'s canonical text."""
    return hashlib.sha256(
        cv.dumps(canonical(value)).encode()).hexdigest()


def _digest_effects(effects) -> dict:
    out = dict(effects)
    for key in ("rows", "dicts"):
        if out.get(key) is not None:
            out[key] = {k: sha(v) for k, v in out[key].items()}
    if "rng" in out:
        out["rng"] = [sha(stream) for stream in out["rng"]]
    return out


def _digest_trace(trace):
    if not isinstance(trace, list):
        return trace
    last = len(trace) - 1
    out = []
    for i, step in enumerate(trace):
        if isinstance(step, dict) and "state" in step and not (
                i == 0 or i == last or i % FULL_EVERY == 0):
            step = dict(step)
            step["state"] = sha(step["state"])
        out.append(step)
    return out


def digest(run) -> dict:
    """A fire_diff run result as stored (see the module docstring)."""
    out = dict(run)
    out["effects"] = _digest_effects(run["effects"])
    out["trace"] = _digest_trace(run["trace"])
    return canonical(out)


def run_case(target, name, build, act, *, seed=0, reference=None,
             also=None):
    """Today's engine run of one fire_diff scene (``fire_diff.run("engine",
    build, act, seed=seed)``) held to case `name` of `target` by its
    :func:`digest`; returns the raw run for the caller's own assertions.
    `reference` (record time only): the frozen oracle's raw run. `also`:
    ``(live, reference)`` thunks read after each side's run, whose values
    are held with it (the case is then ``{"run": ..., "also": ...}``; the
    reference thunk is None after the oracles)."""
    box = []

    def live():
        box.append(fire_diff.run("engine", build, act, seed=seed))
        if also is None:
            return digest(box[-1])
        return {"run": digest(box[-1]), "also": canonical(also[0]())}

    def frozen():
        run = digest(reference())
        if also is None:
            return run
        return {"run": run, "also": canonical(also[1]())}
    cv.oracle_case(target, name, fmt_of(target), live,
                   None if reference is None else frozen)
    return box[-1]


def case(target, name, live, reference=None):
    """Case `name` of `target`: ``canonical(live())`` held to it (and, at
    record time, to ``canonical(reference())``)."""
    cv.oracle_case(target, name, fmt_of(target),
                   lambda: canonical(live()),
                   None if reference is None else
                   (lambda: canonical(reference())))


def stored(target, name):
    """Case `name` of `target` as recorded (canonical)."""
    cases = cv.load_cases(target)["cases"]
    if name not in cases:
        raise AssertionError("%s has no case %r" % (target.name, name))
    return cases[name]


def oracle_run(build, act, seed=0):
    """RECORD TIME ONLY: the frozen oracles' run of a fire_diff scene, as a
    `reference` thunk (deleted with the oracles)."""
    return lambda: fire_diff.run("oracle", build, act, seed=seed)
