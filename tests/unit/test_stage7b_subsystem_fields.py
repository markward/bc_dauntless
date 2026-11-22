"""Stage 7b Task 2: a subsystem's geometry, beam visuals and structure (B1 +
B2, 31 fields) are C++-owned (native App layer Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5, trap §6.1-6.2; our design).

Pinned here: the 31 fields are owned kinds on every ShipSubsystem class;
`_damage_radius_factor` is ONE descriptor for ShipSubsystem, PulseWeapon
and TorpedoTube; no owned name sits in the instance dict while the row
lives; a malformed property colour keeps the default and counts one
refusal (§5.3); `_position` and `_property` writes bump the part-map
generation on and off the main thread (§6.2); an added child is a whole
write that bumps `_children_gen`; and the C fixed getters
GetNumChildSubsystems / GetChildSubsystem equal their Python bodies (in
range, out of range, by name, row-less, a -2 member), taking the row path
in C for an int argument. Boots nothing."""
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
#: name -> the owned kind it is declared as.
KINDS = dict(
    {n: nc.OwnedScalar for n in _FLOATS + ("_arc_set", "_num_sides")},
    _position=nc.OwnedPoint, _direction=nc.OwnedPoint, _up=nc.OwnedPoint,
    _right=nc.OwnedPoint,
    _outer_shell_color=nc.OwnedVecTuple, _inner_core_color=nc.OwnedVecTuple,
    _parent_subsystem=nc.OwnedRef, _parent_ship=nc.OwnedRef,
    _property=nc.OwnedRef, _children=nc.OwnedRefList)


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

def test_the_31_fields_are_owned_on_every_subclass():
    assert len(KINDS) == 31
    classes = _subclasses()
    assert len(classes) > 20, classes
    for cls in classes:
        for name, kind in KINDS.items():
            d = inspect.getattr_static(cls, name)
            assert type(d) is kind, (cls.__qualname__, name, type(d))


def test_one_damage_radius_factor_descriptor():
    """Spec trap §6.1: the two subclass copies are deleted, so every class
    resolves ShipSubsystem's own descriptor."""
    base = vars(ShipSubsystem)["_damage_radius_factor"]
    for cls in (PulseWeapon, TorpedoTube):
        assert "_damage_radius_factor" not in vars(cls), cls
        assert inspect.getattr_static(cls, "_damage_radius_factor") is base


def test_the_field_kinds_keep_their_shapes():
    d = vars(ShipSubsystem)
    assert d["_num_sides"]._type is int
    assert d["_arc_set"]._type is bool
    assert d["_radius"]._key == "Subsystem._radius"
    assert d["_position"]._part_key and not d["_direction"]._part_key
    # No lazy registration since C runtime phase 2 Task 7 (a template has
    # its record from construction).
    assert d["_property"]._part_key and not hasattr(d["_property"], "_lazy")
    assert not d["_parent_ship"]._part_key
    assert d["_parent_ship"]._target == "Object"
    assert d["_parent_subsystem"]._target == "Subsystem"
    assert d["_outer_shell_color"]._n == 4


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
    assert bank._property is prop
    assert bank._parent_subsystem is system
    assert system._children == (bank,)
    assert type(bank._max_damage) is float and bank._max_damage == 10.0
    assert type(bank._num_sides) is int and bank._num_sides == 8
    assert bank._outer_shell_color == (1.0, 0.5, 0.0, 1.0)
    assert all(type(c) is float for c in bank._outer_shell_color)
    p = bank.GetPositionTG()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
    assert p is not bank.GetPositionTG()            # a fresh point each read


def test_a_rowless_subsystem_keeps_its_values_in_the_dict():
    bank, prop = _bank()
    forget_row(bank)
    assert handle_of(bank) is None
    assert bank._property is prop and bank._num_sides == 8
    assert bank.GetPositionTG().y == 2.0


# ── SetProperty's colour gate (spec §5.3) ──────────────────────────────────

class _BadColour:
    """A mod property whose outer shell colour is a malformed 4-tuple."""

    def GetOuterShellColor(self):
        return (1.0, "red", 0.0, 1.0)

    def GetInnerCoreColor(self):
        return (0.25, 0.5, 0.75, 1.0)


