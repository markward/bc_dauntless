"""Stage 4a Task 3: the simple App getters are C method descriptors.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4a-getters-design.md
§2.4-§2.5, §3 and §4. Each slot getter in the method table (C's, one .def
per family: native/src/host/methods/; engine/appc/c_getters.py installs it) is,
on its class, a method_descriptor whose call is exactly
``PyObject_GetAttr(self, attr)`` (Task 2's mechanism); its Python body
``return self.<attr>`` is deleted, and ``UtopiaModule.GetGameTime`` is a C
method doing ``g_kTimerManager.get_time()`` with the global looked up at
call time.

The differential holds each to its frozen body's
(tests/helpers/oracle_slot_getters.py) recorded outcomes
(tests/fixtures/getter_vectors.json.gz, tests/helpers/answer_stream.py):
the C result ``is`` what the body's was (the object's own attribute, by
identity: :func:`_label`), on every engine class inheriting it (a bare
instance: the attribute missing, then present) and on every live object the
3c/3d/3e stock scenes leave (the set of outcomes each getter gave).
Then the review-focus cases: a subclass override wins (1), a missing
attribute behaves as the body did (2), a property of that name goes through
the property (3), and an assignment on the class steers every caller (4).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import importlib
import operator
import os
import pkgutil
import struct
import subprocess
import sys
import textwrap

import pytest

import App
from engine.appc import c_getters
from tests.helpers import answer_stream as ans
from tests.helpers import oracle_slot_getters as oracle

try:
    import _dauntless_host as _h
except ImportError:  # pragma: no cover - the build is required here
    _h = None


#: The slot getters, (module, class, method, attribute it returns): the
#: spec list (spec §2.4) the C table must hold.
_SPEC = (
    ("engine.core.ids", "TGObject", "GetObjID", "_obj_id"),
    ("engine.appc.events", "TGEvent", "GetEventType", "_event_type"),
    ("engine.appc.events", "TGEvent", "GetDestination", "_destination"),
    ("engine.appc.events", "TGEvent", "GetSource", "_source"),
    ("App", "_TGTypedEvent", "GetEventType", "_event_type"),
    ("App", "_TGTypedEvent", "GetDestination", "_destination"),
    ("App", "_TGTypedEvent", "GetSource", "_source"),
)


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen bodies' recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


def _owner(module, class_name):
    return getattr(importlib.import_module(module), class_name)


def _getters():
    """[(owner class, method, attribute, frozen body)] in table order."""
    return [(_owner(m, c), meth, attr, oracle.body(c, meth))
            for m, c, meth, attr in _slot_rows()]


_GAME_TIME = (App._UtopiaModule, "GetGameTime", "g_kTimerManager.get_time()")


def _import_engine():
    """Every engine class that can inherit a getter, imported, so it can be
    enumerated (a failing import would hide its classes): every module of
    every engine package, so an override in engine.wings, engine.systems,
    engine.quickbattle, ... is seen too. No module needs skipping today."""
    import engine
    failures = []

    def unwalkable(name):
        failures.append((name, "walk_packages could not import it"))
    for info in pkgutil.walk_packages(engine.__path__, "engine.",
                                      onerror=unwalkable):
        try:
            importlib.import_module(info.name)
        except Exception as e:  # noqa: BLE001 - collected, asserted
            failures.append((info.name, repr(e)))
    assert failures == [], failures


def _subclasses(base):
    out, todo = {base}, [base]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in out:
                out.add(sub)
                todo.append(sub)
    return out


def _engine_classes(owner):
    """`owner` and every engine (or App shim) class inheriting from it."""
    return sorted((c for c in _subclasses(owner)
                   if c.__module__.startswith("engine") or c.__module__ == "App"),
                  key=lambda c: (c.__module__, c.__qualname__))


def _recorded_classes(owner):
    """:func:`_engine_classes` less the classes engine code makes at run
    time (a ``<locals>`` qualname, such as a weapons display's pane class):
    which of those exist is the process's history, so a test whose
    answers are recorded asks only the classes the engine's modules define
    (every one, after :func:`_import_engine`). The inheritance tests still
    check every class."""
    return [c for c in _engine_classes(owner)
            if "<locals>" not in c.__qualname__]


def _definer(cls, name):
    for klass in cls.__mro__:
        if name in vars(klass):
            return klass
    return None


_STUB_TYPES = (App._Stub, sys.modules["engine.core.ids"]._Stub)


def _outcome(call, obj):
    """What `call(obj)` does: ("value", v) or ("raise", type, str, name)."""
    try:
        return ("value", call(obj))
    except Exception as e:  # noqa: BLE001 - compared, not swallowed
        return ("raise", type(e), str(e), getattr(e, "name", None))


_MISSING = object()


def _label(outcome, obj, attr, also=()):
    """An outcome as it is recorded (no object, no process history): the
    same exception (type, message, name); or the value by WHAT it is --
    ``own`` when it IS `obj`'s own `attr` (``vars(obj)[attr]``, by
    identity), ``also[k]``'s name when it is that object, a __getattr__
    stub by its type and state (a fresh object per call), a float by its
    bits (C++-owned fields hand back a fresh float), else ``other`` and its
    type. So a recorded ``own`` holds the C result to `is` the body's."""
    if outcome[0] != "value":
        return outcome
    v = outcome[1]
    if v is vars(obj).get(attr, _MISSING):
        return ("value", "own")
    for name, o in also:
        if v is o:
            return ("value", "is", name)
    if isinstance(v, _STUB_TYPES):
        return ("value", "stub", type(v), dict(vars(v)))
    if type(v) is float:
        return ("value", "float", v)
    return ("value", "other", type(v))


