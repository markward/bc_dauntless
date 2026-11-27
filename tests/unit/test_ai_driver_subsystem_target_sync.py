"""The AI driver must mirror a FireScript preprocessor's chosen target
subsystem (inst.idTargetedSubsystem) onto the firing ship via
SetTargetSubsystem, so the aim sites that read ship.GetTargetSubsystem()
(host_loop phaser tick, weapon_subsystems torpedo launch) actually honor
the AI's choice. See docs/superpowers/specs/2026-07-07-npc-subsystem-targeting-design.md.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App
from engine import dev_mode
from engine.appc import native_combat as nc
from engine.appc.ai import PreprocessingAI, PreprocessingAI_Create
from engine.appc.ai_driver import tick_ai, _sync_fire_script_target_subsystem
from engine.appc.ships import ShipClass
from engine.appc.subsystems import CloakingSubsystem, PowerSubsystem, ShieldSubsystem

_h = pytest.importorskip("_dauntless_host")


class _FireScriptLike:
    """Minimal stand-in for the SDK FireScript: carries the lWeapons marker
    and an idTargetedSubsystem slot, and recomputes it each Update()."""
    def __init__(self, chosen_id):
        self.lWeapons = []               # FireScript marker
        self.idTargetedSubsystem = None  # lives in __dict__
        self.pCodeAI = None
        self._chosen_id = chosen_id
        self.update_calls = 0

    def Update(self, dEndTime):
        self.update_calls += 1
        self.idTargetedSubsystem = self._chosen_id
        return PreprocessingAI.PS_NORMAL


class _NotFireScript:
    """A preprocessor with no lWeapons marker — the hook must ignore it."""
    def __init__(self):
        self.pCodeAI = None

    def Update(self, dEndTime):
        return PreprocessingAI.PS_NORMAL


def _ship_with_target_and_subsystem():
    """ours (attacker) targeting target; target carries an attached shield
    subsystem. Returns (ours, target, shield)."""
    ours = ShipClass()
    target = ShipClass()
    shield = ShieldSubsystem("Shield")
    shield.SetMaxCondition(500.0)
    target.SetShieldSubsystem(shield)   # _attach_subsystem sets _parent_ship
    ours.SetTarget(target)
    return ours, target, shield


def _wire(inst, ours):
    pp = PreprocessingAI_Create(ours, "FirePP")
    # SetPreprocessingMethod(inst, "Update") is the wiring tick_ai actually
    # consults (ai._preprocessing_instance / _preprocessing_method) — it also
    # sets inst.pCodeAI = pp as a side effect (ai.py:587), matching the
    # established convention in test_ai_driver_got_focus.py's _wrap helper.
    pp.SetPreprocessingMethod(inst, "Update")
    return pp


def test_sync_pushes_chosen_subsystem_onto_ship():
    ours, target, shield = _ship_with_target_and_subsystem()
    inst = _FireScriptLike(shield.GetObjID())
    _wire(inst, ours)
    inst.idTargetedSubsystem = shield.GetObjID()
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is shield


def test_sync_pushes_none_when_no_choice():
    ours, target, shield = _ship_with_target_and_subsystem()
    inst = _FireScriptLike(None)
    _wire(inst, ours)
    inst.idTargetedSubsystem = None
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is None


def test_sync_is_noop_for_non_firescript_preprocessor():
    ours, target, shield = _ship_with_target_and_subsystem()
    ours.SetTargetSubsystem(shield)          # pre-existing value
    inst = _NotFireScript()
    _wire(inst, ours)
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is shield  # untouched


def test_sync_clears_stale_subsystem_from_other_ship():
    """idTargetedSubsystem points at a subsystem belonging to a DIFFERENT
    ship than the ship's current target → clear to None (centre aim)."""
    ours, target, shield = _ship_with_target_and_subsystem()
    other = ShipClass()
    other_shield = ShieldSubsystem("OtherShield")
    other.SetShieldSubsystem(other_shield)
    inst = _FireScriptLike(other_shield.GetObjID())
    _wire(inst, ours)
    inst.idTargetedSubsystem = other_shield.GetObjID()
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is None


