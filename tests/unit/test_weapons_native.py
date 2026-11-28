"""The weapons are native (C runtime phase 2 Task 11; native/src/host/
weapons_native.h, methods/weapon.def; spec docs/superpowers/specs/
2026-11-21-c-runtime-phase2-native-objects-design.md §10, Review Focus 4).

Pins: every weapon App method is a C method over the weapon's record; the
weapon state is the record's kind records (a row is one kind); UpdateCharge
is the C K0 step (the frozen oracle agrees); the weapon effect kinds are
delivered natively; the launch (SPAWN) stops and calls out in today's order
and survives an ET_TORPEDO_ENTERED_SET handler that deletes the torpedo
mid-launch; a patch of a weapon method reaches Python callers only; an
off-main record write is refused, nothing written.
"""
import gc
import sys
import threading
import types
import weakref

import pytest

import App

import _dauntless_host as _h

from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from tests.helpers import k0_fight
from tests.helpers import oracle_k0
from tests.helpers import sub_members as _sm
from tests.helpers import watcher_members
from tests.helpers.p2_weapon_scenes import CLOSE, DUEL
from tests.helpers import event_posts

PHASER, PULSE, TRACTOR, TORPEDO = range(4)

WEAPON_CLASSES = (ws.Weapon, ws.WeaponSystem, ws.TorpedoSystem,
                  ws.PhaserSystem, ws.TractorBeamSystem, ws.PhaserBank,
                  ws.PulseWeapon, ws.TractorBeam, ws.TorpedoTube)


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.fixture
def world(monkeypatch):
    w = k0_fight.World(monkeypatch, True, "weapons_native", DUEL)
    try:
        yield w
    finally:
        w.close()


# ── The surface is C ────────────────────────────────────────────────────────

def _table_names(cls):
    return {name for name, _id in _h.method_table(cls.__qualname__)}


@pytest.mark.parametrize("cls", WEAPON_CLASSES, ids=lambda c: c.__name__)
def test_every_table_method_is_a_c_method(cls):
    names = _table_names(cls)
    assert names, cls
    for name in names:
        attr = cls.__dict__[name]
        assert not isinstance(attr, types.FunctionType), (cls, name)


@pytest.mark.parametrize("cls", WEAPON_CLASSES, ids=lambda c: c.__name__)
def test_no_python_method_body_is_left(cls):
    """Only __init__ (the record defaults' call) and, for the pulse cannon,
    the watcher's adoption are Python on a weapon class."""
    py = {n for n, v in vars(cls).items()
          if isinstance(v, types.FunctionType)
          and not getattr(v, "_dauntless_app_stub", False)}
    assert py <= {"__init__"}, (cls, sorted(py))


def test_the_launch_and_event_bodies_are_gone_from_python():
    for name in ("spawn_launch", "_new_projectile", "_launch_projectile",
                 "_play_launch_sound", "_init_energy_weapon_state",
                 "_resolve_fire_sound"):
        assert not hasattr(ws, name), name
    for kind in ("FIRE_SOUND", "LOOP_STOP", "WEAPON_FIRED",
                 "WEAPON_FIRE_FAILED", "TORPEDO_FIRED", "AMMO_CONSUMED",
                 "TORPEDO_RELOAD", "WATCH", "SPAWN"):
        slot = effect_queue._DELIVER[getattr(effect_queue, kind)]
        with pytest.raises(RuntimeError, match="delivered natively"):
            slot()


# ── The record is the kind records ─────────────────────────────────────────

def test_each_weapon_holds_its_own_kind_record(world):
    g = world.ships["Galaxy"]
    v = world.ships["Vorcha"]
    expect = {
        "phaser system": g.GetPhaserSystem(),
        "torpedo system": g.GetTorpedoSystem(),
        "tractor system": g.GetTractorBeamSystem(),
        "energy weapon": g.GetPhaserSystem().GetWeapon(0),
        "pulse weapon": v.GetPulseWeaponSystem().GetWeapon(0),
        "torpedo tube": g.GetTorpedoSystem().GetWeapon(0),
    }
    for kind, sub in expect.items():
        assert _h.subsystem_record_kind(sub)[0] == kind, (kind, sub)