@pytest.mark.parametrize("rowless", [False, True])
def test_a_malformed_property_colour_keeps_the_default_and_counts_one(
        rowless):
    sub = ShipSubsystem("Emitter")
    if rowless:
        forget_row(sub)
    before = nc.setter_refusals().get("_outer_shell_color", 0)
    sub.SetProperty(_BadColour())                   # does not raise
    assert nc.setter_refusals().get("_outer_shell_color", 0) == before + 1
    assert sub._outer_shell_color == (1.0, 1.0, 1.0, 1.0)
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


@pytest.mark.parametrize("name", ["_position", "_property"])
def test_a_part_key_write_bumps_the_part_generation(name):
    sub = ShipSubsystem("S")
    g = nc.part_gen()
    _write(sub, name)
    assert nc.part_gen() == g + 1
    _write(sub, name)
    assert nc.part_gen() == g + 2


@pytest.mark.parametrize("name", ["_position", "_property"])
def test_a_part_key_write_off_main_bumps_at_the_drain(name):
    sub = ShipSubsystem("S")
    g = nc.part_gen()
    value = _value(name)
    g = nc.part_gen()
    _off_main(lambda: _write(sub, name, value))
    assert nc.part_gen() == g               # the bump rides the queued write
    nc.drain()
    assert nc.part_gen() == g + 1
    assert name not in sub.__dict__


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
    g = nc._children_gen
    parent.AddChildSubsystem(a)
    assert nc._children_gen == g + 1
    parent.AddChildSubsystem(b)
    assert nc._children_gen == g + 2
    assert parent._children == (a, b)
    h = handle_of(parent)
    fid = nc._fid("_children")
    assert _h.combat_get_ids(h, fid) == (handle_of(a),
                                         handle_of(b))
    assert a._parent_subsystem is parent and b.GetParentSubsystem() is parent


def test_two_off_main_adds_before_a_drain_keep_both():
    """Controller L1 (the review's probe): the second AddChildSubsystem's
    read sees the first's queued write (read-your-writes off the main
    thread), so its whole write keeps both."""
    parent, a, b = ShipSubsystem("P"), ShipSubsystem("A"), ShipSubsystem("B")

    def both():
        parent.AddChildSubsystem(a)
        parent.AddChildSubsystem(b)
        assert tuple(parent._children) == (a, b)        # read-your-writes
        assert parent.GetNumChildSubsystems() == 2      # the C getter too
        assert parent.GetChildSubsystem(1) is b
    _off_main(both)
    assert parent._children == ()                       # main: the row
    nc.drain()
    assert parent._children == (a, b), parent._children


def test_an_added_child_off_main_lands_at_the_drain():
    parent, a = ShipSubsystem("P"), ShipSubsystem("A")
    g = nc._children_gen
    _off_main(lambda: parent.AddChildSubsystem(a))
    nc.drain()
    assert parent._children == (a,)
    assert nc._children_gen == g + 1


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


def _same(parent, *args):
    got = parent.GetChildSubsystem(*args)
    want = subsystems._child_subsystem_body(parent, *args)
    assert got is want, (args, got, want)
    return got


@pytest.mark.parametrize("rowless", [False, True])
def test_the_c_child_getters_equal_the_python_body(rowless):
    parent, kids = _family()
    if rowless:
        forget_row(parent)
    assert parent.GetNumChildSubsystems() == \
        subsystems._num_child_subsystems_body(parent) == 3
    for arg in _ARGS:
        _same(parent, arg)
    _same(parent)                               # no argument: None
    assert parent.GetChildSubsystem(1) is kids[1]
    assert parent.GetChildSubsystem("K2") is kids[2]
    assert parent.GetChildSubsystem(arg=0) is kids[0]


def test_an_empty_and_an_unnamed_member():
    empty = ShipSubsystem("E")
    assert empty.GetNumChildSubsystems() == 0
    assert empty.GetChildSubsystem(0) is None
    parent, kids = _family()
    plain = _Plain()
    parent._children = list(parent._children) + [plain]
    assert parent.GetNumChildSubsystems() == \
        subsystems._num_child_subsystems_body(parent) == 4
    for arg in _ARGS + ["plain"]:
        _same(parent, arg)
    assert parent.GetChildSubsystem(3) is plain


