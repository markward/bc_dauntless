"""Checkpoint A sweep A8c-3 (Ruling OVR-1 option A, Ruling CPA-17: native
code never looks C up by its Python name): native callers that fetched a C
function off ``_dauntless_host`` by name (plan prepass-slices-plan.md §1.2
(i), H1-H15) now call the C body directly. A patch of the module attribute
changes Python callers only.

Each pin has the option-A shape: the raw patch of the Python name is NOT
called, and the C body DID run (a readback, or the unpatched run's answer
on the same seed). Several of the old lookups were latched at their first
use (objects_native.cc's ``builtin`` cache, getters_rows / getters_store's
callee holders), so a patch made after that first use was already not
followed; the pins here patch, call, unpatch and call again, which the
retired per-call lookups fail whatever the process did before.
"""
import pytest

import App
import _dauntless_host as _h
from engine.appc.objects import ObjectClass, ObjectGroup
from engine.appc.ships import ShipClass


class _Boom:
    """A raw patch of a host name: records and raises."""

    def __init__(self, name):
        self.name = name
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        raise AssertionError("native code called the patched _dauntless_host.%s"
                             % self.name)


def _patch(monkeypatch, *names):
    booms = {n: _Boom(n) for n in names}
    for n, b in booms.items():
        monkeypatch.setattr(_h, n, b)
    return booms


# ── H1: object_ids -> ai_ids (the conditions' object-id map) ────────────────

def test_unregister_forgets_a_condition_id_through_the_c_map(monkeypatch):
    cond = App.TGCondition()
    oid = cond._obj_id
    assert _h.condition_by_obj_id(oid) is cond
    assert _h.ids_strong_get(oid) is None          # neither table holds it
    booms = _patch(monkeypatch, "condition_obj_id_forget")
    _h.ids_unregister(oid)
    assert booms["condition_obj_id_forget"].calls == []
    assert _h.condition_by_obj_id(oid) is None      # the C body ran
    # A Python caller reaches the patch.
    with pytest.raises(AssertionError):
        _h.condition_obj_id_forget(oid)
    assert booms["condition_obj_id_forget"].calls == [(oid,)]


def test_clear_weak_clears_the_condition_ids_through_the_c_map(monkeypatch):
    cond = App.TGCondition()
    oid = cond._obj_id
    assert _h.condition_by_obj_id(oid) is cond
    booms = _patch(monkeypatch, "condition_obj_ids_clear")
    _h.ids_clear_weak()
    assert booms["condition_obj_ids_clear"].calls == []
    assert _h.condition_by_obj_id(oid) is None
    assert _h.ai_ids_sizes()[2] == 0


# ── H2: ObjectGroup._mark_changed -> tick_queues post_group ─────────────────

def _changed_group():
    group = App.ObjectGroup()
    group.SetEventFlag(ObjectGroup.GROUP_CHANGED)
    return group


@pytest.mark.parametrize("round_", ["patched", "unpatched", "patched again"])
def test_a_group_change_is_queued_by_the_c_post(monkeypatch, round_):
    _h.tickq_clear("groups")
    booms = {}
    if round_ != "unpatched":
        booms = _patch(monkeypatch, "tickq_post_group")
    group = _changed_group()
    group.AddName("A8c-3 Ship")
    assert [g is group for g in _h.tickq_snapshot("groups")] == [True]
    assert all(b.calls == [] for b in booms.values())
    _h.tickq_clear("groups")


# ── H3: ObjectClass.IsTypeOf -> istype::is_type_of ──────────────────────────

