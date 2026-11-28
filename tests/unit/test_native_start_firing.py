"""StartFiring is one C body with four kinds (native App layer Stage 5b,
Task 3; spec docs/superpowers/specs/2026-11-16-native-app-stage5b-fire-
design.md B1, B2, B3, B5): WeaponSystem, _HeldFireWeaponSystem,
TorpedoSystem and TractorBeamSystem each have a C method descriptor
`StartFiring` (host_bindings.cc, namespace startfire). Every comparison
here is by EFFECT (tests/helpers/fire_diff.py): rows, `__dict__`s, events,
counters, RNG streams and the can_detect latch, held to the frozen Python
bodies' effects, recorded as cases of tests/fixtures/fire_effect_vectors.
json.gz while they still agreed with the C (C runtime phase 2 hygiene Task
2 slice 2.1; tests/helpers/fire_vectors.py).

With rows the gates are answered from the mirror, so a patch of a gate
function, of IsDisabled / GetParentShip / implements / _out_of_action, of an
instance `_can_engage` or of an owned field's `__set__` is not seen (B3:
engine internals are not patchable); on a row-less system or target the
prescan falls back to the old gate-calling body, which calls the gates by
name and so sees such a patch. StartFiring's own surface (IsOn, _add_target,
SetForceUpdate) is the engine's state since Stage 4b (spec 2026-11-15
§2.5): a patch of one of those App methods is never called. A class or
instance patch of StartFiring itself is seen by every attribute caller."""
from tests.helpers import sub_members as _sm
import ast
import pathlib
import sys
import types

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from engine.appc.math import TGPoint3
from tests.helpers import rowless
from tests.helpers.attr_view import AttrView
# The world, its scenarios and the labels live in the 5b effect differential
# (moved there by Stage 5b Task 1).
from tests.helpers import fire_diff, fire_vectors
from tests.helpers.fire_diff import World as _World
from tests.helpers.fire_diff import label as _label
from tests.helpers.fire_diff import writes as _writes

#: A local copy: a test below adds a scenario of its own, which must never
#: reach the shared table.
_SCENARIOS = dict(fire_diff.SCENARIOS)

#: The scenarios in which the base body passes every gate (it writes and
#: runs the session).
_FIRING = ("nothing", "decloaking", "radiation_truthy_not_true")


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _outside_delivery(seen, item):
    """Record `item` unless a session-end delivery is running (the event
    handlers' own calls are not the StartFiring body's)."""
    if not _h.effect_drain_state()["draining"]:
        seen.append(item)


def _pair(name, build, act):
    """The engine run of one scene held to its recorded case `name` of
    tests/fixtures/fire_effect_vectors.json.gz; the engine run."""
    return fire_vectors.run_case(
        fire_vectors.FIRE_EFFECT, name, build, act,
        reference=fire_vectors.oracle_run(build, act))


def _held(name, live_build, act, ref_build, also=None):
    """The engine run of `live_build` held to case `name`, recorded from the
    frozen bodies' run of `ref_build` (another scene: the same scene
    without a patch the engine must not see, or with one the old body
    sees); `also` as fire_vectors.run_case's. The engine run."""
    return fire_vectors.run_case(
        fire_vectors.FIRE_EFFECT, name, live_build, act,
        reference=fire_vectors.oracle_run(ref_build, act), also=also)


def _attribute_caller_sees(setup, call):
    """What `setup(seen)`'s patch records when an attribute caller
    (`call(w)`) makes the call the old Python body made: the patch is
    real, so the C body's not seeing it is not vacuous."""
    seen = []
    with pytest.MonkeyPatch.context() as mp:
        w = _World(mp)
        try:
            setup(seen)(w, mp)
            call(w)
        finally:
            for obj, name in getattr(w, "instance_patches", ()):
                obj.__dict__.pop(name, None)
            w.close()
    return seen


