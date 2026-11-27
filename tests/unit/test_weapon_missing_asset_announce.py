"""A weapon whose projectile module or fire sound is missing says so, once.

Sideloaded mods routinely depend on packs the player never installed: DCMPv2's
pulse cannons and quantum torpedoes name `Tactical.Projectiles.blackelm*`
modules from Elminster's Common Weapons Pack, and the LC Intrepid's phasers
fire a sound ("LCIFederation Phaser") that nothing registers. Before this, a
pulse cannon with no module simply never fired, a phaser with no sound fired
mute, and a torpedo's photon substitution was logged only under --developer --
so the player saw a dead or silent weapon with no explanation.

Each case now prints ONE `[weapons]` line naming the missing thing, the first
time it bites. Behaviour is otherwise unchanged: the cannon still does not
fire, the torpedo still launches the stock photon, the phaser still fires.
"""
from tests.helpers import sub_members as _sm
import pytest

import App  # noqa: F401  (installs the SDK import finder via conftest)
from engine.appc import projectiles, weapon_subsystems
from engine.appc.math import TGPoint3
from engine.appc.properties import PulseWeaponProperty, WeaponSystemProperty
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import (
    PulseWeapon, PulseWeaponSystem, TorpedoSystem, TorpedoTube,
)
from tests.helpers import ship_members

MISSING_PULSE = "Tactical.Projectiles._DauntlessNoSuchPulse"
MISSING_TORPEDO = "Tactical.Projectiles._DauntlessNoSuchTorpedo"


@pytest.fixture(autouse=True)
def _fresh():
    weapon_subsystems._announced.clear()
    weapon_subsystems._reset_projectile_module_cache()
    projectiles._active.clear()
    yield
    weapon_subsystems._announced.clear()
    weapon_subsystems._reset_projectile_module_cache()
    projectiles._active.clear()


def _weapon_lines(capsys):
    return [l for l in capsys.readouterr().out.splitlines()
            if l.startswith("[weapons]")]


# ── pulse cannon with no module ─────────────────────────────────────────────

def _pulse_cannon(module_name):
    ship = ShipClass_Create("Test")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    parent = PulseWeaponSystem("Pulse")
    parent.TurnOn()
    parent.SetProperty(WeaponSystemProperty("Pulse"))
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _pulse_weapon_system=parent)

    cannon = PulseWeapon("Port Cannon")
    prop = PulseWeaponProperty("Port Cannon")
    prop.SetMaxCharge(3.8)
    prop.SetMinFiringCharge(3.6)
    prop.SetNormalDischargeRate(1.0)
    prop.SetCooldownTime(0.2)
    prop.SetModuleName(module_name)
    cannon.SetProperty(prop)
    _sm.put(cannon, _max_charge=3.8)
    _sm.put(cannon, _min_firing_charge=3.6)
    _sm.put(cannon, _normal_discharge_rate=1.0)
    _sm.put(cannon, _cooldown_time=0.2)
    _sm.put(cannon, _charge_level=3.8)
    parent.AddChildSubsystem(cannon)
    return cannon


def test_a_pulse_cannon_with_no_module_says_so_once(capsys):
    cannon = _pulse_cannon(MISSING_PULSE)
    assert cannon.Fire() is False
    assert cannon.Fire() is False

    lines = _weapon_lines(capsys)
    assert len(lines) == 1
    assert MISSING_PULSE in lines[0]
    assert "will not fire" in lines[0]


def test_a_pulse_cannon_with_its_module_says_nothing(capsys):
    cannon = _pulse_cannon("Tactical.Projectiles.PulseDisruptor")
    assert cannon.Fire() is True
    assert _weapon_lines(capsys) == []


# ── torpedo with no module ──────────────────────────────────────────────────