@pytest.mark.parametrize("round_", ["patched", "unpatched", "patched again"])
def test_object_is_type_of_is_the_c_body(monkeypatch, round_):
    booms = _patch(monkeypatch, "is_type_of") if round_ != "unpatched" else {}
    from engine.appc import object_types
    ship, obj = ShipClass(), ObjectClass()
    assert ship.IsTypeOf(App.CT_DAMAGEABLE_OBJECT) == 1
    assert ship.IsTypeOf(App.CT_OBJECT) == 1
    assert obj.IsTypeOf(App.CT_DAMAGEABLE_OBJECT) == 0
    # The oracle: the Python body's isinstance on the resolved class.
    for o in (ship, obj):
        for ct in (App.CT_OBJECT, App.CT_PHYSICS_OBJECT, App.CT_DAMAGEABLE_OBJECT):
            c = object_types.resolve_class(ct)
            assert o.IsTypeOf(ct) == int(isinstance(c, type) and isinstance(o, c))
    assert all(b.calls == [] for b in booms.values())


# ── H4 / H5: the random draws (game stream, presentation generator) ─────────

_RNG_NAMES = ("presrng_scope_depth", "presrng_randrange", "rng_randrange",
              "presrng_gauss", "rng_gauss", "rng_get_random_number")


def _point_draw():
    obj = ObjectClass()
    obj.SetTranslateXYZ(1.0, 2.0, 3.0)
    obj.SetRadius(10.0)
    _h.rng_seed(1234)
    p = obj.GetRandomPointOnModel()
    return (p.x.hex(), p.y.hex(), p.z.hex()), _h.rng_state()


def _presentation_point_draw():
    from engine.appc import presentation_rng
    obj = ObjectClass()
    obj.SetTranslateXYZ(-4.0, 0.5, 9.0)
    obj.SetRadius(3.0)
    _h.presrng_reset(77)
    before = _h.rng_state()
    with presentation_rng.scope():
        p = obj.GetRandomPointOnModel()
    assert _h.rng_state() == before                 # the game stream untouched
    return (p.x.hex(), p.y.hex(), p.z.hex()), _h.presrng_state()


def _orientation_draw():
    obj = ObjectClass()
    _h.rng_seed(99)
    obj.RandomOrientation()
    return tuple(v.hex() for v in obj.GetWorldRotation().as_tuple()), _h.rng_state()


#: A render instance's baked hull surface points (headless there is no
#: instance, so the surface-point branch needs these stood in).
_SURFACE = tuple((float(i), 0.5 * i, -float(i)) for i in range(1, 8))
_IID = 41


def _with_surface(obj, body):
    """`body()` with `obj` given a render instance whose surface points
    are _SURFACE (render_instances.instance_for and renderer.
    instance_surface_points are Python, read by name at use)."""
    from engine import renderer
    from engine.appc import render_instances
    saved = (render_instances.instance_for, renderer.instance_surface_points)
    render_instances.instance_for = (
        lambda o: _IID if o is obj else None)
    renderer.instance_surface_points = (
        lambda iid, drawn=False: list(_SURFACE) if iid == _IID else [])
    try:
        return body()
    finally:
        render_instances.instance_for, renderer.instance_surface_points = saved


def _surface_point_draw():
    """H4's randrange half on the game stream: one index draw over the
    surface points."""
    obj = ObjectClass()
    obj.SetTranslateXYZ(1.0, 2.0, 3.0)
    obj.SetRadius(10.0)
    _h.rng_seed(1234)
    p = _with_surface(obj, obj.GetRandomPointOnModel)
    return (p.x.hex(), p.y.hex(), p.z.hex()), _h.rng_state()


def _presentation_surface_point_draw():
    """The same inside a presentation scope: the presentation generator's
    randrange, the game stream untouched."""
    from engine.appc import presentation_rng
    obj = ObjectClass()
    obj.SetTranslateXYZ(-4.0, 0.5, 9.0)
    obj.SetRadius(3.0)
    _h.presrng_reset(77)
    before = _h.rng_state()

    def body():
        with presentation_rng.scope():
            return obj.GetRandomPointOnModel()
    p = _with_surface(obj, body)
    assert _h.rng_state() == before                 # the game stream untouched
    return (p.x.hex(), p.y.hex(), p.z.hex()), _h.presrng_state()


