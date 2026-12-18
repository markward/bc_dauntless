"""The combat effect drain in C (native App layer Stage 9+10 Task D4; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2 D4,
§15 items 2 and 7).

The drain's order, nesting, hold, epoch, gone rule and errors are R8's
contract (tests/unit/test_effect_drain_vectors.py). This file pins what R8
cannot see:

* QUIET: the drain itself runs no Python. ``deferring``, ``flush``,
  ``boundary``, ``session_ended``, ``reset`` and ``counts`` are C functions
  bound into ``effect_queue``; a flush enters no Python frame but the
  deliveries' own (no ``_drain`` / ``_resolve`` / ``_subject_gone``, no
  ``ShipSubsystem._owning_ship`` for a subsystem's gone rule), and an empty
  boundary enters none at all.
* THE DELIVERY CONTEXT: each delivery runs under the ``"delivery"`` native
  context (``effect_queue._drain`` was a Stage 4 exit DRIVER, so its
  deliveries join the ``("<native>", "delivery")`` driver), and nothing
  else in the drain does.
* ``_DELIVER[kind]`` is read at delivery time (R8 replaces the module
  global for its run).
* THE GONE RULE reads the Object row's ``obj_deleted`` and, for any object
  the row does not say is deleted, ``__dict__["_deleted"]`` (A+B review
  carry: a row made after the mark).
* ``_PyQueue`` is gone (configure-first: the queue binding always exists).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import sys

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(_h is None, reason="native module not built")

from engine.appc import effect_queue as eq  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers.row_read import get as get_row  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    yield
    nc.reset()


def _ship(name="S"):
    from tests.helpers.sdk_ai_world import _equipped_ship
    ship = _equipped_ship(0.0, 0.0)
    ship.SetName(name)
    return ship


def _stub_table(monkeypatch, log):
    """`_DELIVER` replaced for the test: each delivery records (kind name,
    native context, first operand)."""
    table = list(eq._DELIVER)
    for k, name in enumerate(eq.KIND_NAMES):
        def stub(*ops, _name=name):
            log.append((_name, _h.native_context(), ops[0] if ops else None))
        table[k] = stub
    monkeypatch.setattr(eq, "_DELIVER", tuple(table))
    return table


def _stub_all(monkeypatch, log):
    """Every delivery, native bodies included (C runtime phase 2 Task 10:
    the subsystem family's are C), records (kind name, native context,
    first operand) instead of running: the drain's TEST-ONLY stub."""
    from tests.helpers.hit_present_spy import stub_every_delivery

    def stub(k, ops):
        log.append((eq.KIND_NAMES[k], _h.native_context(),
                    ops[0] if ops else None))
    stub_every_delivery(monkeypatch, stub)


# ── The API is C ─────────────────────────────────────────────────────────────

def test_the_drain_api_is_c_functions():
    for name in ("deferring", "flush", "boundary", "session_ended", "reset",
                 "counts"):
        assert type(getattr(eq, name)).__name__ == \
            "builtin_function_or_method", name


def test_the_python_drain_and_its_state_are_gone():
    for name in ("_drain", "_resolve", "_subject_gone", "_PyQueue", "_q",
                 "_depth", "_sessions", "_draining", "_boundary", "_held",
                 "_errors", "_epoch", "_counts", "_close", "_end_session"):
        assert not hasattr(eq, name), name


def test_the_state_reads_back():
    """The drain's state, read back for tests (effect_drain_state)."""
    st = _h.effect_drain_state()
    assert st == {"depth": 0, "sessions": 0, "draining": False,
                  "boundary": True, "epoch": st["epoch"], "held": 0,
                  "errors": 0}
    with eq.scope():
        inner = _h.effect_drain_state()
        assert inner["depth"] == 1 and eq.deferring()
        with eq.session():          # something defers: opens nothing
            assert _h.effect_drain_state()["sessions"] == 0
    with eq.session():
        assert _h.effect_drain_state()["sessions"] == 1
    eq.reset()
    assert _h.effect_drain_state()["epoch"] == st["epoch"] + 1