def _scene(scenario, *more):
    """`build`: the world, `scenario`, then each of `more`."""
    def build(mp):
        w = _World(mp)
        # The part slots resolved, as after a step boundary: the K1
        # session's ship list (GetParentShip, Task 2) is then not built.
        nc.resolve_stale_part_slots(list(w.ships))
        _SCENARIOS[scenario](w, mp)
        for fn in more:
            fn(w, mp)
        return w
    return build


def _fire_and_report(system_of, target_of, offset=None):
    """`act`: StartFiring by attribute; (writes before, writes after,
    whether a K1 session started). An instance patch a setup made
    (`_instance_patch`) is taken out of its `__dict__` at the end, so the
    effects compare state, not the patch."""
    def act(w, mp):
        system, target = system_of(w), target_of(w)
        before = _label(w, _writes(system))
        starts = nc.counts()["k1_logged"].get("walk_start", 0)
        try:
            system.StartFiring(target, offset)
        finally:
            for obj, name in getattr(w, "instance_patches", ()):
                obj.__dict__.pop(name, None)
        return (before, _label(w, _writes(system)),
                nc.counts()["k1_logged"].get("walk_start", 0) - starts)
    return act


def _instance_patch(w, obj, name, fn):
    """`obj.<name> = fn` as an instance attribute, taken out again at the
    end of the act."""
    obj.__dict__[name] = fn
    if not hasattr(w, "instance_patches"):
        w.instance_patches = []
    w.instance_patches.append((obj, name))


_PHASERS = lambda w: w.galaxy.GetPhaserSystem()         # noqa: E731
_TORPS = lambda w: w.galaxy.GetTorpedoSystem()          # noqa: E731
_VORCHA = lambda w: w.vorcha                            # noqa: E731
_NONE = lambda w: None                                  # noqa: E731


def test_start_firing_is_native():
    """Each of the four classes holds a C method descriptor; the Python
    StartFiring bodies are gone (frozen in the oracle)."""
    for cls in (ws.WeaponSystem, ws._HeldFireWeaponSystem, ws.TorpedoSystem,
                ws.TractorBeamSystem):
        assert type(cls.__dict__["StartFiring"]).__name__ == \
            "method_descriptor", cls
    assert not hasattr(ws, "_start_firing")
    assert not hasattr(_h, "start_firing")


@pytest.mark.parametrize("scenario", sorted(_SCENARIOS))
def test_start_firing_gates_match_the_python_order(scenario):
    """Every gate scenario, by effect: a failing gate writes nothing and
    starts no session; a passing one writes and runs the session."""
    engine = _pair("native_sf/gates/%s" % scenario, _scene(scenario),
                   _fire_and_report(_PHASERS, _VORCHA))
    before, after, sessions = engine["outcome"][1]
    if scenario in _FIRING:
        assert before != after
        assert sessions == ("int", 1)
    else:
        assert before == after, "a failing gate wrote"
        assert sessions == ("int", 0)


@pytest.mark.parametrize("scenario", ["nothing", "off", "dying", "dewarping",
                                      "cloaked"])
def test_torpedo_dumb_fire_gates_match(scenario):
    """The base body with target None: no detectability or engage gate."""
    _pair("native_sf/dumb_fire/%s" % scenario, _scene(scenario),
          _fire_and_report(_TORPS, _NONE))


def test_native_body_runs_its_own_surface(monkeypatch):
    """On a stock ship, with rows, StartFiring calls back neither its own
    surface (IsOn, _add_target, SetForceUpdate) nor any gate: the rows
    answer them (outside the session-end delivery, nothing of the old body
    is entered)."""
    names = {"IsOn", "_add_target", "SetForceUpdate", "_is_offline",
             "_cloak_blocks_fire", "_dewarp_blocks_fire",
             "_target_undetectable", "GetParentShip", "_can_engage",
             "can_detect", "_target_within_range_gu"}
    w = _World(monkeypatch)
    try:
        ph = w.galaxy.GetPhaserSystem()
        ph.StartFiring(w.vorcha)          # first call: memos warm
        called = []

        def prof(frame, event, arg):
            if event == "call" and frame.f_code.co_name in names:
                _outside_delivery(called, frame.f_code.co_name)
        sys.setprofile(prof)
        try:
            ph.StartFiring(w.vorcha)
        finally:
            sys.setprofile(None)
        assert called == []
        assert AttrView(ph)["_held_target"] is w.vorcha
    finally:
        w.close()


