"""TorpedoSystem selected-ammo-slot support.

Adds a settable "selected slot" so UI type-cycling changes which ammo type
GetCurrentAmmoType() returns.  The default (no selection) must stay
byte-identical to the pre-existing "lowest populated slot" behaviour so older
tests remain green.
"""
from tests.helpers import sub_members as _sm
from unittest.mock import patch

from engine.appc.subsystems import TorpedoSystem, TorpedoTube
from engine.appc.weapon_subsystems import TorpedoAmmoType
from tests.helpers import ship_members


def _system_with_two_types():
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", power_cost=20.0, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Quantum", power_cost=30.0, script="Tactical.Projectiles.PhotonTorpedo"))
    return t


def test_default_current_ammo_is_lowest_slot():
    t = _system_with_two_types()
    assert t.GetCurrentAmmoType().GetAmmoName() == "Photon"
    assert t.GetCurrentAmmoSlot() == 0


def test_set_current_ammo_slot_changes_selection():
    t = _system_with_two_types()
    t.SetCurrentAmmoSlot(1)
    assert t.GetCurrentAmmoSlot() == 1
    assert t.GetCurrentAmmoType().GetAmmoName() == "Quantum"


def test_set_invalid_slot_ignored():
    t = _system_with_two_types()
    t.SetCurrentAmmoSlot(5)  # no such slot
    assert t.GetCurrentAmmoSlot() == 0
    assert t.GetCurrentAmmoType().GetAmmoName() == "Photon"


def test_cycle_ammo_type_advances_and_wraps():
    t = _system_with_two_types()
    assert t.GetCurrentAmmoSlot() == 0
    t.CycleAmmoType()
    assert t.GetCurrentAmmoType().GetAmmoName() == "Quantum"
    t.CycleAmmoType()  # wraps back to slot 0
    assert t.GetCurrentAmmoType().GetAmmoName() == "Photon"


def test_cycle_single_type_no_op():
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", power_cost=20.0, script="Tactical.Projectiles.PhotonTorpedo"))
    t.CycleAmmoType()
    assert t.GetCurrentAmmoType().GetAmmoName() == "Photon"


def test_cycle_no_ammo_no_crash():
    t = TorpedoSystem("Torpedoes")
    t.CycleAmmoType()  # must not raise
    assert t.GetCurrentAmmoType() is None


# ── SetAmmoType selects a slot by index (SDK AI/Preprocessors ChooseTorpType) ──
# Regression: SetAmmoType used to STORE its first arg into the slot table, so
# the AI's SetAmmoType(iChosenAmmo) clobbered the slot-0 TorpedoAmmoType with
# an int and the next GetCurrentAmmoType().GetLaunchSpeed() crashed
# (AttributeError on Akira-class ships, which declare 2 ammo types).

def test_set_ammo_type_selects_slot_by_index():
    t = _system_with_two_types()
    t.SetAmmoType(1)
    assert t.GetAmmoTypeNumber() == 1
    ammo = t.GetCurrentAmmoType()
    assert isinstance(ammo, TorpedoAmmoType)
    assert ammo.GetAmmoName() == "Quantum"


def test_set_ammo_type_never_clobbers_slot_table():
    t = _system_with_two_types()
    photon = t.GetAmmoType(0)
    quantum = t.GetAmmoType(1)
    t.SetAmmoType(1)
    t.SetAmmoType(0)
    assert t.GetAmmoType(0) is photon
    assert t.GetAmmoType(1) is quantum


def test_set_ammo_type_two_arg_form_selects_too():
    # ShipScriptActions.py:400 / E2M0.py:720 pass a second arg (always 0).
    t = _system_with_two_types()
    t.SetAmmoType(1, 0)
    assert t.GetCurrentAmmoType().GetAmmoName() == "Quantum"


def test_set_ammo_type_unpopulated_slot_is_noop():
    # test_player.py pins the E2M0 pattern on a bare ship; same contract here:
    # selecting a slot that holds no ammo leaves the selection unchanged.
    t = _system_with_two_types()
    t.SetAmmoType(7)
    assert t.GetCurrentAmmoSlot() == 0


# ── Ammo-type reserve state (SDK GetMaxTorpedoes / GetNumAvailableTorpsToType) ──

