"""Stage 7b Task 2: a subsystem's geometry, beam visuals and structure (B1 +
B2, 31 fields), C++-owned since native App layer Stage 7b (spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5, trap §6.1-6.2), and its native record's since C runtime phase 2
Task 9 (native/src/host/subsystems_native.h: no descriptor; the descriptor
mechanics this file pinned went with them).

Still pinned here: no member sits in the instance dict while the row
lives; a row-less subsystem keeps its values; a malformed property colour
keeps the default; SetProperty bumps the part-map generation for the
property and the position (§6.2); an added child is a whole write that
bumps the children generation; and GetNumChildSubsystems / GetChildSubsystem equal
their deleted Python bodies (in range, out of range, by name, row-less).
Boots nothing."""
from tests.helpers import sub_members as _sm
from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import inspect
import threading

import pytest

import _dauntless_host as _h

import App  # noqa: F401  (the engine's App surface, as the engine imports it)
from engine.appc import c_getters
from engine.appc import native_combat as nc
from engine.appc import subsystems, weapon_subsystems
from engine.appc.math import TGPoint3
from engine.appc.subsystems import ShipSubsystem
from engine.appc.weapon_subsystems import (PhaserBank, PulseWeapon,
                                           TorpedoTube, WeaponSystem)
from tests.helpers.rowless import forget_row

_FLOATS = (
    "_radius", "_arc_width_lo", "_arc_width_hi", "_arc_height_lo",
    "_arc_height_hi", "_length", "_length_texture_tile_per_unit",
    "_phaser_width", "_main_radius", "_core_scale", "_taper_radius",
    "_taper_ratio", "_taper_min_length", "_taper_max_length",
    "_perimeter_tile", "_texture_speed", "_max_damage",
    "_max_damage_distance", "_damage_radius_factor")
#: The B1 + B2 names (once each an owned descriptor; record members now).
KINDS = _FLOATS + (
    "_arc_set", "_num_sides", "_position", "_direction", "_up", "_right",
    "_outer_shell_color", "_inner_core_color", "_parent_subsystem",
    "_parent_ship", "_property", "_children")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _subclasses():
    out = []
    for module in (subsystems, weapon_subsystems):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, ShipSubsystem) and cls not in out:
                out.append(cls)
    return out


def _off_main(fn):
    err = []

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - reported below
            err.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert not err, err


# ── the declarations ──────────────────────────────────────────────────────


def _bank():
    from engine.appc.properties import PhaserProperty
    prop = PhaserProperty("Bank")
    prop.SetPosition(1.0, 2.0, 3.0)
    prop.SetMaxDamage(10)
    prop.SetNumSides(8)
    prop.SetOuterShellColor((1, 0.5, 0, 1))
    bank = PhaserBank("Bank")
    bank.SetProperty(prop)
    return bank, prop


def test_no_owned_name_in_the_dict_while_the_row_lives():
    bank, prop = _bank()
    system = WeaponSystem("Phasers")
    system.AddChildSubsystem(bank)
    for o in (bank, system):
        assert handle_of(o) is not None
        assert not (set(KINDS) & set(o.__dict__)), sorted(
            set(KINDS) & set(o.__dict__))
    # The reads are the row's, normalised (spec §8.1).
    assert _sm.get(bank, '_property') is prop
    assert _sm.get(bank, '_parent_subsystem') is system
    assert _sm.get(system, '_children') == (bank,)
    assert type(_sm.get(bank, '_max_damage')) is float and _sm.get(bank, '_max_damage') == 10.0
    assert type(_sm.get(bank, '_num_sides')) is int and _sm.get(bank, '_num_sides') == 8
    assert _sm.get(bank, '_outer_shell_color') == (1.0, 0.5, 0.0, 1.0)
    assert all(type(c) is float for c in _sm.get(bank, '_outer_shell_color'))
    p = bank.GetPositionTG()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
    assert p is not bank.GetPositionTG()            # a fresh point each read


