"""ShieldSubsystem._charge_accum is real instance state, not a getattr default.

BC's shield generator charges on a 0.5 s cadence, and `_charge_accum` is the
carry between frames. It used to be reached only as
`getattr(self, "_charge_accum", 0.0)`, which works but leaves the attribute
absent from a fresh instance's `__dict__` — so it is invisible to anything that
serialises state by walking `__dict__`, and a save/restore silently resets the
carry instead of preserving it. Per CLAUDE.md 39 SDK classes round-trip through
`__getstate__`/`__setstate__`, so "invisible to a state walk" is a live
property, not a stylistic one.

Since C runtime phase 2 the subsystem's native record owns `_charge_accum`
(a record member, read through tests/helpers/sub_members): it has no
`__dict__` entry, row or no row (a row-less subsystem's record parks
itself; nothing is handed back to a `__dict__`; the native_combat
OwnedField / hand_back_owned of Stage 3a are deleted). No save code walks a
subsystem's `__dict__` today (spec 2026-11-13 §3.1 recon).
"""
from tests.helpers import sub_members as _sm
import pytest

from engine.appc import native_combat as nc
from engine.appc.subsystems import ShieldSubsystem, SHIELD_CHARGE_PERIOD_S
from tests.helpers.subsystem_stage import tick_subsystem


@pytest.fixture
def unconfigured():
    nc._unconfigure()
    yield


def test_charge_accum_exists_on_a_fresh_instance():
    s = ShieldSubsystem("shields")
    assert _sm.get(s, '_charge_accum') == 0.0       # declared, never a getattr default


def test_the_carry_is_what_crosses_the_cadence_threshold():
    """Guards the test above from being vacuous: the accumulator has to be the
    thing that decides when the 0.5 s tick fires."""
    s = ShieldSubsystem("shields")
    s.SetMaxShields(0, 100.0)
    s.SetCurrentShields(0, 0.0)
    s.SetShieldChargePerSecond(0, 10.0)

    half = SHIELD_CHARGE_PERIOD_S * 0.5
    tick_subsystem(s, half)
    assert s.GetCurrentShields(0) == 0.0        # still banking
    tick_subsystem(s, half)
    assert s.GetCurrentShields(0) > 0.0         # threshold crossed
    assert _sm.get(s, '_charge_accum') == 0.0               # and the carry was consumed