def _armed_tube(script):
    ship = ShipClass_Create("Test")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    _sm.put(ship, _target=None)
    ship_members.put(ship, _target_subsystem=None)

    system = TorpedoSystem("Torpedoes")
    system.TurnOn()
    prop = WeaponSystemProperty("Torpedoes")
    prop.SetTorpedoScript(0, script)
    system.SetProperty(prop)
    _sm.put(system, _parent_ship=ship)
    ship_members.put(ship, _torpedo_system=system)

    tube = TorpedoTube("Forward Torpedo 1")
    _sm.put(tube, _reload_delay=40.0)
    _sm.put(tube, _immediate_delay=0.25)
    _sm.put(tube, _max_ready=2)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=2)
    tube._resize_slots()
    system.AddChildSubsystem(tube)
    return tube


def test_a_torpedo_with_no_module_says_it_fires_photons_once(capsys):
    tube = _armed_tube(MISSING_TORPEDO)
    assert tube.Fire(target=None, offset=None) is True
    weapon_subsystems._reset_projectile_module_cache()   # a later mission
    _sm.put(tube, _num_ready=1)
    tube.Fire(target=None, offset=None)

    lines = _weapon_lines(capsys)
    assert len(lines) == 1
    assert MISSING_TORPEDO in lines[0]
    assert weapon_subsystems._FALLBACK_PROJECTILE in lines[0]
    assert len(projectiles._active) >= 1      # the photon still launches


# ── fire sound that nothing registered ──────────────────────────────────────

class _Snd:
    def SetLooping(self, v): pass
    def SetPriority(self, v): pass
    def Play(self, attach_node=None, position=None):
        class _Handle:
            def Stop(self): pass
        return _Handle()


class _Mgr:
    """GetSound returns None for anything not registered, like the real one."""
    def __init__(self, registered=()):
        self._sounds = {name: _Snd() for name in registered}

    def GetSound(self, name):
        return self._sounds.get(name)


def _Bank(sound):
    """A real phaser bank (the FIRE_SOUND delivery, the deleted
    _play_fire_sfx, is C since C runtime phase 2 Task 11 and reads the
    native record) on no ship, whose property's fire sound is `sound`."""
    from engine.appc.properties import PhaserProperty
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    system = PhaserSystem("Phasers")
    bank = PhaserBank("Bank")
    system.AddChildSubsystem(bank)
    prop = PhaserProperty("Bank")
    prop.SetFireSound(sound)
    bank.SetProperty(prop)
    return bank


def _play_fire_sfx(bank):
    """The FIRE_SOUND delivery for `bank`, now."""
    import _dauntless_host as _h
    from engine.appc import effect_queue as eq
    _h.effect_deliver_now(eq.FIRE_SOUND, bank)


@pytest.fixture
def sound_manager(monkeypatch):
    def install(*registered):
        mgr = _Mgr(registered)
        monkeypatch.setattr("engine.audio.tg_sound.TGSoundManager.instance",
                            classmethod(lambda cls: mgr))
        return mgr
    return install


def test_an_unregistered_fire_sound_says_so_once(sound_manager, capsys):
    sound_manager()
    bank = _Bank("_Dauntless No Such Phaser")
    _play_fire_sfx(bank)
    _play_fire_sfx(bank)

    lines = _weapon_lines(capsys)
    assert len(lines) == 1
    assert "'_Dauntless No Such Phaser'" in lines[0]
    assert "silently" in lines[0]


@pytest.mark.parametrize("registered", [
    ("Galaxy Phaser Start", "Galaxy Phaser Loop"),   # phaser convention
    ("Galaxy Phaser",),                              # tractor convention
])
def test_a_registered_fire_sound_says_nothing(sound_manager, capsys, registered):
    sound_manager(*registered)
    _play_fire_sfx(_Bank("Galaxy Phaser"))
    assert _weapon_lines(capsys) == []


@pytest.mark.parametrize("authored_silence", ["", "(null)", "(NULL)"])
def test_an_authored_no_sound_says_nothing(sound_manager, capsys,
                                           authored_silence):
    """'' and '(null)' are what hardpoint editors write for "no sound";
    DCMPv2 ships both. They are silent on purpose, not missing."""
    sound_manager()
    _play_fire_sfx(_Bank(authored_silence))
    assert _weapon_lines(capsys) == []