def test_a_wrong_kind_weapon_write_is_refused(world):
    """A tube's member written on a phaser bank's record (the raw write the
    C methods' part access makes) is refused, nothing written: a row is one
    kind."""
    bank = world.weapons("Galaxy", PHASER)[0]
    tube = world.weapons("Galaxy", TORPEDO)[0]
    before = (_h.subsystem_members(bank), _h.subsystem_members(tube))
    with pytest.raises(TypeError, match="one kind"):
        _h.subsystem_set_members(bank, _num_ready=0)
    with pytest.raises(TypeError, match="one kind"):
        _h.subsystem_set_members(tube, _charge_level=1.0)
    assert (_h.subsystem_members(bank), _h.subsystem_members(tube)) == before
    assert "_last_fire_time" not in _h.subsystem_members(bank)


def test_a_member_of_another_kind_is_absent(world):
    bank = world.weapons("Galaxy", PHASER)[0]
    members = _h.subsystem_members(bank)
    assert "_charge_level" in members and "_num_ready" not in members
    assert "_cooldown_remaining" not in members


def test_the_tractor_latch_is_the_tractor_systems(world):
    tr = world.ships["Galaxy"].GetTractorBeamSystem()
    assert _sm.get(tr, "_was_firing") is False
    _sm.put(tr, _was_firing=True)
    assert _h.subsystem_members(tr)["_was_firing"] is True
    # No other kind holds it.
    assert "_was_firing" not in _h.subsystem_members(
        world.ships["Galaxy"].GetPhaserSystem())


def test_a_mirror_wipe_keeps_a_weapons_references(world):
    """forget_rows (test isolation's wipe: every row parked, then made
    again) keeps a weapon's references -- the system's held target and
    target list, a bank's target, written by the C StartFiring and the
    kernel -- whatever order the rows are parked in: the weapon parts are
    parked while the Object table still names their referents
    (combat_write_apply.cc rowobj::clear, Subsystem kind first)."""
    from tests.helpers.rowless import forget_row
    g, v = world.ships["Galaxy"], world.ships["Vorcha"]
    ph = g.GetPhaserSystem()
    bank = ph.GetWeapon(0)
    ph.StartFiring(v)
    _sm.put(bank, _target=v)        # a kernel's raw write: no keep
    bank.__dict__.pop("_target_keep", None)
    other = App.ShipClass_Create("Bystander")
    forget_row(other)               # the wipe: every other row re-made
    assert _sm.get(ph, "_held_target") is v
    assert tuple(_sm.get(ph, "_target_list")) == (v,)
    assert _sm.get(bank, "_target") is v


# ── UpdateCharge is the C K0 step ──────────────────────────────────────────

def _drain(bank):
    _sm.put(bank, _firing=True, _beam_on_countdown=0.0)
    bank.SetChargeLevel(0.01)


