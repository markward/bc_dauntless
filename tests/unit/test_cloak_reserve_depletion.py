"""B: a cloaked ship draws its full CLOAK_RESERVE_DRAIN_PER_SECOND straight from
the backup reserve (bypassing the conduit throttle), so sustained cloak depletes
the reserve unless the reactor keeps up. Healthy reactor sustains; damaged one is
flushed out by Step 0's reserve guard. See
docs/superpowers/specs/2026-07-07-cloak-survival-resource-design.md."""
import App
from engine.appc.subsystems import CloakingSubsystem, PowerSubsystem
from engine.appc.properties import PowerProperty
from tests.helpers import sub_members
from tests.helpers.subsystem_stage import tick_subsystem


def _powered_ship(output=1500.0):
    ship = App.ShipClass_Create("TestShip")
    power = PowerSubsystem("Warp Core")
    prop = PowerProperty("Warp Core")
    prop.SetPowerOutput(output)
    prop.SetMainBatteryLimit(100000.0)
    prop.SetBackupBatteryLimit(200000.0)
    prop.SetMainConduitCapacity(1700.0)
    prop.SetBackupConduitCapacity(300.0)
    power.SetProperty(prop)
    ship.SetPowerSubsystem(power)
    return ship, power


def _cloak_on(ship):
    """The class's reserve drain, 1000 pw/s (T20 slice 20-Xa: the put of
    that same constant dropped, 20-NC review Y m-4)."""
    cloak = CloakingSubsystem("Cloaking Device")
    assert sub_members.get(cloak, "CLOAK_RESERVE_DRAIN_PER_SECOND") == 1000.0
    ship.SetCloakingSubsystem(cloak)   # the ship's cloak (also a consumer)
    return cloak


def test_cloak_drains_reserve_at_full_rate_not_conduit_throttled():
    # Backup conduit is 300/s; the direct-from-reserve draw must ignore it and
    # pull the full 1000/s. Reactor off so we measure pure draw.
    ship, power = _powered_ship(output=0.0)
    cloak = _cloak_on(ship)
    power.SetBackupBatteryPower(50000.0)
    cloak.InstantCloak()
    for _ in range(60):                       # 1 s at 60 Hz
        tick_subsystem(power, 1.0 / 60.0)
    drained = 50000.0 - power.GetBackupBatteryPower()
    assert 950.0 <= drained <= 1050.0         # ~1000/s, not ~300/s


def test_healthy_reactor_sustains_cloak():
    # Reactor 1500/s > drain 1000/s: refill exceeds drain, so a reserve that
    # would otherwise empty within the run must instead hold (and even climb).
    # Main battery is seeded FULL so every watt of reactor output spills
    # straight into the backup reserve (the native recharge fills main
    # first) -- otherwise "reactor health" would be inert to the reserve.
    ship, power = _powered_ship(output=1500.0)
    cloak = _cloak_on(ship)
    power.SetMainBatteryPower(power.GetMainBatteryLimit())   # main full -> spill to backup
    power.SetBackupBatteryPower(3000.0)   # low reserve: would drain dry in 3s without refill
    cloak.StartCloaking()
    for _ in range(600):                      # 10 s
        tick_subsystem(power, 1.0 / 60.0)  # the whole ship: power, then cloak
    assert cloak.IsTryingToCloak() == 1, (
        "healthy reactor (1500/s) out-refills the 1000/s drain and must sustain cloak"
    )
    assert power.GetBackupBatteryPower() > 3000.0, (
        "reserve should have net-gained over the run, proving refill (not just non-depletion)"
    )


def test_damaged_reactor_depletes_reserve_and_forces_decloak():
    # Reactor 1500 * 30% condition = 450/s < drain 1000/s: refill is active
    # but falls behind the drain, so the reserve empties EVEN WITH the reactor
    # feeding it, and Step 0's guard force-decloaks. Main battery seeded FULL
    # so the (reduced) reactor output still spills straight into backup.
    #
    # Asserting only the terminal "did it decloak" boolean can't tell a
    # genuine-but-insufficient ~450/s refill apart from a refill that is
    # silently broken (0/s) -- both decloak within the 10 s window. To make
    # this test load-bearing for the refill, we also record WHEN the decloak
    # happens and compare it against the prediction for a *pure* drain with
    # no refill at all: reserve_seed / drain_per_second * ticks_per_second.
    # If the reactor's partial refill is genuinely landing, the reserve lasts
    # measurably longer than that pure-drain prediction (it merely delays,
    # rather than prevents, the decloak); if the refill were silently a
    # no-op, the decloak tick would collapse onto the pure-drain prediction.
    reserve_seed = 2000.0
    ship, power = _powered_ship(output=1500.0)
    power.SetCondition(power.GetMaxCondition() * 0.30)   # damaged reactor -> ~450/s output
    cloak = _cloak_on(ship)
    power.SetMainBatteryPower(power.GetMainBatteryLimit())   # main full -> spill to backup
    power.SetBackupBatteryPower(reserve_seed)            # small reserve
    cloak.StartCloaking()
    decloak_tick = None
    for tick in range(600):                             # up to 10 s
        tick_subsystem(power, 1.0 / 60.0)  # the whole ship: power, then cloak
        if cloak.IsTryingToCloak() == 0:
            decloak_tick = tick
            break                                        # stop as soon as it decloaks

    assert decloak_tick is not None, (
        "damaged reactor's refill (~450/s) falls behind the 1000/s drain, "
        "so the reserve must still empty and force a decloak"
    )

    pure_drain_ticks = (
        reserve_seed / CloakingSubsystem.CLOAK_RESERVE_DRAIN_PER_SECOND * 60.0
    )
    # Empirically (this seed/condition): pure-drain-only predicts tick ~120
    # (2000 / 1000 * 60); the ~450/s partial refill pushes the observed
    # decloak out to ~tick 173. A 1.2x margin (144) sits comfortably below
    # the observed value while staying well above the 1.0x pure-drain floor,
    # so this is robust to minor float/update-order jitter without being
    # satisfiable by a broken (0/s) refill.
    assert decloak_tick > pure_drain_ticks * 1.2, (
        "decloak tick (%d) is not meaningfully later than the pure-drain-only "
        "prediction (%.1f ticks); the reactor's ~450/s partial refill should "
        "delay the decloak well past pure drain, proving the refill actually "
        "landed rather than being silently a no-op" % (decloak_tick, pure_drain_ticks)
    )