def test_detect_gate_lets_a_base_exception_through(monkeypatch):
    """The detect gate is `not _target_undetectable(self, target)`, whose
    `except Exception: return False` reads only an Exception as
    "detectable": a KeyboardInterrupt (a BaseException) raised in the native
    gate leaves StartFiring, as it leaves the Python body (spec B2), and
    nothing is written. The gate's one Python step is its clock read
    (App.g_kUtopiaModule.GetGameTime: sensor_queries occ_now, which reads
    only an Exception as 0.0); an Exception there still fires."""
    w = _World(monkeypatch)
    try:
        ph = w.galaxy.GetPhaserSystem()
        real = App.g_kUtopiaModule.GetGameTime
        raising = []

        def clock():
            if raising:
                raise raising[0]("in the detect gate's clock read")
            return real()
        monkeypatch.setattr(App.g_kUtopiaModule, "GetGameTime", clock)
        raising.append(KeyboardInterrupt)
        with pytest.raises(KeyboardInterrupt):
            ph.StartFiring(w.vorcha)
        assert AttrView(ph)["_held_target"] is None
        raising[0] = RuntimeError                   # the twin: an Exception
        ph.StartFiring(w.vorcha)
        assert AttrView(ph)["_held_target"] is w.vorcha
    finally:
        w.close()


class _AnswersRadiation(ws.PhaserSystem):
    """A __getattr__ that is not TGObject's: a missing `_radiation_out` is
    its answer, not an AttributeError."""
    def __getattr__(self, name):
        if name == "_radiation_out":
            return True
        return super().__getattr__(name)


class _OnProperty(ws.PhaserSystem):
    """`_is_on` behind a property (a descriptor with __get__)."""
    @property
    def _is_on(self):
        return self.__dict__.get("_is_on_raw", False)

    @_is_on.setter
    def _is_on(self, v):
        self.__dict__["_is_on_raw"] = v


class _LoggedReads(ws.PhaserSystem):
    """A __getattribute__ of its own: every read goes through it."""
    def __getattribute__(self, name):
        return object.__getattribute__(self, name)


@pytest.mark.parametrize("cls, fallback", [
    (_AnswersRadiation, ()), (_OnProperty, ()),
    (_LoggedReads, ("prescan_kind",))])
def test_unusual_attribute_reads_match(cls, fallback):
    """A system of an unusual class: the effects equal the Python body's.
    One whose reads go through its own __getattribute__ is not one the
    rows stand for: the prescan falls back (counted prescan_kind). The K1
    session reads its target list from the record whatever the class (C
    runtime phase 2 Task 11: a weapon's `_target_list` is a C member, no
    attribute for a __getattribute__ to see), so session_target_list is
    never counted: since 297c8fe1d a non-subsystem's target-list read is
    require_subsystem's TypeError, and the key stays an always-0 counter
    (CC-6)."""
    def swap(w, mp):
        ph = w.galaxy.GetPhaserSystem()
        on = _sm.get(ph, '_is_on')      # owned by the row (Stage 7b): the descriptor
        ph.__class__ = cls
        if cls is _OnProperty:
            ph.__dict__["_is_on_raw"] = on

    def act(w, mp):
        out = _fire_and_report(_PHASERS, _VORCHA)(w, mp)
        counts.append(dict(nc.counts()["fire_fallbacks"]))
        return out
    counts = []
    _pair("native_sf/unusual/%s" % cls.__name__, _scene("nothing", swap),
          act)
    engine = counts[-1]
    assert {k for k, n in engine.items() if n} == set(fallback), engine
    assert all(engine[k] == 1 for k in fallback), engine


