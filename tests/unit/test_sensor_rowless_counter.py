"""The sensor queries' C entry points: who answers, what is refused, what is
counted (C runtime phase 2 Task 20, slice 20k-c; Rulings T20k-1, CPA-48).

There is one sensor rule, the native kernel's, and every public name of
engine/appc/sensor_detection.py and sensor_occlusion.py is a C entry point
(native/src/host/sensor_queries.h). A query is

  * ``native``          answered by the kernel;
  * ``python_rowless``  REFUSED because an object has no mirror row (None, a
                        plain object, a Torpedo, a row a test forgot):
                        False / 0.0. No stock query is row-less; plan Task
                        20's exit test reads this key at 0;
  * ``refused``         REFUSED by the kernel (a reference it cannot name):
                        False / 0.0, the reason in the swallow log.

No Python rule answers anything: the static test at the end fails if a
``_py_*`` sensor name comes back in engine/ or native/src.
"""
from tests.helpers import main_thread
import contextlib
import pathlib
import re
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import sensor_detection as sd
from engine.appc import sensor_occlusion as occ
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from tests.helpers import beam_vectors as bv
from tests.helpers import oracle_sensor_detection as oracle
from tests.helpers import sub_members as _sm
from tests.helpers.rocks import make_major_rock
from tests.helpers.rowless import forget_row

ROOT = pathlib.Path(__file__).resolve().parents[2]

#: (name, call(a, b), the refusal's answer, the answer for the stock pair).
QUERIES = (
    ("can_detect", lambda a, b: sd.can_detect(a, b), False, True),
    ("in_reach", lambda a, b: sd.in_reach(a, b), False, True),
    ("jammed", lambda a, b: sd.jammed(a, b), False, True),
    ("concealment_at", lambda a, b: sd.concealment_at(b), 0.0, 0.125),
    ("effective_sensor_range", lambda a, b: sd.effective_sensor_range(b),
     0.0, 2000.0),
    ("is_hidden_by_cloak", lambda a, b: sd.is_hidden_by_cloak(b), False,
     True),
    ("blocked", lambda a, b: occ.blocked(a, b), False, True),
)
_IDS = [q[0] for q in QUERIES]


@pytest.fixture(autouse=True)
def _fresh():
    nc.reset()
    sd.reset_concealment_state()
    occ.reset()
    nc.configure({})
    sd.reset_counts()
    yield
    nc.reset()
    sd.reset_counts()


def _ship(pSet, name, x):
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    ship.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(ship, name)
    return ship


def _pair():
    s = App.SetClass_Create()
    return s, _ship(s, "a", 0.0), _ship(s, "b", 100.0)


