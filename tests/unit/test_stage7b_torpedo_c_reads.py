"""Stage 7b Task 5 review M1: Torpedo.GetDamage and Torpedo.GetTargetID
are C method descriptors, as the SDK's own Appc bindings were: the native
weapon_too_dangerous loop calls them once per torpedo in the target's set.
Pinned against the frozen getter bodies (tests/helpers/
oracle_app_getters.py) in every state, and that the row path runs no Python
frame. Boots nothing.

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
from tests.helpers import oracle_app_getters as oracle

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


def _same(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "raise":
        return a == b
    x, y = a[1], b[1]
    if isinstance(x, TGPoint3) or isinstance(y, TGPoint3):
        # A row read is a fresh point each time; a row-less one is the
        # dict's own object for both reads.
        return (type(x) is type(y)
                and (x.x, x.y, x.z) == (y.x, y.y, y.z))
    if type(x) is float and type(y) is float:
        return x.hex() == y.hex()
    return type(x) is type(y) and (x is y or x == y)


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


def _check_getters(t):
    for name, body in oracle.TORPEDO_GETTERS.items():
        c = _outcome(lambda: getattr(t, name)())
        slow = _outcome(lambda: body(t))
        assert _same(c, slow), (name, c, slow)


def test_the_getters_are_their_python_bodies_in_every_state():
    t = _fire()
    _check_getters(t)                           # no target: NULL_ID
    assert t.GetTargetID() == App.NULL_ID
    target = App.ShipClass_Create("TorpCGetter")
    _sm.put(t, _target_ship=target)
    t.SetDamage(140.0)
    _check_getters(t)
    assert t.GetTargetID() == target.GetObjID() and t.GetDamage() == 140.0

    class _Named:
        def GetObjID(self):
            return 4242
    _sm.put(t, _target_ship=_Named())                   # unnamed: the keep
    _check_getters(t)
    assert t.GetTargetID() == 4242
    _sm.put(t, _target_ship=object())                   # no GetObjID: the error
    _check_getters(t)
    with pytest.raises(AttributeError):
        t.GetTargetID()

    # Row-less: the parked record (Task 11c), a double as the row holds it
    # (the deleted descriptor kept a row-less int as given).
    rowless = Torpedo()
    _sm.put(rowless, _damage=7)
    _sm.put(rowless, _target_ship=target)
    _check_getters(rowless)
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
    assert t.GetTargetID() == -77 == oracle.Torpedo_GetTargetID(t)


def test_the_getters_on_the_row_path_run_no_python():
    t = _fire()
    target = App.ShipClass_Create("TorpCNoPy")
    _sm.put(t, _target_ship=target)
    t.SetDamage(1.0)
    t.GetTargetID(), t.GetDamage()              # armed
    frames = _python_frames(lambda: (t.GetTargetID(), t.GetDamage()))
    assert frames == [], frames
