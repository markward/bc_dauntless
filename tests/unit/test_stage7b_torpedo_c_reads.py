"""Stage 7b Task 5 review M1: the torpedo table's owned reads are C (native
App layer Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§3.1 option A and its Q5 ruling, applied to the torpedo table; our design).

The torpedo kinds (`_OwnedTorp`: OwnedTorpFloat, OwnedTorpPoint,
OwnedTorpRef, OwnedTorpOffset) take the C base `_dauntless_host.OwnedDescr`
with a TORPEDO-TABLE read shape: the row path (`_k3_row` in a built,
str-keyed instance dict, the table read succeeding with a value) in C,
every other case the kind's Python body, `_get_slow` (row-less, a stale
handle, a -2 ref's keep, an unset offset's keep, an off-main read with a
write queued). `_mount_key` keeps its Python read. And `Torpedo.GetDamage`
(a slot getter) and `Torpedo.GetTargetID` (a fixed getter) are C method
descriptors, as the SDK's own Appc bindings were: the native
weapon_too_dangerous loop calls them once per torpedo in the target's set.

Pinned here, each against the Python body (the kind's `_get_slow`, the
frozen getter bodies in tests/helpers/oracle_app_getters.py), in every
state: a row, row-less, a stale handle, an unnamed target / kept offset,
None, a write queued off the main thread; and that the row path runs no
Python frame. Boots nothing."""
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
from tests.helpers import obj_members  # noqa: E402

#: The torpedo kinds whose read is C, and the kind each arms.
C_TORP = {"_age": nc._C_TORP_FLOAT, "_ttl": nc._C_TORP_FLOAT,
          "_guidance_lifetime": nc._C_TORP_FLOAT,
          "_guidance_initial": nc._C_TORP_FLOAT,
          "_max_angular_accel": nc._C_TORP_FLOAT,
          "_damage": nc._C_TORP_FLOAT,
          "_damage_radius_factor": nc._C_TORP_FLOAT,
          "_velocity": nc._C_TORP_POINT,
          "_last_seen_target_pos": nc._C_TORP_POINT,
          "_last_target_vel": nc._C_TORP_POINT,
          "_target_offset": nc._C_TORP_POINT,
          "_target_ship": nc._C_TORP_REF}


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


def _check_all(t):
    """Every C-read torpedo field of `t`: the C read is the Python body's."""
    for name in C_TORP:
        descr = vars(Torpedo)[name]
        c = _outcome(lambda: getattr(t, name))
        slow = _outcome(lambda: descr._get_slow(t, Torpedo))
        assert _same(c, slow), (name, c, slow)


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


# ── The torpedo kinds take the C base ────────────────────────────────────────

def test_the_torpedo_kinds_take_the_c_base():
    for cls in (nc.OwnedTorpFloat, nc.OwnedTorpPoint, nc.OwnedTorpRef,
                nc.OwnedTorpOffset, nc.OwnedMountKey,
                type(vars(Torpedo)["_velocity"])):
        assert issubclass(cls, _h.OwnedDescr), cls.__name__
        assert _h._descr_get_is_c(cls), cls.__name__


def test_each_field_arms_its_torpedo_read():
    t = _fire()
    for name, kind in C_TORP.items():
        getattr(t, name)                        # the first read arms it
        assert vars(Torpedo)[name]._c_kind == kind, name
    t._mount_key                                # a Python read: never armed
    assert vars(Torpedo)["_mount_key"]._c_kind == nc._C_NEVER


def test_the_row_path_runs_no_python():
    t = _fire()
    t._target_ship = App.ShipClass_Create("TorpCRow")
    _sm.put(t, _target_offset=TGPoint3(1.0, 2.0, 3.0))
    t._last_seen_target_pos = TGPoint3(4.0, 5.0, 6.0)
    for name in C_TORP:
        getattr(t, name)                        # armed
    def read_all():
        for n in C_TORP:
            getattr(t, n)
    frames = _python_frames(read_all)
    assert frames == [], frames