# ── The delivery context ────────────────────────────────────────────────────

def test_each_delivery_runs_under_the_delivery_context(monkeypatch):
    log = []
    _stub_all(monkeypatch, log)
    ship = _ship()
    _h.combat_effect_post(eq.FIRE_SOUND, ship)
    _h.combat_effect_post(eq.SPLASH, ship)
    _h.combat_effect_post(eq.COND_WATCH, ship.GetSensorSubsystem(),
                          0, 1.0, 0.5)
    assert _h.native_context() is None
    eq.boundary()
    assert [(n, c) for n, c, _ in log] == [
        ("FIRE_SOUND", "delivery"), ("SPLASH", "delivery"),
        ("COND_WATCH", "delivery")]
    assert _h.native_context() is None


# The kinds `_DELIVER` still delivers are the nebula tracker's (NEB_*) and
# the radiation driver's RAD_ENV (every other kind has a native body since C
# runtime phase 2 Tasks 10-12), delivered on any flush: the table tests use
# them.

def test_a_raising_delivery_leaves_the_context(monkeypatch):
    def boom(*ops):
        raise KeyError("x")
    table = list(eq._DELIVER)
    table[eq.NEB_RESTORE] = boom
    monkeypatch.setattr(eq, "_DELIVER", tuple(table))
    monkeypatch.setattr(eq, "_strict", lambda: True)
    _h.combat_effect_post(eq.NEB_RESTORE, _ship())
    with pytest.raises(KeyError):
        eq.boundary()
    assert _h.native_context() is None
    assert eq.counts()["failed"] == 1


def test_the_table_is_read_at_delivery_time(monkeypatch):
    """A `_DELIVER` replaced after the entry was queued is the one used,
    and one replaced BY a delivery serves the rest of the batch."""
    log = []
    ship = _ship()
    _h.combat_effect_post(eq.NEB_RESTORE, ship)
    _h.combat_effect_post(eq.RAD_ENV, ship, 0.0, 0.0)
    table = list(eq._DELIVER)

    def first(*ops):
        log.append("first")
        swapped = list(table)
        swapped[eq.RAD_ENV] = lambda *o: log.append("swapped")
        monkeypatch.setattr(eq, "_DELIVER", tuple(swapped))
    table[eq.NEB_RESTORE] = first
    table[eq.RAD_ENV] = lambda *o: log.append("original")
    monkeypatch.setattr(eq, "_DELIVER", tuple(table))
    eq.boundary()
    assert log == ["first", "swapped"]


# ── Quiet ────────────────────────────────────────────────────────────────────

def _python_calls(fn):
    """The Python frames `fn()` enters (code names), in order."""
    seen = []

    def prof(frame, event, _arg):
        if event == "call":
            seen.append(frame.f_code.co_name)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


def test_an_empty_boundary_runs_no_python():
    assert _python_calls(eq.boundary) == []
    assert _python_calls(eq.flush) == []
    assert _python_calls(eq.session_ended) == []


def test_a_flush_enters_only_the_deliveries(monkeypatch):
    """Weapon, stage, damage and cloak kinds, Python's and a kernel's, a
    subsystem's gone rule among them: the only Python frames a flush enters
    are the deliveries'."""
    log = []
    _stub_all(monkeypatch, log)
    ship = _ship()
    shields = ship.GetShieldSubsystem()
    _h.combat_effect_post(eq.FIRE_SOUND, ship)
    _h.combat_effect_post(eq.SHIELD_CROSS, shields, 2, 0.25, 0.0)
    _h.combat_effect_post(eq.COND_WATCH, ship.GetSensorSubsystem(),
                          0, 1.0, 0.5)
    _h.combat_effect_post(eq.CLOAK_BEGIN, shields)
    _h.combat_effect_post(eq.RAD_ENV, ship, 0.5, 2.0)
    _h.combat_effect_post_typed(eq.SPLASH, "R", handle_of(ship))
    calls = _python_calls(eq.boundary)
    assert calls == ["stub"] * 6
    assert [n for n, _, _ in log] == [
        "FIRE_SOUND", "SHIELD_CROSS", "COND_WATCH", "CLOAK_BEGIN", "RAD_ENV",
        "SPLASH"]
    assert log[-1][2] is ship