def test_start_firing_writes_and_pushes_match():
    """The writes land as the Python descriptors' (the same rows and
    `__dict__` side entries; an owned offset reads back a fresh point)."""
    def act(w, mp):
        ph = w.galaxy.GetPhaserSystem()
        ph.StartFiring(w.vorcha, TGPoint3(1.0, 2.0, 3.0))
        d = AttrView(ph)
        held = d["_held_offset"]
        first = (held.x, held.y, held.z, d["_held_target"] is w.vorcha)
        # A second call with the target already listed: no duplicate.
        ph.StartFiring(w.vorcha, None)
        return (first, _label(w, _writes(ph)))
    engine = _pair("native_sf/writes", _scene("nothing"), act)
    first, writes = engine["outcome"][1]
    assert first == (("float", (1.0).hex()), ("float", (2.0).hex()),
                     ("float", (3.0).hex()), ("bool", True))
    assert writes[3] == [("str", "Vorcha")]


def test_start_firing_runs_the_real_session():
    """Unpatched, the C body's session fires like the Python body's."""
    def act(w, mp):
        ph = w.galaxy.GetPhaserSystem()
        ph.StartFiring(w.vorcha, None)
        return [ph.GetWeapon(i).IsFiring() for i in range(ph.GetNumWeapons())]
    engine = _pair("native_sf/real_session", _scene("nothing"), act)
    assert ("int", 1) in engine["outcome"][1]


# ── The kinds' preambles, and patches of StartFiring itself ─────────────────

def test_overrides_and_patches_still_win(monkeypatch):
    """Each kind's preamble, by state: the held kind with no target writes
    nothing; the torpedo kind with a finite empty ammo type posts
    ET_CANT_FIRE and arms nothing; the tractor kind engages. A class patch
    and an instance patch of StartFiring win for an attribute caller (the
    native FireScript's own lookup) -- the C body never runs."""
    w = _World(monkeypatch)
    try:
        g, v = w.galaxy, w.vorcha
        ph, torps = g.GetPhaserSystem(), g.GetTorpedoSystem()
        sessions = lambda: nc.counts()["k1_logged"].get(        # noqa: E731
            "walk_start", 0)
        start = sessions()

        # Held kind: no target, nothing written, no session.
        before = _writes(ph)
        ph.StartFiring(None)
        assert _writes(ph) == before and sessions() == start

        # Torpedo kind: a finite empty ammo type posts can't-fire first.
        ammo = torps.GetCurrentAmmoType()
        _sm.put(ammo, _unlimited=False)
        _sm.put(ammo, _available=0)
        with fire_diff.EventLog(w) as log:
            before = _writes(torps)
            torps.StartFiring(v)
        assert [e[0] for e in log.events] == [
            fire_diff._event_names()[App.ET_CANT_FIRE]]
        assert _writes(torps) == before and sessions() == start

        # Tractor kind: its own gates, then the native engage.
        tractor = g.GetTractorBeamSystem()
        tractor.TurnOn()
        tractor.StartFiring(v)
        d = AttrView(tractor)
        assert d["_fire_held"] is True and d["_held_target"] is v

        # A class patch and an instance patch of StartFiring win for an
        # attribute caller.
        hits = []
        monkeypatch.setattr(ws.PhaserSystem, "StartFiring",
                            lambda self, *a: hits.append(("class", a)),
                            raising=False)
        getattr(ph, "StartFiring")(v)
        monkeypatch.setattr(ph, "StartFiring",
                            lambda *a: hits.append(("inst", a)), raising=False)
        getattr(ph, "StartFiring")(v)
        assert hits == [("class", (v,)), ("inst", (v,))]
    finally:
        w.close()


# ── Patches of the engine's internals (B3) ──────────────────────────────────

