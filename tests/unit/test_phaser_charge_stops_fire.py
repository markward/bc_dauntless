"""Continuous fire drains charge; bank auto-stops when it dips below
its MinFiringCharge threshold."""
from tests.helpers import sub_members as _sm
import sys
import importlib
from unittest.mock import patch

import pytest

import App
from engine.appc.ships import ShipClass, ShipClass_Create


@pytest.fixture
def galaxy_red():
    ship = ShipClass_Create("Galaxy")
    App.g_kModelPropertyManager.ClearLocalTemplates()
    mod_name = "ships.Hardpoints.galaxy"
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    mod = sys.modules[mod_name]
    mod.LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    yield ship
    App.g_kModelPropertyManager.ClearLocalTemplates()
    for k in list(sys.modules):
        if k == "ships" or k.startswith("ships."):
            del sys.modules[k]


def test_firing_continues_below_min_charge(galaxy_red):
    """Galaxy phaser: MaxCharge=5, Min=3, Discharge=1/s. MinFiringCharge
    is the gate to *start* firing, not to stop — once firing, BC's
    banks discharge all the way to 0 before auto-stopping. Sustained
    fire from charge=3.5 for 1 s drains to 2.5, well below Min, but
    the bank is still firing because charge > 0."""
    ship = galaxy_red
    bank = ship.GetPhaserSystem().GetWeapon(0)
    _sm.put(bank, _charge_level=3.5)
    _sm.put(bank, _firing=True)

    bank.UpdateCharge(1.0)  # drains 1.0/s × 1.0s = 1.0 → 2.5

    assert _sm.get(bank, '_charge_level') == pytest.approx(2.5)
    assert bank.IsFiring() == 1, (
        "Bank should keep firing below MinFiringCharge — that gate "
        "only blocks fire-start, not continuous discharge"
    )


def test_firing_auto_stops_when_charge_reaches_zero(galaxy_red):
    """The depletion gate kicks in only when charge actually hits 0 —
    matches BC's WeaponsDisplay sweep through the full palette during
    a recharge cycle from depleted."""
    ship = galaxy_red
    bank = ship.GetPhaserSystem().GetWeapon(0)
    _sm.put(bank, _charge_level=0.5)
    _sm.put(bank, _firing=True)

    bank.UpdateCharge(1.0)  # drains 1.0/s × 1.0s = 1.0 → clamped to 0

    assert _sm.get(bank, '_charge_level') == 0.0
    assert bank.IsFiring() == 0


def test_firing_continues_above_min(galaxy_red):
    """Same bank firing for 0.4s drops 0.4 → still above Min=3."""
    ship = galaxy_red
    bank = ship.GetPhaserSystem().GetWeapon(0)
    _sm.put(bank, _charge_level=5.0)
    _sm.put(bank, _firing=True)

    bank.UpdateCharge(0.4)  # 5.0 → 4.6

    assert _sm.get(bank, '_charge_level') == pytest.approx(4.6)
    assert bank.IsFiring() == 1, "Bank above MinFiringCharge keeps firing"


def test_fire_starts_loop_sound_and_stop_silences_it(galaxy_red):
    """Fire() plays '<FireSound> Start' + starts '<FireSound> Loop'.
    StopFiring() stops the looped handle (no separate 'Stop' sound is
    used — BC's convention, see LoadTacticalSounds.py:32-33)."""
    from unittest.mock import MagicMock
    from engine.appc.math import TGPoint3
    ship = galaxy_red
    bank = ship.GetPhaserSystem().GetWeapon(0)
    _sm.put(bank, _charge_level=_sm.get(bank, '_max_charge'))

    # Fire() now carries the firing-arc gate (relocated from the old
    # dispatch level), so aim at a target straight along the bank's own
    # mount direction — guaranteed in-arc for any authored bank.
    d = bank.GetDirection()

    from tests.helpers.targets import real_target
    ship = bank._climb_to_ship()
    p = ship.GetWorldLocation() if ship is not None else TGPoint3(0, 0, 0)

    def _Tgt():
        return real_target(p.x + d.x * 100.0, p.y + d.y * 100.0,
                           p.z + d.z * 100.0, like=ship)

    with patch("engine.audio.tg_sound.TGSoundManager.instance") as inst:
        mgr = inst.return_value
        loop_sound = MagicMock()
        loop_handle = MagicMock()
        loop_sound.Play.return_value = loop_handle
        mgr.GetSound.return_value = loop_sound

        bank.Fire(_Tgt())
        # Start one-shot was fetched via GetSound and Play()ed.
        # (PlaySound is no longer used — _play_fire_sfx now calls
        # GetSound+Play so the attach_node can be forwarded.)
        get_sound_calls = [c.args[0] for c in mgr.GetSound.call_args_list]
        assert any(name.endswith(" Start") for name in get_sound_calls), (
            f"Expected a GetSound('... Start') lookup, got: {get_sound_calls}"
        )
        # Loop sound was fetched, set looping, and Play()ed.
        loop_lookup = [c.args[0] for c in mgr.GetSound.call_args_list]
        assert any(name.endswith(" Loop") for name in loop_lookup), (
            f"Expected a GetSound('... Loop') lookup, got: {loop_lookup}"
        )
        loop_sound.SetLooping.assert_called_with(True)
        loop_sound.Play.assert_called()
        # StopFiring silences the loop handle.
        bank.StopFiring()
        loop_handle.Stop.assert_called()


def test_idle_recharges_only_when_alert_powers_system(galaxy_red):
    """Recharge requires parent.IsOn() (alert-driven power)."""
    ship = galaxy_red
    bank = ship.GetPhaserSystem().GetWeapon(0)
    _sm.put(bank, _charge_level=1.0)
    _sm.put(bank, _firing=False)
    bank.UpdateCharge(1.0)  # parent on (RED alert) → +0.08/s
    assert _sm.get(bank, '_charge_level') == pytest.approx(1.08)

    ship.SetAlertLevel(ShipClass.GREEN_ALERT)
    _sm.put(bank, _charge_level=1.0)
    bank.UpdateCharge(1.0)  # parent off → no recharge
    assert _sm.get(bank, '_charge_level') == pytest.approx(1.0)
