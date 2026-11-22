"""Native App layer Stage 5b, Task 2: the K1 session in C (spec docs/
superpowers/specs/2026-11-16-native-app-stage5b-fire-design.md B4, B11, B12;
plan Task 2).

native_combat's k1_system, k1_tractor_start, _k1_entry, run_k1 and _run_k1,
with effect_queue.session / session_ended around the run, are one C body
(host_bindings.cc, namespace k1session); the Python names are one-statement
forwarders. The frozen Python bodies (tests/helpers/start_firing_oracle.py)
are the reference: each scene runs once on the live engine and once with the
oracles installed (tests/helpers/fire_diff.py) and the two must leave the
same effects -- rows, ``__dict__``s, events in order, counters, both RNG
streams -- and the same effect-queue state (the C drain's sessions, depth,
draining and how far its epoch moved: ``effect_drain_state``, Stage 9+10
Task D4) and K1 depth.

The engine side must also never enter the Python the C stands in for
(``_k1_compute_enter`` / ``_exit``, ``_k1_clocks``, ``effect_queue.session``
/ ``session_ended``), while the oracle side does: so a scene proves both
that a session ran and that it ran in C.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import ast
import contextlib
import inspect
import io
import sys
import textwrap

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from engine.appc.math import TGPoint3
from engine.core import frame_profiler as fp
from tests.helpers import fire_diff, game_clock, hit_present_spy

#: The bindings this task adds (native_combat._REQUIRED_BINDINGS).
_BINDINGS = ("combat_k1_session_system", "combat_k1_session_tractor",
             "combat_k1_session_run", "combat_k1_session_entry")


def _replaced_codes() -> dict:
    """{code: name} of the Python the C session stands in for."""
    codes = {
        nc._k1_compute_enter.__code__: "_k1_compute_enter",
        nc._k1_compute_exit.__code__: "_k1_compute_exit",
        nc._k1_clocks.__code__: "_k1_clocks",
        effect_queue.session.__wrapped__.__code__: "effect_queue.session",
    }
    # The live session_ended is the C drain's since Stage 9+10 Task D4 (no
    # code object, never a Python frame); the oracle's, when installed, is.
    ended = getattr(effect_queue.session_ended, "__code__", None)
    if ended is not None:
        codes[ended] = "effect_queue.session_ended"
    return codes


def _watched(act, seen):
    """`act`, recording which replaced bodies it entered into `seen`, and
    returning ``(its result, the queue and K1 state after it)``."""
    def wrapped(w, mp):
        codes = _replaced_codes()

        def prof(frame, event, arg):
            if event == "call":
                name = codes.get(frame.f_code)
                if name is not None:
                    seen.add(name)
        epoch = _h.effect_drain_state()["epoch"]
        old = sys.getprofile()
        sys.setprofile(prof)
        try:
            out = act(w, mp)
        finally:
            sys.setprofile(old)
        st = _h.effect_drain_state()
        return (out, st["sessions"], st["depth"], st["draining"],
                st["epoch"] - epoch, _h.combat_k1_depth())
    return wrapped


def _pair(build, act, *, session=True, seed=0):
    """Run the scene on both sides; assert equal; return the engine run."""
    on_engine, on_oracle = set(), set()
    want = fire_diff.run("engine", build, _watched(act, on_engine),
                         seed=seed)
    got = fire_diff.run("oracle", build, _watched(act, on_oracle), seed=seed)
    assert got == want, fire_diff.first_difference(got, want)
    assert on_engine == set(), on_engine
    if session:
        assert {"_k1_compute_enter", "_k1_compute_exit", "_k1_clocks"} \
            <= on_oracle, on_oracle
    return want


def _world(kinds=("Galaxy", "Vorcha"), tractor_on=False):
    def build(mp):
        w = fire_diff.World(mp, kinds=kinds)
        if tractor_on:
            w.firer.GetTractorBeamSystem().TurnOn()     # off by default
        return w
    return build


def _result(run):
    """The act's own result and the state after it (labelled)."""
    outcome = run["outcome"]
    assert outcome[0] == "ok", outcome
    return outcome[1]


class _Owner:
    """A weakly referenceable owner for a queued push."""


# ── The forwarders ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["k1_system", "k1_tractor_start",
                                  "_k1_entry", "run_k1", "_run_k1"])
