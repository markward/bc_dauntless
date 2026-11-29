"""The state the K3 projectile and K4 eligibility kernels read, written
through from Python (native combat phase 3, Task 1;
engine/appc/native_combat.py).

Two things: every Object row carries its Python object's ``id()``
(``py_id``), and in-flight torpedoes get rows in a TORPEDO TABLE kept in
``projectiles._active`` order -- added at append, dropped at remove, and
REORDERED after any other list mutation, keeping the rows of torpedoes
still listed with every value they own (native App layer Stage 3c §3.2).

Each test drives a field through its public API and reads the row back with
``combat_torp_dump``; floats compare by ``float.hex()``, never a tolerance.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_torp_add"),
    reason="native combat torpedo table bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import projectiles  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.projectiles import Torpedo  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import answer_stream as ans  # noqa: E402
from tests.helpers import oracle_torpedo_visual  # noqa: E402
from tests.helpers import obj_members  # noqa: E402



@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    for t in list(projectiles._active):
        projectiles.expire(t)
    nc.reset()


@pytest.fixture
def on():
    """Native on, with a clean (rebuilt) torpedo table."""
    nc.configure({})
    assert nc._h.combat_live()
    nc.torpedo_table_rebuild(projectiles._active)
    assert not nc._h.torpedo_table_is_dirty()


@pytest.fixture
def scene():
    """A set holding one ship, the way a mission set does."""
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass
    kset = SetClass()
    kset.SetName("K3MirrorSystem")
    App.g_kSetManager._sets["K3MirrorSystem"] = kset
    ship = ShipClass()
    kset.AddObjectToSet(ship, "Shooter")
    yield kset, ship
    App.g_kSetManager._sets.pop("K3MirrorSystem", None)


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen visual record's recorded answers, one stream per test."""
    yield from ans.stream(request, "torpedo_visual", "visual")


def _hex(*xs):
    return tuple(float(x).hex() for x in xs)


def _vec(v):
    return None if v is None else _hex(*v)


def _fire(source=None) -> Torpedo:
    t = Torpedo()
    if source is not None:
        _sm.put(t, _source_ship=source)
    projectiles.register(t)
    return t


def _row(t):
    return _h.combat_torp_dump(t.__dict__["_k3_row"])


def _order():
    return list(_h.combat_torp_handles())


def _active_rows():
    return [t.__dict__["_k3_row"] for t in projectiles._active]


# ── py_id ────────────────────────────────────────────────────────────────────

def test_py_id_matches_id():
    from engine.appc.ships import ShipClass
    before = ShipClass()           # registered with the switch off
    nc.configure({})
    after = ShipClass()            # registered with it on
    for ship in (before, after):
        assert _h.combat_dump(handle_of(ship))["py_id"] == id(ship)


# ── Rows follow _active ──────────────────────────────────────────────────────

def test_append_adds_row_in_list_order(on):
    torps = [_fire() for _ in range(3)]
    assert _order() == [t.__dict__["_k3_row"] for t in torps]
    assert _h.combat_torp_size() == 3
    for t in torps:
        assert _row(t)["xform"] == tuple(t._xform)


def test_remove_drops_row(on):
    a, b, c = (_fire() for _ in range(3))
    hb = b.__dict__["_k3_row"]
    projectiles.expire(b)
    assert "_k3_row" not in b.__dict__
    assert _order() == [a.__dict__["_k3_row"], c.__dict__["_k3_row"]]
    with pytest.raises(ValueError):
        _h.combat_torp_dump(hb)
    # pop() drops too.
    projectiles._active.pop(0)
    assert "_k3_row" not in a.__dict__
    assert _order() == [c.__dict__["_k3_row"]]