def _assert_same(label, c, py, obj, attr, where, also=()):
    """The C getter's outcome `c` is the body's recorded one (`py()`, the
    body's outcome, recording only), both by :func:`_label`."""
    ans.hold(label, _label(c, obj, attr, also),
             None if py is None else (lambda: _label(py(), obj, attr, also)),
             where=where)


def _time_label(outcome):
    """GetGameTime's outcome as recorded: the manager's get_time() to the
    bit (the time itself is the process's history), else what it is."""
    if outcome[0] != "value":
        return outcome
    v = outcome[1]
    if type(v) is float and struct.pack("<d", v) == struct.pack(
            "<d", App.g_kTimerManager.get_time()):
        return ("value", "g_kTimerManager.get_time()")
    return ("value", "other", type(v))


# ── the table ───────────────────────────────────────────────────────────────

def _slot_rows():
    """The table's slot getters, (module, class, method, attr), in registry
    order (C runtime phase 2 Task 6: the table is C's, one .def per
    family; native/src/host/methods/)."""
    return [(c_getters.class_of(q).__module__, q, m, reads)
            for q, m, reads, _doc in c_getters.table()
            if _h.method_table_info(dict(_h.method_table(q))[m])["kind"] == "slot"]


def test_the_table_is_the_spec_list():
    assert sorted(_slot_rows()) == sorted(_SPEC)
    assert all(doc for _q, _m, _r, doc in c_getters.table())
    globals_ = [(q, m, reads) for q, m, reads, _doc in c_getters.table()
                if reads.endswith("()")]
    assert globals_ == [("_UtopiaModule", "GetGameTime",
                         "g_kTimerManager.get_time()")]


def test_installed_records_every_getter_and_game_time():
    want = {(c, m, a) for c, m, a, _body in _getters()} | {_GAME_TIME}
    slots = {(c, m, r) for c, m, r in c_getters.INSTALLED
             if not r.startswith("fixed:")}
    assert slots == want
    # Every other entry is a C function (test_method_table pins them).
    assert len(c_getters.INSTALLED) == len(set(c_getters.INSTALLED))


def test_each_getter_is_a_c_method_descriptor_and_its_body_is_gone():
    docs = {(q, m): d for q, m, _r, d in c_getters.table()}
    for owner, meth, _attr, _body in _getters():
        d = owner.__dict__[meth]
        assert type(d).__name__ == "method_descriptor", (owner, meth, d)
        assert d.__doc__ == docs[(owner.__qualname__, meth)]
    d = App._UtopiaModule.__dict__["GetGameTime"]
    assert type(d).__name__ == "method_descriptor", d
    assert d.__doc__


