"""The row token: what frees a mirror row (Stage 7e Task 2; spec
docs/superpowers/specs/2026-11-18-native-app-stage7e-row-tokens-design.md
§2.1, §2.3, §4).

Every mirror row's object holds one ``RowToken`` in its ``__dict__``, under
``native_combat.ROW_TOKEN``: a native object the collector never tracks,
holding the row handle (and, for an ObjectClass, its transform slot). Its
dealloc RECORDS the free in a native list, running no Python; drain()
applies it. So the row lives exactly as long as the object's ``__dict__``
holds the token (our design).

THE HAZARD this pins (spec §4): the row dies with the DICT, not with the
object. Rebinding ``obj.__dict__`` or deleting the token frees the row at
that point while the object still lives (nothing in the engine does
either). A pickle never carries the token: an unpickled AI row has its own.

The free events themselves (refcount, cycle, frozen, another thread,
forget_rows, a registration that raises) are pinned by
tests/unit/test_native_row_free_events.py.
"""
import gc
import pickle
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
        return SensorSubsystem("Token")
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


def _token(obj):
    return obj.__dict__[nc.ROW_TOKEN]


def _pending(h):
    return h in [e[0] for e in nc.pending_frees()]


# ── The token ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_a_row_holds_one_untracked_token_naming_it(kind):
    obj = _make(kind)
    tok = _token(obj)
    assert type(tok) is _h.RowToken
    assert not gc.is_tracked(tok)           # not walked by the collector
    assert tok.handle == obj.__dict__["_nslot"]
    if kind == "Object":
        assert tok.xform == obj.__dict__["_xform"]
    else:
        assert tok.xform is None


@pytest.mark.parametrize("kind", KINDS)
def test_no_finalizer_frees_a_row(kind):
    """The token replaced both weakref.finalize sites."""
    obj = _make(kind)
    assert "_xform_finalizer" not in obj.__dict__
    # finalize's own registry: finalize -> _Info (its .weakref to the
    # object). Never call a key: calling a finalize runs it.
    finalized = [f for f, info in list(weakref.finalize._registry.items())
                 if info.weakref() is obj]
    assert finalized == []


def test_a_token_cannot_be_built_from_python():
    with pytest.raises(TypeError):
        _h.RowToken()


def test_a_token_with_no_handle_and_no_slot_frees_nothing():
    before = nc.pending_frees()
    tok = _h.combat_row_token(-1)
    assert tok.handle == -1 and tok.xform is None
    del tok
    assert nc.pending_frees() == before


def test_a_token_with_no_handle_frees_only_its_slot():
    from engine.appc.transform_store import get_store
    store = get_store()
    xform = store.alloc()
    tok = _h.combat_row_token(-1, *xform)
    del tok
    assert nc.pending_frees() == [(None, (store, xform))]
    live = store.live_count()
    nc.drain()
    assert store.live_count() == live - 1
    assert nc.pending_frees() == []


# ── The hazard: the row dies with the __dict__ (spec §4) ────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_rebinding_the_dict_frees_the_row_at_that_point(kind):
    """DOCUMENTED HAZARD (spec §4): rebinding __dict__ drops the token, so
    the free is recorded at once, the object still alive. Nothing in the
    engine rebinds a row object's __dict__."""
    obj = _make(kind)
    h = obj.__dict__["_nslot"]
    obj.__dict__ = {}
    assert _pending(h)
    nc.drain()
    assert not nc._live(h)
    assert obj is not None


@pytest.mark.parametrize("kind", KINDS)
def test_deleting_the_token_frees_the_row_at_that_point(kind):
    obj = _make(kind)
    h = obj.__dict__["_nslot"]
    delattr(obj, nc.ROW_TOKEN)
    assert _pending(h)
    nc.drain()
    assert not nc._live(h)


@pytest.mark.parametrize("kind", ("AiNode", "Condition"))
def test_a_pickle_round_trip_does_not_carry_the_token(kind):
    obj = _make(kind)
    h = obj.__dict__["_nslot"]
    copy = pickle.loads(pickle.dumps(obj))
    ch = copy.__dict__["_nslot"]
    assert ch != h
    assert _token(copy) is not _token(obj)
    assert _token(copy).handle == ch and _token(obj).handle == h
    _forget_id(copy)
    del copy
    gc.collect()
    nc.drain()
    assert not nc._live(ch)
    assert nc._live(h)                      # the original keeps its row


def test_a_token_itself_cannot_be_pickled():
    obj = _make("Subsystem")
    with pytest.raises(TypeError):
        pickle.dumps(_token(obj))


def test_the_row_state_skips_the_token():
    from engine.appc.ai import _row_state
    obj = _make("AiNode")
    assert nc.ROW_TOKEN not in _row_state(obj)


# ── Registration: one token, set where the row is made ─────────────────────