@pytest.mark.parametrize("kind", [PHASER, PULSE, TRACTOR])
def test_update_charge_equals_the_frozen_oracle(monkeypatch, kind):
    """Thirty UpdateCharge calls on every weapon of one group: the charge,
    firing and depleted flags after each, and the event log, held to the
    frozen oracle's recorded run (case ``update_charge/<group>`` of
    tests/fixtures/k0_kernel_vectors.json.gz)."""
    from tests.helpers import k0_vectors
    ship = "Vorcha" if kind == PULSE else "Galaxy"

    def run(native):
        with monkeypatch.context() as mp:
            w = k0_fight.World(mp, True, "uc_%s" % native, DUEL)
            try:
                pulse = w.ships[ship].GetPulseWeaponSystem()
                if pulse is not None:
                    pulse.TurnOn()
                out = []
                for i, wp in enumerate(w.weapons(ship, kind)):
                    if i == 0:
                        wp.SetChargeLevel(0.0)
                    elif kind != PULSE:
                        _drain(wp)
                for _t in range(30):
                    with effect_queue.scope():
                        for wp in w.weapons(ship, kind):
                            if native:
                                wp.UpdateCharge(1.0 / 60.0)
                            else:
                                oracle_k0.update_charge(wp, 1.0 / 60.0)
                    out.append([(float(wp.GetChargeLevel()).hex(),
                                 wp.IsFiring(), _sm.get(wp, "_depleted"))
                                for wp in w.weapons(ship, kind)])
                return k0_vectors.trace(out, list(w.events))
            finally:
                w.close()

    k0_vectors.hold("update_charge/%s" % ("phaser", "pulse", "tractor")[kind],
                    lambda: run(True), lambda: run(False))


class _NoTruth:
    def __bool__(self):
        raise ValueError("no truth")


@pytest.mark.parametrize("call", [
    lambda w: w.ships["Galaxy"].GetPhaserSystem().SetSingleFire("x"),
    lambda w: w.ships["Galaxy"].GetPhaserSystem().SetFiringChainMode("x"),
    lambda w: w.weapons("Galaxy", PHASER)[0].SetPowerSetting("x"),
    lambda w: w.weapons("Galaxy", PHASER)[0].SetChargeLevel("x"),
    lambda w: w.ships["Galaxy"].GetPhaserSystem().SetPowerLevel("x"),
    lambda w: w.ships["Galaxy"].GetTractorBeamSystem().SetMode("x"),
    lambda w: w.weapons("Galaxy", TORPEDO)[0].SetSkewFire(_NoTruth()),
], ids=["SetSingleFire", "SetFiringChainMode", "SetPowerSetting",
        "SetChargeLevel", "SetPowerLevel", "SetMode", "SetSkewFire"])
def test_an_off_main_weapon_write_of_a_bad_value_is_refused_before_the_conversion(
        world, call):
    """THE MAIN-THREAD RULE first (AB-2; checkpoint A sweep A9a item 5): off
    the main thread a value int() / float() / bool() would refuse raises
    RuntimeError, not that conversion's error."""
    with pytest.raises(Exception) as on_main:
        call(world)
    assert not isinstance(on_main.value, RuntimeError)   # the value's own error
    errors = []

    def off():
        try:
            call(world)
        except Exception as e:
            errors.append(e)
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert "main thread" in str(errors[0])


def test_an_off_main_pulse_set_property_is_refused_first(world):
    """PulseWeapon.SetProperty: the subsystem SetProperty's thread check
    comes before anything is written or pushed."""
    cannon = world.ships["Vorcha"].GetPulseWeaponSystem().GetWeapon(0)
    before = _h.subsystem_members(cannon)
    errors = []

    def off():
        try:
            cannon.SetProperty(None)
        except Exception as e:
            errors.append(e)
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert _h.subsystem_members(cannon) == before


def test_update_charge_outside_the_queue_stops_the_loop_now(world):
    bank = world.weapons("Galaxy", PHASER)[0]
    stopped = []

    class Handle:
        def Stop(self):
            stopped.append(True)
    bank.__dict__["_loop_handle"] = Handle()
    _drain(bank)
    assert not effect_queue.deferring()
    bank.UpdateCharge(1.0)
    assert stopped == [True]
    assert bank.__dict__["_loop_handle"] is None
    assert _sm.get(bank, "_depleted") is True and bank.IsFiring() == 0


def test_update_charge_off_main_is_refused_first(world):
    bank = world.weapons("Galaxy", PHASER)[0]
    bank.SetChargeLevel(0.0)
    errors = []

    def body():
        try:
            bank.UpdateCharge(1.0)
        except RuntimeError as e:
            errors.append(str(e))
    t = threading.Thread(target=body)
    t.start()
    t.join()
    assert errors and "main thread" in errors[0]
    assert bank.GetChargeLevel() == 0.0