def test_an_unbound_call_with_a_foreign_object_raises_type_error():
    # Carried in from Task 2: the descriptor checks its receiver, as BC's
    # new.instancemethod binding did (SDK-forced: SWIG's methods were bound
    # to their class). No caller passes a foreign object (Task 3's grep).
    from engine.core.ids import TGObject
    with pytest.raises(TypeError):
        TGObject.GetObjID(object())


# ── every engine class inheriting a getter ─────────────────────────────────

#: The engine classes that define their own copy of a converted getter,
#: which stays Python and wins (review focus 1).
_OVERRIDES = {("engine.appc.actions", "SubtitleAction", "GetObjID")}


def test_every_engine_class_resolves_the_descriptor_or_its_own_override():
    _import_engine()
    found = set()
    for owner, meth, _attr, _body in _getters():
        installed = owner.__dict__[meth]
        for cls in _engine_classes(owner):
            definer = _definer(cls, meth)
            if definer is owner:
                assert getattr(cls, meth) is installed, (cls, meth)
            elif isinstance(vars(definer)[meth], _h.PropertyMask):
                # The property classes (TGObjects since C runtime phase 2
                # Task 5) mask TGObject's names for their data-bag
                # catch-all (engine/appc/properties.py, the C PropertyMask
                # since Task 7), as before.
                assert getattr(definer, "_app_surface_bag", False), definer
            else:
                assert type(vars(definer)[meth]).__name__ == "function"
                found.add((definer.__module__, definer.__qualname__, meth))
    assert found == _OVERRIDES


def test_an_override_wins_over_the_descriptor():
    from engine.appc.actions import SubtitleAction
    a = SubtitleAction()
    assert SubtitleAction.__dict__["GetObjID"].__code__.co_filename.endswith(
        "actions.py")
    # Its body is super().GetObjID(): the descriptor, reached through it.
    assert a.GetObjID() is a.__dict__["_obj_id"]


def test_bare_instances_of_every_inheriting_class_agree():
    """Each class, built without __init__: the attribute missing (focus 2),
    then present in the instance dict."""
    _import_engine()
    checked = 0
    for owner, meth, attr, body in _getters():
        for cls in _recorded_classes(owner):
            if _definer(cls, meth) is not owner:
                continue
            # No class here has a __del__ (asserted), so an instance
            # __init__ never set up is dropped without running any code.
            assert _definer(cls, "__del__") in (None, object), cls
            o = cls.__new__(cls)
            where = (cls.__qualname__, meth)
            _assert_same(meth, _outcome(operator.methodcaller(meth), o),
                         lambda: _outcome(body, o), o, attr,
                         where + ("missing",))
            o.__dict__[attr] = object()
            _assert_same(meth, _outcome(operator.methodcaller(meth), o),
                         lambda: _outcome(body, o), o, attr,
                         where + ("present",))
            _assert_same(meth, _outcome(lambda x: getattr(x, meth)(), o),
                         lambda: _outcome(body, o), o, attr,
                         where + ("bound",))
            checked += 1
    assert checked > 150, checked


# ── the stock scenes' objects ───────────────────────────────────────────────

_SCENES = ("motion_branches", "k1_ops_tpf1", "posed_fight", "host_frames_tpf1")


@pytest.fixture
def _scene_env(monkeypatch, tmp_path):
    from engine.appc import native_combat as nc
    from tests.helpers import bc_assets
    if _h is None or not hasattr(_h, "combat_k1_next"):
        pytest.skip("native K1 bindings not built")
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()


#: Getters a scene leaves no live object for: the motion scene has no AI
#: and fires nothing, so no torpedo (golden_fight._motion_branches: "no
#: weapon rows").
_ABSENT = {"motion_branches": {("engine.appc.ai", "GetShip")}}


