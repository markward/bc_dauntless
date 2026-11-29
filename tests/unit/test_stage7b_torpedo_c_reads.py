"""Stage 7b Task 5 review M1: Torpedo.GetDamage and Torpedo.GetTargetID
are C method descriptors, as the SDK's own Appc bindings were: the native
weapon_too_dangerous loop calls them once per torpedo in the target's set.
Pinned against the frozen getter bodies' (tests/helpers/
oracle_app_getters.py) outcomes, recorded in
tests/fixtures/getter_vectors.json.gz (tests/helpers/answer_stream.py), in
every state, and that the row path runs no Python frame. Boots nothing.

C runtime phase 2 Task 11c retired the rest of this file: the torpedo
table's owned descriptors (OwnedTorpFloat / Point / Ref / Offset and their
C reads) are deleted -- a torpedo's members are its native record's
(native/src/host/torpedoes_native.h) with no descriptor over them. What
they pinned is pinned on the record by tests/unit/test_torpedoes_native.py
(row-less answers, the row and back, an unnameable target, refused values,
off-main refusal) and, the no-Python read, below."""
from tests.helpers import sub_members as _sm
import sys
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.math import TGPoint3
from engine.appc.projectiles import Torpedo
from tests.helpers import answer_stream as ans
from tests.helpers import oracle_app_getters as oracle

_GETTERS = ("GetDamage", "GetTargetID")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen bodies' recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    nc.torpedo_table_rebuild(projectiles._active)
    yield
    nc.drain()
    for t in list(projectiles._active):
        projectiles.expire(t)
    nc.reset()


def _fire() -> Torpedo:
    t = Torpedo()
    projectiles.register(t)
    assert "_k3_row" in t.__dict__
    return t


def _off_main(fn):
    out = {}

    def run():
        try:
            out["v"] = fn()
        except BaseException as e:  # noqa: BLE001 - reported below
            out["e"] = e
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert "e" not in out, out["e"]
    return out["v"]


def _outcome(fn):
    try:
        return ("value", fn())
    except Exception as e:  # noqa: BLE001 - the outcome is compared
        return ("raise", type(e), str(e))


def _form(outcome):
    """An outcome as it is compared: a value by type and value (a float by
    its bits; a point by its type and slots), an exception by type and
    message."""
    if outcome[0] == "raise":
        return outcome
    x = outcome[1]
    if isinstance(x, TGPoint3):
        return ("value", type(x), (x.x, x.y, x.z))
    return ("value", type(x), x)


def _python_frames(fn):
    """How many Python frames fn() ran (sys.setprofile 'call' events)."""
    seen = []

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code is not fn.__code__:
            seen.append(frame.f_code.co_name)

    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


# ── GetDamage / GetTargetID: C method descriptors ────────────────────────────

def test_the_getters_are_c_method_descriptors():
    for name in ("GetDamage", "GetTargetID"):
        assert type(vars(Torpedo)[name]).__name__ == "method_descriptor", name


def _check_getters(t, ids=None):
    """Each getter's outcome is the frozen body's recorded one; `ids` names
    an object id the process made (the target's)."""
    for name in _GETTERS:
        c = _outcome(lambda: getattr(t, name)())
        ans.hold(name, _form(c),
                 lambda: _form(_outcome(
                     lambda: oracle.TORPEDO_GETTERS[name](t))), ids=ids)


def test_the_getters_are_their_python_bodies_in_every_state():
    t = _fire()
    _check_getters(t)                           # no target: NULL_ID
    assert t.GetTargetID() == App.NULL_ID
    target = App.ShipClass_Create("TorpCGetter")
    ids = {target.GetObjID(): "target"}
    _sm.put(t, _target_ship=target)
    t.SetDamage(140.0)
    _check_getters(t, ids)
    assert t.GetTargetID() == target.GetObjID() and t.GetDamage() == 140.0

    class _Named:
        def GetObjID(self):
            return 4242
    _sm.put(t, _target_ship=_Named())                   # unnamed: the keep
    _check_getters(t, ids)
    assert t.GetTargetID() == 4242
    _sm.put(t, _target_ship=object())                   # no GetObjID: the error
    _check_getters(t, ids)
    with pytest.raises(AttributeError):
        t.GetTargetID()

    # Row-less: the parked record (Task 11c), a double as the row holds it
    # (the deleted descriptor kept a row-less int as given).
    rowless = Torpedo()
    _sm.put(rowless, _damage=7)
    _sm.put(rowless, _target_ship=target)
    _check_getters(rowless, ids)
    assert rowless.GetDamage() == 7.0 and type(rowless.GetDamage()) is float

    # Off the main thread the getters answer (a write there is refused:
    # tests/unit/test_torpedoes_native.py).
    t.SetDamage(55.0)
    _sm.put(t, _target_ship=None)

    def work():
        _check_getters(t)
        return (t.GetDamage(), t.GetTargetID())
    assert _off_main(work) == (55.0, App.NULL_ID)


def test_the_getters_read_null_id_at_call_time(monkeypatch):
    t = _fire()
    monkeypatch.setattr(App, "NULL_ID", -77)
    assert t.GetTargetID() == -77
    ans.hold("GetTargetID", t.GetTargetID(),
             lambda: oracle.Torpedo_GetTargetID(t))


def test_the_getters_on_the_row_path_run_no_python():
    t = _fire()
    target = App.ShipClass_Create("TorpCNoPy")
    _sm.put(t, _target_ship=target)
    t.SetDamage(1.0)
    t.GetTargetID(), t.GetDamage()              # armed
    frames = _python_frames(lambda: (t.GetTargetID(), t.GetDamage()))
    assert frames == [], frames