def test_the_python_names_are_one_statement_forwarders(name):
    tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(nc, name))))
    body = tree.body[0].body
    if isinstance(body[0], ast.Expr) and isinstance(body[0].value,
                                                    ast.Constant):
        body = body[1:]                                 # the docstring
    assert len(body) == 1, ast.dump(tree)
    call = body[0].value if isinstance(body[0], (ast.Return, ast.Expr)) \
        else None
    assert isinstance(call, ast.Call)
    assert ast.unparse(call.func).startswith("_h.combat_k1_session_")


def test_the_bindings_are_required_and_the_ship_list_helper_is_gone():
    for name in _BINDINGS:
        assert name in nc._REQUIRED_BINDINGS, name
        assert hasattr(_h, name), name
    assert not hasattr(nc, "_k1_system_ships")


# ── The differential scenes (spec §2 Task 2) ────────────────────────────────

def test_idle_system_session_matches():
    def act(w, mp):
        ph = w.firer.GetPhaserSystem()
        nc.k1_system(ph, 0.0)
        nc.k1_system(ph, 0.0)
        return nc.counts()["k1_records"]
    run = _pair(_world(), act)
    assert _result(run)[0] == ("int", 2)


def test_pending_push_and_free_are_drained_first():
    def act(w, mp):
        seen = []
        owner = _Owner()

        def push(obj, arg):
            seen.append((arg, _h.combat_k1_depth(),
                         _h.effect_drain_state()["sessions"],
                         len(nc._k1_compute)))
        nc._queue_push(owner, push, "queued", "test")
        nc.defer_free()                         # a free naming nothing
        w.firer.GetPhaserSystem().StartFiring(w.target)
        return seen, len(nc.pending_frees()), len(nc._pending_pushes)
    run = _pair(_world(), act)
    # Drained at the entry, before the session opened anything.
    assert _result(run)[0] == ([(("str", "queued"), ("int", 0), ("int", 0),
                                 ("int", 0))], ("int", 0), ("int", 0))


def test_stale_cannon_module_is_repushed():
    def act(w, mp):
        import types
        pulse = w.firer.GetPulseWeaponSystem()
        (script, real), = ws._pulse_modules.items()
        mp.setitem(ws._pulse_modules, script, types.ModuleType(script))
        pulse.StartFiring(w.target)
        fresh = ws._pulse_modules.get(script) is sys.modules.get(script)
        nc.mark_pulse_stale()
        stale = nc._pulse_stale
        pulse.StartFiring(w.target)
        return fresh, stale, nc._pulse_stale
    run = _pair(_world(kinds=("Vorcha", "Galaxy")), act)
    assert _result(run)[0] == (("bool", True), ("bool", True),
                               ("bool", False))


def test_stale_part_slots_are_resolved():
    def act(w, mp):
        ph = w.firer.GetPhaserSystem()
        ph.StartFiring(w.target)
        nc.bump_part_gen()
        before = nc._part_swept == nc._part_gen
        nc.k1_system(ph, 0.0)
        return before, nc._part_swept == nc._part_gen, len(nc._part_pending)
    run = _pair(_world(), act)
    assert _result(run)[0] == (("bool", False), ("bool", True), ("int", 0))


def test_a_kernel_cleared_target_list_is_tidied_at_the_session_start():
    """Review R-T2a: Python's k1_system read `system._target_list` (its
    _k1_system_ships) before the entry, every session; that read tidies a
    list a kernel cleared (OwnedRefList._tidy pops `_target_list_keep` /
    `_unnamed`). StartFiring(None) reaches the session with no other read
    of the list (add_target is skipped for None; the torpedoes' preamble
    passes None on, the held kinds' bail), so only that read tidies: the C
    session makes the same tidy at the same point (since C runtime phase 2
    Task 11 the list is the weapon record's member and the tidy its C
    read's, weapons_native.cc list_members)."""
    def act(w, mp):
        ph = w.firer.GetTorpedoSystem()
        ph.StartFiring(w.target)
        kept = "_target_list_keep" in ph.__dict__
        w.target.SetDead(1)
        for _ in range(5):                  # the kernel's StopFiring clear
            w.clock[0] += 0.2
            nc.k1_pump(w.ships, 0.2)
        cleared = (_h.combat_get_ids(
            handle_of(ph),
            nc._fid("_target_list")) == (),     # the record's member (Task 11)
            "_target_list_keep" in ph.__dict__)
        ph.StartFiring(None)
        return kept, cleared, "_target_list_keep" in ph.__dict__
    run = _pair(_world(), act)
    assert _result(run)[0] == (("bool", True),
                               (("bool", True), ("bool", True)),
                               ("bool", False))