@pytest.mark.parametrize("scene", _SCENES)
def test_stock_scene_objects_agree(scene, _scene_env):
    from tests.helpers import golden_fight
    getters = _getters()
    owners = tuple({g[0] for g in getters})
    # Only the scene's own objects and the process singletons it runs on
    # (App.g_kTimerManager, ...): one an earlier test left alive (a holder
    # it outlived) must not fail this one. Held in a list for the walk, so
    # no id() of theirs is reused by a scene object.
    gc.collect()
    singletons = {id(v) for v in vars(App).values()}
    earlier = [o for o in gc.get_objects()
               if isinstance(o, owners) and id(o) not in singletons]
    earlier_ids = {id(o) for o in earlier}
    golden_fight.run_scene(scene, "native")
    seen = {}
    # Each getter's outcomes over the scene's objects, as a set of labels
    # (:func:`_label`): which objects the walk meets, and in what order, is
    # the process's history (gc's), so the set each getter gave is
    # recorded. Recording, each object's C outcome is also the body's.
    kinds, py_kinds = {}, {}
    for o in gc.get_objects():
        if not isinstance(o, owners) or id(o) in earlier_ids:
            continue
        for owner, meth, attr, body in getters:
            if not isinstance(o, owner) or \
                    _definer(type(o), meth) is not owner:
                continue
            where = (scene, type(o).__qualname__, meth)
            key = "%s.%s" % (owner.__qualname__, meth)
            got = [ans.canon(_label(_outcome(call, o), o, attr))
                   for call in (operator.methodcaller(meth),
                                lambda x: getattr(x, meth)())]
            kinds.setdefault(key, set()).update(got)
            if ans.recording():
                py = ans.canon(_label(_outcome(body, o), o, attr))
                assert got == [py, py], (where, got, py)
                py_kinds.setdefault(key, set()).add(py)
            seen[(owner, meth)] = seen.get((owner, meth), 0) + 1
    ans.hold("outcome kinds", {k: kinds[k] for k in sorted(kinds)},
             lambda: {k: py_kinds[k] for k in sorted(py_kinds)})
    # Every getter met at least one live object of the scene.
    absent = _ABSENT.get(scene, set())
    assert set(seen) == {(c, m) for c, m, _a, _b in getters
                         if (c.__module__, m) not in absent}, seen
    um = App.g_kUtopiaModule
    # Since Stage 8a get_time is a fixed C getter over the timer table's
    # double, a fresh float per call: the label compares its bits.
    ans.hold("GetGameTime", _time_label(_outcome(type(um).GetGameTime, um)),
             lambda: _time_label(_outcome(oracle.game_time_body(App), um)),
             where=scene)


# ── review focus 2-4 ────────────────────────────────────────────────────────

def test_a_missing_attribute_raises_the_bodys_error():
    from engine.appc.ships import ShipClass
    from engine.core.ids import TGObject
    o = TGObject.__new__(TGObject)
    with pytest.raises(AttributeError) as c_err:
        o.GetObjID()

    def body_error(body, obj):
        with pytest.raises(AttributeError) as py_err:
            body(obj)
        return (str(py_err.value), py_err.value.name)
    # Python's own message since Stage 4d (the catch-all raised a bare
    # AttributeError("_obj_id")); the same in both, and the same name.
    ans.hold("GetObjID", (str(c_err.value), c_err.value.name),
             lambda: body_error(oracle.TGObject_GetObjID, o))
    assert c_err.value.name == "_obj_id"
    # A ship no __init__ ran on reads its record's defaults (THE PARKED
    # RECORD, made with every family default: C runtime phase 2 Task 13 fix
    # round 1), never an attribute: no AI.
    s = ShipClass.__new__(ShipClass)
    assert ShipClass.GetAI(s) is None
    # The App.py event shim lost its catch-all __getattr__ (Stage 4d): the
    # missing slot raises in both, as the body always would on a TGObject.
    e = App._TGIntEvent.__new__(App._TGIntEvent)
    with pytest.raises(AttributeError) as c_err:
        e.GetSource()
    ans.hold("GetSource", (str(c_err.value), c_err.value.name),
             lambda: body_error(oracle._TGTypedEvent_GetSource, e))


