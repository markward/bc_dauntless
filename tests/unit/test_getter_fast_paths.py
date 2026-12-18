"""The C getters' stock fast paths are TAKEN, not merely exact.

native/src/host/method_getters.cc was split into getters_*.cc (Stage 4d
Task 6; spec docs/superpowers/specs/2026-11-16-native-app-stage4d-main-
design.md section 2.6). Every verdict cache, held fact and the descriptor
list the fast paths read must be ONE object shared by those units: a copy
per unit would still compile, and every answer would stay exact (the
differentials could not see it), but a fast path deciding from another
unit's empty copy would silently go generic. So this file asks which fast
paths a call actually took.

Test-only surface: ``_test_getter_fast_path(obj, getter_id, *args)`` calls
the fixed getter ``getter_id`` (or one of the roster reads named below) on
``obj`` and returns ``(result, sites)``: what the call returned and the
names of the fast-path sites it passed through, in a fixed order. The
roster reads: ``radius_positive``, ``k2_planet_location``,
``k2_planet_world_radius``, ``k2_planet_hidden``.
"""
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h

from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.planet import Planet
from engine.appc.properties import SubsystemProperty
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShipSubsystem

# (owned_fast and dict_field, which no site reported since T20 slice 20-G1,
# are deleted with the asserts that they were absent, which could no longer
# fail: T20 slice 20-G5b, review X M-4.)
_SITES = ("slot_dict", "xform_dict", "store_read",
          "ship_dict", "bag_read", "own_body", "reaches_fixed",
          "point_doubles", "relpos_doubles", "hidden_body", "children_row")


def _sites(obj, getter_id, *args):
    out, sites = _h._test_getter_fast_path(obj, getter_id, *args)
    assert set(sites) <= set(_SITES)
    assert list(sites) == [s for s in _SITES if s in sites]  # the fixed order
    return out, set(sites)


def _ship():
    s = ShipClass()
    s.SetTranslateXYZ(1.0, 2.0, 3.0)
    return s


def _subsystem():
    sub = ShipSubsystem("Sub")
    _tv = 100.0, 40.0, 0.5; _sm.put(sub, _max_condition=_tv[0]); _sm.put(sub, _condition=_tv[1]); _sm.put(sub, _disabled_percentage=_tv[2])
    prop = SubsystemProperty("Prop")
    prop.SetMaxCondition(200.0)
    sub.SetProperty(prop)
    return sub


# ── each unit's fast path, on a stock engine object ────────────────────────

@pytest.mark.parametrize("getter_id", [
    "ObjectClass.GetWorldLocation", "ObjectClass.GetTranslate",
    "ObjectClass.GetWorldRotation", "ObjectClass.GetRotation",
    "ObjectClass.GetWorldForwardTG", "ObjectClass.GetWorldLeftTG"])
def test_store_getters_read_the_store_directly(getter_id):
    ship = _ship()
    method = getter_id.split(".")[1]
    out, sites = _sites(ship, getter_id)
    assert {"xform_dict", "store_read"} <= sites
    assert out == getattr(ship, method)()


def test_get_radius_reads_the_record():
    # The radius and scale are members of the NATIVE RECORD since C runtime
    # phase 2 Task 8 (objects_native.h): read in place, no replica, no dict.
    ship = _ship()
    ship.SetRadius(2.5)
    ship.SetScale(2.0)
    out, sites = _sites(ship, "ObjectClass.GetRadius")
    assert out == ship.GetRadius() == 5.0


def test_get_acceleration_tg_reads_the_record():
    # The commanded acceleration is a member of the NATIVE RECORD since T20
    # slice 20-M2 (its owned descriptor and the getter's replica of it are
    # deleted): read in place, no replica, no dict.
    from tests.helpers import ship_members
    ship = _ship()
    ship_members.put(ship, _acceleration=(1.5, -2.0, 0.25))
    out, sites = _sites(ship, "PhysicsObjectClass.GetAccelerationTG")
    got = ship.GetAccelerationTG()
    assert (out.x, out.y, out.z) == (got.x, got.y, got.z) == (1.5, -2.0, 0.25)


@pytest.mark.parametrize("getter_id", [
    # ShipClass.IsCloaked reads the cloak slot's C getter since C runtime
    # phase 2 Task 13 fix round 1 (ships_native.h): no owned replica.
    "ShipClass.IsCloaked",
    "PhysicsObjectClass.GetVelocityTG", "DamageableObject.IsDead",
    "DamageableObject.IsDying", "DamageableObject.GetLifeTime"])
def test_record_reads_take_no_fast_path_site(getter_id):
    """The ObjectClass family's getters read the NATIVE RECORD in place (C
    runtime phase 2 Task 8): none of the counted fast paths -- no dict
    read, no store read, no own-body or fixed-getter call -- is taken (fix
    round 1, review X m-6: the replica sites this asserted absent are
    deleted, so the pin is now that NO site is taken)."""
    ship = _ship()
    method = getter_id.split(".")[1]
    out, sites = _sites(ship, getter_id)
    assert sites == set(), sites
    assert out == getattr(ship, method)()


def test_is_doing_in_system_warp_reads_both_dicts():
    # The flight is native since C runtime phase 2 Task 15 (travel_native.h
    # has_flight: its instance-dict slot, read in C); then the ship's dict
    # for `_doing_in_system_warp`, never the dict field.
    ship = _ship()
    out, sites = _sites(ship, "ShipClass.IsDoingInSystemWarp")
    assert "ship_dict" in sites
    assert out == ship.IsDoingInSystemWarp()


