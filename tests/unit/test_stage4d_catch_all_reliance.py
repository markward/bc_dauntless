"""Engine sites that leaned on the catch-all __getattr__ keep today's outcome
explicitly (native App layer Stage 4d, spec
docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md R1).

Each test runs under tests/helpers/no_catch_all.strict: a lookup only a
catch-all answers fails the test, so a guard still leaning on one cannot
hide (and a site that swallows every Exception is caught by the list
`strict` returns); the assertion is the outcome the catch-all's stub
chain gave.
Sites with their own scaffolding are pinned in their own test files
(test_actions, test_keyboard_binding, test_raw_keyboard_dispatch, test_set,
test_ship_death, test_target_list_view, test_manual_aim).
"""
import App
from engine.appc import combat
from engine.appc.objects import DamageableObject
from engine.appc.planet import Planet
from engine.core.ids import TGObject
from tests.helpers.no_catch_all import strict


class _Bare(TGObject):
    """A TGObject with no BC surface of its own beyond TGObject's."""


def test_a_plain_damageable_has_no_subsystems(monkeypatch):
    reached = strict(monkeypatch)
    assert list(combat._iter_subsystems(DamageableObject())) == []
    assert reached == []


def test_shields_never_block_on_a_damageable_or_a_planet(monkeypatch):
    reached = strict(monkeypatch)
    assert combat.shields_block(DamageableObject()) is False
    assert combat.shields_block(Planet(90.0, "planet.nif")) is False
    assert reached == []


def test_a_typed_event_posts_without_an_object_id(monkeypatch):
    # No strict helper here: since Stage 4d-events the id release is C's
    # (native/src/host/event_bus.cc release_event), and its `_obj_id`
    # lookup reaches the typed event's catch-all until Task 4 removes it.
    # The answer was a stub, which released nothing; without the catch-all
    # the lookup misses and releases nothing (integration ruling, final
    # review I3). This test pins that posting works and releases no id.
    from engine.core import ids
    before = len(ids._registry)
    for make in (App.TGIntEvent_Create, App.TGFloatEvent_Create,
                 App.TGStringEvent_Create):
        evt = make()
        evt.SetEventType(App.Game_GetNextEventType())
        App.g_kEventManager.AddEvent(evt)      # releases no id: it has none
    assert len(ids._registry) == before


def test_a_tgobject_with_no_ship_script_has_no_hardpoint_leaf(monkeypatch):
    from engine.appc.override_routing import hardpoint_leaf_for_ship
    reached = strict(monkeypatch)
    assert hardpoint_leaf_for_ship(_Bare()) is None
    assert reached == []


def test_a_non_subsystem_in_a_ship_subsystem_slot_has_no_mount(monkeypatch):
    from engine.appc import part_severance
    ship = App.ShipClass_Create("WrongKind")
    other = App.ShipClass_Create("AnObject")
    ship._sensor_subsystem = other              # an object, not a subsystem
    reached = strict(monkeypatch)
    subs = [s for s, _m in part_severance._mounted_subsystems(ship)]
    assert other not in subs
    assert reached == []


def test_a_real_ship_has_no_flat_subsystem_list(monkeypatch):
    from engine.shields import _find_shield_property
    ship = App.ShipClass_Create("NoProps")
    reached = strict(monkeypatch)
    assert _find_shield_property(ship) is None
    assert reached == []


def test_a_planet_target_reads_zero_speed(monkeypatch):
    from engine.ui.ship_display_panel import _range_and_speed_to
    player = App.ShipClass_Create("Player")
    planet = Planet(90.0, "planet.nif")
    reached = strict(monkeypatch)
    _rng, speed = _range_and_speed_to(planet, player)
    assert speed == 0.0
    assert reached == []


def test_a_dying_ship_skips_objects_with_no_target_of_their_own(monkeypatch):
    from engine.appc import ship_death, ship_iter
    dying = App.ShipClass_Create("Dying")
    shooter = App.ShipClass_Create("Shooter")
    shooter.SetTarget(dying)
    hulk = DamageableObject()                   # no GetTarget of its own
    monkeypatch.setattr(ship_iter, "iter_ships",
                        lambda **_k: iter((hulk, shooter, dying)))
    reached = strict(monkeypatch)
    ship_death._clear_target_locks(dying)
    assert shooter.GetTarget() is None
    assert reached == []


def test_a_subsystem_standing_for_its_repair_row_takes_the_arrow(monkeypatch):
    from engine.ui import ui_attention
    from engine.appc.tg_ui.widgets import ensure_widget_id
    ship = App.ShipClass_Create("Arrowed")
    sensors = ship.GetSensorSubsystem()
    ui_attention.hide_pointer_arrows()
    reached = strict(monkeypatch)
    try:
        ui_attention.show_pointer_arrow(None, sensors, 0, 0.0, None)
        assert ensure_widget_id(sensors) in ui_attention.highlighted_ids()
    finally:
        ui_attention.hide_pointer_arrows()
    assert reached == []
