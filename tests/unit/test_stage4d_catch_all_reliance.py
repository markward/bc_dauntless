"""Engine sites that leaned on the catch-all __getattr__ keep today's outcome
explicitly (native App layer Stage 4d, spec
docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md R1).

Each test asserts the outcome the catch-all's stub chain gave, now on the
real classes (Task 4 removed the catch-alls; until then the tests ran under
a strict helper that failed any lookup only a catch-all answered).
Sites with their own scaffolding are pinned in their own test files
(test_actions, test_keyboard_binding, test_raw_keyboard_dispatch, test_set,
test_ship_death, test_target_list_view, test_manual_aim).
"""
from tests.helpers import obj_ids  # noqa: E402
import App
from engine.appc import combat
from engine.appc.objects import DamageableObject
from engine.appc.planet import Planet
from engine.core.ids import TGObject
from tests.helpers import ship_members


class _Bare(TGObject):
    """A TGObject with no BC surface of its own beyond TGObject's."""


def test_a_plain_damageable_has_no_subsystems(monkeypatch):
    assert list(combat._iter_subsystems(DamageableObject())) == []


def test_shields_never_block_on_a_damageable_or_a_planet(monkeypatch):
    assert combat.shields_block(DamageableObject()) is False
    assert combat.shields_block(Planet(90.0, "planet.nif")) is False


def test_a_typed_event_posts_without_an_object_id(monkeypatch):
    # AddEvent's id release is C's (native/src/host/event_bus.cc
    # release_event, a getattr with a None default). A typed event has no
    # `_obj_id`: the lookup misses and releases nothing, as the catch-all's
    # stub did before Stage 4d (integration ruling, final review I3).
    from engine.core import ids
    before = obj_ids.strong_count()
    for make in (App.TGIntEvent_Create, App.TGFloatEvent_Create,
                 App.TGStringEvent_Create):
        evt = make()
        evt.SetEventType(App.Game_GetNextEventType())
        App.g_kEventManager.AddEvent(evt)      # releases no id: it has none
    assert obj_ids.strong_count() == before


def test_a_tgobject_with_no_ship_script_has_no_hardpoint_leaf(monkeypatch):
    from engine.appc.override_routing import hardpoint_leaf_for_ship
    assert hardpoint_leaf_for_ship(_Bare()) is None


def test_a_non_subsystem_in_a_ship_subsystem_slot_has_no_mount(monkeypatch):
    from engine.appc import part_severance
    ship = App.ShipClass_Create("WrongKind")
    other = App.ShipClass_Create("AnObject")
    ship_members.put(ship, _sensor_subsystem=other)              # an object, not a subsystem
    subs = [s for s, _m in part_severance._mounted_subsystems(ship)]
    assert other not in subs


def test_a_real_ship_has_no_flat_subsystem_list(monkeypatch):
    from engine.shields import _find_shield_property
    ship = App.ShipClass_Create("NoProps")
    assert _find_shield_property(ship) is None


def test_a_planet_target_reads_zero_speed(monkeypatch):
    from engine.ui.ship_display_panel import _range_and_speed_to
    player = App.ShipClass_Create("Player")
    planet = Planet(90.0, "planet.nif")
    _rng, speed = _range_and_speed_to(planet, player)
    assert speed == 0.0


def test_a_dying_ship_skips_objects_with_no_target_of_their_own(monkeypatch):
    # The lock scan is native since Stage 9+10 Task C1: it walks
    # iter_ships()'s roster (ships only, by the set index's flags), so an
    # object with no GetTarget of its own in the same set is never asked.
    from engine.appc import ship_death
    dying = App.ShipClass_Create("Dying")
    shooter = App.ShipClass_Create("Shooter")
    shooter.SetTarget(dying)
    hulk = DamageableObject()                   # no GetTarget of its own
    pSet = App.SetClass_Create()
    for name, obj in (("Hulk", hulk), ("Shooter", shooter), ("Dying", dying)):
        pSet.AddObjectToSet(obj, name)
    App.g_kSetManager.AddSet(pSet, "catch_all_locks")
    try:
        ship_death._clear_target_locks(dying)
    finally:
        App.g_kSetManager._sets.pop("catch_all_locks", None)
    assert shooter.GetTarget() is None


def test_a_subsystem_standing_for_its_repair_row_takes_the_arrow(monkeypatch):
    from engine.ui import ui_attention
    from engine.appc.tg_ui.widgets import ensure_widget_id
    ship = App.ShipClass_Create("Arrowed")
    sensors = ship.GetSensorSubsystem()
    ui_attention.hide_pointer_arrows()
    try:
        ui_attention.show_pointer_arrow(None, sensors, 0, 0.0, None)
        assert ensure_widget_id(sensors) in ui_attention.highlighted_ids()
    finally:
        ui_attention.hide_pointer_arrows()
