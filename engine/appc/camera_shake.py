"""Camera shake — energy pool + decaying-noise perturbation.

Energy accumulates via apply_kick(damage), decays each tick via
update(dt), and produces a per-tick (yaw, pitch, lateral) perturbation
via perturb(eye, target, up). Up vector is left unchanged to keep the
horizon stable.

Waveform: sum of two incommensurate sinusoids per axis. Deterministic
(no RNG), reset()-able.

The state and the maths are NATIVE (native/src/host/vfx_tables.h
CameraShake / perturb, vfx_bindings.h; native App layer Stage 9+10 Task
D2): every function below IS a C binding, bit for bit the Python it
replaced (-ffp-contract=off, libm's exp / sin / cos / sqrt). The tuning
constants stay here, their only home, pushed to the native state at
import.

Tuning constants (spec §5.2):
    DAMAGE_PER_UNIT_ENERGY = 50.0     100 damage → 2.0 energy
    MAX_KICK_ENERGY        = 0.5      single-hit ceiling
    MAX_ENERGY             = 1.0      sustained-fire ceiling
    TAU                    = 0.15s    decay time constant
    ANGULAR_GAIN           = 0.013    rad per energy unit (~0.75°)
    LATERAL_GAIN           = 0.03     world units per energy unit
"""
import _dauntless_host as _h


DAMAGE_PER_UNIT_ENERGY = 50.0
# Ceilings cut to 1/8 of the original 2026-08-30 (three successive halvings,
# tuned by feel). The gains below are unchanged; at a 0.5 kick cap, any hit
# over 25 damage clamps, so in practice nearly every impact produces the same
# amplitude and the damage→shake gradient is effectively flat. If the gradient
# is wanted back, scale ANGULAR_GAIN/LATERAL_GAIN instead and restore these.
MAX_KICK_ENERGY        = 0.5
MAX_ENERGY             = 1.0
TAU                    = 0.15
ANGULAR_GAIN           = 0.013
LATERAL_GAIN           = 0.03

_h.camera_shake_configure(DAMAGE_PER_UNIT_ENERGY, MAX_KICK_ENERGY,
                          MAX_ENERGY, TAU, ANGULAR_GAIN, LATERAL_GAIN)

#: ``enabled()``: True when weapon impacts kick the camera. The player-facing
#: on/off, driven by the Modern VFX "Camera Shake" row; reset by
#: tests/conftest.py.
enabled = _h.camera_shake_enabled
#: ``set_enabled(on)``: turning it off also drops shake already in flight
#: (letting the existing energy decay out would read as the setting not
#: having worked).
set_enabled = _h.camera_shake_set_enabled
#: ``reset()``: zero the energy pool and the phase accumulator (tests;
#: host_loop on view-mode transitions).
reset = _h.camera_shake_reset
#: ``get_energy()``: introspection for tests.
get_energy = _h.camera_shake_energy
#: ``apply_kick(damage)``: inject energy proportional to `damage`, clamped
#: per hit to MAX_KICK_ENERGY and in total to MAX_ENERGY; nothing for
#: damage <= 0 or while disabled.
apply_kick = _h.camera_shake_apply_kick
#: ``update(dt)``: exponential decay of the energy; the phase advances by
#: dt (nothing for dt <= 0).
update = _h.camera_shake_update
#: ``perturb(eye, target, up)``: yaw + pitch the view direction and shift
#: the eye (and target) laterally along the camera-right axis; `up`
#: returned unchanged. A fresh (eye, target, up) tuple of tuples, or the
#: inputs themselves with no energy (<= 1e-9) or a degenerate view.
perturb = _h.camera_shake_perturb