def test_a_kernel_written_list_reads_in_row_order():
    """A list a kernel writes (no keep, any order) reads as the row holds
    it, in C as in the body."""
    parent, kids = _family()
    _h.combat_set_ids(handle_of(parent), nc._fid("_children"),
                      [handle_of(k) for k in reversed(kids)])
    assert parent.GetNumChildSubsystems() == \
        subsystems._num_child_subsystems_body(parent) == 3
    for arg in _ARGS:
        _same(parent, arg)
    assert parent.GetChildSubsystem(0) is kids[2]
    _h.combat_set_ids(handle_of(parent), nc._fid("_children"), [])
    assert parent.GetNumChildSubsystems() == 0      # the body: tidies keep
    assert "_children_keep" not in parent.__dict__
    assert parent.GetChildSubsystem(0) is None


def test_a_collected_member_is_left_out_on_the_c_path():
    """Review N3: a row whose member's object is gone (a kernel-written list
    holds no keep) reads it as left out, in C as in the Python body."""
    import gc
    from engine.core import ids
    parent = ShipSubsystem("P")
    kid = ShipSubsystem("K")
    parent.AddChildSubsystem(kid)
    gone = ShipSubsystem("Gone")
    gone_h = handle_of(gone)
    _h.combat_set_ids(handle_of(parent), nc._fid("_children"),
                      [gone_h, handle_of(kid)])
    ids.unregister(gone.GetObjID())     # what release_ids does for a ship's
    del gone
    gc.collect()
    assert _h.combat_row_object(gone_h) is None
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetNumChildSubsystems")
    assert out == 1 and "children_row" in sites
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetChildSubsystem", 0)
    assert out is kid and "children_row" in sites
    assert parent.GetNumChildSubsystems() == \
        subsystems._num_child_subsystems_body(parent) == 1
    for arg in (0, 1, "K", "Gone"):
        _same(parent, arg)


def test_the_int_argument_takes_the_row_path_in_c():
    parent, kids = _family()
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetChildSubsystem", 1)
    assert out is kids[1] and "children_row" in sites
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetNumChildSubsystems")
    assert out == 3 and "children_row" in sites
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetChildSubsystem", "K1")
    assert out is kids[1] and "children_row" not in sites   # the body
    forget_row(parent)
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetChildSubsystem", 1)
    assert out is kids[1] and "children_row" not in sites   # row-less


def test_a_dict_with_a_non_str_key_reads_through_the_body():
    """A non-str key can run Python during a lookup: the C row path never
    reads such a dict (str_keys_only), the Python body answers."""
    parent, kids = _family()
    parent.__dict__[1] = "a non-str key"
    for arg in _ARGS:
        _same(parent, arg)
    out, sites = _h._test_getter_fast_path(
        parent, "ShipSubsystem.GetChildSubsystem", 0)
    assert out is kids[0] and "children_row" not in sites


# ── readers rewritten ─────────────────────────────────────────────────────

def test_pulse_module_script_reads_the_property_attribute():
    class Prop:
        def GetModuleName(self):
            return "Tactical.Projectiles.Disruptor"

    pulse = PulseWeapon("Cannon")
    assert weapon_subsystems.pulse_module_script(pulse) == ""
    pulse.SetProperty(Prop())
    assert weapon_subsystems.pulse_module_script(pulse) == \
        "Tactical.Projectiles.Disruptor"
    bare = PulseWeapon.__new__(PulseWeapon)     # nothing set yet
    assert weapon_subsystems.pulse_module_script(bare) == ""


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


@pytest.mark.parametrize("method", ["IsDamaged", "IsDisabled", "IsDestroyed"])
def test_the_weapon_system_predicates_read_children_once(monkeypatch, method):
    """Review M1 (spec §3.3): each builds the `_children` tuple once."""
    system, _kids = _family()
    reads = []
    real = nc.OwnedRefList.__get__

    def counting(self, obj, owner=None):
        if obj is system and self._name == "_children":
            reads.append(1)
        return real(self, obj, owner)
    monkeypatch.setattr(nc.OwnedRefList, "__get__", counting)
    getattr(system, method)()
    assert len(reads) == 1, (method, len(reads))
