"""THE FROZEN ORACLE of the impulse fractions' pod walks (checkpoint A sweep,
ruling AUD-1; anti-goal 3: no engine Python copy of a C function).

Verbatim copies, as they stood in ``engine/appc/subsystems.py`` when the
sweep moved them here, of ``impulse_online_fraction`` and the fused walk
``impulse_fractions``. The engine's walk is impulse.cc's
(native/src/combat/include/dauntless/combat/impulse.h): the motion stage
(motion_step.cc), the SDK's ShipClass motion API (ship_motion_native.cc)
and ``_dauntless_host.combat_impulse_fractions`` all call it; neither
Python body had an engine caller. tests/unit/test_native_impulse_fractions.py
compares the C walk with ``impulse_fractions`` here, case for case.

``impulse_output_fraction`` is NOT copied: it stays in the engine, because
the C ImpulseEngineSubsystem live limits (subsystems_native.cc ``ie_live``:
GetMaxSpeed, GetMaxAccel, GetMaxAngularVelocity, GetMaxAngularAccel) still
call it by name.

FROZEN (our design): nothing here is maintained alongside the engine.
A change to impulse.cc's walk changes this oracle IN THE SAME COMMIT, or
the differential no longer proves anything.
"""
from engine.appc.subsystems import _is_offline
from engine.core.ids import implements


def impulse_online_fraction(ies) -> float:
    """Fraction in [0, 1] of a ship's impulse engine pods that are online.

    `ies` is the master ImpulseEngineSubsystem (or None). A pod is offline
    iff _is_offline(pod) (disabled OR destroyed). Returns:
      - 1.0 when ies is None or has no child pods (fallback ships);
      - 0.0 when the master itself is offline;
      - online_pods / total_pods otherwise.
    """
    if ies is None:
        return 1.0
    if _is_offline(ies):
        return 0.0
    n = ies.GetNumChildSubsystems()
    if n == 0:
        return 1.0
    # Plain loop, not sum(genexpr): this walks every pod of every ship every
    # tick, and at that volume the generator frame is not free -- the same
    # change was worth 3x on ids.implements.
    online = 0
    for i in range(n):
        if not _is_offline(ies.GetChildSubsystem(i)):
            online += 1
    return online / float(n)


def impulse_fractions(ies):
    """``(online_fraction, output_fraction)`` from ONE walk over the pods.

    ``impulse_online_fraction`` and ``impulse_output_fraction`` are both called
    once per ship per tick from the motion path, and each iterates the same
    child-pod list -- two walks, two sets of GetChildSubsystem calls, for facts
    about the same objects. Together they were 0.81 s of ship motion's 1.57 s
    over 150 ticks at 100 ships.

    The two predicates genuinely differ and both are preserved verbatim:
    ``online`` counts pods that are not ``_is_offline`` (disabled OR destroyed
    OR parent out of action), while ``output`` weights by condition and treats
    only ``IsDisabled`` as forfeiting the pod's whole share. So this fuses the
    ITERATION, not the semantics.

    Equivalent to calling both, with one ordering difference that cannot change
    a result: ``impulse_output_fraction`` short-circuits on ``not IsOn()``
    before touching the pods, whereas this walks them first because the online
    fraction needs the walk regardless. Same values, in the switched-off case a
    walk that the separate call would have skipped.
    """
    if ies is None:
        return 1.0, 1.0
    if _is_offline(ies):
        return 0.0, 0.0
    n = ies.GetNumChildSubsystems()
    if n == 0:
        online, cur = 1.0, 1.0
    else:
        # _is_offline(pod) is three predicates: IsDisabled, IsDestroyed, and
        # "parent ship out of action" -- and that third one costs an
        # implements() MRO WALK plus GetParentShip plus a full _out_of_action,
        # per pod, for an answer that is identical across every pod on the
        # engine (they share one ship).
        #
        # It is not merely identical, it is already KNOWN: _is_offline(ies)
        # above returned False, and that call tested this same ship. So past
        # that early return the ship is established to be in action, and the
        # per-pod ship check cannot fire. Only valid when `ies` itself carries
        # GetParentShip -- otherwise _is_offline(ies) skipped the ship clause
        # and never established anything, so that case keeps the full call.
        #
        # Also fuses the double IsDisabled(): the loop asked each pod twice,
        # once inside _is_offline and once for the condition weighting.
        _ship_known_good = implements(ies, "GetParentShip")
        online_n = 0
        contrib = 0.0
        for i in range(n):
            pod = ies.GetChildSubsystem(i)
            disabled = bool(pod.IsDisabled())
            if _ship_known_good:
                offline = disabled or bool(pod.IsDestroyed())
            else:
                offline = _is_offline(pod)
            if not offline:
                online_n += 1
            if not disabled:
                contrib += pod.GetConditionPercentage()
        online = online_n / float(n)
        cur = contrib / n
    if not ies.IsOn():
        return online, 0.0
    cur = max(0.0, min(1.0, cur))
    return online, cur * ies.GetPowerPercentageWanted()