def test_a_rowless_subsystem_keeps_its_values_in_the_dict():
    bank, prop = _bank()
    forget_row(bank)
    assert handle_of(bank) is None
    assert _sm.get(bank, '_property') is prop and _sm.get(bank, '_num_sides') == 8
    assert bank.GetPositionTG().y == 2.0


# ── SetProperty's colour gate (spec §5.3) ──────────────────────────────────

class _BadColour:
    """A mod property whose outer shell colour is a malformed 4-tuple."""

    def GetOuterShellColor(self):
        return (1.0, "red", 0.0, 1.0)

    def GetInnerCoreColor(self):
        return (0.25, 0.5, 0.75, 1.0)


@pytest.mark.parametrize("rowless", [False, True])
def test_a_malformed_property_colour_keeps_the_default(
        rowless):
    sub = ShipSubsystem("Emitter")
    if rowless:
        forget_row(sub)
    sub.SetProperty(_BadColour())                   # does not raise
    # (C runtime phase 2 Task 9: the record refuses it in SetProperty's C
    # copy; the deleted descriptor's refusal counter went with it.)
    assert _sm.get(sub, '_outer_shell_color') == (1.0, 1.0, 1.0, 1.0)
    assert sub.GetInnerCoreColor() == (0.25, 0.5, 0.75, 1.0)


# ── the part-map generation (spec trap §6.2) ──────────────────────────────

def _value(name):
    if name == "_position":
        return TGPoint3(4.0, 5.0, 6.0)
    # A template is made on the main thread (C runtime phase 2 Task 7 fix
    # round 1: its record's allocation refuses off it).
    from engine.appc.properties import SubsystemProperty
    return SubsystemProperty("P")


def _write(sub, name, value=None):
    setattr(sub, name, _value(name) if value is None else value)


def test_set_property_bumps_for_the_property_and_the_position():
    from engine.appc.properties import SubsystemProperty
    prop = SubsystemProperty("P")
    prop.SetPosition(1.0, 1.0, 1.0)
    sub = ShipSubsystem("S")
    g = nc.part_gen()
    sub.SetProperty(prop)
    assert nc.part_gen() == g + 2


@pytest.mark.parametrize("name", ["_direction", "_up", "_right"])
def test_another_point_bumps_nothing(name):
    sub = ShipSubsystem("S")
    g = nc.part_gen()
    setattr(sub, name, TGPoint3(0.0, 0.0, 1.0))
    assert nc.part_gen() == g


# ── AddChildSubsystem: a whole write ──────────────────────────────────────

def test_an_added_child_is_a_whole_write_and_bumps_children_gen():
    parent, a, b = ShipSubsystem("P"), ShipSubsystem("A"), ShipSubsystem("B")
    g = _h.children_gen()
    parent.AddChildSubsystem(a)
    assert _h.children_gen() == g + 1
    parent.AddChildSubsystem(b)
    assert _h.children_gen() == g + 2
    assert _sm.get(parent, '_children') == (a, b)
    assert _h.combat_dump(handle_of(parent))["_children"] == [
        handle_of(a), handle_of(b)]
    assert _sm.get(a, '_parent_subsystem') is parent and b.GetParentSubsystem() is parent


# ── the C child getters ───────────────────────────────────────────────────

def test_the_child_getters_are_c_fixed_getters():
    for method in ("GetNumChildSubsystems", "GetChildSubsystem"):
        assert type(vars(ShipSubsystem)[method]).__name__ == \
            "method_descriptor", method
        assert (ShipSubsystem, method,
                "fixed:ShipSubsystem." + method) in c_getters.INSTALLED
        for cls in _subclasses():         # no subclass shadows it
            assert inspect.getattr_static(cls, method) is \
                vars(ShipSubsystem)[method], (cls, method)


class _Plain:
    """A member the mirror cannot name (-2 in the row; kept in the side
    list), with a name."""

    def GetName(self):
        return "plain"


def _family():
    parent = WeaponSystem("Sys")
    kids = [ShipSubsystem("K%d" % i) for i in range(3)]
    for k in kids:
        parent.AddChildSubsystem(k)
    return parent, kids


