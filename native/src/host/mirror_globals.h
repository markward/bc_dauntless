// native/src/host/mirror_globals.h
//
// THE MIRROR'S GLOBALS AND THE PLAYER, natively (C runtime phase 2, T20
// slice 20-I3b commits C5 / C6; Ruling T20-13 I3-2; t20-deep-I-F.md
// "20-I3"). What native_combat.py pushed into the combat mirror's Globals
// (mirror.h Global), moved out statement for statement (CC-5):
//
//   * THE GLOBALS TABLE (the deleted `_globals`, `_SENSOR_DIALS`,
//     `_CONSTANTS`, `_TRACTOR_CONSTANTS`, `_WEAPON_CONSTANTS`): every dial,
//     flag and constant can_detect, K0, K1, K2, K3, the tractor force and
//     the shield, power, cloak and articulation pieces read, as rows of
//     (module, attribute, key) in the deleted dict's insertion order, which
//     IS the read order. No number is re-typed in C (I3-2): each value is
//     read BY NAME from its one Python home AT THE PUSH (a test patches a
//     module constant, then pushes), the modules bound where the Python
//     imported them. A dial getter that raises raises at the same key,
//     before anything is stored; every key is then checked before any
//     value is stored (the store's rule; its deleted Python binding was
//     combat_set_globals).
//   * push_globals() (its alias): THE MAIN-THREAD RULE first, then nothing
//     before configure() (native_combat._enabled is True, read by name),
//     then the table read and stored.
//   * THE PLAYER (the deleted `_current_player`, `_player_handle`): the
//     current game's `_player` FIELD (engine.core.game._current_game, by
//     name; never GetPlayer -- the Appc contract) and its Object row
//     handle, -1 for none. push_player() (its alias, commit C6) writes it
//     into the mirror's player global.
//
// THE MAIN-THREAD RULE: every write refuses off the main thread FIRST
// (RuntimeError "<door>: off the main thread (the main thread only);
// nothing was written"), before `_enabled` is read.
//
// Every function: the GIL held.
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::mirror_globals {

// The current game's player (its `_player` field), a NEW reference (None
// for none), or nullptr with the error (the player_current binding's body).
PyObject* player_current_c();

// push_player() (THE MAIN-THREAD RULE first): 0, or -1 with the error.
int push_player_c();

void install(pybind11::module_& m);

}  // namespace dauntless::host::mirror_globals
