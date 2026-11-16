"""The K1-K3 oracles' "does this target read as dead?" rule, FROZEN.

A copy of engine.appc.objects.target_reads_dead as native App layer Stage 4d
left it, so the oracles (tests/helpers/k1_reference.py, oracle_k2.py,
oracle_k3.py) can never move with the engine: an oracle that calls the
engine's own rule agrees with the engine by construction (our design).

Before Stage 4d the oracles read `hasattr(target, "IsDead") and
target.IsDead()`; TGObject's catch-all __getattr__ answered that with a
truthy stub for a TGObject with no IsDead (a planet, a sun), so such a
target read dead, as the native kernels say (k1_fire_control.cc
object_dead). This states the same answer with the catch-all gone.
"""
from engine.core.ids import TGObject, implements


def target_reads_dead(target) -> bool:
    if implements(target, "IsDead"):
        return bool(target.IsDead())
    if isinstance(target, TGObject):
        return True
    return bool(target.IsDead()) if hasattr(target, "IsDead") else False
