// native/src/host/host_bindings_shared.h
//
// The host bindings' cross-cutting infrastructure (C runtime phase 2
// hygiene, Task 3; Ruling H-30): what more than one family of the split
// host_bindings.cc needs and no one family owns. Defined in
// host_bindings_shared.cc. Global: file-private in host_bindings.cc until
// the Task 3 split; external since, on purpose: another file uses each name
// declared here (Task 5 slice 5O kept it all).
//
// Declarations only, no inline or template body (Ruling H-34: THE COMPUTE
// RELEASE is compute_release.h), so any source may include it.
#pragma once

// THE MAIN-THREAD RULE for a raw binding (CPA-53; Ruling T20-48): the
// first statement, before its arity check and any conversion. False with
// RuntimeError "<door>: off the main thread; nothing was written" off it.
// Its callers: the K1 session's raw entries, the field counts' reset and
// the FireScript sync (fire_script_bindings.cc) and the fast damage entries
// (damage_bindings.cc).
bool main_first(const char* door);