@pytest.mark.parametrize("mutate", [
    lambda lst, ts: lst.clear() or [lst.append(t) for t in ts],
    lambda lst, ts: lst.insert(0, Torpedo()),
    lambda lst, ts: lst.__setitem__(slice(0, 2), [ts[1], ts[0]]),
    lambda lst, ts: lst.sort(key=lambda t: -t._id),
    lambda lst, ts: lst.reverse(),
    lambda lst, ts: lst.__delitem__(1),
], ids=["clear", "insert", "slice", "sort", "reverse", "del"])
def test_dirty_table_reorders_and_keeps_rows(on, mutate):
    torps = [_fire() for _ in range(3)]
    handles = {id(t): t.__dict__["_k3_row"] for t in torps}
    mutate(projectiles._active, torps)
    assert nc._h.torpedo_table_is_dirty()
    # A dirty table KEEPS its rows, with the values they own; nothing reads
    # it before the reorder (_k3_table_current, the feed).
    assert _h.combat_torp_size() == 3
    # A write while dirty reaches the torpedo's row.
    _sm.put(torps[1], _age=2.5)
    nc.torpedo_table_rebuild(projectiles._active)
    assert not nc._h.torpedo_table_is_dirty()
    assert _order() == _active_rows()
    for t in projectiles._active:
        if id(t) in handles:
            assert t.__dict__["_k3_row"] == handles[id(t)]   # the row kept
    # The dirty-time write is in its row (or, if it left the list, was
    # handed back with it).
    t1 = torps[1]
    got = (_row(t1)["age"] if "_k3_row" in t1.__dict__
           else _sm.get(t1, "_age"))    # the parked record
    assert float(got).hex() == (2.5).hex()
    # A torpedo no longer in the list keeps no row, and keeps its values.
    for t in torps:
        if t not in projectiles._active:
            assert "_k3_row" not in t.__dict__
            # Its parked record (C runtime phase 2 Task 11c), no dict copy.
            assert "_age" not in t.__dict__ and "_velocity" not in t.__dict__  # owned-guard: the record holds them
            assert _sm.get(t, "_velocity") is not None


def test_a_rowless_torpedo_moves_its_values_into_its_new_row(on):
    """A torpedo launched while the table is dirty gets no row: its values
    wait in its parked record (C runtime phase 2 Task 11c), and the rebuild
    moves exactly those values into its new row."""
    _fire()
    nc.torpedo_table_mark_dirty()
    t = Torpedo()
    obj_members.put(t, _velocity=TGPoint3(0.0, 7.0, 0.0))
    _sm.put(t, _age=1.5)
    _sm.put(t, _last_target_vel=TGPoint3(0.25, -0.5, 0.125))
    projectiles.register(t)
    assert "_k3_row" not in t.__dict__
    assert _sm.get(t, "_age") == 1.5     # the parked record
    nc.torpedo_table_rebuild(projectiles._active)
    d = _row(t)
    assert d["age"].hex() == (1.5).hex()
    assert _vec(d["vel"]) == _hex(0.0, 7.0, 0.0)
    assert _vec(d["last_tvel"]) == _hex(0.25, -0.5, 0.125)
    assert d["last_seen"] is None
    for name in _h.torpedo_member_names():
        assert name not in t.__dict__, name


def test_append_twice_marks_dirty(on):
    t = _fire()
    projectiles._active.append(t)
    assert nc._h.torpedo_table_is_dirty()
    nc.torpedo_table_rebuild(projectiles._active)
    assert nc._h.torpedo_table_is_dirty()                     # see the duplicate test below
    assert _h.combat_torp_size() == 1       # its row kept, unordered


def test_duplicate_in_active_leaves_the_table_dirty(on):
    """While a torpedo is in `_active` twice, the table cannot stand for the
    list: a rebuild without `dedupe` leaves it dirty, its rows (and their
    values) untouched (K3's and the feed's rebuild dedupe instead). Once one
    copy is removed, the next rebuild succeeds."""
    a, t = _fire(), _fire()
    projectiles._active.insert(0, t)        # [t, a, t]
    nc.torpedo_table_rebuild(projectiles._active)
    assert nc._h.torpedo_table_is_dirty()
    assert _h.combat_torp_size() == 2
    assert "_k3_row" in t.__dict__ and "_k3_row" in a.__dict__
    projectiles._active.remove(t)           # [a, t]: one copy left
    nc.torpedo_table_rebuild(projectiles._active)
    assert not nc._h.torpedo_table_is_dirty()
    assert _order() == [a.__dict__["_k3_row"], t.__dict__["_k3_row"]]


def test_mark_dirty_and_rebuild_are_public(on):
    a, b = _fire(), _fire()
    nc.torpedo_table_mark_dirty()
    assert nc._h.torpedo_table_is_dirty()
    nc.torpedo_table_rebuild(projectiles._active)
    assert _order() == _active_rows()


# ── Every writer pushes ──────────────────────────────────────────────────────

