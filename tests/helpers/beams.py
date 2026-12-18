"""Beam-timing helpers for tests that assert damage ROUTING on a single
combat tick.

A lit phaser bank neither drains nor damages for the 0.66 s beam-on delay,
and then flushes damage only once its dwell exceeds 0.5 s (stbc-oracle bible
§2.2, engine.appc.weapon_subsystems.BEAM_ON_DELAY_S / BEAM_DWELL_FLUSH_S).
Tests about *where* the damage goes, not *when*, call `prime_lit_banks` after
StartFiring so the very next `_advance_combat` tick flushes one pulse.
"""
from tests.helpers import sub_members as _sm
from engine.appc.weapon_subsystems import BEAM_DWELL_FLUSH_S


def prime_lit_banks(weapon_system) -> int:
    """Skip every lit bank past its beam-on delay and bank a flush-ready
    dwell.  Returns how many banks were primed."""
    n = 0
    for i in range(weapon_system.GetNumWeapons()):
        bank = weapon_system.GetWeapon(i)
        if bank is None or not bank.IsFiring():
            continue
        _sm.put(bank, _beam_on_countdown=0.0)
        _sm.put(bank, _dwell=BEAM_DWELL_FLUSH_S + 0.1)
        n += 1
    return n


def in_arc(emitter, ship, target) -> bool:
    """Whether `target` is in `emitter`'s firing arc on `ship`, by the C arc
    gate: the arc aim from the emitter's mount (weapon_bank_aim_world) and
    the arc test (weapon_subsystems._emitter_in_arc), the SDK methods' C
    front-ends over native/src/combat/src/weapon_geometry.cc. (It replaced
    the frozen Python geometry, tests/helpers/oracle_weapon_geometry.py,
    deleted by hygiene slice 2.5.)"""
    import _dauntless_host as _h
    from engine.appc import weapon_subsystems as ws
    return bool(ws._emitter_in_arc(emitter, ship,
                                   _h.weapon_bank_aim_world(emitter, target)))
