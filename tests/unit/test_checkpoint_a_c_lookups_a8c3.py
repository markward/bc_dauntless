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


@pytest.mark.parametrize("draw", [_point_draw, _presentation_point_draw,
                                  _orientation_draw])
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
