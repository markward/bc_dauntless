"""THE FROZEN ORACLE of the native charging and reloading kernel K0 (native
App layer Stage 3b, Task 5; spec docs/superpowers/specs/
2026-11-13-native-app-stage3b-weapons-design.md §5).

Copies, as they stood when Stage 3b retired the in-engine Python walk:

* the plain every-weapon walk of the former ``passive_weapons`` module
  (``step_every_weapon`` and its group list ``_groups``; weapon sleep is
  deleted with the switch, and K0 steps every weapon, so the oracle never
  sleeps one);
* ``engine.appc.weapon_subsystems.TorpedoTube.UpdateReload``, as the
  function ``update_reload(tube, dt)``: not Appc surface (it is not in the
  SDK's App.py), so it leaves the class.

``UpdateCharge`` (EnergyWeapon, PhaserBank, and the PulseWeapon and
TractorBeam overrides) and ``TorpedoTube.ReloadTorpedo`` are bound in the
SDK's App.py (6440, 6510, 6029): Appc surface, so they stay on the weapon
classes (SDK-forced) and the oracle calls them.

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the K0 differentials compare the native kernel against.
⚠️ A change to K0's behaviour changes this oracle IN THE SAME COMMIT, or the
differential no longer proves anything.
"""
from engine.appc import native_combat
from engine.appc import weapon_subsystems as _ws
from engine.appc.weapon_subsystems import (
    _SLOT_LOADED, TorpedoTube, _EnergyWeaponFireMixin,
)
from tests.helpers import state_probe


def _groups(ship):
    """The weapon systems, in the walk's order, through the getters (the
    frozen reference honours a patch of them). A ship with no row, whose C
    getters refuse since C runtime phase 2 Task 13 (ruling T14-1), is read
    from its slots, as the deleted getters' ``return self._phaser_system``
    read them."""
    import _dauntless_host as _h
    if _h.handle_of(ship) is None:
        return tuple(state_probe.read(ship, n) for n in (
            "_phaser_system", "_pulse_weapon_system", "_tractor_beam_system",
            "_torpedo_system"))
    return (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
            ship.GetTractorBeamSystem(), ship.GetTorpedoSystem())


def step_every_weapon(ship, dt: float) -> None:
    """The per-tick walk for one ship: every weapon, every tick."""
    for group in _groups(ship):
        if group is None:
            continue
        for i in range(group.GetNumWeapons()):
            emitter = group.GetWeapon(i)
            if emitter is None:
                continue
            if isinstance(emitter, TorpedoTube):
                update_reload(emitter, dt)
            elif isinstance(emitter, _EnergyWeaponFireMixin):
                emitter.UpdateCharge(dt)


def step_weapons(ships, dt: float) -> None:
    """host_loop._advance_weapons(ships, dt): every weapon of every ship."""
    for ship in ships:
        step_every_weapon(ship, dt)


def update_reload(tube, dt: float = 0.0) -> None:
    """TorpedoTube.UpdateReload: integrate each cooling slot's reload
    progress; reload one when it reaches ReloadDelay.

    BC (weapon-firing-mechanics.md §2.6): TorpedoTube::Update advances every
    charging slot by ``NormalPowerPercentage x dt`` per tick and reloads
    when the timer exceeds ReloadDelay -- an integrator. `dt` is accepted
    and DELIBERATELY IGNORED: each slot advances by
    ``factor x (now - _reload_advanced_at[slot])``, the game-clock delta
    since that slot was last advanced, which banks progress across a power
    change. An unpowered (factor <= 0) system makes no progress, but the
    advance-clock still moves forward."""
    tube._ensure_slots()
    if (state_probe.read(tube, "_num_ready")
            >= state_probe.read(tube, "_max_ready")):
        return
    parent = tube.GetParentSubsystem()
    factor = (parent.GetNormalPowerPercentage()
              if parent is not None else 1.0)
    # isinstance guard: a missing GetNormalPowerPercentage hands back a
    # truthy _Stub (TGObject.__getattr__). No power, no progress.
    if not isinstance(factor, (int, float)) or factor < 0.0:
        factor = 0.0
    # The clock as UpdateReload read it: weapon_subsystems' module global,
    # looked up at the call (a test pinning ws._game_time pins this too).
    now = _ws._game_time()
    # The slot lists are owned by the row since Stage 3b (read as tuples):
    # each element is written through TorpedoTube._set_slot (one pushed
    # element each), where the frozen body wrote the list in place and then
    # pushed both lists -- the same values.
    for i, prog in enumerate(state_probe.read(tube, "_reload_timers")):
        if prog == _SLOT_LOADED:
            continue
        game_dt = now - state_probe.read(tube, "_reload_advanced_at")[i]
        if game_dt < 0.0:          # clock reset (e.g. mission swap)
            game_dt = 0.0
        tube._set_slot(i, prog + factor * game_dt, now)
    for prog in state_probe.read(tube, "_reload_timers"):
        if (prog != _SLOT_LOADED
                and prog >= state_probe.read(tube, "_reload_delay")):
            tube.ReloadTorpedo()      # loads the MOST-PROGRESSED cooling slot
            return                    # one round per tick, as BC does


def install(mp) -> None:
    """Run this oracle where the engine runs K0 (`mp` a pytest
    monkeypatch): host_loop._advance_weapons' native_combat.k0_weapons
    steps every weapon here instead, and reports the step done."""
    def k0_weapons(ships, dt):
        step_weapons(ships, dt)
        return True
    mp.setattr(native_combat, "k0_weapons", k0_weapons)