def _patch(patch, seen):
    """A setup applying `patch` (recording into `seen` outside deliveries)."""
    def setup(w, mp):
        ph = w.galaxy.GetPhaserSystem()
        rec = lambda item: _outside_delivery(seen, item)     # noqa: E731
        if patch == "gate_fn":
            mp.setattr(ws, "_cloak_blocks_fire",
                       lambda s: rec("cloak") or True)
        elif patch == "is_disabled_class":
            mp.setattr(ws.WeaponSystem, "IsDisabled",
                       lambda s: rec("IsDisabled") or 1)
        elif patch == "child_is_disabled_instance":
            for c in _sm.get(ph, '_children'):
                _instance_patch(w, c, "IsDisabled", lambda: rec("child") or 1)
        elif patch == "get_parent_ship_class":
            real = ws.ShipSubsystem.GetParentShip
            mp.setattr(ws.ShipSubsystem, "GetParentShip",
                       lambda s: rec("parent") or real(s))
        elif patch == "implements":
            from engine.appc import subsystems
            mp.setattr(subsystems, "implements",
                       lambda o, n: rec(("impl", n)) or False)
        elif patch == "out_of_action":
            from engine.appc import ship_death
            mp.setattr(ship_death, "_out_of_action",
                       lambda s: rec("ooa") or True)
        elif patch == "can_engage_instance":
            _instance_patch(w, ph, "_can_engage",
                            lambda s, t: rec("engage") or False)
        elif patch == "range_fn":
            mp.setattr(ws, "_target_within_range_gu",
                       lambda s, t, r: rec(("range", r)) or False)
    return setup


def _rowless(what):
    def setup(w, mp):
        rowless.forget_row(w.galaxy.GetPhaserSystem() if what == "system"
                           else w.vorcha)
    return setup


#: The row-less object each patch's fallback scene uses: the target for a
#: gate's patch. (The one "system" entry, the descriptor __set__ patch's,
#: left with the descriptors: T20 slice 20-G1.)
_FALLBACK_OF = {}


# (child_is_disabled_instance left with C runtime phase 2 Task 9: the
# WeaponSystem aggregate is C, so a child's instance patch of IsDisabled is
# reached by no native caller and no frozen body -- programme spec §3.2.
# can_engage_instance and descriptor_set left with Task 11: StartFiring
# calls the C `_can_engage` (method_table resolve_fixed; the patch is
# pinned unseen, on the fallback too, by
# test_an_instance_patch_of_can_engage_is_not_seen), and the fields it
# writes are the weapon record's C members, with no descriptor __set__ for
# a patch to reach. range_fn left with Task 11 fix round 1: the C
# `_can_engage` computes the range through weapon_geometry.h, not through
# the weapon_subsystems name, so a patch of `_target_within_range_gu` is
# reached by no native caller and no frozen body -- pinned unseen, with its
# Python callers still seeing it, by test_native_weapon_geometry.py's
# test_a_patched_range_helper_reaches_python_callers_only.)
@pytest.mark.parametrize("patch", [
    "gate_fn", "is_disabled_class",
    "get_parent_ship_class", "implements",
    "out_of_action",
])
def test_a_patch_is_called(patch):
    """On the fallback (a row-less target, or system) the old body calls the
    gates by name: each patch is reached, and the effects equal the Python
    body's under the same patch. With rows the patch is NOT seen and the
    effects equal the UNPATCHED Python body's (B3)."""
    act = _fire_and_report(_PHASERS, _VORCHA)
    rowless_setup = _rowless(_FALLBACK_OF.get(patch, "target"))

    seen_py, seen_c = [], []
    _held("native_sf/patch/%s/fallback" % patch,
          _scene("nothing", rowless_setup, _patch(patch, seen_c)), act,
          _scene("nothing", rowless_setup, _patch(patch, seen_py)))
    assert seen_c, "the fallback did not reach the patch"

    seen_c = []
    _held("native_sf/patch/%s/rows" % patch,
          _scene("nothing", _patch(patch, seen_c)), act, _scene("nothing"))
    assert seen_c == []


@pytest.mark.parametrize("patch", [
    "is_on_class", "is_on_instance", "add_target_class",
    "set_force_update_class"])