def test_sync_clears_dead_or_unresolvable_id():
    ours, target, shield = _ship_with_target_and_subsystem()
    inst = _FireScriptLike(999999999)   # never-registered id
    _wire(inst, ours)
    inst.idTargetedSubsystem = 999999999
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is None


# ── Cloaked target -> forced hull-centre aim ──────────────────────────────────
# Symmetric with the player-side suppression in
# tests/unit/test_cloak_subsystem_suppression.py: a cloaked contact is a fuzzy
# sensor return, not a detailed scan, on BOTH sides of the gun. We gate on
# sensor_detection.is_hidden_by_cloak(target) — an absolute IsCloaked() check —
# rather than reaching for Contact.subsystems_targetable, because that record
# is per-observer and only ever pushed for the player (perception.perceived_by);
# calling contact_for from an AI ship would hand back the PLAYER's contact
# record, not this AI's. Cloak itself is absolute state on the target, which is
# exactly why the same predicate is correct for both sides — and it is what
# subsystems_targetable is itself derived from.

def test_sync_forces_hull_centre_when_target_is_cloaked():
    ours, target, shield = _ship_with_target_and_subsystem()
    target.SetCloakingSubsystem(CloakingSubsystem("Cloaking Device"))
    target.GetCloakingSubsystem().InstantCloak()
    inst = _FireScriptLike(shield.GetObjID())
    _wire(inst, ours)
    inst.idTargetedSubsystem = shield.GetObjID()
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is None


def test_sync_drops_existing_subsystem_lock_when_target_cloaks_mid_fight():
    ours, target, shield = _ship_with_target_and_subsystem()
    inst = _FireScriptLike(shield.GetObjID())
    _wire(inst, ours)
    inst.idTargetedSubsystem = shield.GetObjID()
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is shield  # locked on, pre-cloak

    target.SetCloakingSubsystem(CloakingSubsystem("Cloaking Device"))
    target.GetCloakingSubsystem().InstantCloak()
    _sync_fire_script_target_subsystem(inst)
    assert ours.GetTargetSubsystem() is None


def test_driver_calls_sync_after_update():
    """End-to-end through tick_ai: ticking the wrapper runs Update (which
    sets idTargetedSubsystem) then the driver pushes it onto the ship."""
    ours, target, shield = _ship_with_target_and_subsystem()
    inst = _FireScriptLike(shield.GetObjID())
    pp = _wire(inst, ours)
    tick_ai(pp, game_time=0.0)
    assert inst.update_calls == 1
    assert ours.GetTargetSubsystem() is shield


def test_sync_only_writes_on_change():
    """Seen on the firing ship's `_target_subsystem_keep` (the sync is C,
    Stage 5b Task 7: it writes `_target_subsystem` as the ship record's C
    write stores it, never through a patchable SetTargetSubsystem; since
    Stage 7c Task 2 the row OWNS the field, and its store -- owned::ref_store
    until T20 slice 20-B2, the ship record's C write now (ships_native.cc)
    -- sets the keep at every write). Between the calls the keep is told
    something else (it is read only at a -2 entry, so the field still reads
    the shield): only a write would put the shield back into it."""
    ours, target, shield = _ship_with_target_and_subsystem()
    inst = _FireScriptLike(shield.GetObjID())
    _wire(inst, ours)
    inst.idTargetedSubsystem = shield.GetObjID()
    h = handle_of(ours)

    def row():
        return _h.combat_dump(h)["_target_subsystem"]

    assert row() == nc.REF_NONE
    _sync_fire_script_target_subsystem(inst)   # first: writes
    assert row() == handle_of(shield)
    marker = object()
    ours.__dict__["_target_subsystem_keep"] = marker
    _sync_fire_script_target_subsystem(inst)   # second: no change
    assert ours.__dict__["_target_subsystem_keep"] is marker
    assert ours.GetTargetSubsystem() is shield


