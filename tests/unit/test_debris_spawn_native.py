"""debris_chunk.spawn is C (T20 slice 20-R1; native/src/host/debris_chunks.h
THE SPAWN FROM A PARENT): the deleted Python body (tests/helpers/
debris_spawn_oracle.py, frozen, deleted since) is the specification: its
records and the game stream's state after its draws were recorded as
tests/fixtures/debris_spawn_vectors.json.gz (one stream per test,
tests/helpers/answer_stream.py; C runtime phase 2 hygiene slice 2.12), and
the C spawn is held to them record for record and draw for draw.
"""
import pytest

import _dauntless_host as _h

from engine.appc import collision_state
from engine.appc.math import TGMatrix3, TGPoint3
from tests.helpers import answer_stream as ans
from tests.helpers.chunk_parent import chunk_parent
from tests.helpers.viewed_set import release_viewed_set

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_debris_spawn_native.py::"
    "test_spawn_is_the_recorded_spawn_record_for_record":
        "test_debris_spawn_native.py::"
        "test_spawn_is_the_deleted_python_record_for_record",
})


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "debris_spawn", "spawn")


@pytest.fixture(autouse=True)
def _clean():
    _h.chunks_clear(True)
    yield
    _h.chunks_clear(True)
    release_viewed_set()


def _rot(angle):
    m = TGMatrix3()
    m.MakeZRotation(angle)
    return m


def _hex(v):
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, (tuple, list)):
        return tuple(_hex(x) for x in v)
    return v


def _record(chunk, parent, iid):
    """Everything spawn decided: the record (its ObjID apart, its set's
    handle as whether it is the parent's set: both are process history),
    the dict's Python-object slots, the disabled ids, the containing
    set."""
    row = list(_h.chunk_row(chunk))
    obj_id = row.pop(8)
    set_handle = row.pop(8)
    d = chunk.__dict__
    return (_hex(tuple(row)),
            set_handle == _h.handle_of(parent.GetContainingSet()),
            list(d), d["iid"] is iid, type(chunk),
            d["_origin_ref"]() is parent,
            d["_cset"] is parent.GetContainingSet(),
            sorted(collision_state.disabled_ids(chunk)) == [parent.GetObjID()],
            chunk.GetContainingSet() is parent.GetContainingSet()), obj_id


# (loc, vel, rot angle, scale, cells, centroid, radius, mass, total)
_CASES = [
    ((10.0, 0.0, 0.0), (1.0, 0.0, 0.0), 0.0, None, 200, (2.0, 0.0, 0.0), 0.5,
     120.0, 1000),
    ((-3.25, 7.5, 1.0 / 3.0), (0.1, -0.2, 0.3), 0.7, 2.5, 33,
     (0.3, -1.7, 0.9), 0.75, 600.0, 4000),
    # A centroid at the parent's origin: no push.
    ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 1.9, None, 5, (0.0, 0.0, 0.0), 0.3,
     100.0, 50),
    # A falsy total: mass 1.0; ints where floats are converted.
    ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0), 0.0, None, 7, (1, 2, 3), 1, 5, 0),
    # A tiny mass fraction: max(1.0, ...).
    ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0), 2.4, 0.5, 1, (0.1, 0.1, 0.1), 0.2,
     3.0, 1000),
]


@pytest.mark.parametrize("case", range(len(_CASES)))
def test_spawn_is_the_recorded_spawn_record_for_record(case):
    from engine.appc import debris_chunk
    loc, vel, ang, scale, cells, centroid, radius, mass, total = _CASES[case]

    parent = chunk_parent(loc=loc, vel=vel, rot=_rot(ang), scale=scale)
    _h.rng_seed(1234 + case)
    iid = _h.create_instance(0)
    c = debris_chunk.spawn(iid, parent, cells, centroid, radius, mass, total)
    got, got_id = _record(c, parent, iid)
    got_state = _h.rng_state()
    _h.chunks_clear(True)
    ans.hold("record", got)
    ans.hold("rng state", got_state)    # three draws, no more
    assert 0x7C000000 < got_id < 0x7D000000


def test_spawn_is_the_c_entry():
    from engine.appc import debris_chunk
    assert debris_chunk.spawn is _h.chunk_spawn_from_parent
    assert "_next_obj_id" not in vars(debris_chunk)
    assert "_copy_rot" not in vars(debris_chunk)


def test_the_chunk_ids_step_by_one():
    from engine.appc import debris_chunk
    parent = chunk_parent()
    a = debris_chunk.spawn(1, parent, 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50)
    b = debris_chunk.spawn(2, parent, 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50)
    assert b.GetObjID() == a.GetObjID() + 1