def test_a_patch_of_its_own_surface_is_not_seen(patch):
    """Stage 4b Task 7 (spec 2026-11-15 §2.5; programme §3.2, our design):
    StartFiring's own surface -- IsOn, _add_target, SetForceUpdate -- is the
    engine's state, read and written natively. A class or instance patch of
    one of these App methods is not called; the result is the unpatched
    Python body's."""
    def patched(seen):
        def setup(w, mp):
            ph = w.galaxy.GetPhaserSystem()
            rec = lambda item: _outside_delivery(seen, item)  # noqa: E731
            if patch == "is_on_class":
                mp.setattr(ws.WeaponSystem, "IsOn",
                           lambda s: rec("IsOn") or 0, raising=False)
            elif patch == "is_on_instance":
                _instance_patch(w, ph, "IsOn", lambda: rec("IsOn") or 0)
            elif patch == "add_target_class":
                real = ws.WeaponSystem._add_target
                mp.setattr(ws.WeaponSystem, "_add_target",
                           lambda s, t: rec("add") or real(s, t))
            elif patch == "set_force_update_class":
                real = ws.WeaponSystem.SetForceUpdate
                mp.setattr(ws.WeaponSystem, "SetForceUpdate",
                           lambda s, f: rec(("force", f)) or real(s, f))
        return setup
    act = _fire_and_report(_PHASERS, _VORCHA)
    # The patch is real: an attribute caller making the old body's call
    # reaches it.
    calls = {
        "is_on_class": lambda w: w.galaxy.GetPhaserSystem().IsOn(),
        "is_on_instance": lambda w: w.galaxy.GetPhaserSystem().IsOn(),
        "add_target_class":
            lambda w: w.galaxy.GetPhaserSystem()._add_target(w.vorcha),
        "set_force_update_class":
            lambda w: w.galaxy.GetPhaserSystem().SetForceUpdate(1)}
    assert _attribute_caller_sees(patched, calls[patch]), \
        "the patch was never reached"
    seen_c = []
    _held("native_sf/own_surface/%s" % patch,
          _scene("nothing", patched(seen_c)), act, _scene("nothing"))
    assert seen_c == []


@pytest.mark.parametrize("rows", [True, False])
def test_an_instance_patch_of_can_engage_is_not_seen(rows):
    """C runtime phase 2 Task 11 (programme spec §3.2): StartFiring's
    engageability gate calls the C `_can_engage` (method_table
    resolve_fixed), with rows and on the fallback (a row-less system: the
    old body, every gate by name; a row-less target no longer reaches this
    gate, its detect gate refuses first): an instance patch of it is not called
    and the effects are the unpatched Python body's under the same scene."""
    def patched(seen):
        def setup(w, mp):
            ph = w.galaxy.GetPhaserSystem()
            _instance_patch(w, ph, "_can_engage",
                            lambda s, t: _outside_delivery(seen, "engage")
                            or False)
        return setup
    setup = [] if rows else [_rowless("system")]
    act = _fire_and_report(_PHASERS, _VORCHA)
    # The patch is real: an attribute caller making the old body's call
    # (`self._can_engage(self.GetParentShip(), target)`) reaches it.
    assert _attribute_caller_sees(patched, lambda w: w.galaxy.GetPhaserSystem(
        )._can_engage(w.galaxy, w.vorcha)), "the patch was never reached"
    seen_c = []
    _held("native_sf/can_engage/%s" % ("rows" if rows else "rowless"),
          _scene("nothing", *setup, patched(seen_c)), act,
          _scene("nothing", *setup))
    # The engine arm took the path its parameter names: natively with the
    # rows, the fallback (the row-less system's) without them.
    fallbacks = dict(nc.counts()["fire_fallbacks"])
    if rows:
        assert fallbacks == dict.fromkeys(fallbacks, 0), fallbacks
    else:
        assert fallbacks["prescan_system_row"] >= 1, fallbacks
    assert seen_c == []