# A delivered ET_WEAPON_FIRED starts a nested K1 session (the torpedoes'
# StartFiring) inside the outer session's end-of-session delivery.
_NESTED: list = []


def _nested_handler(_dest, event):
    if not _NESTED or _NESTED[-1]["done"]:
        return
    rec = _NESTED[-1]
    rec["done"] = True
    w = rec["world"]
    st = _h.effect_drain_state()
    rec["inside"] = (_h.combat_k1_depth(), st["sessions"], st["draining"],
                     st["depth"])
    w.firer.GetTorpedoSystem().StartFiring(w.target)
    st = _h.effect_drain_state()
    rec["after"] = (_h.combat_k1_depth(), st["sessions"], st["draining"],
                    len(nc._k1_compute))


def test_nested_session_from_a_delivery_matches():
    name = __name__ + "._nested_handler"

    def act(w, mp):
        rec = {"done": False, "world": w}
        _NESTED.append(rec)
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_WEAPON_FIRED, None, name)
        try:
            w.firer.GetPhaserSystem().StartFiring(w.target)
        finally:
            App.g_kEventManager.RemoveBroadcastHandler(
                App.ET_WEAPON_FIRED, None, name)
            _NESTED.remove(rec)
        return rec["done"], rec.get("inside"), rec.get("after")
    run = _pair(_world(), act)
    done, inside, after = _result(run)[0]
    assert done == ("bool", True)
    # Delivered at the outer session's end: no K1 session open, draining.
    assert inside == (("int", 0), ("int", 0), ("bool", True), ("int", 0))
    # The nested session is gone; the outer one's compute row is still
    # open (its end is delivering).
    assert after[0] == ("int", 0) and after[3] == ("int", 1)
    events = [e[0] for e in run["events"]]
    assert "ET_TORPEDO_FIRED" in events, events


def _failing_delivery(mp):
    """A FIRE_SOUND entry, posted now, whose delivery raises. The delivery
    is C (C runtime phase 2 Task 11: no `_play_fire_sfx` to patch), so the
    drain's TEST-ONLY delivery stub raises in its place for that kind."""
    def play(kind, ops):
        if kind != effect_queue.FIRE_SOUND:
            return NotImplemented
        raise KeyError("delivery " + ops[0].GetName())
    hit_present_spy.stub_every_delivery(mp, play)
    bank = ws.PhaserBank("Bad bank")
    effect_queue.post(effect_queue.FIRE_SOUND, bank)
    return bank


class _RaisingStderr(io.StringIO):
    """sys.stderr whose first write runs `hook` (a K1 no-fire's log line
    is the session body's own Python, inside the session)."""

    def __init__(self, hook):
        super().__init__()
        self.hook = hook

    def write(self, s):
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        return super().write(s)


class _Ghost:
    """A ship-like object with no mirror row: the pump's unslotted_ship."""


def _raised(fn):
    try:
        fn()
    except Exception as e:                      # noqa: BLE001 -- compared
        return ("raised", type(e).__name__, str(e),
                list(getattr(e, "__notes__", ())))
    return ("returned",)


@pytest.mark.parametrize("where", ["body", "kernel"])
def test_exception_mid_session_matches(where):
    """Review Focus 3: the body raising mid-session (its no-fire log line,
    or the kernel's compute) propagates unchanged, the session is gone
    (combat_k1_depth() 0), the session's end still delivers, and the
    delivery's own error rides on the body's as the same note."""
    def act(w, mp):
        bank = _failing_delivery(mp)
        if where == "body":
            def boom():
                raise ValueError("log line")
            mp.setattr(sys, "stderr", _RaisingStderr(boom))
            out = _raised(lambda: nc.k1_pump([_Ghost()], 0.2))
        else:
            _h.combat_gil_probe_arm(True, 0, 0.0, 1)    # throw in K1
            try:
                out = _raised(
                    lambda: w.firer.GetPhaserSystem().StartFiring(w.target))
            finally:
                _h.combat_gil_probe_arm(False, 0, 0.0, -1)
        del bank
        return out
    run = _pair(_world(), act)
    out = _result(run)[0]
    assert out[0] == ("str", "raised")
    assert out[1] == ("str", "ValueError" if where == "body"
                      else "RuntimeError")
    notes = out[3]
    assert len(notes) == 1 and "KeyError" in notes[0][1], notes
    assert "the delivery at the session's end raised" in notes[0][1]
    assert _result(run)[5] == ("int", 0)            # combat_k1_depth()