def test_sdk_setters_push(on, scene):
    kset, ship = scene
    target = App.ShipClass_Create("K3Target")
    t = _fire(ship)
    d = _row(t)
    # Constructor defaults, captured at add.
    assert _hex(d["age"], d["ttl"], d["guidance_lifetime"],
                d["guidance_initial"], d["max_angular_accel"]) == \
        _hex(0.0, 60.0, 4.0, 4.0, 0.125)
    assert _vec(d["vel"]) == _hex(0.0, 0.0, 0.0)
    assert d["target"] == -1 and d["target_offset"] is None
    assert d["last_seen"] is None and d["last_tvel"] is None
    assert d["mount_sub"] == -1 and d["mount_attributed"] == 0
    # register joined the source's set: _source_ship and _containing_set.
    assert d["source"] == handle_of(ship)
    assert d["cset"] == handle_of(kset)

    t.SetLifetime(12.5)
    t.SetGuidanceLifetime(3.0)
    t.SetMaxAngularAccel(0.25)
    d = _row(t)
    assert _hex(d["ttl"], d["guidance_lifetime"], d["guidance_initial"],
                d["max_angular_accel"]) == _hex(12.5, 3.0, 3.0, 0.25)

    t.SetTargetOffset(TGPoint3(1.5, -2.0, 0.375))
    assert _vec(_row(t)["target_offset"]) == _hex(1.5, -2.0, 0.375)
    t.SetTargetOffset(None)
    assert _row(t)["target_offset"] is None

    _sm.put(t, _target_ship=target)
    assert _row(t)["target"] == handle_of(target)
    _sm.put(t, _target_ship=object())
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE
    _sm.put(t, _target_ship=None)
    assert _row(t)["target"] == -1

    _sm.put(t, _source_ship=None)
    assert _row(t)["source"] == -1
    _sm.put(t, _source_ship=target)
    assert _row(t)["source"] == handle_of(target)

    kset.RemoveObjectFromSet(t.GetName())
    assert _row(t)["cset"] == -1

    obj_members.put(t, _velocity=TGPoint3(0.5, 7.25, -3.0))
    assert _vec(_row(t)["vel"]) == _hex(0.5, 7.25, -3.0)

    _sm.put(t, _last_seen_target_pos=TGPoint3(10.0, 20.0, 30.0))
    _sm.put(t, _last_target_vel=TGPoint3(-1.0, 0.0, 0.0625))
    d = _row(t)
    assert _vec(d["last_seen"]) == _hex(10.0, 20.0, 30.0)
    assert _vec(d["last_tvel"]) == _hex(-1.0, 0.0, 0.0625)
    _sm.put(t, _last_seen_target_pos=None)
    _sm.put(t, _last_target_vel=None)
    d = _row(t)
    assert d["last_seen"] is None and d["last_tvel"] is None

    # _mount_key: attributed only while its target IS the torpedo's target.
    from engine.appc.subsystems import ShipSubsystem
    sub = ShipSubsystem("K3Mount")
    _sm.put(t, _target_ship=target)
    _sm.put(t, _mount_key=(target, 1.0, 2.0, 3.0, sub))
    d = _row(t)
    assert d["mount_attributed"] == 1
    assert d["mount_sub"] == handle_of(sub)
    assert _vec(d["mount_offset"]) == _hex(1.0, 2.0, 3.0)
    _sm.put(t, _target_ship=ship)
    assert _row(t)["mount_attributed"] == 0
    _sm.put(t, _target_ship=target)
    assert _row(t)["mount_attributed"] == 1
    _sm.put(t, _mount_key=(target, 1.0, 2.0, 3.0, None))
    assert _row(t)["mount_sub"] == -1
    _sm.put(t, _mount_key=None)
    d = _row(t)
    assert d["mount_attributed"] == 0 and d["mount_sub"] == -1

    _sm.put(t, _age=1.75)
    assert _row(t)["age"].hex() == (1.75).hex()



def _guided(scene):
    """A torpedo fired from the scene's ship at a target in the same set,
    aimed at a target-local offset, its nose off the target line."""
    kset, ship = scene
    target = App.ShipClass_Create("K3Guided")
    kset.AddObjectToSet(target, "K3Guided")
    target.SetTranslateXYZ(0.0, 100.0, 50.0)
    t = Torpedo()
    _sm.put(t, _source_ship=ship)
    obj_members.put(t, _velocity=TGPoint3(0.0, 10.0, 0.0))
    _sm.put(t, _target_ship=target)
    t.SetTargetOffset(TGPoint3(0.5, 1.0, -0.25))
    projectiles.register(t)
    return t, target