def test_held_can_engage_still_calls_get_parent_ship():
    """`self._can_engage(self.GetParentShip(), target)`: on the fallback (a
    row-less target) the argument is evaluated even when the stock held-fire
    `_can_engage` then answers True (every PulseWeaponSystem with a target),
    as the Python body does. With rows the GetParentShip patch is not seen
    and the effects are the unpatched Python body's (B3)."""
    def patched(seen):
        def setup(w, mp):
            real = ws.ShipSubsystem.GetParentShip
            mp.setattr(ws.ShipSubsystem, "GetParentShip",
                       lambda s: _outside_delivery(seen, type(s).__name__)
                       or real(s))
        return setup

    def build(*more):
        def b(mp):
            w = _World(mp, kinds=("Vorcha", "Galaxy"))
            nc.resolve_stale_part_slots(list(w.ships))
            for fn in more:
                fn(w, mp)
            return w
        return b

    def no_row(w, mp):
        rowless.forget_row(w.galaxy)
    pulse = lambda w: w.vorcha.GetPulseWeaponSystem()       # noqa: E731
    galaxy = lambda w: w.galaxy                             # noqa: E731
    act = _fire_and_report(pulse, galaxy)

    # The fallback's GetParentShip calls are held with the run: the old
    # body's (recorded) are the C fallback's.
    seen_py, seen_c = [], []
    _held("native_sf/held_parent_ship/fallback",
          build(no_row, patched(seen_c)), act,
          build(no_row, patched(seen_py)),
          also=(lambda: seen_c, lambda: seen_py))
    assert "PulseWeaponSystem" in seen_c

    seen_c = []
    _held("native_sf/held_parent_ship/rows", build(patched(seen_c)), act,
          build())
    assert seen_c == []


def test_a_stale_binary_surfaces_as_attributeerror(monkeypatch):
    """`install_start_firing` is a required binding, so missing_bindings()
    names it on a stale module; weapon_subsystems calls it directly on the
    module (no getattr default), so a stale module fails its import with
    the AttributeError naming it."""
    assert "install_start_firing" in nc._REQUIRED_BINDINGS
    stale = types.SimpleNamespace(**{
        n: None for n in nc._REQUIRED_BINDINGS if n != "install_start_firing"})
    monkeypatch.setattr(nc, "_h", stale)
    assert nc.missing_bindings() == ["install_start_firing"]
    monkeypatch.undo()

    tree = ast.parse(pathlib.Path(ws.__file__).read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute)
             and n.func.attr == "install_start_firing"]
    assert len(calls) == 4
    assert all(isinstance(c.func.value, ast.Name)
               and c.func.value.id == "_host_mod" for c in calls)
    imports = [a for n in ast.walk(tree) if isinstance(n, ast.Import)
               for a in n.names if a.name == "_dauntless_host"]
    assert [a.asname for a in imports] == ["_host_mod"]
    with pytest.raises(AttributeError, match="install_start_firing"):
        types.ModuleType("_dauntless_host").install_start_firing


# ── The entry counters (the K1 fights' `starts` / `k1_systems`) ─────────────

def _counted(system_of, target_of):
    """`act`: StartFiring by attribute; fire_native_counts()'s start_firing
    and system_session moves across it."""
    def act(w, mp):
        before = _h.fire_native_counts()
        system_of(w).StartFiring(target_of(w), None)
        after = _h.fire_native_counts()
        return [after[k] - before[k]
                for k in ("start_firing", "system_session")]
    return act


@pytest.mark.parametrize("scenario,session", [("nothing", 1), ("off", 0),
                                              ("undetectable", 0)])
def test_entries_and_system_sessions_are_counted(scenario, session):
    """Every entry to the one start-firing body counts once in
    fire_native_counts()["start_firing"], gated out or not; each K1 system
    session it (or anything) starts counts in ["system_session"]. The K1
    fights read these: StartFiring is a C descriptor and fire::update calls
    the body directly, so a patch of StartFiring or nc.k1_system sees
    neither (spec B1)."""
    got = fire_diff.run("engine", _scene(scenario),
                        _counted(_PHASERS, _VORCHA))
    assert got["outcome"] == ("ok", [("int", 1), ("int", session)]), \
        got["outcome"]


def test_entry_counters_reset_with_the_fallbacks():
    """fire_fallback_reset (native_combat.reset) zeroes them."""
    fire_diff.run("engine", _scene("nothing"), _counted(_PHASERS, _VORCHA))
    nc.reset()
    counts = _h.fire_native_counts()
    assert counts["start_firing"] == 0 and counts["system_session"] == 0
