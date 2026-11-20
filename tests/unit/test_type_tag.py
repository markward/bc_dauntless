"""Stage 4c fixes Task 1: one type-version-tag helper for Python 3.11-3.14+.

`dauntless::host::type_tag(PyTypeObject*)` (native/src/host/instance_dict.h)
is the ONE reader of a type's version tag in native/src/host: the K0 tag
(k0_type_tag, which the AI memos key on), the proxnear GetRadius memo and
the C method getters' verdict cache all go through it. 3.12+ assigns a
missing tag with PyUnstable_Type_AssignVersionTag and reads tp_version_tag
(0 = none); 3.11 keeps the Py_TPFLAGS_VALID_VERSION_TAG test. A
once-per-process self-probe checks the rules it relies on (a fresh heap
class gets a nonzero tag; a setattr on the class, and on its base, each
move it); if they fail, every tag is 0 for the rest of the process: every
cache misses, every answer stays exact. Spec
docs/superpowers/specs/2026-11-15-native-app-stage4c-fixes-design.md §1.

Test-only surface: `type_tag_of(cls)`, `type_tag_probe()` (does the helper
hand out tags) and `_type_tag_force_fail(flag)` (the probe's failure path).
"""
import re
import sys
import sysconfig
from pathlib import Path

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "native" / "src" / "host"

_FREE_THREADED = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))


@pytest.fixture(autouse=True)
def _never_left_forced():
    # The AI memos' own self-test reads tags once, at its first query: run
    # it before any test forces the failure path, or the memos would stay
    # off for the rest of the process.
    _h.ai_memo_status()
    yield
    _h._type_tag_force_fail(False)


@pytest.fixture
def forced():
    _h._type_tag_force_fail(True)
    yield
    _h._type_tag_force_fail(False)


# ── the helper's rules ─────────────────────────────────────────────────────

@pytest.mark.skipif(_FREE_THREADED, reason="free-threaded builds hand out no tags")
def test_the_probe_passes_on_this_python():
    assert _h.type_tag_probe() is True


def test_a_fresh_heap_class_gets_a_nonzero_tag():
    C = type("C", (), {})
    assert _h.type_tag_of(C) != 0
    assert _h.type_tag_of(C) == _h.type_tag_of(C)  # stable while unchanged


def test_setattr_on_the_class_moves_its_tag():
    C = type("C", (), {})
    t0 = _h.type_tag_of(C)
    C.x = 1
    t1 = _h.type_tag_of(C)
    assert t1 != 0 and t1 != t0


def test_setattr_on_the_base_moves_the_subclass_tag():
    B = type("B", (), {})
    S = type("S", (B,), {})
    s0 = _h.type_tag_of(S)
    B.x = 1
    s1 = _h.type_tag_of(S)
    assert s1 != 0 and s1 != s0


def test_a_non_type_is_a_type_error():
    with pytest.raises(TypeError):
        _h.type_tag_of(object())


def test_forced_failure_makes_every_tag_zero(forced):
    C = type("C", (), {})
    assert _h.type_tag_probe() is False
    assert _h.type_tag_of(C) == 0
    assert _h.type_tag_of(ObjectClass) == 0


def test_lifting_the_forced_failure_gives_tags_again():
    C = type("C", (), {})
    _h._type_tag_force_fail(True)
    assert _h.type_tag_of(C) == 0
    _h._type_tag_force_fail(False)
    assert _h.type_tag_of(C) != 0


# ── every reader goes through it ───────────────────────────────────────────

def _memos_on():
    return _h.ai_memo_status()["enabled"]


def test_k0_type_tag_agrees_with_the_helper():
    if not _memos_on():
        pytest.skip("the AI memos are off on this Python: ai_stock_tag is 0")
    C = type("C", (), {})
    assert _h.ai_stock_tag(C) == _h.type_tag_of(C) != 0
    C.x = 1
    assert _h.ai_stock_tag(C) == _h.type_tag_of(C) != 0


def test_k0_type_tag_follows_a_forced_failure(forced):
    C = type("C", (), {})
    assert _h.ai_stock_tag(C) == 0


def test_the_stock_memo_asks_python_under_a_forced_failure():
    if not _memos_on():
        pytest.skip("the AI memos are off on this Python")

    class P:
        def Update(self):
            pass
    inst = P()
    inst.__dict__  # the memo reads a built dict
    methods = ("Update",)
    tag = _h.ai_stock_tag(P)
    _h.ai_stock_remember(P, "probe", methods, True, tag)
    assert _h.ai_stock_check(inst, "probe", methods) is True
    _h._type_tag_force_fail(True)
    assert _h.ai_stock_check(inst, "probe", methods) is None  # exact: ask Python
    _h._type_tag_force_fail(False)
    assert _h.ai_stock_check(inst, "probe", methods) is True


def _origin():
    return TGPoint3(0.0, 0.0, 0.0)


def _python_calls(pm, radius):
    """The query's answer and how many Python functions it called."""
    seen = {"calls": 0}

    def prof(_frame, event, _arg):
        if event == "call":
            seen["calls"] += 1

    sys.setprofile(prof)
    try:
        got = pm.GetNearObjects(_origin(), radius)
    finally:
        sys.setprofile(None)
    return list(got), seen["calls"]


