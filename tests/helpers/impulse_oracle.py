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

``impulse_output_fraction`` too, since checkpoint A sweep A8b (Ruling
CPA-4, B6): the C ImpulseEngineSubsystem live limits (subsystems_native.cc
``ie_live``: GetMaxSpeed, GetMaxAccel, GetMaxAngularVelocity,
GetMaxAngularAccel) call impulse.cc's walk and read its output, which
tests/unit/test_checkpoint_a_c_lookups_a8b.py compares with it.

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


def impulse_output_fraction(ies) -> float:
    """The scalar BC multiplies an impulse engine's authored limits by.

    Decompiled from stbc.exe's ImpulseEngineSubsystem::GetMaxSpeed
    (FUN_00561230), clean-room 2026-07-13:

        if IsDisabled() or not on: return 0
        cur = base                                 # property maxSpeed, prop+0x4C
        for each child pod:
            share = base / childCount
            if pod not disabled: share *= (1 - pod->conditionRatio)   # pod+0x34
            cur -= share               # a disabled pod costs its ENTIRE share
        if tractorBeam: cur *= (1 - dragFraction)
        clamp cur to [0, base]
        return cur * powerSetting                  # +0x90 — the SLIDER

    Expressed as a fraction of base. Two things to hold on to, both of which
    contradict the binary-pod model this supersedes (see
    docs/superpowers/specs/2026-06-10-impulse-engine-degradation-design.md §3):

      * pods are condition-WEIGHTED — a pod at 50% health costs half its share,
        so partial damage bleeds speed continuously rather than at a cliff;
      * the power term is the requested SLIDER fraction
        (GetPowerPercentageWanted), NOT received/normal power. A ship whose
        reactor is starving it still makes its requested speed. The slider's
        1.25 ceiling is applied AFTER the [0, base] clamp, so overdriving the
        engines really does buy 125% of the authored maximum.

    The tractor-drag term is not modelled: we have no IES->tractor link and no
    drag-fraction field (our tractor drag is positional — engine/appc/tractor.py).

    Returns 1.0 for a None subsystem (bare test ships), 0.0 when the master is
    offline or switched off.
    """
    if ies is None:
        return 1.0
    if _is_offline(ies) or not ies.IsOn():
        return 0.0
    n = ies.GetNumChildSubsystems()
    if n == 0:
        cur = 1.0
    else:
        # BC subtracts each pod's share of the base: share = 1/n, scaled by
        # (1 - conditionRatio) unless the pod is disabled (which costs the whole
        # share). Summing what each pod CONTRIBUTES is the same algebra —
        # cur = (1/n) * sum(disabled ? 0 : conditionRatio) — and lands exactly on
        # 0.0 with every pod out, where the subtraction form leaves float residue.
        contrib = 0.0
        for i in range(n):
            pod = ies.GetChildSubsystem(i)
            if not pod.IsDisabled():
                contrib += pod.GetConditionPercentage()
        cur = contrib / n
    cur = max(0.0, min(1.0, cur))
    return cur * ies.GetPowerPercentageWanted()