def test_the_surface_draws_take_the_surface_point_branch():
    """The two surface draws are not the bounding-sphere fallback: each
    answers the surface point one randrange over the list picks, and leaves
    its stream where that one draw leaves it (a Python caller's draw on the
    same seed is the oracle)."""
    point, state = _surface_point_draw()
    _h.rng_seed(1234)
    k = _h.rng_randrange(len(_SURFACE))
    assert point == tuple(v.hex() for v in _SURFACE[k])
    assert state == _h.rng_state()
    point, state = _presentation_surface_point_draw()
    _h.presrng_reset(77)
    k = _h.presrng_randrange(len(_SURFACE))
    assert point == tuple(v.hex() for v in _SURFACE[k])
    assert state == _h.presrng_state()
    # The sphere fallback on the same seed is another point.
    assert _point_draw()[0] != _surface_point_draw()[0]


_DRAWS = (_point_draw, _presentation_point_draw, _orientation_draw,
          _surface_point_draw, _presentation_surface_point_draw)


@pytest.mark.parametrize("draw", _DRAWS)
def test_the_draws_are_the_c_streams_not_the_host_names(monkeypatch, draw):
    oracle = draw()                                 # unpatched
    booms = _patch(monkeypatch, *_RNG_NAMES)
    assert draw() == oracle                         # patched: same answer, same state
    monkeypatch.undo()
    assert draw() == oracle                         # unpatched again
    booms = _patch(monkeypatch, *_RNG_NAMES)
    assert draw() == oracle                         # patched again
    assert all(b.calls == [] for b in booms.values())


# ── H6: SetDeleteMe -> the set index's DeleteMe roster ──────────────────────

@pytest.mark.parametrize("round_", ["patched", "unpatched", "patched again"])
def test_set_delete_me_flags_the_set_index_through_c(monkeypatch, round_):
    booms = (_patch(monkeypatch, "set_index_set_delete_me")
             if round_ != "unpatched" else {})
    pset = App.SetClass_Create()
    obj = ObjectClass()
    pset.AddObjectToSet(obj, "A8c-3 Object")
    before = _h.set_index_delete_me_pending()
    obj.SetDeleteMe(1)
    assert _h.set_index_delete_me_pending() == before + 1
    obj.SetDeleteMe(0)
    assert _h.set_index_delete_me_pending() == before
    assert all(b.calls == [] for b in booms.values())
    pset.RemoveObjectFromSet("A8c-3 Object")


# ── H7: ShipSubsystem.IsTypeOf -> istype::subsystem_is_type_of ──────────────

@pytest.mark.parametrize("round_", ["patched", "unpatched", "patched again"])
def test_subsystem_is_type_of_is_the_c_body(monkeypatch, round_):
    from engine.appc.subsystems import WarpEngineSubsystem
    booms = (_patch(monkeypatch, "subsystem_is_type_of")
             if round_ != "unpatched" else {})
    sub = WarpEngineSubsystem("Warp Drive")
    assert sub.IsTypeOf(App.CT_WARP_ENGINE_SUBSYSTEM) == 1
    assert sub.IsTypeOf(App.CT_SHIP_SUBSYSTEM) == 1
    assert sub.IsTypeOf(App.CT_SHIELD_SUBSYSTEM) == 0
    assert all(b.calls == [] for b in booms.values())


# ── H8: a rock's BECOME -> objects::object_init ─────────────────────────────

@pytest.mark.parametrize("round_", ["patched", "unpatched", "patched again"])
def test_become_rock_runs_the_c_object_init(monkeypatch, round_):
    from engine.rocks.rock import become_rock
    ship = ShipClass()                 # its own __init__ calls object_init: unpatched
    assert _h.combat_dump(_h.handle_of(ship))["_angular_space_set"] == 0
    booms = _patch(monkeypatch, "object_init") if round_ != "unpatched" else {}
    become_rock(ship)
    # object_init(ship, "rock"): a rock spins in world space until told.
    assert _h.combat_dump(_h.handle_of(ship))["_angular_space_set"] == 1
    assert all(b.calls == [] for b in booms.values())