@pytest.mark.parametrize("call", [
    lambda w: w.weapons("Galaxy", TORPEDO)[0].SetNumReady(0),
    lambda w: w.ships["Galaxy"].GetTorpedoSystem().SetCurrentAmmoSlot(0),
    lambda w: w.ships["Galaxy"].GetPhaserSystem().SetPowerLevel(0),
    lambda w: w.ships["Galaxy"].GetTractorBeamSystem().SetMode(2),
    lambda w: w.weapons("Galaxy", PHASER)[0].SetChargeLevel(0.0),
], ids=["tube", "torpedo_system", "phaser_system", "tractor", "bank"])
def test_an_off_main_weapon_write_is_refused(world, call):
    before = _h.subsystem_members(world.ships["Galaxy"].GetPhaserSystem())
    errors = []

    def body():
        try:
            call(world)
        except RuntimeError as e:
            errors.append(str(e))
    t = threading.Thread(target=body)
    t.start()
    t.join()
    assert errors and "main thread" in errors[0], errors
    assert _h.subsystem_members(
        world.ships["Galaxy"].GetPhaserSystem()) == before


# ── THE RULE: a patch reaches Python callers only ──────────────────────────

def test_a_patched_weapon_method_reaches_python_callers_only(world,
                                                             monkeypatch):
    """TorpedoSystem.GetNumReady counts its tubes through each tube's C
    GetNumReady: a patch of TorpedoTube.GetNumReady changes a Python
    caller's answer, never the system's count."""
    torps = world.ships["Galaxy"].GetTorpedoSystem()
    n = torps.GetNumReady()
    monkeypatch.setattr(ws.TorpedoTube, "GetNumReady", lambda self: 0)
    assert torps.GetWeapon(0).GetNumReady() == 0      # the Python caller
    assert torps.GetNumReady() == n                   # the native count


# ── The launch: stop and call out, today's order ───────────────────────────

_LOG = []


def on_entered_set_delete(_dest, evt):
    """An SDK-shaped ET_TORPEDO_ENTERED_SET handler that deletes the
    torpedo from its set, then drops every reference it had."""
    torp = evt.GetDestination()
    _LOG.append(("entered", weakref.ref(torp)))
    pset = torp.GetContainingSet()
    pset.DeleteObjectFromSet(torp.GetName())
    from engine.appc import projectiles
    projectiles.forget(torp)
    del torp, pset, evt


def test_a_handler_deleting_the_torpedo_mid_launch_frees_nothing_used(
        world, monkeypatch):
    """Review Focus 4: the SPAWN body holds the torpedo across every
    callout. The ENTERED_SET handler deletes it from its set mid-launch;
    the launch goes on -- the launch sound's GetNode, then ET_TORPEDO_FIRED
    with the same live torpedo as its source -- and the torpedo is freed
    only once the launch has let it go."""
    _LOG.clear()
    posted = []
    orig = App.g_kEventManager.AddEvent

    def add_event(evt, _orig=orig):
        if evt.GetEventType() == App.ET_TORPEDO_FIRED and evt.GetSource():
            src = evt.GetSource()
            # At the post: the same torpedo the handler deleted, alive (the
            # launch holds it), in no set.
            posted.append((src is _LOG[0][1]() if _LOG else None,
                           src.GetContainingSet()))
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_TORPEDO_ENTERED_SET, None,
        __name__ + ".on_entered_set_delete")
    try:
        torps = world.ships["Galaxy"].GetTorpedoSystem()
        torps.StartFiring(world.ships["Vorcha"])
        for _t in range(30):
            world.tick()
            if posted:
                break
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_TORPEDO_ENTERED_SET, None,
            __name__ + ".on_entered_set_delete")
    assert _LOG, "no launch reached the set join"
    assert posted, "the launch did not go on after the handler"
    assert posted[0] == (True, None), posted
    entered = _LOG[0][1]
    _LOG.clear()
    del posted[:]
    world.tick()
    gc.collect()
    # Freed once the launch and its event let it go (nothing else holds it):
    # never freed is a leak, so a live torpedo here fails (checkpoint A
    # sweep A4, m1).
    assert entered() is None