@pytest.fixture(autouse=True)
def _isolate_sets():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


def _make_attacker_and_target_with_warp_core():
    pSet = App.SetClass_Create(); pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet

    ours = ShipClass(); pSet.AddObjectToSet(ours, "Ours")
    target = ShipClass(); pSet.AddObjectToSet(target, "Target")

    # Warp core is the ONLY targetable subsystem: the shield is attached
    # (so the ship has more than one subsystem) but marked non-targetable,
    # so ChooseTargetSubsystem's rating pass has exactly one candidate and
    # picks it deterministically — independent of the rating-math
    # subtleties (RateSubsystemForTargeting's type-rating term only fires
    # when the subsystem has a bound _property, which neither of these
    # bare subsystems has; see engine/appc/subsystems.py IsTypeOf).
    warp_core = PowerSubsystem("Warp Core")
    warp_core.SetMaxCondition(7000.0)
    warp_core.SetCritical(1)
    warp_core.SetTargetable(1)
    target.SetPowerSubsystem(warp_core)

    shield = ShieldSubsystem("Shield")
    shield.SetMaxCondition(500.0)
    shield.SetTargetable(0)
    target.SetShieldSubsystem(shield)

    ours.SetTarget(target)
    return ours, target, warp_core


def test_real_firescript_choice_reaches_ship_target_subsystem():
    from AI.Preprocessors import FireScript
    ours, target, warp_core = _make_attacker_and_target_with_warp_core()

    inst = FireScript("Target")
    inst.bChooseSubsystemTargets = 1
    pp = PreprocessingAI_Create(ours, "FirePP")
    inst.pCodeAI = pp

    # Run the real rating path, then the driver hook.
    inst.ChooseTargetSubsystem(target)
    assert inst.idTargetedSubsystem is not None      # the SDK made a choice
    _sync_fire_script_target_subsystem(inst)

    # The hook must deliver EXACTLY the SDK's choice onto the firing ship,
    # and — since the warp core is the sole targetable subsystem — that
    # choice must be the warp core.
    resolved = App.ShipSubsystem_Cast(
        App.TGObject_GetTGObjectPtr(inst.idTargetedSubsystem))
    assert ours.GetTargetSubsystem() is resolved
    assert ours.GetTargetSubsystem() is warp_core


# ── The subsystem-target sync is SILENT ────────────────────────────────────
# It used to print "[ai] <ship> -> targeting <sub>" under --developer on every
# change. That was added after a 2026-07-07 session where logging.info(...) was
# invisible (the host configures no logging handler, so dev diagnostics have to
# print() to reach the terminal -- the [viewscreen]/[host_loop] convention).
#
# THE LOGGING LESSON STANDS; this particular diagnostic does not. "Only on
# change" was assumed to make it quiet, and in a real fight it is not: against a
# player ship every NPC re-picks a subsystem constantly and the line buries
# every other diagnostic. The same information is available on demand from the
# AI Inspector, which reports target_subsystem per ship.
#
# So: if you add a dev diagnostic here, print() it (logging is swallowed) -- but
# do not print one per transition.

def test_the_subsystem_sync_prints_nothing(monkeypatch, capsys):
    """Silent in BOTH dev-mode states. Asserting only the dev-off case would
    pass just as well if the print came back, since it was always gated."""
    for enabled in (True, False):
        monkeypatch.setattr(dev_mode, "is_enabled", lambda e=enabled: e)
        ours, target, shield = _ship_with_target_and_subsystem()
        inst = _FireScriptLike(shield.GetObjID())
        _wire(inst, ours)
        inst.idTargetedSubsystem = shield.GetObjID()
        _sync_fire_script_target_subsystem(inst)
        out = capsys.readouterr().out
        assert out == "", (
            f"subsystem sync printed with dev_mode={enabled}: {out!r}")