def test_reset_mid_session_matches():
    """A native_combat.reset() run by the session body (its no-fire log
    line): the queue's session is closed already, so the session's end
    delivers nothing, and the compute stack is empty. The mirror stays live
    (Stage 7a: reset() never turns it off)."""
    def act(w, mp):
        _failing_delivery(mp)
        mp.setattr(sys, "stderr", _RaisingStderr(nc.reset))
        out = _raised(lambda: nc.k1_pump([_Ghost()], 0.2))
        return out, list(nc._k1_compute), nc._enabled
    run = _pair(_world(), act)
    out, stack, enabled = _result(run)[0]
    assert out == (("str", "returned"),)
    assert stack == [] and enabled == ("bool", True)
    # reset() closed the session: nothing it would deliver was delivered.
    assert run["effects"]["effect_queue"]["failed"] == 0


def test_profiler_on_records_the_same_rows():
    def act(w, mp):
        fp.set_enabled(True, native=False)
        try:
            fp.begin_frame()
            fp.mark("sim")
            with fp.scope("gl.ai"):
                w.firer.GetPhaserSystem().StartFiring(w.target)
            with fp.scope("cb.held_weapons"):
                nc.k1_pump(w.ships, 0.2)
            fp.end_frame()
            calls, parents = fp.calls(), fp.parents()
            return sorted((n, calls.get(n), parents.get(n))
                          for n in fp._last_raw if ".compute" in n)
        finally:
            fp.set_enabled(False, native=False)
            fp.reset()
    run = _pair(_world(), act)
    rows = [r[0][1] for r in _result(run)[0]]
    assert "k1.compute" in rows and "k1.compute@gl.ai" in rows, rows


def test_no_row_system_is_a_logged_no_fire():
    def act(w, mp):
        err = io.StringIO()
        mp.setattr(sys, "stderr", err)
        loose = ws.PhaserSystem("Loose")
        nc.hand_back_owned(loose)       # its owned values into its dict
        native_set_handle(loose, -1)    # row-less (its row let go of)
        nc.k1_system(loose, 0.0)
        nc.k1_system(loose, 0.0)
        return err.getvalue(), nc.counts()["k1_no_fire"]["no_row"]
    run = _pair(_world(), act, session=False)
    text, count = _result(run)[0]
    assert count == ("int", 2)
    assert text[1].count("no_fire no_row") == 1, text


@pytest.mark.parametrize("side", ["engine", "oracle"])
def test_a_session_before_configure_raises(side):
    """Stage 7a (spec §2.4; our design): configure() runs in setup_sdk,
    before the first load, so the session no longer makes the mirror live
    itself. Before configure() each of its three entries raises, naming
    configure(), and the mirror stays unconfigured; the tractor's engage
    intent is written first, as before."""
    from tests.helpers import start_firing_oracle
    nc._unconfigure()
    phasers = ws.PhaserSystem("Phasers")
    tractor = ws.TractorBeamSystem("Tractors")
    target = object()
    with contextlib.ExitStack() as stack:
        if side == "oracle":
            stack.enter_context(start_firing_oracle.installed())
        for call in (lambda: nc.k1_system(phasers, 0.0),
                     lambda: nc.k1_tractor_start(tractor, target, None),
                     lambda: nc._k1_entry([])):
            with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
                call()
    assert nc._enabled is False
    assert _sm.get(tractor, '_fire_held') is True and _sm.get(tractor, '_held_target') is target


class _TruthyFlag:
    """Truthy, but not True: not a configured mirror on either side."""

    def __bool__(self):
        return True


@pytest.mark.parametrize("side", ["engine", "oracle"])
def test_a_truthy_flag_that_is_not_true_is_not_configured(side, monkeypatch):
    """Both sides test the flag the same way (Stage 7a Task 5, review L1):
    the C session's require_configured accepts only `is True`, and so does
    the oracle's `_require_live`, so a truthy non-True flag raises on both
    instead of running the session on one side only."""
    from tests.helpers import start_firing_oracle
    nc._unconfigure()
    phasers = ws.PhaserSystem("Phasers")
    monkeypatch.setattr(nc, "_enabled", _TruthyFlag())
    with contextlib.ExitStack() as stack:
        if side == "oracle":
            stack.enter_context(start_firing_oracle.installed())
        with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
            nc.k1_system(phasers, 0.0)


