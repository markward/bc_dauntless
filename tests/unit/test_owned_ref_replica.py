"""kRef: the C replica of an owned ref's read (native App layer Stage 7b
Task 1, spec docs/superpowers/specs/2026-11-18-native-app-stage7b-config-
fields-design.md §3.2 Outcome: built while the Q5 rule read B, kept under
the A ruling as a kind available to the C getters; our design).

native/src/host/getters_owned.cc's FieldKind::kRef replicates
`OwnedRef._get_slow` for a C getter that reads an owned ref field by its
FieldRef (none of the engine's does yet): the row's handle ->
its object through the row object table, -1 -> None, a -2 (the keep) and
every case it does not replicate -> the descriptor's own read. Checked here
through the test entry `_test_owned_ref` (WarpEngineSubsystem's
`_placement`, the one engine OwnedRef left: the weapon system's
`_held_target` it read is the weapon record's member since C runtime phase 2
Task 11, and ShipClass's `_target_subsystem` the ship's record since Task
13), against the descriptor, in every state: a nameable
referent, None, an unnameable one (-2), a C++ write, a collected referent,
row-less (set, never set), a stale or malformed the handle. And the replica is
TAKEN on the row path (the `owned_fast` site). Boots nothing."""
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import gc

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.objects import ObjectClass
from engine.appc.subsystems import WarpEngineSubsystem


class _Plain:
    """A referent the mirror cannot name."""


class _Probe(WarpEngineSubsystem):
    pass


_h.install_fixed_getter(_Probe, "probe_held", "_test_owned_ref", "")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _outcome(fn):
    try:
        return ("value", fn())
    except Exception as e:  # noqa: BLE001 - compared, not swallowed
        return ("raise", type(e), str(e))


def _same_read(o):
    want = _outcome(lambda: o._placement)
    got = _outcome(lambda: o.probe_held())
    assert got[0] == want[0] and (
        got[1] is want[1] if got[0] == "value" else got == want), (got, want)
    return got


def _ship():
    """A referent: an object (the field is an Object ref)."""
    return ObjectClass()


def _row(o):
    return handle_of(o)


def test_row_states_read_as_the_descriptor():
    w, s = _Probe(), _ship()
    assert _same_read(w) == ("value", None)         # the row's -1
    w._placement = s
    assert _same_read(w) == ("value", s)
    plain = _Plain()
    w._placement = plain                          # -2: the keep
    assert _same_read(w) == ("value", plain)
    s2 = _ship()
    _h.combat_set_ref(_row(w), nc._fid("_placement"), _row(s2))
    assert _same_read(w) == ("value", s2)           # a C++ write
    w._placement = None
    assert _same_read(w) == ("value", None)


def test_a_collected_referent_reads_none():
    w = _Probe()
    s = _ship()
    _h.combat_set_ref(_row(w), nc._fid("_placement"), _row(s))
    from engine.core import ids
    ids.unregister(s.GetObjID())            # the id registry holds TGObjects
    del s                                   # no keep: only the row named it
    gc.collect()
    assert _same_read(w) == ("value", None)


def test_rowless_and_stale_read_as_the_descriptor():
    w = _Probe.__new__(_Probe)              # no __init__: no row
    assert _same_read(w)[:2] == ("raise", AttributeError)
    plain = _Plain()
    w.__dict__["_placement"] = plain  # owned-guard: a row-less fixture
    assert _same_read(w) == ("value", plain)
    # A malformed handle cannot exist since the handle is the native base's
    # int64 (C runtime phase 2 Task 5): a stale one and none (-1).
    for nslot in ((nc._kind("Subsystem") << nc._KIND_SHIFT) | (1 << 40),
                  -1):
        x = _Probe.__new__(_Probe)
        native_set_handle(x, nslot)
        _same_read(x)
        x.__dict__["_placement"] = plain  # owned-guard: a stale fixture
        _same_read(x)


def test_the_row_path_takes_the_replica():
    w, s = _Probe(), _ship()
    w._placement = s
    out, sites = _h._test_getter_fast_path(w, "_test_owned_ref")
    assert out is s
    assert "owned_fast" in sites