# ── The gone rule: the row flag and the dict ────────────────────────────────

def test_the_row_flag_alone_skips_a_damage_entry(monkeypatch):
    log = []
    _stub_all(monkeypatch, log)     # FIRE_SOUND's body is native (Task 11)
    ship = _ship()
    h = handle_of(ship)
    obj_members.put(ship, obj_deleted=1)
    assert "_deleted" not in ship.__dict__
    _h.combat_effect_post(eq.SPLASH, ship)
    _h.combat_effect_post(eq.SUBSYS_EVENT, ship.GetSensorSubsystem(), 1)
    _h.combat_effect_post(eq.FIRE_SOUND, ship)
    eq.boundary()
    assert [n for n, _, _ in log] == ["FIRE_SOUND"]
    assert eq.counts()["skipped_gone"] == 2


def test_a_parked_mark_carries_into_the_next_row(monkeypatch):
    """An ObjectClass marked while row-less keeps the mark in its parked
    record (C runtime phase 2 Task 8, objects_native.h), and the row it is
    given next holds it: gone (the old dict-key fallback's case)."""
    from tests.helpers.rowless import forget_row
    log = []
    _stub_table(monkeypatch, log)
    ship = _ship()
    forget_row(ship)
    _h.object_mark_deleted(ship)
    nc.register(ship, "Object")
    assert get_row(handle_of(ship), "obj_deleted") == 1
    assert "_deleted" not in ship.__dict__
    _h.combat_effect_post(eq.SPLASH, ship)
    # subsystem subject
    _h.combat_effect_post(eq.REPAIR_ADD, ship.GetSensorSubsystem())
    # the nebula kinds are never skipped
    _h.combat_effect_post(eq.NEB_ENV, ship, ship)
    eq.boundary()
    assert [n for n, _, _ in log] == ["NEB_ENV"]
    assert eq.counts()["skipped_gone"] == 2


def test_a_subject_with_no_owning_ship_reader_is_never_gone(monkeypatch):
    """A subsystem-subject kind whose subject's type has no
    `_owning_ship` (the old duck-typed rule): its ship is None, never
    gone."""
    log = []
    _stub_all(monkeypatch, log)

    class Bare:
        pass
    bare = Bare()
    bare._deleted = True
    _h.combat_effect_post(eq.SUBSYS_EVENT, bare, 1)
    eq.boundary()
    assert [n for n, _, _ in log] == ["SUBSYS_EVENT"]


# ── D5's seam: a native body per kind ────────────────────────────────────────

def test_a_native_body_replaces_the_table_for_its_kind(monkeypatch):
    """A kind with a native body attached (effect_drain.h set_native_body;
    D5 attaches HIT_PRESENT's) is delivered by it, under "delivery", never
    through `_DELIVER`; the other kinds are untouched, and detaching
    restores the table. Here the TEST-ONLY body (effect_drain_set_test_body)
    records its calls, on a kind the table still delivers (NEB_RESTORE)."""
    log = []
    _stub_table(monkeypatch, log)
    ship = _ship("S")
    _h.effect_drain_set_test_body(eq.NEB_RESTORE)
    try:
        _h.combat_effect_post(eq.RAD_ENV, ship, 0.0, 0.0)
        _h.combat_effect_post(eq.NEB_RESTORE, ship)
        _h.combat_effect_post(eq.RAD_ENV, ship, 1.0, 0.0)
        eq.boundary()
        assert [n for n, _, _ in log] == ["RAD_ENV", "RAD_ENV"]
        assert _h.effect_drain_test_body_calls() == [
            (eq.NEB_RESTORE, ship, "delivery")]
    finally:
        _h.effect_drain_set_test_body()
    assert _h.effect_drain_test_body_calls() is None
    _h.combat_effect_post(eq.NEB_RESTORE, ship)
    eq.boundary()
    assert [n for n, _, _ in log] == ["RAD_ENV", "RAD_ENV", "NEB_RESTORE"]