def test_condition_percentage_reads_the_record_with_no_fast_path_site():
    """C runtime phase 2 Task 9: the percentage is the subsystem family's C
    function over its native record and the template's typed member
    (subsystems_native.h): none of method_getters' fast paths (the owned
    replica, the dict field, the own-body call) is taken."""
    sub = _subsystem()
    out, sites = _sites(sub, "ShipSubsystem.GetConditionPercentage")
    assert sites == set()
    assert out == sub.GetConditionPercentage() == 0.2


def test_relative_position_runs_in_doubles():
    ship = _ship()
    out, sites = _sites(ship, "ShipClass.GetRelativePositionInfo",
                        TGPoint3(4.0, 6.0, 3.0))
    # The store getters' C functions, always (C runtime phase 2 Task 13: no
    # reaches_fixed verdict left to take).
    assert {"xform_dict", "store_read", "point_doubles",
            "relpos_doubles"} <= sites
    assert "reaches_fixed" not in sites
    assert out[1] == ship.GetRelativePositionInfo(TGPoint3(4.0, 6.0, 3.0))[1] == 5.0


def test_the_radius_filter_reaches_get_radius():
    ship = _ship()
    ship.SetRadius(1.0)
    out, sites = _sites(ship, "radius_positive")
    # The record's radius (Task 8): never the method, never a replica.
    assert "reaches_fixed" not in sites
    assert out is True


def test_the_planet_rows_take_their_fast_paths():
    p = Planet()
    p.SetTranslateXYZ(7.0, 8.0, 9.0)
    # An ObjectClass planet (objects::is_object_class): GetWorldLocation's
    # store read; the radius and the hidden flag from the NATIVE RECORD
    # (C runtime phase 2 Task 8), no replica, no dict.
    out, sites = _sites(p, "k2_planet_location")
    assert {"xform_dict", "store_read"} <= sites
    assert out == (7.0, 8.0, 9.0)
    out, sites = _sites(p, "k2_planet_world_radius")
    assert out == float(p.GetRadius())
    out, sites = _sites(p, "k2_planet_hidden")
    assert out is False


def test_the_planet_location_is_the_store_read_unless_the_point_is_patched(monkeypatch):
    """Checkpoint A sweep A5b (R-t8-5): an ObjectClass planet's location
    comes from the store with the same sites as before (the store read, the
    point's doubles) and no TGPoint3 built for it; a patched TGPoint3 slot
    still builds the point and reads it as Python does."""
    p = Planet()
    p.SetTranslateXYZ(7.0, 8.0, 9.0)
    out, sites = _sites(p, "k2_planet_location")
    assert out == (7.0, 8.0, 9.0)
    assert sites == {"xform_dict", "store_read", "point_doubles"}
    monkeypatch.setattr(TGPoint3, "x", property(lambda self: 42.0))
    out, sites = _sites(p, "k2_planet_location")
    assert out == (42.0, 8.0, 9.0)
    assert sites == {"xform_dict", "store_read"}


# ── the hook reports a generic call as generic ─────────────────────────────

def test_an_override_is_never_called():
    """C runtime phase 2 Task 13: GetRelativePositionInfo reads the store,
    whatever a subclass overrides (method_table.h THE RULE)."""
    class Moved(ShipClass):
        def GetWorldLocation(self):
            raise AssertionError("never called")

        def GetWorldRotation(self):
            raise AssertionError("never called")

    ship = Moved()
    out, sites = _sites(ship, "ShipClass.GetRelativePositionInfo",
                        TGPoint3(3.0, 4.0, 0.0))
    assert {"xform_dict", "store_read"} <= sites
    assert out[1] == ship.GetRelativePositionInfo(TGPoint3(3.0, 4.0, 0.0))[1] == 5.0


def test_a_dict_with_a_non_str_key_is_reported_generic():
    # A non-str key can run Python during a lookup: such a dict is never
    # read directly (str_keys_only), so `_xform` is asked of
    # PyObject_GetAttr. (Re-anchored on GetWorldLocation, whose `_xform`
    # read is a dict read, by T20 slice 20-G5b fix round 1, review X m-6:
    # GetRadius reads the native record, no dict at all.)
    ship = _ship()
    out, sites = _sites(ship, "ObjectClass.GetWorldLocation")
    assert "xform_dict" in sites                    # the dict read, str keys
    want = (out.x, out.y, out.z)
    ship.__dict__[1] = "a non-str key"
    out, sites = _sites(ship, "ObjectClass.GetWorldLocation")
    assert "xform_dict" not in sites and "store_read" in sites
    assert (out.x, out.y, out.z) == want


def test_an_unknown_id_is_a_key_error():
    with pytest.raises(KeyError):
        _h._test_getter_fast_path(_ship(), "NoSuch.Getter")


@pytest.mark.parametrize("getter_id", [
    "ObjectClass.GetRadius", "DamageableObject.IsDead",
    "ShipSubsystem.GetConditionPercentage"])
def test_a_receiver_the_getter_is_not_installed_on_is_a_type_error(getter_id):
    # As the installed method descriptor would answer: the getter's C body
    # is never handed an object of another class (Stage 4d Task 6 review).
    with pytest.raises(TypeError, match="not installed"):
        _h._test_getter_fast_path(object(), getter_id)
    with pytest.raises(TypeError, match="not installed"):
        _h._test_getter_fast_path(_subsystem() if getter_id.startswith(
            "ObjectClass") or getter_id.startswith("Damageable") else _ship(),
            getter_id)
