"""The native handle -> object table (Stage 7e Task 3; spec
docs/superpowers/specs/2026-11-18-native-app-stage7e-row-tokens-design.md
§2.2; C runtime phase 2 Task 5).

ONE table, owned by C++, for every row kind: a row's entry is a back-pointer
to its object (a NativeBase: native/src/host/native_base.h) that owns
nothing -- a callback-less weak reference the collector does not track --
set at registration with the object's handle (``combat_row_bind``) and
cleared by CPython at the object's death. It replaced (Stage 7e)
``native_combat._registry`` (a
WeakValueDictionary: a KeyedRef a row) and aitree's row table (AI rows'
second weakref). Every handle -> object read goes through it:
``_dauntless_host.combat_row_object(h)`` from Python (``native_combat.
row_object``), its C++ inline for the native readers (the AI roster, the
owned-ref member lists, the queue entries' resolver, the AI walk's
``live_object``).

The lookup answers the object while it is alive and its row is the one
the handle names, and None otherwise: after the object's death (before the
drain too: the weak reference is dead), after its row's release or free,
after forget_rows, and for a stale generation (an index freed and reused
names the new row only).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import weakref

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import row_read  # noqa: E402

KINDS = ("Object", "Subsystem", "AiNode", "Condition")
_INDEX = 0xFFFFFFFF


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    gc.collect()
    nc.drain()
    yield
    nc.reset()


def _make(kind):
    if kind == "Object":
        from engine.appc.objects import ObjectClass
        return ObjectClass()
    if kind == "Subsystem":
        from engine.appc.subsystems import SensorSubsystem
        return SensorSubsystem("Table")
    if kind == "AiNode":
        from engine.appc.ai import PlainAI
        return PlainAI()
    from engine.appc.ai import TGCondition
    return TGCondition()


def _forget_id(obj):
    from engine.core import ids
    get = getattr(obj, "GetObjID", None)
    if get is not None:
        ids.unregister(get())


def _h_of(obj):
    return handle_of(obj)


def test_the_weak_value_dictionary_is_gone():
    assert not hasattr(nc, "_registry")


@pytest.mark.parametrize("kind", KINDS)
def test_a_live_row_finds_its_object(kind):
    obj = _make(kind)
    h = _h_of(obj)
    assert _h.combat_row_object(h) is obj
    assert nc.row_object(h) is obj
    assert (h, obj) in nc.row_objects()


def test_no_handle_finds_nothing():
    assert _h.combat_row_object(-1) is None
    assert _h.combat_row_object(-2) is None
    assert _h.combat_row_object(0x7FFFFFFF) is None


@pytest.mark.parametrize("kind", KINDS)
def test_a_dead_object_is_not_found_before_the_drain(kind):
    obj = _make(kind)
    h = _h_of(obj)
    _forget_id(obj)
    ref = weakref.ref(obj)
    del obj
    gc.collect()
    assert ref() is None
    assert row_read.live(h)                      # the row waits for the drain
    assert _h.combat_row_object(h) is None
    assert h not in [e[0] for e in nc.row_objects()]
    nc.drain()
    assert not row_read.live(h)
    assert _h.combat_row_object(h) is None


@pytest.mark.parametrize("kind", KINDS)
def test_a_freed_row_of_a_living_object_is_not_found(kind):
    """The row released while the object lives (native_release: the
    failed-registration path): the free is recorded and the back-pointer
    cleared at once; the row is freed at the drain; its handle names
    nothing from the release on."""
    obj = _make(kind)
    h = _h_of(obj)
    _h.native_release(obj)
    assert _h.combat_row_object(h) is None  # recorded, not yet applied
    assert row_read.live(h)
    nc.drain()
    assert not row_read.live(h)
    assert _h.combat_row_object(h) is None
    assert h not in [e[0] for e in nc.row_objects()]


@pytest.mark.parametrize("kind", ("Object", "Subsystem"))
def test_forget_rows_empties_the_table(kind):
    objs = [_make(kind) for _ in range(3)]
    handles = [_h_of(o) for o in objs]
    nc.forget_rows()
    assert [_h.combat_row_object(h) for h in handles] == [None] * 3
    # Only native-object records stay: property templates (C runtime
    # phase 2 Task 7) and AI nodes and conditions (Task 17) are not
    # mirror rows.
    native = {nc._kind(k) for k in ("Property", "AiNode", "Condition")}
    assert [o for h, o in nc.row_objects()
            if (h >> nc._KIND_SHIFT) not in native] == []
    _h.combat_clear()
    nc.configure({})


@pytest.mark.parametrize("kind", ("AiNode", "Condition"))
def test_forget_rows_keeps_an_ai_record_in_the_table(kind):
    """Task 17: an AI node or condition IS its record; the test wipe
    leaves it, and the table still finds it."""
    obj = _make(kind)
    h = _h_of(obj)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    assert _h.combat_row_object(h) is obj


def test_forget_rows_keeps_a_property_templates_record():
    """C runtime phase 2 Task 7: a template's record outlives the per-test
    wipe, in the table under the same handle."""
    from engine.appc.properties import HullProperty
    prop = HullProperty("kept")
    h = _h.handle_of(prop)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    assert _h.handle_of(prop) == h
    assert _h.combat_row_object(h) is prop


@pytest.mark.parametrize("kind", KINDS)
def test_a_stale_generation_finds_only_the_new_row(kind):
    """An index freed and reused: the old handle names nothing, the new one
    its own object."""
    old = _make(kind)
    old_h = _h_of(old)
    _forget_id(old)
    del old
    gc.collect()
    nc.drain()
    later = [_make(kind) for _ in range(4)]
    reused = [o for o in later if _h_of(o) & _INDEX == old_h & _INDEX]
    assert len(reused) == 1
    new_h = _h_of(reused[0])
    assert new_h != old_h
    assert _h.combat_row_object(old_h) is None
    assert _h.combat_row_object(new_h) is reused[0]


class _Held(_h.NativeBase):
    """A bare row owner (the table binds only a NativeBase)."""


_PROPERTY, _AMMO = 2, 5     # mirror.h Kind


def _gen(h):
    return (h >> 32) & 0xFFFFFF        # 24 bits (mirror.h THE HANDLE LAYOUT)


def _rows_sharing_index_and_generation():
    """Two LIVE raw rows, a Property and an Ammo, whose handles differ only
    in the kind bits. Returns (property handle, ammo handle).

    Rows are made in both tables until a pair shares its INDEX; then the
    row with the lower generation is freed and made again until the two
    generations meet (a free pushes the index on the back of its table's
    free list and the next make pops it, two generations on; a live row's
    generation is always even). The rest are freed.

    The generations are matched, never assumed: the mirror's tables keep
    their slots and generations for the whole process, through
    combat_clear too (the per-test reset; a handle from before a clear
    must stay stale after it, mirror_test ClearInvalidatesAll), so after a
    test that made many rows of one kind (a 208-ship scene: 7072 Property
    slots, 208 Ammo) the two tables' fresh slots no longer line up."""
    made = {_PROPERTY: [], _AMMO: []}
    seen = {_PROPERTY: {}, _AMMO: {}}
    pair = None
    for _ in range(1 << 16):
        for kind, other in ((_PROPERTY, _AMMO), (_AMMO, _PROPERTY)):
            h = _h.combat_register(kind)
            made[kind].append(h)
            seen[kind][h & _INDEX] = h
            o = seen[other].get(h & _INDEX)
            if o is not None and pair is None:
                pair = (h, o) if kind == _PROPERTY else (o, h)
        if pair is not None:
            break
    assert pair is not None
    for hs in made.values():
        for h in hs:
            if h not in pair:
                _h.combat_unregister(h)
    hp, ha = pair
    while _gen(hp) != _gen(ha):
        kind, low_h = ((_PROPERTY, hp) if _gen(hp) < _gen(ha)
                       else (_AMMO, ha))
        _h.combat_unregister(low_h)
        again = _h.combat_register(kind)
        assert again & _INDEX == low_h & _INDEX
        assert _gen(again) == _gen(low_h) + 2
        if kind == _PROPERTY:
            hp = again
        else:
            ha = again
    return hp, ha


