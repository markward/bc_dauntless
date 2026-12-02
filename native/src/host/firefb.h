// native/src/host/firefb.h
//
// THE FIRE PATH'S FALLBACK COUNTERS (`firefb`, k1_session_bindings.cc "The
// fire path's fallbacks, counted"; C runtime phase 2 hygiene, Task 3
// slices 3.10 and 3.8; Ruling H-30: the K1 session family owns them). What
// another file's family calls is here: the field strength family's
// subsystems_hidden (field_strength_bindings.cc) counts its fallbacks and
// native answers, FireScript's Update (fire_script_bindings.cc) its native
// answers. The two keys and the inline count() on each moved here whole,
// unchanged (an inline function is defined where it is called); counts()
// and native_counts() hold the one set of counters, defined in
// k1_session_bindings.cc. File-private in host_bindings.cc before Task 3 (an
// earlier slice of the split made it global there, then slice 3.8 moved it
// here); external, on purpose: another file uses each name declared here
// (Task 5 slice 5O made the family's other names file-private).
#pragma once

#include <cstddef>
#include <cstdint>

namespace firefb {

enum class Key : int {
    prescan_pending, prescan_system_row, prescan_ship_row,
    prescan_target_row, prescan_sets,
    prescan_kind, prescan_gate_row, hidden_target_row,
    hidden_frame_row, hidden_view, hidden_belt_miss, hidden_source_stale,
    session_target_list,  // always 0 since T20 slice 20-Z2 B3 (the key kept: CC-6)
    kCount
};

// The fallback counters, one per Key (k1_session_bindings.cc).
std::uint64_t* counts();

inline void count(Key k) { ++counts()[static_cast<std::size_t>(k)]; }

// The other side of the ledger: the calls a native fire body answered
// itself, for the gates whose native answer has no other counter (the
// stock pin, spec §2 Task 8, asserts each one ran natively). Not in
// native_combat.counts(): the effect differential compares that, and its
// oracle side answers these in Python. Zeroed with the fallbacks. Our design.
// start_firing: entries to the one start-firing body (startfire::
// start_firing, every kind, gated out or not); system_session: K1 system
// sessions begun (k1session::system). The K1 fights count StartFiring and
// its sessions with these: the descriptor and fire::update's direct call
// see no patch of StartFiring (B1).
enum class Native : int {
    target_visible_native, hidden_native, start_firing, system_session, kCount
};

// The native-answer counters, one per Native (k1_session_bindings.cc).
std::uint64_t* native_counts();

inline void count(Native k) { ++native_counts()[static_cast<std::size_t>(k)]; }

}  // namespace firefb
