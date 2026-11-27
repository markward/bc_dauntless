#pragma once

#include <cstdint>

#include "dauntless/combat/mirror.h"

// The impulse engine's (online, output) fractions from ONE walk over its
// pods, answered from the Mirror: the motion step, the ShipClass motion API
// and the ImpulseEngineSubsystem live limits read it. A line-for-line port
// of the deleted Python FUSED walk (its frozen oracle: tests/helpers/
// impulse_oracle.py impulse_fractions), including its
// "ship known good" shortcut: past the master's own _is_offline test the
// pods' parent-ship clause is skipped (when the IES carries GetParentShip),
// so a pod's own _radiation_out is NOT read there (open-questions-by-reading
// Q1; a deliberate, pinned difference from impulse_online_fraction below).
//
// `ies` is a Subsystem row handle, or -1 for no impulse engine ((1, 1)).
// Throws std::invalid_argument (UnnamedRef) where the mirror cannot
// answer: a -2 ref the walk reaches, a gone row, a parent that is not a
// ShipClass row. combat_impulse_fractions raises it as ValueError; the
// readers GetMax* and the motion API raise RuntimeError (Ruling CPA-22).
namespace dauntless::combat {

struct ImpulseFractions {
    double online;
    double output;
};

ImpulseFractions impulse_fractions(const Mirror& m, int64_t ies);

// The deleted Python subsystems.impulse_online_fraction (its frozen oracle:
// tests/helpers/impulse_oracle.py; the player's helm reads this C body: C
// runtime phase 2 Task 14): the fraction of the pods online, each asked the WHOLE
// _is_offline -- its own radiation outage included, which the fused walk
// above skips. 1.0 for no engine (-1) or no pods, 0.0 for an offline
// master. Throws as impulse_fractions does.
double impulse_online_fraction(const Mirror& m, int64_t ies);

}  // namespace dauntless::combat