def test_tractor_start_writes_intent_before_the_session():
    def act(w, mp):
        tractor = w.firer.GetTractorBeamSystem()
        seen = []
        owner = _Owner()

        def push(obj, arg):
            seen.append((_sm.get(tractor, '_fire_held'), _sm.get(tractor, '_held_target'),
                         _sm.get(tractor, '_held_offset'), _h.combat_k1_depth()))
        nc._queue_push(owner, push, None, "test")
        nc.k1_tractor_start(tractor, w.target, TGPoint3(1.0, 2.0, 3.0))
        nc.k1_tractor_start(tractor, w.target, None)
        # A row-less tractor (its owned values handed back to its dict, the
        # one way an engine object is row-less: forget_rows' hand-back):
        # its intent is written to the dict, then it engages nothing,
        # counted k1_no_fire tractor_row.
        loose = ws.TractorBeamSystem("Loose")
        nc.hand_back_owned(loose)       # its owned values into its dict
        native_set_handle(loose, -1)    # row-less (its row let go of)
        no_row = nc.counts()["k1_no_fire"]["tractor_row"]
        raised = _raised(
            lambda: nc.k1_tractor_start(loose, w.target, (1, 2, 3)))
        intent = (_sm.get(loose, '_fire_held'), _sm.get(loose, '_held_target') is w.target,
                  nc.counts()["k1_no_fire"]["tractor_row"] - no_row)
        return (seen, list(_sm.get(tractor, '_target_list')), _sm.get(tractor, '_held_offset'),
                raised, intent)
    run = _pair(_world(tractor_on=True), act)
    seen, targets, offset, raised, intent = _result(run)[0]
    assert seen == [(("bool", True), "Vorcha", ("pt", 1.0, 2.0, 3.0),
                     ("int", 0))]
    assert targets == ["Vorcha"] and offset == ("NoneType", None)
    assert raised == (("str", "returned"),), raised
    assert intent == (("bool", True), ("bool", True), ("int", 1)), intent


def test_a_failing_clock_falls_back_to_the_python_clock():
    """Each clock read that raises is answered by the Python clock (which
    logs a swallow and answers 0.0), on both sides alike."""
    def act(w, mp):
        mp.setattr(App, "g_kUtopiaModule", None)
        mp.setattr(App.g_kTimerManager, "GetGameTime", lambda: "not a time",
                   raising=False)
        w.firer.GetPhaserSystem().StartFiring(w.target)
        return nc.now()
    run = _pair(_world(), act)
    assert _result(run)[0] == ("float", (0.0).hex())


# ── The engine side alone ───────────────────────────────────────────────────

def test_session_enters_no_python_frame_when_idle(monkeypatch):
    """A stock system session with nothing to drain, refresh or resolve
    enters no frame of native_combat or effect_queue."""
    w = fire_diff.World(monkeypatch)
    try:
        ph = w.firer.GetPhaserSystem()
        _h.combat_k1_session_system(ph, 0.0)            # any first work
        records = nc.counts()["k1_records"]
        entered = []
        watched = {nc.__name__, effect_queue.__name__}

        def prof(frame, event, arg):
            if event == "call" and frame.f_globals.get("__name__") in watched:
                entered.append(frame.f_code.co_name)
        old = sys.getprofile()
        sys.setprofile(prof)
        try:
            _h.combat_k1_session_system(ph, 0.0)
        finally:
            sys.setprofile(old)
        assert entered == []
        assert nc.counts()["k1_records"] == records + 1   # it ran
    finally:
        w.close()


class _Polled:
    """A polled-row stand-in whose handle names no handle: _part_poll pops
    it (its row was freed)."""