def test_two_live_rows_of_different_kinds_at_one_index_each_find_their_own():
    """THE GENERATION RULE includes the kind: a Property row and an Ammo row
    with the same index and generation are two entries; each lookup answers
    its own object."""
    hp, ha = _rows_sharing_index_and_generation()
    try:
        assert hp != ha and hp & _INDEX == ha & _INDEX
        low = (1 << nc._KIND_SHIFT) - 1
        assert hp & low == ha & low
        p, a = _Held(), _Held()
        _h.combat_row_bind(hp, p)
        _h.combat_row_bind(ha, a)
        assert _h.combat_row_object(hp) is p
        assert _h.combat_row_object(ha) is a
    finally:
        _h.combat_unregister(hp)
        _h.combat_unregister(ha)
    assert _h.combat_row_object(hp) is None
    assert _h.combat_row_object(ha) is None


# ── Binding refuses what is not a live mirror row (review M2) ───────────────

def test_a_bind_refuses_a_handle_that_is_no_live_row():
    """combat_row_bind binds only a live mirror row: a never-made index (no
    huge resize), a freed handle and a negative one raise ValueError and
    leave nothing behind."""
    sub = _make("Subsystem")
    h = _h_of(sub)
    kind = h >> nc._KIND_SHIFT
    low = (1 << nc._KIND_SHIFT) - 1
    never = (kind << nc._KIND_SHIFT) | (h & ~_INDEX & low) | 0xFFFFFFF0
    freed = _h.combat_register(_AMMO)
    _h.combat_unregister(freed)
    target = _Held()
    for bad in (never, freed, -1, -5):
        with pytest.raises(ValueError):
            _h.combat_row_bind(bad, target)
        assert _h.combat_row_object(bad) is None
        assert _h.handle_of(target) is None
    assert _h.combat_row_object(h) is sub   # the live row untouched