def _proximity_scene():
    """Four stock ships in one set, the proximity cache built and the memos
    warm: (proximity manager, ships)."""
    pSet = App.SetClass_Create()
    ships = []
    for i in range(4):
        s = App.ShipClass_Create()
        pSet.AddObjectToSet(s, "S%d" % i)
        s.SetTranslateXYZ(float(i), 0.0, 0.0)
        s.SetRadius(1.0)
        ships.append(s)
    pm = pSet.GetProximityManager()
    pm.GetNearObjects(_origin(), 1.0)  # build the cache, warm the memos
    return pm, ships


def test_proxnear_reads_the_helper():
    # Stock candidates' radii are read natively under the per-call TypeMemo
    # (proxnear's fast_radius), which is keyed on the type's tag: with no tag
    # (forced failure) the memo never applies and the generic read
    # (avoid::read_radius) answers, with the same answer. Since Stage 4b
    # dropped the radius rule (0900481bf) that fallback is native too, so
    # neither path consults Python (no GetRadius, no planet._size): the
    # query's Python calls are the same either way. The tag reader itself is
    # pinned by test_no_tag_reader_outside_the_helper.
    #
    # Since Stage 7b (Task 3: `_radius` / `_scale` are OwnedScalars; Task 1:
    # their read is OwnedDescr's C tp_descr_get), the generic read gets the
    # two attributes through those descriptors, and a descriptor's FIRST
    # instance read in the process arms it: one call of OwnedField._arm
    # (_arm, _c_shape, _fid, _c_extra, _arm_checked: 5 Python calls per
    # descriptor; spec 2026-11-18-native-app-stage7b §3.1 option A, the
    # `_arm` docstring). That is a once-per-process setup, not a per-query
    # consult, and whether an earlier test already paid it depends on test
    # order, so arm both here, before measuring: every query below then
    # makes only its own Python (the `warm` count: GetNearObjects and its
    # profiler scope, _near_objects, _cached, _query_deps, the proximity
    # generation, the store, the torpedo sizer, the weak-set walk, plus the
    # helper's own _origin / TGPoint3).
    pm, ships = _proximity_scene()
    descrs = [ObjectClass.__dict__[n] for n in ("_radius", "_scale")]
    for d in descrs:
        getattr(ships[0], d._name)          # the first instance read arms it
        assert d._c_kind == 1               # armed: a C scalar read
    got, warm = _python_calls(pm, 100.0)  # the query's own Python, no more
    assert got == ships
    _h._type_tag_force_fail(True)
    try:
        got, calls = _python_calls(pm, 100.0)
        got2, calls2 = _python_calls(pm, 100.0)
    finally:
        _h._type_tag_force_fail(False)
    assert got == got2 == ships   # exact
    assert calls == calls2 == warm  # no tag: the native generic read, no Python asked
    pm.GetNearObjects(_origin(), 100.0)  # re-warm under real tags
    got, calls = _python_calls(pm, 100.0)
    assert got == ships
    assert calls == warm


def test_proxnear_type_memo_is_skipped_without_a_tag():
    # The proof 454473625 had to drop: since the fallback read went native,
    # the query's Python calls no longer tell the per-call TypeMemo's fast
    # read (`m.fast = tag != 0 && ...`) from the generic read, so the memo's
    # own hit counter does (_test_prox_memo_hits, test only). With no tag
    # (forced failure) the memo is never used; the answer stays exact.
    pm, ships = _proximity_scene()
    h0 = _h._test_prox_memo_hits()
    assert list(pm.GetNearObjects(_origin(), 100.0)) == ships
    h1 = _h._test_prox_memo_hits()
    assert h1 >= h0 + len(ships)  # every stock radius came through the memo
    _h._type_tag_force_fail(True)
    try:
        got = list(pm.GetNearObjects(_origin(), 100.0))
    finally:
        _h._type_tag_force_fail(False)
    assert got == ships
    assert _h._test_prox_memo_hits() == h1  # no tag: the memo never applied
    assert list(pm.GetNearObjects(_origin(), 100.0)) == ships
    assert _h._test_prox_memo_hits() >= h1 + len(ships)  # tags back: used again


def test_method_getters_stay_exact_under_a_forced_failure(forced):
    class C:
        pass
    _h.install_slot_getter(C, "M", "_x", "the test getter")
    o = C()
    o.__dict__["_x"] = "dict"
    assert o.M() == "dict"
    C._x = property(lambda self: "added later")
    assert o.M() == "added later"
    assert _h.slot_getter_path(o, C, "M") == "getattr"
    del C._x
    assert o.M() == "dict"


def _code(path):
    """`path` with // and /* */ comments blanked (no raw strings in host)."""
    src = path.read_text(encoding="utf-8")
    src = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def test_no_tag_reader_outside_the_helper():
    raw = re.compile(r"\btp_version_tag\b|\bPy_TPFLAGS_VALID_VERSION_TAG\b")
    offenders = []
    for path in sorted(HOST.rglob("*")):
        if path.suffix not in (".cc", ".h") or path.name == "instance_dict.h":
            continue
        for n, line in enumerate(_code(path).splitlines(), 1):
            if raw.search(line):
                offenders.append("%s:%d: %s" % (path.relative_to(ROOT), n, line.strip()))
    assert offenders == []
