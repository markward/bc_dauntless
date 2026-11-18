"""The proximity pass against RECORDED VECTORS (native App layer Stage 8,
Task 8c.4; spec docs/superpowers/specs/2026-11-18-native-app-stage8-timers-
timeslice-proximity-design.md section 4: freeze, record, retire).

The vectors (tests/fixtures/proximity_pass_vectors.json.gz) are recorded
from the ORACLE side of tests/helpers/proximity_pass_diff.py:

* ``seed/<n>``: the fuzz (``diff.run(n, ...)``, ``OPS`` ops) through
  ``touching``, the frozen pass whose set doors touch: the trace live must
  equal row for row (mechanics, state after every op and lifetime included;
  tests/unit/test_proximity_pass_differential.py);
* ``gc_seed/<n>``: the same in the gc mode (automatic collections mid-pass);
* ``ref_seed/<n>``: the SDK-visible rows (``diff.sdk_view``) of the OLD pass
  (the oracle's ``_reference_pass``, every set, every registered check, its
  own Evaluate) in the ``ref_safe`` mode: P1 / P2, the SDK-forced part;
* ``case/<name>``: every named case that is not planted (the doors between
  passes and mid-pass, P1-P5, the quirks), through ``touching``;
* ``meta``: the counts above, so a replay cannot silently shrink.

Objects appear by LABEL (``M0`` managers, ``S0`` sets, ``B0`` bodies,
``C0`` checks, ...), never by id. Each ``state`` row (after every op) is
stored as a delta against the previous one (:func:`encode_trace`); the
replay decodes it back to the whole row.

THE REPLAY runs the same streams through ``live`` (whatever engine/appc/
proximity_table.py and the C pass do today) and compares with the vectors.
A difference in an ``op`` / ``act`` row is a drift of the generator
(tests/helpers/proximity_pass_diff.py), not of the pass.

THE DRIFT TEST (``test_the_vectors_are_the_oracles_recording``) records the
oracle side again and compares it with the committed vectors. It goes with
the oracle at 8.end; the replay stays, and the vectors are then the
contract.

RE-RECORDING (only for an intended, reviewed change; the fixture's diff is
the review): run the drift test with DAUNTLESS_RECORD_VECTORS=1 (or a path,
to write there instead of over the fixture). The recording is
deterministic: today it writes the committed bytes.

Non-launch: no mission boots, the sets are built headlessly.
"""
from __future__ import annotations

import gzip
import json
import os
import zlib
from pathlib import Path

import pytest

from tests.helpers import proximity_pass_diff as diff

VECTORS = (Path(__file__).resolve().parents[1] / "fixtures"
           / "proximity_pass_vectors.json.gz")
OPS = 200
SEEDS = 32
GC_SEEDS = 8
REF_SEEDS = 16
CASE_NAMES = tuple(sorted(n for n, c in diff.CASES.items()
                          if not c["planted"]))
_RECORD_ENV = "DAUNTLESS_RECORD_VECTORS"


# -- the codec -------------------------------------------------------------------

def plain(trace):
    """`trace` as JSON holds it (tuples are lists)."""
    return json.loads(json.dumps(trace))


def _locations_digest(bodies):
    """crc32 of the bodies' locations (repr of each float: exact, and the
    same on every platform)."""
    text = repr([b[3] if len(b) == 4 else None for b in bodies])
    return "%08x" % zlib.crc32(text.encode("ascii"))


def canon(trace):
    """`trace` as the vectors compare it: plain rows, and each ``state`` row
    with its bodies' locations folded into one digest:
    ``["state", current, managers, checks, bodies, digest]``, each body
    ``[label, set, delete flag]`` (or ``[label, "deleted"]``).

    The locations are the generator's INPUT (the moves it draws; the pass
    never writes one), and as raw floats they were three quarters of the
    file, so they are compared exactly but stored as a digest (our design).
    A difference there reads "the bodies' locations differ"; the ``op`` /
    ``act`` rows still carry the drawn coordinates themselves."""
    out = []
    for r in plain(trace):
        if r[0] == "state":
            r = r[:4] + [[b[:3] if len(b) == 4 else b for b in r[4]],
                         _locations_digest(r[4])]
        out.append(r)
    return out


def _delta(prev, cur):
    """A tuple component of a state row against the previous one: ``["=",
    whole]`` when there is none or the length changed, else ``["~",
    [[index, item], ...]]`` for the items that changed."""
    if prev is None or len(prev) != len(cur):
        return ["=", cur]
    return ["~", [[i, x] for i, (p, x) in enumerate(zip(prev, cur))
                  if p != x]]