def test_a_lookup_out_of_int64_range_finds_nothing():
    """As `_registry.get` answered (review M6): None, never OverflowError."""
    for h in (1 << 63, 1 << 70, -(1 << 63) - 1, -(1 << 80)):
        assert _h.combat_row_object(h) is None


# ── A collection inside a bind that empties the table (review M1) ───────────

_REENTRANT_BIND = """
import gc
import _dauntless_host as _h

class Victim(_h.NativeBase):
    pass

class Bomb2:
    def __del__(self):
        print("Bomb2: combat_rows_clear()", flush=True)
        Bomb2.ran = True
        _h.combat_rows_clear()

class Bomb1:
    def __del__(self):
        print("Bomb1 ran (arming Bomb2)", flush=True)
        b = Bomb2(); b.self = b

Bomb2.ran = False
h = _h.combat_register(5)               # a live Ammo row
_h.combat_rows_clear()
gc.collect()
gc.disable()
b = Bomb1(); b.self = b; del b
v = Victim()
gc.set_threshold(1, 1, 1)
gc.enable()
_h.combat_row_bind(h, v)
gc.set_threshold(700, 10, 10)
assert Bomb2.ran
assert _h.combat_row_object(h) is v
print("SURVIVED")
"""


def test_a_finaliser_clearing_the_table_during_a_bind_is_safe():
    """A collection run by the bind's own allocation (the weakref) may run
    a finaliser that empties the table (forget_rows): the bind must not
    write through a stale vector. Run in a child: a regression is a crash
    (it was SIGSEGV, exit 139), reported here as a failure. The prints
    are part of the trigger: their allocations run the second collection
    inside the bind (the reviewer's probe, probe7e3/reentrant_bind2.py)."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [os.path.dirname(_h.__file__)]
        + [x for x in env.get("PYTHONPATH", "").split(os.pathsep) if x])
    out = subprocess.run([sys.executable, "-c", _REENTRANT_BIND], cwd=root,
                         env=env, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, (out.returncode, out.stderr[-2000:])
    assert out.stdout.strip().splitlines()[-1] == "SURVIVED"


def test_row_objects_lists_live_rows_in_registration_order():
    made = [_make(k) for k in ("AiNode", "Object", "Condition", "Subsystem",
                               "AiNode")]
    handles = [_h_of(o) for o in made]
    listed = [(h, o) for h, o in nc.row_objects() if h in handles]
    assert listed == list(zip(handles, made))


@pytest.mark.parametrize("kind", ("AiNode", "Subsystem"))
def test_a_row_costs_its_object_one_untracked_weak_reference(kind):
    """One weakref a row, for AI rows too (aitree's own table is merged in:
    no second one), and the collector does not track it (C runtime phase 2
    Task 5: a callback-less weakref references nothing, so it can be in no
    cycle). A condition's id-registry entry is not the row's."""
    obj = _make(kind)
    assert weakref.getweakrefcount(obj) == 1
    assert not gc.is_tracked(weakref.getweakrefs(obj)[0])


def test_the_ai_walk_reads_the_same_table():
    """aitree_object_of (the walk's live_object) answers from the merged
    table: the object while live, ValueError once the row is freed."""
    n = _make("AiNode")
    h = _h_of(n)
    assert _h.aitree_object_of(h) is n
    _h.native_release(n)
    nc.drain()
    with pytest.raises(ValueError):
        _h.aitree_object_of(h)


@pytest.mark.parametrize("kind", KINDS)
def test_a_row_taken_back_is_not_found_at_once(kind):
    """A failed go-live's rows (_take_back_rows): the object lives on
    row-less, its row freed at the next drain; its handle names nothing from
    the take-back (as `_registry.pop` made it), not only from the drain."""
    obj = _make(kind)
    h = _h_of(obj)
    nc._take_back_rows([h])
    assert handle_of(obj) is None
    assert _h.combat_row_object(h) is None
    nc.drain()
    assert not row_read.live(h)
    assert _h.combat_row_object(h) is None