# ── travel (travel_native.cc): H9, H10, H11 and the parts-time observer ─────

_DT = 1.0 / 60.0


#: The sets `_set` put straight into the set manager this test, taken out
#: again at its end (`_drop_own_sets`). The per-test reset deliberately keeps
#: `g_kSetManager._sets` (tests/conftest.py: module fixtures rely on it), so
#: a set left there outlives the test with its ships, whose rows the next
#: test's forget_rows drops: every later step scan then meets a row-less
#: ship in the Ships roster (`scan_excluded no_row`; T20 slice 20-G5a fix
#: round 1 found it polluting test_combat_drain_native's boundary pin).
_OWN_SETS = []


@pytest.fixture(autouse=True)
def _drop_own_sets():
    yield
    sets = App.g_kSetManager._sets
    while _OWN_SETS:
        name, s = _OWN_SETS.pop()
        if sets.get(name) is s:
            del sets[name]


def _set(name):
    s = App.SetClass_Create()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    _OWN_SETS.append((name, s))
    return s


def _ship(name, pset=None, pos=(0.0, 0.0, 0.0)):
    s = ShipClass()
    s.SetName(name)
    s.SetTranslateXYZ(*pos)
    if pset is not None:
        pset.AddObjectToSet(s, name)
    return s


def test_obstacles_read_the_set_index_through_c(monkeypatch):
    """H9: a one-set frame's obstacles are its Planets, read from the set
    index's C class list (not `_dauntless_host.set_index_class_objects`)."""
    from engine.appc.planet import Planet_Create
    pset = _set("A8c-3 Arena")
    planet = Planet_Create(1000.0, "")
    planet.SetName("Rock")
    pset.AddObjectToSet(planet, "Rock")
    planet.SetTranslateXYZ(0.0, 10000.0, 0.0)
    ship = _ship("ship", pset)
    oracle = _h.warp_obstacles_for(ship)
    assert [o[0] for o in oracle] == ["Rock"]
    booms = _patch(monkeypatch, "set_index_class_objects")
    assert _h.warp_obstacles_for(ship) == oracle
    assert booms["set_index_class_objects"].calls == []


def _angle_to(r, t):
    """The rotation angle between two TGMatrix3s (their relative trace)."""
    import math
    a, b = r.as_tuple(), t.as_tuple()
    tr = sum(a[3 * k + i] * b[3 * k + i] for i in range(3) for k in range(3))
    return math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0)))


def test_the_dash_arrival_turn_rate_is_the_c_limits_and_k_turn_rate(monkeypatch):
    """H10: an arrival turn steps at the live angular limit, else the helm's
    kTurnRate (1.5 rad/s, ship_motion_native.h) -- not
    `_dauntless_host.motion_limits`, not `_PlayerControl.TURN_RATE_RAD_PER_S`."""
    from engine.appc import dash
    from engine.host_loop import _PlayerControl
    from engine.appc.math import TGPoint3
    monkeypatch.setattr(dash, "_heading_standoffs", lambda p: {})
    pset = _set("A8c-3 Turn")
    player = _ship("P", pset)
    assert _h.motion_limits(player)[3] is False       # no angular limit: kTurnRate
    target = App.TGMatrix3()
    target.MakeRotation(1.0, TGPoint3(0.0, 0.0, 1.0))
    booms = _patch(monkeypatch, "motion_limits")
    monkeypatch.setattr(_PlayerControl, "TURN_RATE_RAD_PER_S", 99.0)
    before = _angle_to(player.GetWorldRotation(), target)
    player.__dict__["_arrival_turn"] = (target, pset)
    dash.tick(player, _DT)
    assert dash.is_arrival_turning(player)
    after = _angle_to(player.GetWorldRotation(), target)
    assert before - after == pytest.approx(1.5 * _DT, abs=1e-9)
    assert booms["motion_limits"].calls == []
    dash.cancel_arrival_turn(player)


class _Fake:
    """What a patched `_dauntless_host.WarpFlight` / `.Dash` names."""