def test_the_spawn_order_is_create_join_sound_fired(world, monkeypatch):
    """The SPAWN body's callouts in today's order (pinned in full by
    p2_launch_trace): the module's Create (the torpedo in no set), the set
    join with its handler, the launch sound, ET_TORPEDO_FIRED. The launch
    sound is registered with the sound manager (headless it is not loaded,
    and the launch would skip it), so the sound's place is checked every
    run (checkpoint A sweep A8a, CPA-11)."""
    from engine.audio import tg_sound
    order = []
    torps = world.ships["Galaxy"].GetTorpedoSystem()
    script = str(torps.GetCurrentAmmoType().GetTorpedoScript())
    mod = sys.modules.get(script) or __import__(script, fromlist=["x"])
    launch_sound = mod.GetLaunchSound()
    assert launch_sound
    monkeypatch.setitem(tg_sound.TGSoundManager.instance()._sounds,
                        launch_sound, tg_sound.TGSound(launch_sound, True))
    real_create = mod.Create

    def create(torp):
        order.append(("create", torp.GetContainingSet()))
        return real_create(torp)
    monkeypatch.setattr(mod, "Create", create)
    orig = App.g_kEventManager.AddEvent

    def add_event(evt, _orig=orig):
        t = evt.GetEventType()
        if t == App.ET_TORPEDO_ENTERED_SET:
            order.append(("entered",))
        elif t == App.ET_TORPEDO_FIRED and evt.GetSource() is not None:
            order.append(("fired",))
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    real_play = tg_sound.TGSound.Play

    def play(self, *a, **k):
        order.append(("sound",))
        return real_play(self, *a, **k)
    monkeypatch.setattr(tg_sound.TGSound, "Play", play)
    torps.StartFiring(world.ships["Vorcha"])
    for _t in range(30):
        world.tick()
        if ("fired",) in order:
            break
    kinds = [o[0] for o in order]
    assert kinds[:2] == ["create", "entered"], order
    assert order[0][1] is None
    assert kinds.index("entered") < kinds.index("sound") < \
        kinds.index("fired")


# ── The pulse cannon's charge watcher (ruling T10-2) ───────────────────────
# The watcher object is a FloatRangeWatcher (SDK-facing: Conditions/
# ConditionPulseReady.py; a native type since T20 slice 20-W, its struct
# read through tests/helpers/watcher_members), made and adopted by the C
# weapon_init into the cannon's `_charge_watcher` slot; its check count and
# value are the pulse record's `_watch_checks` / `_watch_value`, every write
# thread-first.

def _cannon(world):
    return world.weapons("Vorcha", PULSE)[0]


def test_the_charge_watcher_machinery_is_gone():
    for name in ("ChargeWatcherField", "push_watch_value",
                 "_push_watch_value_of", "charge_watcher_row_value",
                 "set_charge_watcher_row_value", "_owns_watcher",
                 "_hand_back_charge_value", "_own_charge_value"):
        assert not hasattr(nc, name), name
    assert "_charge_watcher" not in vars(ws.PulseWeapon)
    assert "_watch_checks" not in vars(ws.PulseWeapon)
    from engine.appc import float_range_watcher as frw
    assert not hasattr(frw, "_push_value")


