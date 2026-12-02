"""The Object row's `obj_iid` and its one door (native App layer Stage 9+10
Task A1; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§4.2 A1, §4.4, §15 item 3; our design).

The single writer of `obj_iid` is a ``TrackedInstances`` built with
``owns_rows=True``: every mutating door (``__setitem__``, ``__delitem__``,
``pop``, ``popitem``, ``clear``, ``update``, ``setdefault``, ``|=``) writes the
row of each key that has one. At most one owning map is live: a new one
clears the iids the previous owner wrote, then takes over. The session map
(``MissionSession.ship_instances``) is the owner; ``render_instances`` is not
the source (it keeps a stale iid after a teardown pop by design).

The encoding (our design, K2's iids rule): -1 none (no entry, or a None
value); an ``InstanceId`` packs as ``(index << 32) | generation``; any other
value (a test's int) is -2, "present but not an InstanceId".

Pinned here: the three new fields' names and defaults; every door; a plain
map and a non-owning map write nothing; the owner takeover; a clone of the
owner is not the owner; the audit -- the owner equals the rows -- after a
scripted realise (``realize_set_objects``), a set teardown
(``teardown_set_objects``), a removal sweep (``_reconcile_runtime_instances``)
and a clear (``MissionSession.teardown``). Boots nothing."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import copy

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from tests.helpers.row_read import get as _get_row
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass
from engine.core import tracked_instances as ti
from engine.core.tracked_instances import TrackedInstances
from tests.helpers import fake_instances
from tests.helpers.rowless import forget_row


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    made = []
    _created[:] = []
    yield made
    for iid in _created:
        _h.destroy_instance(iid)
    _created[:] = []
    nc.drain()
    nc.reset()


_created: list = []


def _iid():
    """A real renderer InstanceId (model handle 0: no asset is loaded)."""
    iid = _h.create_instance(0)
    _created.append(iid)
    return iid


def _code(iid) -> int:
    return (iid.index << 32) | iid.generation


def _ship(name="Ship"):
    s = ShipClass()
    s.SetName(name)
    assert handle_of(s) is not None
    return s


def _get(obj, name):
    return _get_row(handle_of(obj), name)


def _row_iid(obj) -> int:
    return _get(obj, "obj_iid")


# ── the fields ──────────────────────────────────────────────────────────────

def test_the_three_fields_are_object_int_fields_with_their_defaults():
    s = _ship()
    row = _h.combat_dump(handle_of(s))
    for name in ("obj_iid", "obj_deleted", "obj_eligible"):
        assert type(row[name]) is int, name
    assert _get(s, "obj_iid") == -1
    assert _get(s, "obj_deleted") == 0
    assert _get(s, "obj_eligible") == 0


def test_the_row_read_rejects_a_stale_handle():
    s = _ship()
    h = handle_of(s)
    assert _get_row(h, "obj_iid") == -1
    # A stale handle: the row is gone after the wipe.
    forget_row(s)
    with pytest.raises(ValueError):
        _get_row(h, "obj_iid")


# ── the doors ───────────────────────────────────────────────────────────────

def _owner(mapping=None) -> TrackedInstances:
    m = TrackedInstances(owns_rows=True)
    for k, v in (mapping or {}).items():
        m[k] = v
    return m


def test_setitem_writes_the_packed_instance_and_overwrite_rewrites():
    s = _ship()
    m = _owner()
    a, b = _iid(), _iid()
    m[s] = a
    assert _row_iid(s) == _code(a)
    m[s] = b
    assert _row_iid(s) == _code(b)


def test_a_value_that_is_not_an_instance_id_reads_minus_two_and_none_minus_one():
    s, t = _ship("S"), _ship("T")
    m = _owner()
    m[s] = 7
    m[t] = None
    assert _row_iid(s) == -2
    assert _row_iid(t) == -1


def test_delitem_pop_and_popitem_write_minus_one():
    s, t, u = _ship("S"), _ship("T"), _ship("U")
    m = _owner({s: _iid(), t: _iid(), u: _iid()})
    assert all(_row_iid(x) >= 0 for x in (s, t, u))
    del m[s]
    assert _row_iid(s) == -1
    assert m.pop(t) is not None
    assert _row_iid(t) == -1
    assert m.pop(t, None) is None          # absent: nothing to write
    k, _v = m.popitem()
    assert k is u and _row_iid(u) == -1


def test_clear_writes_minus_one_for_every_key():
    s, t = _ship("S"), _ship("T")
    m = _owner({s: _iid(), t: _iid()})
    assert _row_iid(s) >= 0 and _row_iid(t) >= 0
    m.clear()
    assert _row_iid(s) == -1 and _row_iid(t) == -1


def test_update_setdefault_and_ior_write_each_key():
    s, t, u, v = _ship("S"), _ship("T"), _ship("U"), _ship("V")
    a, b, c, d = _iid(), _iid(), _iid(), _iid()
    m = _owner()
    m.update({s: a}, )
    m.update([(t, b)])
    assert _row_iid(s) == _code(a) and _row_iid(t) == _code(b)
    assert m.setdefault(u, c) is c
    assert _row_iid(u) == _code(c)
    assert m.setdefault(u, d) is c         # present: unchanged
    assert _row_iid(u) == _code(c)
    m |= {v: d, s: b}
    assert _row_iid(v) == _code(d) and _row_iid(s) == _code(b)


def test_a_key_without_a_row_is_kept_and_written_nowhere():
    class _Plain:
        pass
    p = _Plain()
    bystander = _ship()
    m = _owner()
    written = set(ti._written)
    m[p] = _iid()
    assert p in m
    assert ti._written == written          # no row handle was recorded
    assert _row_iid(bystander) == -1       # and no other row was touched
    del m[p]
    assert p not in m
    assert ti._written == written


def test_a_subclass_of_instance_id_reads_as_one():
    """K2's rule is isinstance (combat_k2_begin, k2_beam_bindings.cc; its
    body kbind's, kernel_bindings.cc): the row agrees, so a subclass is
    packed, not -2."""
    class _Sub(_h.InstanceId):
        pass
    sub = _Sub()                           # InstanceId() is (0, 0)
    assert (sub.index, sub.generation) == (0, 0)
    s = _ship()
    m = _owner()
    m[s] = sub
    assert _row_iid(s) == 0                # not -2


def test_a_plain_or_non_owning_map_writes_nothing():
    s = _ship()
    TrackedInstances()[s] = _iid()
    assert _row_iid(s) == -1
    fake_off = TrackedInstances({s: _iid()})
    fake_off[s] = _iid()
    assert _row_iid(s) == -1


def test_construction_with_items_writes_them():
    s = _ship()
    a = _iid()
    TrackedInstances({s: a}, owns_rows=True)
    assert _row_iid(s) == _code(a)


def test_a_new_owner_clears_the_previous_owners_iids_then_takes_over():
    s, t = _ship("S"), _ship("T")
    a, b = _iid(), _iid()
    old = _owner({s: a, t: b})
    new = _owner({t: a})
    assert _row_iid(s) == -1               # the old owner's, cleared
    assert _row_iid(t) == _code(a)         # the new owner's
    old[s] = b                             # no longer the owner: no write
    del old[t]
    assert _row_iid(s) == -1 and _row_iid(t) == _code(a)
    assert ti.owner() is new


def test_a_takeover_skips_a_row_freed_since_the_old_owner_wrote_it():
    s, t = _ship("S"), _ship("T")
    old = _owner({s: _iid(), t: _iid()})
    h = handle_of(s)
    forget_row(s)                       # row-less via forget_rows
    assert h in ti._written
    new = _owner()                      # its stale handle: no raise
    assert ti.owner() is new and not ti._written
    assert _row_iid(t) == -1            # t's fresh row: never written
    del old


def test_a_clone_of_the_owner_is_not_the_owner():
    s = _ship()
    a, b = _iid(), _iid()
    m = _owner({s: a})
    # A shallow copy (the same keys; it is filled through __setitem__
    # before its __dict__ is restored, as an unpickle is).
    clone = copy.copy(m)
    assert type(clone) is TrackedInstances and clone[s] is a
    assert _row_iid(s) == _code(a)
    clone[s] = b
    clone.clear()
    assert _row_iid(s) == _code(a)
    assert ti.owner() is m


def test_fake_instances_make_builds_an_owner():
    s = _ship()
    a = _iid()
    m = fake_instances.make({s: a})
    assert ti.owner() is m and _row_iid(s) == _code(a)


def test_the_session_map_is_the_owner():
    from engine import host_loop as hl
    sess = hl.MissionSession(mission_name="t")
    assert type(sess.ship_instances) is TrackedInstances
    assert ti.owner() is sess.ship_instances


# ── the audit: the owner equals the rows after each host_loop site ──────────

class _FakeRenderer:
    """test_reconcile_runtime_ships's renderer, handing out REAL InstanceIds
    (model handle 0: no asset loaded) so the rows hold packed values."""

    def __init__(self):
        self.destroyed = []

    def load_model(self, path, search, texture_replacements=None, decals=None,
                   scale=1.0, geosphere=False):
        return 100

    def model_aabb(self, h):
        return ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))

    def create_instance(self, h):
        return _iid()

    def destroy_instance(self, iid):
        self.destroyed.append(iid)

    def set_world_transform(self, iid, m):
        pass

    def set_rim_eligible(self, iid, b):
        pass

    def set_surface_rock(self, iid, rock):
        pass

    def set_rim_strength(self, iid, s):
        pass

    def set_instance_atmosphere(self, iid, params):
        pass

    def set_instance_surface(self, iid, params):
        pass


def _audit() -> int:
    """Every live Object row's obj_iid equals the owner's entry for its
    object (-1 for none); returns how many rows hold an instance."""
    owner = ti.owner()
    assert owner is not None
    object_kind = _h.combat_kinds()["Object"]
    held = 0
    for h, obj in _h.combat_row_objects():
        if h >> nc._KIND_SHIFT != object_kind:
            continue
        got = _get_row(h, "obj_iid")
        want = (ti._code(dict.get(owner, obj)) if obj in owner else -1)
        assert got == want, (obj, got, want)
        held += got >= 0
    return held


def _make_set(name):
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def _add_ship(s, name):
    ship = App.ShipClass_Create()
    ship.SetName(name)
    s.AddObjectToSet(ship, name)
    return ship


@pytest.fixture
def scene(monkeypatch):
    from engine import host_loop as hl
    monkeypatch.setattr(hl, "_ship_nif_path", lambda ship, **k: "fake.nif")
    App.g_kSetManager.DeleteAllSets()
    yield hl
    App.g_kSetManager.DeleteAllSets()


def test_audit_after_realise_teardown_sweep_and_clear(scene):
    hl = scene
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    a, b, c = _add_ship(s, "a"), _add_ship(s, "b"), _add_ship(s, "c")
    sess = hl.MissionSession(mission_name="t")
    r = _FakeRenderer()

    hl.realize_set_objects(sess, s, r)              # the realise site
    assert _audit() == 3

    s.RemoveObjectFromSet("c")                      # the removal sweep
    hl._reconcile_runtime_instances(sess, r)
    assert c not in sess.ship_instances and _row_iid(c) == -1
    assert _audit() == 2

    hl.teardown_set_objects(sess, s, r)             # the set teardown
    assert _row_iid(a) == -1 and _row_iid(b) == -1
    assert _audit() == 0

    hl.realize_set_objects(sess, s, r)              # again, then the clear
    assert _audit() == 2
    sess.teardown(r)
    assert _row_iid(a) == -1 and _row_iid(b) == -1
    assert _audit() == 0


def test_audit_after_a_new_session_takes_over(scene):
    hl = scene
    s = _make_set("S")
    App.g_kSetManager.MakeRenderedSet("S")
    a = _add_ship(s, "a")
    old = hl.MissionSession(mission_name="old")
    r = _FakeRenderer()
    hl.realize_set_objects(old, s, r)
    assert _row_iid(a) >= 0
    new = hl.MissionSession(mission_name="new")     # the swap's new session
    assert _row_iid(a) == -1 and _audit() == 0
    old.teardown(r)                                 # the old one, after
    assert _audit() == 0
    hl.realize_set_objects(new, s, r)
    assert _audit() == 1


# ── the player handle: every change of Game.GetPlayer() pushes it ───────────
#
# HIT_PRESENT's camera kick reads the mirror global `player_handle`
# (combat_set_player). GetPlayer() is the current game's `_player`, so it
# changes only where `_player` is written on the current game or the current
# game is switched; each such door pushes (native_combat.push_player), and so
# does the player's row registering. A1 found no door missing; the guard
# below keeps the writes to the known doors.

def _player_global() -> int:
    return _h.combat_dump_globals()["player_handle"]


@pytest.fixture
def no_game():
    from engine.core import game
    saved = game._current_game
    game._set_current_game(None)
    yield game
    game._set_current_game(saved)


def test_game_set_current_player_with_no_game_pushes(no_game):
    s = _ship()
    assert _player_global() == -1
    App.Game_SetCurrentPlayer(s)            # builds the Game lazily
    assert _player_global() == handle_of(s)
    no_game.Game_GetCurrentGame().SetCurrentPlayer(None)
    assert _player_global() == -1


def test_release_previous_game_pushes_no_player(no_game):
    from engine import host_loop as hl
    s = _ship()
    g = no_game.Game()
    no_game._set_current_game(g)
    g.SetPlayer(s)
    assert _player_global() == handle_of(s)
    hl.release_previous_game()
    assert g.GetPlayer() is None and _player_global() == -1


def test_a_player_whose_row_registers_later_is_pushed(no_game):
    s = _ship()
    forget_row(s)                           # row-less via forget_rows
    g = no_game.Game()
    no_game._set_current_game(g)
    g.SetPlayer(s)
    assert _player_global() == -1
    nc.register(s, "Object")
    assert _player_global() == handle_of(s)


def _writes_in(tree, rel):
    """{(rel, enclosing function)} of every write of a `_player` attribute
    (or `__dict__["_player"]`, or setattr(x, "_player", ...)) and of
    `_current_game` (a global, a module attribute or a setattr), through
    plain, augmented, annotated and tuple / list / starred targets."""
    import ast
    found = set()

    def target_hits(t, fn):
        if isinstance(t, (ast.Tuple, ast.List)):
            return any(target_hits(e, fn) for e in t.elts)
        if isinstance(t, ast.Starred):
            return target_hits(t.value, fn)
        if isinstance(t, ast.Attribute):
            return t.attr in ("_player", "_current_game")
        if isinstance(t, ast.Subscript):
            return (isinstance(t.slice, ast.Constant)
                    and t.slice.value == "_player")
        # The module's own initial `_current_game = None` is no write.
        return isinstance(t, ast.Name) and t.id == "_current_game" and bool(fn)

    def visit(node, fn):
        for child in ast.iter_child_nodes(node):
            name = fn
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            if isinstance(child, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = (child.targets if isinstance(child, ast.Assign)
                           else [child.target])
                if any(target_hits(t, name) for t in targets):
                    found.add((rel, name))
            if (isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Name)
                    and child.func.id == "setattr" and len(child.args) >= 2
                    and isinstance(child.args[1], ast.Constant)
                    and child.args[1].value in ("_player", "_current_game")):
                found.add((rel, name))
            visit(child, name)
    visit(tree, None)
    return found


def _player_writes():
    """`_writes_in` over engine/ and the root shims."""
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    files = sorted((root / "engine").rglob("*.py")) + sorted(root.glob("*.py"))
    found = set()
    for path in files:
        found |= _writes_in(ast.parse(path.read_text(encoding="utf-8")),
                            path.relative_to(root).as_posix())
    return found


@pytest.mark.parametrize("src", [
    "def f(g):\n    game._current_game = g\n",
    "def f(a, s):\n    a, s._player = 1, 2\n",
    "def f(s):\n    (x, [y, s._player]) = 1, (2, 3)\n",
    "def f(s):\n    *a, s._player = [1, 2]\n",
    "def f(s):\n    setattr(s, '_player', 1)\n",
    "def f(m):\n    setattr(m, '_current_game', None)\n",
    "def f(s):\n    s.__dict__['_player'] = 1\n",
    "def f(s):\n    s._player += 1\n",
    "def f():\n    global _current_game\n    _current_game = 1\n",
])
def test_the_player_guard_catches_every_write_form(src):
    import ast
    assert _writes_in(ast.parse(src), "x.py") == {("x.py", "f")}


def test_the_player_guard_ignores_reads_and_other_names():
    import ast
    src = ("def f(s):\n    y = s._player\n    s._other = 1\n"
           "    setattr(s, '_x', 1)\n    getattr(s, '_player')\n")
    assert _writes_in(ast.parse(src), "x.py") == set()


def test_the_player_is_written_only_at_the_pushing_doors():
    assert _player_writes() == {
        ("engine/core/game.py", "_set_current_game"),   # pushes
        ("engine/core/game.py", "__init__"),            # not current yet
        ("engine/core/game.py", "SetPlayer"),           # pushes if current
        # The field, then _set_current_game(None), which pushes -1.
        ("engine/host_loop.py", "release_previous_game"),
    }


def test_a_key_with_a_row_of_another_kind_writes_no_iid():
    """The door writes the Object row of a key only: a key whose row is of
    another kind (a subsystem's) is no Object (the deleted
    native_combat.slot's rule, kept inline as _object_handle since T20 slice
    20-Z; review Y Z6a): nothing is written or remembered for it, and the
    render roster gets it as a key with no Object row."""
    from engine.appc.subsystems import ShipSubsystem
    sub = ShipSubsystem("Not an object")
    h = handle_of(sub)
    assert h is not None
    m = _owner()
    m[sub] = _iid()
    assert h not in ti._written
    assert ti._object_handle(nc, sub) is None
    del m[sub]