def _flight_and_dash_types(setattr_):
    """H11's scene: a flight and a dash made while `_dauntless_host.
    WarpFlight` / `.Dash` name _Fake; (the flight is the C type, the dash is
    the C type). `setattr_(obj, name, value)` makes each patch."""
    from engine.appc import dash
    real_flight, real_dash = _h.WarpFlight, _h.Dash
    setattr_(_h, "WarpFlight", _Fake)
    setattr_(_h, "Dash", _Fake)
    setattr_(dash, "_heading_standoffs", lambda p: {})
    ship = _ship("W", _set("A8c-3 Flight"))
    target = _ship("T", pos=(0.0, 10000.0, 0.0))
    assert ship.InSystemWarp(target, 100.0) == 1
    flight_is_c = type(_h.warp_flight_of(ship)) is real_flight
    player = _ship("P", _set("A8c-3 Dash"))
    setattr_(dash, "_take_conn", lambda p: None)
    setattr_(dash, "_helm_sync", lambda p: None)
    setattr_(dash, "_start_enter_warp", lambda p: None)
    assert dash.start_heading(player, {}) is True
    dash_is_c = type(dash._state(player)) is real_dash
    dash.abandon(player)
    return flight_is_c, dash_is_c


def test_a_flight_and_a_dash_are_the_c_types(monkeypatch):
    """H11: InSystemWarp's flight and a dash's record are the C types, not
    whatever `_dauntless_host.WarpFlight` / `.Dash` name."""
    assert _flight_and_dash_types(monkeypatch.setattr) == (True, True)


def test_the_parts_time_observers_body_is_the_c_time_to_reach(monkeypatch):
    """Finding (A8c-2): the observer is handed the C time_to_reach as its
    `body`, not whatever `_dauntless_host.art_time_to_reach` names when the
    observer is set."""
    from tests.helpers import parts_time
    booms = _patch(monkeypatch, "art_time_to_reach")
    seen = []

    def observer(ship, state, body):
        seen.append(body(ship, state))
        return seen[-1]
    parts_time.install(monkeypatch, observer)
    ship = _ship("W", _set("A8c-3 Parts"))
    assert _h.warp_parts_warp_time(ship) == 0.0      # rig-less: the C answer 0.0
    assert seen == [0.0]
    assert booms["art_time_to_reach"].calls == []


# ── getters (getters_rows.cc H12, getters_store.cc H13) ─────────────────────

@pytest.mark.parametrize("round_", ["patched", "unpatched", "patched again"])
def test_the_row_and_store_getters_never_fetch_the_host_functions(
        monkeypatch, round_):
    """H12: the row getters' callees never include `_dauntless_host.
    point_copy`. H13: a non-exact `_xform` reads the store through the C
    transform_point, not `_dauntless_host.transform_point`."""
    booms = (_patch(monkeypatch, "point_copy", "transform_point")
             if round_ != "unpatched" else {})
    assert _getter_reads() == _GETTER_READS
    assert all(b.calls == [] for b in booms.values())


_GETTER_READS = ((1.5, -2.25, 3.0), 2.0, (0.0, 0.0, 0.0))


def _getter_reads():
    """H12 / H13's reads: a world location through the body's generic
    `_xform` route, a radius and a velocity off the row."""
    o = ObjectClass()
    o.SetTranslateXYZ(1.5, -2.25, 3.0)
    i, g = o._xform
    o._xform = [i, g]                                 # the body's generic way
    p = o.GetWorldLocation()
    o._xform = (i, g)
    ship = ShipClass()
    ship.SetRadius(2.0)
    v = ship.GetVelocityTG()
    return (p.x, p.y, p.z), ship.GetRadius(), (v.x, v.y, v.z)


# ── H4, H11-H13 with NOTHING latched: a fresh process ───────────────────────
# The pins above run in a process where an earlier test (or their own
# unpatched oracle) may already have used the real function, so a by-name
# fetch that LATCHES its first answer would pass them. Here the host names
# are patched before anything in the process has drawn, read a getter or
# made a flight, and the answers are compared with this process's unpatched
# ones.

