"""InstanceId's value slots are C (Track D+E review Important 1).

InstanceId is a value (index, generation): equal iff both fields are, hashed
alike when equal (native/src/host/instance_id_type.cc). It keys per-frame
dicts and sets (hull_visibility.flush, the running lights, the cloak
refraction, the sim sources, the ship emitters), so its hash and compare are
the type's own tp_hash / tp_richcompare: no Python-level method dispatch and
no tuple built per call. This file pins that they ARE slots, and the value
contract through dict and set use.
"""
import _dauntless_host as _h

InstanceId = _h.InstanceId


def test_hash_and_compare_are_c_slots_not_bound_methods():
    """`__hash__`, `__eq__` and `__ne__` are the slot wrappers PyType_Ready
    makes from C slots, not pybind11 functions (whose tp_hash would be
    slot_tp_hash: a lookup and a dispatcher per call)."""
    slot_wrapper = type(object.__hash__)
    for name in ("__hash__", "__eq__", "__ne__"):
        attr = InstanceId.__dict__[name]
        assert type(attr) is slot_wrapper, (name, type(attr))


def test_equal_iff_same_index_and_generation():
    a, b = InstanceId(7, 3), InstanceId(7, 3)
    assert a is not b and a == b and not (a != b)
    assert InstanceId(7, 4) != a and not (InstanceId(7, 4) == a)
    assert InstanceId(8, 3) != a
    # The packed value's halves do not alias: (1, 0) is not (0, 1).
    assert InstanceId(1, 0) != InstanceId(0, 1)
    assert InstanceId() == InstanceId(0, 0)


def test_other_types_are_not_implemented():
    """Another type is never equal (NotImplemented, so Python's fallback
    decides): not None, not the tuple of the fields, not the packed int."""
    a = InstanceId(7, 3)
    assert a.__eq__(None) is NotImplemented
    assert a.__eq__((7, 3)) is NotImplemented
    assert a.__ne__((7 << 32) | 3) is NotImplemented
    assert (a == None) is False   # noqa: E711
    assert (a != None) is True    # noqa: E711
    assert a != (7, 3) and a != ((7 << 32) | 3)
    for op in ("__lt__", "__le__", "__gt__", "__ge__"):
        assert getattr(a, op)(InstanceId(7, 3)) is NotImplemented


def test_hash_agrees_with_equality_in_dicts_and_sets():
    ids = [InstanceId(i, g) for i in range(64) for g in (1, 2, 3)]
    again = [InstanceId(i.index, i.generation) for i in ids]
    assert all(hash(x) == hash(y) for x, y in zip(ids, again))
    table = {x: n for n, x in enumerate(ids)}
    assert len(table) == len(ids)
    assert [table[y] for y in again] == list(range(len(ids)))
    assert set(ids) == set(again) and len(set(ids) | set(again)) == len(ids)
    assert InstanceId(64, 1) not in table
    # A live instance: a fresh wrapper of the same value is the same key.
    made = _h.create_instance(0)
    try:
        twin = InstanceId(made.index, made.generation)
        assert {made: "x"}[twin] == "x" and made in {twin}
    finally:
        _h.destroy_instance(made)


def test_hash_is_never_minus_one_and_spreads_the_low_bits():
    """-1 is CPython's error return, so it is never a hash; and ids that
    differ only by index (generation 1, as a fresh World makes them) do not
    share their low bits (a dict probes by the low bits first)."""
    edge = [InstanceId(0xFFFFFFFF, 0xFFFFFFFF), InstanceId(0, 0),
            InstanceId(0xFFFFFFFF, 0), InstanceId(0, 0xFFFFFFFF)]
    assert all(hash(x) != -1 for x in edge)
    low = {hash(InstanceId(i, 1)) & 0xFF for i in range(256)}
    assert len(low) > 128
