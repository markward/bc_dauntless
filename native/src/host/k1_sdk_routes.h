// native/src/host/k1_sdk_routes.h
//
// THE SDK ROUTES (T20 slice 20-Z2 A4, decision Z-4; fire control native
// only, M8.1 / M8.6): the bodies behind Weapon.FireDumb and the energy
// weapons' and the torpedo tube's Fire and CanFire (methods/weapon.def;
// weapons_native.cc w_fire_dumb, ew_fire, ew_can_fire). Until 20-Z2 they
// were native_combat.k1_dumb_fire / k1_fire / k1_can_fire, which
// weapons_native.cc called by name; their glue (_sdk_leaf, _handle_of,
// _weapon_ship, the GetTarget fallback, weapon_subsystems.
// _dewarp_blocks_fire and a non-tube's own Fire) is ported statement for
// statement (CC-5) into k1_session_bindings.cc's k1session, and pinned by
// tests/unit/test_k1_sdk_routes_native.py against the deleted Python's
// recorded traces (tests/fixtures/sdk_route_vectors.json.gz).
//
//   dumb_fire(tube)      FireDumb: a torpedo tube's one-tube dumb-fire
//                        session; any other weapon, past the warp-in hold
//                        (weapon_subsystems._dewarp_blocks_fire, by name),
//                        its own Fire(None, None) -- the method table's C
//                        Fire (Option A: a Python override is not called;
//                        Weapon's own raises NotImplementedError). None.
//   fire(weapon, target, offset)
//                        Fire: a one-weapon session; a weapon with no leaf
//                        row ("no_row") or a target the mirror cannot name
//                        ("unnamed_target") is a counted no-fire, False;
//                        target None reads the weapon's ship's GetTarget()
//                        when the row holds no stamped target; a fired
//                        target is kept alive in the weapon's __dict__
//                        (`_target_keep`). A bool.
//   can_fire(weapon)     CanFire: the native rule (the tube's at
//                        weapon_subsystems._game_time(), by name); its
//                        depleted latch cleared in the row; 0 for no row,
//                        or a counted "sdk_can_fire" no-fire when the
//                        mirror cannot answer. An int.
//
// Each: a NEW reference, or nullptr with the Python error set. Off the main
// thread each refuses FIRST (RuntimeError "<binding>: off the main thread",
// nothing read or written; CPA-53, Ruling T20-41), then raises before
// configure() (THE LIVE FLAG) as the routes did. The GIL held.
// Python bindings for tests: combat_k1_sdk_dumb_fire / combat_k1_sdk_fire /
// combat_k1_sdk_can_fire.
#pragma once

#include <Python.h>

namespace dauntless::host::k1_sdk_routes {

PyObject* dumb_fire(PyObject* tube);
PyObject* fire(PyObject* weapon, PyObject* target, PyObject* offset);
PyObject* can_fire(PyObject* weapon);

}  // namespace dauntless::host::k1_sdk_routes
