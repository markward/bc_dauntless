// native/src/host/effect_drain.h
//
// The combat effect drain in C (native App layer Stage 9+10 Task D4; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2
// D4, §15 items 2 and 7). The rules are effect_drain_core.h's; this binds
// them to the process-wide combat effect queue (combat_effect_queue.h) and
// to Python:
//
//   TAKE   a batch leaves the queue whole; a kernel entry's handles are
//          resolved through the row object table (rowobj, Stage 7e) before
//          any delivery, by effect_kind_operands: an R (or, for a kind
//          with no layout, any int) is a row's object -- -1 None; no live
//          row, or an object whose carried handle is not that one,
//          and the entry is skipped (skipped_gone) -- an H int is None, a D
//          a float, an I an int, a B a bool; an owned object is itself.
//          Python's entries are their objects. The operands become ONE
//          tuple per entry (the deleted _resolve's list / take's tuple).
//   GONE   THE GONE-OBJECT RULE (effect_queue.py): the subject is operand
//          0; for a subsystem-subject kind its ship, by a port of the live
//          ShipSubsystem._owning_ship's walk (`_parent_ship`, else
//          up `_parent_subsystem`, 16 hops; attribute reads, so the owned
//          refs' rows) when the subject's type has an `_owning_ship` at
//          all (else None, never gone). Gone = the ship's Object row says
//          `obj_deleted`, or -- for any object the row does not say so of,
//          a row-less one or a row made after the mark (A+B review carry)
//          -- its `__dict__["_deleted"] is True` (objects._mark_deleted
//          writes both). No Python frame runs (our design: a state read;
//          a patched `_owning_ship` is not seen).
//   DELIVER  under the "delivery" native context (native_context.h): the
//          kind's native body when one is attached (set_native_body; none
//          yet: D5 attaches HIT_PRESENT's), else `effect_queue._DELIVER[
//          kind](*ops)`, the table looked up on the module NOW (R8 replaces
//          it for its run), each call a Python call.
//   REPORT the outermost flush's collected Exceptions: `effect_queue.
//          _strict()` called (module attribute, NOW); strict -> the first
//          raised (as `raise`: its traceback kept, implicitly chained) with
//          "combat effect queue: a later <KIND> delivery raised <Type>:
//          <str>" noted per later one; else each logged through
//          `effect_queue._logger.error("combat effect queue: %s delivery
//          raised %r", <KIND>, x, exc_info=x)`.
//
// Python (effect_queue binds these as its own names): effect_deferring,
// effect_drain(boundary=True) (flush), effect_boundary, effect_session_ended,
// effect_scope_enter() -> epoch, effect_scope_exit(epoch) -> bool,
// effect_session_enter() -> epoch, effect_session_exit(epoch) -> bool,
// effect_reset, effect_counts, effect_drain_state (tests' readback) and
// effect_drain_install(module) (effect_queue at import).
//
// THREADS (AB-2; checkpoint A sweep A10; Ruling CPA-17 OD-T3; fix round 1):
// off the main thread every entry here that writes refuses FIRST, before
// any state is read (`deferring()` included), an argument parsed or a batch
// taken, with RuntimeError naming it: a flush (effect_drain, the C flush),
// effect_boundary, effect_session_ended (and the C session_ended), the
// direct delivery (effect_deliver_now and the C deliver_now: any kind,
// HIT_PRESENT included), effect_scope_enter / _exit, effect_session_enter /
// _exit, effect_reset and effect_drain_install. The flush and the direct
// delivery are HIT_PRESENT's two ways in (hit_present.h): nothing is
// delivered on another thread. The readbacks and the TEST-ONLY seams are
// not checked.
//
// GC (our design): the drain's state holds Python references only inside a
// flush -- the held entries and the collected errors, both taken at the
// flush's end on every path (the deleted globals' `finally`) -- and a
// batch is the drain's local. They are untracked C roots for that span, as
// the deleted module lists were roots for it; nothing outlives a flush, and
// effect_reset (native_combat.reset, reset_mission_state, conftest) drops
// the held. The module reference is permanent (a module). No cycle can
// pass through a root that is empty between flushes.
#pragma once

#include <Python.h>

#include <cstdint>

#include "combat_effect_queue.h"

namespace dauntless::host::effect_drain {

// Add the effect_* functions to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

// The C API (the K1 session's own deferral, k1_session_bindings.cc).
bool deferring();
std::uint64_t session_enter();
bool session_exit(std::uint64_t epoch);
// 0, or -1 with a Python error.
int session_ended();
int flush(bool boundary);

// A kind's native delivery body, called (under "delivery") instead of
// `_DELIVER[kind]` with the entry's operand tuple (borrowed): 0, or -1 with
// a Python error (an Exception is collected like a Python delivery's).
// nullptr detaches. For D5 (HIT_PRESENT); none is attached today.
using NativeBody = int (*)(PyObject* ops);
void set_native_body(EffectKind kind, NativeBody body);

// A producer acting directly (not deferring: C runtime phase 2 Task 11, the
// weapon family's UpdateCharge / StopFiring outside the effect queue's
// scope): `kind`'s delivery called NOW on `ops` (a tuple of the objects a
// delivery receives), its native body when one is attached, else
// `effect_queue._DELIVER[kind](*ops)` -- no flush, no gone rule, no
// collection: an error propagates to the producer, as the deleted direct
// call's did. 0, or -1 with a Python error. Python: effect_deliver_now(kind,
// *operands).
int deliver_now(EffectKind kind, PyObject* ops);

}  // namespace dauntless::host::effect_drain