def test_a_native_body_keeps_its_kinds_hold_and_gone_rule(monkeypatch):
    """A held kind's native body (SPLASH: C since C runtime phase 2 Task 12;
    here the TEST-ONLY body standing in for it) is held across a
    non-boundary flush, delivered at the boundary, and an entry whose ship
    is gone is skipped, counted, as through `_DELIVER`; detaching puts the
    production body back (never the table)."""
    ship, gone = _ship("S"), _ship("G")
    _h.object_mark_deleted(gone)
    _h.effect_drain_set_test_body(eq.SPLASH)
    try:
        _h.combat_effect_post(eq.SPLASH, ship)
        _h.combat_effect_post(eq.SPLASH, gone)
        eq.session_ended()                  # a non-boundary flush: held
        assert _h.effect_drain_test_body_calls() == []
        eq.boundary()
        assert _h.effect_drain_test_body_calls() == [
            (eq.SPLASH, ship, "delivery")]
        assert eq.counts() == {"delivered": 1, "skipped_gone": 1,
                               "failed": 0, "damage": 1}
    finally:
        _h.effect_drain_set_test_body()
    # The production body calls the death splash as C: seen through the
    # death bodies' seam (Task 12 fix round 1).
    seen = []
    _h._test_death_spy(lambda kind, *a: seen.append(a)
                       if kind == "splash" else NotImplemented)
    try:
        _h.combat_effect_post(eq.SPLASH, ship)
        eq.boundary()
    finally:
        _h._test_death_spy(None)
    assert seen == [(ship,)]                # the production body is back


def _subsystem_chains():
    """Representative subsystem subjects for the owning-ship walk: a
    top-level system, its child and grandchild, an orphan, a chain one hop
    longer than the walk's bound, and a parent cycle."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    ship = ShipClass()
    system = PhaserSystem("Phasers")
    ship._attach_subsystem(system)
    bank = PhaserBank("Bank")
    system.AddChildSubsystem(bank)
    pod = ShipSubsystem("Pod")
    bank.AddChildSubsystem(pod)
    orphan = PhaserBank("Orphan")
    deep = [ShipSubsystem("D%d" % i) for i in range(17)]
    ship._attach_subsystem(deep[0])
    for up, down in zip(deep, deep[1:]):
        up.AddChildSubsystem(down)
    a, b = ShipSubsystem("A"), ShipSubsystem("B")
    a.AddChildSubsystem(b)
    b.AddChildSubsystem(a)
    return {"system": system, "child": bank, "grandchild": pod,
            "orphan": orphan, "last_in_bound": deep[15],
            "past_bound": deep[16], "cycle": a}, ship


def test_the_owning_ship_port_agrees_with_the_live_method():
    """D4 review Info 4: the gone rule's C walk is a PORT of the live
    ShipSubsystem._owning_ship (subsystems.py), which other callers still
    use: over representative subsystems the two answer the same ship (or
    None). A change to either must change the other."""
    subs, ship = _subsystem_chains()
    got = {name: (_h.effect_drain_test_owning_ship(s), s._owning_ship())
           for name, s in subs.items()}
    for name, (port, live) in got.items():
        assert port is live, (name, port, live)
    # Non-vacuous: both answers occur, at the bound's edge too.
    assert got["grandchild"][1] is ship and got["last_in_bound"][1] is ship
    assert got["orphan"][1] is None and got["past_bound"][1] is None
    assert got["cycle"][1] is None