@pytest.mark.parametrize("index", range(len(_SPEC)))
def test_an_assignment_on_the_class_steers_every_caller(index, monkeypatch):
    owner, meth, attr, body = _getters()[index]
    installed = owner.__dict__[meth]
    o = owner.__new__(owner)
    o.__dict__[attr] = real = object()
    marker = object()
    monkeypatch.setattr(owner, meth, lambda self: marker)
    assert getattr(o, meth)() is marker
    assert operator.methodcaller(meth)(o) is marker   # a C caller
    assert getattr(type(o), meth)(o) is marker
    monkeypatch.undo()
    assert owner.__dict__[meth] is installed
    assert getattr(o, meth)() is real
    _assert_same(meth, ("value", getattr(o, meth)()),
                 lambda: ("value", body(o)), o, attr, (owner, meth))


# ── GetGameTime ─────────────────────────────────────────────────────────────

class _FakeManager:
    def __init__(self, t):
        self.t = t

    def get_time(self):
        return self.t


def _utopia():
    """A fresh UtopiaModule: App.g_kUtopiaModule may carry an instance
    attribute a test's monkeypatch.undo() left (it sets back the bound
    method it read)."""
    return App._UtopiaModule()


def test_game_time_is_the_bodys(monkeypatch):
    um = _utopia()
    monkeypatch.setattr(App.g_kTimerManager, "_time", 12.5)
    # == not `is`: since Stage 8a get_time is a fixed C getter over the
    # timer table's double, a fresh float per call (the body's call is the
    # same call, so the two cannot differ otherwise).
    ans.hold("GetGameTime", um.GetGameTime(),
             lambda: oracle.game_time_body(App)(um))
    assert um.GetGameTime() == 12.5


def test_game_time_reads_the_manager_at_call_time(monkeypatch):
    um = _utopia()
    fake = _FakeManager(object())
    monkeypatch.setattr(App, "g_kTimerManager", fake)
    assert um.GetGameTime() is fake.t
    # The body's answer was the manager's own `t` (by identity).
    _assert_same("GetGameTime", ("value", um.GetGameTime()),
                 lambda: ("value", oracle.game_time_body(App)(um)),
                 fake, "t", "fake manager")
    fake.get_time = lambda: "instance"        # the manager's own attribute
    assert um.GetGameTime() == "instance"
    ans.hold("GetGameTime", um.GetGameTime(),
             lambda: oracle.game_time_body(App)(um))


def test_game_time_follows_a_patched_get_time(monkeypatch):
    from engine.appc.timers import TGTimerManager
    um = _utopia()
    monkeypatch.setattr(TGTimerManager, "get_time", lambda self: "patched")
    assert um.GetGameTime() == "patched"


def test_game_time_without_the_global_raises_the_bodys_name_error(monkeypatch):
    um = _utopia()
    monkeypatch.delattr(App, "g_kTimerManager")
    c = _outcome(type(um).GetGameTime, um)
    ans.hold("GetGameTime", c,
             lambda: _outcome(oracle.game_time_body(App), um))
    assert c[1] is NameError and c[3] == "g_kTimerManager", c


def test_game_time_can_be_patched_on_the_instance_and_the_class(monkeypatch):
    um = _utopia()
    monkeypatch.setattr(um, "GetGameTime", lambda: 42.5)
    assert um.GetGameTime() == 42.5
    other = _utopia()
    monkeypatch.setattr(App._UtopiaModule, "GetGameTime", lambda self: 7.0)
    assert other.GetGameTime() == 7.0


# ── every entry point installs them ─────────────────────────────────────────

_CHECK = """
    import sys
    from engine.appc import c_getters
    assert len(c_getters.INSTALLED) == %d, c_getters.INSTALLED
    for cls, meth, _attr in c_getters.INSTALLED:
        kind = type(cls.__dict__[meth]).__name__
        assert kind == "method_descriptor", (cls, meth, kind)
    import App
    assert App.__file__ == %r, App.__file__
    print("OK", sys.modules["App"].__name__)
"""