def _undelta(prev, d):
    if d[0] == "=":
        return d[1]
    out = list(prev)
    for i, x in d[1]:
        out[i] = x
    return out


def encode_trace(trace):
    """A canonical trace (:func:`canon`), each ``state`` row as
    ``["state~", current, d(managers), d(checks), d(bodies), digest]``
    against the previous state row of the trace."""
    out, prev = [], None
    for r in trace:
        if r[0] != "state":
            out.append(r)
            continue
        out.append(["state~", r[1]] + [
            _delta(None if prev is None else prev[i], r[i])
            for i in (2, 3, 4)] + [r[5]])
        prev = r
    return out


def decode_trace(rows):
    out, prev = [], None
    for r in rows:
        if r[0] != "state~":
            out.append(r)
            continue
        whole = ["state", r[1]] + [
            _undelta(None if prev is None else prev[i], d)
            for i, d in zip((2, 3, 4), r[2:5])] + [r[5]]
        out.append(whole)
        prev = whole
    return out


def encode_vectors(vectors) -> bytes:
    """The fixture's bytes: compact sorted JSON, gzip level 9, mtime 0, no
    file name, the OS byte pinned to 0xff ("unknown"), so the same vectors
    always give the same file."""
    text = json.dumps(vectors, sort_keys=True, separators=(",", ":"))
    blob = bytearray(gzip.compress(text.encode("utf-8"), compresslevel=9,
                                   mtime=0))
    blob[9] = 0xFF
    return bytes(blob)


_LOADED = {}


def vectors() -> dict:
    if not _LOADED:
        with gzip.open(VECTORS, "rt", encoding="utf-8") as fh:
            _LOADED.update(json.load(fh))
    return _LOADED


def _meta():
    return {"ops": OPS, "seeds": SEEDS, "gc_seeds": GC_SEEDS,
            "ref_seeds": REF_SEEDS, "cases": list(CASE_NAMES)}


def _keys():
    return ({"meta"}
            | {"seed/%d" % s for s in range(SEEDS)}
            | {"gc_seed/%d" % s for s in range(GC_SEEDS)}
            | {"ref_seed/%d" % s for s in range(REF_SEEDS)}
            | {"case/%s" % n for n in CASE_NAMES})


# -- the streams: the oracle records them, live replays them -------------------

def stream(key, impl, stats=None):
    """The trace of vector `key` through `impl` (canonical; a ``ref_seed``
    as its SDK-visible rows)."""
    kind, _, arg = key.partition("/")
    if kind == "seed":
        return canon(diff.run(int(arg), impl, n_ops=OPS, stats=stats))
    if kind == "gc_seed":
        return canon(diff.run(int(arg), impl, n_ops=OPS, gc_mode=True,
                              stats=stats))
    if kind == "ref_seed":
        return canon(diff.sdk_view(diff.run(int(arg), impl, n_ops=OPS,
                                            ref_safe=True, stats=stats)))
    if kind == "case":
        return canon(diff.run_case(arg, impl, stats=stats))
    raise KeyError(key)


def _oracle_impl(key):
    """touching: what live must equal row for row; reference: the old pass
    (SDK rows only)."""
    return "reference" if key.startswith("ref_seed/") else "touching"


def record() -> dict:
    """The ORACLE side, recorded (goes with the oracle at 8.end)."""
    out = {"meta": _meta()}
    for key in sorted(_keys() - {"meta"}):
        out[key] = encode_trace(stream(key, _oracle_impl(key)))
    return out


def _where(got, want):
    """first_difference, saying whether the generator or the pass moved."""
    d = diff.first_difference(got, want)
    if d is None:
        return None
    i = next((i for i, (x, y) in enumerate(zip(got, want)) if x != y),
             min(len(got), len(want)))
    rows = got[i:i + 1] + want[i:i + 1]
    if rows and all(r[0] in ("op", "act") for r in rows):
        return "THE GENERATOR DRIFTED (an op / act row): " + d
    return d


def _replay(key):
    want = decode_trace(vectors()[key])
    got = stream(key, "live")
    where = _where(got, want)
    assert where is None, "%s: %s" % (key, where)


# -- the replay ------------------------------------------------------------------

def test_the_vectors_hold_what_this_file_replays():
    assert vectors()["meta"] == _meta()
    assert set(vectors()) == _keys()


