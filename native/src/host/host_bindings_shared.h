// native/src/host/host_bindings_shared.h
//
// The host bindings' cross-cutting infrastructure (C runtime phase 2
// hygiene, Task 3; Ruling H-30): what more than one family of the split
// host_bindings.cc needs and no one family owns. Declarations only;
// defined in host_bindings_shared.cc. Global, as they were (anonymous) in
// host_bindings.cc.
#pragma once

// THE MAIN-THREAD RULE for a raw binding (CPA-53; Ruling T20-48): the
// first statement, before its arity check and any conversion. False with
// RuntimeError "<door>: off the main thread (the main thread)" off it.
// Its callers: the K1 session's raw entries, the field counts' reset and
// the FireScript sync (host_bindings.cc) and the fast damage entries
// (damage_bindings.cc).
bool main_first(const char* door);