def test_c_makes_and_adopts_the_charge_watcher():
    from engine.appc.float_range_watcher import FloatRangeWatcher
    nc.configure({})
    cannon = ws.PulseWeapon("P")
    w = cannon.GetChargeWatcher()
    assert type(w) is FloatRangeWatcher
    assert watcher_members.get(w)["owner"] is cannon
    assert cannon.__dict__["_charge_watcher"] is w
    assert not watcher_members.get(w)["has_value"]  # the record owns it
    assert _sm.get(cannon, "_watch_checks") == 0
    assert w.GetWatchedVariable() == 0.0
    assert cannon.GetChargeWatcher() is w


def test_the_checks_and_the_value_are_the_record(world):
    from engine.appc.float_range_watcher import FloatRangeWatcher
    cannon = _cannon(world)
    w = cannon.GetChargeWatcher()
    cid = w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH,
                          App.TGFloatEvent_Create())
    assert _sm.get(cannon, "_watch_checks") == 1
    w.RemoveRangeCheck(cid)
    assert _sm.get(cannon, "_watch_checks") == 0
    w._update(0.25)                             # no check: the write only
    assert _sm.get(cannon, "_watch_value") == 0.25
    assert not watcher_members.get(w)["has_value"]
    _sm.put(cannon, _watch_value=0.75)          # a kernel's write
    assert w.GetWatchedVariable() == 0.75
    # The C K0 step commits what Python reads.
    cannon.SetChargeLevel(cannon.GetMaxCharge() * 0.5)
    cannon.UpdateCharge(0.0)
    assert w.GetWatchedVariable() == cannon.GetChargePercentage()


def _off_main_watcher(w, op):
    from engine.appc.float_range_watcher import FloatRangeWatcher
    if op == "add":
        w.AddRangeCheck(0.9, FloatRangeWatcher.FRW_BOTH,
                        App.TGFloatEvent_Create())
    elif op == "remove":
        w.RemoveRangeCheck(next(iter(watcher_members.get(w)["checks"])))
    elif op == "update":
        w._update(0.9)
    else:
        watcher_members.put(w, value=0.9)


@pytest.mark.parametrize("op", ["add", "remove", "update", "put"])
def test_an_off_main_watcher_write_is_refused_first(world, op):
    """Thread first, nothing written: the record and the watcher's checks
    are as before."""
    from engine.appc.float_range_watcher import FloatRangeWatcher
    cannon = _cannon(world)
    w = cannon.GetChargeWatcher()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, App.TGFloatEvent_Create())
    _sm.put(cannon, _watch_value=0.25)
    before = (watcher_members.get(w), _h.subsystem_members(cannon))
    errors = []

    def body():
        try:
            _off_main_watcher(w, op)
        except RuntimeError as e:
            errors.append(str(e))
    t = threading.Thread(target=body)
    t.start()
    t.join()
    assert errors and "main thread" in errors[0], errors
    assert (watcher_members.get(w), _h.subsystem_members(cannon)) == before
    assert not watcher_members.get(w)["has_value"]


def test_the_parked_record_carries_the_watcher_state(world):
    from engine.appc.float_range_watcher import FloatRangeWatcher
    from tests.helpers.rowless import forget_row
    cannon = _cannon(world)
    w = cannon.GetChargeWatcher()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, App.TGFloatEvent_Create())
    _sm.put(cannon, _watch_value=0.4)
    forget_row(cannon)
    assert _h.handle_of(cannon) is None
    assert w.GetWatchedVariable() == 0.4         # the parked record's
    assert _sm.get(cannon, "_watch_checks") == 1
    nc.register(cannon, "Subsystem")
    assert w.GetWatchedVariable() == 0.4
    assert _sm.get(cannon, "_watch_checks") == 1


