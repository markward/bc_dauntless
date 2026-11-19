// native/src/host/presentation_observer.h
//
// The TEST-ONLY presentation observer (native App layer Stage 9+10 Task E1;
// spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §7.2 "The golden scenes' presentation spies are retargeted, not
// dropped", §8.2). The aitree_set_walk_observer / dq_set_observer
// precedent: while `_dauntless_host.presentation_set_observer(fn)` holds a
// callable, every presentation a NATIVE body makes is reported to it as
// fn(kind, *args), in the order it is made -- so the golden spies
// (tests/helpers/k3_fight.py spy_presentation) and the K2 rest vectors'
// observation (tests/helpers/k2_rest_scenes.py observe) rebuild the rows
// the deleted Python spies logged. A Python caller's presentation (the
// hit_vfx.spawn binding, host_io.shield_hit) is NOT reported: its Python
// call is what the spies see.
//
// Kinds (k2_present.h makes the first four; vfx_bindings.h hit_append the
// last):
//   "k2_rest"        (bank, target, ship, point, normal | None,
//                     shield_point | None, tick_damage, radius, shields,
//                     iid | None)   a K2 resting contact presented
//   "shield_hit"     (bank handle, target handle, iid, view_xyz,
//                     relative_xyz | None, rgba, intensity, radius)
//   "world_to_body"  (iid, point, normal, ((body point), (body normal)) |
//                     None)
//   "hit_vfx"        (position, normal | None, severity, iid | None,
//                     body_point | None, body_normal | None, weapon_kind,
//                     spark_count, pSet | None)
// Points are (x, y, z) tuples of doubles; objects the live Python objects.
//
// Header-only (one inline slot: one object across the units). Never
// destroyed (a held callable at interpreter teardown). Main thread only,
// the GIL held. tests/helpers/in_flight.py IN_FLIGHT_RESETS clears it.
#pragma once

#include <utility>

#include <pybind11/pybind11.h>

namespace dauntless::host::presentation {

// The callable set (an empty object: off).
inline pybind11::object& observer() {
    static pybind11::object* o = new pybind11::object();
    return *o;
}

inline bool observing() { return static_cast<bool>(observer()); }

// fn(kind, *args) when set; an exception it raises propagates (py::
// error_already_set) out of the presentation that reported.
template <class... Args>
void observe(const char* kind, Args&&... args) {
    pybind11::object& fn = observer();
    if (!fn) return;
    pybind11::object held = fn;  // the call may clear the slot
    held(kind, std::forward<Args>(args)...);
}

}  // namespace dauntless::host::presentation