def test_ammo_type_seeds_available_to_declared_max():
    a = TorpedoAmmoType("Photon", max_torpedoes=200, script="Tactical.Projectiles.PhotonTorpedo")
    assert a.GetMaxTorpedoes() == 200
    assert a.GetAvailable() == 200  # spawns fully loaded


def test_add_available_clamps_to_range():
    a = TorpedoAmmoType("Photon", max_torpedoes=10, script="Tactical.Projectiles.PhotonTorpedo")
    a.AddAvailable(-3)
    assert a.GetAvailable() == 7
    a.AddAvailable(+100)          # clamp up to max
    assert a.GetAvailable() == 10
    a.AddAvailable(-999)          # clamp down to 0
    assert a.GetAvailable() == 0


def test_undeclared_max_is_unlimited_no_op():
    # max_torpedoes=None (the undeclared-slot / legacy fallback) => reserve is
    # inert: AddAvailable never changes anything, so firing can't run it dry.
    a = TorpedoAmmoType("Photon", script="Tactical.Projectiles.PhotonTorpedo")  # no max declared
    a.AddAvailable(-5)
    assert a.GetAvailable() == 0   # unlimited types report 0 available, unchanged
    assert a.GetMaxTorpedoes() == 0


def test_set_max_torpedoes_makes_finite():
    a = TorpedoAmmoType("Photon", script="Tactical.Projectiles.PhotonTorpedo")  # unlimited
    a.SetMaxTorpedoes(5)
    a.SetAvailable(5)
    a.AddAvailable(-2)
    assert a.GetAvailable() == 3   # now finite and decrementing


def test_ammo_type_script_round_trip():
    a = TorpedoAmmoType("Photon", script="Tactical.Projectiles.PhotonTorpedo")
    assert a.GetTorpedoScript() == "Tactical.Projectiles.PhotonTorpedo"


# ── System curation API (RemoveAmmoType / LoadAmmoType / GetNumAvailable...) ──

def _system_with_finite_types():
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", power_cost=20.0, max_torpedoes=200, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Quantum", power_cost=30.0, max_torpedoes=60, script="Tactical.Projectiles.PhotonTorpedo"))
    return t


def test_load_ammo_type_and_query_available():
    t = _system_with_finite_types()
    assert t.GetNumAvailableTorpsToType(0) == 200
    t.LoadAmmoType(0, -50)                       # fire/deduct 50
    assert t.GetNumAvailableTorpsToType(0) == 150
    t.LoadAmmoType(0, +1000)                     # clamp to max
    assert t.GetNumAvailableTorpsToType(0) == 200


def test_get_available_missing_slot_is_zero():
    t = _system_with_finite_types()
    assert t.GetNumAvailableTorpsToType(9) == 0


def test_remove_ammo_type_drops_slot_and_fixes_count():
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", max_torpedoes=200, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Quantum", max_torpedoes=60, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Phased", max_torpedoes=0, script="Tactical.Projectiles.PhotonTorpedo"))
    # QuickBattle prunes everything past index 1.
    for i in range(t.GetNumAmmoTypes()):
        if i >= 2:
            t.RemoveAmmoType(i)
    assert t.GetNumAmmoTypes() == 2
    assert [t.GetAmmoType(i).GetAmmoName() for i in range(2)] == ["Photon", "Quantum"]


def test_remove_selected_slot_clears_selection():
    t = _system_with_finite_types()
    t.SetCurrentAmmoSlot(1)
    t.RemoveAmmoType(1)
    # Selection falls back to the lowest remaining slot.
    assert t.GetCurrentAmmoSlot() == 0


def test_fill_ammo_type_restores_to_max():
    t = _system_with_finite_types()
    t.LoadAmmoType(0, -100)
    t.FillAmmoType(0)
    assert t.GetNumAvailableTorpsToType(0) == 200


def test_ammo_type_number_aliases_current_slot():
    t = _system_with_finite_types()
    t.SetCurrentAmmoSlot(1)
    assert t.GetCurrentAmmoTypeNumber() == 1
    assert t.GetAmmoTypeNumber() == 1


# ── Selectability filter (empty types hidden, incl. in missions) ──────────────