# ── Exactness against the Python body, every state ───────────────────────────

def test_the_c_read_is_the_python_body_with_a_row():
    t = _fire()
    _check_all(t)                               # the defaults
    t.SetLifetime(12.5)
    t.SetDamage(0.1)
    obj_members.put(t, _velocity=TGPoint3(0.1, -0.2, 1.0 / 3.0))
    t._last_target_vel = TGPoint3(1.0, 0.0, 0.0)
    t._target_ship = App.ShipClass_Create("TorpCExact")
    _sm.put(t, _target_offset=TGPoint3(0.5, 1.0, -0.25))
    _check_all(t)
    assert t._target_ship.GetName() == "TorpCExact"


def test_the_c_read_is_the_python_body_rowless():
    t = Torpedo()
    t._damage = 3                               # an int, as given row-less
    t._target_ship = object()
    _sm.put(t, _target_offset="odd")
    _check_all(t)
    assert type(t._damage) is int


def test_the_c_read_is_the_python_body_for_kept_values():
    t = _fire()
    stranger, odd = object(), (1.0, 2.0, 3.0)
    t._target_ship = stranger
    _sm.put(t, _target_offset=odd)
    _check_all(t)
    assert t._target_ship is stranger and _sm.get(t, '_target_offset') is odd


def test_the_c_read_is_the_python_body_for_a_stale_handle():
    t = _fire()
    t.SetDamage(9.0)
    h = t.__dict__["_k3_row"]
    nc._torp_hand_back(t, h)                    # the values into __dict__
    _h.combat_torp_drop(h)                      # ... and the row gone
    _check_all(t)
    assert t._damage == 9.0
    del t.__dict__["_k3_row"]


def test_the_c_read_is_the_python_body_off_main_with_a_write_queued():
    t = _fire()
    target = App.ShipClass_Create("TorpCOffMain")

    def work():
        t.SetDamage(77.0)
        t._target_ship = target
        _sm.put(t, _target_offset=TGPoint3(0.0, 0.0, 9.0))
        _check_all(t)
        return (t._damage, t._target_ship, _sm.get(t, '_target_offset').z)
    dmg, tgt, z = _off_main(work)
    assert dmg == 77.0 and tgt is target and z == 9.0
    assert t._damage == 0.0                     # main: the row until drain
    nc.drain()
    assert t._damage == 77.0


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
    t._target_ship = target
    t.SetDamage(140.0)
    _check_getters(t)
    assert t.GetTargetID() == target.GetObjID() and t.GetDamage() == 140.0

    class _Named:
        def GetObjID(self):
            return 4242
    t._target_ship = _Named()                   # unnamed: the keep
    _check_getters(t)
    assert t.GetTargetID() == 4242
    t._target_ship = object()                   # no GetObjID: the error
    _check_getters(t)
    with pytest.raises(AttributeError):
        t.GetTargetID()

    rowless = Torpedo()
    rowless._damage = 7
    rowless._target_ship = target
    _check_getters(rowless)
    assert rowless.GetDamage() == 7 and type(rowless.GetDamage()) is int

    t._target_ship = target

    def work():
        t.SetDamage(55.0)
        t._target_ship = None
        _check_getters(t)
        return (t.GetDamage(), t.GetTargetID())
    assert _off_main(work) == (55.0, App.NULL_ID)
    nc.drain()


def test_the_getters_read_null_id_at_call_time(monkeypatch):
    t = _fire()
    monkeypatch.setattr(App, "NULL_ID", -77)
    assert t.GetTargetID() == -77 == oracle.Torpedo_GetTargetID(t)


def test_the_getters_on_the_row_path_run_no_python():
    t = _fire()
    target = App.ShipClass_Create("TorpCNoPy")
    t._target_ship = target
    t.SetDamage(1.0)
    t.GetTargetID(), t.GetDamage()              # armed
    frames = _python_frames(lambda: (t.GetTargetID(), t.GetDamage()))
    assert frames == [], frames