_LATCHED_NAMES = _RNG_NAMES + ("point_copy", "transform_point")


def _fresh_process_answers():
    """Run in the child: patch first, then every scene; the answers and the
    patched names that were called."""
    from engine.appc import native_combat as nc
    nc.configure({})
    called = []

    def boom(name):
        def patched(*args, **kwargs):
            called.append(name)
            raise AssertionError(name)
        return patched
    for name in _LATCHED_NAMES:
        setattr(_h, name, boom(name))
    answers = {"types": _flight_and_dash_types(setattr),
               "getters": _getter_reads()}
    for draw in _DRAWS:
        answers[draw.__name__] = draw()
    answers["called"] = called
    return answers


def test_nothing_latched_a_patch_before_first_use_is_not_followed(tmp_path):
    import ast
    import os
    import subprocess
    import sys
    from pathlib import Path
    env = dict(os.environ)
    env["DAUNTLESS_DATA_DIR"] = str(tmp_path / "data")
    code = ("import App\n"
            "from tests.unit import test_checkpoint_a_c_lookups_a8c3 as t\n"
            "print('ANSWERS', repr(t._fresh_process_answers()))\n")
    out = subprocess.run([sys.executable, "-c", code],
                         cwd=Path(__file__).resolve().parents[2], env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("ANSWERS ")]
    got = ast.literal_eval(line[-1][len("ANSWERS "):])
    assert got.pop("called") == []
    assert got.pop("types") == (True, True)
    assert got.pop("getters") == _GETTER_READS
    assert sorted(got) == sorted(d.__name__ for d in _DRAWS)
    for draw in _DRAWS:
        assert got[draw.__name__] == draw(), draw.__name__


# ── torpedoes (torpedoes_native.cc H14) ─────────────────────────────────────

@pytest.fixture
def _k3():
    from engine.appc import native_combat as nc, projectiles
    nc.reset()
    nc.configure({})
    nc.torpedo_table_rebuild(projectiles._active)
    yield projectiles
    for t in list(projectiles._active):
        projectiles.expire(t)
    nc.reset()


def test_a_torpedos_visual_is_pushed_through_the_c_setter(monkeypatch, _k3):
    """H14: the visual record reaches the torpedo's row through the C body
    of combat_torp_set_visual; a patch of the binding is not called."""
    from engine.appc.projectiles import Torpedo
    booms = _patch(monkeypatch, "combat_torp_set_visual")
    t = Torpedo()
    _k3.register(t)
    row = lambda: _h.combat_torp_dump(t.__dict__["_k3_row"])  # noqa: E731
    assert row()["visual"]["core_texture"] == ""
    t.CreateTorpedoModel("a.tga", None, 1, 2, "b.tga", None, 7, 5, 1,
                         "c.tga", None, 2, 0.5, 0.25)
    assert float(row()["visual"]["light_base"]).hex() == (7.0).hex()
    assert row()["visual"]["num_flares"] == 2
    assert booms["combat_torp_set_visual"].calls == []


# ── ships (ships_native.cc SetTarget) ───────────────────────────────────────

def test_set_target_counts_the_target_in_the_set_index_through_c(monkeypatch):
    """Finding (A8c-2): ShipClass.SetTarget tells the set index through its
    C function (the deleted set_index.on_target_changed only forwarded to
    `_dauntless_host.set_index_set_target`, which is not called)."""
    pset = _set("A8c-3 Targets")
    a, b = _ship("A", pset), _ship("B", pset)
    booms = _patch(monkeypatch, "set_index_set_target")
    assert _h.set_index_targeted_by(pset, b.GetObjID()) == 0
    a.SetTarget(b)
    assert _h.set_index_targeted_by(pset, b.GetObjID()) == 1
    a.SetTarget(None)
    assert _h.set_index_targeted_by(pset, b.GetObjID()) == 0
    assert booms["set_index_set_target"].calls == []