def test_empty_declared_type_not_selectable():
    """A declared-but-empty slot (SetMaxTorpedoes 0, e.g. PhasedPlasma) is
    present in GetNumAmmoTypes() but never selectable — BC gates on availability
    (GetNumAvailableTorpsToType > 0), so it's hidden in missions too, not only
    QuickBattle where it's also hard-removed."""
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", max_torpedoes=200, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Quantum", max_torpedoes=60, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Phased", max_torpedoes=0, script="Tactical.Projectiles.PhotonTorpedo"))
    assert t.GetNumAmmoTypes() == 3
    assert t.GetSelectableAmmoSlots() == [0, 1]
    assert t.IsAmmoTypeSelectable(2) is False


def test_depleted_type_drops_out_of_selectable():
    t = _system_with_finite_types()  # Photon 200, Quantum 60
    t.LoadAmmoType(1, -60)           # fire every Quantum
    assert t.IsAmmoTypeSelectable(1) is False
    assert t.GetSelectableAmmoSlots() == [0]


def test_unlimited_type_is_selectable_despite_zero_available():
    """Undeclared-max (unlimited) types report 0 available but are an
    inexhaustible supply — they must stay selectable."""
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", script="Tactical.Projectiles.PhotonTorpedo"))  # unlimited
    assert t.GetNumAvailableTorpsToType(0) == 0
    assert t.IsAmmoTypeSelectable(0) is True
    assert t.GetSelectableAmmoSlots() == [0]


def test_cycle_skips_empty_type():
    t = TorpedoSystem("Torpedoes")
    t.AddAmmoType(TorpedoAmmoType("Photon", max_torpedoes=200, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Quantum", max_torpedoes=60, script="Tactical.Projectiles.PhotonTorpedo"))
    t.AddAmmoType(TorpedoAmmoType("Phased", max_torpedoes=0, script="Tactical.Projectiles.PhotonTorpedo"))  # empty
    assert t.GetCurrentAmmoType().GetAmmoName() == "Photon"
    t.CycleAmmoType()
    assert t.GetCurrentAmmoType().GetAmmoName() == "Quantum"
    t.CycleAmmoType()  # wraps to Photon, never lands on Phased
    assert t.GetCurrentAmmoType().GetAmmoName() == "Photon"


# ── Fire -> reserve wiring ────────────────────────────────────────────────────

def _firing_system_with_reserve(max_torpedoes):
    """A 1-tube TorpedoSystem at the origin with a single finite Photon type,
    reusing the spread-volley harness geometry so StartFiring actually fires."""
    from engine.appc.ships import ShipClass_Create
    from engine.appc.math import TGPoint3, TGMatrix3
    from engine.appc.properties import WeaponSystemProperty
    from engine.appc.subsystems import TorpedoTube

    ship = ShipClass_Create("Test")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    R = TGMatrix3(); R.MakeIdentity()
    ship.SetMatrixRotation(R)

    tgt = ShipClass_Create("Tgt")       # a real ship: the mirror names it
    tgt.SetTranslateXYZ(0.0, 100.0, 0.0)
    _sm.put(ship, _target=tgt)
    ship_members.put(ship, _target_subsystem=None)

    parent = TorpedoSystem("Torpedoes")
    parent.TurnOn()
    prop = WeaponSystemProperty("Torpedoes")
    prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    parent.SetProperty(prop)
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _torpedo_system=parent)
    parent.AddAmmoType(TorpedoAmmoType(
        "Photon", power_cost=20.0, max_torpedoes=max_torpedoes, script="Tactical.Projectiles.PhotonTorpedo"))

    tube = TorpedoTube("Torpedo 0")
    _sm.put(tube, _max_ready=99)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=99)
    _sm.put(tube, _reload_delay=40.0)
    parent.AddChildSubsystem(tube)
    return parent, tgt


def test_firing_decrements_finite_reserve():
    from engine.appc import projectiles
    projectiles._active.clear()
    parent, tgt = _firing_system_with_reserve(max_torpedoes=3)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target=tgt, offset=None)
    assert parent.GetNumAvailableTorpsToType(0) == 2
    projectiles._active.clear()


def test_finite_reserve_blocks_fire_at_zero():
    from engine.appc import projectiles
    projectiles._active.clear()
    parent, tgt = _firing_system_with_reserve(max_torpedoes=1)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target=tgt, offset=None)   # fires the last torp
        assert parent.GetNumAvailableTorpsToType(0) == 0
        n_after_empty = len(projectiles._active)
        parent.StartFiring(target=tgt, offset=None)   # out of ammo -> no fire
    assert len(projectiles._active) == n_after_empty
    projectiles._active.clear()