@pytest.mark.parametrize("seed", range(SEEDS))
def test_the_fuzz_replays(seed):
    _replay("seed/%d" % seed)


@pytest.mark.parametrize("seed", range(GC_SEEDS))
def test_the_gc_mode_fuzz_replays(seed):
    _replay("gc_seed/%d" % seed)


@pytest.mark.parametrize("seed", range(REF_SEEDS))
def test_the_old_pass_sdk_rows_replays(seed):
    _replay("ref_seed/%d" % seed)


@pytest.mark.parametrize("name", CASE_NAMES)
def test_the_named_case_replays(name):
    _replay("case/%s" % name)


# -- the codec and the file ------------------------------------------------------

def test_the_codec_round_trips():
    """A state delta decodes to the whole row: on the vectors' own first
    seed, and on a hand-made trace whose lists grow, shrink and change."""
    t = stream("seed/0", "live")
    assert decode_trace(encode_trace(t)) == t
    hand = canon([
        ("state", "M0", (1, 2), (), (("B0", "S0", False, (1.0, 2.0, 3.0)),)),
        ("op", "x"),
        ("state", "M1", (1, 3), ("c",), (("B0", "S0", False, (1.0, 2.0, 3.5)),
                                         ("B1", None, True, (0.5, 0, 0)))),
        ("state", "M1", (1,), ("c",), (("B0", "deleted"),
                                       ("B1", None, True, (0.5, 0, 0))))])
    assert decode_trace(encode_trace(hand)) == hand
    assert len({r[5] for r in hand if r[0] == "state"}) == 3
    assert any(r[0] == "state~" and r[2][0] == "~"
               for r in vectors()["seed/0"])


def test_the_writer_reproduces_the_committed_bytes():
    """Decoding the committed vectors and encoding them again gives the same
    bytes, so a re-record of unchanged behaviour leaves the file alone."""
    assert encode_vectors(vectors()) == VECTORS.read_bytes()


def test_the_file_holds_no_absolute_path():
    text = gzip.decompress(VECTORS.read_bytes()).decode("utf-8")
    root = str(Path(__file__).resolve().parents[2])
    assert root not in text and str(Path.home()) not in text
    assert VECTORS.read_bytes()[3] == 0     # FLG: no stored file name


# -- coverage --------------------------------------------------------------------

def test_the_vectors_cover_every_op_and_rule():
    """The recorded streams reach every op, top level and in a handler,
    every set-dict write, and each rule's interesting case (a rerun report,
    a finish, mid-check too, _ALWAYS rows, nested fires, a condition dying
    mid-pass, a raise, a dropped object still alive at a gc) a few times;
    the gc streams collect mid-pass; and every row kind is in the vectors."""
    stats = diff.Stats()
    for key in sorted(_keys() - {"meta"}):
        if key.startswith(("seed/", "case/")):
            stream(key, "live", stats=stats)
    missing = [k for k in diff.COVERAGE_KEYS
               if not k.startswith("audit:") and stats.counts.get(k, 0) < 3]
    assert not missing, (missing, dict(stats.counts))
    gc_stats = diff.Stats()
    for s in range(GC_SEEDS):
        stream("gc_seed/%d" % s, "live", stats=gc_stats)
    assert gc_stats.counts["gc:auto_collect_in_pass"] >= 3
    kinds = {r[0] for v in vectors().values() if isinstance(v, list)
             for r in v}
    assert kinds >= {"op", "act", "tick", "passed", "raise", "fire",
                     "build", "report", "run", "ran", "finish", "state~",
                     "alive", "teardown", "end"}, kinds


# -- the drift test (goes with the oracle at 8.end) ------------------------------

def _record_target():
    v = os.environ.get(_RECORD_ENV)
    if not v:
        return None
    return VECTORS if v == "1" else Path(v)


def test_the_vectors_are_the_oracles_recording():
    """Recording the oracle side again gives the committed vectors (a change
    of the oracle, the generator or the encoding fails here). In record
    mode it writes them instead."""
    got = record()
    target = _record_target()
    if target is not None:
        target.write_bytes(encode_vectors(got))
        _LOADED.clear()
    want = vectors()
    assert set(got) == set(want)
    for key in sorted(got):
        if key == "meta":
            assert got[key] == want[key]
            continue
        where = _where(decode_trace(got[key]), decode_trace(want[key]))
        assert where is None, "%s: %s" % (key, where)
    assert encode_vectors(got) == VECTORS.read_bytes()