def test_the_watch_delivery_and_the_getter_read_the_slot(world, monkeypatch):
    """WATCH (a kernel's names the cannon) and GetChargeWatcher read the
    `_charge_watcher` slot, not a class attribute shadowing it. (The walk
    that fires is seen through the TEST-ONLY fire observer: the watcher's C
    walk since T20 slice 20-W.)"""
    from engine.appc.float_range_watcher import FloatRangeWatcher
    cannon = _cannon(world)
    w = cannon.GetChargeWatcher()
    fired = []
    decoy = FloatRangeWatcher()
    monkeypatch.setattr(ws.PulseWeapon, "_charge_watcher",
                        property(lambda self: decoy), raising=False)
    _h.watcher_set_fire_observer(lambda ww, old, new, body: fired.append(
        ("slot" if ww is w else "decoy" if ww is decoy else ww, old, new)))
    assert cannon._charge_watcher is decoy        # the attribute: shadowed
    assert cannon.GetChargeWatcher() is w
    _h.effect_deliver_now(effect_queue.WATCH, cannon, 0.0, 1.0)
    assert fired == [("slot", 0.0, 1.0)]


# ── SetupProperties' weapon writes (Task 11c slice 2) ─────────────────────
# SetupProperties (C, Task 13) copies the hardpoint's charge and reload
# values into each emitter's weapon record from C: the ten Owned*
# descriptors it wrote through are gone, and its native calls on a weapon
# are the weapon's C functions (ships_native.cc ccall's weapon branch is
# deleted), so a patch of a weapon method changes Python callers only.

SETUP_FIELDS = ("_max_charge", "_min_firing_charge", "_normal_discharge_rate",
                "_recharge_rate", "_charge_level", "_cooldown_time",
                "_immediate_delay", "_reload_delay", "_max_ready",
                "_num_ready")


def test_no_setup_field_is_a_descriptor():
    for cls in WEAPON_CLASSES + (ws._EnergyWeaponFireMixin,):
        for klass in cls.__mro__:
            for name in SETUP_FIELDS:
                assert name not in vars(klass), (klass.__name__, name)


def _tube_ship():
    from engine.appc.properties import TorpedoTubeProperty, WeaponSystemProperty
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create("Galaxy")
    ps = ship.GetPropertySet()
    parent = WeaponSystemProperty("Torpedoes")
    parent.SetWeaponSystemType(WeaponSystemProperty.WST_TORPEDO)
    ps.AddToSet("Scene Root", parent)
    tube = TorpedoTubeProperty("Forward Torpedo 1")
    tube.SetImmediateDelay(0.25)
    tube.SetReloadDelay(40.0)
    tube.SetMaxReady(3)
    ps.AddToSet("Scene Root", tube)
    return ship


def test_setup_properties_calls_the_weapons_c_functions_not_a_patch(
        monkeypatch):
    """A patched TorpedoTube._resize_slots / PhaserBank.SetProperty is not
    what SetupProperties calls (the deleted weapon branch called them by
    attribute): the record is written, the slots fitted all loaded."""
    calls = []
    monkeypatch.setattr(ws.TorpedoTube, "_resize_slots",
                        lambda self, *a: calls.append("resize"))
    monkeypatch.setattr(ws.TorpedoTube, "SetProperty",
                        lambda self, p: calls.append("prop"))
    ship = _tube_ship()
    ship.SetupProperties()
    tube = ship.GetTorpedoSystem().GetWeapon(0)
    assert calls == []
    assert _sm.get(tube, "_max_ready") == 3 and _sm.get(tube, "_num_ready") == 3
    assert len(_sm.get(tube, "_reload_timers")) == 3
    assert _sm.get(tube, "_immediate_delay") == 0.25
    assert _sm.get(tube, "_reload_delay") == 40.0
    assert tube.GetProperty() is not None