def test_unlimited_reserve_never_decrements_on_fire():
    from engine.appc import projectiles
    projectiles._active.clear()
    # max_torpedoes=None => unlimited: firing must not touch the reserve, so the
    # legacy/undeclared firing path stays byte-identical.
    parent, tgt = _firing_system_with_reserve(max_torpedoes=None)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target=tgt, offset=None)
    assert parent.GetNumAvailableTorpsToType(0) == 0  # unchanged, no gate
    assert len(projectiles._active) == 1              # still fired
    projectiles._active.clear()


def test_fire_uses_selected_ammo_slot():
    """Selecting slot 1 (Quantum) means GetCurrentAmmoType() at fire-time
    returns Quantum.  Task 4b removed the per-shot battery debit, so this
    test verifies slot selection is honoured (not a cost debit)."""
    from engine.appc.ships import ShipClass_Create
    from engine.appc.math import TGPoint3
    from engine.appc.properties import WeaponSystemProperty

    ship = ShipClass_Create("Test")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    parent = _system_with_two_types()
    parent.TurnOn()
    parent_prop = WeaponSystemProperty("Torpedoes")
    parent.SetProperty(parent_prop)
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _torpedo_system=parent)
    parent.SetCurrentAmmoSlot(1)  # Quantum, cost 30

    tube = TorpedoTube("Forward Torpedo 1")
    _sm.put(tube, _max_ready=1)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=1)
    parent.AddChildSubsystem(tube)

    # The selected ammo slot is correct before fire
    assert parent.GetCurrentAmmoType().GetAmmoName() == "Quantum"
    assert parent.GetCurrentAmmoType().GetPowerCost() == 30.0

    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        tube.Fire(target=None, offset=None)

    # Tube fired (no power-gate blocks it — Task 4b: no per-shot debit)
    assert tube.GetNumReady() == 0


# ── Task 3 review I-3: ReloadTorpedo/CanFire ammo guard ──────────────────────
# combat-and-damage.md:788 (ReloadTorpedo "if no ammo left: return") and :823
# (CanFire requires "Ammo available") — neither was implemented; a finite
# type exhausted at the RESERVE level (GetAvailable()==0) still reloaded
# every tube to full and reported CanFire()==1.

def test_exhausted_finite_ammo_blocks_canfire_and_reload():
    """A finite magazine at zero rounds: CanFire()==0 and ReloadTorpedo()
    does not refill, even with a cooling slot ready to receive a round."""
    from engine.appc import projectiles
    projectiles._active.clear()
    parent, tgt = _firing_system_with_reserve(max_torpedoes=1)
    tube = parent.GetWeapon(0)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target=tgt, offset=None)   # fires the only round
    assert parent.GetNumAvailableTorpsToType(0) == 0
    ready_after_fire = tube.GetNumReady()
    assert ready_after_fire < tube.GetMaxReady()        # a slot is cooling, ready to reload

    assert tube.CanFire() == 0                          # ammo gate (num_ready alone is > 0)

    tube.ReloadTorpedo()
    assert tube.GetNumReady() == ready_after_fire        # still gated -- no refill
    projectiles._active.clear()


def test_unlimited_ammo_never_gates_canfire_or_reload():
    """Unlimited/undeclared ammo types must NEVER gate CanFire or
    ReloadTorpedo -- the legacy/undeclared firing path stays byte-identical."""
    import App
    from engine.appc import projectiles
    projectiles._active.clear()
    parent, tgt = _firing_system_with_reserve(max_torpedoes=None)
    tube = parent.GetWeapon(0)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target=tgt, offset=None)
    ready_after_fire = tube.GetNumReady()
    assert ready_after_fire < tube.GetMaxReady()

    # Clear the Task 7 ship-wide 0.5s stagger (separate gate from ammo) so this
    # assertion isolates the ammo/reload behaviour it's actually testing.
    App.g_kTimerManager._time = App.g_kTimerManager.get_time() + 0.6

    assert tube.CanFire() == 1                          # not gated by (unlimited) ammo

    tube.ReloadTorpedo()
    assert tube.GetNumReady() == ready_after_fire + 1    # refills normally
    projectiles._active.clear()
