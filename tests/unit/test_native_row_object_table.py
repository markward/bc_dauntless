"""The native handle -> object table (Stage 7e Task 3; spec
docs/superpowers/specs/2026-11-18-native-app-stage7e-row-tokens-design.md
§2.2).

ONE table, owned by C++, for every row kind: a row's entry is one weak
reference to its object (no callback), made at registration beside the
row's token. It replaced ``native_combat._registry`` (a
WeakValueDictionary: a KeyedRef a row) and aitree's row table (AI rows'
second weakref). Every handle -> object read goes through it:
``_dauntless_host.combat_row_object(h)`` from Python (``native_combat.
row_object``), its C++ inline for the native readers (the AI roster, the
owned-ref member lists, the queue entries' resolver, the AI walk's
``live_object``).

The lookup answers the object while it is alive and its row is the one
the handle names, and None otherwise: after the object's death (before the
drain too: the weak reference is dead), after its row's free (the drain:
the object may still live, its token deleted), after forget_rows, and for
a stale generation (an index freed and reused names the new row only).
"""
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
    return obj.__dict__["_nslot"]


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
    assert nc._live(h)                      # the row waits for the drain
    assert _h.combat_row_object(h) is None
    assert h not in [e[0] for e in nc.row_objects()]
    nc.drain()
    assert not nc._live(h)
    assert _h.combat_row_object(h) is None


@pytest.mark.parametrize("kind", KINDS)
def test_a_freed_row_of_a_living_object_is_not_found(kind):
    """The token deleted (the hazard the token test pins): the row is freed
    at the drain while the object lives; from there its handle names
    nothing."""
    obj = _make(kind)
    h = _h_of(obj)
    del obj.__dict__[nc.ROW_TOKEN]
    assert _h.combat_row_object(h) is obj   # recorded, not yet applied
    nc.drain()
    assert not nc._live(h)
    assert _h.combat_row_object(h) is None
    assert h not in [e[0] for e in nc.row_objects()]


@pytest.mark.parametrize("kind", KINDS)
def test_forget_rows_empties_the_table(kind):
    objs = [_make(kind) for _ in range(3)]
    handles = [_h_of(o) for o in objs]
    nc.forget_rows()
    assert [_h.combat_row_object(h) for h in handles] == [None] * 3
    assert nc.row_objects() == []
    _h.combat_clear()
    nc.configure({})


@pytest.mark.parametrize("kind", KINDS)
def test_a_stale_generation_finds_only_the_new_row(kind):
    """An index freed and reused: the old handle names nothing, the new one
    its own object. A handle of another kind at the same index names
    nothing either."""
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
    other = (old_h & ~(7 << 60)) | (((old_h >> 60) + 1) % 8) << 60
    assert _h.combat_row_object(other) is None


def test_row_objects_lists_live_rows_in_registration_order():
    made = [_make(k) for k in ("AiNode", "Object", "Condition", "Subsystem",
                               "AiNode")]
    handles = [_h_of(o) for o in made]
    listed = [(h, o) for h, o in nc.row_objects() if h in handles]
    assert listed == list(zip(handles, made))


@pytest.mark.parametrize("kind", ("AiNode", "Subsystem"))
def test_a_row_costs_its_object_one_weak_reference(kind):
    """One weakref a row, for AI rows too (aitree's own table is merged in:
    no second one). A condition's id-registry entry is not the row's."""
    obj = _make(kind)
    assert weakref.getweakrefcount(obj) == 1


def test_the_ai_walk_reads_the_same_table():
    """aitree_object_of (the walk's live_object) answers from the merged
    table: the object while live, ValueError once the row is freed."""
    n = _make("AiNode")
    h = _h_of(n)
    assert _h.aitree_object_of(h) is n
    del n.__dict__[nc.ROW_TOKEN]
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
    assert "_nslot" not in obj.__dict__
    assert _h.combat_row_object(h) is None
    nc.drain()
    assert not nc._live(h)
    assert _h.combat_row_object(h) is None