def test_the_draws_are_three_uniforms_in_spawn_order():
    """Three game-stream uniforms per chunk, x then y then z, interleaved
    with nothing (prepass plan §4.2 item 2)."""
    from engine.appc import debris_chunk
    parent = chunk_parent()
    _h.rng_seed(77)
    want = []
    for _ in range(2):
        ax = [_h.rng_uniform(-1, 1) for _ in range(3)]
        n = sum(v * v for v in ax) ** 0.5
        want.append(tuple(v / n * debris_chunk.kChunkTumbleRate for v in ax))
    _h.rng_seed(77)
    got = [tuple(_h.chunk_row(debris_chunk.spawn(
        i, parent, 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50))[3]) for i in range(2)]
    assert got == pytest.approx(want, abs=1e-15)


def test_the_tuning_is_read_at_each_spawn(monkeypatch):
    from engine.appc import debris_chunk
    parent = chunk_parent(vel=(0.0, 0.0, 0.0))
    monkeypatch.setattr(debris_chunk, "kChunkSeparationSpeed", 2.0)
    monkeypatch.setattr(debris_chunk, "kChunkTumbleRate", 3.0)
    c = debris_chunk.spawn(1, parent, 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50)
    row = _h.chunk_row(c)
    assert row[2] == (2.0, 0.0, 0.0)
    assert sum(v * v for v in row[3]) ** 0.5 == pytest.approx(3.0)


def test_a_parent_that_is_no_object_class_is_refused_before_a_draw():
    from engine.appc import debris_chunk
    class _Parent:
        """A bare double with every getter spawn reads."""
        def GetWorldLocation(self): return TGPoint3(10.0, 0.0, 0.0)
        def GetWorldRotation(self): return TGMatrix3()
        def GetVelocity(self): return TGPoint3(1.0, 0.0, 0.0)
        def GetContainingSet(self): return None
        def GetScale(self): return 1.0
        def GetObjID(self): return 4242
    before = _h.rng_state()
    with pytest.raises(TypeError, match="ObjectClass"):
        debris_chunk.spawn(1, _Parent(), 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50)
    assert _h.rng_state() == before
    assert _h.chunks_live() == []


def test_a_parent_override_is_not_asked():
    """THE RULE: the parent's C getters, never a Python override."""
    from engine.appc import debris_chunk
    from engine.appc.ships import ShipClass

    class _Loud(ShipClass):
        pass

    def loud(self, *a, **k):
        raise AssertionError("override asked")
    parent = chunk_parent(cls=_Loud)
    # After construction (registration reads some of them).
    for name in ("GetWorldLocation", "GetWorldRotation", "GetVelocity",
                 "GetScale", "GetObjID", "GetContainingSet"):
        setattr(_Loud, name, loud)
    c = debris_chunk.spawn(1, parent, 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50)
    assert _h.chunk_row(c)[0] == (11.0, 0.0, 0.0)


def test_a_set_less_parent_gives_a_set_less_chunk():
    from engine.appc import debris_chunk
    parent = chunk_parent(pset=False)
    c = debris_chunk.spawn(1, parent, 5, (1.0, 0.0, 0.0), 0.3, 10.0, 50)
    assert c.GetContainingSet() is None


def test_the_split_calls_the_c_spawn_not_the_module_name(monkeypatch):
    """breakup's spawn_components calls the C body directly: a raw patch of
    debris_chunk.spawn is not called by the split, and the chunk is live."""
    from engine import host_io
    from engine.appc import debris_chunk, hull_breakup
    from tests.unit.test_hull_breakup_parts import _Ship, _part
    hull_breakup.reset()
    monkeypatch.setattr(
        host_io, "hull_split_parts",
        lambda iid: [_part(1, 21, 600, (1.0, -.5, -.5), (2.0, .5, .5))])
    called = []
    monkeypatch.setattr(debris_chunk, "spawn",
                        lambda *a, **k: called.append(a))
    try:
        (chunk,) = hull_breakup.after_wear(_Ship(radius=3.5), 11, now=10.0)
        assert called == []
        assert _h.chunks_live() == [chunk]
    finally:
        hull_breakup.reset()


def test_the_chunk_spawn_observer_body_is_the_c_entry(monkeypatch):
    from engine import host_io
    from engine.appc import hull_breakup
    from tests.helpers import chunk_spawn
    from tests.unit.test_hull_breakup_parts import _Ship, _part
    hull_breakup.reset()
    monkeypatch.setattr(
        host_io, "hull_split_parts",
        lambda iid: [_part(1, 21, 600, (1.0, -.5, -.5), (2.0, .5, .5))])
    bodies = []
    chunk_spawn.install(monkeypatch,
                        lambda args, body: bodies.append(body) or body(*args))
    try:
        hull_breakup.after_wear(_Ship(radius=3.5), 11, now=10.0)
        assert bodies == [_h.chunk_spawn_from_parent]
    finally:
        hull_breakup.reset()