def test_a_deferred_object_keeps_its_one_token_and_gets_the_handle():
    """The 7a deferred path: an ObjectClass built before configure() holds
    its token from construction (handle -1, its transform slot); configure
    sets the row's handle into that same token."""
    from engine.appc.objects import ObjectClass
    nc._unconfigure()
    try:
        obj = ObjectClass()
        tok = _token(obj)
        assert tok.handle == -1
        assert tok.xform == obj.__dict__["_xform"]
    finally:
        nc.configure({})
    assert _token(obj) is tok
    assert tok.handle == obj.__dict__["_nslot"]


@pytest.mark.parametrize("kind", ("Subsystem", "AiNode"))
def test_a_deferred_row_gets_its_token_at_configure(kind):
    nc._unconfigure()
    try:
        obj = _make(kind)
        assert nc.ROW_TOKEN not in obj.__dict__
    finally:
        nc.configure({})
    assert _token(obj).handle == obj.__dict__["_nslot"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_re_registered_row_reuses_the_token(kind):
    """After forget_rows the object is row-less; registered again (the
    rowless helper's path) its one token names the new row."""
    obj = _make(kind)
    tok = _token(obj)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    nc.register(obj, kind)
    assert _token(obj) is tok
    assert tok.handle == obj.__dict__["_nslot"]


def test_drain_applies_the_token_frees_in_recorded_order(no_auto_gc):
    objs = [_make("Subsystem") for _ in range(3)]
    hs = [o.__dict__["_nslot"] for o in objs]
    for o in objs:
        _forget_id(o)
    del o
    order = [2, 0, 1]
    for i in order:
        objs[i] = None
    assert [e[0] for e in nc.pending_frees()] == [hs[i] for i in order]
    nc.drain()
    assert not any(nc._live(h) for h in hs)


def test_a_pile_of_token_frees_is_logged_once_at_the_drain(
        monkeypatch, capsys, no_auto_gc):
    """A token's dealloc runs no Python, so a pile of token frees no drain
    took (no tick ran) is reported when the drain comes: one line."""
    monkeypatch.setattr(nc, "PENDING_FREES_WARN", 3)
    objs = [_make("Subsystem") for _ in range(5)]
    for o in objs:
        _forget_id(o)
    del o
    objs.clear()
    assert len(nc.pending_frees()) >= 5
    assert "[native-combat]" not in capsys.readouterr().err
    nc.drain()
    err = capsys.readouterr().err
    assert err.count("[native-combat]") == 1, err
    assert "pending" in err
    assert nc.pending_frees() == []


def test_an_apply_that_raises_keeps_the_rest_of_the_batch_pending(
        monkeypatch, no_auto_gc):
    """drain() takes the whole native list at once. An entry whose apply
    raises is consumed (as the old deque's popleft consumed it) and the
    raise escapes, but every later entry of the batch stays pending, in
    order, for the next drain: never lost."""
    objs = [_make("Subsystem") for _ in range(5)]
    hs = [o.__dict__["_nslot"] for o in objs]
    for o in objs:
        _forget_id(o)
    del o
    objs.clear()
    batch = [e[0] for e in nc.pending_frees()]     # list.clear's order
    assert sorted(batch) == sorted(hs)
    real = nc._apply_free
    calls = []

    def apply_free(h, slot):
        calls.append(h)
        if len(calls) == 2:
            raise RuntimeError("injected")
        return real(h, slot)
    monkeypatch.setattr(nc, "_apply_free", apply_free)
    with pytest.raises(RuntimeError, match="injected"):
        nc.drain()
    monkeypatch.undo()
    assert calls == batch[:2]
    assert not nc._live(batch[0])
    assert [e[0] for e in nc.pending_frees()] == batch[2:]
    nc.drain()
    assert not any(nc._live(h) for h in batch[2:])
    assert nc.pending_frees() == []


def test_a_second_object_init_keeps_the_live_row_and_slot():
    """A second ObjectClass.__init__ on a live object (a mod class whose
    bases both chain to it) keeps the object's token, transform slot and
    row: none is freed while the object lives, and no slot leaks."""
    from engine.appc.objects import ObjectClass
    from engine.appc.transform_store import get_store
    store = get_store()
    obj = ObjectClass()
    h, xform, tok = obj.__dict__["_nslot"], obj.__dict__["_xform"], \
        _token(obj)
    live = store.live_count()
    first_id = obj.GetObjID()
    ObjectClass.__init__(obj)
    assert _token(obj) is tok
    assert obj.__dict__["_nslot"] == h and tok.handle == h
    assert obj.__dict__["_xform"] == xform and tok.xform == xform
    assert not _pending(h)
    nc.drain()
    assert nc._live(h)
    assert store.live_count() == live
    from engine.core import ids
    ids.unregister(first_id)        # the second init took a second id
    _forget_id(obj)
    del obj, tok
    gc.collect()
    nc.drain()
    assert not nc._live(h)
    assert store.live_count() == live - 1


@pytest.fixture
def no_auto_gc():
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()
