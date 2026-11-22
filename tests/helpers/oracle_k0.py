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

* ``UpdateCharge`` -- the ``_EnergyWeaponFireMixin`` body (with its
  ``_discharge_rate_per_second`` and PhaserBank's power-level override),
  ``PulseWeapon.UpdateCharge`` (the cooldown, the mixin, the charge
  watcher's line, ``GetChargePercentage`` inlined) and
  ``TractorBeam.UpdateCharge`` (the hold, then the mixin) -- and the
  ``StopFiring`` bodies they call (the mixin's and PulseWeapon's), as the
  functions ``update_charge(emitter, dt)`` and ``_stop_firing``: frozen by
  C runtime phase 2 Task 11 BEFORE the class methods became the C K0 step
  (native/src/host/weapons_native.h), so the K0 differentials still
  compare the kernel with the Python it ports, not C with C. They read and
  write the weapon's record through tests/helpers/sub_members (the deleted
  descriptors' raw reads and writes).

``TorpedoTube.ReloadTorpedo`` is bound in the SDK's App.py (6029): Appc
surface, so it stays on the class and the oracle calls it.

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the K0 differentials compare the native kernel against.
⚠️ A change to K0's behaviour changes this oracle IN THE SAME COMMIT, or the
differential no longer proves anything.
"""
from engine.appc import effect_queue, native_combat
from engine.appc import weapon_subsystems as _ws
from engine.appc.weapon_subsystems import (
    _SLOT_LOADED, PhaserBank, PulseWeapon, TorpedoTube, TractorBeam,
    _EnergyWeaponFireMixin,
)
from tests.helpers import state_probe
from tests.helpers import sub_members as _sm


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
                update_charge(emitter, dt)


def step_weapons(ships, dt: float) -> None:
    """host_loop._advance_weapons(ships, dt): every weapon of every ship."""
    for ship in ships:
        step_every_weapon(ship, dt)


def _ensure_slots(tube) -> None:
    """TorpedoTube._ensure_slots, frozen (C runtime phase 2 Task 11): both
    slot lists rebuilt (all loaded) when either length disagrees with
    MaxReady."""
    n = state_probe.read(tube, "_max_ready")
    if (len(state_probe.read(tube, "_reload_timers")) != n
            or len(state_probe.read(tube, "_reload_advanced_at")) != n):
        tube._resize_slots()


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
    _ensure_slots(tube)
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


# ── UpdateCharge, frozen (C runtime phase 2 Task 11) ───────────────────────
# The bodies as they stood in engine/appc/weapon_subsystems.py at 66b7adc25
# (_EnergyWeaponFireMixin.UpdateCharge :906, PhaserBank.
# _discharge_rate_per_second :2349, PulseWeapon.UpdateCharge :2568,
# TractorBeam.UpdateCharge :2622, the StopFiring bodies :841 / :2582), each
# `self._x` read and write a raw record read and write.

PHASER_DISCHARGE_BY_POWER_LEVEL = (0.35, 1.0, 1.0)


def _g(w, name):
    return _sm.get(w, name)


def _p(w, **kw):
    _sm.put(w, **kw)


def _stop_loop_sound_now(w):
    """The mixin's `self._stop_loop_sound()` (not deferring): the LOOP_STOP
    delivery acting now."""
    effect_queue._h.effect_deliver_now(effect_queue.LOOP_STOP, w)


def _stop_firing(w):
    """`self.StopFiring()` as UpdateCharge reached it."""
    if isinstance(w, PulseWeapon):
        # PulseWeapon.StopFiring: discrete -- no loop sound.
        _p(w, _firing=False, _target=None, _target_offset=None)
        return
    was_firing = _g(w, "_firing")
    _p(w, _firing=False, _beam_on_countdown=0.0)
    if not was_firing:
        return
    if effect_queue.deferring():
        effect_queue.post(effect_queue.LOOP_STOP, w)
    else:
        _stop_loop_sound_now(w)


def _discharge_rate_per_second(w):
    if isinstance(w, PhaserBank):
        parent = w.GetParentSubsystem()
        level = (parent.GetPowerLevel() if hasattr(parent, "GetPowerLevel")
                 else 1)
        try:
            return PHASER_DISCHARGE_BY_POWER_LEVEL[level]
        except (IndexError, TypeError):
            return 0.0
    return _g(w, "_normal_discharge_rate")


def _energy_update(w, dt):
    """_EnergyWeaponFireMixin.UpdateCharge."""
    if _g(w, "_firing"):
        if _g(w, "_beam_on_countdown") > 0.0:
            _p(w, _beam_on_countdown=_g(w, "_beam_on_countdown") - dt)
            return
        _p(w, _charge_level=max(
            0.0, _g(w, "_charge_level") - _discharge_rate_per_second(w) * dt))
        if _g(w, "_charge_level") <= 0.0:
            _p(w, _depleted=True)
            _stop_firing(w)
    else:
        if _g(w, "_max_charge") - _g(w, "_charge_level") <= 0.0:
            return
        parent = w.GetParentSubsystem()
        if parent is None or parent.IsOn():
            power_factor = max(0.0, parent.GetNormalPowerPercentage()
                               if parent is not None else 1.0)
            condition_factor = w.GetConditionPercentage()
            headroom = _g(w, "_max_charge") - _g(w, "_charge_level")
            if headroom > 0.0:
                want = min(_g(w, "_recharge_rate") * power_factor
                           * condition_factor * dt, headroom)
                _p(w, _charge_level=_g(w, "_charge_level") + want)


def _pulse_update(w, dt):
    """PulseWeapon.UpdateCharge."""
    if _g(w, "_cooldown_remaining") > 0.0:
        _p(w, _cooldown_remaining=max(0.0, _g(w, "_cooldown_remaining") - dt))
    _energy_update(w, dt)
    mx = _g(w, "_max_charge")
    pct = 0.0 if mx <= 0.0 else _g(w, "_charge_level") / mx
    _g(w, "_charge_watcher")._update(pct)


def _tractor_update(w, dt):
    """TractorBeam.UpdateCharge."""
    if _g(w, "_firing"):
        parent = w.GetParentSubsystem()
        if parent is None or not parent.IsOn():
            _stop_firing(w)
            return
        if (hasattr(parent, "GetPowerPercentage")
                and parent.GetPowerPercentage() <= 0.0
                and parent.GetNormalPowerWanted() > 0.0):
            _stop_firing(w)
            return
        return
    _energy_update(w, dt)


def update_charge(w, dt: float) -> None:
    """`w.UpdateCharge(dt)`, the frozen Python of each class."""
    if isinstance(w, PulseWeapon):
        _pulse_update(w, dt)
    elif isinstance(w, TractorBeam):
        _tractor_update(w, dt)
    else:
        _energy_update(w, dt)


def install(mp) -> None:
    """Run this oracle where the engine runs K0 (`mp` a pytest
    monkeypatch): host_loop._advance_weapons' native_combat.k0_weapons
    steps every weapon here instead, and reports the step done."""
    def k0_weapons(ships, dt):
        step_weapons(ships, dt)
        return True
    mp.setattr(native_combat, "k0_weapons", k0_weapons)
