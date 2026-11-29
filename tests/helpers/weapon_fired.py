"""The Python ET_WEAPON_FIRED producer the effect-queue tests drive.

Moved from engine/appc/weapon_subsystems.py (checkpoint A sweep A3, m8;
ruling OD-R10): the engine's only WEAPON_FIRED producers are C (K1's
entries and a SPAWN delivery, weapons_native.cc), so this test-only caller
lives here. It holds no copy of engine logic: it is one call of the same C
delivery the engine's producers reach.
"""
import _dauntless_host as _host_mod

from engine.appc import effect_queue


def _post_weapon_fired(weapon, target) -> None:
    """ET_WEAPON_FIRED for `weapon`'s shot at `target`: the WEAPON_FIRED
    delivery acting now (it queues itself while the effect queue defers;
    weapons_native.cc)."""
    _host_mod.effect_deliver_now(effect_queue.WEAPON_FIRED, weapon, target)