@pytest.mark.parametrize("materialised", [False, True])
def test_the_part_poll_check_reads_the_weak_dict_in_place(monkeypatch,
                                                          materialised):
    """The session's "is anything polled" check reads `_part_polled`'s
    `data` and `_pending_removals` in place, whether or not CPython has
    materialised the dictionary's instance dict (3.11 keeps a fresh
    instance's attributes inline): it never runs
    WeakValueDictionary.__len__ (Task 8's pin found it doing so every
    session). Empty: resolve_stale_part_slots is not called; one entry: it
    is, and its poll pops the dead entry."""
    import weakref
    w = fire_diff.World(monkeypatch)
    # A fresh, empty dictionary for this test (the session reads the global
    # at each call): materialising the module's own would leave every later
    # test in the process reading the dict path.
    monkeypatch.setattr(nc, "_part_polled", weakref.WeakValueDictionary())
    try:
        if materialised:
            vars(nc._part_polled)
        ph = w.firer.GetPhaserSystem()
        _h.combat_k1_session_system(ph, 0.0)            # any first work
        assert len(nc._part_polled.data) == 0
        entered = []

        def prof(frame, event, arg):
            if event == "call":
                entered.append(frame.f_code.co_qualname)
        old = sys.getprofile()

        def session():
            del entered[:]
            sys.setprofile(prof)
            try:
                _h.combat_k1_session_system(ph, 0.0)
            finally:
                sys.setprofile(old)
            return list(entered)
        assert session() == []
        held = _Polled()
        nc._part_polled[987654321] = held
        calls = session()
        # The check itself ran no Python: __len__ only inside the Python
        # resolve_stale_part_slots (its own `if _part_polled:`).
        before = calls[:calls.index("resolve_stale_part_slots")]
        assert "WeakValueDictionary.__len__" not in before, calls
        assert len(nc._part_polled) == 0
    finally:
        w.close()


_CONTEXTS: list = []


def _context_handler(_dest, event):
    _CONTEXTS.append(_h.native_context())


def test_native_context_is_delivery_at_the_session_end_and_none_outside(
        monkeypatch):
    assert _h.native_context() is None
    w = fire_diff.World(monkeypatch)
    name = __name__ + "._context_handler"
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_WEAPON_FIRED, None, name)
    try:
        del _CONTEXTS[:]
        w.firer.GetPhaserSystem().StartFiring(w.target)
        # The session's end delivers its ET_WEAPON_FIRED inside the K1
        # body's "engine" scope, each delivery under "delivery", innermost
        # (Stage 9+10 Task D4: the C drain's deliveries are the
        # ("<native>", "delivery") driver's, as effect_queue._drain was a
        # Stage 4 exit DRIVER).
        assert _CONTEXTS and set(_CONTEXTS) == {"delivery"}, _CONTEXTS
        assert _h.native_context() is None
        _h.combat_gil_probe_arm(True, 0, 0.0, 1)
        try:
            with pytest.raises(RuntimeError):
                _h.combat_k1_session_system(w.firer.GetPhaserSystem(), 0.0)
        finally:
            _h.combat_gil_probe_arm(False, 0, 0.0, -1)
        assert _h.native_context() is None             # popped on a throw
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_WEAPON_FIRED, None, name)
        del _CONTEXTS[:]
        w.close()


def test_the_session_reads_the_game_clock_not_a_patch(monkeypatch):
    """P2 / B3: the C session's weapons clock is the Utopia game time; a
    patch of weapon_subsystems._game_time is not seen."""
    clock = game_clock.pin(monkeypatch, 100.0)
    assert clock[0] == 100.0
    clock[0] += 0.5
    assert App.g_kUtopiaModule.GetGameTime() == 100.5
    monkeypatch.setattr(ws, "_game_time", lambda: 7.0)
    t, use_memo, drift = _h.combat_k1_session_entry([])
    assert (t, use_memo, drift) == (100.5, False, nc.now())


def test_the_k1_session_body_runs_under_engine(monkeypatch):
    """D4 review Minor 3: the K1 session body pushes "engine" (Python it
    calls is OUR code, counted by the Stage 4 exit check), observed from
    inside the body and outside any delivery: the part-slot resolve it
    calls by name when `_part_polled` holds an entry (the session's entry,
    before the kernel). Its ET_WEAPON_FIRED deliveries run under the
    innermost "delivery" (the test above); this pins the body's own push."""
    import weakref
    seen = []
    real = nc.resolve_stale_part_slots

    def resolve(ships):
        seen.append(_h.native_context())
        return real(ships)
    w = fire_diff.World(monkeypatch)
    monkeypatch.setattr(nc, "_part_polled", weakref.WeakValueDictionary())
    monkeypatch.setattr(nc, "resolve_stale_part_slots", resolve)
    try:
        ph = w.firer.GetPhaserSystem()
        _h.combat_k1_session_system(ph, 0.0)            # any first work
        del seen[:]
        held = _Polled()
        nc._part_polled[987654321] = held
        _h.combat_k1_session_system(ph, 0.0)
        assert seen == ["engine"], seen
        assert _h.native_context() is None
    finally:
        w.close()