def test_update_all_pushes_age_and_velocity(on, scene):
    """The production writers: update_all's `_age += dt`, and _guide's and
    _steer_point's `_velocity`, `_last_seen_target_pos`, `_last_target_vel`
    and `_mount_key` (a guided shot at a live, visible target)."""
    t, target = _guided(scene)
    assert _sm.get(t, '_last_seen_target_pos') is None and _sm.get(t, '_mount_key') is None
    projectiles.update_all(1.0 / 60.0, [])
    # _guide really ran: every writer below fired.
    assert _hex(_sm.get(t, '_velocity').x, _sm.get(t, '_velocity').y, _sm.get(t, '_velocity').z) != \
        _hex(0.0, 10.0, 0.0)
    assert isinstance(_sm.get(t, '_last_seen_target_pos'), TGPoint3)
    assert isinstance(_sm.get(t, '_last_target_vel'), TGPoint3)
    assert _sm.get(t, '_mount_key') is not None and _sm.get(t, '_mount_key')[0] is target
    d = _row(t)
    assert d["age"].hex() == float(_sm.get(t, '_age')).hex() != (0.0).hex()
    assert _vec(d["vel"]) == _hex(_sm.get(t, '_velocity').x, _sm.get(t, '_velocity').y,
                                  _sm.get(t, '_velocity').z)
    p = _sm.get(t, '_last_seen_target_pos')
    assert _vec(d["last_seen"]) == _hex(p.x, p.y, p.z)
    v = _sm.get(t, '_last_target_vel')
    assert _vec(d["last_tvel"]) == _hex(v.x, v.y, v.z)
    assert d["mount_attributed"] == 1
    assert _vec(d["mount_offset"]) == _hex(0.5, 1.0, -0.25)


def test_dropped_target_row_reads_unrepresentable(on, scene):
    """A target with no row of its own (row-less via forget_rows) is still
    the torpedo's target: the row reads -2, never None (which would fly the
    torpedo ballistic)."""
    t, target = _guided(scene)
    assert _row(t)["target"] == handle_of(target)
    forget_row(target)
    assert _row(t)["target"] == nc.REF_UNREPRESENTABLE


def test_an_owned_field_refuses_a_value_the_row_cannot_hold(on):
    """Every torpedo field the kernel reads is the torpedo record's (C
    runtime phase 2 Task 11c): a value the row cannot hold is refused at
    the write, and the row keeps its value -- no "unrepresentable" bit is
    set (a reference can always be named, -2 at worst). (The deleted
    descriptors' `setter_refusals` count went with them.)"""
    t = _fire()
    with pytest.raises(TypeError):
        _sm.put(t, _ttl="not a number")
    d = _row(t)
    assert d["unrepresentable"] == [] and d["ttl"].hex() == (60.0).hex()
    t.SetLifetime(5)
    d = _row(t)
    assert d["unrepresentable"] == [] and d["ttl"].hex() == (5.0).hex()
    with pytest.raises(TypeError):
        _sm.put(t, _last_seen_target_pos=(1.0, 2.0, 3.0))   # not None, no TGPoint3
    d = _row(t)
    assert d["unrepresentable"] == [] and d["last_seen"] is None


def test_no_baked_offset_field(on):
    """Fire control native only, M5: a picked spot is a plain body point
    with no launch-time bake, so neither the torpedo, its encoding nor the
    native table carries `_baked_offset` any more."""
    assert "_baked_offset" not in vars(Torpedo)
    assert "_baked_offset" not in _h.torpedo_member_names()
    # (The table's field-id names went with its field-id accessors, T20
    # slice 20-G5b: the table dump names every field it holds.)
    assert "baked" not in _row(_fire())


# ── Audit ────────────────────────────────────────────────────────────────────

def test_a_stray_dict_value_is_no_second_copy(on):
    a, b = _fire(), _fire()
    # Every member is the record's only copy (C runtime phase 2 Task 11c:
    # the row IS the torpedo's record), so a stray dict value of a member's
    # name is no second copy to disagree with.
    a.__dict__["_age"] = 9.0  # owned-guard: a stray dict value nothing reads
    a.__dict__["_ttl"] = 9.0  # owned-guard: a stray dict value nothing reads
    assert _sm.get(a, "_age") == 0.0 and _sm.get(a, "_ttl") == 60.0


def test_lead_accel_k_global_pushed(on):
    got = _h.combat_dump_globals()["LEAD_ACCEL_K"]
    assert float(got).hex() == float(projectiles._LEAD_ACCEL_K).hex()


# ── The visual record (native torpedo feed, Task 2) ─────────────────────────

def TGColorA(r, g, b, a):
    c = App.TGColorA()
    c.SetRGBA(r, g, b, a)
    return c


