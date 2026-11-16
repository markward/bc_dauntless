import pytest

from engine.core import stub_telemetry
from engine.core.ids import TGObject, _Stub


@pytest.fixture(autouse=True)
def _clean_telemetry():
    prev = stub_telemetry.ENABLED
    stub_telemetry.reset()
    yield
    stub_telemetry.set_enabled(prev)
    stub_telemetry.reset()


def test_stub_still_truthy_and_chainable_when_disabled():
    stub_telemetry.set_enabled(False)
    obj = TGObject()
    stub = obj.Print()  # BC's TGObject.Print: an explicit stub (app_surface)
    assert bool(stub) is True                 # truthiness unchanged
    assert isinstance(stub.AndThenThis(), _Stub)  # chaining unchanged
    assert stub_telemetry.snapshot()["attr_hits"] == {}


def test_a_bc_stub_is_recorded_when_called_not_when_accessed():
    # Spec R4 (Stage 4d): a BC name is an explicit stub on the class, and
    # it records when CALLED; a hasattr / getattr probe records nothing.
    stub_telemetry.set_enabled(True)
    obj = TGObject()
    obj.Destroy
    hasattr(obj, "Destroy")
    assert stub_telemetry.snapshot()["attr_hits"] == {}
    obj.Destroy()
    hits = stub_telemetry.snapshot()["attr_hits"]
    assert hits == {("TGObject", "Destroy"): 1}


def test_a_name_bc_never_had_raises_and_records_nothing():
    # Stage 4d: no catch-all __getattr__; a name BC's TGObject never had
    # raises AttributeError, as in BC, and is no stub to count.
    stub_telemetry.set_enabled(True)
    obj = TGObject()
    with pytest.raises(AttributeError):
        obj.GetWarpCore  # not BC surface
    assert stub_telemetry.snapshot()["attr_hits"] == {}


def test_chained_stub_access_records_with_breadcrumb():
    stub_telemetry.set_enabled(True)
    obj = TGObject()
    obj.Print().AddName  # chained access through a returned _Stub
    hits = stub_telemetry.snapshot()["attr_hits"]
    # the stub call is recorded on the owning class
    assert hits.get(("TGObject", "Print")) == 1
    # the chained access is recorded with a dotted breadcrumb
    assert hits.get(("TGObject", "Print.AddName")) == 1


def test_internal_stub_bookkeeping_attrs_do_not_recurse():
    # Accessing the private bookkeeping names must raise AttributeError,
    # not build another _Stub (which would infinite-recurse).
    s = _Stub()
    with pytest.raises(AttributeError):
        object.__getattribute__(_Stub, "_stub_name")  # class has no such attr
    # instance access resolves the value set in __init__, never __getattr__
    assert s._stub_name == "?"
    assert s._stub_owner == "?"