def test_an_off_main_ref_write_is_refused_before_the_stale_check(world):
    """A reference write (WeaponSystem.SetTarget) checks the thread FIRST
    (ruling T11-R1 b): off the main thread, a stale referent gets the
    main-thread RuntimeError, not the stale-referent ValueError; nothing is
    written either way."""
    from _dauntless_host import handle_of, native_set_handle
    phasers = world.ships["Galaxy"].GetPhaserSystem()
    stale = App.ShipClass_Create("RefWriteStale")
    h = handle_of(stale)
    before = phasers.GetTarget()
    _h.combat_unregister(h)                    # its handle: stale
    errors = []

    def run():
        try:
            phasers.SetTarget(stale)
        except Exception as e:                 # the one it raises
            errors.append(e)
    try:
        th = threading.Thread(target=run)
        th.start()
        th.join()
        assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
        assert "main thread" in str(errors[0])
        assert phasers.GetTarget() is before
        with pytest.raises(ValueError):        # on the main thread: stale
            phasers.SetTarget(stale)
    finally:
        native_set_handle(stale, -1)


def test_a_handler_deleting_the_pulse_bolt_mid_launch_frees_nothing_used(
        world, monkeypatch):
    """Ruling T11-R1 c, the pulse twin of the tube case above: the SPAWN
    body holds the bolt across the set join, so when the ENTERED_SET
    handler deletes it mid-launch the launch goes on as the tube's does --
    the damage scale on the held bolt's record (its parked record: out of
    flight, in no set), then ET_WEAPON_FIRED for the cannon -- and the bolt
    is freed once the launch lets it go."""
    _LOG.clear()
    fired = []
    orig = App.g_kEventManager.AddEvent
    cannons = set(id(c) for c in world.weapons("Vorcha", PULSE))

    def add_event(evt, _orig=orig):
        if evt.GetEventType() == App.ET_WEAPON_FIRED and \
                id(evt.GetSource()) in cannons and _LOG:
            bolt = _LOG[0][1]()
            # At the post: the bolt the handler deleted, alive (the launch
            # holds it), in no set, out of flight, its record readable.
            fired.append((bolt is not None,
                          bolt is not None and bolt.GetContainingSet(),
                          bolt is not None and bolt in _active(),
                          bolt is not None
                          and type(_h.torpedo_member(bolt, "_damage"))))
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_TORPEDO_ENTERED_SET, None,
        __name__ + ".on_entered_set_delete")
    try:
        vorcha = world.ships["Vorcha"]
        pulse = vorcha.GetPulseWeaponSystem()
        pulse.TurnOn()
        pulse.StartFiring(world.ships["Galaxy"])
        for _t in range(120):
            world.tick()
            if fired:
                break
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_TORPEDO_ENTERED_SET, None,
            __name__ + ".on_entered_set_delete")
    assert _LOG, "no bolt reached the set join"
    assert fired, "the launch did not go on after the handler"
    assert fired[0] == (True, None, False, float), fired
    entered = _LOG[0][1]
    _LOG.clear()
    del fired[:]
    world.tick()
    gc.collect()
    assert entered() is None, "the deleted bolt outlived its launch"


def _active():
    from engine.appc import projectiles
    return projectiles._active


def test_can_hit_asks_the_points_real_type(world):
    """PhaserBank.CanHit: only a real TGPoint3 is a point (its type, F3;
    checkpoint A sweep A9a item 8); an object whose `__class__` claims to
    be one is not, as any other non-point."""
    from engine.appc.math import TGPoint3
    bank = world.weapons("Galaxy", PHASER)[0]
    here = world.ships["Galaxy"].GetWorldLocation()
    real = None
    for d in ((5, 0, 0), (-5, 0, 0), (0, 5, 0), (0, -5, 0), (0, 0, 5),
              (0, 0, -5)):
        p = TGPoint3(here.x + d[0], here.y + d[1], here.z + d[2])
        if bank.CanHit(p) == 1:
            real = p
            break
    assert real is not None          # a point in the bank's arc

    class Claims:
        __class__ = property(lambda self: TGPoint3)
        x, y, z = real.x, real.y, real.z

    assert isinstance(Claims(), TGPoint3)            # the claim
    assert bank.CanHit(Claims()) == 0