def _col(key, c):
    """The frozen colour rule's answer for `c`, by hex (recorded in
    tests/fixtures/torpedo_visual_vectors.json.gz)."""
    return ans.want("colour " + key,
                    lambda: _hex(*oracle_torpedo_visual._color_tuple(c)))


def _make_photon(num_flares=4):
    t = Torpedo()
    t.CreateTorpedoModel(
        "data/Textures/Tactical/TorpedoCore.tga", TGColorA(1.0, 0.5, 0.25, 1.0),
        0.2, 1.2,
        "data/Textures/Tactical/TorpedoGlow.tga", TGColorA(0.3, 0.6, 0.9, 0.8),
        3.0, 4.5, 0.75,
        "data/Textures/Tactical/TorpedoFlares.tga", TGColorA(0.9, 0.8, 0.7, 0.6),
        num_flares, 0.4, 0.8)
    return t


def _expect_visual(t, v):
    assert v is not None
    resolve = oracle_torpedo_visual._resolve_game_texture
    for key, attr in (("core_texture", "_core_texture"),
                      ("glow_texture", "_glow_texture"),
                      ("flares_texture", "_flares_texture")):
        # The frozen resolve's path (the game root recorded as <game>).
        ans.hold(key, v[key], lambda: resolve(getattr(t, attr)))
    for key, c in (("core_color", t._core_color), ("glow_color", t._glow_color),
                   ("flares_color", t._flares_color),
                   ("shell_color", t._shell_color),
                   ("bolt_core_color", t._bolt_core_color)):
        assert _hex(*v[key]) == _col(key, c), key
    for key, attr in (("core_size_a", "_core_size_a"),
                      ("core_size_b", "_core_size_b"),
                      ("glow_size_a", "_glow_size_a"),
                      ("glow_size_b", "_glow_size_b"),
                      ("glow_size_c", "_glow_size_c"),
                      ("flares_size_a", "_flares_size_a"),
                      ("flares_size_b", "_flares_size_b"),
                      ("bolt_length", "_bolt_length"),
                      ("bolt_width", "_bolt_width")):
        assert float(v[key]).hex() == float(getattr(t, attr)).hex(), key
    assert v["num_flares"] == t._num_flares
    assert v["id"] == int(t._id)
    assert v["is_disruptor"] == bool(t._is_disruptor)
    assert float(v["light_base"]).hex() == float(
        max(t._glow_size_a, t._glow_size_b)).hex()


def test_a_created_torpedo_carries_its_visual_record(on):
    # Model created BEFORE the row exists (the SDK order: Create*Model, then
    # register -> _active.append).
    t = _make_photon()
    projectiles.register(t)
    _expect_visual(t, _row(t)["visual"])
    # Model created AFTER the row exists: pushed at Create (the row held
    # the default record until then).
    u = Torpedo()
    projectiles.register(u)
    _expect_visual(u, _row(u)["visual"])
    assert _row(u)["visual"]["core_texture"] == ""
    u.CreateTorpedoModel("a.tga", None, 1, 2, "b.tga", None, 7, 5, 1,
                         "c.tga", None, 2, 0.5, 0.25)
    _expect_visual(u, _row(u)["visual"])
    assert float(_row(u)["visual"]["light_base"]).hex() == (7.0).hex()


def test_a_torpedo_with_no_model_carries_the_default_record(on):
    """Torpedo.__init__'s defaults make the bare torpedo's record (C,
    torpedo_default_visual; the frozen DEFAULT_TORPEDO_VISUAL), which is
    what the record reads from them; it is pushed at row-add."""
    t = _fire()
    default = _h.torpedo_default_visual()
    ans.hold("the default", default,
             lambda: oracle_torpedo_visual.DEFAULT_TORPEDO_VISUAL)
    assert t.__dict__["_vis_native"] == default
    assert _h.test_torpedo_visual_record(Torpedo()) == default
    ans.hold("the bare record", _h.test_torpedo_visual_record(Torpedo()),
             lambda: oracle_torpedo_visual._torp_visual_record(Torpedo()))
    _expect_visual(t, _row(t)["visual"])