def _scene(query):
    """A pair for which `query` answers its non-refusal value (the last
    column of QUERIES): every refusal below has this positive twin."""
    from engine.appc.subsystems import CloakingSubsystem
    from tests.helpers.sensor_scene import jam_nebula, set_local_density
    s, a, b = _pair()
    if query == "jammed":
        jam_nebula(s, b)
    elif query == "concealment_at":
        set_local_density(b, 0.125)
    elif query == "is_hidden_by_cloak":
        b.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
        b.GetCloakingSubsystem().InstantCloak()
    elif query == "blocked":
        make_major_rock(s, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
    return s, a, b


def _arm(query, a, b):
    """What a scene set per HANDLE needs again after a forget_row."""
    from tests.helpers.sensor_scene import set_local_density
    if query == "concealment_at" and _h.handle_of(b) is not None:
        set_local_density(b, 0.125)


def _recording():
    return bv.recording("sensor")


def _hold(got, want):
    """Hold the C answers `got` (a list) to this test's case of
    tests/fixtures/sensor_vectors.json.gz; `want()` (the frozen oracle's
    answers to the same questions) only at record time."""
    bv.answers("sensor", bv.case_name(), got,
               want() if _recording() else None)


def _raised(call):
    """``(type name, message)`` of what `call` raised."""
    try:
        call()
    except Exception as e:  # noqa: BLE001  the exception IS the answer
        return (type(e).__name__, str(e))
    raise AssertionError("no exception")


def _only(key, n=1):
    return {k: (n if k == key else 0)
            for k in ("native", "python_rowless", "refused")}


# ── the counts ──────────────────────────────────────────────────────────────

def test_counts_shape_and_reset():
    assert sd.counts() == _only("native", 0)
    _s, a, b = _pair()
    sd.can_detect(a, b)
    assert sd.counts() == _only("native")
    sd.reset_counts()
    assert sd.counts() == _only("native", 0)


@pytest.mark.parametrize("name,call,_refusal,answer", QUERIES, ids=_IDS)
def test_a_registered_pair_is_native(name, call, _refusal, answer):
    _s, a, b = _scene(name)
    sd.reset_counts()
    assert call(a, b) == answer
    assert sd.counts() == _only("native")


def test_native_combat_counts_read_the_same_counters():
    """native_combat.counts() / reset() are these counts under their old
    keys (the scene audit and the differentials read them)."""
    _s, a, b = _pair()
    for _name, call, _r, _a in QUERIES:
        call(a, b)
    a.GetSensorSubsystem().SetProperty(_PlainProperty())
    sd.effective_sensor_range(a)
    c = nc.counts()
    assert (c["native_calls"], c["fallbacks"]) == (7, 1)
    nc.reset()
    assert sd.counts() == _only("native", 0)


# ── row-less: a counted refusal (b3's pin for plan Task 20's exit test) ─────

@pytest.mark.parametrize("name,call,refusal,answer", QUERIES, ids=_IDS)
def test_a_forgotten_row_is_a_counted_refusal(name, call, refusal, answer):
    """row-less via forget_rows (3e Task 6): the same scene that answered
    natively is refused once the target's row is gone -- never a Python
    rule's answer."""
    _s, a, b = _scene(name)
    assert call(a, b) == answer                 # the positive twin
    forget_row(b)
    _arm(name, a, b)
    sd.reset_counts()
    got = call(a, b)
    assert got == refusal and type(got) is type(refusal)
    assert sd.counts() == _only("python_rowless")


_PAIR_QUERIES = [q for q in QUERIES
                 if q[0] in ("can_detect", "in_reach", "jammed", "blocked")]


@pytest.mark.parametrize("name,call,refusal,answer", _PAIR_QUERIES,
                         ids=[q[0] for q in _PAIR_QUERIES])
def test_a_forgotten_observer_is_a_counted_refusal(name, call, refusal,
                                                   answer):
    _s, a, b = _scene(name)
    assert call(a, b) == answer
    forget_row(a)
    sd.reset_counts()
    assert call(a, b) is refusal
    assert sd.counts() == _only("python_rowless")


@pytest.mark.parametrize("stand_in", (None, object(), 7, "ship"),
                         ids=("None", "object", "int", "str"))
@pytest.mark.parametrize("name,call,refusal,_answer", QUERIES, ids=_IDS)
def test_a_non_object_is_a_counted_refusal(name, call, refusal, _answer,
                                           stand_in):
    _s, a, _b = _pair()
    sd.reset_counts()
    got = call(a, stand_in)
    assert got == refusal and type(got) is type(refusal)
    assert sd.counts() == _only("python_rowless")


def test_a_torpedo_is_a_counted_refusal():
    """A Torpedo carries a Torpedo-kind handle, not an Object row: routed by
    TYPE, it is refused in either role. (No stock query asks about one:
    20k-a's measurement.)"""
    from engine.appc import projectiles
    from engine.appc.projectiles import Torpedo
    s, a, _b = _pair()
    torp = Torpedo()
    s.AddObjectToSet(torp, "torp")
    try:
        sd.reset_counts()
        assert sd.can_detect(a, torp) is False
        assert sd.can_detect(torp, a) is False
        assert sd.effective_sensor_range(torp) == 0.0
        assert sd.concealment_at(torp) == 0.0
        assert sd.counts() == _only("python_rowless", 4)
    finally:
        projectiles.expire(torp)


# ── the kernel's refusal ────────────────────────────────────────────────────

class _PlainProperty:
    """A property the mirror cannot name (not a TGModelProperty): the
    sensor's `_property` reads -2, so a query reaching its max condition is
    one the kernel cannot answer."""

    def GetMaxCondition(self):
        return 100.0


def test_a_kernel_refusal_counts_refused_and_answers_nothing():
    _s, a, b = _pair()
    assert sd.effective_sensor_range(a) == 2000.0      # the positive twins
    assert sd.can_detect(a, b) is True
    assert sd.in_reach(a, b) is True
    a.GetSensorSubsystem().SetProperty(_PlainProperty())
    sd.reset_counts()
    assert sd.effective_sensor_range(a) == 0.0
    assert sd.counts() == _only("refused")
    assert sd.can_detect(a, b) is False
    assert sd.in_reach(a, b) is False
    assert sd.counts() == _only("refused", 3)


def test_a_kernel_refusal_is_logged_once_per_reason(monkeypatch):
    from engine import dev_mode
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    dev_mode.reset_swallowed()
    _s, a, b = _pair()
    a.GetSensorSubsystem().SetProperty(_PlainProperty())
    sd.effective_sensor_range(a)
    sd.effective_sensor_range(a)
    sd.can_detect(a, b)
    logged = dev_mode.swallowed_counts()
    by_query = {}
    for (context, exc_type), n in logged.items():
        assert exc_type == "ValueError", (context, exc_type)
        assert " refused: " in context and "_property" in context, context
        by_query[context.split(" ")[0]] = n
    assert by_query == {"sensor_queries.effective_sensor_range": 2,
                        "sensor_queries.can_detect": 1}
    dev_mode.reset_swallowed()


@pytest.mark.parametrize("bad,error", ((float("nan"), ValueError),
                                       (float("inf"), OverflowError)),
                         ids=("nan", "inf"))
def test_non_finite_nebula_noise_raises_as_the_python_did(bad, error):
    """Not a refusal: Python's math.floor raised on a non-finite value in
    the noise (ruling R5), and so does the entry, with the same type and
    message as the frozen oracle (recorded)."""
    s, a, b = _pair()
    neb = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    neb.SetupDamage(0.0, 0.0)
    neb.AddNebulaSphere(100.0, 0.0, 0.0, 200.0)
    neb.SetFbmDials(bad, 3.0, 0.0)
    s.AddObjectToSet(neb, "neb")
    want_raised = (_raised(lambda: oracle.concealment_at(b))
                   if _recording() else None)
    with pytest.raises(error) as got_raised:
        sd.concealment_at(b)
    raised = (type(got_raised.value).__name__, str(got_raised.value))
    with pytest.raises(error):
        sd.can_detect(a, b)
    neb.SetFbmDials(0.02, 3.0, 0.0)                 # finite again: answered
    got = sd.concealment_at(b)
    assert got > 0.0
    _hold([raised, got], lambda: [want_raised, oracle.concealment_at(b)])


# ── can_detect's optional arguments ─────────────────────────────────────────

def test_the_optional_arguments_are_keyword_only():
    _s, a, b = _pair()
    for args in ((a, b, False), (a, b, None, True), (a,)):
        with pytest.raises(TypeError):
            sd.can_detect(*args)
    with pytest.raises(TypeError):
        sd.can_detect(a, b, range_gu=1.0)
    with pytest.raises(TypeError):
        sd.can_detect(a, b, target=b)
    assert sd.can_detect(observer=a, target=b) is True
    assert sd.counts() == _only("native")           # the refused calls: none


@pytest.mark.parametrize("dist", (0, 1, True, False, 3999999, 4000000,
                                  4000001, 10 ** 400, -(10 ** 400), 4.0e6,
                                  4000000.5, float("nan")),
                         ids=repr)
def test_dist_sq_compares_as_python_compares(dist):
    """An int (a bool) is compared with r*r exactly as Python compares an
    int with a float; the frozen oracle is the reference."""
    _s, a, b = _pair()
    b.SetTranslateXYZ(1.0e7, 0.0, 0.0)          # only dist_sq_gu can say yes
    r = sd.effective_sensor_range(a)
    want = bool(dist <= r * r)
    sd.reset_counts()
    got = sd.can_detect(a, b, dist_sq_gu=dist)
    assert got is want
    assert sd.counts() == _only("native")
    _hold([got], lambda: [oracle.can_detect(a, b, dist_sq_gu=dist)])


def test_an_int_no_double_holds_is_not_rounded_onto_the_range():
    """r*r is a double D and the int is D + 1, which rounds to D: a
    conversion to the nearest double would answer True."""
    _s, a, b = _pair()
    b.SetTranslateXYZ(1.0e12, 0.0, 0.0)
    sensors = a.GetSensorSubsystem()
    for base in (94906266.0, 94906267.0, 94906268.0, 94906270.0):
        sensors.SetBaseSensorRange(base)
        r = sd.effective_sensor_range(a)
        n = int(r * r) + 1
        if float(n) == r * r:
            break
    else:
        pytest.fail("no range whose square has an unrepresentable successor")
    assert (n <= r * r) is False
    assert sd.can_detect(a, b, dist_sq_gu=n - 1) is True     # the twin
    got = sd.can_detect(a, b, dist_sq_gu=n)
    assert got is False
    _hold([got], lambda: [oracle.can_detect(a, b, dist_sq_gu=n)])


@pytest.mark.parametrize("conceal", (0, 1, True, False, 0.1, 0.27, 0.5))
def test_concealment_argument_matches_the_oracle(conceal):
    _s, a, b = _pair()
    want = []
    if _recording():
        want.append(oracle.can_detect(a, b, concealment=conceal))
        oracle.reset()
    got = [sd.can_detect(a, b, concealment=conceal)]
    b.SetTranslateXYZ(1900.0, 0.0, 0.0)             # the range scaling bites
    if _recording():
        want.append(oracle.can_detect(a, b, concealment=conceal))
    sd.reset_concealment_state()
    got.append(sd.can_detect(a, b, concealment=conceal))
    _hold(got, lambda: want)


# ── the latch names ─────────────────────────────────────────────────────────

def test_latch_names_are_the_kernels_latch():
    _s, a, b = _pair()
    assert sd._latched(a, b) is False
    sd._set_latched(a, b, True)
    assert sd._latched(a, b) is True
    assert _h.sensor_kernel_latched(nc._h.handle_of(a), nc._h.handle_of(b)) is True
    assert sd._latched(b, a) is False
    sd.reset_concealment_state()
    assert sd._latched(a, b) is False


def test_a_rowless_pair_has_no_latch():
    _s, a, _b = _pair()
    plain = object()
    sd.reset_counts()
    sd._set_latched(a, plain, True)
    assert sd.counts() == _only("python_rowless")
    assert sd._latched(a, plain) is False
    assert sd._latched(plain, a) is False
    assert sd.counts() == _only("python_rowless")   # a read counts nothing


# ── the clocks ──────────────────────────────────────────────────────────────

def test_the_two_clocks_are_read_from_app_at_each_call(monkeypatch):
    """drift: App.g_kTimerManager.GetGameTime by getattr (the shim's
    manager has none: 0.0, a documented latent bug the rule keeps);
    occlusion: App.g_kUtopiaModule.GetGameTime()."""
    App.g_kTimerManager._time = 0.0
    App.g_kTimerManager.tick(42.5)
    assert _h.sensor_clocks() == (0.0, 42.5)
    monkeypatch.setattr(type(App.g_kTimerManager), "GetGameTime",
                        lambda self: 7, raising=False)
    assert _h.sensor_clocks() == (7.0, 42.5)
    monkeypatch.setattr(App.g_kUtopiaModule, "GetGameTime", lambda: 9.25)
    assert _h.sensor_clocks() == (7.0, 9.25)


def test_a_clock_that_raises_reads_zero_and_an_interrupt_propagates(
        monkeypatch):
    _s, a, b = _pair()

    def boom():
        raise RuntimeError("no clock")
    monkeypatch.setattr(App.g_kUtopiaModule, "GetGameTime", boom)
    assert _h.sensor_clocks() == (0.0, 0.0)
    assert sd.can_detect(a, b) is True

    def interrupt():
        raise KeyboardInterrupt
    monkeypatch.setattr(App.g_kUtopiaModule, "GetGameTime", interrupt)
    sd.reset_counts()
    with pytest.raises(KeyboardInterrupt):
        sd.can_detect(a, b)
    assert sd.counts() == _only("native", 0)        # the kernel never ran


# ── main thread only, the thread FIRST (Ruling CPA-48 N-3) ──────────────────

@contextlib.contextmanager
def _off_main(monkeypatch):
    """Inside: every thread is off the main one, this one included
    (tests/unit/test_ab2_task12_offmain.py)."""
    with monkeypatch.context() as mp:
        main_thread.name_main(mp, threading.get_ident() + 1)
        yield


#: entry -> (arguments no conversion accepts, good arguments).
def _entries(a, b):
    junk = object()
    return {
        "sensor_can_detect": ((junk,), (a, b)),
        "sensor_in_reach": ((junk,), (a, b)),
        "sensor_jammed": ((junk,), (a, b)),
        "sensor_blocked": ((junk,), (a, b)),
        "sensor_concealment_at": ((), (b,)),
        "sensor_effective_sensor_range": ((), (a,)),
        "sensor_is_hidden_by_cloak": ((), (b,)),
        "sensor_begin_tick": (("x",), (3.0,)),
        "sensor_occ_reset": ((), ()),
        "sensor_reset_concealment_state": ((), ()),
        "sensor_reset_counts": ((), ()),
        "sensor_set_latched": ((junk,), (a, b, False)),
    }


@pytest.mark.parametrize("name", sorted(_entries(None, None)))
def test_the_entries_are_main_thread_only_the_thread_first(monkeypatch, name):
    _s, a, b = _pair()
    make_major_rock(_s, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
    sd._set_latched(a, b, True)
    occ.begin_tick(1.0)
    assert occ.blocked(a, b) is True                # the caches hold a pair
    bad, good = _entries(a, b)[name]

    def state():
        return (sd.counts(), sd._latched(a, b), _h.sensor_occ_state())
    before = state()
    with _off_main(monkeypatch):
        for args in (bad, good):
            with pytest.raises(RuntimeError) as e:
                getattr(_h, name)(*args)
            assert str(e.value).startswith(name + ":"), e.value
    assert state() == before                        # nothing written
    getattr(_h, name)(*good)                        # main again: works


def test_every_public_writer_is_in_the_off_main_list():
    """A sensor_* raw entry added later must be listed above or be one of
    the reads named here."""
    reads = {"sensor_latched", "sensor_counts", "sensor_refusal_totals",
             "sensor_clocks"}
    src = (ROOT / "native/src/host/sensor_queries.cc").read_text()
    rows = set(re.findall(r'\{"(sensor_\w+)", cxx_errors::meth<', src))
    assert rows and rows == set(_entries(None, None)) | reads


# The C bodies a native caller uses (sensor_queries.h) write the same state
# as the entries: the counts, the kernel's own counters and, on a refusal,
# the swallow log's once-per-reason table (Ruling CPA-53).

#: The header's functions that write nothing (the clocks and the memo flag
#: only read Python; install runs at module creation).
_C_READS = {"install", "drift_now", "occ_now", "memo_active"}


def _c_bodies():
    """{name: body text} of every `int name(...)` the header declares,
    the named reads apart."""
    header = (ROOT / "native/src/host/sensor_queries.h").read_text()
    src = (ROOT / "native/src/host/sensor_queries.cc").read_text()
    declared = set(re.findall(r"^int (\w+)\(", header, re.M))
    assert _C_READS < declared
    out = {}
    for name in sorted(declared - _C_READS):
        m = re.search(r"^int %s\([^)]*\) \{\n(.*?)^\}" % name, src,
                      re.M | re.S)
        assert m, name
        out[name] = m.group(1)
    return out


def test_every_c_body_checks_the_thread_first():
    """The thread FIRST: before a clock is read, a row resolved or anything
    counted. Only the caller's own out-parameter may be set before it."""
    bodies = _c_bodies()
    assert {"can_detect_rows", "concealment_at_row",
            "is_hidden_by_cloak_row"} <= set(bodies)
    for name in sorted(bodies):
        statements = [ln.strip() for ln in bodies[name].splitlines()
                      if ln.strip() and not ln.strip().startswith("//")]
        while re.fullmatch(r"\*\w+ = [\w.]+;", statements[0]):
            statements.pop(0)
        assert re.match(r'if \(main_only\("sensor_\w+"\) < 0\) return -1;',
                        statements[0]), (name, statements[0])


def test_no_native_caller_counts_a_sensor_query_itself():
    """The counts are written in sensor_queries.cc only, behind its thread
    check: a caller that bumped them inline would write them off the main
    thread (the AI gate's row-less branch did)."""
    found = []
    scanned = 0
    for path in (ROOT / "native/src").rglob("*"):
        if path.suffix not in (".cc", ".h") or path.name.startswith(
                "sensor_queries."):
            continue
        scanned += 1
        for n, line in enumerate(path.read_text(errors="replace")
                                 .splitlines(), 1):
            if re.search(r"\b(sensor_queries|sq)::(counts|totals)\(", line):
                found.append("%s:%d" % (path.relative_to(ROOT), n))
    assert scanned > 100
    assert found == []


@pytest.mark.parametrize("target", ["with_a_row", "rowless"])
def test_the_hidden_step_off_main_is_refused_first(monkeypatch, target):
    """subsystems_hidden checks the thread FIRST (Ruling CPA-53): off the
    main thread it refuses before its target is looked at, so neither the
    sensor queries (is_hidden_by_cloak_row and, behind it,
    concealment_at_row) nor the counted Python fallback of a target with no
    row (hidden_target_row) counts anything. The positive twin answers on
    the main thread."""
    _s, _a, b = _pair()
    if target == "rowless":
        forget_row(b)

    def state():
        return (sd.counts(), _h.sensor_refusal_totals(),
                _h.sensor_query_counts(), _h.fire_native_counts(),
                _h.fire_fallback_counts())
    before = state()
    with _off_main(monkeypatch):
        for entry in (_h.combat_subsystems_hidden,
                      _h.combat_subsystems_hidden_native):
            with pytest.raises(RuntimeError) as e:
                entry(b)
            assert str(e.value).startswith("combat_subsystems_hidden:"), e.value
    assert state() == before                        # nothing counted
    assert _h.combat_subsystems_hidden(b) is False  # main again: answered
    if target == "rowless":
        assert _h.fire_fallback_counts()["hidden_target_row"] == \
            before[4]["hidden_target_row"] + 1
        assert sd.counts() == _only("python_rowless", 2)
    else:
        assert sd.counts() == _only("native", 2)    # the cloak and the nebula
    assert state() != before


# ── readers of the counts ───────────────────────────────────────────────────

def test_reset_mission_state_resets_counts():
    _s, a, b = _pair()
    sd.can_detect(a, b)
    from engine import host_loop
    host_loop.reset_mission_state()
    assert sd.counts()["native"] == 0


def test_native_combat_reset_zeroes_the_counts():
    """The counts are C: reset() zeroes them (counts() reads them so). (The
    available() gate this pinned past is gone, T20 slice 20-Z.)"""
    _s, a, b = _pair()
    sd.can_detect(a, b)
    assert nc.counts()["native_calls"] == 1
    nc.reset()
    assert sd.counts() == _only("native", 0)


def test_profiler_line():
    from engine.core import frame_profiler
    _s, a, _b = _pair()
    sd.reset_counts()
    sd.concealment_at(None)
    sd.effective_sensor_range(a)
    assert frame_profiler._sensor_queries_lines() == [
        "  sensor queries: native 1, python rowless 1, refused 0"]


# ── no Python copy of the rule ──────────────────────────────────────────────

_PY_RULE = re.compile(
    r"_py_(can_detect|concealment_at|is_hidden_by_cloak|in_reach|jammed"
    r"|blocked|effective_sensor_range|latched|set_latched)\b")


def test_no_python_sensor_rule_is_named_in_the_engine_or_native_code():
    """The deleted `_py_*` rules must not be called from anywhere: a call
    site left behind would raise AttributeError inside a gate's `except
    Exception` and read "detectable". The frozen oracle
    (tests/helpers/oracle_sensor_*.py) is the only copy."""
    found = []
    scanned = 0
    for base, pattern in (("engine", "*.py"), ("native/src", "*.cc"),
                          ("native/src", "*.h"), ("tools", "*.py")):
        for path in (ROOT / base).rglob(pattern):
            scanned += 1
            for n, line in enumerate(path.read_text(errors="replace")
                                     .splitlines(), 1):
                if _PY_RULE.search(line):
                    found.append("%s:%d" % (path.relative_to(ROOT), n))
    assert scanned > 500
    assert found == []
    for name in ("_broken", "_walking_probes", "_COUNTS", "_nc", "_answers"):
        assert not hasattr(sd, name), name
    for name in ("_pair_cache", "_rock_cache", "_COUNTS", "native_combat"):
        assert not hasattr(occ, name), name
