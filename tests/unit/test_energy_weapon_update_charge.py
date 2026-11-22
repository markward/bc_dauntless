"""EnergyWeapon.UpdateCharge(dt): fills at _recharge_rate when on + idle,
drains while firing, auto-stops at zero.

The PhaserBank drain is BC's power-level table (PP_HIGH default → 1.0/s), NOT
the `discharge=` value seeded below — that property is dead on the phaser
path (tests/unit/test_energy_weapon_discharge_source.py).  The seeds here
happen to equal the HIGH table entry, so the expected values are unchanged.
"""
from tests.helpers import sub_members as _sm
from engine.appc.subsystems import PhaserBank, PhaserSystem


def _bank(on=True, charge=5.0, max_charge=5.0, recharge=0.5, discharge=1.0,
          min_firing_charge=3.0):
    bank = PhaserBank("Test")
    parent = PhaserSystem("Phasers")
    if on:
        parent.TurnOn()
    parent.AddChildSubsystem(bank)
    _sm.put(bank, _max_charge=max_charge)
    _sm.put(bank, _min_firing_charge=min_firing_charge)
    _sm.put(bank, _charge_level=charge)
    _sm.put(bank, _recharge_rate=recharge)
    _sm.put(bank, _normal_discharge_rate=discharge)
    return bank


def test_update_charge_fills_when_on_and_idle():
    bank = _bank(on=True, charge=2.0, recharge=0.5)
    bank.UpdateCharge(1.0)
    assert bank.GetChargeLevel() == 2.5


def test_update_charge_caps_at_max():
    bank = _bank(on=True, charge=4.5, recharge=0.5, max_charge=5.0)
    bank.UpdateCharge(2.0)
    assert bank.GetChargeLevel() == 5.0


def test_update_charge_does_not_drain_during_the_beam_on_delay():
    """A bank that has just lit holds its charge for the 0.66 s beam-on
    delay (the Galaxy's bank 5 reads 5.0 → 4.34 only at IsFiring + 1.16 s,
    stbc-oracle `phaser_galaxy_front_57`)."""
    bank = _bank(on=True, charge=5.0, discharge=1.0)
    bank.Fire(target=None, offset=None)
    bank.UpdateCharge(0.5)
    assert bank.GetChargeLevel() == 5.0
    assert bank.IsFiring() == 1


def test_update_charge_drains_when_firing():
    bank = _bank(on=True, charge=5.0, discharge=1.0)
    bank.Fire(target=None, offset=None)
    _sm.put(bank, _beam_on_countdown=0.0)     # past the beam-on delay
    bank.UpdateCharge(0.5)
    assert bank.GetChargeLevel() == 4.5


def test_update_charge_auto_stops_when_drained():
    bank = _bank(on=True, charge=1.0, discharge=2.0, min_firing_charge=0.5)
    bank.Fire(target=None, offset=None)
    _sm.put(bank, _beam_on_countdown=0.0)     # past the beam-on delay
    bank.UpdateCharge(1.0)
    assert bank.GetChargeLevel() == 0.0
    assert bank.IsFiring() == 0


def test_update_charge_holds_when_off_and_idle():
    """Spec: turning weapons off does NOT drain stored charge."""
    bank = _bank(on=False, charge=4.0, recharge=0.5)
    bank.UpdateCharge(10.0)
    assert bank.GetChargeLevel() == 4.0


def test_update_charge_zero_dt_no_op():
    bank = _bank(on=True, charge=3.0)
    bank.UpdateCharge(0.0)
    assert bank.GetChargeLevel() == 3.0