_ENTRY_POINTS = {
    # A bare `import App`.
    "bare": "import App\n",
    # The game: the host imports engine.host_loop, which imports App.
    "game": "import engine.host_loop\nassert 'App' in sys.modules\n",
    # The headless harness: setup_sdk(), then run_mission's `import App`.
    "harness": ("from tools import mission_harness\n"
                "mission_harness.setup_sdk()\nimport App\n"),
    # pytest: conftest's pytest_configure, then its fixtures' `import App`.
    "conftest": ("import tests.conftest as c\n"
                 "class _Cfg:\n"
                 "    def addinivalue_line(self, *a):\n"
                 "        pass\n"
                 "c.pytest_configure(_Cfg())\nimport App\n"),
}


@pytest.mark.parametrize("entry", sorted(_ENTRY_POINTS))
def test_every_entry_point_installs_the_getters(entry):
    root = os.path.dirname(os.path.abspath(App.__file__))
    code = "import sys\n" + _ENTRY_POINTS[entry] + textwrap.dedent(
        _CHECK % (len(c_getters.INSTALLED), App.__file__))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (entry, r.stdout[-2000:], r.stderr[-4000:])
    assert "OK App" in r.stdout, r.stdout[-2000:]


# ── the import-time window (Task 3 ruling A) ────────────────────────────────

# Each defining module installs its class's getters right after the class
# body, so no getter is ever missing while engine modules build objects at
# import (characters.py's _NULL_MENU registers a mirror row, calling
# GetObjID). With the getter missing, the call reaches the class's
# __getattr__ (TGObject's, the App.py shims'), which hands back a stub (the
# two classes with no __getattr__ would raise and fail the import). The
# probe records every such call, then checks _NULL_MENU's row holds its real
# obj_id (it held the stub's 0 when the install ran at App's end). Since
# Stage 7a (D1, §2.2) an object built before the first configure() has no
# row yet, only a pending entry: the harness configures, a bare `import App`
# and the game's import do not, so there the probe asserts the menu is
# pending, then configures to give it its row.
_WINDOW_PROBE = """
    import sys
    NAMES = %r
    hits = []

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code.co_name == "__getattr__":
            name = frame.f_locals.get("name")
            if name in NAMES:
                caller = frame.f_back
                hits.append((name, caller.f_code.co_filename, caller.f_lineno))

    sys.setprofile(prof)
    %s
    sys.setprofile(None)
    assert hits == [], hits
    import _dauntless_host as h
    from engine.appc import characters, native_combat
    menu = characters._NULL_MENU
    assert (h.handle_of(menu) is not None) == %r, sorted(menu.__dict__)
    if h.handle_of(menu) is None:
        ent = [k for o, k in h.test_pending_rows() if o is menu]
        assert ent == ["Object"], ent
        native_combat.configure()
    row = h.combat_dump(h.handle_of(menu))
    assert row["obj_id"] == menu.__dict__["_obj_id"], (row["obj_id"], menu.__dict__)
    print("OK window")
"""

#: entry -> (its code, whether it has configured the mirror by its end).
_WINDOW_ENTRIES = {
    "bare": ("import App", False),
    "game": ("import engine.host_loop", False),
    "harness": ("from tools import mission_harness; "
                "mission_harness.setup_sdk(); import App", True),
}


@pytest.mark.parametrize("entry", sorted(_WINDOW_ENTRIES))
def test_no_getter_is_called_before_its_install(entry):
    names = sorted({m for _mod, _c, m, _a in _SPEC} | {"GetGameTime"})
    entry_code, configured = _WINDOW_ENTRIES[entry]
    code = textwrap.dedent(_WINDOW_PROBE) % (names, entry_code, configured)
    root = os.path.dirname(os.path.abspath(App.__file__))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (entry, r.stdout[-2000:], r.stderr[-4000:])
    assert "OK window" in r.stdout, r.stdout[-2000:]