def test_a_rebuilt_table_keeps_visual_records(on):
    a, b = _make_photon(), _make_photon(num_flares=2)
    projectiles.register(a)
    projectiles.register(b)
    c = _fire()
    old = [t.__dict__["_k3_row"] for t in (a, b, c)]
    nc.torpedo_table_mark_dirty()
    nc.torpedo_table_rebuild(projectiles._active)
    assert [t.__dict__["_k3_row"] for t in (a, b, c)] == old   # rows kept
    _expect_visual(a, _row(a)["visual"])
    _expect_visual(b, _row(b)["visual"])
    # A full clear (go-live, reset): new rows, the records pushed again.
    nc.torpedo_table_clear()
    nc.torpedo_table_rebuild(projectiles._active)
    assert [t.__dict__["_k3_row"] for t in (a, b, c)] != old   # new handles
    _expect_visual(a, _row(a)["visual"])
    _expect_visual(b, _row(b)["visual"])
    assert _row(b)["visual"]["num_flares"] == 2
    _expect_visual(c, _row(c)["visual"])      # the default record


def test_a_disruptor_record_has_empty_textures(on):
    t = Torpedo()
    t.CreateDisruptorModel(TGColorA(0.1, 0.9, 0.2, 1.0),
                           TGColorA(1.0, 1.0, 0.5, 1.0), 2.5, 0.125)
    projectiles.register(t)
    v = _row(t)["visual"]
    assert (v["core_texture"], v["glow_texture"], v["flares_texture"]) == (
        "", "", "")
    assert v["is_disruptor"] is True
    assert float(v["bolt_length"]).hex() == (2.5).hex()
    _expect_visual(t, v)


# ── Task 3 follow-ups: the record's lifetime and its audit ──────────────────

def test_a_model_made_before_the_mirror_is_live_is_recorded_in_flight():
    """Controller ruling: `_vis_native` is cached at Create*Model whether or
    not the mirror is live, so a torpedo made before configure() (the
    host's mission load) finds it once the mirror goes live in flight."""
    nc.reset()
    t = _make_photon()
    projectiles.register(t)
    assert "_vis_native" in t.__dict__
    assert "_k3_row" not in t.__dict__
    nc.configure({})
    nc.torpedo_table_rebuild(projectiles._active)
    _expect_visual(t, _row(t)["visual"])


def test_a_visual_the_binding_cannot_cast_leaves_no_record(on):
    """A Python int past int64 is a pybind cast_error (RuntimeError): the
    model is still made, the row keeps no record -- not the default it held
    before -- so the feed skips the torpedo ("no_visual")."""
    t = Torpedo()
    projectiles.register(t)
    t.CreateTorpedoModel("a.tga", None, 1, 2, "b.tga", None, 7, 5, 1,
                         "c.tga", None, 2 ** 70, 0.5, 0.25)
    assert t._num_flares == 2 ** 70
    assert _row(t)["visual"] is None


def test_a_visual_written_after_create_is_not_honoured(on):
    a = _make_photon()
    projectiles.register(a)
    b = _fire()                           # no model: the default record
    before = _row(a)["visual"]
    assert before is not None
    a._glow_size_a = 9.0                  # after Create: not honoured
    assert _row(a)["visual"] == before
    assert b.__dict__.get("_vis_native") == _h.torpedo_default_visual()


def test_a_model_whose_record_cannot_be_read_clears_the_row(
        on, monkeypatch):
    """A Create*Model whose record cannot be read (here a texture that does
    not resolve: engine.paths.game_asset raises, called by name from the C
    record, torpedoes_native.cc THE VISUAL RECORD) leaves `t` with no
    record, and the row must not keep the default it held: it is cleared,
    so the feed skips the torpedo ("no_visual") rather than draw a stale
    record."""
    from engine import paths

    def unresolvable(path):
        raise OSError("no such texture: %r" % path)

    t = Torpedo()
    projectiles.register(t)
    assert _row(t)["visual"] is not None          # the default record
    monkeypatch.setattr(paths, "game_asset", unresolvable)
    t.CreateTorpedoModel("a.tga", None, 1, 2, "b.tga", None, 7, 5, 1,
                         "c.tga", None, 2, 0.5, 0.25)
    assert "_vis_native" not in t.__dict__
    assert _row(t)["visual"] is None


def test_a_plain_active_list_leaves_the_table_dirty_after_the_feed(
        on, monkeypatch):
    """`projectiles._active` replaced by a plain list: no hook keeps the
    rows in step, so the feed rebuilds the table for its own read and leaves
    it dirty, as it does for a torpedo listed twice; K3 rebuilds it again."""
    _fire()
    monkeypatch.setattr(projectiles, "_active", list(projectiles._active))
    assert nc.torpedo_feed({}, {}, None) is True
    assert nc._h.torpedo_table_is_dirty()
