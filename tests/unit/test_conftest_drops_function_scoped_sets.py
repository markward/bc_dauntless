"""The per-test reset (tests/conftest.py) drops the sets a test made and
collects what a test's set change left as cyclic garbage, in THAT test's
teardown; a module-scoped fixture's sets are kept (T20 slice 20-Xa P2).

Before, the reset kept every set in g_kSetManager._sets: a set a test left
there kept its ships alive past the next test's forget_rows (every later
step scan met a row-less ship, `scan_excluded no_row`), and a set a test
dropped itself left its objects as cyclic garbage that a LATER test's
allocations collected inside that test's window (their pending frees
landing in test_an_unknown_kind_is_a_key_error_and_makes_no_row's
free-count baseline, the flake 20-E review Y M3 found).

Each pair is ORDERED: the first test leaves the state, the second (run
after it, in file order) must not see it.
"""
import gc
import weakref

import pytest

import App
from engine.appc.ships import ShipClass

pytestmark = pytest.mark.ordered

_LEFT = {}


def _set_with_ship(name):
    s = App.SetClass_Create()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    ship = ShipClass()
    ship.SetName(name + " ship")
    s.AddObjectToSet(ship, name + " ship")
    s._xa_cycle = s        # cyclic: only a collection frees it
    return s, ship


@pytest.fixture(scope="module")
def kept_set():
    s, ship = _set_with_ship("XaKept")
    yield s
    sets = App.g_kSetManager._sets
    if sets.get("XaKept") is s:
        del sets["XaKept"]


def test_a_leaves_a_set_and_drops_another(kept_set):
    assert App.g_kSetManager._sets["XaKept"] is kept_set
    left, left_ship = _set_with_ship("XaLeft")
    dropped, dropped_ship = _set_with_ship("XaDropped")
    _LEFT["left"] = weakref.ref(left_ship)
    _LEFT["dropped"] = weakref.ref(dropped_ship)
    _LEFT["left_set"] = weakref.ref(left)
    del left, left_ship, dropped_ship
    # Old: only a full collection frees a cycle there.
    gc.collect()
    del App.g_kSetManager._sets["XaDropped"]
    del dropped
    assert _LEFT["dropped"]() is not None     # garbage, not yet collected


def test_b_the_test_s_sets_and_their_garbage_did_not_leak(kept_set):
    assert "XaLeft" not in App.g_kSetManager._sets
    assert _LEFT["left_set"]() is None
    assert _LEFT["left"]() is None
    assert _LEFT["dropped"]() is None
    # The module fixture's set is kept, the same object.
    assert App.g_kSetManager._sets["XaKept"] is kept_set
    assert kept_set.GetObject("XaKept ship") is not None


@pytest.fixture(scope="module")
def given_set():
    """A module fixture's set it holds no reference to."""
    _set_with_ship("XaGiven")
    return "XaGiven"


def test_c_only_drops_a_set_it_was_given(given_set):
    """A test that makes no set and drops an older one (a module fixture's
    here, as a mission swap would): its garbage is collected too."""
    pset = App.g_kSetManager._sets[given_set]
    _LEFT["given_ship"] = weakref.ref(pset.GetObject("XaGiven ship"))
    del pset
    gc.collect()
    del App.g_kSetManager._sets[given_set]
    assert _LEFT["given_ship"]() is not None


def test_d_the_dropped_set_s_garbage_did_not_leak():
    assert _LEFT["given_ship"]() is None


@pytest.fixture
def own_sets():
    """A function fixture that makes a set and clears the sets after the
    test (as test_e1m1_ship_identity's clean_state): the teardown sees
    no set the test made, only the epoch the writes moved."""
    _set_with_ship("XaOwn")
    yield "XaOwn"
    App.g_kSetManager._sets.clear()


def test_e_a_fixture_makes_and_clears_its_set(own_sets):
    pset = App.g_kSetManager._sets[own_sets]
    _LEFT["own_ship"] = weakref.ref(pset.GetObject("XaOwn ship"))
    del pset
    gc.collect()
    assert _LEFT["own_ship"]() is not None


def test_f_the_fixture_s_garbage_did_not_leak():
    assert _LEFT["own_ship"]() is None


class TestG:
    """A class fixture's teardown drops its set BETWEEN two tests."""

    @pytest.fixture(scope="class")
    def class_set(self):
        _set_with_ship("XaClass")
        yield "XaClass"
        del App.g_kSetManager._sets["XaClass"]

    def test_g_a_class_fixture_s_set(self, class_set):
        pset = App.g_kSetManager._sets[class_set]
        _LEFT["class_ship"] = weakref.ref(pset.GetObject("XaClass ship"))
        del pset
        gc.collect()


def test_h_the_class_fixture_s_garbage_did_not_leak():
    assert _LEFT["class_ship"]() is None


_DELETES = []


def test_k_a_left_set_is_deleted_the_engine_way():
    """The drop is the engine's set delete (SetManager.delete_sets ->
    objects.forget_deleted_with_sets, the mission load's DeleteAllSets
    path, which releases the set's objects and tears their AI trees down),
    never a bare `del` (T20 slice 20-Xa fix round 1; 20-Xa review Y I-1:
    a bare drop left the SDK's ConditionIncomingTorps table rooted for the
    rest of the process). The recorder is restored by the next test."""
    from engine.appc import objects
    real = objects.forget_deleted_with_sets
    _DELETES.append(real)

    def record(gone, spare):
        _DELETES.append(([s.GetName() for s in gone], spare))
        return real(gone, spare)
    objects.forget_deleted_with_sets = record
    _set_with_ship("XaDeleted")


def test_l_the_left_set_went_through_the_engine_delete():
    from engine.appc import objects
    real, *calls = _DELETES
    objects.forget_deleted_with_sets = real
    assert (["XaDeleted"], False) in calls, calls
    assert "XaDeleted" not in App.g_kSetManager._sets


@pytest.mark.mutates_engine_classes
def test_m_a_marked_class_mutator_drops_a_set():
    """The engine class guard's opt-out branch (`mutates_engine_classes`)
    still collects what a set change left (20-Xa review Y m-5)."""
    s, ship = _set_with_ship("XaMutator")
    _LEFT["mutator_ship"] = weakref.ref(ship)
    del s, ship
    gc.collect()
    del App.g_kSetManager._sets["XaMutator"]
    assert _LEFT["mutator_ship"]() is not None


def test_n_the_marked_test_s_garbage_did_not_leak():
    assert _LEFT["mutator_ship"]() is None


def _conftest():
    """The root conftest module as pytest loaded it."""
    import sys
    for name, mod in sys.modules.items():
        if getattr(mod, "_SNAPSHOT_TAKEN", None) is not None and \
                hasattr(mod, "_drop_the_test_s_sets"):
            return mod
    raise AssertionError("tests/conftest.py not loaded")


def test_o_a_test_whose_setup_never_snapshotted_drops_nothing():
    """A setup that raised before its snapshot (here: the snapshot undone,
    as the previous teardown leaves it) must not read every set as the
    test's own: the teardown drops nothing (20-Xa review X m-3)."""
    _set_with_ship("XaNoSnapshot")
    c = _conftest()
    del c._SETS_AT_SETUP[:]
    c._SNAPSHOT_TAKEN[0] = False


def test_p_nothing_was_dropped_without_a_snapshot():
    sets = App.g_kSetManager._sets
    assert "XaNoSnapshot" in sets
    App.g_kSetManager.delete_sets(["XaNoSnapshot"], spare_in_transit=False)
