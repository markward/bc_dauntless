"""THE MOUNT answers a mount once per combat stretch.

In a 64-ship fight a weapon mount's world position was rebuilt ~100 times a
tick, each time re-reading the ship's pose and walking the articulation
lookup: a firing phaser bank asks for it ~4 times a tick (strip emit point,
arc test, aim, beam), the held-weapon pump again. Inside an
engine.core.step_memo block (the combat step) each mount the twin answers is
computed once (THE PORT -- a row-less bank or ship, a stale part slot, the
published-pose window -- has no memo and recomputes, to the same answer);
step_memo.forget() -- every hit, deaths, subsystem damage, tractors moving
ships -- drops the answers. Every call still returns its own TGPoint3.

The mount is C (T20 slice 20-Xb X-1b: _dauntless_host.subsystem_world_
position, weapons_native.h THE MOUNT); its memo is the twin's (the C
memo combat_test_mount_memo_size reads), the deleted Python `_mounts`'s
rule: a ship moved inside a step without a forget() still reads the
answer the step first computed.
"""
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import ShipSubsystem
from engine.core import step_memo

subsystem_world_position = _h.subsystem_world_position


@pytest.fixture
def mount():
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(10.0, -4.0, 2.5)
    rot = TGMatrix3()
    rot.MakeZRotation(0.7)
    ship.SetMatrixRotation(rot)
    sub = ShipSubsystem("Phaser Bank")
    _sm.put(sub, _position=TGPoint3(1.25, 3.0, -0.5))
    sub.SetParentShip(ship)
    _h.combat_memo_clear()
    yield ship, sub
    _h.combat_memo_clear()


def _xyz(p):
    return (p.x, p.y, p.z)


def test_outside_a_step_every_call_computes(mount):
    ship, sub = mount
    first = _xyz(subsystem_world_position(sub))
    assert _h.combat_test_mount_memo_size() == 0
    ship.SetTranslateXYZ(50.0, 0.0, 0.0)          # no forget(): none needed
    assert _xyz(subsystem_world_position(sub)) != first
    assert _h.combat_test_mount_memo_size() == 0


def test_inside_a_step_a_mount_is_computed_once(mount):
    ship, sub = mount
    outside = _xyz(subsystem_world_position(sub))
    with step_memo.combat_step():
        first = subsystem_world_position(sub)
        assert _h.combat_test_mount_memo_size() == 1
        ship.SetTranslateXYZ(50.0, 0.0, 0.0)      # moved, never forgotten
        second = subsystem_world_position(sub)
        assert _h.combat_test_mount_memo_size() == 1
        assert _xyz(first) == _xyz(second) == outside


def test_each_call_gets_its_own_point(mount):
    ship, sub = mount
    with step_memo.combat_step():
        first = subsystem_world_position(sub)
        want = _xyz(first)
        first.x += 100.0
        assert first is not subsystem_world_position(sub)
        assert _xyz(subsystem_world_position(sub)) == want


def test_forget_recomputes_a_moved_ship(mount):
    ship, sub = mount
    with step_memo.combat_step():
        before = _xyz(subsystem_world_position(sub))
        ship.SetTranslateXYZ(50.0, 0.0, 0.0)
        step_memo.forget()
        assert _h.combat_test_mount_memo_size() == 0
        after = _xyz(subsystem_world_position(sub))
    assert after != before
    assert after == _xyz(subsystem_world_position(sub))


def test_the_block_closing_drops_the_answers(mount):
    ship, sub = mount
    with step_memo.combat_step():
        subsystem_world_position(sub)
    assert _h.combat_test_mount_memo_size() == 0
    ship.SetTranslateXYZ(-30.0, 0.0, 0.0)
    with step_memo.combat_step():
        inside = _xyz(subsystem_world_position(sub))
    assert inside == _xyz(subsystem_world_position(sub))