_ARGS = [0, 1, 2, 3, -1, 5, 2 ** 70, -(2 ** 70), True, False, "K1", "none",
         None, 1.0, b"K1"]


def _child_subsystem_body(self, arg=None):
    """GetChildSubsystem's deleted Python body (its reference), over the
    record's children (C runtime phase 2 Task 9)."""
    if arg is None:
        return None
    children = _sm.get(self, '_children')
    if isinstance(arg, int):
        return children[arg] if 0 <= arg < len(children) else None
    if isinstance(arg, str):
        for c in children:
            if c.GetName() == arg:
                return c
    return None


def _same(parent, *args):
    got = parent.GetChildSubsystem(*args)
    want = _child_subsystem_body(parent, *args)
    assert got is want, (args, got, want)
    return got


@pytest.mark.parametrize("rowless", [False, True])
def test_the_c_child_getters_equal_the_python_body(rowless):
    parent, kids = _family()
    if rowless:
        forget_row(parent)
    assert parent.GetNumChildSubsystems() == \
        len(_sm.get(parent, '_children')) == 3
    for arg in _ARGS:
        _same(parent, arg)
    _same(parent)                               # no argument: None
    assert parent.GetChildSubsystem(1) is kids[1]
    assert parent.GetChildSubsystem("K2") is kids[2]
    assert parent.GetChildSubsystem(arg=0) is kids[0]


# ── readers rewritten ─────────────────────────────────────────────────────

def test_pulse_module_script_reads_the_property_attribute():
    """The projectile script a pulse cannon's Fire imports: its property's
    GetModuleName(), else "" -- the C read (weapons_native.h module_script,
    the launch cache's; T20 slice 20-Xb deleted the Python
    weapon_subsystems.pulse_module_script it pinned)."""
    import _dauntless_host as _h

    class Prop:
        def GetModuleName(self):
            return "Tactical.Projectiles.Disruptor"

    class Blank:
        def GetModuleName(self):
            return None                         # `script or ""`

    pulse = PulseWeapon("Cannon")
    assert _h.test_pulse_module_script(pulse) == ""
    pulse.SetProperty(Prop())
    assert _h.test_pulse_module_script(pulse) == \
        "Tactical.Projectiles.Disruptor"
    pulse.SetProperty(Blank())
    assert _h.test_pulse_module_script(pulse) == ""
    bare = PulseWeapon.__new__(PulseWeapon)     # nothing set yet
    assert _h.test_pulse_module_script(bare) == ""


def test_release_ids_takes_a_replaced_subsystem_that_names_the_ship():
    """objects._release_attached_ids drops a subsystem no longer reachable
    from its ship that still names it through `_parent_ship`, now read
    through the owned descriptor (it is not in the dict while the row
    lives)."""
    from engine.appc import objects
    from engine.core import ids
    ship = App.ShipClass_Create("Releaser")
    stray = ShipSubsystem("Replaced")
    stray.SetParentShip(ship)
    assert "_parent_ship" not in stray.__dict__  # owned-guard: the invariant
    sid = stray.GetObjID()
    assert obj_ids.strong(sid) is stray
    objects.release_ids(ship)
    assert not obj_ids.is_strong(sid)


def test_a_registered_pulse_cannon_pushes_its_module_from_its_property():
    """Registration pushes a pulse cannon's module params AFTER its fields:
    the module is named by its owned `_property`, which reads the row (a
    re-registration of a row-less cannon, as forget_rows' round trip)."""
    class Prop:
        def GetModuleName(self):
            return "Tactical.Projectiles.Disruptor"

    pulse = PulseWeapon("Cannon")
    pulse.SetProperty(Prop())
    forget_row(pulse)
    nc.register(pulse, "Subsystem")
    h = handle_of(pulse)
    ok, speed, life = weapon_subsystems.resolve_pulse_module_params(
        "Tactical.Projectiles.Disruptor")
    row = _h.combat_dump(h)
    assert (row["module_ok"], row["launch_speed"], row["lifetime"]) == \
        (ok, speed, life)
    assert ok == 1


